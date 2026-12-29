#!/usr/bin/env python3
"""一键发版：校验版本与远端提交、建/更新 GitHub Release、传附件并核对、purge jsDelivr、回读验收。

token 不写进仓库，按顺序找：
  1. 环境变量 HFUTONE_GH_TOKEN
  2. D:/hfutone-secret/hfutone-gh-token
  3. ~/.dsh/hfutone-gh-token

用法：
  python tools/release.py                     # 用 gradle 里的版本号，传默认产物
  python tools/release.py --tag v1.6.1 --notes docs/releases/release-1.6.1.md
  python tools/release.py --replace v1.6.1    # 替换旧 release 页面（保留 tag）
  python tools/release.py --dry-run           # 只做本地校验并预览，不读 token 不动远端
  python tools/release.py --skip-purge        # 不刷新 CDN（补传附件等场景可配 --skip-cdn-verify）
  python tools/release.py --skip-cdn-verify   # 跳过发布后 jsDelivr version.json 回读验收
  python tools/release.py --backfill --tag v3.3.5 --asset HFUTone-3.3.5-win64.zip
                                              # 历史版本补传附件：只更新已有 Release 附件，不改正文/latest，不 purge/回读

退出码：0=通过，2=附件校验失败，3=CDN 回读未通过，4=版本/参数不一致，5=远端提交或 tag 校验未通过。

产物默认：
  android/app/build/outputs/apk/release/app-release.apk -> HFUTone-<ver>.apk
  HFUTone-<ver>-win64.zip
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
REPO = 'SnowyFRX/HFUTone'
API = 'https://api.github.com'
UPLOADS = 'https://uploads.github.com'
TOKEN_CANDIDATES = [
    Path('D:/hfutone-secret/hfutone-gh-token'),
    Path.home() / '.dsh' / 'hfutone-gh-token',
]


def token() -> str:
    env = (os.environ.get('HFUTONE_GH_TOKEN') or '').strip()
    if env:
        return env
    for p in TOKEN_CANDIDATES:
        try:
            s = p.read_text('utf-8').strip()
        except OSError:
            continue
        if s:
            return s
    raise SystemExit('没找到 token：设 HFUTONE_GH_TOKEN，或写进 D:/hfutone-secret/hfutone-gh-token')


def _strip_gradle_comments(text: str) -> str:
    """剔除 Groovy // 行注释与 /* ... */ 块注释（保留字符串字面量），避免误匹配注释里的旧版本号。"""
    pattern = re.compile(r"""('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")|//[^\n]*|/\*[\s\S]*?\*/""")
    return pattern.sub(lambda m: m.group(1) if m.group(1) is not None else ' ', text)


def _strict_positive_int(val) -> int:
    """严格解析正整数：拒绝 bool、float、负数与非纯十进制字符串。"""
    if isinstance(val, bool):
        return 0
    if isinstance(val, int):
        return val if val > 0 else 0
    if isinstance(val, str):
        s = val.strip()
        if s.isascii() and s.isdigit():
            n = int(s)
            return n if n > 0 else 0
    return 0


def _read_gradle_meta() -> tuple[str, int]:
    """从 android/app/build.gradle 读取有效的 (versionName, versionCode)。"""
    gradle = HERE / 'android' / 'app' / 'build.gradle'
    try:
        clean = _strip_gradle_comments(gradle.read_text('utf-8'))
    except OSError:
        return '', 0
    m_ver = re.search(r"""\bversionName\s+['"]([^'"]+)['"]""", clean)
    m_code = re.search(r"""\bversionCode\s+(\d+)(?=\s|;|//|/\*|$)""", clean)
    g_ver = m_ver.group(1).strip() if m_ver else ''
    g_code = _strict_positive_int(m_code.group(1)) if m_code else 0
    return g_ver, g_code


def version() -> str:
    ver, _ = _read_gradle_meta()
    if ver:
        return ver
    raise SystemExit('读不到 versionName')


def _curl_call(method: str, url: str, body=None, token_: str = '',
               raw: bytes | None = None):
    """兜底：当本机 Python 缺少 _ssl 时改走系统 curl 调 GitHub API。"""
    cmd = [
        'curl', '-sS', '-X', method,
        '-w', '\n%{http_code}',
        '-H', 'Authorization: Bearer ' + token_,
        '-H', 'Accept: application/vnd.github+json',
        '-H', 'User-Agent: HFUTone-Release',
    ]
    inp = None
    if body is not None:
        cmd += ['-H', 'Content-Type: application/json; charset=utf-8', '--data-binary', '@-']
        inp = json.dumps(body, ensure_ascii=False).encode('utf-8')
    elif raw is not None:
        cmd += ['-H', 'Content-Type: application/octet-stream', '--data-binary', '@-']
        inp = raw
    cmd.append(url)
    out = subprocess.run(cmd, input=inp, capture_output=True)
    if out.returncode != 0:
        raise SystemExit(f'{method} {url} -> curl 失败：{out.stderr.decode("utf-8", "replace")[:200]}')
    text = out.stdout.decode('utf-8', 'replace')
    body_s, _, code_s = text.rpartition('\n')
    try:
        code = int(code_s.strip())
    except ValueError:
        code = 0
    if code >= 400 or code == 0:
        raise SystemExit(f'{method} {url} -> {code} {body_s[:300]}')
    return json.loads(body_s) if body_s.strip() else {}


def call(method: str, path: str, body=None, token_: str = '', raw: bytes | None = None):
    url = path if path.startswith('http') else API + path
    req = urllib.request.Request(url, method=method)
    req.add_header('Authorization', 'Bearer ' + token_)
    req.add_header('Accept', 'application/vnd.github+json')
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        req.add_header('Content-Type', 'application/json; charset=utf-8')
        req.data = data
    elif raw is not None:
        req.add_header('Content-Type', 'application/octet-stream')
        req.data = raw
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode('utf-8') or '{}')
    except urllib.error.HTTPError as e:
        detail = e.read().decode('utf-8', 'replace')[:300]
        raise SystemExit(f'{method} {url} -> {e.code} {detail}')
    except urllib.error.URLError as e:
        if 'unknown url type: https' in str(e):
            return _curl_call(method, url, body=body, token_=token_, raw=raw)
        raise SystemExit(f'{method} {url} -> {e}')


def find_release(tag: str, tok: str) -> dict | None:
    try:
        return call('GET', f'/repos/{REPO}/releases/tags/{tag}', token_=tok)
    except SystemExit as e:
        if '404' in str(e):
            return None
        raise


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        while True:
            buf = f.read(262144)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def upload_asset(release_id: int, path: Path, name: str, tok: str) -> dict:
    # 大文件走 curl 流式上传，别把 250MB 读进内存；强制校验 HTTP 2xx 与 state==uploaded
    cmd = [
        'curl', '-sS', '--max-time', '600', '-X', 'POST',
        '-w', '\n%{http_code}',
        '-H', f'Authorization: Bearer {tok}',
        '-H', 'Content-Type: application/octet-stream',
        '--data-binary', f'@{path}',
        f'{UPLOADS}/repos/{REPO}/releases/{release_id}/assets?name={urllib.parse.quote(name)}',
    ]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True,
                             encoding='utf-8', errors='replace', timeout=620)
    except (OSError, subprocess.SubprocessError) as e:
        raise SystemExit(f'上传 {name} 执行失败：{e}')
    if out.returncode != 0:
        raise SystemExit(f'上传 {name} 失败：{out.stderr[:300]}')
    body_s, _, code_s = (out.stdout or '').rpartition('\n')
    try:
        http_code = int(code_s.strip())
    except ValueError:
        http_code = 0
    if not (200 <= http_code < 300):
        raise SystemExit(f'上传 {name} 返回 HTTP {http_code}：{body_s[:300]}')
    try:
        got = json.loads(body_s)
    except ValueError:
        raise SystemExit(f'上传 {name} 返回看不懂：{body_s[:200]}')
    if not isinstance(got, dict) or got.get('state') != 'uploaded':
        raise SystemExit(f'上传 {name} 未完成：state={got.get("state") if isinstance(got, dict) else "?"} {body_s[:200]}')
    return got


def purge() -> None:
    for url in (
        f'https://purge.jsdelivr.net/gh/{REPO}@latest/web/version.json',
        f'https://purge.jsdelivr.net/gh/{REPO}@main/web/version.json',
        f'https://purge.jsdelivr.net/gh/{REPO}@main/web/mirrors.json',
    ):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                body = json.loads(r.read().decode('utf-8') or '{}')
            print(f'  purge {url.split("@")[1].split("/")[0]}: {body.get("status")}')
        except Exception:                                  # noqa: BLE001
            out = subprocess.run(['curl', '-sS', '--max-time', '30', url],
                                 capture_output=True, text=True,
                                 encoding='utf-8', errors='replace')
            try:
                body = json.loads(out.stdout or '{}')
                print(f'  purge {url.split("@")[1].split("/")[0]}: {body.get("status")}')
            except ValueError:
                print(f'  purge 失败 {url}: {out.stderr[:120]}')


# 主校验 cdn.jsdelivr.net 的 @latest/@main 裸 URL（与客户端请求路径一致且不加随机 query——
# 带随机 query 会被 CDN 当成另一个缓存键直接回源，测出「新版」而裸 URL 仍卡在旧缓存，等于假阳性验收）。
# 注：src/updater.py 还会优先尝试 fastly.jsdelivr.net 与国内镜像，如需一并强门禁可后续扩展。
CDN_CHECK_URLS = {
    '@latest': f'https://cdn.jsdelivr.net/gh/{REPO}@latest/web/version.json',
    '@main': f'https://cdn.jsdelivr.net/gh/{REPO}@main/web/version.json',
}


def expected_version_code() -> int:
    """从 android/app/build.gradle 读当前发版的 versionCode（与 version() 同源），用于与线上回读比对。"""
    _, code = _read_gradle_meta()
    return code


def check_version_consistency() -> list[str]:
    """发版前强校验 android/app/build.gradle 与 web/version.json 的 version/code 四项一致。"""
    errs: list[str] = []
    gradle_path = HERE / 'android' / 'app' / 'build.gradle'
    if not gradle_path.is_file():
        return [f'读不到 {gradle_path}']
    g_ver, g_code = _read_gradle_meta()
    if not g_ver:
        errs.append('build.gradle 缺少 versionName')
    if g_code <= 0:
        errs.append('build.gradle 缺少合法 versionCode')

    vjson_path = HERE / 'web' / 'version.json'
    try:
        vdata = json.loads(vjson_path.read_text('utf-8-sig'))
        if not isinstance(vdata, dict):
            raise ValueError('根节点不是 JSON 对象')
    except (OSError, ValueError) as e:
        errs.append(f'读取 web/version.json 失败：{e}')
        return errs
    w_ver = str(vdata.get('version') or '').strip()
    w_code = _strict_positive_int(vdata.get('code'))
    if not w_ver:
        errs.append('web/version.json 缺少 version')
    if w_code <= 0:
        errs.append('web/version.json 缺少合法正整数 code')
    if g_ver and w_ver and g_ver != w_ver:
        errs.append(f'版本号不一致：build.gradle={g_ver} != web/version.json={w_ver}')
    if g_code > 0 and w_code > 0 and g_code != w_code:
        errs.append(f'versionCode 不一致：build.gradle={g_code} != web/version.json={w_code}')
    return errs


def verify_git_release_state(tag: str, ver: str, code: int, tok: str = '') -> list[str]:
    """发版前检查：版本文件已提交、HEAD 已推送 origin/main、既有远端 tag 若存在必须指向本次版本。"""
    errs: list[str] = []

    def _git(*args: str) -> tuple[int, str, str]:
        try:
            r = subprocess.run(
                ['git', *args], cwd=str(HERE),
                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20,
            )
            return r.returncode, (r.stdout or '').strip(), (r.stderr or '').strip()
        except (OSError, subprocess.SubprocessError) as e:
            return 1, '', str(e)

    rc, dirty, err = _git('status', '--porcelain', '--', 'web/version.json', 'android/app/build.gradle')
    if rc != 0:
        return [f'git status 执行失败：{err or dirty}']
    if dirty:
        errs.append(f'版本文件存在未提交改动，请先 commit 并 push：\n{dirty}')

    rc_h, head_sha, err_h = _git('rev-parse', 'HEAD')
    rc_m, remote_out, err_m = _git('ls-remote', 'origin', 'refs/heads/main')
    if rc_h != 0 or not head_sha:
        errs.append(f'无法获取本地 HEAD：{err_h or head_sha}')
    elif rc_m != 0 or not remote_out:
        errs.append(f'无法获取远端 origin/main：{err_m or "空响应"}')
    else:
        remote_main_sha = remote_out.splitlines()[0].split()[0]
        if head_sha != remote_main_sha:
            errs.append(
                f'本地 HEAD ({head_sha[:7]}) 与 origin/main ({remote_main_sha[:7]}) 不一致，请先 git push origin main'
            )

    rc_t, tag_out, err_t = _git('ls-remote', '--tags', 'origin', f'refs/tags/{tag}', f'refs/tags/{tag}^{{}}')
    if rc_t != 0:
        errs.append(f'无法检查远端 tag {tag}：{err_t}')
    elif tag_out:
        tag_sha = ''
        for line in tag_out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].endswith('^{}'):
                tag_sha = parts[0]
                break
        if not tag_sha:
            tag_sha = tag_out.splitlines()[0].split()[0]
        if tok:
            try:
                content_obj = call('GET', f'/repos/{REPO}/contents/web/version.json?ref={urllib.parse.quote(tag)}',
                                   token_=tok)
                raw_b64 = content_obj.get('content') if isinstance(content_obj, dict) else ''
                if raw_b64:
                    tdata = json.loads(base64.b64decode(raw_b64).decode('utf-8-sig'))
                    t_ver = str(tdata.get('version') or '').strip()
                    t_code = _strict_positive_int(tdata.get('code'))
                    if t_ver != ver or t_code != code:
                        errs.append(
                            f'远端 tag {tag} 已指向旧提交 ({tag_sha[:7]}，version={t_ver} code={t_code} != {ver} {code})；'
                            'jsDelivr 对 tag 不可变缓存，重跑本脚本无效，请升新版本号或修正 tag 后再发'
                        )
            except (SystemExit, ValueError, OSError) as e:
                if head_sha and tag_sha != head_sha:
                    errs.append(f'远端 tag {tag} ({tag_sha[:7]}) 与 HEAD ({head_sha[:7]}) 不同且无法校验其 version.json：{e}')
        elif head_sha and tag_sha != head_sha:
            errs.append(f'远端 tag {tag} ({tag_sha[:7]}) 已存在且与 HEAD ({head_sha[:7]}) 不同，请确认后再发')
    return errs


def verify_backfill_state(tag: str, ver: str, tok: str = '') -> list[str]:
    """历史版本补传前检查：远端 tag 必须已存在，且 tag 内 web/version.json 与 tag 版本一致。"""
    if not tok:
        return ['缺少 token，无法校验远端 tag 与 version.json']
    try:
        r = subprocess.run(
            ['git', 'ls-remote', '--tags', 'origin', f'refs/tags/{tag}', f'refs/tags/{tag}^{{}}'],
            cwd=str(HERE), capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return [f'无法检查远端 tag {tag}：{e}']
    if r.returncode != 0:
        return [f'无法检查远端 tag {tag}：{(r.stderr or "").strip() or (r.stdout or "").strip()}']
    if not (r.stdout or '').strip():
        return [f'远端 tag {tag} 不存在；历史补传只补已有 tag 的 Release 附件，不新建 tag']
    try:
        content_obj = call('GET', f'/repos/{REPO}/contents/web/version.json?ref={urllib.parse.quote(tag)}',
                           token_=tok)
        raw_b64 = content_obj.get('content') if isinstance(content_obj, dict) else ''
        if not raw_b64:
            return [f'无法读取远端 tag {tag} 的 web/version.json（响应缺少 content）']
        tdata = json.loads(base64.b64decode(raw_b64).decode('utf-8-sig'))
        t_ver = str(tdata.get('version') or '').strip()
        t_code = _strict_positive_int(tdata.get('code'))
        if t_ver != ver or t_code <= 0:
            return [f'远端 tag {tag} 的 version.json 与 tag 版本不一致（version={t_ver} code={t_code}，期望 {ver}）']
    except (SystemExit, ValueError, OSError) as e:
        return [f'无法校验远端 tag {tag} 的 version.json：{e}']
    return []


def _fetch_json_url(url: str, timeout: float = 15.0) -> tuple[dict | None, str]:
    """读取 CDN JSON；本机 Python 缺 _ssl 时回落系统 curl。不加改变缓存键的 query 参数。"""
    req = urllib.request.Request(url, headers={
        'User-Agent': 'HFUTone-Release-Verify',
        'Accept': 'application/json',
        'Cache-Control': 'no-cache',
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode('utf-8-sig')
        data = json.loads(body or '{}')
        return (data if isinstance(data, dict) else None), '' if isinstance(data, dict) else '非 JSON 对象'
    except urllib.error.HTTPError as e:
        return None, f'HTTP {e.code}'
    except urllib.error.URLError as e:
        if 'unknown url type: https' not in str(e.reason or e):
            return None, f'网络错误：{str(e.reason or e)[:80]}'
    except Exception as e:                                  # noqa: BLE001
        return None, str(e)[:80]
    curl_max_sec = max(1, int(math.ceil(max(0.0, float(timeout)))))
    try:
        out = subprocess.run(
            ['curl', '-sSL', '--max-time', str(curl_max_sec), '-w', '\n%{http_code}',
             '-A', 'HFUTone-Release-Verify',
             '-H', 'Accept: application/json',
             '-H', 'Cache-Control: no-cache', url],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=curl_max_sec + 5,
        )
    except (OSError, subprocess.SubprocessError) as e:
        return None, f'curl 执行失败：{str(e)[:80]}'
    text = out.stdout or ''
    body_s, _, code_s = text.rpartition('\n')
    if out.returncode != 0 or code_s.strip() != '200':
        return None, f'curl 失败 rc={out.returncode} http={code_s.strip()}'
    try:
        data = json.loads(body_s.lstrip('\ufeff'))
        return (data if isinstance(data, dict) else None), '' if isinstance(data, dict) else '非 JSON 对象'
    except ValueError as e:
        return None, f'JSON 解析失败：{e}'


def verify_cdn_version(ver: str, code: int | None = None,
                       timeout_sec: float = 90.0, interval_sec: float = 6.0,
                       sleep_fn=time.sleep) -> bool:
    """回读 cdn.jsdelivr.net 的 @latest 与 @main version.json，确认已切到目标 version 与 code。

    缓存刷新有延迟，因此在 timeout_sec 内轮询重试；超时仍不一致返回 False。
    """
    if code is None:
        code = expected_version_code()
    code = _strict_positive_int(code)
    if code <= 0:
        # code 缺失/非法时宁可失败，也绝不退化成「只比 version 字符串」
        print(f'  [失败] 本地 versionCode 无效（code={code}），拒绝跳过 versionCode 校验')
        return False
    want_ver = str(ver or '').strip()
    pending = dict(CDN_CHECK_URLS)
    last_status: dict[str, str] = {}
    deadline = time.monotonic() + max(0.0, timeout_sec)
    made_request = False
    while True:
        remain = deadline - time.monotonic()
        if remain <= 0 and made_request:
            break
        for label, url in list(pending.items()):
            remain = deadline - time.monotonic()
            if remain <= 0 and made_request:
                last_status.setdefault(label, '预算耗尽未请求')
                break
            # 单次请求超时逐请求按剩余预算严格钳制，保证 timeout_sec 是硬上限
            req_timeout = min(15.0, remain) if remain > 0 else 1.0
            made_request = True
            data, err = _fetch_json_url(url, timeout=req_timeout)
            if data is None:
                last_status[label] = err or '无响应'
                continue
            got_ver = str(data.get('version') or '').strip()
            got_code = _strict_positive_int(data.get('code'))
            last_status[label] = f'version={got_ver or "?"} code={got_code}'
            if got_ver == want_ver and got_code == code:
                print(f'  CDN {label} 回读通过：{got_ver} (code {got_code})')
                pending.pop(label, None)
        if not pending:
            return True
        remain = deadline - time.monotonic()
        if remain <= 0:
            break
        sleep_fn(min(interval_sec, remain))
    for label in pending:
        print(f'  CDN {label} 回读不符：实际为 {last_status.get(label, "无响应")}，期望 version={want_ver} code={code}')
    return False


def verify_release_assets(final: dict, expected_sizes: dict[str, int]) -> list[str]:
    """核对 Release 页面附件齐全、无重名残缺项、已上传完成且字节数与本地一致，返回错误列表。"""
    errs: list[str] = []
    grouped: dict[str, list[dict]] = {}
    for a in (final.get('assets') or []):
        if not isinstance(a, dict):
            continue
        aname = str(a.get('name') or '')
        grouped.setdefault(aname, []).append(a)
    for name, size in expected_sizes.items():
        matches = grouped.get(name) or []
        if not matches:
            errs.append(f'缺少附件 {name}')
            continue
        if len(matches) > 1:
            errs.append(f'附件 {name} 存在重复项（{len(matches)} 条）')
        for a in matches:
            if a.get('state') != 'uploaded':
                errs.append(f'附件 {name} 状态为 {a.get("state")}（非 uploaded）')
            got_size = _strict_positive_int(a.get('size'))
            if got_size != int(size) or (isinstance(a.get('size'), bool) or a.get('size') is None):
                errs.append(f'附件 {name} 大小不符：线上 {a.get("size")} != 本地 {size}')
    return errs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--tag', default='')
    ap.add_argument('--notes', default='')
    ap.add_argument('--asset', action='append', default=[])
    ap.add_argument('--replace', default='',
                    help='y 升级时替换上一页：传旧 tag，例如 v1.6.1')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--skip-purge', action='store_true')
    ap.add_argument('--skip-cdn-verify', action='store_true',
                    help='跳过发布后 jsDelivr version.json 回读断言（不建议使用）')
    ap.add_argument('--backfill', action='store_true',
                    help='历史版本补传附件：需显式 --tag 与 --asset，只更新已有 Release 附件，不改正文/latest、不 purge/回读')
    args = ap.parse_args()

    backfill = bool(args.backfill)
    if backfill:
        if not args.tag:
            print('[失败] --backfill 必须显式指定 --tag（例如 --tag v3.3.5）')
            return 4
        if not args.asset:
            print('[失败] --backfill 必须显式指定 --asset，避免把当前版本产物误传到历史 Release')
            return 4
        if args.replace:
            print('[失败] --backfill 不支持 --replace')
            return 4
        tag = args.tag
        ver = tag.lstrip('vV')
        if not ver:
            print(f'[失败] --tag ({tag}) 无法解析出版本号')
            return 4
        code = 0
        default_notes = HERE / f'docs/releases/release-{ver}.md'
        if not default_notes.is_file() and (HERE / f'docs/release-{ver}.md').is_file():
            default_notes = HERE / f'docs/release-{ver}.md'
        notes_path = Path(args.notes) if args.notes else default_notes
        body = ''
    else:
        ver_errs = check_version_consistency()
        if ver_errs:
            for e in ver_errs:
                print(f'[失败] {e}')
            return 4

        ver = version()
        code = expected_version_code()
        tag = args.tag or f'v{ver}'
        if tag.lstrip('vV') != ver:
            print(f'[失败] --tag ({tag}) 与 build.gradle 版本 ({ver}) 不一致，拒绝创建错位发版')
            return 4
        default_notes = HERE / f'docs/releases/release-{ver}.md'
        if not default_notes.is_file() and (HERE / f'docs/release-{ver}.md').is_file():
            default_notes = HERE / f'docs/release-{ver}.md'
        notes_path = Path(args.notes) if args.notes else default_notes
        try:
            body = notes_path.read_text('utf-8')
        except OSError:
            body = f'HFUTone {ver}'

    assets: list[tuple[Path, str]] = []
    seen_names: set[str] = set()
    for spec in args.asset:
        src = Path(spec)
        if src.name == 'SHA256SUMS.txt':
            print('[失败] --asset 不得与自动生成的 SHA256SUMS.txt 重名')
            return 4
        if src.name in seen_names:
            print(f'[失败] --asset 存在重复文件名：{src.name}')
            return 4
        seen_names.add(src.name)
        assets.append((src, src.name))
    if not assets:
        assets = [
            (HERE / 'android/app/build/outputs/apk/release/app-release.apk',
             f'HFUTone-{ver}.apk'),
            (HERE / f'HFUTone-{ver}-win64.zip',
             f'HFUTone-{ver}-win64.zip'),
        ]
    for src, _ in assets:
        if not src.is_file():
            raise SystemExit(f'产物不存在：{src}')

    checksums: list[tuple[str, str]] = []
    code_txt = str(code) if code > 0 else '-'
    mode_txt = ' mode=backfill' if backfill else ''
    print(f'tag={tag} version={ver} code={code_txt} notes={notes_path}{mode_txt}')
    for src, name in assets:
        digest = sha256_file(src)
        checksums.append((digest, name))
        print(f'  附件 {name}  {src.stat().st_size:,} B  sha256={digest}')

    if args.dry_run:
        print('  附带生成 SHA256SUMS.txt')
        print('(dry-run，没动远端)')
        return 0

    tok = token()

    if backfill:
        bf_errs = verify_backfill_state(tag, ver, tok=tok)
        if bf_errs:
            for e in bf_errs:
                print(f'[失败] {e}')
            return 5
    else:
        git_errs = verify_git_release_state(tag, ver, code, tok=tok)
        if git_errs:
            for e in git_errs:
                print(f'[失败] {e}')
            return 5

    if args.replace:
        old = find_release(args.replace, tok)
        if old and old.get('id'):
            print(f"替换：删掉旧 release {args.replace}（id={old['id']}，tag 保留）")
            call('DELETE', f'/repos/{REPO}/releases/{old["id"]}', token_=tok)
        else:
            print(f'替换：{args.replace} 没有对应的 release，跳过')

    rel = find_release(tag, tok)
    if backfill:
        if not (rel and rel.get('id')):
            print(f'[失败] 远端没有 tag {tag} 对应的 Release 页面；历史补传只补已有 Release 的附件，不新建 Release')
            return 5
        rel_id = rel['id']
        print(f'历史补传已有 release id={rel_id}（不改标题/正文/latest）')
    elif rel and rel.get('id'):
        print(f'更新已有 release id={rel["id"]}')
        call('PATCH', f'/repos/{REPO}/releases/{rel["id"]}',
             {'name': f'HFUTone {ver}', 'body': body, 'make_latest': 'true'},
             token_=tok)
        rel_id = rel['id']
    else:
        print('新建 release')
        rel = call('POST', f'/repos/{REPO}/releases', {
            'tag_name': tag,
            'name': f'HFUTone {ver}',
            'body': body,
            'draft': False,
            'prerelease': False,
            'make_latest': 'true',
        }, token_=tok)
        rel_id = rel['id']

    with tempfile.NamedTemporaryFile(
        mode='w', encoding='utf-8', newline='\n',
        prefix=f'hfutone-{ver}-', suffix='-SHA256SUMS.txt', delete=False,
    ) as f:
        sums_tmp = Path(f.name)
        for digest, name in checksums:
            f.write(f'{digest}  {name}\n')
    upload_list = list(assets) + [(sums_tmp, 'SHA256SUMS.txt')]
    expected_sizes = {name: src.stat().st_size for src, name in upload_list}
    upload_failed = False
    try:
        existing = call('GET', f'/repos/{REPO}/releases/{rel_id}/assets', token_=tok)
        for a in existing if isinstance(existing, list) else []:
            for _, name in upload_list:
                if a.get('name') == name:
                    print(f'  删旧附件 {name}')
                    call('DELETE', f'/repos/{REPO}/releases/assets/{a["id"]}', token_=tok)

        for src, name in upload_list:
            got = upload_asset(rel_id, src, name, tok)
            print(f'  上传 {name} -> {got.get("state")} {got.get("size")}')
    except (SystemExit, Exception) as exc:
        upload_failed = True
        print(f'[失败] 上传阶段中断：{exc}')
        try:
            snap = call('GET', f'/repos/{REPO}/releases/{rel_id}', token_=tok)
            inv_errs = verify_release_assets(snap, expected_sizes)
            if inv_errs:
                print('  远端附件清点（当前残缺项）：')
                for ie in inv_errs:
                    print(f'    - {ie}')
        except (SystemExit, Exception):                  # noqa: BLE001
            pass
    finally:
        try:
            sums_tmp.unlink(missing_ok=True)
        except OSError:
            pass
    if upload_failed:
        return 2

    final = call('GET', f'/repos/{REPO}/releases/{rel_id}', token_=tok)
    print(f'release {final.get("html_url")}')
    for a in final.get('assets') or []:
        print(f'  {a.get("name")}  {a.get("size")}  {a.get("state")}')
    asset_errs = verify_release_assets(final, expected_sizes)
    if asset_errs:
        for e in asset_errs:
            print(f'[失败] {e}')
        print('[失败] 附件校验未通过，跳过 CDN purge 以免暴露残缺版本')
        return 2

    if backfill:
        print(f'[通过] 历史版本补传完成：{ver} 附件齐全（未改 Release 正文/latest，跳过 purge 与 CDN 回读）')
        return 0

    if not args.skip_purge:
        print('purge CDN')
        purge()
    elif not args.skip_cdn_verify:
        print('提示：已指定 --skip-purge，若尚未刷新 CDN 可同时传 --skip-cdn-verify')

    if not args.skip_cdn_verify:
        print('回读验证 jsDelivr version.json（客户端实际请求的裸 URL）')
        if code <= 0:
            print(f'[失败] 本地 versionCode 无效（code={code}），拒绝跳过 versionCode 校验')
            return 3
        if not verify_cdn_version(ver, code=code):
            print(f'[失败] CDN version.json 在 90 秒内未全部刷新为 {ver} (code {code})')
            print('       若刚推送 main，属 CDN 缓存延迟可稍后重跑；若 tag 已指向旧提交则重跑无效。')
            return 3
        print(f'[通过] 发布验收完成：{ver} 附件齐全且 CDN version.json 已生效')
    else:
        print('已跳过 CDN version.json 回读验证（--skip-cdn-verify）')
        print(f'[通过] 发布上传完成：{ver} 附件齐全（已跳过 CDN version.json 回读验证）')
    return 0


if __name__ == '__main__':
    sys.exit(main())