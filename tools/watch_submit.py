"""盯着某道题，一旦老师发布就立刻提交（用于探测提交通道）。

背景：2026-12-10 课堂实测发现 timeline 的 problem 事件不带 problemType，
题型只在 presentation/fetch 的 slide.problem 里 —— 已由 Ykt.questions()
的 _merge_pres_meta 修正。这个脚本用修正后的链路，在题目发布瞬间提交一次，
验证 /api/v3/lesson/problem/answer 是否真的通。

用法（默认盯第 77 页那道单选题）：
    python tools/watch_submit.py
    python tools/watch_submit.py --pid 1837484420387864524 --answer B
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG = ROOT / 'dist' / 'HFUTone' / '.config'
os.environ.setdefault('YKT_CONFIG_DIR', str(CFG))
sys.path.insert(0, str(ROOT / 'src'))

import yktapi          # noqa: E402
import yktcore         # noqa: E402


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument('--lesson', required=True, help='课堂 lessonId')
    ap.add_argument('--pid', required=True, help='题目 problemId')
    ap.add_argument('--answer', required=True, help='答案，如 A / A,C,D')
    ap.add_argument('--type', type=int, default=1)
    ap.add_argument('--interval', type=float, default=3.0)
    ap.add_argument('--max-minutes', type=float, default=40.0)
    args = ap.parse_args()

    yktcore.restore_identity()
    y = yktapi.Ykt()
    print(f'身份={"App" if yktcore.APP_IDENTITY else "web"}  '
          f'盯 pid={args.pid}  答案={args.answer}  间隔={args.interval}s', flush=True)

    start = time.time()
    last_state = ''
    while (time.time() - start) < args.max_minutes * 60:
        try:
            qs, err, si = y.questions(args.lesson, wait=6)
        except Exception as exc:                    # noqa: BLE001
            print(f'[{time.strftime("%H:%M:%S")}] 拉题异常：{exc}', flush=True)
            time.sleep(args.interval)
            continue

        hit = None
        for q in qs:
            if str(q.get('problemId') or '') == args.pid:
                hit = q
                break

        if hit is None:
            state = f'未发布（当前第 {(si or 0)} 页，timeline {len(qs)} 题）'
            if state != last_state:
                print(f'[{time.strftime("%H:%M:%S")}] {state}', flush=True)
                last_state = state
            time.sleep(args.interval)
            continue

        # 出现了 = 老师已发布
        ptype = int(hit.get('problemType') or args.type)
        print(f'[{time.strftime("%H:%M:%S")}] *** 已发布！ptype={ptype} '
              f'({hit.get("typeName")}) answered={hit.get("answered")}', flush=True)
        if hit.get('answered'):
            print('服务端说已作答，不再提交', flush=True)
            return 0
        if hit.get('closed'):
            print('已收题，不再提交', flush=True)
            return 0

        cred = y.creds_for(args.lesson)
        # 必须归一化成服务端要的 JSON 数组，裸字符串会被
        # "String cannot be cast to JsonArray" 打回 500
        result = yktapi.normalize_result(ptype, args.answer)
        out = y.submit_auto(args.pid, ptype, result,
                            yktapi.now_dt_ms(), bearer=cred.bearer,
                            lesson_id=args.lesson)
        print('提交结果: ' + json.dumps(out, ensure_ascii=False), flush=True)
        return 0 if out.get('ok') else 1

    print('超时退出（题目一直没发布）', flush=True)
    return 2


if __name__ == '__main__':
    sys.exit(main())
