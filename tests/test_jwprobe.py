"""jwapi.JwClient.probe_alive 三态探活与 EAMS5 302 跳转判定单测。"""
from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:
    import yktcore  # noqa: F401
except ImportError:
    stub = types.ModuleType('yktcore')
    stub.CONFIG_DIR = Path(tempfile.gettempdir()) / 'hfutone-test-cfg'
    stub.log = lambda *_a, **_kw: None
    sys.modules['yktcore'] = stub

import jwapi  # noqa: E402


class _FakeClient(jwapi.JwClient):
    def __init__(self, tmpdir: Path):
        self._now = 10000.0
        super().__init__(cache_path=tmpdir / 'jw-cache.json', clock=lambda: self._now)
        self.calls: list[str] = []
        self.next_resp: tuple[int, dict, bytes, str] | Exception = (
            200, {}, b'<html>ok</html>', 'http://jxglstu.hfut.edu.cn/eams5-student/for-std/course-table/info/12345'
        )

    def _http(self, opener, method, url, data=None, headers=None, timeout=15):
        self.calls.append(url)
        if isinstance(self.next_resp, Exception):
            raise self.next_resp
        return self.next_resp


class JwProbeAliveTest(unittest.TestCase):
    def _make_logged_in(self, tmpdir: Path, student_id: str = '12345') -> _FakeClient:
        cli = _FakeClient(tmpdir)
        cli.session_cookie = 'SESSION=abc123'
        cli.session_at = cli._now
        cli.student_id = student_id
        cli._last_probe_ok = True
        cli._last_probe_at = cli._now
        return cli

    def test_200_with_student_id_stays_alive(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td), student_id='998877')
            cli.next_resp = (
                200, {}, b'<html>course-table</html>',
                'http://jxglstu.hfut.edu.cn/eams5-student/for-std/course-table/info/998877',
            )
            self.assertIs(cli.probe_alive(), True)
            self.assertTrue(cli.calls[-1].endswith('/for-std/course-table/info/998877'))
            p = cli.cached_payload()
            self.assertTrue(p['loggedIn'])
            self.assertIs(p['sessionAlive'], True)

    def test_302_to_course_table_info_is_alive(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td), student_id='')
            cli.next_resp = (
                302,
                {'Location': '/eams5-student/for-std/course-table/info/54321'},
                b'',
                'http://jxglstu.hfut.edu.cn/eams5-student/for-std/course-table',
            )
            self.assertIs(cli.probe_alive(), True)
            self.assertGreater(cli.session_at, 0.0)
            p = cli.cached_payload()
            self.assertTrue(p['loggedIn'])
            self.assertIs(p['sessionAlive'], True)

    def test_302_to_cas_or_eams_login_invalidates_session(self):
        for loc in (
            'https://cas.hfut.edu.cn/cas/login?service=http://jxglstu.hfut.edu.cn',
            '/eams5-student/login',
        ):
            with tempfile.TemporaryDirectory() as td:
                cli = self._make_logged_in(Path(td))
                cli.next_resp = (302, {'Location': loc}, b'', 'http://jxglstu.hfut.edu.cn/for-std/course-table')
                self.assertIs(cli.probe_alive(), False)
                self.assertEqual(cli.session_at, 0.0)
                p = cli.cached_payload()
                self.assertFalse(p['loggedIn'])
                self.assertIs(p['sessionAlive'], False)

    def test_network_error_returns_none_and_keeps_session(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td))
            cli.next_resp = OSError('timed out')
            self.assertIsNone(cli.probe_alive())
            self.assertEqual(cli.session_at, cli._now)
            p = cli.cached_payload()
            self.assertTrue(p['loggedIn'])
            self.assertIs(p['sessionAlive'], True)

    def test_missing_active_channel_cookie_invalidates(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td))
            cli.use_webvpn = False
            cli.session_cookie = ''
            cli.webvpn_cookie = 'wengine_vpn_ticket=stale'
            self.assertIs(cli.probe_alive(), False)
            self.assertEqual(cli.calls, [])
            self.assertEqual(cli.session_at, 0.0)

    def test_set_use_webvpn_requires_webvpn_cookie(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td))
            if jwapi.SCHOOL == 'ahu':
                # 安大没有 WebVPN 网关，开关必须保持关闭，且不影响既有会话
                cli.webvpn_cookie = ''
                cli.set_use_webvpn(True)
                self.assertFalse(cli.use_webvpn)
                self.assertNotEqual(cli.session_at, 0.0)
                return
            cli.webvpn_cookie = ''
            cli.set_use_webvpn(True)
            self.assertTrue(cli.use_webvpn)
            self.assertEqual(cli.session_at, 0.0)
            self.assertIsNone(cli._last_probe_ok)
            self.assertFalse(cli._session_valid())

    def test_merge_session_cookie_preserves_srvid(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td))
            cli.session_cookie = 'SESSION=old1; SRVID=node2'
            cli._merge_session_cookie('new2')
            self.assertIn('SESSION=new2', cli.session_cookie)
            self.assertIn('SRVID=node2', cli.session_cookie)

    def test_reset_user_data_and_atomic_cache_username(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            cli = self._make_logged_in(p, student_id='111')
            cli.username = '20230001'
            cli.courses = [{'name': '高数'}]
            cli.exams = [{'course': '高数', 'date': '2099-01-01', 'daysLeft': 0}]
            cli.profile = {'name': '张三'}
            cli._save_cache()
            cli._save_program_cache()
            self.assertFalse((p / 'jw-cache.json.tmp').exists())
            reloaded = _FakeClient(p)
            self.assertEqual(reloaded.username, '20230001')

            cli._reset_user_data()
            self.assertEqual(cli.student_id, '')
            self.assertEqual(cli.courses, [])
            self.assertEqual(cli.exams, [])
            self.assertEqual(cli.profile, {})
            self.assertFalse((p / 'jw-program.json').exists())

    def test_fetch_exams_cache_hit_refreshes_days(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td))
            cli.exams = [{'course': '线代', 'dateTime': '2099-12-31 09:00-11:00', 'daysLeft': -999}]
            cli.exams_updated_at = cli._now
            res = cli.fetch_exams(force=False)
            self.assertTrue(res['ok'])
            self.assertTrue(res['cached'])
            self.assertGreater(res['exams'][0]['daysLeft'], 0)


if __name__ == '__main__':
    unittest.main()
