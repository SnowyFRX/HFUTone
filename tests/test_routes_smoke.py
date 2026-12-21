"""tests/test_routes_smoke.py —— 路由冒烟测试 + 课程缓存 + 事件落盘自检。

不联网：mock 掉外部上游（cxgeo / cxapi / updater），在本地临时端口拉起真实
ThreadingHTTPServer，逐条验证核心 GET / POST 路由不会 500 或抛 UnboundLocalError。
"""
import json
import sys
import atexit
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'web'))

import yktcore as core                                       # noqa: E402
import cxapi                                                 # noqa: E402
import cxgeo                                                 # noqa: E402
import autosign                                              # noqa: E402
import server as sv                                          # noqa: E402


def _mktmp(tag: str = 't') -> Path:
    """建一个跑完自动删的临时目录。

    以前直接 mkdtemp() 不清理，一次 check_all 留几个，
    十天堆出 2000 多个目录（2026-12-15 清理）。
    prefix 带 hfutone- 是为了让 .gitignore 的 hfutone-*/ 兜住漏网的情况。
    """
    p = Path(tempfile.mkdtemp(prefix='hfutone-%s-' % tag))
    atexit.register(shutil.rmtree, p, True)
    return p

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


tmp = _mktmp('routes')
core.CONFIG_DIR = tmp
sv.CRED_DIR = tmp
sv.CRED_FILE = tmp / 'jw-creds.json'
sv.AHU_CRED_FILE = tmp / 'jw-creds-ahu.json'
sv.CARD_CRED_FILE = tmp / 'card-creds.json'
sv.CARD = sv.ycard.YcardClient(cache_path=tmp / 'ycard.json')
sv.SETTINGS_FILE = tmp / 'settings.json'

# Mock 上游外部接口，保证完全离线可测
cxgeo.search = lambda kw, key='', **k: (
    [{'title': '工大屯溪路', 'address': '合肥市包河区', 'lat': 31.8447, 'lng': 117.2954}], ''
)
cxgeo.suggest = lambda kw, key='', **k: (
    [{'title': '工大翡翠湖', 'address': '合肥市经开区', 'lat': 31.7659, 'lng': 117.1855}], ''
)

scan_calls = []
sv.CX.scan = lambda force=True, fast=False: (
    scan_calls.append((force, fast)) or {'ok': True, 'signs': [], 'courses': []}
)

srv = ThreadingHTTPServer(('127.0.0.1', 0), sv.Handler)
port = srv.server_address[1]
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()
BASE = f'http://127.0.0.1:{port}'


def req(method, path, body=None):
    data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    r.add_header('Origin', BASE)
    if data is not None:
        r.add_header('Content-Type', 'application/json')
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')


print('--- 1. 核心 GET 路由冒烟（全部非 500） ---')
GET_ROUTES = (
    '/',
    '/version.json',
    '/api/settings',
    '/api/autosign/state',
    '/api/autosign/report',
    '/api/update/status',
    '/api/cx/state',
    '/api/cx/accounts',
    '/api/cx/im/status',
    '/api/cx/courses',
    '/api/cx/face',
    '/api/cx/place/search?kw=%E5%B7%A5%E5%A4%A7',
    '/api/cx/place/suggest?kw=%E5%B7%A5%E5%A4%A7',
    '/api/cx/scan?force=0&fast=1',
    '/api/ykt/state',
    '/api/ykt/accounts',
    '/api/ykt/applogin/state',
    '/api/jw/state',
    '/api/card/state',
    '/api/card/paycode',
    '/api/diag/text?sections=header,events',
)
for path in GET_ROUTES:
    code, text = req('GET', path)
    check(code != 500 and code < 500, f'GET {path} -> HTTP {code}')
    if path.startswith('/api/'):
        try:
            obj = json.loads(text)
            check(isinstance(obj, dict), f'GET {path} 返回合法 JSON 对象')
        except ValueError:
            check(False, f'GET {path} 返回非法 JSON')

print('--- 2. 核心 POST 路由冒烟（含 fast 透传与课程位置记忆增删） ---')
scan_calls.clear()
code, text = req('POST', '/api/cx/scan', {'force': False, 'fast': 1})
check(code == 200 and scan_calls == [(False, True)],
      f'POST /api/cx/scan 正确透传 fast=True（实际 {scan_calls}）')

code, _ = req('POST', '/api/settings', {
    'cx': {
        'locationMemory': {
            'c_101': {'address': '翡翠湖', 'lat': 31.7659, 'lng': 117.1855,
                      'at': '12-02 18:00', 'courseName': '数据结构'},
        }
    }
})
check(code == 200, 'POST /api/settings 写入 locationMemory 成功')
_, st_txt = req('GET', '/api/settings')
mem = json.loads(st_txt)['settings']['cx']['locationMemory']
check('c_101' in mem and mem['c_101'].get('courseName') == '数据结构',
      'locationMemory 保存并保留 courseName')

code, _ = req('POST', '/api/settings', {'cx': {'locationMemoryDelete': ['c_101']}})
check(code == 200, 'POST /api/settings 删除单条 locationMemory 成功')
_, st_txt2 = req('GET', '/api/settings')
mem2 = json.loads(st_txt2)['settings']['cx']['locationMemory']
check('c_101' not in mem2, '删除后 locationMemory 中不再包含 c_101')

code, _ = req('POST', '/api/update/cancel', {})
check(code == 200, 'POST /api/update/cancel -> HTTP 200')

code, lc_txt = req('POST', '/api/app/lifecycle', {'foreground': False, 'online': False})
check(code == 200 and json.loads(lc_txt).get('foreground') is False
      and json.loads(lc_txt).get('online') is False,
      'POST /api/app/lifecycle 更新前后台与断网状态成功')
code, _ = req('POST', '/api/app/lifecycle', {'foreground': True, 'online': True})
check(code == 200, 'POST /api/app/lifecycle 恢复前台与在线状态成功')

code, _ = req('POST', '/api/settings', {
    'autoSign': {
        'nightSleep': True,
        'courseRules': {
            'c_delay': {'mode': 'delay', 'delaySec': 180, 'courseName': '大学物理'},
            'c_man': {'mode': 'manual', 'delaySec': 0, 'courseName': '思政课'},
        }
    }
})
check(code == 200, 'POST /api/settings 写入 courseRules 与 nightSleep 成功')
_, st_r = req('GET', '/api/settings')
rules_got = json.loads(st_r)['settings']['autoSign']['courseRules']
check(rules_got.get('c_delay', {}).get('mode') == 'delay'
      and rules_got.get('c_man', {}).get('mode') == 'manual',
      'courseRules 正确落盘并读回')
code, _ = req('POST', '/api/settings', {'autoSign': {'courseRulesDelete': ['c_man']}})
check(code == 200, '删除单条 courseRule 成功')

print('--- 2b. 雨课堂签到入口透传免扫码实验开关 ---')


class _FakeScanYkt:
    cookie = 'sessionid=fake'

    def __init__(self):
        self.kwargs = []

    def signin_full(self, lid, cid, cname, **kw):
        self.kwargs.append(dict(kw))
        return {'ok': False, 'status': 'failed', 'detail': 'stub', 'code': 1, 'msg': ''}


_old_primary = sv.YKT._primary
_fake_scan = _FakeScanYkt()
sv.YKT._primary = _fake_scan
try:
    sv.write_settings({'ykt': {'scanFreeFirst': True}})
    code, _ = req('POST', '/api/ykt/checkin',
                  {'lessonId': 'L1', 'classroomId': 'C1', 'name': '课'})
    check(code == 200 and _fake_scan.kwargs
          and _fake_scan.kwargs[-1].get('scan_free_first') is True,
          f'/api/ykt/checkin 开启时应透传 scan_free_first=True（实际 {_fake_scan.kwargs}）')
    code, _ = req('POST', '/api/ykt/checkin_all',
                  {'items': [{'lessonId': 'L1', 'classroomId': 'C1', 'name': '课'}]})
    check(code == 200 and _fake_scan.kwargs[-1].get('scan_free_first') is True,
          f'/api/ykt/checkin_all 开启时应透传 scan_free_first=True（实际 {_fake_scan.kwargs[-1]}）')
    code, _ = req('POST', '/api/ykt/scan_signin',
                  {'qrContent': 'https://x/y?enc=1', 'lessonId': 'L1'})
    check(code == 200 and _fake_scan.kwargs[-1].get('scan_free_first') is True,
          f'/api/ykt/scan_signin 开启时应透传 scan_free_first=True（实际 {_fake_scan.kwargs[-1]}）')
    sv.write_settings({'ykt': {'scanFreeFirst': False}})
    code, _ = req('POST', '/api/ykt/scan_signin',
                  {'qrContent': 'https://x/y?enc=1', 'lessonId': 'L1'})
    check(code == 200 and _fake_scan.kwargs[-1].get('scan_free_first') is False,
          f'/api/ykt/scan_signin 关闭时应传 False（实际 {_fake_scan.kwargs[-1]}）')
finally:
    sv.YKT._primary = _old_primary

print('--- 2c. 学校切换与校园卡路由冒烟 ---')
c_sw, t_sw = req('POST', '/api/jw/school', {'school': 'ahu'})
obj_sw = json.loads(t_sw)
check(c_sw == 200 and obj_sw.get('ok') is True and obj_sw.get('school') == 'ahu',
      f'POST /api/jw/school -> ahu 成功（HTTP {c_sw}）')
c_cs, t_cs = req('GET', '/api/card/state')
obj_cs = json.loads(t_cs)
check(c_cs == 200 and obj_cs.get('supported') is True, '安大模式下 /api/card/state supported=True')
c_co, t_co = req('GET', '/api/card/overview?month=2026-12')
check(c_co == 200 and json.loads(t_co).get('kind') in ('credentials', 'expired', None),
      f'GET /api/card/overview 无凭据不 500（HTTP {c_co}）')
c_cr, t_cr = req('GET', '/api/card/records?month=2026-12&page=1')
check(c_cr == 200 and json.loads(t_cr).get('kind') in ('credentials', 'expired', None),
      f'GET /api/card/records 无凭据不 500（HTTP {c_cr}）')
c_cp, t_cp = req('GET', '/api/card/paycode')
check(c_cp == 200 and json.loads(t_cp).get('kind') in ('credentials', 'expired', None),
      f'GET /api/card/paycode 无凭据不 500（HTTP {c_cp}）')
c_sw2, t_sw2 = req('POST', '/api/jw/school', {'school': 'hfut'})
check(c_sw2 == 200 and json.loads(t_sw2).get('school') == 'hfut', '切回 hfut 成功')

srv.shutdown()

print('--- 3. Cx.courses() 15 分钟短缓存与 logout 失效 ---')
api_inst = cxapi.Cx(cxapi.CxStore(tmp / 'cx.json'))
api_inst.uid = 'u1'
net_calls = []


def fake_get(url, params=None):
    net_calls.append(url)

    class R:
        status = 200
        body = json.dumps({
            'result': 1,
            'channelList': [{
                'id': 'cls1',
                'content': {'state': 1, 'cpi': 'p1', 'course': {'id': 'c1', 'name': '高数'}},
            }],
        })
    return R()


api_inst._get = fake_get
r1 = api_inst.courses(include_rest=True)
r2 = api_inst.courses(include_rest=True)
check(len(r1) == 1 and len(r2) == 1 and len(net_calls) == 1,
      f'courses() 命中 15 分钟缓存，仅发 1 次请求（实际 {len(net_calls)}）')
api_inst.logout()
api_inst.uid = 'u1'
api_inst.courses(include_rest=True)
check(len(net_calls) == 2, f'logout 后缓存失效，重新拉取（实际 {len(net_calls)}）')

print('--- 4. AutoSignEngine 签到事件落盘与重启恢复 ---')
eng1 = autosign.AutoSignEngine(
    get_settings=lambda: {'cx': {}, 'ykt': {}, 'autoSign': {}},
    get_cx=lambda: None,
    get_ykt=lambda: None,
)
eng1._record('cx', 'signed', '高数', '已签到', trigger='IM秒签', ref_id='a99')
check((tmp / 'cx-events.jsonl').is_file(), '签到事件已写入 cx-events.jsonl')

eng2 = autosign.AutoSignEngine(
    get_settings=lambda: {'cx': {}, 'ykt': {}, 'autoSign': {}},
    get_cx=lambda: None,
    get_ykt=lambda: None,
)
evs2 = eng2.status_payload().get('events') or []
check(any(e.get('refId') == 'a99' and e.get('status') == 'signed' for e in evs2),
      '重启新建 AutoSignEngine 后成功恢复持久化事件')

print('--- 5. 自动签到写入课程位置记忆 + 按课程延迟/手动策略 + 深夜休眠 ---')
saved_locs = []
# 用本地时区构造凌晨 02:00，避免 GitHub Actions (UTC) 与本地 (CST) 时区不同导致误判
fake_now = [time.mktime((2024, 12, 2, 2, 0, 0, 0, 0, -1))]


class DummyCx:
    logged_in = True

    def sync_location(self):
        pass

    class signer:
        @staticmethod
        def sign(item, **kw):
            return {'ok': True, 'status': 'signed', 'detail': '签到成功',
                    'usedLocation': {'address': '西二教', 'lat': 31.8447, 'lng': 117.2954}}


cfg_rules = {
    'cx': {'autoSign': True},
    'ykt': {'autoSign': False},
    'autoSign': {
        'nightSleep': True,
        'courseRules': {
            'c_manual': {'mode': 'manual', 'delaySec': 0, 'courseName': '手签课'},
            'c_delay': {'mode': 'delay', 'delaySec': 120, 'courseName': '延迟课'},
        }
    }
}
fg_flag = [False]
eng3 = autosign.AutoSignEngine(
    get_settings=lambda: cfg_rules,
    get_cx=lambda: DummyCx(),
    get_ykt=lambda: None,
    clock=lambda: fake_now[0],
    rng=lambda a, b: 1.0,
    on_location_used=lambda it, loc: saved_locs.append((it.get('courseId'), loc)),
    is_foreground=lambda: fg_flag[0],
)
check(eng3.is_sleeping() is True, '凌晨 2 点且后台时判定进入深夜休眠')
fg_flag[0] = True
check(eng3.is_sleeping() is False, '凌晨 2 点但在前台时不休眠（不拦截手动使用）')

# 普通未定制课程：立即签并自动回写课程位置记忆
r_inst = eng3._handle_cx_item(
    {'activeId': 'a_inst', 'courseId': 'c_norm', 'courseName': '普通课',
     'name': '位置签到', 'canAuto': True, 'signed': False},
    trigger='IM秒签',
)
check(r_inst.get('status') == 'signed', '未定制课程立即自动签成功')
check(len(saved_locs) == 1 and saved_locs[0][0] == 'c_norm',
      '后台自动签成功后自动写入课程位置记忆')

# 定制 manual 课程：仅提醒不自动签
r_man = eng3._handle_cx_item(
    {'activeId': 'a_man', 'courseId': 'c_manual', 'courseName': '手签课',
     'name': '普通签到', 'canAuto': True, 'signed': False},
    trigger='IM秒签',
)
check(r_man.get('status') == 'need_action', 'manual 策略课程不自动签，转为提醒')

# 定制 delay 课程：首次进入延迟队列，到点后 _run_due_delayed 自动签上
r_del = eng3._handle_cx_item(
    {'activeId': 'a_del', 'courseId': 'c_delay', 'courseName': '延迟课',
     'name': '普通签到', 'canAuto': True, 'signed': False},
    trigger='IM秒签',
)
check(r_del.get('status') == 'delayed', 'delay 策略课程首次进入延迟队列')
fake_now[0] += 130.0
eng3._run_due_delayed(fake_now[0])
check(eng3._cx_track['a_del'].get('done') is True, '到达延迟时间后自动完成签到')


print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for m in fails:
        print('  -', m)
    sys.exit(1)
print('路由冒烟与持久化自检全部通过')
