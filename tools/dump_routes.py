"""把 web/server.py 及 web/routes/*.py 里的路由全部倒出来，生成 docs/routes.md。

server.py 拆分后，顶层路由在 do_GET/do_POST，子路由可位于 server.py 的
_ykt_*/_cx_*/_jw_*/_card_* 或独立模块 web/routes/*.py 的 handle_get/handle_post。
这个脚本扫描上述分发函数里的路径判断，生成 docs/routes.md；改完接口重跑一次，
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
ROUTES_DIR = HERE / 'web' / 'routes'
OUT = HERE / 'docs' / 'routes.md'

# server.py 里的类方法（缩进 4）
RE_SERVER_FUNC = re.compile(r'^    def (\w+)\s*\(')
SERVER_FUNCS = {
    'do_GET': ('顶层', 'GET'),
    'do_POST': ('顶层', 'POST'),
    '_ykt_get': ('雨课堂', 'GET'),
    '_ykt_post': ('雨课堂', 'POST'),
    '_cx_get': ('学习通', 'GET'),
    '_cx_post': ('学习通', 'POST'),
    '_jw_get': ('教务', 'GET'),
    '_jw_post': ('教务', 'POST'),
    '_card_get': ('校园卡', 'GET'),
    '_card_post': ('校园卡', 'POST'),
}

# web/routes/<name>.py 里的顶层函数（缩进 0）
RE_ROUTE_FUNC = re.compile(r'^def (\w+)\s*\(')
ROUTE_FILES = {
    'ykt.py': '雨课堂',
    'cx.py': '学习通',
    'jw.py': '教务',
    'card.py': '校园卡',
    'live.py': '直播',
    'autosign.py': '自动签到',
    'ai.py': 'AI',
    'system.py': '系统',
}
ROUTE_FUNCS = {
    'handle_get': 'GET',
    'handle_post': 'POST',
}

RE_EXACT = re.compile(r"^\s+if path == '([^']+)'\s*:")
RE_PREFIX = re.compile(r"^\s+if path\.startswith\('([^']+)'\)\s*:")


def _scan_file(path: Path, source_label: str, func_re: re.Pattern[str], resolver) -> list[dict]:
    rows: list[dict] = []
    scope = method = ''
    for lineno, line in enumerate(path.read_text('utf-8').splitlines(), 1):
        m = func_re.match(line)
        if m:
            hit = resolver(m.group(1))
            scope, method = hit if hit else ('', '')
            continue
        if not method:
            continue
        m = RE_EXACT.match(line)
        if m:
            rows.append({'scope': scope, 'method': method, 'path': m.group(1),
                         'kind': '精确', 'line': lineno, 'source': source_label})
            continue
        m = RE_PREFIX.match(line)
        if m:
            rows.append({'scope': scope, 'method': method, 'path': m.group(1) + '*',
                         'kind': '前缀', 'line': lineno, 'source': source_label})
    return rows


def scan() -> list[dict]:
    rows: list[dict] = []
    rows.extend(_scan_file(SRC, 'server.py', RE_SERVER_FUNC, SERVER_FUNCS.get))
    if ROUTES_DIR.is_dir():
        for fname, scope_name in ROUTE_FILES.items():
            fpath = ROUTES_DIR / fname
            if not fpath.is_file():
                continue
            rows.extend(_scan_file(
                fpath,
                f'routes/{fname}',
                RE_ROUTE_FUNC,
                lambda fn, sc=scope_name: (sc, ROUTE_FUNCS[fn]) if fn in ROUTE_FUNCS else None,
            ))
    return rows


def render(rows: list[dict]) -> str:
    groups = ('顶层', '雨课堂', '学习通', '教务', '校园卡', '直播', '自动签到', 'AI', '系统')
    get = [r for r in rows if r['method'] == 'GET']
    post = [r for r in rows if r['method'] == 'POST']
    lines = [
        '# 路由表',
        '',
        '> 由 `python tools/dump_routes.py` 从 `web/server.py` 与 `web/routes/*.py` 扫出来，别手改。',
        '> 改完接口重跑一次；`--check` 会在表过期时退出 1。',
        '',
        f'共 {len(rows)} 条：GET {len(get)} / POST {len(post)}；',
        '顶层是 `do_GET` / `do_POST`，其余分组位于 `web/routes/*.py` 或 `server.py` 对应分发函数。',
        '',
    ]
    for g in groups:
        sub = [r for r in rows if r['scope'] == g]
        if not sub:
            continue
        lines += [
            f'## {g}（{len(sub)} 条）',
            '',
            '| 方法 | 路径 | 匹配 | 位置 |',
            '|---|---|---|---|',
        ]
        for r in sub:
            lines.append(f"| {r['method']} | `{r['path']}` | {r['kind']} | {r['source']}:{r['line']} |")
        lines.append('')
    lines += [
        '## 加接口的顺序',
        '',
        '1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；',
        '2. 在正确的路由模块（`web/routes/*.py`）或 `server.py` 分发函数里加一条 `if path == ...:` + `_json(...)`，',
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
            print('docs/routes.md 与路由源码对不上，跑一遍 python tools/dump_routes.py',
                  file=sys.stderr)
            return 1
        print(f'routes.md 是最新的（{len(rows)} 条）')
        return 0

    OUT.write_text(text, encoding='utf-8', newline='\n')
    print(f'已写入 {OUT.relative_to(HERE)}（{len(rows)} 条）')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
