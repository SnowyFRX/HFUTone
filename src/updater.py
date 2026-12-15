"""updater.py —— 检查新版本、拉取更新日志、应用内下载安装包。

每个用户在自己的设备上直接查，不经任何中转；也**不碰 api.github.com**
（匿名 60 次/小时/IP，校园网 NAT 后面几十个人共用出口，撑不住）。

检查新版本走三路公开文件（不限流）：
  jsdelivr-main @main/web/version.json（主路：分支内容，发版后 purge 即可刷新）
  jsdelivr      @latest/web/version.json（次路：tag 内容被 jsDelivr 按不可变强缓存）
  atom          GitHub Releases 的 atom feed（最终兜底，超时压短免卡死）

检测到新版时额外从 jsDelivr 拉取 `docs/release-<ver>.md` 作为完整更新内容；
支持应用内多镜像流式下载安装包（安卓 APK / Windows Win64 zip），
下载前校验 ZIP/APK 魔数（PK\\x03\\x04）与文件大小，防止镜像站返回错误 HTML 页。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yktcore as core

SOURCES = (
    # 国内校园网 / 运营商线路下 cdn.jsdelivr.net 与 github.com 经常丢包或 DNS 污染，
    # 因此优先走 Fastly 节点与国内 GitHub raw 加速镜像，再并行竞速 cdn.jsdelivr.net / @latest / atom。
    # @main 反映最新分支版本（发版后 purge 即刷新），@latest 与 atom 反映已发 tag/release。
    ('fastly-main', 'https://fastly.jsdelivr.net/gh/SnowyFRX/HFUTone@main/web/version.json'),
    ('gh-proxy-main', 'https://gh-proxy.com/https://raw.githubusercontent.com/SnowyFRX/HFUTone/main/web/version.json'),
    ('ghfast-main', 'https://ghfast.top/https://raw.githubusercontent.com/SnowyFRX/HFUTone/main/web/version.json'),
    ('jsdelivr-main', 'https://cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@main/web/version.json'),
    ('fastly-latest', 'https://fastly.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json'),
    ('jsdelivr', 'https://cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json'),
    ('atom', 'https://github.com/SnowyFRX/HFUTone/releases.atom'),
)
TIMEOUT = 5
ATOM_TIMEOUT = 3               # atom 仅作兜底，国内直连不通时别让手动检查干等
CHANGELOG_TIMEOUT = 5
TTL = 30 * 60
REPO = 'https://github.com/SnowyFRX/HFUTone'
REPO_SLUG = 'SnowyFRX/HFUTone'

# 多镜像下载候选（国内加速镜像优先，直连 GitHub 兜底；首个返回有效 ZIP/APK 流的胜出）
DOWNLOAD_MIRRORS = (
    ('gh-proxy', 'https://gh-proxy.com/{url}'),
    ('ghfast', 'https://ghfast.top/{url}'),
    ('ghproxy-net', 'https://ghproxy.net/{url}'),
    ('llkk', 'https://gh.llkk.cc/{url}'),
    ('moeyy', 'https://github.moeyy.xyz/{url}'),
    ('ghproxy', 'https://mirror.ghproxy.com/{url}'),
    ('github', '{url}'),
)

# 慢速切源：连续 12 秒平均低于 30KB/s，且还没下到一半，就换下一个镜像
SLOW_WINDOW = 12.0
MIN_AVG_SPEED = 30 * 1024

# 下载前测速：每个镜像并发拉前 128KB，按实测速度排序；结果缓存 10 分钟
_PROBE_BYTES = 128 * 1024
_PROBE_TIMEOUT = 6.0
_SPEED_TTL = 600.0
_speed_cache: dict[str, tuple[float, list[tuple[str, str]]]] = {}
_speed_lock = threading.Lock()

_MIN_PACKAGE_BYTES = 512 * 1024        # 真实 APK / win64.zip 至少数十 MB；<512KB 必为错误页
_ZIP_MAGIC = b'PK\x03\x04'
_VER_RE = re.compile(r'^[0-9A-Za-z._-]{1,32}$')

_dl_lock = threading.RLock()
_dl_cancel = threading.Event()
_dl_state: dict = {
    'state': 'idle',           # idle / downloading / ready / error / cancelled
    'version': '',
    'platform': '',
    'assetName': '',
    'downloaded': 0,
    'total': 0,
    'percent': 0,
    'speed': 0,
    'mirror': '',
    'path': '',
    'error': '',
}


def ver_tuple(text: str) -> tuple:
    """'v1.4.10' -> (1, 4, 10)。

    按数字段比，不能用字符串：'1.4.10' < '1.4.4' 是错的。
    """
    s = str(text or '').strip().lstrip('vV')
    parts = []
    for seg in s.split('.'):
        num = ''
        for ch in seg:
            if ch.isdigit():
                num += ch
            else:
                break
        parts.append(int(num) if num else 0)
    return tuple(parts) or (0,)


def current_platform() -> str:
    """识别当前运行平台：android / windows。"""
    if (os.environ.get('ANDROID_ROOT')
            or os.environ.get('ANDROID_DATA')
            or Path('/system/build.prop').exists()):
        return 'android'
    return 'windows'


def asset_name(ver: str, platform: str = '') -> str:
    """按平台返回对应的 Release 附件文件名。"""
    v = str(ver or '').strip().lstrip('vV')
    plat = platform or current_platform()
    if plat == 'android':
        return f'HFUTone-{v}.apk'
    return f'HFUTone-{v}-win64.zip'


def download_candidates(ver: str, platform: str = '') -> list[tuple[str, str]]:
    """构造某版本某平台的下载候选列表 [(镜像名, 完整URL), ...]。"""
    v = str(ver or '').strip().lstrip('vV')
    name = asset_name(v, platform)
    raw = f'{REPO}/releases/download/v{v}/{name}'
    return [(m, tpl.format(url=raw)) for m, tpl in DOWNLOAD_MIRRORS]


def local_version(web_dir: Path) -> dict:
    """读随包发布的 version.json（构建时就在 web/ 里）。"""
    try:
        d = json.loads((Path(web_dir) / 'version.json').read_text('utf-8'))
        return {'version': str(d.get('version') or ''),
                'code': int(d.get('code') or 0)}
    except (OSError, ValueError):
        return {'version': '', 'code': 0}


def _fetch_with_reason(name: str, url: str) -> tuple[dict | None, str]:
    accept = 'application/atom+xml' if name == 'atom' else 'application/json'
    to = ATOM_TIMEOUT if name == 'atom' else TIMEOUT
    r = core.request('GET', url, timeout=to, tag='update', follow=True,
                     extra_headers={'Accept': accept})
    if r.status == 28:
        return None, '超时'
    if r.status == 0:
        return None, '网络不可达'
    if r.status != 200:
        return None, f'HTTP {r.status}'
    if not r.body:
        return None, '空响应'

    if name == 'atom':
        # atom 里第一个 entry 就是最新 release，直接抠 tag，不解析 XML
        m = re.search(r'/releases/tag/(v?\d+(?:\.\d+)*)', r.body)
        if not m:
            return None, '未解析到版本'
        tag = m.group(1)
        return {'version': tag.lstrip('vV'),
                'release': f'{REPO}/releases/tag/{tag}',
                'notes': ''}, ''

    try:
        d = json.loads(r.body)
    except ValueError:
        return None, '格式异常'
    if not isinstance(d, dict):
        return None, '格式异常'

    ver = str(d.get('version') or '')
    if not ver:
        return None, '缺少版本号'
    return {'version': ver.lstrip('vV'),
            'release': str(d.get('release') or ''),
            'notes': str(d.get('notes') or '')[:300]}, ''


def _fetch(name: str, url: str) -> dict | None:
    got, _ = _fetch_with_reason(name, url)
    return got


def fetch_changelog(ver: str) -> str:
    """从国内加速源 / jsDelivr 拉取 docs/release-<ver>.md 作为完整更新日志；失败返回空串。"""
    v = str(ver or '').strip().lstrip('vV')
    if not v or not _VER_RE.match(v):
        return ''
    raw_main = f'https://raw.githubusercontent.com/{REPO_SLUG}/main/docs/release-{v}.md'
    urls = (
        f'https://fastly.jsdelivr.net/gh/{REPO_SLUG}@v{v}/docs/release-{v}.md',
        f'https://gh-proxy.com/{raw_main}',
        f'https://ghfast.top/{raw_main}',
        f'https://cdn.jsdelivr.net/gh/{REPO_SLUG}@v{v}/docs/release-{v}.md',
        f'https://cdn.jsdelivr.net/gh/{REPO_SLUG}@main/docs/release-{v}.md',
    )
    for url in urls:
        try:
            r = core.request('GET', url, timeout=CHANGELOG_TIMEOUT, tag='update', follow=True,
                             extra_headers={'Accept': 'text/plain, text/markdown'})
        except Exception:                                  # noqa: BLE001
            continue
        if r.status == 200 and r.body:
            body = r.body.strip()
            # 确认拿到的是 markdown 而不是 HTML 错误页
            if body and not body.lstrip().startswith('<'):
                return body[:4000]
    return ''


def check(web_dir: Path, force: bool = False) -> dict:
    """查一次版本。force=True 忽略缓存（用户手动点的那一下）。"""
    cur = local_version(web_dir)
    # 本地版本读不到就别比了：空串会被 ver_tuple 当成 (0,)，于是每个远端版本
    # 都「更新」，装的就是最新版也会提示升级，点进去还是一样的东西。
    if not cur['version']:
        return {'ok': False, 'current': '', 'error': '本地版本缺失',
                'detail': 'web/version.json 不存在或读不出来', 'cached': False}
    cache = core.CONFIG_DIR / 'update.json'
    now = time.time()
    plat = current_platform()

    if not force:
        try:
            hit = json.loads(cache.read_text('utf-8'))
            cached = hit.get('result') or {}
            # 缓存必须和「当前安装的版本」对得上才用：装上新版之后，旧缓存里的
            # current 还是老版本，继续用它就会提示一个早就不存在的"新版本"。
            if (now - float(hit.get('ts') or 0) < TTL
                    and cached
                    and str(cached.get('current') or '') == str(cur['version'] or '')):
                out = dict(cached)
                out['cached'] = True
                out.setdefault('platform', plat)
                out.setdefault('assetName', asset_name(out.get('latest') or cur['version'], plat))
                out['download'] = download_status()
                return out
        except (OSError, ValueError):
            pass

    errors: list[str] = []
    seen: list[tuple[str, dict]] = []
    cur_t = ver_tuple(cur['version'])

    # 必须并发查完 @main / @latest / atom，避免仅 @main 领先（如已合入代码但尚未发版）
    # 时误报未发布的版本；再按版本号从高到低筛选，对「仅来自 @main」的高版本先探测
    # 对应 Release 附件是否存在，若返回 404 则自动回退到已发布的次高版本。
    def _probe(item: tuple[str, str]):
        nm, u = item
        try:
            g, why = _fetch_with_reason(nm, u)
            return nm, g, '' if g else f'{nm}:{why or "无数据"}'
        except Exception as exc:                           # noqa: BLE001
            return nm, None, f'{nm}:{str(exc)[:40]}'

    # 先查第一路（保证请求顺序确定性，约 100ms），再并发查其余两路
    nm0, g0, err0 = _probe(SOURCES[0])
    if g0:
        seen.append((nm0, g0))
    elif err0:
        errors.append(err0)
    if len(SOURCES) > 1:
        with ThreadPoolExecutor(max_workers=len(SOURCES) - 1) as pool:
            for nm, g, err in pool.map(_probe, SOURCES[1:]):
                if g:
                    seen.append((nm, g))
                elif err:
                    errors.append(err)

    if not seen:
        return {'ok': False, 'current': cur['version'], 'error': '检查失败',
                'detail': '; '.join(errors)[:200]}

    # 汇总每个版本号对应的来源（@latest / atom 说明确实已发 tag/release）
    by_ver: dict[tuple, tuple[set[str], str, dict]] = {}
    for nm, g in seen:
        vt = ver_tuple(g['version'])
        if vt not in by_ver:
            by_ver[vt] = (set(), nm, g)
        srcs, first_nm, first_g = by_ver[vt]
        srcs.add(nm)
        # 优先选带 notes/release 完整信息的 JSON 源描述
        if first_nm == 'atom' and nm != 'atom':
            by_ver[vt] = (srcs, nm, g)

    sorted_cands = sorted(by_ver.items(), key=lambda kv: kv[0], reverse=True)
    name, got = sorted_cands[0][1][1], sorted_cands[0][1][2]
    for vt, (srcs, cand_name, cand_got) in sorted_cands:
        if vt <= cur_t:
            name, got = cand_name, cand_got
            break
        # @latest 或 atom 已收录，直接采纳；仅来自 @main 时先轻量探测该版本附件是否已发布
        if any(k in srcs for k in ('jsdelivr', 'fastly-latest', 'atom')):
            name, got = cand_name, cand_got
            break
        avail = _probe_release_asset(cand_got['version'], plat)
        if avail is False:
            core.log(f'[更新] 跳过尚未发布安装包的分支版本 v{cand_got["version"]}')
            continue
        name, got = cand_name, cand_got
        break
    else:
        # 全部高版本均尚未发布安装包：回落至当前版本，不误报可下载新版
        name = sorted_cands[-1][1][1]
        got = {'version': cur['version'], 'release': f'{REPO}/releases', 'notes': ''}

    remote_t = ver_tuple(got['version'])
    # 远端比本地旧：cdn 缓存滞后就会这样。latest 一律回落到本地版本，
    # 免得接口对外报一个比已装版本还低的「最新版」。
    stale = remote_t < cur_t
    has_new = remote_t > cur_t
    latest_ver = cur['version'] if stale else got['version']

    # 有新版本时拉取完整更新说明（docs/release-<ver>.md）；拉不到就退回 version.json 的摘要
    notes = got.get('notes') or ''
    changelog = ''
    if has_new:
        changelog = fetch_changelog(latest_ver) or notes

    out = {
        'ok': True,
        'current': cur['version'],
        'latest': latest_ver,
        'hasNew': has_new,
        'stale': stale,
        'release': got.get('release') or f'{REPO}/releases/tag/v{latest_ver}',
        'notes': notes,
        'changelog': changelog,
        'platform': plat,
        'assetName': asset_name(latest_ver, plat),
        'source': name,
        'cached': False,
        'checkedAt': int(now),
        'download': download_status(),
    }
    try:
        cache.write_text(json.dumps({'ts': now, 'result': out},
                                    ensure_ascii=False), 'utf-8')
    except OSError:
        pass
    return out


def reset_cache() -> None:
    try:
        (core.CONFIG_DIR / 'update.json').unlink()
    except OSError:
        pass


# --------------------------------------------------------------------- 应用内下载

def _download_dir(platform: str) -> Path:
    """下载保存目录：安卓放私有 config/updates（供 UpdateApkProvider 授权安装）；
    桌面放用户 Downloads 目录（找不到则退回 config/updates）。"""
    if platform == 'android':
        d = core.CONFIG_DIR / 'updates'
    else:
        dl = Path.home() / 'Downloads'
        d = dl if dl.is_dir() else (core.CONFIG_DIR / 'updates')
    d.mkdir(parents=True, exist_ok=True)
    return d


def _is_valid_package(path: Path, min_bytes: int = _MIN_PACKAGE_BYTES) -> bool:
    """校验已下载文件确实是结构完整的 ZIP/APK 包（含中央目录与 AndroidManifest.xml），杜绝半截残包触发 packageInfo is null。"""
    try:
        if not path.is_file():
            return False
        if path.stat().st_size < min_bytes:
            return False
        with path.open('rb') as f:
            head = f.read(4)
        if head != _ZIP_MAGIC:
            return False
        with zipfile.ZipFile(path, 'r') as zf:
            names = zf.namelist()
            if not names:
                return False
            if path.suffix.lower() == '.apk' and 'AndroidManifest.xml' not in names:
                return False
        return True
    except (OSError, zipfile.BadZipFile, ValueError):
        return False


def download_status() -> dict:
    with _dl_lock:
        return dict(_dl_state)


def _set_dl(**kw) -> None:
    with _dl_lock:
        _dl_state.update(kw)


def _cleanup_old_updates(directory: Path, keep_name: str) -> None:
    """清掉私有 updates 目录里早先残留的旧包，省手机空间。"""
    try:
        if directory.name != 'updates':
            return
        for p in directory.iterdir():
            if p.name != keep_name and p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def _has_zip_head(path: Path) -> bool:
    try:
        with path.open('rb') as f:
            return f.read(4) == _ZIP_MAGIC
    except OSError:
        return False


def _stream_urllib(url: str, part: Path, mirror: str,
                   resume: int = 0) -> tuple[bool, str]:
    """流式下载；支持 Range 续传，连续 12 秒低于 30KB/s 就主动放弃换源。"""
    headers = {
        'User-Agent': 'HFUTone-Updater/1.0',
        'Accept': 'application/octet-stream, */*',
    }
    if resume > 0:
        headers['Range'] = f'bytes={resume}-'
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as resp:
        code = int(getattr(resp, 'status', 200) or 200)
        if code == 206:
            cr = str(resp.headers.get('Content-Range') or '').strip()
            if resume > 0 and not cr.lower().startswith(f'bytes {resume}-'):
                return False, f'断点续传范围不匹配（{cr[:48] or "缺 Content-Range"}）'
            offset = resume
        elif code == 200:
            offset = 0
        else:
            return False, f'HTTP {code}'
        total_s = resp.headers.get('Content-Length') or ''
        total = int(total_s) if total_s.isdigit() else 0
        if total:
            total += offset
        if total and total < _MIN_PACKAGE_BYTES:
            return False, f'文件过小（{total} B）'

        downloaded = offset
        t0 = time.monotonic()
        last_tick = t0
        last_bytes = offset
        slow_at = t0
        slow_bytes = offset
        first_chunk = offset == 0
        mode = 'ab' if offset else 'wb'
        with part.open(mode) as out:
            while True:
                if _dl_cancel.is_set():
                    return False, '已取消'
                chunk = resp.read(65536)
                if not chunk:
                    break
                if first_chunk:
                    first_chunk = False
                    if not chunk.startswith(_ZIP_MAGIC):
                        return False, '镜像返回非安装包内容'
                out.write(chunk)
                downloaded += len(chunk)
                now = time.monotonic()
                if now - last_tick >= 0.25 or (total and downloaded >= total):
                    dt = max(0.05, now - last_tick)
                    spd = int((downloaded - last_bytes) / dt)
                    pct = int(downloaded * 100 / total) if total > 0 else 0
                    _set_dl(downloaded=downloaded, total=total,
                            percent=min(99, pct), speed=spd, mirror=mirror)
                    last_tick = now
                    last_bytes = downloaded
                if now - slow_at >= SLOW_WINDOW:
                    avg = (downloaded - slow_bytes) / max(0.1, now - slow_at)
                    if avg < MIN_AVG_SPEED and (not total or downloaded < total * 0.5):
                        return False, f'速度过慢（{int(avg / 1024)} KB/s），换源'
                    slow_at = now
                    slow_bytes = downloaded
        if total and downloaded < total:
            return False, f'下载不完整（{downloaded}/{total}）'
    if not _is_valid_package(part):
        return False, '校验失败（不是有效的安装包）'
    return True, ''


def _stream_curl(url: str, part: Path, mirror: str) -> tuple[bool, str]:
    """兜底下载：本机 Python 缺少 _ssl 时改走系统 curl 流式落盘，并轮询文件大小回报进度。"""
    cmd = [
        'curl', '-sSL', '--fail', '-C', '-', '--connect-timeout', '12',
        '-A', 'HFUTone-Updater/1.0',
        '-o', str(part),
        url,
    ]
    creationflags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    proc = subprocess.Popen(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        creationflags=creationflags,
    )
    last_bytes = 0
    last_tick = time.monotonic()
    while proc.poll() is None:
        if _dl_cancel.is_set():
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:                              # noqa: BLE001
                proc.kill()
            return False, '已取消'
        try:
            cur = part.stat().st_size if part.exists() else 0
        except OSError:
            cur = last_bytes
        now = time.monotonic()
        if now - last_tick >= 0.35:
            dt = max(0.05, now - last_tick)
            spd = int(max(0, cur - last_bytes) / dt)
            _set_dl(downloaded=cur, speed=spd, mirror=mirror)
            last_tick = now
            last_bytes = cur
        time.sleep(0.2)
    err_b = proc.stderr.read() if proc.stderr else b''
    if proc.returncode != 0:
        return False, (err_b.decode('utf-8', 'replace').strip()[:120]
                       or f'curl 退出码 {proc.returncode}')
    if not _is_valid_package(part):
        return False, '校验失败（镜像返回非安装包内容）'
    return True, ''


def _probe_asset_mirror(url: str) -> bool | None:
    """用 urllib 发极轻 Range 请求检查镜像附件状态：PK 头->True，404->False，其他->None。"""
    headers = {
        'User-Agent': 'HFUTone-Updater/1.0',
        'Accept': 'application/octet-stream, */*',
        'Range': 'bytes=0-3',
    }
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            code = int(getattr(resp, 'status', 200) or 200)
            if code == 404:
                return False
            if code in (200, 206):
                head = resp.read(4)
                return True if head.startswith(_ZIP_MAGIC) else None
            return None
    except urllib.error.HTTPError as exc:
        return False if exc.code == 404 else None
    except Exception:                                      # noqa: BLE001
        return None


def _probe_release_asset(ver: str, plat: str) -> bool | None:
    """轻量探测某版本目标平台的 Release 附件是否已发布：
    True=确定存在；False=确定尚未发布(404)；None=网络异常无法判定（不误拦截）。
    """
    v = str(ver or '').strip().lstrip('vV')
    if not v or not _VER_RE.match(v):
        return False
    raw = f'{REPO}/releases/download/v{v}/{asset_name(v, plat)}'
    mirrors = [u for _, u in download_candidates(v, plat)[:2]]

    def _check_raw() -> bool | None:
        try:
            r = core.request('GET', raw, timeout=4, tag='update', follow=False,
                             extra_headers={'Range': 'bytes=0-3'})
            if r.status in (301, 302, 303, 307, 308):
                return True
            if r.status == 404:
                return False
            if r.status in (200, 206) and str(r.body or '').startswith('PK'):
                return True
            return None
        except Exception:                                  # noqa: BLE001
            return None

    tasks = [_check_raw] + [lambda u=u: _probe_asset_mirror(u) for u in mirrors]
    seen_404 = False
    pool = ThreadPoolExecutor(max_workers=len(tasks))
    futs = [pool.submit(fn) for fn in tasks]
    try:
        for fut in as_completed(futs, timeout=4.5):
            try:
                res = fut.result()
            except Exception:                              # noqa: BLE001
                res = None
            if res is True:
                return True
            if res is False:
                seen_404 = True
    except TimeoutError:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return False if seen_404 else None


def _probe_mirror(item: tuple[str, str]) -> tuple[str, float, str]:
    """拉前 128KB 测速，返回 (镜像名, 字节/秒, 错误)。"""
    mirror, url = item
    headers = {
        'User-Agent': 'HFUTone-Updater/1.0',
        'Accept': 'application/octet-stream, */*',
        'Range': f'bytes=0-{_PROBE_BYTES - 1}',
    }
    req = urllib.request.Request(url, headers=headers)
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=_PROBE_TIMEOUT) as resp:
            code = int(getattr(resp, 'status', 200) or 200)
            if code not in (200, 206):
                return mirror, 0.0, f'HTTP {code}'
            head = resp.read(_PROBE_BYTES)
            dt = max(0.001, time.monotonic() - t0)
            if not head:
                return mirror, 0.0, '无数据'
            if not head.startswith(_ZIP_MAGIC):
                return mirror, 0.0, '非安装包'
            return mirror, len(head) / dt, ''
    except urllib.error.HTTPError as exc:
        return mirror, 0.0, f'HTTP {exc.code}'
    except Exception as exc:                           # noqa: BLE001
        return mirror, 0.0, str(exc)[:60]


def _rank_mirrors(ver: str, plat: str) -> list[tuple[str, str]]:
    """下载前并发测速，按实测速度排序；全挂时退回原顺序。"""
    key = f'{ver}:{plat}'
    now = time.time()
    with _speed_lock:
        hit = _speed_cache.get(key)
    if hit and (now - hit[0]) < _SPEED_TTL:
        return list(hit[1])

    cands = list(download_candidates(ver, plat))
    if len(cands) <= 1:
        return cands

    speeds: list[tuple[str, float]] = []
    pool = ThreadPoolExecutor(max_workers=len(cands))
    futs = {pool.submit(_probe_mirror, c): c for c in cands}
    t_start = time.monotonic()
    try:
        for fut in as_completed(futs, timeout=_PROBE_TIMEOUT + 0.5):
            try:
                mirror, spd, err = fut.result()
            except Exception as exc:                 # noqa: BLE001
                mirror, spd, err = futs[fut][0], 0.0, str(exc)[:60]
            if spd > 0:
                speeds.append((mirror, spd))
                # 已有 >=2 个快源，或 2.5 秒后已有可用源，不等死挂的慢镜像
                if len(speeds) >= 2 and (time.monotonic() - t_start) >= 1.2:
                    break
                if len(speeds) >= 1 and (time.monotonic() - t_start) >= 2.5:
                    break
            elif err:
                core.log(f'[更新] 测速跳过 {mirror}：{err}')
    except TimeoutError:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if not speeds:
        core.log('[更新] 全部镜像测速失败，按默认顺序尝试')
        return cands

    by_name = dict(cands)
    speeds.sort(key=lambda x: -x[1])
    ordered = [(m, by_name[m]) for m, _ in speeds]
    seen_m = {m for m, _ in ordered}
    for m, u in cands:
        if m not in seen_m:
            ordered.append((m, u))
    core.log('[更新] 测速排序：' + ', '.join(
        f'{m}={int(s / 1024)}KB/s' for m, s in speeds))
    with _speed_lock:
        _speed_cache[key] = (now, list(ordered))
    return ordered


def _download_worker(ver: str, plat: str, dest: Path) -> None:
    part = dest.with_suffix(dest.suffix + '.part')
    # 残留的 .part 只有在文件头是 ZIP 时才允许续传；错误页残留直接丢掉
    if part.exists() and not _has_zip_head(part):
        try:
            part.unlink()
        except OSError:
            pass
    last_err = '所有下载源均不可用'
    not_found_hits = 0
    _set_dl(state='downloading', mirror='', downloaded=0, total=0,
            percent=0, speed=0, error='')
    for mirror, url in _rank_mirrors(ver, plat):
        if _dl_cancel.is_set():
            _set_dl(state='cancelled', speed=0, error='已取消')
            return
        try:
            resume = part.stat().st_size if part.exists() else 0
        except OSError:
            resume = 0
        _set_dl(state='downloading', mirror=mirror, downloaded=resume, total=0,
                percent=0, speed=0, error='')
        try:
            ok, err = _stream_urllib(url, part, mirror, resume)
        except urllib.error.HTTPError as exc:
            ok, err = False, f'HTTP {exc.code}'
        except urllib.error.URLError as exc:
            if 'unknown url type: https' in str(exc):
                ok, err = _stream_curl(url, part, mirror)
            else:
                ok, err = False, str(exc.reason or exc)[:120]
        except Exception as exc:                           # noqa: BLE001
            ok, err = False, str(exc)[:120]

        if _dl_cancel.is_set():
            try:
                if part.exists():
                    part.unlink()
            except OSError:
                pass
            _set_dl(state='cancelled', speed=0, error='已取消')
            return

        if ok:
            try:
                part.replace(dest)
                size = dest.stat().st_size
                _cleanup_old_updates(dest.parent, dest.name)
                _set_dl(state='ready', downloaded=size, total=size,
                        percent=100, speed=0, path=str(dest), error='')
                core.log(f'[更新] 下载完成 {dest.name} ({size} B, 源={mirror})')
                return
            except OSError as exc:
                last_err = f'保存安装包失败：{exc}'
                break
        if '404' in str(err or '') or 'Not Found' in str(err or ''):
            not_found_hits += 1
        last_err = f'{mirror}: {err}'
        core.log(f'[更新] 下载源 {mirror} 失败：{err}')
        if resume == 0 and (
            (mirror == 'github' and not_found_hits >= 1)
            or not_found_hits >= 2
        ):
            last_err = f'v{ver} 的 {dest.name} 尚未发布到 GitHub Release（404），请稍后再试或点左下角前往发布页查看'
            break
        # 保留 .part：下一个镜像用 Range 续传，不从头再来

    _set_dl(state='error', speed=0, error=last_err)


def start_download(ver: str, platform: str = '') -> dict:
    """启动后台下载。若同一版本安装包已存在且有效，直接返回 ready。"""
    v = str(ver or '').strip().lstrip('vV')
    if not v or not _VER_RE.match(v):
        return {'ok': False, 'error': '版本号无效'}
    plat = platform or current_platform()
    name = asset_name(v, plat)
    dest = _download_dir(plat) / name

    with _dl_lock:
        if _dl_state.get('state') == 'downloading':
            return {'ok': True, **dict(_dl_state)}
        if _is_valid_package(dest):
            size = dest.stat().st_size
            _dl_state.update(
                state='ready', version=v, platform=plat, assetName=name,
                downloaded=size, total=size, percent=100, speed=0,
                mirror='local', path=str(dest), error='',
            )
            return {'ok': True, **dict(_dl_state)}

        _dl_cancel.clear()
        _dl_state.update(
            state='downloading', version=v, platform=plat, assetName=name,
            downloaded=0, total=0, percent=0, speed=0,
            mirror='', path=str(dest), error='',
        )
        threading.Thread(
            target=_download_worker, args=(v, plat, dest),
            name='update-download', daemon=True,
        ).start()
        return {'ok': True, **dict(_dl_state)}


def cancel_download() -> dict:
    _dl_cancel.set()
    with _dl_lock:
        if _dl_state.get('state') == 'downloading':
            _dl_state['state'] = 'cancelled'
            _dl_state['speed'] = 0
        return {'ok': True, **dict(_dl_state)}


def open_downloaded() -> dict:
    """打开/定位已下载的安装包：安卓返回安装 scheme，桌面打开资源管理器选中 zip。"""
    st = download_status()
    p = Path(st.get('path') or '')
    if st.get('state') != 'ready' or not p.is_file():
        return {'ok': False, 'error': '还没有已下载完成的安装包'}
    plat = st.get('platform') or current_platform()
    if plat == 'android':
        return {'ok': True, 'platform': 'android',
                'scheme': f'hfutone://install-apk?file={p.name}'}
    try:
        if sys.platform == 'win32':
            subprocess.Popen(['explorer', '/select,', str(p)])
        else:
            subprocess.Popen(['xdg-open', str(p.parent)])
        return {'ok': True, 'platform': 'windows', 'path': str(p)}
    except Exception as exc:                               # noqa: BLE001
        return {'ok': False, 'error': f'打开目录失败：{exc}'}
