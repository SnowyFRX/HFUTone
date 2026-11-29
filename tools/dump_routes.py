"""把 web/server.py 里的路由全部倒出来，生成 docs/routes.md。

server.py 有两千多行、六十来个 `if path ==` 分支，改接口之前先在 2300 行里
找入口太费劲。这个脚本只做一件事：扫描几个分发函数里的路径判断，按
「顶层 / 雨课堂 / 学习通」和方法列成表。改完 server.py 重跑一次即可，
别手改产出的 md。

用法：
    python tools/dump_routes.py           # 写 docs/routes.md
    python tools/dump_routes.py --check   # 只比对，过期就退出 1（给 CI 用）
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
SRC = HERE / 'web' / 'server.py'
OUT = HERE / 'docs' / 'routes.md'

# 只认这几个分发函数；缩进 4 的 def 才是类方法，里面嵌套的小函数（缩进更深）不算
RE_FUNC = re.compile(r'^    def (\w+)\s*\(')
FUNCS = {
    'do_GET': ('顶层', 'GET'),
    'do_POST': ('顶层', 'POST'),
    '_ykt_get': ('雨课堂', 'GET'),
    '_ykt_post': ('雨课堂', 'POST'),
    '_cx_get': ('学习通', 'GET'),
    '_cx_post': ('学习通', 'POST'),
}
RE_EXACT = re.compile(r"^\s+if path == '([^']+)'\s*:")
RE_PREFIX = re.compile(r"^\s+if path\.startswith\('([^']+)'\)\s*:")


def scan() -> list[dict]:
    rows: list[dict] = []
    scope = method = ''
    for lineno, line in enumerate(SRC.read_text('utf-8').splitlines(), 1):
        m = RE_FUNC.match(line)
        if m:
            hit = FUNCS.get(m.group(1))
            scope, method = hit if hit else ('', '')
            continue
        if not method:
            continue
        m = RE_EXACT.match(line)
        if m:
            rows.append({'scope': scope, 'method': method, 'path': m.group(1),
                         'kind': '精确', 'line': lineno})
            continue
        m = RE_PREFIX.match(line)
        if m:
            rows.append({'scope': scope, 'method': method, 'path': m.group(1) + '*',
                         'kind': '前缀', 'line': lineno})
    return rows


def render(rows: list[dict]) -> str:
    groups = ('顶层', '雨课堂', '学习通')
    get = [r for r in rows if r['method'] == 'GET']
    post = [r for r in rows if r['method'] == 'POST']
    lines = [
        '# 路由表',
        '',
        '> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。',
        '> 改完接口重跑一次；`--check` 会在表过期时退出 1。',
        '',
        f'共 {len(rows)} 条：GET {len(get)} / POST {len(post)}；',
        '顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。',
        '',
    ]
    for g in groups:
        sub = [r for r in rows if r['scope'] == g]
        if not sub:
            continue
        lines += [
            f'## {g}（{len(sub)} 条）',
            '',
            '| 方法 | 路径 | 匹配 | server.py 行号 |',
            '|---|---|---|---|',
        ]
        for r in sub:
            lines.append(f"| {r['method']} | `{r['path']}` | {r['kind']} | {r['line']} |")
        lines.append('')
    lines += [
        '## 加接口的顺序',
        '',
        '1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；',
        '2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，',
        '   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；',
        '3. 前端在 `web/*.js` 里 `fetch`；',
        '4. 重跑本脚本更新这张表。',
        '',
    ]
    return '\n'.join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true', help='只比对，不写文件')
    args = ap.parse_args()

    rows = scan()
    text = render(rows)
    if args.check:
        try:
            # 统一行尾再比：CI 在 Windows 上 checkout 可能把 md 转成 CRLF
            old = OUT.read_text('utf-8').replace('\r\n', '\n')
        except OSError:
            old = ''
        if old != text:
            print('docs/routes.md 与 server.py 对不上，跑一遍 python tools/dump_routes.py',
                  file=sys.stderr)
            return 1
        print(f'routes.md 是最新的（{len(rows)} 条）')
        return 0

    OUT.write_text(text, encoding='utf-8', newline='\n')
    print(f'写出 {OUT.relative_to(HERE)}：{len(rows)} 条路由')
    return 0


if __name__ == '__main__':
    sys.exit(main())