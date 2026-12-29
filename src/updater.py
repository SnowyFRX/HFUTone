"""updater.py —— 检查新版本、拉取更新日志、应用内下载安装包。

每个用户在自己的设备上直接查，不经任何中转；也**不碰 api.github.com**
（匿名 60 次/小时/IP，校园网 NAT 后面几十个人共用出口，撑不住）。

检查新版本走三路公开文件（不限流）：
  jsdelivr-main @main/web/version.json（主路：分支内容，发版后 purge 即可刷新）
  jsdelivr      @latest/web/version.json（次路：tag 内容被 jsDelivr 按不可变强缓存）
  atom          GitHub Releases 的 atom feed（最终兜底，超时压短免卡死）

检测到新版时额外从 jsDelivr 拉取 `docs/releases/release-<ver>.md`（兼容旧路径 `docs/release-<ver>.md`）作为完整更新内容；
支持应用内多镜像流式下载安装包（安卓 APK / Windows Win64 zip），
下载前校验 ZIP/APK 魔数（PK\\x03\\x04）与文件大小，防止镜像站返回错误 HTML 页。
"""
from __future__ import annotations

from collections import deque
import hashlib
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
    # 因此优先走 Fastly 节点与多路国内 GitHub raw 加速镜像，再并行竞速 cdn.jsdelivr.net /
    # raw.githubusercontent.com / @latest / atom。
    # @main 反映最新分支版本（发版后 purge 即刷新），@latest 与 atom 反映已发 tag/release。
    ('fastly-main', 'https://fastly.jsdelivr.net/gh/SnowyFRX/HFUTone@main/web/version.json'),
    ('gh-proxy-main', 'https://gh-proxy.com/https://raw.githubusercontent.com/SnowyFRX/HFUTone/main/web/version.json'),
    ('ghfast-main', 'https://ghfast.top/https://raw.githubusercontent.com/SnowyFRX/HFUTone/main/web/version.json'),
    ('ghproxy-net-main', 'https://ghproxy.net/https://raw.githubusercontent.com/SnowyFRX/HFUTone/main/web/version.json'),
    ('jsdelivr-main', 'https://cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@main/web/version.json'),
    ('github-raw-main', 'https://raw.githubusercontent.com/SnowyFRX/HFUTone/main/web/version.json'),
    ('fastly-latest', 'https://fastly.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json'),
    ('jsdelivr', 'https://cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json'),
    ('atom', 'https://github.com/SnowyFRX/HFUTone/releases.atom'),
)
TIMEOUT = 5
ATOM_TIMEOUT = 5               # atom 兜底给足 5 秒，避免刚发版时 CDN 滞后而 atom 还没回来就被截断
CHANGELOG_TIMEOUT = 5
TTL = 30 * 60
REPO = 'https://github.com/SnowyFRX/HFUTone'
REPO_SLUG = 'SnowyFRX/HFUTone'

# 多镜像下载候选（国内加速镜像优先，直连 GitHub 兜底；支持远端 web/mirrors.json 热更新）
DOWNLOAD_MIRRORS = (
    ('gh-proxy', 'https://gh-proxy.com/{url}'),
    ('ghfast', 'https://ghfast.top/{url}'),
    ('ghproxy-net', 'https://ghproxy.net/{url}'),
    ('llkk', 'https://gh.llkk.cc/{url}'),
    ('moeyy', 'https://github.moeyy.xyz/{url}'),
    ('ghproxy', 'https://mirror.ghproxy.com/{url}'),
    ('github', '{url}'),
)

_MIRROR_CONFIG_URLS = (
    f'https://fastly.jsdelivr.net/gh/{REPO_SLUG}@main/web/mirrors.json',
    f'https://cdn.jsdelivr.net/gh/{REPO_SLUG}@main/web/mirrors.json',
)
_MIRROR_TTL = 1800.0
_MIRROR_FAIL_TTL = 180.0
_mirror_cache: tuple[float, list[tuple[str, str]]] | None = None
_mirror_fail_until = 0.0
_mirror_lock = threading.Lock()
_MIRROR_NAME_RE = re.compile(r'^[A-Za-z0-9._-]{1,32}$')
_SHA256_RE = re.compile(r'^[0-9a-fA-F]{64}$')

# 单流慢速切源：连续 8 秒平均低于 120KB/s 就换下一个镜像（已超 95% 时不再折腾换源）
SLOW_WINDOW = 8.0
MIN_AVG_SPEED = 120 * 1024

# 下载前测速：每个镜像并发拉前 384KB，跳过前 64KB 握手/突发缓存，测稳态吞吐；结果缓存 10 分钟
_PROBE_BYTES = 384 * 1024
_PROBE_WARMUP = 64 * 1024
_PROBE_TIMEOUT = 6.0
_SPEED_TTL = 600.0
_speed_cache: dict[str, tuple[float, list[dict]]] = {}
_speed_lock = threading.Lock()

# 多源并发分片下载参数（跨镜像分片调度 + 慢片熔断 + 尾片竞速）
_CHUNK_MIN_TOTAL = 4 * 1024 * 1024     # >=4MB 启用分片并发
_CHUNK_LARGE_THRESHOLD = 80 * 1024 * 1024
_CHUNK_SIZE_SMALL = 2 * 1024 * 1024    # <80MB（如 APK）：2MB/片
_CHUNK_SIZE_LARGE = 4 * 1024 * 1024    # >=80MB（如 Win64）：4MB/片
_MAX_WORKERS = 6                       # 全局最大并发连接数
_CHUNK_SLOW_WINDOW = 6.0               # 单片慢速检测窗口（秒）
_CHUNK_MIN_SPEED = 80 * 1024           # 单片低于 80KB/s 触发换源熔断
_CHUNK_STALL_SPEED = 15 * 1024         # 即使无备用源，低于 15KB/s 也判定卡死重试
_HEDGE_AFTER = 5.0                     # 尾片跑满 5 秒且有更快空闲源时发竞速请求
_MAX_CHUNK_RETRIES = 6

_MIN_PACKAGE_BYTES = 512 * 1024        # 真实 APK / win64.zip 至少数十 MB；<512KB 必为错误页
_ZIP_MAGIC = b'PK\x03\x04'
_VER_RE = re.compile(r'^[0-9A-Za-z._-]{1,32}$')

_dl_lock = threading.RLock()
_dl_cancel = threading.Event()
_dl_gen = 0
_dl_active_cancel: threading.Event | None = None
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


def _parse_mirrors_json(text: str) -> list[tuple[str, str]]:
    """解析并校验远端 mirrors.json，仅接受合法 https 模板（或 github 直连 '{url}'）。"""
    try:
        data = json.loads(text)
    except ValueError:
        return []
    items = data.get('mirrors') if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in items[:16]:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or '').strip()
        tpl = str(item.get('template') or '').strip()
        if not name or name in seen or not _MIRROR_NAME_RE.match(name):
            continue
        if '{url}' not in tpl:
            continue
        if tpl != '{url}' and not tpl.startswith('https://'):
            continue
        seen.add(name)
        out.append((name, tpl))
    if out and 'github' not in seen:
        out.append(('github', '{url}'))
    return out


def _load_remote_mirrors() -> list[tuple[str, str]]:
    """尝试从 jsDelivr 拉取最新 web/mirrors.json（成功缓存 30 分钟，失败冷却 3 分钟），失败静默回退内置列表。"""
    global _mirror_cache, _mirror_fail_until
    now = time.time()
    with _mirror_lock:
        if _mirror_cache and (now - _mirror_cache[0]) < _MIRROR_TTL:
            return list(_mirror_cache[1])
        if now < _mirror_fail_until:
            return list(DOWNLOAD_MIRRORS)
    for url in _MIRROR_CONFIG_URLS:
        try:
            r = core.request('GET', url, timeout=3, tag='update', follow=True,
                             extra_headers={'Accept': 'application/json'})
        except Exception:                                  # noqa: BLE001
            continue
        if r.status == 200 and r.body:
            parsed = _parse_mirrors_json(r.body)
            if parsed:
                with _mirror_lock:
                    _mirror_cache = (now, list(parsed))
                    _mirror_fail_until = 0.0
                return parsed
    with _mirror_lock:
        _mirror_fail_until = time.time() + _MIRROR_FAIL_TTL
    return list(DOWNLOAD_MIRRORS)


def download_candidates(ver: str, platform: str = '',
                        use_remote: bool = False) -> list[tuple[str, str]]:
    """构造某版本某平台的下载候选列表 [(镜像名, 完整URL), ...]。"""
    v = str(ver or '').strip().lstrip('vV')
    name = asset_name(v, platform)
    raw = f'{REPO}/releases/download/v{v}/{name}'
    mirrors = _load_remote_mirrors() if use_remote else list(DOWNLOAD_MIRRORS)
    return [(m, tpl.format(url=raw)) for m, tpl in mirrors]


def local_version(web_dir: Path) -> dict:
    """读随包发布的 version.json（构建时就在 web/ 里）。"""
    try:
        d = json.loads((Path(web_dir) / 'version.json').read_text('utf-8-sig'))
        return {'version': str(d.get('version') or ''),
                'code': int(d.get('code') or 0)}
    except (OSError, ValueError):
        return {'version': '', 'code': 0}


_MIRROR_LABELS = {
    'gh-proxy': 'gh-proxy 镜像',
    'ghfast': 'ghfast 镜像',
    'ghproxy-net': 'ghproxy.net 镜像',
    'llkk': 'llkk 镜像',
    'moeyy': 'moeyy 镜像',
    'ghproxy': 'ghproxy 镜像',
    'github': 'GitHub 直连',
}


def mirror_options(use_remote: bool = False) -> list[dict]:
    """返回可供前端选择的下载线路列表。"""
    mirrors = _load_remote_mirrors() if use_remote else list(DOWNLOAD_MIRRORS)
    return [
        {'id': m, 'label': _MIRROR_LABELS.get(m, m)}
        for m, _ in mirrors
    ]


def _fetch_with_reason(name: str, url: str,
                       nocache: bool = False) -> tuple[dict | None, str]:
    accept = 'application/atom+xml' if name == 'atom' else 'application/json'
    to = ATOM_TIMEOUT if name == 'atom' else TIMEOUT
    extra = {'Accept': accept}
    req_url = url
    if nocache:
        extra['Cache-Control'] = 'no-cache'
        extra['Pragma'] = 'no-cache'
        if 'raw.githubusercontent.com' in url:
            sep = '&' if '?' in url else '?'
            req_url = f'{url}{sep}_t={int(time.time())}'
    r = core.request('GET', req_url, timeout=to, tag='update', follow=True,
                     extra_headers=extra)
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
    """从国内加速源 / jsDelivr 拉取 docs/releases/release-<ver>.md（兼容旧路径 docs/release-<ver>.md）作为完整更新日志；失败返回空串。"""
    v = str(ver or '').strip().lstrip('vV')
    if not v or not _VER_RE.match(v):
        return ''
    raw_new = f'https://raw.githubusercontent.com/{REPO_SLUG}/main/docs/releases/release-{v}.md'
    raw_old = f'https://raw.githubusercontent.com/{REPO_SLUG}/v{v}/docs/release-{v}.md'
    urls = (
        f'https://fastly.jsdelivr.net/gh/{REPO_SLUG}@v{v}/docs/releases/release-{v}.md',
        f'https://gh-proxy.com/{raw_new}',
        f'https://ghfast.top/{raw_new}',
        f'https://cdn.jsdelivr.net/gh/{REPO_SLUG}@v{v}/docs/releases/release-{v}.md',
        f'https://cdn.jsdelivr.net/gh/{REPO_SLUG}@main/docs/releases/release-{v}.md',
        # 兼容历史版本 tag（3.3.8 及更早版本发布说明在 docs/release-<ver>.md）
        f'https://fastly.jsdelivr.net/gh/{REPO_SLUG}@v{v}/docs/release-{v}.md',
        f'https://gh-proxy.com/{raw_old}',
        f'https://cdn.jsdelivr.net/gh/{REPO_SLUG}@v{v}/docs/release-{v}.md',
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
                latest_c = out.get('latest') or cur['version']
                out.setdefault('assetName', asset_name(latest_c, plat))
                cands_c = download_candidates(latest_c, plat)
                out.setdefault('mirrorUrl', cands_c[0][1] if cands_c else '')
                out.setdefault('mirrors', mirror_options(use_remote=False))
                out['download'] = download_status()
                return out
        except (OSError, ValueError):
            pass

    if force:
        # 手动强制刷新时顺带清掉测速缓存与镜像拉取失败冷却，确保不同网络切换后立即重新探测
        with _speed_lock:
            _speed_cache.clear()
        with _mirror_lock:
            global _mirror_fail_until
            _mirror_fail_until = 0.0

    errors: list[str] = []
    seen: list[tuple[str, dict]] = []
    cur_t = ver_tuple(cur['version'])

    # 必须并发查完 @main / @latest / atom，避免仅 @main 领先（如已合入代码但尚未发版）
    # 时误报未发布的版本；再按版本号从高到低筛选，对「仅来自 @main」的高版本先探测
    # 对应 Release 附件是否存在，若返回 404 则自动回退到已发布的次高版本。
    def _probe(item: tuple[str, str]):
        nm, u = item
        try:
            g, why = _fetch_with_reason(nm, u, nocache=force)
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
        # 若检测到比已缓存/已下载但未安装版本更新的版本（如 3.3.3 ready -> 3.3.4 发布），
        # 自动清理旧版本的非下载中状态，绝不让旧版 ready 锁死界面。
        with _dl_lock:
            dl_ver = str(_dl_state.get('version') or '')
            dl_st = str(_dl_state.get('state') or 'idle')
            if dl_ver and dl_st != 'downloading' and ver_tuple(latest_ver) > ver_tuple(dl_ver):
                old_path = Path(str(_dl_state.get('path') or ''))
                expected_name = asset_name(dl_ver, plat)
                safe_dirs = {core.CONFIG_DIR / 'updates'}
                if plat != 'android':
                    safe_dirs.add(Path.home() / 'Downloads')
                if old_path.name == expected_name and old_path.parent in safe_dirs:
                    for p in (old_path, old_path.with_suffix(old_path.suffix + '.part'),
                              old_path.with_suffix(old_path.suffix + '.part.meta')):
                        try:
                            if p.is_file():
                                p.unlink()
                        except OSError:
                            pass
                _dl_state.update(
                    state='idle', version='', platform=plat, assetName='',
                    downloaded=0, total=0, percent=0, speed=0,
                    mirror='', path='', error='',
                )

    cands = download_candidates(latest_ver, plat)
    out = {
        'ok': True,
        'current': cur['version'],
        'latest': latest_ver,
        'hasNew': has_new,
        'stale': stale,
        'release': got.get('release') or f'{REPO}/releases/tag/v{latest_ver}',
        'mirrorUrl': cands[0][1] if cands else '',
        'mirrors': mirror_options(use_remote=False),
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


def _set_dl(gen: int | None = None, **kw) -> bool:
    with _dl_lock:
        if gen is not None and gen != _dl_gen:
            return False
        _dl_state.update(kw)
        return True


def _is_current_gen(gen: int | None) -> bool:
    """仅当任务仍属当前代次（未被新任务替换）时才允许删改共享 .part/.meta 文件。"""
    if gen is None:
        return True
    with _dl_lock:
        return gen == _dl_gen


def _is_cancelled(cancel_ev: threading.Event | None = None,
                  gen: int | None = None) -> bool:
    if cancel_ev is not None and cancel_ev.is_set():
        return True
    if cancel_ev is None and _dl_cancel.is_set():
        return True
    if gen is not None:
        with _dl_lock:
            if gen != _dl_gen:
                return True
    return False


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


def _parse_content_range_total(header: str) -> int:
    """从 Content-Range: bytes 0-123/456789 解析总字节数，解析不到返回 0。"""
    s = str(header or '').strip()
    if '/' not in s:
        return 0
    tail = s.rsplit('/', 1)[-1].strip()
    return int(tail) if tail.isdigit() else 0


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        while True:
            buf = f.read(262144)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _parse_sha256sums(text: str, target_name: str) -> str:
    """从标准 SHA256SUMS.txt 文本中提取目标资产的 64 位十六进制 SHA-256。"""
    want = str(target_name or '').strip()
    if not text or not want:
        return ''
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, fname = parts[0].strip(), parts[1].strip().lstrip('*')
        if not _SHA256_RE.match(digest):
            continue
        if fname == want or fname.rsplit('/', 1)[-1] == want:
            return digest.lower()
    return ''


def _fetch_expected_sha256(ver: str, plat: str,
                           ranked: list[dict] | None = None) -> str:
    """从 Release 的 SHA256SUMS.txt 并发拉取目标安装包的期望 SHA-256；旧版无校验文件时返回空串。"""
    v = str(ver or '').strip().lstrip('vV')
    target = asset_name(v, plat)
    if not v or not target:
        return ''
    raw_url = f'{REPO}/releases/download/v{v}/SHA256SUMS.txt'
    urls: list[str] = []
    seen: set[str] = set()
    if ranked:
        for item in ranked[:3]:
            u = str(item.get('url') or '')
            if target in u:
                cand = u.replace(target, 'SHA256SUMS.txt')
                if cand not in seen:
                    seen.add(cand)
                    urls.append(cand)
    for _, tpl in _load_remote_mirrors():
        if len(urls) >= 3:
            break
        cand = tpl.format(url=raw_url)
        if cand not in seen:
            seen.add(cand)
            urls.append(cand)
    if raw_url not in seen:
        urls.append(raw_url)

    def _get(u: str) -> str:
        try:
            req = urllib.request.Request(u, headers={
                'User-Agent': 'HFUTone-Updater/1.0',
                'Accept': 'text/plain, */*',
            })
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                if int(getattr(resp, 'status', 200) or 200) != 200:
                    return ''
                body = resp.read(16384).decode('utf-8', 'replace')
                return _parse_sha256sums(body, target)
        except Exception:                                  # noqa: BLE001
            return ''

    pool = ThreadPoolExecutor(max_workers=len(urls))
    futs = [pool.submit(_get, u) for u in urls]
    try:
        for fut in as_completed(futs, timeout=4.5):
            try:
                got = fut.result()
            except Exception:                              # noqa: BLE001
                got = ''
            if got:
                return got
    except TimeoutError:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return ''


def _stream_urllib(url: str, part: Path, mirror: str,
                   resume: int = 0,
                   cancel_ev: threading.Event | None = None,
                   gen: int | None = None) -> tuple[bool, str]:
    """流式下载；支持 Range 续传，连续 8 秒平均低于 120KB/s 就主动放弃换源。"""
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
                if _is_cancelled(cancel_ev, gen):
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
                    _set_dl(gen=gen, downloaded=downloaded, total=total,
                            percent=min(99, pct), speed=spd, mirror=mirror)
                    last_tick = now
                    last_bytes = downloaded
                if now - slow_at >= SLOW_WINDOW:
                    avg = (downloaded - slow_bytes) / max(0.1, now - slow_at)
                    if avg < MIN_AVG_SPEED and (not total or downloaded < total * 0.95):
                        return False, f'速度过慢（{int(avg / 1024)} KB/s），换源'
                    slow_at = now
                    slow_bytes = downloaded
        if total and downloaded < total:
            return False, f'下载不完整（{downloaded}/{total}）'
    if not _is_valid_package(part):
        return False, '校验失败（不是有效的安装包）'
    return True, ''


def _stream_curl(url: str, part: Path, mirror: str,
                 cancel_ev: threading.Event | None = None,
                 gen: int | None = None) -> tuple[bool, str]:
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
        if _is_cancelled(cancel_ev, gen):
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
            _set_dl(gen=gen, downloaded=cur, speed=spd, mirror=mirror)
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

    tasks: list[tuple[str, object]] = [('raw', _check_raw)] + [
        (f'mirror-{idx}', lambda u=u: _probe_asset_mirror(u))
        for idx, u in enumerate(mirrors)
    ]
    raw_404 = False
    mirror_404 = 0
    pool = ThreadPoolExecutor(max_workers=len(tasks))
    futs = {pool.submit(fn): tag for tag, fn in tasks}
    try:
        for fut in as_completed(futs, timeout=4.5):
            tag = futs[fut]
            try:
                res = fut.result()
            except Exception:                              # noqa: BLE001
                res = None
            if res is True:
                return True
            if res is False:
                if tag == 'raw':
                    raw_404 = True
                else:
                    mirror_404 += 1
    except TimeoutError:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    # 仅在 GitHub 源站明确 404 或至少 2 个独立镜像一致返回 404 时才判定尚未发布；
    # 防止单个故障/缓存滞后的镜像 404 把刚发布的新版误杀并回退到旧版本。
    return False if (raw_404 or mirror_404 >= 2) else None


def _probe_mirror_detail(item: tuple[str, str]) -> dict:
    """拉前 384KB 测稳态吞吐并检测 Range 支持与总大小。"""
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
                return {'mirror': mirror, 'url': url, 'speed': 0.0,
                        'supports_range': False, 'total': 0, 'error': f'HTTP {code}'}
            cr = str(resp.headers.get('Content-Range') or '').strip()
            cl_s = str(resp.headers.get('Content-Length') or '').strip()
            total = _parse_content_range_total(cr) if code == 206 else (
                int(cl_s) if cl_s.isdigit() else 0)
            if total and total < _MIN_PACKAGE_BYTES:
                return {'mirror': mirror, 'url': url, 'speed': 0.0,
                        'supports_range': False, 'total': total,
                        'error': f'文件过小（{total} B）'}

            warmup_target = min(_PROBE_WARMUP, _PROBE_BYTES)
            warmup = resp.read(warmup_target)
            if not warmup:
                return {'mirror': mirror, 'url': url, 'speed': 0.0,
                        'supports_range': False, 'total': total, 'error': '无数据'}
            if not warmup.startswith(_ZIP_MAGIC):
                return {'mirror': mirror, 'url': url, 'speed': 0.0,
                        'supports_range': False, 'total': total, 'error': '非安装包'}

            t_body = time.monotonic()
            remain = max(0, _PROBE_BYTES - len(warmup))
            rest = resp.read(remain) if remain > 0 else b''
            t_end = time.monotonic()

            if len(rest) >= 32 * 1024:
                spd = len(rest) / max(0.005, t_end - t_body)
            else:
                spd = (len(warmup) + len(rest)) / max(0.005, t_end - t0)
            supports_range = (
                code == 206
                and cr.lower().startswith('bytes 0-')
                and total >= _MIN_PACKAGE_BYTES
            )
            return {
                'mirror': mirror,
                'url': url,
                'speed': spd,
                'supports_range': supports_range,
                'total': total,
                'error': '',
            }
    except urllib.error.HTTPError as exc:
        return {'mirror': mirror, 'url': url, 'speed': 0.0,
                'supports_range': False, 'total': 0, 'error': f'HTTP {exc.code}'}
    except Exception as exc:                               # noqa: BLE001
        return {'mirror': mirror, 'url': url, 'speed': 0.0,
                'supports_range': False, 'total': 0, 'error': str(exc)[:60]}


def _probe_mirror(item: tuple[str, str]) -> tuple[str, float, str]:
    """兼容接口：返回 (镜像名, 字节/秒, 错误)。"""
    d = _probe_mirror_detail(item)
    return d['mirror'], float(d['speed']), str(d['error'])


def _rank_mirrors_detailed(ver: str, plat: str,
                           use_remote: bool = True) -> list[dict]:
    """下载前并发测速，返回按稳态速度排序的镜像元数据列表。"""
    key = f'{ver}:{plat}'
    now = time.time()
    with _speed_lock:
        hit = _speed_cache.get(key)
    if hit and (now - hit[0]) < _SPEED_TTL:
        return [dict(x) for x in hit[1]]

    cands = list(download_candidates(ver, plat, use_remote=use_remote))
    if not cands:
        return []
    if len(cands) == 1:
        d = _probe_mirror_detail(cands[0])
        return [d]

    healthy: list[dict] = []
    errors_by_m: dict[str, str] = {}
    pool = ThreadPoolExecutor(max_workers=len(cands))
    futs = {pool.submit(_probe_mirror_detail, c): c for c in cands}
    t_start = time.monotonic()
    try:
        for fut in as_completed(futs, timeout=_PROBE_TIMEOUT + 0.5):
            c = futs[fut]
            try:
                d = fut.result()
            except Exception as exc:                       # noqa: BLE001
                d = {'mirror': c[0], 'url': c[1], 'speed': 0.0,
                     'supports_range': False, 'total': 0, 'error': str(exc)[:60]}
            if d['speed'] > 0:
                healthy.append(d)
                elapsed = time.monotonic() - t_start
                # 至少等 2 秒收齐 >=3 个快源（给直连 github 等高带宽源机会），或 3.5 秒后已有可用源即出发
                if len(healthy) >= 3 and elapsed >= 2.0:
                    break
                if len(healthy) >= 1 and elapsed >= 3.5:
                    break
            elif d.get('error'):
                errors_by_m[d['mirror']] = d['error']
                core.log(f'[更新] 测速跳过 {d["mirror"]}：{d["error"]}')
    except TimeoutError:
        pass
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    if not healthy:
        core.log('[更新] 全部镜像测速失败，按默认顺序尝试')
        return [{'mirror': m, 'url': u, 'speed': 0.0, 'supports_range': False,
                 'total': 0, 'error': errors_by_m.get(m, '')} for m, u in cands]

    healthy.sort(key=lambda x: -x['speed'])
    seen_m = {d['mirror'] for d in healthy}
    ordered = list(healthy)
    for m, u in cands:
        if m not in seen_m:
            ordered.append({'mirror': m, 'url': u, 'speed': 0.0,
                            'supports_range': False, 'total': 0,
                            'error': errors_by_m.get(m, '')})
    core.log('[更新] 测速排序：' + ', '.join(
        f'{d["mirror"]}={int(d["speed"] / 1024)}KB/s'
        + ('(Range)' if d.get('supports_range') else '')
        for d in healthy))
    with _speed_lock:
        _speed_cache[key] = (now, [dict(x) for x in ordered])
    return ordered


def _rank_mirrors(ver: str, plat: str) -> list[tuple[str, str]]:
    """兼容接口：返回排序后的 [(镜像名, URL), ...]。"""
    return [(d['mirror'], d['url']) for d in _rank_mirrors_detailed(ver, plat, use_remote=True)]


def _load_chunk_meta(meta_path: Path, ver: str, total: int,
                     chunk_size: int, num_chunks: int,
                     part: Path) -> set[int]:
    """读取上次分片下载进度；版本、大小、文件头完全一致才复用。"""
    try:
        if not (meta_path.is_file() and part.is_file()):
            return set()
        if part.stat().st_size != total:
            return set()
        d = json.loads(meta_path.read_text('utf-8'))
        if (str(d.get('version') or '') != ver
                or int(d.get('total') or 0) != total
                or int(d.get('chunk_size') or 0) != chunk_size):
            return set()
        done = {int(i) for i in (d.get('done') or [])
                if isinstance(i, int) and 0 <= i < num_chunks}
        if 0 in done and not _has_zip_head(part):
            return set()
        return done
    except (OSError, ValueError, TypeError):
        return set()


def _save_chunk_meta(meta_path: Path, ver: str, total: int,
                     chunk_size: int, done) -> None:
    try:
        payload = json.dumps({
            'version': ver,
            'total': total,
            'chunk_size': chunk_size,
            'done': sorted(done),
        })
        tmp = meta_path.with_suffix(meta_path.suffix + '.tmp')
        tmp.write_text(payload, 'utf-8')
        tmp.replace(meta_path)
    except OSError:
        pass


def _download_chunked(ver: str, part: Path, total_size: int,
                      range_mirrors: list[dict],
                      expected_sha256: str = '',
                      cancel_ev: threading.Event | None = None,
                      gen: int | None = None) -> tuple[bool, str, bool]:
    """多源并发 Range 分片下载（跨镜像调度 + 慢片熔断 + 尾片竞速 + 分片级断点续传）。

    返回 (ok, error_msg, has_saved_chunks)。
    """
    meta_path = part.with_suffix(part.suffix + '.meta')
    chunk_size = (_CHUNK_SIZE_LARGE if total_size >= _CHUNK_LARGE_THRESHOLD
                  else _CHUNK_SIZE_SMALL)
    num_chunks = (total_size + chunk_size - 1) // chunk_size

    def _chunk_bounds(idx: int) -> tuple[int, int]:
        start = idx * chunk_size
        end = min(total_size, start + chunk_size) - 1
        return start, end

    def _chunk_len(idx: int) -> int:
        s, e = _chunk_bounds(idx)
        return e - s + 1

    done_set = _load_chunk_meta(meta_path, ver, total_size, chunk_size, num_chunks, part)
    if not done_set:
        try:
            with part.open('wb') as f:
                f.truncate(total_size)
            _save_chunk_meta(meta_path, ver, total_size, chunk_size, done_set)
        except OSError as exc:
            return False, f'初始化临时文件失败：{exc}', False

    pending = deque(i for i in range(num_chunks) if i not in done_set)
    if not pending:
        if _is_valid_package(part) and (
            not expected_sha256 or _sha256_file(part).lower() == expected_sha256.lower()
        ):
            try:
                meta_path.unlink(missing_ok=True)
            except OSError:
                pass
            return True, '', True
        done_set.clear()
        pending = deque(range(num_chunks))

    # 镜像状态池：优先并发使用前 3 个健康镜像，其余作为热备
    mirrors: list[dict] = []
    for d in range_mirrors:
        mirrors.append({
            'name': d['mirror'],
            'url': d['url'],
            'speed': max(float(d.get('speed') or 0.0), 100 * 1024.0),
            'active': 0,
            'cooldown_until': 0.0,
            'fails': 0,
            'not_found': False,
        })

    max_per_mirror = 4 if len(mirrors) == 1 else 2
    worker_count = min(_MAX_WORKERS, max(1, len(mirrors) * max_per_mirror),
                       max(1, len(pending)))

    state_lock = threading.Lock()
    file_lock = threading.Lock()
    in_flight: dict[int, list[dict]] = {}
    chunk_retries: dict[int, int] = {}
    rx_samples: deque[tuple[float, int]] = deque()
    rx_total = 0
    last_report = 0.0
    last_meta_save = time.monotonic()
    unsaved_chunks = 0
    fatal_err: list[str] = []

    def _active_label() -> str:
        active_names = [m['name'] for m in mirrors if m['active'] > 0]
        if not active_names:
            active_names = [m['name'] for m in mirrors[:2] if not m['not_found']]
        label = '+'.join(active_names[:2]) if active_names else 'mirror'
        total_act = sum(m['active'] for m in mirrors)
        if total_act > 1:
            return f'{label} ({total_act}线程)'
        return label

    def _report_progress(force: bool = False) -> None:
        nonlocal last_report
        now = time.monotonic()
        if not force and (now - last_report) < 0.25:
            return
        last_report = now
        while rx_samples and (now - rx_samples[0][0]) > 1.5:
            rx_samples.popleft()
        spd = 0
        if len(rx_samples) >= 2:
            dt = max(0.1, rx_samples[-1][0] - rx_samples[0][0])
            spd = int(max(0, rx_samples[-1][1] - rx_samples[0][1]) / dt)
        done_bytes = sum(_chunk_len(i) for i in done_set)
        fly_bytes = sum(
            max((a['bytes'] for a in attempts), default=0)
            for cid, attempts in in_flight.items() if cid not in done_set
        )
        downloaded = min(total_size, done_bytes + fly_bytes)
        pct = min(99, int(downloaded * 100 / total_size)) if total_size > 0 else 0
        _set_dl(gen=gen, downloaded=downloaded, total=total_size,
                percent=pct, speed=spd, mirror=_active_label())

    def _has_other_healthy_mirror(cur_name: str, now: float) -> bool:
        return any(
            m['name'] != cur_name and not m['not_found']
            and m['fails'] < 4 and now >= m['cooldown_until']
            for m in mirrors
        )

    def _pick_mirror(now: float, exclude: set[str] | None = None) -> dict | None:
        excl = exclude or set()
        avail = [
            m for m in mirrors
            if m['name'] not in excl and not m['not_found']
            and m['active'] < max_per_mirror and now >= m['cooldown_until']
        ]
        if avail:
            avail.sort(key=lambda m: (-m['speed'], m['active']))
            return avail[0]
        # 所有非 404 镜像都在冷却时，挑最早解冻且未彻底死掉的兜底
        fallback = [
            m for m in mirrors
            if m['name'] not in excl and not m['not_found']
            and m['active'] < max_per_mirror and m['fails'] < 5
        ]
        if fallback:
            fallback.sort(key=lambda m: (m['cooldown_until'], -m['speed']))
            return fallback[0]
        return None

    def _acquire_task() -> tuple[int, dict, dict] | None:
        """在 state_lock 下领取一个待下分片或尾片竞速任务。"""
        now = time.monotonic()
        if pending:
            m = _pick_mirror(now)
            if m is None:
                return None
            cid = pending.popleft()
            m['active'] += 1
            att = {'mirror': m['name'], 'started': now, 'bytes': 0,
                   'abort': threading.Event()}
            in_flight.setdefault(cid, []).append(att)
            return cid, m, att
        # 尾片竞速：没有未分配分片时，若某分片在慢源上跑满 _HEDGE_AFTER 秒且有更快空闲源，发备份请求
        for cid, attempts in list(in_flight.items()):
            if cid in done_set or len(attempts) >= 2:
                continue
            a0 = attempts[0]
            if (now - a0['started']) < _HEDGE_AFTER:
                continue
            excl = {a['mirror'] for a in attempts}
            m = _pick_mirror(now, exclude=excl)
            if m is not None:
                m['active'] += 1
                att = {'mirror': m['name'], 'started': now, 'bytes': 0,
                       'abort': threading.Event()}
                attempts.append(att)
                return cid, m, att
        return None

    def _fetch_one_chunk(cid: int, m: dict, att: dict) -> tuple[bool, bytes, str, float]:
        start, end = _chunk_bounds(cid)
        expected_len = end - start + 1
        headers = {
            'User-Agent': 'HFUTone-Updater/1.0',
            'Accept': 'application/octet-stream, */*',
            'Range': f'bytes={start}-{end}',
        }
        req = urllib.request.Request(m['url'], headers=headers)
        t0 = time.monotonic()
        buf = bytearray()
        slow_at = t0
        slow_bytes = 0
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                code = int(getattr(resp, 'status', 200) or 200)
                if code != 206:
                    return False, b'', f'HTTP {code}（不支持分片）', 0.0
                cr = str(resp.headers.get('Content-Range') or '').strip()
                if not cr.lower().startswith(f'bytes {start}-'):
                    return False, b'', f'Range 偏移不匹配（{cr[:40]}）', 0.0
                cr_total = _parse_content_range_total(cr)
                if cr_total and cr_total != total_size:
                    return False, b'', f'镜像文件大小不一致（{cr_total}!={total_size}）', 0.0

                while len(buf) < expected_len:
                    if _is_cancelled(cancel_ev, gen) or att['abort'].is_set():
                        return False, b'', '已取消', 0.0
                    want = min(65536, expected_len - len(buf))
                    piece = resp.read(want)
                    if not piece:
                        break
                    if cid == 0 and not buf and not piece.startswith(_ZIP_MAGIC):
                        return False, b'', '镜像返回非安装包内容', 0.0
                    buf.extend(piece)
                    now = time.monotonic()
                    with state_lock:
                        att['bytes'] = len(buf)
                        nonlocal rx_total
                        rx_total += len(piece)
                        rx_samples.append((now, rx_total))
                        _report_progress()
                    if (now - slow_at) >= _CHUNK_SLOW_WINDOW:
                        avg = (len(buf) - slow_bytes) / max(0.1, now - slow_at)
                        with state_lock:
                            has_alt = _has_other_healthy_mirror(m['name'], now)
                        if (has_alt and avg < _CHUNK_MIN_SPEED) or avg < _CHUNK_STALL_SPEED:
                            return False, b'', f'分片过慢（{int(avg / 1024)} KB/s）', avg
                        slow_at = now
                        slow_bytes = len(buf)
            if len(buf) != expected_len:
                return False, b'', f'分片不完整（{len(buf)}/{expected_len}）', 0.0
            dt = max(0.01, time.monotonic() - t0)
            return True, bytes(buf), '', len(buf) / dt
        except urllib.error.HTTPError as exc:
            return False, b'', f'HTTP {exc.code}', 0.0
        except Exception as exc:                           # noqa: BLE001
            return False, b'', str(exc)[:100], 0.0

    def _worker_loop() -> None:
        while not _is_cancelled(cancel_ev, gen):
            with state_lock:
                if fatal_err or len(done_set) >= num_chunks:
                    return
                task = _acquire_task()
                if task is None:
                    if not pending and not in_flight:
                        return
            if task is None:
                time.sleep(0.15)
                continue

            cid, m, att = task
            ok, data, err, spd = _fetch_one_chunk(cid, m, att)

            if ok and not _is_cancelled(cancel_ev, gen):
                start, _ = _chunk_bounds(cid)
                written = False
                with file_lock:
                    with state_lock:
                        already = cid in done_set
                    if not already:
                        try:
                            with part.open('r+b') as fp:
                                fp.seek(start)
                                fp.write(data)
                            written = True
                        except OSError as exc:
                            ok = False
                            err = f'写入分片失败：{exc}'
                meta_snap = None
                with state_lock:
                    m['active'] = max(0, m['active'] - 1)
                    if ok:
                        m['fails'] = 0
                        m['speed'] = m['speed'] * 0.6 + spd * 0.4
                        if written:
                            done_set.add(cid)
                            nonlocal unsaved_chunks, last_meta_save
                            unsaved_chunks += 1
                            now_m = time.monotonic()
                            if (unsaved_chunks >= 4
                                    or (now_m - last_meta_save) >= 2.0
                                    or len(done_set) >= num_chunks):
                                meta_snap = sorted(done_set)
                                unsaved_chunks = 0
                                last_meta_save = now_m
                        for other in in_flight.pop(cid, []):
                            other['abort'].set()
                        _report_progress(force=True)
                    else:
                        if cid in in_flight and att in in_flight[cid]:
                            in_flight[cid].remove(att)
                            if not in_flight[cid]:
                                in_flight.pop(cid, None)
                        fatal_err.append(err)
                        return
                if meta_snap is not None:
                    with file_lock:
                        _save_chunk_meta(meta_path, ver, total_size, chunk_size, meta_snap)
            else:
                now = time.monotonic()
                with state_lock:
                    m['active'] = max(0, m['active'] - 1)
                    if cid in in_flight and att in in_flight[cid]:
                        in_flight[cid].remove(att)
                        if not in_flight[cid]:
                            in_flight.pop(cid, None)
                    if _is_cancelled(cancel_ev, gen) or cid in done_set:
                        continue
                    # 记录镜像失败/降权
                    if '404' in err:
                        m['not_found'] = True
                    else:
                        m['fails'] += 1
                        if spd > 0:
                            m['speed'] = min(m['speed'] * 0.5, spd)
                        else:
                            m['speed'] *= 0.4
                        cooldown = 18.0 if m['fails'] < 3 else 60.0
                        m['cooldown_until'] = now + cooldown
                    # 若该分片没有其他在途竞速请求，重新入队重试
                    if cid not in in_flight:
                        retries = chunk_retries.get(cid, 0) + 1
                        chunk_retries[cid] = retries
                        if retries > _MAX_CHUNK_RETRIES or all(
                            x['not_found'] or x['fails'] >= 5 for x in mirrors
                        ):
                            fatal_err.append(f'{m["name"]}: {err}')
                            return
                        pending.appendleft(cid)

    with state_lock:
        _report_progress(force=True)

    threads = [
        threading.Thread(target=_worker_loop, name=f'update-chunk-{i}', daemon=True)
        for i in range(worker_count)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    if _is_cancelled(cancel_ev, gen):
        if _is_current_gen(gen):
            for p in (part, meta_path):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
        return False, '已取消', False

    if fatal_err or len(done_set) < num_chunks:
        if unsaved_chunks > 0 and done_set:
            _save_chunk_meta(meta_path, ver, total_size, chunk_size, done_set)
        reason = fatal_err[0] if fatal_err else f'分片未完成（{len(done_set)}/{num_chunks}）'
        return False, reason, bool(done_set)

    if not _is_valid_package(part):
        try:
            meta_path.unlink(missing_ok=True)
            part.unlink(missing_ok=True)
        except OSError:
            pass
        return False, '校验失败（不是有效的安装包）', False

    if expected_sha256:
        actual = _sha256_file(part)
        if actual.lower() != expected_sha256.lower():
            try:
                meta_path.unlink(missing_ok=True)
                part.unlink(missing_ok=True)
            except OSError:
                pass
            return False, 'SHA-256 校验不匹配', False

    try:
        meta_path.unlink(missing_ok=True)
    except OSError:
        pass
    return True, '', True


def _download_worker(ver: str, plat: str, dest: Path,
                     gen: int | None = None,
                     cancel_ev: threading.Event | None = None,
                     preferred_mirror: str = '') -> None:
    part = dest.with_suffix(dest.suffix + '.part')
    meta_path = part.with_suffix(part.suffix + '.meta')
    # 残留的非分片 .part 只有在文件头是 ZIP 时才允许续传；错误页残留直接丢掉
    if part.exists() and not meta_path.exists() and not _has_zip_head(part):
        try:
            part.unlink()
        except OSError:
            pass
    last_err = '所有下载源均不可用'
    not_found_hits = 0
    _set_dl(gen=gen, state='downloading', mirror=preferred_mirror,
            downloaded=0, total=0, percent=0, speed=0, error='')

    ranked = _rank_mirrors_detailed(ver, plat, use_remote=True)
    if preferred_mirror:
        # 用户手动指定线路时把该线路排到首位，同时保留其他线路兜底
        picked = [d for d in ranked if d.get('mirror') == preferred_mirror]
        others = [d for d in ranked if d.get('mirror') != preferred_mirror]
        if not picked:
            for use_remote in (True, False):
                for m_name, m_url in download_candidates(ver, plat, use_remote=use_remote):
                    if m_name == preferred_mirror:
                        picked = [{'mirror': m_name, 'url': m_url, 'speed': 0.0,
                                   'supports_range': False, 'total': 0, 'error': ''}]
                        break
                if picked:
                    break
        if picked:
            ranked = picked + others

    if _is_cancelled(cancel_ev, gen):
        _set_dl(gen=gen, state='cancelled', speed=0, error='已取消')
        return
    expected_sha256 = _fetch_expected_sha256(ver, plat, ranked)
    if _is_cancelled(cancel_ev, gen):
        _set_dl(gen=gen, state='cancelled', speed=0, error='已取消')
        return
    if expected_sha256:
        core.log(f'[更新] 已获取期望校验和 {dest.name}: {expected_sha256[:12]}…')

    # 自动模式下优先走多源并发分片下载；若用户手动指定了单一线路，先尝试该线路单流（更可控）
    range_mirrors = [] if preferred_mirror else [
        d for d in ranked
        if d.get('supports_range') and int(d.get('total') or 0) >= _CHUNK_MIN_TOTAL
    ]
    if range_mirrors:
        target_total = int(range_mirrors[0]['total'])
        consistent = [d for d in range_mirrors if int(d.get('total') or 0) == target_total]
        ok, err, _had_chunks = _download_chunked(
            ver, part, target_total, consistent,
            expected_sha256=expected_sha256,
            cancel_ev=cancel_ev, gen=gen,
        )
        if _is_cancelled(cancel_ev, gen):
            _set_dl(gen=gen, state='cancelled', speed=0, error='已取消')
            return
        if ok:
            try:
                part.replace(dest)
                size = dest.stat().st_size
                _cleanup_old_updates(dest.parent, dest.name)
                used = '+'.join(d['mirror'] for d in consistent[:3])
                sha_tag = f', sha256={expected_sha256[:12]}' if expected_sha256 else ''
                _set_dl(gen=gen, state='ready', downloaded=size, total=size,
                        percent=100, speed=0, path=str(dest), error='')
                core.log(f'[更新] 分片下载完成 {dest.name} ({size} B, 源={used}{sha_tag})')
                return
            except OSError as exc:
                _set_dl(gen=gen, state='error', speed=0, error=f'保存安装包失败：{exc}')
                return
        last_err = err
        core.log(f'[更新] 多源分片下载中断（{err}），自动清理并切回单流下载')
        if not _is_current_gen(gen):
            return
        for p in (part, meta_path):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    # 回落单流下载前，若存在分片 .meta 说明 .part 是预分配的稀疏/乱序文件，
    # 绝不能按文件体积发 Range 续传（否则会直接 416），必须先清理再从 0 开始单流下载。
    if not _is_current_gen(gen):
        return
    if meta_path.exists():
        for p in (part, meta_path):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    for item in ranked:
        mirror, url = item['mirror'], item['url']
        if _is_cancelled(cancel_ev, gen):
            _set_dl(gen=gen, state='cancelled', speed=0, error='已取消')
            return
        try:
            resume = part.stat().st_size if part.exists() else 0
        except OSError:
            resume = 0
        _set_dl(gen=gen, state='downloading', mirror=mirror, downloaded=resume,
                total=0, percent=0, speed=0, error='')
        try:
            ok, err = _stream_urllib(url, part, mirror, resume,
                                     cancel_ev=cancel_ev, gen=gen)
        except urllib.error.HTTPError as exc:
            ok, err = False, f'HTTP {exc.code}'
        except urllib.error.URLError as exc:
            if 'unknown url type: https' in str(exc):
                ok, err = _stream_curl(url, part, mirror,
                                       cancel_ev=cancel_ev, gen=gen)
            else:
                ok, err = False, str(exc.reason or exc)[:120]
        except Exception as exc:                           # noqa: BLE001
            ok, err = False, str(exc)[:120]

        if _is_cancelled(cancel_ev, gen):
            if _is_current_gen(gen):
                try:
                    if part.exists():
                        part.unlink()
                except OSError:
                    pass
            _set_dl(gen=gen, state='cancelled', speed=0, error='已取消')
            return

        if ok and expected_sha256:
            actual_sha = _sha256_file(part)
            if actual_sha.lower() != expected_sha256.lower():
                ok = False
                err = 'SHA-256 校验不匹配'
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass
        if ok:
            try:
                part.replace(dest)
                size = dest.stat().st_size
                _cleanup_old_updates(dest.parent, dest.name)
                sha_tag = f', sha256={expected_sha256[:12]}' if expected_sha256 else ''
                _set_dl(gen=gen, state='ready', downloaded=size, total=size,
                        percent=100, speed=0, path=str(dest), error='')
                core.log(f'[更新] 下载完成 {dest.name} ({size} B, 源={mirror}{sha_tag})')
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

    _set_dl(gen=gen, state='error', speed=0, error=last_err)


def start_download(ver: str, platform: str = '',
                   force: bool = False, mirror: str = '') -> dict:
    """启动后台下载。

    - force=True：强制删除本地已缓存包和分片，清空测速缓存并重新下载；
    - mirror：可选指定优先镜像名（如 gh-proxy / ghfast / github），留空则自动测速多源分片；
    - 正在下载旧版本时发起新版本下载，会自动取消旧任务并启动新任务，互不覆盖状态。
    """
    global _dl_gen, _dl_active_cancel
    v = str(ver or '').strip().lstrip('vV')
    if not v or not _VER_RE.match(v):
        return {'ok': False, 'error': '版本号无效'}
    pref_mirror = str(mirror or '').strip()
    if pref_mirror and not _MIRROR_NAME_RE.match(pref_mirror):
        pref_mirror = ''
    plat = platform or current_platform()
    name = asset_name(v, plat)
    dest = _download_dir(plat) / name
    part = dest.with_suffix(dest.suffix + '.part')
    meta_path = part.with_suffix(part.suffix + '.meta')

    with _dl_lock:
        if _dl_state.get('state') == 'downloading':
            same_job = (
                not force
                and _dl_state.get('version') == v
                and _dl_state.get('platform') == plat
                and (not pref_mirror or _dl_state.get('mirror') == pref_mirror)
            )
            if same_job:
                return {'ok': True, **dict(_dl_state)}
            # 切换版本 / 强制重下 / 切换线路：先中断旧任务
            if _dl_active_cancel is not None:
                _dl_active_cancel.set()

        if force:
            for p in (dest, part, meta_path):
                try:
                    if p.is_file():
                        p.unlink()
                except OSError:
                    pass
            with _speed_lock:
                _speed_cache.pop(f'{v}:{plat}', None)

        if (not force) and _is_valid_package(dest):
            size = dest.stat().st_size
            _dl_gen += 1
            _dl_active_cancel = None
            _dl_state.update(
                state='ready', version=v, platform=plat, assetName=name,
                downloaded=size, total=size, percent=100, speed=0,
                mirror='local', path=str(dest), error='',
            )
            return {'ok': True, **dict(_dl_state)}

        _dl_cancel.clear()
        _dl_gen += 1
        gen = _dl_gen
        cancel_ev = threading.Event()
        _dl_active_cancel = cancel_ev
        _dl_state.update(
            state='downloading', version=v, platform=plat, assetName=name,
            downloaded=0, total=0, percent=0, speed=0,
            mirror=pref_mirror, path=str(dest), error='',
        )
        threading.Thread(
            target=_download_worker,
            args=(v, plat, dest, gen, cancel_ev, pref_mirror),
            name='update-download', daemon=True,
        ).start()
        return {'ok': True, **dict(_dl_state)}


def cancel_download() -> dict:
    global _dl_active_cancel
    _dl_cancel.set()
    with _dl_lock:
        if _dl_active_cancel is not None:
            _dl_active_cancel.set()
        if _dl_state.get('state') == 'downloading':
            _dl_state['state'] = 'cancelled'
            _dl_state['speed'] = 0
        return {'ok': True, **dict(_dl_state)}


def reset_download(delete_file: bool = True) -> dict:
    """放弃当前已下载/中断的安装包并复位为 idle，解除「已下载未安装」对更新流程的锁定。"""
    global _dl_gen, _dl_active_cancel
    _dl_cancel.set()
    with _dl_lock:
        if _dl_active_cancel is not None:
            _dl_active_cancel.set()
        _dl_active_cancel = None
        _dl_gen += 1
        cur_path = str(_dl_state.get('path') or '').strip()
        if delete_file and cur_path:
            p = Path(cur_path)
            if p.suffix.lower() in ('.apk', '.zip'):
                for target in (p, p.with_suffix(p.suffix + '.part'),
                               p.with_suffix(p.suffix + '.part.meta')):
                    try:
                        if target.is_file():
                            target.unlink()
                    except OSError:
                        pass
        _dl_state.update(
            state='idle', version='', platform=_dl_state.get('platform') or current_platform(),
            assetName='', downloaded=0, total=0, percent=0, speed=0,
            mirror='', path='', error='',
        )
        with _speed_lock:
            _speed_cache.clear()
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
