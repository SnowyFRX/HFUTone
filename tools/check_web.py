"""tools/check_web.py —— 前端静态自检（HTML 配对 / 资源指纹 / DOM ID 引用 / 版本对齐）。

不依赖浏览器或 npm，纯 Python 标准库即可运行，作为 tests/ 之外的前端防回归闸门：
1. web/index.html 标签配对校验（拦住多余 </script> 或未闭合容器）；
2. 本地 CSS/JS 资源文件存在性 + `?v=` 缓存指纹一致性检查；
3. web/*.js 中 $('id') / getElementById('id') 引用的 DOM ID 是否在 HTML/JS 中定义；
4. android/app/build.gradle 与 web/version.json 版本号/versionCode 对齐校验；
5. 已知前端低级笔误扫描（如把 class 写成裸 HTML 属性 `is-err>`）。
"""
from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
WEB = HERE / 'web'
INDEX = WEB / 'index.html'
GRADLE = HERE / 'android' / 'app' / 'build.gradle'
VERSION_JSON = WEB / 'version.json'

VOID_TAGS = frozenset({
    'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
    'link', 'meta', 'param', 'source', 'track', 'wbr',
})


class _TagChecker(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[tuple[str, int]] = []
        self.errors: list[str] = []
        self.ids: set[str] = set()
        self.assets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = dict(attrs)
        eid = attr_map.get('id')
        if eid:
            self.ids.add(eid)
        if t == 'script' and attr_map.get('src'):
            self.assets.append(attr_map['src'] or '')
        elif t == 'link' and (attr_map.get('rel') or '').lower() == 'stylesheet' and attr_map.get('href'):
            self.assets.append(attr_map['href'] or '')
        if t not in VOID_TAGS:
            self.stack.append((t, self.getpos()[0]))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        eid = attr_map.get('id')
        if eid:
            self.ids.add(eid)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in VOID_TAGS:
            return
        if not self.stack:
            self.errors.append(f'第 {self.getpos()[0]} 行有多余闭合标签 </{t}>')
            return
        top, line = self.stack[-1]
        if top != t:
            self.errors.append(f'第 {self.getpos()[0]} 行 </{t}> 与第 {line} 行 <{top}> 不匹配')
            return
        self.stack.pop()


def check_web() -> list[str]:
    fails: list[str] = []
    if not INDEX.is_file():
        return ['缺少 web/index.html']

    html_text = INDEX.read_text('utf-8')
    parser = _TagChecker()
    parser.feed(html_text)
    parser.close()
    fails.extend(parser.errors)
    for tag, line in parser.stack:
        fails.append(f'第 {line} 行 <{tag}> 未闭合')

    # 资源存在性与 ?v= 指纹一致性
    stamps: dict[str, set[str]] = {}
    for ref in parser.assets:
        if ref.startswith(('http://', 'https://', '//')):
            continue
        base, _, qs = ref.partition('?')
        fpath = WEB / base
        if not fpath.is_file():
            fails.append(f'index.html 引用了不存在的资源：{base}')
        m = re.search(r'(?:^|&)v=([^&]+)', qs)
        if m:
            stamps.setdefault(m.group(1), set()).add(base)
    if len(stamps) > 1:
        detail = ', '.join(f'{v}({len(fs)})' for v, fs in sorted(stamps.items()))
        fails.append(f'index.html 存在不一致的 ?v= 指纹：{detail}')

    # 收集 JS 中动态创建的 id，并校验所有 $('id') / getElementById('id')
    known_ids = set(parser.ids)
    js_files = sorted(WEB.glob('*.js'))
    re_dyn_id = re.compile(r'''(?:id\s*=\s*['"]([A-Za-z0-9_-]+)['"]|\bid=["']([A-Za-z0-9_-]+)["'])''')
    for jf in js_files:
        txt = jf.read_text('utf-8')
        for a, b in re_dyn_id.findall(txt):
            known_ids.add(a or b)

    # 兼容历史预留的可选 DOM ID（代码内均有判空防御）
    optional_ids = frozenset({
        'jwTodayStrip', 'jwWebvpnToggle', 'jwProgSyncBtn', 'jwExamSyncBtn', 'jwProfileSyncBtn',
    })
    re_lookup = re.compile(r'''(?:\$\(|document\.getElementById\()\s*['"]([A-Za-z0-9_-]+)['"]\s*\)''')
    for jf in js_files:
        if jf.name.endswith('.bundle.js'):
            continue
        txt = jf.read_text('utf-8')
        for lineno, line in enumerate(txt.splitlines(), 1):
            if line.lstrip().startswith(('//', '*')):
                continue
            for m in re_lookup.finditer(line):
                eid = m.group(1)
                if eid not in known_ids and eid not in optional_ids:
                    fails.append(f'{jf.name}:{lineno} 引用了未定义 DOM ID：#{eid}')
            if 'is-err>' in line:
                fails.append(f'{jf.name}:{lineno} 疑似把 is-err 写成 HTML 属性而非 class')

    # innerHTML 转义检查：把用户/服务端数据直接拼进 innerHTML 是 XSS 入口。
    # 规则只抓最明确的危险形态 —— `+ obj.prop +` 直接拼接、且该片段没有
    # esc(...) / String(...) / Number(...) 包裹。字面量和已转义的不报。
    re_html_assign = re.compile(r'\.innerHTML\s*\+?=\s*([^;]*);', re.S)
    re_bare_concat = re.compile(r'\+\s*([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+)\s*\+')
    safe_fields = frozenset({'length', 'size', 'width', 'height', 'index', 'count'})
    for jf in js_files:
        if jf.name.endswith('.bundle.js'):
            continue
        txt = jf.read_text('utf-8')
        for m in re_html_assign.finditer(txt):
            expr = m.group(1)
            lineno = txt[:m.start()].count('\n') + 1
            for bm in re_bare_concat.finditer(expr):
                var = bm.group(1)
                field = var.rsplit('.', 1)[-1]
                if field in safe_fields:
                    continue
                # 前面紧邻 esc( 的不算（esc 里通常还会嵌套括号，这里只做粗判）
                before = expr[max(0, bm.start() - 12):bm.start()]
                if 'esc(' in before or 'String(' in before or 'Number(' in before:
                    continue
                fails.append(
                    f'{jf.name}:{lineno} innerHTML 拼接了未转义的 {var}（用 esc() 包一层）')

    # build.gradle 与 version.json 对齐校验
    try:
        g_txt = GRADLE.read_text('utf-8')
        g_ver = re.search(r"versionName\s+'([^']+)'", g_txt)
        g_code = re.search(r'versionCode\s+(\d+)', g_txt)
        v_obj = json.loads(VERSION_JSON.read_text('utf-8'))
        if g_ver and g_ver.group(1) != str(v_obj.get('version') or ''):
            fails.append(f"versionName({g_ver.group(1)}) 与 version.json({v_obj.get('version')}) 不一致")
        if g_code and int(g_code.group(1)) != int(v_obj.get('code') or 0):
            fails.append(f"versionCode({g_code.group(1)}) 与 version.json code({v_obj.get('code')}) 不一致")
    except Exception as exc:                             # noqa: BLE001
        fails.append(f'版本号校验失败：{exc}')

    return fails


def main() -> int:
    fails = check_web()
    if fails:
        for item in fails:
            print(f'[FAIL] {item}', file=sys.stderr)
        print(f'前端静态自检：{len(fails)} 项不通过', file=sys.stderr)
        return 1
    print('[通过] 前端静态自检全部通过（HTML 配对 / 资源指纹 / DOM ID / 版本对齐）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
