#!/usr/bin/env python3
"""一键发版：建/更新 GitHub Release、传附件、purge jsDelivr、验证结果。

token 不写进仓库，按顺序找：
  1. 环境变量 HFUTONE_GH_TOKEN
  2. D:/hfutone-secret/hfutone-gh-token
  3. ~/.dsh/hfutone-gh-token

用法：
  python tools/release.py                     # 用 gradle 里的版本号，传默认产物
  python tools/release.py --tag v1.6.1 --notes docs/release-1.6.1.md
  python tools/release.py --dry-run           # 只说要做什么，不动远端
  python tools/release.py --skip-purge        # 不发版后不刷 CDN

产物默认：
  android/app/build/outputs/apk/release/app-release.apk -> HFUTone-<ver>.apk
  HFUTone-<ver>-win64.zip
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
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


def version() -> str:
    gradle = HERE / 'android' / 'app' / 'build.gradle'
    try:
        m = re.search(r"versionName\s+'([^']+)'", gradle.read_text('utf-8'))
        if m:
            return m.group(1).strip()
    except OSError:
        pass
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
    # 大文件走 curl 流式上传，别把 250MB 读进内存
    cmd = [
        'curl', '-s', '-X', 'POST',
        '-H', f'Authorization: Bearer {tok}',
        '-H', 'Content-Type: application/octet-stream',
        '--data-binary', f'@{path}',
        f'{UPLOADS}/repos/{REPO}/releases/{release_id}/assets?name={urllib.parse.quote(name)}',
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if out.returncode != 0:
        raise SystemExit(f'上传 {name} 失败：{out.stderr[:300]}')
    try:
        return json.loads(out.stdout)
    except ValueError:
        raise SystemExit(f'上传 {name} 返回看不懂：{out.stdout[:200]}')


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--tag', default='')
    ap.add_argument('--notes', default='')
    ap.add_argument('--asset', action='append', default=[])
    ap.add_argument('--replace', default='',
                    help='y 升级时替换上一页：传旧 tag，例如 v1.6.1')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--skip-purge', action='store_true')
    args = ap.parse_args()

    tok = token()
    ver = version()
    tag = args.tag or f'v{ver}'
    notes_path = Path(args.notes) if args.notes else HERE / f'docs/release-{ver}.md'
    try:
        body = notes_path.read_text('utf-8')
    except OSError:
        body = f'HFUTone {ver}'

    assets: list[tuple[Path, str]] = []
    for spec in args.asset:
        src = Path(spec)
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
    print(f'tag={tag} version={ver} notes={notes_path}')
    for src, name in assets:
        digest = sha256_file(src)
        checksums.append((digest, name))
        print(f'  附件 {name}  {src.stat().st_size:,} B  sha256={digest}')

    if args.dry_run:
        print('  附带生成 SHA256SUMS.txt')
        print('(dry-run，没动远端)')
        return 0

    if args.replace:
        old = find_release(args.replace, tok)
        if old and old.get('id'):
            print(f"替换：删掉旧 release {args.replace}（id={old['id']}，tag 保留）")
            call('DELETE', f'/repos/{REPO}/releases/{old["id"]}', token_=tok)
        else:
            print(f'替换：{args.replace} 没有对应的 release，跳过')

    rel = find_release(tag, tok)
    if rel and rel.get('id'):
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

    sums_tmp = Path(tempfile.gettempdir()) / f'hfutone-{ver}-SHA256SUMS.txt'
    sums_tmp.write_text(
        ''.join(f'{digest}  {name}\n' for digest, name in checksums),
        'utf-8',
    )
    upload_list = list(assets) + [(sums_tmp, 'SHA256SUMS.txt')]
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
    finally:
        try:
            sums_tmp.unlink(missing_ok=True)
        except OSError:
            pass

    if not args.skip_purge:
        print('purge CDN')
        purge()

    final = call('GET', f'/repos/{REPO}/releases/{rel_id}', token_=tok)
    print(f'release {final.get("html_url")}')
    for a in final.get('assets') or []:
        print(f'  {a.get("name")}  {a.get("size")}  {a.get("state")}')
    return 0


if __name__ == '__main__':
    sys.exit(main())