"""雨课堂答题接口探测工具（只探测已超时/已收题的题，不碰待作答的题）。

用途：在真实课堂上，用已超时的一道题反推正确的提交格式。
      超时的题已经没有分可扣，反复试不会造成任何损失。

安全约束（写死在代码里，不靠调用者自觉）：
  1. 只接受 closed=True 或已超时（dt+limit+ext < now）的题；不满足直接拒绝。
  2. 每个变体只发一次，不循环重试，避免触发风控。
  3. 请求体/响应体全文记录，Cookie 与 Bearer 只打前 8 位。

用法：
    python tools/probe_ykt_answer.py --list
        列出当前课堂里所有题及状态，标出哪几道可用于探测。

    python tools/probe_ykt_answer.py --probe P1234567
        对指定题目跑全部变体，打印每个变体的请求与响应。

    python tools/probe_ykt_answer.py --probe P1234567 --variant 3
        只跑第 3 个变体（想单条重试时用）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

import yktapi          # noqa: E402
import yktcore         # noqa: E402


def _mask(secret: str, keep: int = 8) -> str:
    s = str(secret or '')
    if not s:
        return '(空)'
    if len(s) <= keep:
        return s[:2] + '***'
    return f'{s[:keep]}…(len={len(s)})'


def _safe_cookie(cookie: str) -> str:
    """Cookie 里逐个 name=value 打码，只留名字。"""
    parts = []
    for seg in str(cookie or '').split(';'):
        seg = seg.strip()
        if not seg:
            continue
        if '=' in seg:
            name = seg.split('=', 1)[0]
            parts.append(f'{name}=***')
        else:
            parts.append(seg)
    return '; '.join(parts)


def _is_probeable(q: dict, now: float) -> tuple[bool, str]:
    """判定一道题能不能拿来探测。返回 (可否, 原因)。"""
    if q.get('answered'):
        return False, '已作答（再试无意义）'
    dt = int(q.get('dt') or 0)
    limit = int(q.get('limitSec') or 0)
    ext = int(q.get('extendSec') or 0)
    if q.get('closed'):
        return True, '已收题'
    if dt > 0 and limit > 0:
        due = dt + limit + ext
        if now > due:
            return True, f'已超时 {int(now - due)} 秒'
        return False, f'还在作答中（剩 {int(due - now)} 秒）——不能碰'
    return False, '缺少 dt/limit，无法判定是否超时'


def cmd_list(args) -> int:
    y = yktapi.Ykt()
    cookie = y.cookie
    if not cookie:
        print('没有登录态。先打开 HFUTone 登录雨课堂，再跑这个脚本。')
        return 1
    print(f'身份: {"App" if yktcore.APP_IDENTITY else "web"}')
    print(f'Cookie: {_safe_cookie(cookie)}')
    print()

    try:
        lessons = y.on_lesson()
    except Exception as exc:                     # noqa: BLE001
        print(f'拉课堂列表失败：{exc}')
        return 1
    if not lessons:
        print('当前没有进行中的课堂。探测必须在老师上课、且发过题的时候做。')
        return 1

    now = time.time()
    for row in lessons:
        lid = str(row.get('lessonId') or '')
        name = row.get('name') or row.get('courseName') or '?'
        print(f'课堂 {lid}  {name}')
        try:
            qs, err, _si = y.questions(lid, wait=8.0)
        except Exception as exc:                 # noqa: BLE001
            print(f'  拉题失败：{exc}')
            continue
        if err:
            print(f'  拉题返回错误：{err}')
            continue
        if not qs:
            print('  这节课还没有题')
            continue
        for q in qs:
            ok, why = _is_probeable(q, now)
            mark = '  [可探测]' if ok else '  [不可碰]'
            print(f'    {q.get("problemId")}  {q.get("typeName")}  '
                  f'{q.get("problemType")}  {why}{mark}')
    print()
    print('用法：python tools/probe_ykt_answer.py --probe <problemId>')
    return 0


def _variants(pid: str, ptype: int, result, dt: int, lid: str,
              bearer: str) -> list[dict]:
    """要试的 payload 变体。每个变体描述一次请求。"""
    base_item = {'problemId': pid, 'problemType': ptype, 'result': result}
    return [
        {
            'name': '1. 现行实现：/answer 裸对象 + lessonId + dt',
            'path': '/api/v3/lesson/problem/answer',
            'payload': {**base_item, 'dt': dt, 'lessonId': lid},
            'bearer': bearer,
        },
        {
            'name': '2. /answer 裸对象，不带 dt',
            'path': '/api/v3/lesson/problem/answer',
            'payload': {**base_item, 'lessonId': lid},
            'bearer': bearer,
        },
        {
            'name': '3. /answer 裸对象，只带 problemId + result',
            'path': '/api/v3/lesson/problem/answer',
            'payload': {'problemId': pid, 'result': result},
            'bearer': bearer,
        },
        {
            'name': '4. /answer 包 problems 数组',
            'path': '/api/v3/lesson/problem/answer',
            'payload': {'problems': [{**base_item, 'dt': dt}], 'lessonId': lid},
            'bearer': bearer,
        },
        {
            'name': '5. /retry 包 problems + retry_times（现行补交）',
            'path': '/api/v3/lesson/problem/retry',
            'payload': {'problems': [{**base_item, 'dt': dt,
                                      'retry_times': None,
                                      'lessonId': lid}],
                        'lessonId': lid},
            'bearer': bearer,
        },
        {
            'name': '6. /retry 包 problems，不带 retry_times',
            'path': '/api/v3/lesson/problem/retry',
            'payload': {'problems': [{**base_item, 'dt': dt, 'lessonId': lid}],
                        'lessonId': lid},
            'bearer': bearer,
        },
        {
            'name': '7. /retry 裸对象 + retry_times',
            'path': '/api/v3/lesson/problem/retry',
            'payload': {**base_item, 'dt': dt, 'retry_times': None,
                        'lessonId': lid},
            'bearer': bearer,
        },
        {
            'name': '8. /answer 驼峰 retryTimes',
            'path': '/api/v3/lesson/problem/answer',
            'payload': {**base_item, 'dt': dt, 'lessonId': lid,
                        'retryTimes': None},
            'bearer': bearer,
        },
        {
            'name': '9. /answer 不带 Bearer（看是否认证问题）',
            'path': '/api/v3/lesson/problem/answer',
            'payload': {**base_item, 'dt': dt, 'lessonId': lid},
            'bearer': '',
        },
        {
            'name': '10. /answer 带 Bearer 但不带 lessonId',
            'path': '/api/v3/lesson/problem/answer',
            'payload': {**base_item, 'dt': dt},
            'bearer': bearer,
        },
    ]


def cmd_probe(args) -> int:
    y = yktapi.Ykt()
    if not y.cookie:
        print('没有登录态。先打开 HFUTone 登录雨课堂。')
        return 1

    # 定位这道题属于哪节课，并确认它真的已超时
    target = None
    target_row = None
    now = time.time()
    for row in y.on_lesson():
        lid = str(row.get('lessonId') or '')
        qs, err, _si = y.questions(lid, wait=8.0)
        if err:
            continue
        for q in qs:
            if str(q.get('problemId') or '') == args.probe:
                target, target_row = q, row
                break
        if target:
            break

    if not target:
        print(f'没找到题目 {args.probe}。先用 --list 看看有哪些题。')
        return 1

    ok, why = _is_probeable(target, now)
    print(f'题目 {args.probe}  {target.get("typeName")}  状态：{why}')
    if not ok:
        print()
        print('拒绝探测：这道题还不能碰。')
        print('探测只允许对「已收题」或「已超时」的题做——那些题已经没分可扣。')
        print('等它超时后再来，或者挑一道你故意不答的题。')
        return 2

    lid = str(target_row.get('lessonId') or '')
    ptype = int(target.get('problemType') or 1)
    dt = int(target.get('dt') or 0)
    print(f'课堂 {lid}  题型 {ptype}  dt={dt}')

    # 拿凭据
    try:
        cred = y.creds_for(lid)
    except Exception as exc:                     # noqa: BLE001
        print(f'拿凭据失败：{exc}')
        return 1
    print(f'Bearer: {_mask(cred.bearer)}')
    print(f'lessonToken: {_mask(cred.lesson_token)}')
    print()

    # 探测用的答案：判断题用 A，其他用 A
    result = yktapi.normalize_result(ptype, 'A')
    variants = _variants(args.probe, ptype, result, dt, lid, cred.bearer)
    if args.variant:
        idx = args.variant - 1
        if not (0 <= idx < len(variants)):
            print(f'--variant 取值范围 1..{len(variants)}')
            return 1
        variants = [variants[idx]]

    print('=' * 78)
    print('注意：下面每个变体都会真实发一次请求。题目已超时，不会影响成绩。')
    print('=' * 78)
    print()

    findings = []
    for v in variants:
        print(f'--- {v["name"]}')
        url = yktcore.SERVER + v['path']
        hdr = {'Accept': 'application/json'}
        if v['bearer']:
            hdr['Authorization'] = 'Bearer ' + v['bearer']
        print(f'  POST {v["path"]}')
        print(f'  body: {json.dumps(v["payload"], ensure_ascii=False)}')
        try:
            r = yktcore.request(
                'POST', url, cookie=y.cookie,
                referer=f'{yktcore.SERVER}/lesson/fullscreen/v3/{lid}',
                data=v['payload'], timeout=25,
                extra_headers=hdr, tag='probe',
            )
        except Exception as exc:                 # noqa: BLE001
            print(f'  异常：{exc}')
            print()
            continue

        body_head = (r.body or '')[:600]
        print(f'  -> HTTP {r.status}  len={len(r.body or "")}')
        print(f'  <- {body_head}')
        code = yktcore.jcode(r.body)
        msg = str(yktcore.jstr(r.body, 'msg') or '')
        print(f'  code={code}  msg={msg}')
        findings.append({
            'variant': v['name'], 'path': v['path'],
            'status': r.status, 'code': code, 'msg': msg,
            'body': body_head,
        })
        print()
        time.sleep(1.5)          # 每个变体间隔 1.5 秒，别打成洪水

    print('=' * 78)
    print('汇总：')
    for f in findings:
        ok_mark = 'OK ' if f['code'] == 0 else '   '
        print(f'  {ok_mark} {f["variant"]}')
        print(f'        HTTP {f["status"]}  code={f["code"]}  {f["msg"][:80]}')
    print()
    print('把上面的完整输出发给我，我据此改代码。')

    # 落一份完整记录，方便事后翻
    out = ROOT / 'logs' / f'probe-{args.probe}.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        'problemId': args.probe, 'lessonId': lid, 'problemType': ptype,
        'dt': dt, 'at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'bearerMasked': _mask(cred.bearer),
        'findings': findings,
    }, ensure_ascii=False, indent=2), 'utf-8')
    print(f'完整记录已存 {out}')
    return 0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass
    ap = argparse.ArgumentParser(description='雨课堂答题接口探测（只碰已超时的题）')
    ap.add_argument('--list', action='store_true', help='列出课堂与题目状态')
    ap.add_argument('--probe', metavar='PROBLEM_ID', help='对指定题目跑变体')
    ap.add_argument('--variant', type=int, default=0, help='只跑第 N 个变体')
    args = ap.parse_args()
    if args.probe:
        return cmd_probe(args)
    if args.list:
        return cmd_list(args)
    ap.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
