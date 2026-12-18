"""按天/关键字查日志：日期列表、筛选、截断、日期不存在时的回退。"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import diag                                        # noqa: E402

FAILS = []


def check(ok, what):
    print(('  [PASS] ' if ok else '  [FAIL] ') + what)
    if not ok:
        FAILS.append(what)


tmp = Path(tempfile.mkdtemp(prefix='yktlogs-'))
(tmp / 'ykt-20261214.log').write_text(
    '09:01:00  开始上课\n'
    '09:02:00  [扫码] web code=50033\n'
    '09:03:00  [签到] 50070 DYNAMIC_QR_CODE\n'
    '11:00:00  下课\n', 'utf-8')
(tmp / 'ykt-20261213.log').write_text('08:00:00 昨天那一节\n', 'utf-8')
(tmp / 'not-a-log.txt').write_text('忽略我', 'utf-8')

orig = diag._log_dir
diag._log_dir = lambda: tmp
try:
    print('--- 1. 日期列表 ---')
    dates = diag.log_dates()
    check(dates[:2] == ['20261214', '20261213'], f'新的在前、非日志文件不算，实际 {dates}')

    print('--- 2. 默认读最近一天的全部 ---')
    r = diag.read_log()
    check(r['date'] == '20261214', f'默认应落到最近一天，实际 {r["date"]}')
    check(len(r['lines']) == 4 and r['total'] == 4, f'应有 4 行，实际 {len(r["lines"])}')

    print('--- 3. 关键字筛 ---')
    r = diag.read_log(keyword='50070')
    check(len(r['lines']) == 1 and '50070' in r['lines'][0], '筛出 50070 那一行')
    r = diag.read_log(keyword='扫码')
    check(r['total'] == 1 and r['shown'] == 1, '筛出扫码那一行')

    print('--- 4. 条数上限只影响显示，不影响 total ---')
    r = diag.read_log(limit=2)
    check(r['total'] == 4 and r['shown'] == 2, f'total/shown 应为 4/2，实际 {r["total"]}/{r["shown"]}')
    check(r['lines'][-1].startswith('11:00'), '取的是最后 2 行')

    print('--- 5. 指定旧日期 / 日期不存在回退 ---')
    r = diag.read_log(date='20261213')
    check(r['date'] == '20261213' and '昨天' in r['lines'][0], '能读指定日期')
    r = diag.read_log(date='19990101')
    check(r['date'] == '20261214', f'不存在的日期退到最近一天，实际 {r["date"]}')

    print('--- 6. 超长行被截断，不撑爆页面 ---')
    (tmp / 'ykt-20261212.log').write_text('x' * 2000 + '\n', 'utf-8')
    r = diag.read_log(date='20261212', line_max=500)
    check(len(r['lines'][0]) == 500, f'应截到 500 字，实际 {len(r["lines"][0])}')

    print('--- 7. 目录里没有日志 ---')
    empty = Path(tempfile.mkdtemp(prefix='yktempty-'))
    diag._log_dir = lambda: empty
    r = diag.read_log()
    check(r['dates'] == [] and r['lines'] == [], '空目录返回空结果，不抛')
finally:
    diag._log_dir = orig

print()
print('共 %d 项失败' % len(FAILS))
sys.exit(1 if FAILS else 0)
