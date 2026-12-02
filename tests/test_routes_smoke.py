"""tests/test_routes_smoke.py —— 路由冒烟测试 + 课程缓存 + 事件落盘自检。

不联网：mock 掉外部上游（cxgeo / cxapi / updater），在本地临时端口拉起真实
ThreadingHTTPServer，逐条验证核心 GET / POST 路由不会 500 或抛 UnboundLocalError。
"""
import json
import sys
import tempfile
import threading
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

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


tmp = Path(tempfile.mkdtemp())
core.CONFIG_DIR = tmp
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
    '/api/cx/face',
    '/api/cx/place/search?kw=%E5%B7%A5%E5%A4%A7',
    '/api/cx/place/suggest?kw=%E5%B7%A5%E5%A4%A7',
    '/api/cx/scan?force=0&fast=1',
    '/api/ykt/state',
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

print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for m in fails:
        print('  -', m)
    sys.exit(1)
print('路由冒烟与持久化自检全部通过')
