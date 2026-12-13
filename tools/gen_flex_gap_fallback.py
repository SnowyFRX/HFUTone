"""生成 flex-gap 兜底样式（只给 Chromium < 84 用）。

背景：桌面端 PyQt5 5.15.11 / Qt 5.15.2 的 QtWebEngine 内核是
**Chromium 83.0.4103.122**（从 Qt5WebEngineCore.dll 里读出来的），
而 flex 布局的 `gap` 从 Chromium 84 才支持。项目里有 170 处
`display:flex` + `gap`，在桌面端全部失效，按钮/卡片间距会紧贴。

方案：扫描 web/*.css，为每个 flex 容器的子元素生成 `margin-left` /
`margin-top` 兜底，输出到 web/flex-gap-fallback.css。这个文件**只在
Chromium < 84 时由 index.html 动态加载**，现代浏览器（安卓 WebView、
WebView2）完全不加载，零影响。

用法：
    python tools/gen_flex_gap_fallback.py
    python tools/gen_flex_gap_fallback.py --check   # CI：与源码不一致就退出 1
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / 'web'
OUT = WEB / 'flex-gap-fallback.css'
HEADER = (
    '/* 自动生成，勿手改 —— 由 tools/gen_flex_gap_fallback.py 生成。\n'
    '   只给 Chromium < 84 加载（桌面 QtWebEngine 5.15.2 = Chromium 83）。\n'
    '   flex 的 gap 从 Chromium 84 才支持，这里用子元素 margin 兜底。 */\n'
)


def strip_comments(css: str) -> str:
    return re.sub(r'/\*.*?\*/', '', css, flags=re.S)


def iter_rules(css: str, media: str = ''):
    """遍历 CSS 规则，产出 (media, selector, body)。

    递归处理 @media：遇到 @media 就把它的 body 再扫一遍，把条件带下去。
    这样生成的兜底规则仍包在同样的媒体查询里，不会破坏响应式。
    """
    css = strip_comments(css)
    i = 0
    n = len(css)
    while i < n:
        j = css.find('{', i)
        if j < 0:
            break
        head = css[i:j].strip()
        depth = 1
        k = j + 1
        while k < n and depth:
            if css[k] == '{':
                depth += 1
            elif css[k] == '}':
                depth -= 1
            k += 1
        body = css[j + 1:k - 1]
        if head.startswith('@media'):
            yield from iter_rules(body, head)
        elif head.startswith('@'):
            # @keyframes / @font-face / @supports：不产规则
            pass
        elif head:
            yield media, head, body
        i = k


def gap_value(body: str, is_col: bool = False) -> str:
    m = re.search(r'(?:^|;)\s*gap\s*:\s*([^;]+)', body)
    if not m:
        return ''
    v = m.group(1).strip()
    v = v.replace('!important', '').strip()
    if not v or v in ('0', '0px', 'normal'):
        return ''
    # gap 可能是 "10px 20px"（row-gap column-gap）：列方向取第一个，行方向取最后一个。
    parts = v.split()
    return parts[0] if is_col else parts[-1]


def build() -> str:
    lines: list[str] = [HEADER]
    auto_lines: list[str] = []
    total = 0
    for css_file in sorted(WEB.glob('*.css')):
        if css_file.name == OUT.name:
            continue
        css = css_file.read_text('utf-8', errors='replace')
        for media, selector, body in iter_rules(css):
            sels = [s.strip() for s in selector.split(',') if s.strip()]
            if not sels:
                continue
            # 收集显式 margin-left/top: auto 规则，末尾回补 !important，防止被兜底 margin 冲掉右对齐
            for prop_auto in ('margin-left', 'margin-top'):
                if re.search(rf'(?:^|;)\s*{prop_auto}\s*:\s*auto\b', body):
                    indent = '  ' if media else ''
                    if media:
                        auto_lines.append(f'{media} {{')
                    for sel in sels:
                        auto_lines.append(f'{indent}{sel} {{ {prop_auto}: auto !important; }}')
                    if media:
                        auto_lines.append('}')
            if 'gap' not in body:
                continue
            if not re.search(r'display\s*:\s*(inline-)?flex', body):
                continue
            is_col = bool(re.search(r'flex-direction\s*:\s*column', body))
            gap = gap_value(body, is_col=is_col)
            if not gap:
                continue
            prop = 'margin-top' if is_col else 'margin-left'
            indent = '  ' if media else ''
            if media:
                lines.append(f'{media} {{')
            for sel in sels:
                # 排除 .mo-pill（绝对定位首子元素）与 [hidden] 隐藏节点，避免首个可见元素被顶偏
                lines.append(
                    f'{indent}{sel} > :not(.mo-pill):not([hidden]) ~ :not(.mo-pill):not([hidden])'
                    f' {{ {prop}: {gap} !important; }}'
                )
                total += 1
            if media:
                lines.append('}')
    if auto_lines:
        lines.append('')
        lines.append('/* 保留原本显式声明的 margin-left/top: auto 右对齐/贴底元素 */')
        lines.extend(auto_lines)
    lines.append('')
    print(f'生成 {total} 条 flex-gap 兜底规则（保留 {len(auto_lines)} 条 auto 对齐）')
    return '\n'.join(lines)


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true', help='只校验不写盘')
    args = ap.parse_args()

    content = build()
    if args.check:
        cur = OUT.read_text('utf-8') if OUT.exists() else ''
        if cur != content:
            print('flex-gap-fallback.css 与源码不一致，跑 python tools/gen_flex_gap_fallback.py')
            return 1
        print('flex-gap-fallback.css 是最新的')
        return 0
    OUT.write_text(content, 'utf-8', newline='\n')
    print(f'已写 {OUT} ({OUT.stat().st_size:,} B)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
