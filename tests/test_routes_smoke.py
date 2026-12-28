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
import urllib.parse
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


def req(method, path, body=None, headers=None):
    data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method)
    hdrs = {'Origin': BASE}
    if headers:
        hdrs.update(headers)
    for k, v in hdrs.items():
        if v is not None:
            r.add_header(k, v)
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

print('--- 2d. 安全回归：CSRF / status参数 / 413 / SSRF / 路径穿越 / WS Origin / 帮签通知 ---')
# P1-3: /api/settings/import 失败返回 400 JSON（不再因 status= 抛 TypeError）
c_imp, t_imp = req('POST', '/api/settings/import', {'unrelated': 1})
check(c_imp == 400 and json.loads(t_imp).get('ok') is False,
      f'POST /api/settings/import 无效配置应返回 HTTP 400 JSON（实际 {c_imp}）')

# P1-3 & P1-5: 跨站 Origin、Origin: null 与 Sec-Fetch-Site: cross-site 一律返回 HTTP 403 JSON
c_csrf1, t_csrf1 = req('POST', '/api/settings', {'autoPlay': False}, headers={'Origin': 'https://evil.example'})
check(c_csrf1 == 403 and json.loads(t_csrf1).get('ok') is False,
      f'第三方 Origin POST 应返回 HTTP 403（实际 {c_csrf1}）')
c_csrf2, t_csrf2 = req('POST', '/api/settings', {'autoPlay': False}, headers={'Origin': 'null'})
check(c_csrf2 == 403 and json.loads(t_csrf2).get('ok') is False,
      f'Origin: null POST 应返回 HTTP 403（实际 {c_csrf2}）')
c_csrf3, t_csrf3 = req('POST', '/api/settings', {'autoPlay': False},
                       headers={'Origin': None, 'Sec-Fetch-Site': 'cross-site'})
check(c_csrf3 == 403 and json.loads(t_csrf3).get('ok') is False,
      f'Sec-Fetch-Site: cross-site POST 应返回 HTTP 403（实际 {c_csrf3}）')
# 无 Origin 且无 Sec-Fetch-Site 的原生本机请求（如 KeepAliveService）继续放行
c_nat, _ = req('POST', '/api/app/lifecycle', {'foreground': True}, headers={'Origin': None})
check(c_nat == 200, f'无 Origin 本机原生 POST 应放行 HTTP 200（实际 {c_nat}）')

# P1-4: /api/ykt/img 拒绝 file://、内网 IP、非白名单域名及 cross-site
vuri = (ROOT / 'web' / 'version.json').resolve().as_uri()
for bad_u in (vuri, 'http://127.0.0.1:8765/api/settings', 'https://evil.example/a.png', '-K/etc/passwd'):
    c_img, _ = req('GET', '/api/ykt/img?u=' + urllib.parse.quote(bad_u, safe=''))
    check(c_img == 400, f'/api/ykt/img 应拒绝非法地址 {bad_u[:40]}（实际 HTTP {c_img}）')
c_img_cs, _ = req('GET', '/api/ykt/img?u=' + urllib.parse.quote('https://qn-scd1.yuketang.cn/a.jpg', safe=''),
                  headers={'Sec-Fetch-Site': 'cross-site'})
check(c_img_cs == 403, f'/api/ykt/img 应拒绝 cross-site（实际 HTTP {c_img_cs}）')
check(core.fetch_bytes(vuri) is None, 'yktcore.fetch_bytes 底层应拒绝 file://')

# P1-5: /api/cx/qr_image 不再读取 body.path 本机路径
c_qr, t_qr = req('POST', '/api/cx/qr_image', {'path': str(ROOT / 'web' / 'version.json')})
check(c_qr == 200 and json.loads(t_qr).get('ok') is False and '没有图片' in (json.loads(t_qr).get('error') or ''),
      f'/api/cx/qr_image 应忽略 path 字段不读盘（实际 {t_qr}）')

# P2-1: 超大 Content-Length 返回 HTTP 413
import socket as _sock
with _sock.create_connection(('127.0.0.1', port), timeout=5) as _s:
    _s.sendall(
        f'POST /api/settings HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n'
        f'Origin: {BASE}\r\nContent-Length: {30 * 1024 * 1024}\r\n\r\n'.encode('ascii')
    )
    _head = _s.recv(1024).decode('utf-8', 'replace')
check('413' in _head.splitlines()[0], f'超大 Content-Length 应返回 HTTP 413（实际 {_head.splitlines()[:1]}）')

# P2-2: 雨课堂帮签 accountId 路径穿越拦截
c_aid1, t_aid1 = req('POST', '/api/ykt/applogin/start',
                     {'account': '13800000000', 'password': 'x', 'accountId': '../escape'})
check(c_aid1 == 200 and json.loads(t_aid1).get('ok') is False,
      f'/api/ykt/applogin/start 应拒绝非法 accountId（实际 {t_aid1}）')
c_aid2, t_aid2 = req('POST', '/api/ykt/qrlogin/start', {'accountId': '../escape'})
check(c_aid2 == 200 and json.loads(t_aid2).get('ok') is False,
      f'/api/ykt/qrlogin/start 应拒绝非法 accountId（实际 {t_aid2}）')

# P2-3: /api/live/ppt/ws 拒绝跨站 Origin
c_ws, _ = req('GET', '/api/live/ppt/ws',
              headers={'Origin': 'https://evil.example', 'Sec-WebSocket-Key': 'dGhlIHNhbXBsZSBub25jZQ=='})
check(c_ws == 403, f'/api/live/ppt/ws 跨站 Origin 应返回 HTTP 403（实际 {c_ws}）')

# P2-6 / R7 P1-1: _ai_request_params 与 is_safe_public_url 拒绝内网/回环/十六进制 IP/非白名单域名
_fetch_hits = []
_orig_fb = core.fetch_bytes
core.fetch_bytes = lambda u, **kw: (_fetch_hits.append(u) or None)
try:
    for _bad_img in (
        'http://127.0.0.1:8765/a.png',
        'http://169.254.169.254/latest',
        'http://localhost/a.png',
        'http://127.0x1/a.png',
        'http://0x7f.0.0.0x1/a.png',
        'http://0177.0.0.0x1/a.png',
        'http://169.254.169.0xfe/latest/meta-data/',
        'http://localtest.me/a.png',
        vuri,
    ):
        check(not core.is_safe_public_url(_bad_img, allowed_domains=core.AI_IMAGE_DOMAINS),
              f'is_safe_public_url 应拒绝 {_bad_img[:48]}')
        sv._ai_request_params({'imageUrl': _bad_img, 'useVision': True})
    check(not core.is_safe_public_url('http://127.0x1/'), 'is_safe_public_url(无白名单) 应拒绝 127.0x1')
    check(not core.is_safe_public_url('http://169.254.169.0xfe/'), 'is_safe_public_url(无白名单) 应拒绝 169.254.169.0xfe')
    check(not _fetch_hits, f'_ai_request_params 不应拉取内网/非法 imageUrl（实际 {_fetch_hits}）')
    sv._ai_request_params({'imageUrl': 'https://qn-scd1.yuketang.cn/slide.jpg', 'useVision': True})
    sv._ai_request_params({'imageUrl': 'https://p.ananas.chaoxing.com/q.png', 'useVision': True})
    check(_fetch_hits == ['https://qn-scd1.yuketang.cn/slide.jpg', 'https://p.ananas.chaoxing.com/q.png'],
          f'_ai_request_params 应正常放行雨课堂与学习通公网图床（实际 {_fetch_hits}）')
finally:
    core.fetch_bytes = _orig_fb

# P1-1: _trigger_cx_fanout 不再触发 NameError: core，能够正常记录守护事件
_orig_list = sv.CX_POOL.list_accounts
_orig_fan = sv.CX_POOL.fanout_sign
_orig_rec = sv.AUTOSIGN._record
_fan_done = threading.Event()
_fan_records = []
try:
    sv.CX_POOL.list_accounts = lambda: {'accounts': [{'uid': 'u1'}, {'uid': 'u2'}]}
    sv.CX_POOL.fanout_sign = lambda *a, **kw: {
        'ok': True, 'total': 1, 'signed': [{'uid': 'u2', 'name': '室友甲'}],
        'already': [], 'skipped': [], 'failed': [], 'aborted': False, 'abortReason': '',
    }
    sv.AUTOSIGN._record = lambda *a, **kw: (_fan_records.append((a, kw)), _fan_done.set())[0]
    sv._trigger_cx_fanout(
        'u1', {'activeId': 'act_fan_1', 'signType': 'qrcode', 'courseName': '测试课'},
        {'enc': 'e1'}, {}, force=True,
    )
    check(_fan_done.wait(timeout=3.0) and len(_fan_records) == 1,
          f'_trigger_cx_fanout 完成后应正常调用 AUTOSIGN._record（实际 {len(_fan_records)} 条）')
finally:
    sv.CX_POOL.list_accounts = _orig_list
    sv.CX_POOL.fanout_sign = _orig_fan
    sv.AUTOSIGN._record = _orig_rec

# P2-1: 手动提交返回 already_submitted / ended 时，必须取消后台自动交题定时器（set 掉 _AUTO_QUIZ_EVENTS）
_orig_qsub = sv.CX_INTERACT.quiz_submit
_orig_api_uid = getattr(sv.CX.signer.api, 'uid', '')
try:
    sv.CX.signer.api.uid = 'u_auto_cancel'
    for _aid, _ret in (
        ('act_dup_1', {'ok': False, 'msg': '您已提交过', 'code': 'already_submitted', 'alreadySubmitted': True}),
        ('act_end_1', {'ok': False, 'msg': '随堂练习已结束', 'code': 'ended'}),
    ):
        _ev = threading.Event()
        with sv._AUTO_QUIZ_LOCK:
            sv._AUTO_QUIZ_EVENTS[('u_auto_cancel', _aid)] = _ev
        sv.CX_INTERACT.quiz_submit = lambda *a, _r=_ret, **kw: _r
        _c_sub, _t_sub = req('POST', '/api/cx/interaction/submit', {
            'type': 42, 'courseId': 'C1', 'classId': 'CL1', 'activeId': _aid, 'answers': {'1': 'A'},
        })
        check(_c_sub == 200 and json.loads(_t_sub).get('code') == _ret['code'] and _ev.is_set(),
              f'/api/cx/interaction/submit 返回 {_ret["code"]} 时应取消后台自动交题定时器（is_set={_ev.is_set()}）')
    # 普通临时错误（如 upstream_error）不应误取消后台自动交题定时器
    _ev_keep = threading.Event()
    with sv._AUTO_QUIZ_LOCK:
        sv._AUTO_QUIZ_EVENTS[('u_auto_cancel', 'act_err_1')] = _ev_keep
    sv.CX_INTERACT.quiz_submit = lambda *a, **kw: {'ok': False, 'msg': '网络抖动', 'code': 'upstream_error'}
    _c_err, _ = req('POST', '/api/cx/interaction/submit', {
        'type': 42, 'courseId': 'C1', 'classId': 'CL1', 'activeId': 'act_err_1', 'answers': {'1': 'A'},
    })
    check(_c_err == 200 and not _ev_keep.is_set(),
          f'/api/cx/interaction/submit 返回 upstream_error 时不应误取消后台自动交题定时器（is_set={_ev_keep.is_set()}）')
finally:
    sv.CX_INTERACT.quiz_submit = _orig_qsub
    sv.CX.signer.api.uid = _orig_api_uid
    with sv._AUTO_QUIZ_LOCK:
        for _k in (('u_auto_cancel', 'act_dup_1'), ('u_auto_cancel', 'act_end_1'), ('u_auto_cancel', 'act_err_1')):
            sv._AUTO_QUIZ_EVENTS.pop(_k, None)

# P1-6 & P2-5: 桌面双壳静态回归（CONFIG_DIR 常量 & cxAutoQuiz 守护感知）
_wv_src = (ROOT / 'app_webview.pyw').read_text('utf-8')
_qt_src = (ROOT / 'app_qt.pyw').read_text('utf-8')
check('yktcore.config_dir()' not in _wv_src and 'yktcore.CONFIG_DIR' in _wv_src,
      'app_webview.pyw 使用 yktcore.CONFIG_DIR（修复 AttributeError 启动崩溃）')
check("st.get('cxAutoQuiz')" in _wv_src and "st.get('cxAutoQuiz')" in _qt_src,
      'app_webview.pyw 与 app_qt.pyw 托盘守护判定纳入 cxAutoQuiz')
check('--autoplay-policy=no-user-gesture-required' in _wv_src
      and 'WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS' in _wv_src,
      'app_webview.pyw 配置 Edge WebView2 允许教室直播有声自动播放')

# 模块拆分回归：直接以非 'server' 模块名执行 web/server.py（模拟 python web/server.py）不得因 _sv() 报 KeyError
import os as _os
import subprocess as _sp
_sub_env = dict(_os.environ, YKT_CONFIG_DIR=str(tmp / 'direct-run-cfg'))
_sub_res = _sp.run(
    [sys.executable, '-c',
     "import runpy, sys; ns = runpy.run_path('web/server.py', run_name='__main_probe__'); "
     "assert 'server' in sys.modules and ns['AUTOSIGN'] is sys.modules['server'].AUTOSIGN"],
    cwd=str(ROOT), env=_sub_env, capture_output=True, text=True, timeout=15,
)
check(_sub_res.returncode == 0,
      f'以非 server 模块名直接执行 web/server.py 不得报 KeyError（rc={_sub_res.returncode}, err={_sub_res.stderr[-200:]}）')

import autosign_ai as _as_ai
import autosign_liveqr as _as_lq
import jw_ahu as _jw_ahu
import jw_parsers as _jw_parsers
import jwapi as _jwapi
check(autosign.AI_ANSWER_TYPES is _as_ai.AI_ANSWER_TYPES
      and autosign.CX_POLL_IM_ONLINE_SEC is _as_ai.CX_POLL_IM_ONLINE_SEC
      and autosign.BREAK_QR_MAX_WATCH_SEC is _as_lq.BREAK_QR_MAX_WATCH_SEC
      and _jwapi.DEFAULT_LAYOUT is _jw_parsers.DEFAULT_LAYOUT
      and _jwapi.AHU_JW_BASE is _jw_ahu.AHU_JW_BASE,
      '拆分模块常量保持单真源引用一致')
check(not hasattr(sv, '_LAST_NET_PROBE'),
      'web/server.py 不再导出脱节的标量快照 _LAST_NET_PROBE')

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
