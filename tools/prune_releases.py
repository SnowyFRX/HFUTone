"""按「只保留最新 Release 和最新 Tag」的规矩清理旧版本。

2026-12-11 起固定规矩（见 AGENTS.md 发布节奏）：
发版成功、附件回读验证通过后，立刻清掉除当前版本外的所有 Release 和 Tag。

用法：
    python tools/prune_releases.py --dry-run     # 先看要删什么
    python tools/prune_releases.py               # 真删
    python tools/prune_releases.py --keep v2.3.6 # 指定保留版本

只删 Release 页面和 Tag 引用，不碰任何 commit；已下载的安装包不受影响。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = 'SnowyFRX/HFUTone'
API = 'https://api.github.com'
TOKEN_CANDIDATES = [
    Path('D:/hfutone-secret/hfutone-gh-token'),
    Path.home() / '.dsh' / 'hfutone-gh-token',
]


def token() -> str:
    import os
    env = (os.environ.get('HFUTONE_GH_TOKEN') or '').strip()
    if env:
        return env
    for p in TOKEN_CANDIDATES:
        try:
            v = p.read_text('utf-8').strip()
            if v:
                return v
        except OSError:
            continue
    return ''


def call(method: str, path: str, tok: str, body: dict | None = None) -> tuple[int, str]:
    url = path if path.startswith('http') else API + path
    data = None
    headers = {
        'Accept': 'application/vnd.github+json',
        'Authorization': f'Bearer {tok}',
        'User-Agent': 'hfutone-prune',
        'X-GitHub-Api-Version': '2022-11-28',
    }
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode('utf-8', 'replace')


def list_releases(tok: str) -> list[dict]:
    out, page = [], 1
    while page <= 10:
        st, body = call('GET', f'/repos/{REPO}/releases?per_page=100&page={page}', tok)
        if st != 200:
            raise SystemExit(f'列 Release 失败 HTTP {st}: {body[:200]}')
        rows = json.loads(body)
        if not rows:
            break
        out += rows
        if len(rows) < 100:
            break
        page += 1
    return out


def list_tags(tok: str) -> list[str]:
    out, page = [], 1
    while page <= 20:
        st, body = call('GET', f'/repos/{REPO}/tags?per_page=100&page={page}', tok)
        if st != 200:
            raise SystemExit(f'列 Tag 失败 HTTP {st}: {body[:200]}')
        rows = json.loads(body)
        if not rows:
            break
        out += [r.get('name') or '' for r in rows]
        if len(rows) < 100:
            break
        page += 1
    return [t for t in out if t]


def current_version() -> str:
    p = Path(__file__).resolve().parent.parent / 'web' / 'version.json'
    try:
        return 'v' + str(json.loads(p.read_text('utf-8')).get('version') or '')
    except (OSError, ValueError):
        return ''


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--keep', default='', help='保留的 tag，缺省取 web/version.json')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    tok = token()
    if not tok:
        print('没找到 token（HFUTONE_GH_TOKEN 或秘密目录）')
        return 2

    keep = (args.keep or current_version()).strip()
    if not keep:
        print('无法确定要保留的版本')
        return 2
    print(f'保留: {keep}')
    if args.dry_run:
        print('（dry-run，不删任何东西）')

    # ---- Release ----
    rels = list_releases(tok)
    old = [r for r in rels if (r.get('tag_name') or '') != keep]
    print(f'\nRelease: 共 {len(rels)} 个，要删 {len(old)} 个')
    for r in old:
        name, rid = r.get('tag_name') or '', r.get('id')
        if args.dry_run:
            print(f'  [计划] {name}  (id={rid}, 附件 {len(r.get("assets") or [])} 个)')
            continue
        st, body = call('DELETE', f'/repos/{REPO}/releases/{rid}', tok)
        print(f'  {"删" if st in (204, 200) else "失败"} {name}  HTTP {st}'
              + ('' if st in (204, 200) else f'  {body[:120]}'))

    # ---- Tag（远端）----
    tags = list_tags(tok)
    old_tags = [t for t in tags if t != keep]
    print(f'\n远端 Tag: 共 {len(tags)} 个，要删 {len(old_tags)} 个')
    for t in old_tags:
        if args.dry_run:
            print(f'  [计划] {t}')
            continue
        st, body = call('DELETE', f'/repos/{REPO}/git/refs/tags/{t}', tok)
        print(f'  {"删" if st in (204, 200, 422) else "失败"} {t}  HTTP {st}'
              + ('  （已不存在）' if st == 422 else '')
              + ('' if st in (204, 200, 422) else f'  {body[:120]}'))

    # ---- Tag（本地）----
    import subprocess
    root = Path(__file__).resolve().parent.parent
    if not args.dry_run:
        # release.py 只在远端建 tag，本地可能还没有。先补回来，
        # 否则下面按「除 keep 外全删」跑一遍，本地仍然没有 keep 这个 tag。
        subprocess.run(['git', 'fetch', 'origin', '--tags'], capture_output=True,
                       text=True, cwd=root)
    local = subprocess.run(['git', 'tag'], capture_output=True, text=True,
                           cwd=root).stdout.split()
    old_local = [t for t in local if t != keep]
    print(f'\n本地 Tag: 共 {len(local)} 个，要删 {len(old_local)} 个')
    for t in old_local:
        if args.dry_run:
            print(f'  [计划] {t}')
            continue
        r = subprocess.run(['git', 'tag', '-d', t], capture_output=True, text=True,
                           cwd=root)
        print(f'  {"删" if r.returncode == 0 else "失败"} {t}')

    # ---- 回读验证 ----
    if not args.dry_run:
        rels2 = list_releases(tok)
        tags2 = list_tags(tok)
        print(f'\n回读: Release {len(rels2)} 个 '
              f'{[r.get("tag_name") for r in rels2]}')
        print(f'     远端 Tag {len(tags2)} 个 {tags2}')
        ok = (len(rels2) == 1 and [r.get('tag_name') for r in rels2] == [keep]
              and tags2 == [keep])
        print('\n[通过] 只剩最新版本' if ok else '\n[注意] 结果与预期不符')
        return 0 if ok else 1
    return 0


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass
    sys.exit(main())
