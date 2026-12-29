"""diag 的自检：报告要素、脱敏、日志截断、文件名、导出落盘。

不联网，也不碰真实的 .config：先把 yktcore 的配置与日志目录指到临时目录，再造
一份带假凭据的配置和日志。所以下面这些 cookie / token / 手机号都只是夹具 ——
2026-11-24 出过一次登录态泄露，这个文件本身也不能变成新的泄露点。
"""
import json
import os
import re
import sys
import atexit
import shutil
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
import yktcore                                                   # noqa: E402
import diag                                                      # noqa: E402


def _mktmp(tag: str = 't') -> Path:
    """建一个跑完自动删的临时目录。

    以前直接 mkdtemp() 不清理，一次 check_all 留几个，
    十天堆出 2000 多个目录（2026-12-15 清理）。
    prefix 带 hfutone- 是为了让 .gitignore 的 hfutone-*/ 兜住漏网的情况。
    """
    p = Path(tempfile.mkdtemp(prefix='hfutone-%s-' % tag))
    atexit.register(shutil.rmtree, p, True)
    return p

WEB = ROOT / 'web'

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


# --------------------------------------------------------------- 假夹具
COOKIE = 'sess-' + 'Q' * 40
TOKEN = 'T0K3N-' + 'z' * 36
UNIQUE = 'u' * 32
USER_ID = '20210001'
NAME = '欧阳小明'
PHONE = '13901234567'
LAT, LNG = '31.860123', '117.280456'
ADDR = '合肥工业大学翡翠湖校区'

tmp = _mktmp('diag')
cfg = tmp / 'config'
logs = cfg / 'logs'
logs.mkdir(parents=True, exist_ok=True)
yktcore.CONFIG_DIR = cfg
yktcore.CONFIG_FILE = cfg / 'ykt.json'
yktcore.LOG_DIR = logs


def dump(name, obj):
    (cfg / name).write_text(json.dumps(obj, ensure_ascii=False), 'utf-8')


dump('ykt.json', {'cookie': COOKIE,
                  'user': {'userId': USER_ID, 'name': NAME, 'school': '合肥工业大学'}})
dump('cx.json', {'uniqueId': UNIQUE, 'cookie': COOKIE})
dump('session.json', {'username': NAME, 'token': TOKEN, 'ts': 1764460000.0})
dump('settings.json', {
    'autoPlay': True,
    'streams': {'teacher': True, 'student': False, 'ppt': False},
    'ppt': {'fps': 20, 'quality': 4},
    'ykt': {'signMode': 'app', 'autoSign': False},
    'cx': {'autoScan': True, 'autoSign': False,
           'location': {'address': ADDR,
                        'lat': float(LAT), 'lng': float(LNG)}},
    'autoSign': {'pollIntervalSec': 180,
                 'webhookUrl': 'https://oapi.dingtalk.com/robot/send?access_token=' + 'H' * 24},
})
dump('courses.json', [{'name': 'place'}] * 5)
ROOMMATE = '王五测试'
dump('ykt-accounts.json', {
    'version': 1, 'activeId': '',
    'accounts': [{'id': 'acc_1234abcd', 'name': ROOMMATE, 'userId': '20219999'}],
})
_ev_line = json.dumps({
    'ts': 1764460062, 'time': '08:01:02', 'platform': 'cx', 'trigger': 'IM秒签',
    'name': '概率论与数理统计', 'status': 'signed',
    'detail': f'学生 {NAME} 与帮签室友 {ROOMMATE} 签到成功（完整真实 9 字段长 JSON 行，确保超过 160 字符不被 _read_tail 截断）',
    'refId': '400012345678', 'category': 'signin',
}, ensure_ascii=False)
assert len(_ev_line) > 160, '夹具必须超过 LINE_MAX(160) 才测得出截断回归'
(cfg / 'cx-events.jsonl').write_text(_ev_line + '\n', 'utf-8')

# 日志：500 行，末尾两行是「带凭据的那种」
lines = ['09:00:00  L%04d  probe line' % i for i in range(1, 499)]
lines.append('09:00:00  L0499  [HTTP] GET https://changjiang.yuketang.cn/api'
             '?sessionid=%s  status=200' % COOKIE)
lines.append('09:00:01  L0500  [签到] 学生 %s 手机 %s 坐标 %s,%s'
             % (NAME, PHONE, LAT, LNG))
(logs / 'ykt-20261129.log').write_text('\n'.join(lines) + '\n', 'utf-8')
# 更早的一份：截断应该够不着它
(logs / 'ykt-20261128.log').write_text(
    '\n'.join('O%04d old line' % i for i in range(1, 51)) + '\n', 'utf-8')

VERSION = str(json.loads((WEB / 'version.json').read_text('utf-8')).get('version') or '')

print('--- 0. 夹具 ---')
check(bool(VERSION), 'web/version.json 里有版本号（%s）' % (VERSION or '空'))
check(len(lines) == 500, '造了 500 行日志（多出 200 行，才测得出截断）')

print('--- 1. 报告要素 ---')
report = diag.build_report(WEB)
check(VERSION and VERSION in report, '带版本号 %s' % VERSION)
check('生成时间' in report and '平台' in report, '带生成时间与平台')
check('Windows' in report or 'Android' in report or 'linux' in report,
      '平台写明了是什么系统')
for section in ('守护状态', '最近签到记录', '配置摘要', '最近 30 行日志'):
    check(section in report, '有「%s」这一段' % section)
check('这一段没生成出来' not in report, '各诊断段均正常生成，无 NameError/异常降级')
check('概率论与数理统计: signed' in report, '最近签到记录段正常解析超过 160 字符的完整 9 字段 JSONL')
check(ROOMMATE not in report, 'ykt-accounts.json 里的帮签室友姓名在诊断报告中被脱敏')
check(('版本      : <redacted>' not in report), '版本号没被脱敏规则误伤')

print('--- 2. 脱敏：假凭据原值一个字都不能出现 ---')
for label, secret in (('cookie/sessionid', COOKIE), ('token', TOKEN),
                      ('uniqueId', UNIQUE), ('userId', USER_ID),
                      ('姓名', NAME), ('手机号', PHONE),
                      ('纬度', LAT), ('经度', LNG), ('地址', ADDR),
                      ('webhook 里的 access_token', 'H' * 24)):
    check(secret not in report, '%s 不出现在报告里' % label)
check('<redacted>' in report, '该抹的地方留下了 <redacted> 记号')

print('--- 3. 日志只取最近 30 行（剪贴板/微信单条放不下太长的）---')
check('L0500' in report, '最新一行在里面')
check('L0471' in report, '第 471 行（倒数第 30 行）也在')
check('L0470' not in report, '第 470 行被截掉')
check('O0050' not in report, '更早的日志文件没被带进来')
check(report.count('probe line') <= 30,
      '正文里的日志行数不超过 30（实际 %d）' % report.count('probe line'))
check(len(diag.tail_lines(30)) == 30, 'tail_lines(30) 正好 30 行')

print('--- 4. 文件名格式 hfutone-diag-YYYYmmdd-HHMMSS.txt ---')
out_dir = tmp / 'out'
path = diag.export(WEB, out_dir=out_dir)
check(bool(re.fullmatch(r'hfutone-diag-\d{8}-\d{6}\.txt', path.name)),
      '文件名合规（%s）' % path.name)
check(path.parent == out_dir, '落到指定的目录')
check(path.is_file(), '文件真的存在')

print('--- 5. 导出能读回，且读回的内容也已脱敏 ---')
text = path.read_text('utf-8')
check('HFUTone 诊断报告' in text, '读回的是诊断报告')
check(VERSION in text, '读回内容里有版本号')
check(COOKIE not in text and TOKEN not in text and PHONE not in text,
      '落盘的文件同样不含凭据')
check(path.stat().st_size > 0, '非空（%d 字节）' % path.stat().st_size)

print('--- 5b. 写不进去时给可展示的文案，不抛 traceback ---')
blocked = tmp / 'blocked.txt'
blocked.write_text('x', 'utf-8')
err = None
try:
    diag.export(WEB, out_dir=blocked)
except diag.DiagError as exc:
    err = str(exc)
except Exception as exc:                                    # noqa: BLE001
    err = '未预期的异常类型 %r' % (exc,)
check(bool(err) and len(err) <= 200, '失败时抛 DiagError 且文案可展示（%s）' % err)

print('--- 6. prune_logs 只删过期的 ykt-*.log ---')
old = logs / 'ykt-20200101.log'
old.write_text('old\n', 'utf-8')
fresh = logs / 'ykt-20991231.log'
fresh.write_text('new\n', 'utf-8')
other = logs / 'client-errors.log'
other.write_text('x\n', 'utf-8')
stamp = time.time() - 30 * 86400
os.utime(old, (stamp, stamp))
os.utime(other, (stamp, stamp))
gone = yktcore.prune_logs(7)
check(not old.exists(), '30 天前的 ykt-*.log 被删掉')
check(gone >= 1, '返回删掉的个数（%d）' % gone)
check(fresh.exists(), '新日志没被动')
check(other.exists(), '不匹配 ykt-*.log 的文件不碰')

print('--- 7. 脱敏函数本身 ---')
masked = diag.redact('sessionid=%s; Cookie: %s' % (COOKIE, UNIQUE), names=[])
check(COOKIE not in masked, 'redact() 抹掉 sessionid= 后面的值')
check(UNIQUE not in masked, 'redact() 抹掉 Cookie: 后面的值')
check(NAME not in diag.redact('学生 %s 签到成功' % NAME, names=[NAME]),
      '按名单抹掉正文里出现的真名')
check(PHONE not in diag.redact('手机 %s' % PHONE, names=[]), '抹手机号')
check(LAT not in diag.redact('坐标 %s' % LAT, names=[]), '抹经纬度')

print('--- 8. 平台判定与落地目录 ---')
check(isinstance(diag.is_android(), bool), 'is_android() 能给出明确结论')
# 安卓那条路只能在真机上跑，但「从配置目录推外部私有目录」是可以算出来的：
# Boot.java 传的配置目录是 <getFilesDir()>/config，包名就是 files 的上一级。
real_cfg = yktcore.CONFIG_DIR
fake_cfg = tmp / 'com.hfutone.app' / 'files' / 'config'
fake_cfg.mkdir(parents=True, exist_ok=True)
yktcore.CONFIG_DIR = fake_cfg
try:
    cands = [p.as_posix() for p in diag._android_dirs()]        # 私有函数，测试用
finally:
    yktcore.CONFIG_DIR = real_cfg
check(any(p.endswith('Android/data/com.hfutone.app/files') for p in cands),
      '安卓候选目录推到了 Android/data/com.hfutone.app/files')
check(all('com.hfutone.app' in p for p in cands), '每一条候选都带了包名')
target = diag.export_dir()
check(target.is_dir(), 'export_dir() 是一个真实存在的目录（%s）' % target)

print('--- 9. 诊断报告包含 logs/frontend.log ---')
fe_log = logs / 'frontend.log'
fe_log.write_text('{"kind":"error","message":"boom-from-frontend-log"}\n', 'utf-8')
rep_fe = diag.build_report(ROOT / 'web', sections=['config', 'client'])
check('frontend.log' in rep_fe, '诊断报告 config/client 段包含 frontend.log 标识')
check('boom-from-frontend-log' in rep_fe, '诊断报告 client 段包含 logs/frontend.log 末尾内容')

print()
if fails:
    print(f'{len(fails)} 条不通过')
    sys.exit(1)
print('diag 自检全部通过')