"""免扫码签到实验开关（设置 ykt.scanFreeFirst / signin_full scan_free_first）自检。

覆盖：
- 开关关闭：不出现 source=91，调用序列保持原样
- 开关开启 + 91 成功：优先走免扫码通道，走统一成功判定，channel=scanfree
- 开关开启 + 91 失败（50070 / 异常）：原样回退现有流程
- 开关开启 + 91 成功但老师未发起签到：joined，不误报已签
- scan 模式无码 / both 有码：91 优先，失败才走原有分支
"""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import yktapi
import yktcore


def resp(code, msg='', lesson_token=''):
    body = '{"code":%d,"msg":"%s","data":{"lessonToken":"%s"}}' % (code, msg, lesson_token)
    return yktcore.Resp(200, body, '')


class FakeStore:
    def __init__(self):
        self.marked = []

    def get_cookie(self):
        return 'k=v'

    def get_app_cookie(self):
        return 'app=1'

    def save_cookie(self, c):
        return True

    def get_user(self):
        return {}

    def mark_checked(self, lid):
        self.marked.append(lid)
        return True

    def load_checked(self):
        return {}


class FakeYkt(yktapi.Ykt):
    """只测通道选择与回退，网络全部打桩。"""

    def __init__(self, scanfree_resp=None, scanfree_exc=None,
                 app_identity=False, n_act=1):
        self.store = FakeStore()
        self._creds = {}
        self._lock = threading.RLock()
        self.calls = []
        self._scanfree_resp = scanfree_resp
        self._scanfree_exc = scanfree_exc
        self._app_identity_flag = app_identity
        self._n_act = n_act

    @property
    def app_identity(self):
        return self._app_identity_flag

    def _scanfree_result(self):
        if self._scanfree_exc is not None:
            exc, self._scanfree_exc = self._scanfree_exc, None
            raise exc
        return self._scanfree_resp or resp(50070, 'DYNAMIC_QR')

    def _with_cred(self, lesson_id, r):
        if yktcore.jcode(r.body) == 0:
            return r, yktapi.Cred(lesson_id, 'b', 't')
        return r, yktapi.Cred()

    def checkin(self, lesson_id, source=91, extra_headers=None, ticket=''):
        self.calls.append('checkin:%s' % source)
        if source == yktapi.SCANFREE_SOURCE:
            return self._with_cred(lesson_id, self._scanfree_result())
        return resp(50070, 'DYNAMIC_QR'), yktapi.Cred()

    def app_checkin(self, lesson_id, user_id=None, ticket='', source=91):
        self.calls.append('app:%s' % source)
        if source == yktapi.SCANFREE_SOURCE:
            return self._with_cred(lesson_id, self._scanfree_result())
        return resp(50070, 'DYNAMIC_QR'), yktapi.Cred()

    def scan(self, qr_url, lesson_id='', allow_lid_fetch=True):
        self.calls.append('scan')
        return resp(50070, 'DYNAMIC_QR'), yktapi.Cred()

    def rollcall(self, lesson_id, classroom_id):
        self.calls.append('rollcall')
        return self._n_act, 'x', False

    def location_checkin(self, *a, **kw):
        self.calls.append('location')
        return None

    def _signed_on_server(self, lesson_id):
        return False


fails = []


def check(cond, msg):
    if not cond:
        fails.append(msg)
        print('  [FAIL]', msg)


def run(sf=False, mode='app', qr='', **kw):
    y = FakeYkt(**kw)
    r = y.signin_full('L1', 'C1', '测试课', sign_mode=mode, qr_url=qr,
                      scan_free_first=sf)
    return r, y.calls, y


print('--- 开关关闭：不出现 source=91，调用序列保持原样 ---')
r, calls, y = run(sf=False, mode='app')
print('  calls=%s status=%s' % (calls, r['status']))
check(calls[0] == 'app:91', '安大分支默认先走 app:91（实际 %s）' % calls)
check(any(':91' in c for c in calls), '安大分支默认 source=91（实际 %s）' % calls)
check(r['status'] == 'need_scan', '动态码拒绝应为 need_scan（实际 %s）' % r['status'])

print('--- 开启 + 91 成功（web 身份）---')
r, calls, y = run(sf=True, mode='app', scanfree_resp=resp(0, ''))
print('  calls=%s status=%s channel=%s detail=%s' % (
    calls, r['status'], r.get('channel'), r.get('detail')))
check(calls[0] == 'checkin:91', '应优先尝试 checkin:91（实际 %s）' % calls)
check('app:91' not in calls and 'scan' not in calls,
      '91 成功后不该再走其它通道（实际 %s）' % calls)
check(r['status'] == 'checked' and r.get('channel') == 'scanfree',
      '应判 checked/scanfree（实际 %s）' % r)
check('免扫码' in str(r.get('detail') or ''),
      'detail 应标明免扫码通道（实际 %r）' % r.get('detail'))

print('--- 开启 + 91 成功（App 身份走 app_checkin:91）---')
r, calls, y = run(sf=True, mode='app', scanfree_resp=resp(0, ''),
                  app_identity=True)
print('  calls=%s status=%s' % (calls, r['status']))
check(calls[0] == 'app:91', 'App 身份应走 app_checkin source=91（实际 %s）' % calls)
check(r['status'] == 'checked', '应判 checked（实际 %s）' % r['status'])

print('--- 开启 + 91 回 50070：回退正常流程 ---')
r, calls, y = run(sf=True, mode='app', scanfree_resp=resp(50070, 'DYNAMIC_QR'))
print('  calls=%s status=%s' % (calls, r['status']))
check(calls[0] == 'checkin:91', '仍应先试 91（实际 %s）' % calls)
check('app:91' in calls, '91 失败后应回退 app:91（实际 %s）' % calls)
check('checkin:9' in calls, '回退后仍保留 source=9 兜底（实际 %s）' % calls)
check(r['status'] == 'need_scan', '全失败仍应 need_scan（实际 %s）' % r['status'])

print('--- 开启 + 91 抛异常：回退正常流程 ---')
r, calls, y = run(sf=True, mode='app', scanfree_exc=RuntimeError('boom'))
print('  calls=%s status=%s' % (calls, r['status']))
check(calls[0] == 'checkin:91', '仍应先试 91（实际 %s）' % calls)
check('app:91' in calls, '异常后应回退 app:91（实际 %s）' % calls)
check(r['status'] == 'need_scan', '应走到 need_scan（实际 %s）' % r['status'])

print('--- 开启 + 91 成功但老师未发起签到：joined，不误报已签 ---')
r, calls, y = run(sf=True, mode='app', scanfree_resp=resp(0, ''), n_act=0)
print('  status=%s ok=%s marked=%s' % (r['status'], r.get('ok'), y.store.marked))
check(r['status'] == 'joined', '活动 0 条应为 joined（实际 %s）' % r['status'])
check(y.store.marked == [], 'joined 不该写已签标记（实际 %s）' % y.store.marked)

print('--- 开启 + 91 返回已签到：already 也标明免扫码通道 ---')
r, calls, y = run(sf=True, mode='app', scanfree_resp=resp(0, '已签到'))
print('  status=%s detail=%s' % (r['status'], r.get('detail')))
check(r['status'] == 'already' and '免扫码' in str(r.get('detail') or ''),
      'already 应带免扫码标识（实际 %s / %r）' % (r['status'], r.get('detail')))

print('--- 开启 + 空 lessonId：不触发 91，照常走扫码/原流程 ---')
y = FakeYkt(scanfree_resp=resp(0, ''))
r = y.signin_full('', 'C1', '测试课', sign_mode='scan',
                  qr_url='https://x/y?enc=1', scan_free_first=True)
print('  calls=%s status=%s' % (y.calls, r['status']))
check(not any(':91' in c for c in y.calls),
      '空 lessonId 不该发 91（实际 %s）' % y.calls)
check(y.calls and y.calls[0] == 'scan',
      '空 lessonId 应直接走原有 scan 流程（实际 %s）' % y.calls)

print('--- 开启后 creds_for 静默补签沿用 source=91 ---')
y = FakeYkt(scanfree_resp=resp(0, ''))
y.signin_full('L1', 'C1', '测试课', sign_mode='app', scan_free_first=True)
y._creds.clear()
y.calls.clear()
cred = y.creds_for('L9')
print('  calls=%s ready=%s' % (y.calls, cred.ready))
check(y.calls and y.calls[0] == 'checkin:91',
      'creds_for 应沿用 91（实际 %s）' % y.calls)

print('--- 开启 + scan 模式无码：先试 91，失败才 need_scan ---')
r, calls, y = run(sf=True, mode='scan', qr='', scanfree_resp=resp(0, ''))
print('  成功分支 calls=%s status=%s' % (calls, r['status']))
check(calls[0] == 'checkin:91' and r['status'] == 'checked',
      'scan 无码也应先试 91（实际 %s %s）' % (calls, r['status']))
r, calls, y = run(sf=True, mode='scan', qr='', scanfree_resp=resp(50070, 'DYNAMIC_QR'))
print('  失败分支 calls=%s status=%s' % (calls, r['status']))
check(r['status'] == 'need_scan', '91 失败后 scan 无码应 need_scan（实际 %s）' % r['status'])

print('--- 开启 + both + 有码：91 成功就不走 scan ---')
r, calls, y = run(sf=True, mode='both', qr='https://x/y?enc=1',
                  scanfree_resp=resp(0, ''))
print('  calls=%s status=%s' % (calls, r['status']))
check('scan' not in calls and r['status'] == 'checked',
      '91 成功后不该再调 scan（实际 %s）' % calls)

print('--- 开启 + 已签到状态：不浪费一次 91 请求 ---')
y = FakeYkt(scanfree_resp=resp(0, ''))
r = y.signin_full('L1', 'C1', '测试课', sign_mode='app', signin_status=1,
                  scan_free_first=True)
print('  calls=%s status=%s' % (y.calls, r['status']))
check('scan' not in y.calls,
      '已签到时不该再走扫码（实际 %s）' % y.calls)

if fails:
    print(f'\n共 {len(fails)} 项失败')
    raise SystemExit(1)
print('\n免扫码实验开关全部通过')
