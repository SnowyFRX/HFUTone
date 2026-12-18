"""HAR 脱敏 + 答题相关请求提取。

浏览器导出的 HAR 里带着你全部请求的 Cookie / Authorization，绝不能直接外发。
这个脚本做三件事：
  1. 只保留与答题/题目相关的条目（problem / answer / retry / lesson / rollcall /
     presentation / on-lesson / ws），其余全丢；
  2. Cookie / Authorization / set-auth / Set-Cookie 一律打码，只留字段名与前 8 位；
  3. 输出一份精简 JSON，字段名与结构原样保留（这才是要看的）。

用法：
    python tools/sanitize_har.py ykt.har
    python tools/sanitize_har.py ykt.har -o ykt-clean.json
    python tools/sanitize_har.py ykt.har --all     # 不筛 URL，保留全部条目（仍脱敏）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# 关心的路径关键词（小写匹配）
KEEP_HINTS = (
    'problem', 'answer', 'retry', 'lesson', 'rollcall',
    'presentation', 'on-lesson', 'checkin', 'fetch',
)

# 需要整段打码的请求/响应头（小写）
SECRET_HEADERS = {
    'cookie', 'set-cookie', 'authorization', 'set-auth',
    'x-csrf-token', 'csrf-token', 'x-uid',
}

# body 里这些键的值要打码
SECRET_KEYS = {
    'cookie', 'sessionid', 'csrftoken', 'csrf', 'token', 'auth',
    'authorization', 'bearer', 'lesson_token', 'lessontoken',
    'userid', 'user_id', 'uid', 'studentid', 'student_id',
    'sign', 'signature', 'secret', 'password', 'pwd',
}


def mask_value(v: str, keep: int = 8) -> str:
    s = str(v or '')
    if not s:
        return ''
    if len(s) <= keep:
        return s[:2] + '***'
    return f'{s[:keep]}…(len={len(s)})'


def mask_cookie_string(raw: str) -> str:
    """sessionid=abc123; csrftoken=xyz -> sessionid=***; csrftoken=***"""
    out = []
    for seg in str(raw or '').split(';'):
        seg = seg.strip()
        if not seg:
            continue
        if '=' in seg:
            name = seg.split('=', 1)[0].strip()
            out.append(f'{name}=***')
        else:
            out.append(seg)
    return '; '.join(out)


def scrub_json(obj, depth: int = 0):
    """递归打码 JSON 里的敏感键（保留键名与类型，只改值）。"""
    if depth > 12:
        return obj
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            lk = str(k).lower()
            if lk in SECRET_KEYS and not isinstance(v, (dict, list)):
                out[k] = mask_value(v)
            else:
                out[k] = scrub_json(v, depth + 1)
        return out
    if isinstance(obj, list):
        return [scrub_json(x, depth + 1) for x in obj]
    return obj


def scrub_text_body(text: str) -> str:
    """body 是 JSON 就按 JSON 打码，否则原样返回（可能不是 JSON）。"""
    s = str(text or '')
    if not s.strip():
        return s
    stripped = s.strip()
    if stripped[:1] in ('{', '['):
        try:
            return json.dumps(scrub_json(json.loads(stripped)),
                              ensure_ascii=False, indent=2)
        except (ValueError, TypeError):
            pass
    return s


def scrub_headers(headers: list) -> list:
    out = []
    for h in headers or []:
        if not isinstance(h, dict):
            continue
        name = str(h.get('name') or '')
        value = str(h.get('value') or '')
        ln = name.lower()
        if ln in SECRET_HEADERS:
            if ln in ('cookie', 'set-cookie'):
                value = mask_cookie_string(value)
            else:
                value = mask_value(value)
        out.append({'name': name, 'value': value})
    return out


def url_of(entry: dict) -> str:
    return str(((entry.get('request') or {}).get('url')) or '')


def is_interesting(entry: dict) -> bool:
    u = url_of(entry).lower()
    return any(h in u for h in KEEP_HINTS)


def sanitize_entry(entry: dict) -> dict:
    req = dict(entry.get('request') or {})
    res = dict(entry.get('response') or {})

    req_out = {
        'method': req.get('method'),
        'url': url_of(entry),
        'headers': scrub_headers(req.get('headers')),
    }
    pd = req.get('postData') or {}
    if pd:
        req_out['postData'] = {
            'mimeType': pd.get('mimeType'),
            'text': scrub_text_body(pd.get('text')),
        }

    content = (res.get('content') or {})
    res_out = {
        'status': res.get('status'),
        'statusText': res.get('statusText'),
        'headers': scrub_headers(res.get('headers')),
        'content': {
            'mimeType': content.get('mimeType'),
            'text': scrub_text_body(content.get('text')),
        },
    }

    return {
        'startedDateTime': entry.get('startedDateTime'),
        'time': entry.get('time'),
        'request': req_out,
        'response': res_out,
    }


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass

    ap = argparse.ArgumentParser(description='HAR 脱敏 + 答题请求提取')
    ap.add_argument('har', help='浏览器导出的 .har 文件')
    ap.add_argument('-o', '--out', help='输出路径（默认 <har名>-clean.json）')
    ap.add_argument('--all', action='store_true', help='不筛 URL，保留全部条目')
    args = ap.parse_args()

    src = Path(args.har)
    if not src.exists():
        print(f'找不到 {src}')
        return 1
    try:
        raw = json.loads(src.read_text('utf-8', errors='replace'))
    except ValueError as exc:
        print(f'HAR 不是合法 JSON：{exc}')
        print('确认导出的是「Save all as HAR with content」，不是别的格式。')
        return 1

    log = raw.get('log') or {}
    entries = log.get('entries') or []
    if not entries:
        print('HAR 里没有请求条目。导出时可能没勾 Preserve log，或页面没加载完。')
        return 1

    kept = []
    skipped = 0
    for e in entries:
        if not isinstance(e, dict):
            continue
        if args.all or is_interesting(e):
            kept.append(sanitize_entry(e))
        else:
            skipped += 1

    out_path = Path(args.out) if args.out else src.with_name(src.stem + '-clean.json')
    doc = {
        '_note': '已脱敏：Cookie/Authorization/set-auth 与敏感 JSON 字段已打码。'
                 '字段名与结构保留原样。',
        '_source': src.name,
        '_totalEntries': len(entries),
        '_kept': len(kept),
        '_skipped': skipped,
        'entries': kept,
    }
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), 'utf-8')

    print(f'原始条目 {len(entries)}，保留 {len(kept)}，跳过 {skipped}')
    print(f'输出 {out_path}  ({out_path.stat().st_size:,} B)')
    print()
    if kept:
        print('保留的请求：')
        for e in kept[:30]:
            rq = e['request']
            print(f'  {rq.get("method")} {rq.get("url")}  -> {e["response"].get("status")}')
        if len(kept) > 30:
            print(f'  … 另有 {len(kept) - 30} 条')
    else:
        print('一条答题相关请求都没找到。可能老师这题走的是 WebSocket ——')
        print('重新导出时用 --all，或者告诉我，我给 WS 抓取方案。')
    print()
    print('把这个文件发给我即可。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
