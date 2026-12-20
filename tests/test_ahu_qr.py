"""安大教务扫码登录（智慧安大 CAS 一码双登 + 教务微信开放平台）及 P1/P2 回归单元测试。"""
from __future__ import annotations

import base64
import http.cookiejar
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

import jwapi      # noqa: E402
import qrencode   # noqa: E402
import ycard      # noqa: E402


class TestQrEncode(unittest.TestCase):
    def test_encode_png_and_data_uri(self):
        url = (
            'https://adwmh.ahu.edu.cn/static/platelogin.html'
            '?uuid=45970395-f140-4622-9f71-389879d2048c'
            '&service=https%3A%2F%2Fjw.ahu.edu.cn%2Fstudent%2Fsso%2Flogin'
        )
        png = qrencode.encode_png(url, scale=6)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        uri = qrencode.encode_data_uri(url, scale=5)
        self.assertTrue(uri.startswith('data:image/png;base64,'))
        self.assertTrue(base64.b64decode(uri.split(',', 1)[1]).startswith(b'\x89PNG'))

        # 若本机装了 OpenCV，用真实 QR 解码器端到端校验可扫性
        try:
            import cv2
            import numpy as np
            det = cv2.QRCodeDetector()
            img = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)
            got, _, _ = det.detectAndDecode(img)
            self.assertEqual(got, url)
        except ImportError:
            pass


class TestAhuQrLogin(unittest.TestCase):
    def _make_client(self, tmp: Path, school: str = 'ahu') -> jwapi.JwClient:
        cli = jwapi.JwClient(cache_path=tmp / 'jw-cache.json', school=school)
        return cli

    def test_non_ahu_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='hfut')
            res = cli.ahu_qr_start('cas')
            self.assertFalse(res.get('ok'))

    def test_cas_qr_dual_login_syncs_card(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            hook_called = []

            def fake_card_hook(cas_cookie: str):
                hook_called.append(cas_cookie)
                return {'loggedIn': True, 'profile': {'sno': 'E12345678', 'name': '安大测试'}}

            cli.set_ahu_cas_hook(fake_card_hook)
            poll_count = [0]

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                # 定位 jar（若 opener 带 HTTPCookieProcessor）
                jar = None
                for h in getattr(opener, 'handlers', []):
                    if hasattr(h, 'cookiejar'):
                        jar = h.cookiejar
                        break
                if url.endswith('/sso/login'):
                    return 302, {'Location': 'https://one.ahu.edu.cn/cas/login?service=https%3A%2F%2Fjw.ahu.edu.cn%2Fstudent%2Fsso%2Flogin'}, b'', url
                if 'one.ahu.edu.cn/cas/login' in url:
                    return 200, {}, b'<html>cas</html>', url
                if 'checkQrCodeScan' in url:
                    poll_count[0] += 1
                    if poll_count[0] == 1:
                        return 200, {}, b'cb(-1)', url
                    return 200, {}, b'cb("QR_TOK_999")', url
                if 'qRCodeAction' in url:
                    if jar is not None:
                        c1 = http.cookiejar.Cookie(
                            0, 'SESSION', 'AHU_SESS_CAS', None, False,
                            'jw.ahu.edu.cn', False, False, '/', True, False,
                            None, False, None, None, {},
                        )
                        c2 = http.cookiejar.Cookie(
                            0, 'CASTGC', 'TGT-AHU-OK', None, False,
                            'one.ahu.edu.cn', False, False, '/', True, False,
                            None, False, None, None, {},
                        )
                        jar.set_cookie(c1)
                        jar.set_cookie(c2)
                    return 200, {}, b'<html>home</html>', 'https://jw.ahu.edu.cn/student/home'
                if url.endswith('/home'):
                    return 200, {}, b'<html>student home</html>', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            res = cli.ahu_qr_start('cas')
            self.assertTrue(res.get('ok'))
            self.assertEqual(res.get('mode'), 'cas')
            self.assertTrue(str(res.get('qrImage') or '').startswith('data:image/png;base64,'))
            self.assertIn('adwmh.ahu.edu.cn/static/platelogin.html?uuid=', res.get('qrUrl') or '')

            # 等待后台轮询线程完成（最多 5s）
            deadline = time.time() + 5.0
            st = {}
            while time.time() < deadline:
                st = cli.ahu_qr_poll()
                if st.get('status') in ('ok', 'error', 'expired'):
                    break
                time.sleep(0.05)

            self.assertEqual(st.get('status'), 'ok', st)
            self.assertTrue(st.get('cardSynced'))
            self.assertIn('SESSION=AHU_SESS_CAS', cli.session_cookie)
            self.assertEqual(cli.username, 'E12345678')
            self.assertTrue(hook_called and 'CASTGC=TGT-AHU-OK' in hook_called[0])
            cli.ahu_qr_cancel()

    def test_wechat_qr_login_and_scanned_state(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            lp_step = [0]

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                jar = None
                for h in getattr(opener, 'handlers', []):
                    if hasattr(h, 'cookiejar'):
                        jar = h.cookiejar
                        break
                if url == 'https://jw.ahu.edu.cn/student/login':
                    html = (
                        "data.wechatAppId = 'wxc3b20f5fd857409d';"
                        "data.wechatRedirectRri = 'https://jw.ahu.edu.cn/student/third-oauth/callback/wechat_open';"
                        "data.wechatState = 'st-uuid-1';"
                    )
                    return 200, {}, html.encode('utf-8'), url
                if 'open.weixin.qq.com/connect/qrconnect' in url:
                    return 200, {}, b'<img src="/connect/qrcode/WXUUID123">', url
                if 'open.weixin.qq.com/connect/qrcode/WXUUID123' in url:
                    return 200, {'Content-Type': 'image/jpeg'}, b'\xff\xd8\xff\xe0fakejpg', url
                if 'lp.open.weixin.qq.com/connect/l/qrconnect' in url:
                    lp_step[0] += 1
                    if lp_step[0] == 1:
                        return 200, {}, b"window.wx_errcode=404;window.wx_code='';", url
                    return 200, {}, b"window.wx_errcode=405;window.wx_code='WX_CODE_OK';", url
                if 'third-oauth/callback/wechat_open' in url:
                    if jar is not None:
                        c1 = http.cookiejar.Cookie(
                            0, 'SESSION', 'AHU_SESS_WX', None, False,
                            'jw.ahu.edu.cn', False, False, '/', True, False,
                            None, False, None, None, {},
                        )
                        jar.set_cookie(c1)
                    return 200, {}, b'<html>home</html>', 'https://jw.ahu.edu.cn/student/home'
                if url.endswith('/home'):
                    return 200, {}, b'<html>student home</html>', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            res = cli.ahu_qr_start('wechat')
            self.assertTrue(res.get('ok'))
            self.assertEqual(res.get('mode'), 'wechat')
            self.assertTrue(str(res.get('qrImage') or '').startswith('data:image/jpeg;base64,'))

            deadline = time.time() + 5.0
            st = {}
            while time.time() < deadline:
                st = cli.ahu_qr_poll()
                if st.get('status') in ('ok', 'error', 'expired'):
                    break
                time.sleep(0.05)

            self.assertEqual(st.get('status'), 'ok', st)
            self.assertFalse(st.get('cardSynced'))
            self.assertIn('SESSION=AHU_SESS_WX', cli.session_cookie)
            cli.ahu_qr_cancel()

    def test_qr_start_cancelled_midflight_does_not_spawn_worker(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            started_poll = []

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                if url.endswith('/sso/login'):
                    # 模拟取码在途时收到 cancel
                    cli.ahu_qr_cancel()
                    return 302, {'Location': 'https://one.ahu.edu.cn/cas/login?service=https%3A%2F%2Fjw.ahu.edu.cn%2Fstudent%2Fsso%2Flogin'}, b'', url
                if 'one.ahu.edu.cn/cas/login' in url:
                    return 200, {}, b'<html>cas</html>', url
                if 'checkQrCodeScan' in url:
                    started_poll.append(url)
                    return 200, {}, b'cb(-1)', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            res = cli.ahu_qr_start('cas')
            self.assertFalse(res.get('ok'))
            self.assertTrue(res.get('cancelled'))
            time.sleep(0.1)
            self.assertEqual(started_poll, [])
            self.assertEqual(cli.ahu_qr_poll().get('status'), 'idle')

    def test_wechat_non_200_backs_off_and_stops(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            lp_calls = []

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                if url == 'https://jw.ahu.edu.cn/student/login':
                    html = (
                        "data.wechatAppId = 'wxc3b20f5fd857409d';"
                        "data.wechatRedirectRri = 'https://jw.ahu.edu.cn/student/third-oauth/callback/wechat_open';"
                        "data.wechatState = 'st-uuid-2';"
                    )
                    return 200, {}, html.encode('utf-8'), url
                if 'open.weixin.qq.com/connect/qrconnect' in url:
                    return 200, {}, b'<img src="/connect/qrcode/WXERR502">', url
                if 'open.weixin.qq.com/connect/qrcode/WXERR502' in url:
                    return 200, {'Content-Type': 'image/jpeg'}, b'\xff\xd8\xff\xe0fakejpg', url
                if 'lp.open.weixin.qq.com/connect/l/qrconnect' in url:
                    lp_calls.append(time.monotonic())
                    return 502, {}, b'Bad Gateway', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            res = cli.ahu_qr_start('wechat')
            self.assertTrue(res.get('ok'))
            # 等待 0.35s：若有 2s 退避，502 只会被请求 1 次，绝不会空转刷屏
            time.sleep(0.35)
            cli.ahu_qr_cancel()
            self.assertLessEqual(len(lp_calls), 2)

    def test_ahu_browsing_other_semester_does_not_overwrite_home_or_week1(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            cli.student_id = '100'
            cli.person_id = '100'
            cli.biz_type_id = '2'
            cli.semester_id = 301
            cli.semester_name = '2026-2027-1'
            cli.week1_monday = '2026-09-07'
            cli.semesters = [
                {'id': 301, 'name': '2026-2027-1', 'startDate': '2026-09-07', 'current': True},
                {'id': 201, 'name': '2025-2026-2'},
            ]
            cli.courses = [{'name': '当前学期课', 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weeks': [1]}]

            def fake_jw_req(method, path, data=None, headers=None):
                if 'semesterId=201' in path:
                    return 200, {}, json.dumps({'lessons': []}).encode('utf-8'), path
                raise jwapi.JwError('network down')

            cli._jw_request = fake_jw_req
            # 1. 浏览历史学期：返回 browsingOtherSemester 且绝不覆盖本学期缓存与 week1_monday
            out = cli.fetch_timetable(semester_id=201, force=True)
            self.assertTrue(out.get('ok'))
            self.assertTrue(out.get('browsingOtherSemester'))
            self.assertEqual(out.get('semesterId'), 201)
            self.assertEqual(out.get('semesterName'), '2025-2026-2')
            self.assertEqual(out.get('week1Monday'), '')
            self.assertEqual(cli.semester_id, 301)
            self.assertEqual(cli.semester_name, '2026-2027-1')
            self.assertEqual(cli.week1_monday, '2026-09-07')
            self.assertEqual(cli.courses[0]['name'], '当前学期课')

            # 2. 切学期失败：不能提前污染内存中的 semester_name
            fail = cli.fetch_timetable(semester_id=999, force=True)
            self.assertFalse(fail.get('ok'))
            self.assertEqual(cli.semester_name, '2026-2027-1')

    def test_qr_confirming_cancelled_does_not_commit_or_sync_card(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            cli.session_cookie = 'SESSION=OLD_KEEP'
            hook_called = []
            cli.set_ahu_cas_hook(lambda c: hook_called.append(c) or {'loggedIn': True})

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                jar = None
                for h in getattr(opener, 'handlers', []):
                    if hasattr(h, 'cookiejar'):
                        jar = h.cookiejar
                        break
                if url.endswith('/sso/login'):
                    return 302, {'Location': 'https://one.ahu.edu.cn/cas/login?service=https%3A%2F%2Fjw.ahu.edu.cn%2Fstudent%2Fsso%2Flogin'}, b'', url
                if 'one.ahu.edu.cn/cas/login' in url:
                    return 200, {}, b'<html>cas</html>', url
                if 'checkQrCodeScan' in url:
                    return 200, {}, b'cb("TOK_CANCEL")', url
                if 'qRCodeAction' in url:
                    # 模拟换票在途时用户取消扫码
                    cli.ahu_qr_cancel()
                    if jar is not None:
                        jar.set_cookie(http.cookiejar.Cookie(
                            0, 'SESSION', 'STALE_SESS', None, False,
                            'jw.ahu.edu.cn', False, False, '/', True, False,
                            None, False, None, None, {},
                        ))
                        jar.set_cookie(http.cookiejar.Cookie(
                            0, 'CASTGC', 'STALE_TGT', None, False,
                            'one.ahu.edu.cn', False, False, '/', True, False,
                            None, False, None, None, {},
                        ))
                    return 200, {}, b'<html>home</html>', 'https://jw.ahu.edu.cn/student/home'
                if url.endswith('/home'):
                    return 200, {}, b'<html>home</html>', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            res = cli.ahu_qr_start('cas')
            self.assertTrue(res.get('ok'))
            time.sleep(0.2)
            self.assertEqual(hook_called, [])
            self.assertEqual(cli.session_cookie, 'SESSION=OLD_KEEP')

    def test_qr_switch_from_wechat_to_cas_clears_old_cache(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            # 模拟账号 A 经微信直扫登录：username 为空，但已有 student_id 与旧课表
            cli.username = ''
            cli.student_id = '111'
            cli.person_id = '111'
            cli.biz_type_id = '2'
            cli.semesters = [{'id': 301, 'name': '2026-2027-1', 'current': True}]
            cli.courses = [{'name': '账号A的课', 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weeks': [1]}]
            cli.set_ahu_cas_hook(lambda _c: {'loggedIn': True, 'profile': {'sno': 'E222', 'name': 'B同学'}})

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                if url.endswith('/home'):
                    return 200, {}, b'<html>home</html>', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            out = cli._commit_ahu_qr_session('SESSION=B_SESS', cas_cookie='CASTGC=B_TGT')
            self.assertTrue(out.get('ok'))
            # 必须清掉 student_id/person_id，强制下次拉元数据比对防串号
            self.assertEqual(cli.student_id, '')
            self.assertEqual(cli.username, 'E222')

            def fake_jw_req(method, path, data=None, headers=None):
                if path == '/for-std/course-table':
                    html = (
                        'var studentIds = [222]; var personId = 222; var bizTypeId = 2;'
                        'var semesters = JSON.parse("[{\\"id\\":301,\\"code\\":\\"20261\\",\\"nameZh\\":\\"2026-2027-1\\"}]");'
                        'currentSemester = {"code":"20261","name":"2026-2027-1"};'
                    )
                    return 200, {}, html.encode('utf-8'), path
                raise AssertionError(f'unexpected path: {path}')

            cli._jw_request = fake_jw_req
            sid, _biz = cli._ensure_student_meta_ahu()
            self.assertEqual(sid, '222')
            self.assertEqual(cli.courses, [])
            self.assertEqual(cli.username, 'E222')

    def test_ahu_new_semester_refreshes_current_and_advances_home(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            cli.student_id = '100'
            cli.person_id = '100'
            cli.biz_type_id = '2'
            cli.semester_id = 301
            cli.semester_name = '2026-2027-1'
            cli.week1_monday = '2026-09-07'
            # 旧缓存没有 current 标记，模拟换季升级
            cli.semesters = [{'id': 301, 'name': '2026-2027-1'}, {'id': 302, 'name': '2026-2027-2'}]
            cli.courses = [{'name': '旧学期课', 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weeks': [1]}]

            def fake_jw_req(method, path, data=None, headers=None):
                if path == '/for-std/course-table':
                    html = (
                        'var studentIds = [100]; var personId = 100; var bizTypeId = 2;'
                        'var semesters = JSON.parse("[{\\"id\\":301,\\"code\\":\\"20261\\",\\"nameZh\\":\\"2026-2027-1\\"},'
                        '{\\"id\\":302,\\"code\\":\\"20262\\",\\"nameZh\\":\\"2026-2027-2\\",\\"startDate\\":\\"2027-02-22\\"}]");'
                        'currentSemester = {"code":"20262","name":"2026-2027-2"};'
                    )
                    return 200, {}, html.encode('utf-8'), path
                if 'semesterId=302' in path:
                    return 200, {}, json.dumps({'lessons': []}).encode('utf-8'), path
                raise AssertionError(f'unexpected path: {path}')

            cli._jw_request = fake_jw_req
            res = cli.fetch_timetable(semester_id=302, force=True)
            self.assertTrue(res.get('ok'))
            self.assertFalse(res.get('browsingOtherSemester'))
            self.assertEqual(cli.semester_id, 302)
            self.assertEqual(cli.semester_name, '2026-2027-2')
            self.assertEqual(cli.week1_monday, '2027-02-22')

    def test_wechat_to_password_account_switch_clears_old_cache_and_keeps_username(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            # 账号 A 通过微信直扫登录后，username 为空但有完整缓存
            cli.username = ''
            cli.student_id = '111'
            cli.person_id = '111'
            cli.biz_type_id = '2'
            cli.semesters = [{'id': 301, 'name': '2026-2027-1', 'current': True}]
            cli.courses = [{'name': '账号A课', 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weeks': [1]}]

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                jar = None
                for h in getattr(opener, 'handlers', []):
                    if hasattr(h, 'cookiejar'):
                        jar = h.cookiejar
                        break
                if url.endswith('/login') and method == 'GET':
                    return 200, {}, b'<html>login</html>', url
                if url.endswith('/login-salt'):
                    return 200, {}, b'salt123', url
                if url.endswith('/login') and method == 'POST':
                    if jar is not None:
                        jar.set_cookie(http.cookiejar.Cookie(
                            0, 'SESSION', 'PWD_B_SESS', None, False,
                            'jw.ahu.edu.cn', False, False, '/', True, False,
                            None, False, None, None, {},
                        ))
                    return 200, {}, json.dumps({'result': True}).encode('utf-8'), url
                if url.endswith('/home'):
                    return 200, {}, b'<html>home</html>', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            res = cli.login(username='E222', password='secret', force=True)
            self.assertTrue(res.get('ok'))
            self.assertEqual(cli.username, 'E222')
            # 必须清掉旧 student_id/person_id 并置位防串号校验
            self.assertEqual(cli.student_id, '')
            self.assertTrue(cli._pending_account_check)

            def fake_jw_req(method, path, data=None, headers=None):
                if path == '/for-std/course-table':
                    html = (
                        'var studentIds = [222]; var personId = 222; var bizTypeId = 2;'
                        'var semesters = JSON.parse("[{\\"id\\":301,\\"code\\":\\"20261\\",\\"nameZh\\":\\"2026-2027-1\\"}]");'
                        'currentSemester = {"code":"20261","name":"2026-2027-1"};'
                    )
                    return 200, {}, html.encode('utf-8'), path
                raise AssertionError(f'unexpected path: {path}')

            cli._jw_request = fake_jw_req
            sid, _biz = cli._ensure_student_meta_ahu()
            self.assertEqual(sid, '222')
            self.assertEqual(cli.courses, [])
            self.assertEqual(cli.username, 'E222')

    def test_qr_switch_clears_mismatched_saved_creds_and_persists_pending_check(self):
        with tempfile.TemporaryDirectory() as td:
            cache_p = Path(td) / 'jw-cache-ahu.json'
            saved = {'u': 'E111', 'p': 'pwdA'}
            cleared = []
            cli = jwapi.JwClient(
                cache_path=cache_p,
                get_credentials=lambda: (saved['u'], saved['p']),
                school='ahu',
            )
            cli.set_ahu_creds_clear_hook(lambda: (cleared.append(True), saved.update({'u': '', 'p': ''})))
            cli.username = 'E111'
            cli.student_id = '111'
            cli.person_id = '111'
            cli.biz_type_id = '2'
            cli.semester_id = 301
            cli.courses = [{'name': 'A的课', 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weeks': [1]}]
            cli.exams = [{'course': 'A的考试'}]
            cli.updated_at = time.time()
            cli.exams_updated_at = time.time()

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                if url.endswith('/home'):
                    return 200, {}, b'<html>home</html>', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            # 1. 微信直扫（无 card_sno）必须立刻清掉旧账号 A 的保存账密，防止过期后静默登回 A
            out = cli._commit_ahu_qr_session('SESSION=B_WX_SESS')
            self.assertTrue(out.get('ok'))
            self.assertTrue(cleared)
            self.assertEqual(saved['u'], '')

            # 2. 模拟进程重启：_pending_account_check 与 _prev_student_id 必须从缓存恢复
            cli2 = jwapi.JwClient(cache_path=cache_p, school='ahu')
            self.assertTrue(cli2._pending_account_check)
            self.assertEqual(cli2._prev_student_id, '111')

            # 3. 非 force 拉取不得直接命中旧账号缓存早退，必须先走 _ensure_student_meta_ahu 清掉 A 的缓存
            called_meta = []

            def fake_jw_req(method, path, data=None, headers=None):
                if path == '/for-std/course-table':
                    called_meta.append(path)
                    html = (
                        'var studentIds = [222]; var personId = 222; var bizTypeId = 2;'
                        'var semesters = JSON.parse("[{\\"id\\":301,\\"code\\":\\"20261\\",\\"nameZh\\":\\"2026-2027-1\\"}]");'
                        'currentSemester = {"code":"20261","name":"2026-2027-1"};'
                    )
                    return 200, {}, html.encode('utf-8'), path
                if 'exam-arrange' in path:
                    return 200, {}, b'<html><table></table></html>', path
                raise AssertionError(f'unexpected path: {path}')

            cli2._jw_request = fake_jw_req
            ex = cli2.fetch_exams(force=False)
            self.assertTrue(called_meta)
            self.assertFalse(ex.get('cached'))
            self.assertEqual(cli2.student_id, '222')
            self.assertEqual(cli2.courses, [])
            self.assertEqual(cli2.username, '')

            # 4. 消费 _pending_account_check 后必须立刻落盘，重启不再复活旧账号 A 缓存
            cli3 = jwapi.JwClient(cache_path=cache_p, school='ahu')
            self.assertFalse(cli3._pending_account_check)
            self.assertEqual(cli3.student_id, '222')
            self.assertEqual(cli3.courses, [])
            self.assertEqual(cli3.username, '')

    def test_cas_qr_target_card_direct_without_castgc(self):
        """校园卡页直连扫码（target='card'）：即使 qRCodeAction 不种 CASTGC，也能两跳拿 Synjones ticket 登录校园卡。"""
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            ticket_calls = []

            def fake_ticket_hook(syn_ticket: str, ycard_cookie: str = ''):
                ticket_calls.append((syn_ticket, ycard_cookie))
                return {'loggedIn': True, 'profile': {'sno': 'E88888888', 'name': '卡主'}}

            cli.set_ahu_card_ticket_hook(fake_ticket_hook)

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                jar = None
                for h in getattr(opener, 'handlers', []):
                    if hasattr(h, 'cookiejar'):
                        jar = h.cookiejar
                        break
                if '/berserker-auth/cas/redirect/neusoftCas' in url:
                    return 302, {'Location': 'https://ycard.ahu.edu.cn/berserker-auth/cas/login/neusoftCas?redirectUrl=https%3A%2F%2Fycard.ahu.edu.cn%2Fplat%2F%3Fname%3DloginTransit'}, b'', url
                if '/berserker-auth/cas/login/neusoftCas' in url and 'ticket=' not in url:
                    return 302, {'Location': 'https://one.ahu.edu.cn/cas/login?service=https%3A%2F%2Fycard.ahu.edu.cn%2Fberserker-auth%2Fcas%2Flogin%2FneusoftCas%3FredirectUrl%3Dhttps%253A%252F%252Fycard.ahu.edu.cn%252Fplat%252F%253Fname%253DloginTransit'}, b'', url
                if 'one.ahu.edu.cn/cas/login' in url:
                    return 200, {}, b'<html>cas</html>', url
                if 'checkQrCodeScan' in url:
                    return 200, {}, b'cb("QR_CARD_TOK")', url
                if 'qRCodeAction' in url:
                    # 模拟不发 CASTGC，直接 302 到 ycard neusoftCas 带 CAS ST-* 票据
                    return 302, {'Location': 'https://ycard.ahu.edu.cn/berserker-auth/cas/login/neusoftCas?redirectUrl=https%3A%2F%2Fycard.ahu.edu.cn%2Fplat%2F%3Fname%3DloginTransit&ticket=ST-CAS-ONLY'}, b'', url
                if '/berserker-auth/cas/login/neusoftCas' in url and 'ticket=ST-CAS-ONLY' in url:
                    if jar is not None:
                        jar.set_cookie(http.cookiejar.Cookie(
                            0, 'YCARD_STICKY', 'node1', None, False,
                            'ycard.ahu.edu.cn', False, False, '/', True, False,
                            None, False, None, None, {},
                        ))
                    return 302, {'Location': 'https://ycard.ahu.edu.cn/plat/?name=loginTransit&ticket=SYN-CARD-OK'}, b'', url
                if url.endswith('/sso/login'):
                    # 无 CASTGC 时顺手同步教务拿不到 SESSION，但不影响校园卡成功
                    return 200, {}, b'<html>cas login</html>', 'https://one.ahu.edu.cn/cas/login'
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            res = cli.ahu_qr_start('cas', target='card')
            self.assertTrue(res.get('ok'))
            self.assertEqual(res.get('target'), 'card')
            self.assertIn('neusoftCas', res.get('qrUrl') or '')

            deadline = time.time() + 5.0
            st = {}
            while time.time() < deadline:
                st = cli.ahu_qr_poll()
                if st.get('status') in ('ok', 'error', 'expired'):
                    break
                time.sleep(0.05)

            self.assertEqual(st.get('status'), 'ok', st)
            self.assertTrue(st.get('cardSynced'))
            self.assertEqual(st.get('username'), 'E88888888')
            self.assertEqual(len(ticket_calls), 1)
            self.assertEqual(ticket_calls[0][0], 'SYN-CARD-OK')
            self.assertIn('YCARD_STICKY=node1', ticket_calls[0][1])
            cli.ahu_qr_cancel()

    def test_cas_qr_parent_domain_castgc_cookie_extracted(self):
        """父域 Domain=.ahu.edu.cn 上的 CASTGC 也必须被提取并交给校园卡同步回调。"""
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_client(Path(td), school='ahu')
            hook_called = []
            cli.set_ahu_cas_hook(lambda c: hook_called.append(c) or {'loggedIn': True, 'profile': {'sno': 'E999', 'name': '父域测试'}})

            def fake_http(opener, method, url, data=None, headers=None, timeout=20):
                jar = None
                for h in getattr(opener, 'handlers', []):
                    if hasattr(h, 'cookiejar'):
                        jar = h.cookiejar
                        break
                if url.endswith('/sso/login'):
                    return 302, {'Location': 'https://one.ahu.edu.cn/cas/login?service=https%3A%2F%2Fjw.ahu.edu.cn%2Fstudent%2Fsso%2Flogin'}, b'', url
                if 'one.ahu.edu.cn/cas/login' in url:
                    return 200, {}, b'<html>cas</html>', url
                if 'checkQrCodeScan' in url:
                    return 200, {}, b'cb("QR_PARENT_DOM")', url
                if 'qRCodeAction' in url:
                    if jar is not None:
                        jar.set_cookie(http.cookiejar.Cookie(
                            0, 'SESSION', 'AHU_SESS_PD', None, False,
                            'jw.ahu.edu.cn', False, False, '/', True, False,
                            None, False, None, None, {},
                        ))
                        jar.set_cookie(http.cookiejar.Cookie(
                            0, 'CASTGC', 'TGT-PARENT-DOM', None, False,
                            '.ahu.edu.cn', True, True, '/', True, False,
                            None, False, None, None, {},
                        ))
                    return 200, {}, b'<html>home</html>', 'https://jw.ahu.edu.cn/student/home'
                if url.endswith('/home'):
                    return 200, {}, b'<html>home</html>', url
                raise AssertionError(f'unexpected url: {url}')

            cli._http = fake_http
            res = cli.ahu_qr_start('cas', target='jw')
            self.assertTrue(res.get('ok'))
            deadline = time.time() + 5.0
            st = {}
            while time.time() < deadline:
                st = cli.ahu_qr_poll()
                if st.get('status') in ('ok', 'error', 'expired'):
                    break
                time.sleep(0.05)
            self.assertEqual(st.get('status'), 'ok', st)
            self.assertTrue(st.get('cardSynced'))
            self.assertTrue(hook_called and 'CASTGC=TGT-PARENT-DOM' in hook_called[0])
            cli.ahu_qr_cancel()


class TestYcardEnhancements(unittest.TestCase):
    def test_turnover_rejects_success_false(self):
        cli = ycard.YcardClient()
        cli.token = 'tok'
        with mock.patch.object(cli, '_api', return_value={'success': False, 'msg': '系统繁忙'}):
            with self.assertRaises(ycard.CardError) as ctx:
                cli.turnover()
            self.assertEqual(ctx.exception.kind, 'server')
        with mock.patch.object(cli, '_api', return_value={'success': False, 'code': 401, 'msg': 'token失效'}):
            with self.assertRaises(ycard.CardError) as ctx:
                cli.turnover_count('2026-12-01 00:00:00', '2027-01-01 00:00:00')
            self.assertEqual(ctx.exception.kind, 'expired')
            self.assertEqual(cli.token, '')

    def test_login_via_cas_cookie(self):
        with tempfile.TemporaryDirectory() as td:
            cli = ycard.YcardClient(cache_path=Path(td) / 'ycard.json')

            def fake_fetch(jar, url, data=None, headers=None, method=None, follow=False):
                if 'neusoftCas' in url:
                    return 302, url, {'Location': 'https://one.ahu.edu.cn/cas/login?service=https%3A%2F%2Fycard.ahu.edu.cn%2Fcb'}, ''
                if 'one.ahu.edu.cn/cas/login' in url:
                    self.assertIn('CASTGC=TGT-123', jar.header_for(url))
                    return 302, url, {'Location': 'https://ycard.ahu.edu.cn/cb?ticket=ST-999'}, ''
                if 'oauth/token' in url:
                    self.assertEqual(data['username'], 'ST-999')
                    return 200, url, {}, json.dumps({
                        'access_token': 'CARD_BEARER_1',
                        'expires_in': 3600,
                        'sno': 'E12345678',
                        'name': '安大同学',
                    })
                raise AssertionError(f'unexpected url: {url}')

            with mock.patch.object(ycard, '_fetch', side_effect=fake_fetch):
                st = cli.login_via_cas_cookie('CASTGC=TGT-123')
            self.assertTrue(st.get('loggedIn'))
            self.assertEqual(cli.token, 'CARD_BEARER_1')
            self.assertEqual(cli.profile.get('sno'), 'E12345678')

    def test_login_via_cas_cookie_two_stage_neusoft_cas(self):
        """真实两跳链路：one.ahu.edu.cn 发 ST-* 给 neusoftCas，必须继续跟进拿到非 ST-* 校园卡票据再换 token。"""
        with tempfile.TemporaryDirectory() as td:
            cli = ycard.YcardClient(cache_path=Path(td) / 'ycard.json')

            def fake_fetch(jar, url, data=None, headers=None, method=None, follow=False):
                if '/berserker-auth/cas/redirect/neusoftCas' in url:
                    # 不能把 one.ahu.edu.cn 的 JSESSIONID/CASTGC 泄漏到 ycard 域名
                    self.assertEqual(jar.header_for(url), '')
                    return 302, url, {'Location': 'https://ycard.ahu.edu.cn/berserker-auth/cas/login/neusoftCas?redirectUrl=https%3A%2F%2Fycard.ahu.edu.cn%2Fplat%2F%3Fname%3DloginTransit'}, ''
                if '/berserker-auth/cas/login/neusoftCas' in url and 'ticket=' not in url:
                    return 302, url, {'Location': 'https://one.ahu.edu.cn/cas/login?service=https%3A%2F%2Fycard.ahu.edu.cn%2Fberserker-auth%2Fcas%2Flogin%2FneusoftCas%3FredirectUrl%3Dhttps%253A%252F%252Fycard.ahu.edu.cn%252Fplat%252F%253Fname%253DloginTransit'}, ''
                if 'one.ahu.edu.cn/cas/login' in url:
                    ck = jar.header_for(url)
                    self.assertEqual(ck.count('CASTGC=TGT-2HOP'), 1)
                    return 302, url, {'Location': 'https://ycard.ahu.edu.cn/berserker-auth/cas/login/neusoftCas?redirectUrl=https%3A%2F%2Fycard.ahu.edu.cn%2Fplat%2F%3Fname%3DloginTransit&ticket=ST-CAS-STEP1'}, ''
                if '/berserker-auth/cas/login/neusoftCas' in url and 'ticket=ST-CAS-STEP1' in url:
                    return 302, url, {'Location': 'https://ycard.ahu.edu.cn/plat/?name=loginTransit&ticket=SYN-REAL-STEP2'}, ''
                if 'oauth/token' in url:
                    self.assertEqual(data['username'], 'SYN-REAL-STEP2')
                    return 200, url, {}, json.dumps({
                        'access_token': 'CARD_BEARER_2HOP',
                        'expires_in': 3600,
                        'sno': 'E22222222',
                        'name': '两跳同学',
                    })
                raise AssertionError(f'unexpected url: {url}')

            with mock.patch.object(ycard, '_fetch', side_effect=fake_fetch):
                st = cli.login_via_cas_cookie('CASTGC=TGT-2HOP; JSESSIONID=CAS_ONLY')
            self.assertTrue(st.get('loggedIn'))
            self.assertEqual(cli.token, 'CARD_BEARER_2HOP')
            self.assertEqual(cli.profile.get('sno'), 'E22222222')


if __name__ == '__main__':
    unittest.main()
