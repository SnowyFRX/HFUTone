"""jwapi.JwClient.probe_alive 三态探活与 EAMS5 302 跳转判定单测。"""
from __future__ import annotations

import sys
import json
import pathlib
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
        super().__init__(cache_path=tmpdir / 'jw-cache.json', clock=lambda: self._now,
                         school='hfut')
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
            if cli.school == 'ahu':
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

    def test_probe_alive_absorbs_refreshed_session_cookie_and_slides_ttl(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td))
            cli.session_cookie = 'SESSION=old1; SRVID=node7'
            cli.session_at = 5000.0
            cli._now = 9999.0
            cli.next_resp = (
                200,
                {'Set-Cookie': 'SESSION=fresh9; Path=/eams5-student; HttpOnly'},
                b'<html>ok</html>',
                'http://jxglstu.hfut.edu.cn/eams5-student/for-std/course-table/info/12345',
            )
            self.assertIs(cli.probe_alive(), True)
            self.assertIn('SESSION=fresh9', cli.session_cookie)
            self.assertIn('SRVID=node7', cli.session_cookie)
            self.assertEqual(cli.session_at, 9999.0)

    @unittest.skipIf(getattr(jwapi, 'SCHOOL', '') == 'ahu', '安大分支不走工大 CAS TGC 登录')
    def test_refresh_via_tgc_renews_session_without_captcha(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td))
            cli.cas_tgc = 'TGT-fake-sample-001'
            cli.session_at = 0.0
            cli.session_cookie = ''
            seen_cookies = []

            def fake_http(opener, method, url, data=None, headers=None, timeout=15):
                cli.calls.append(url)
                seen_cookies.append((headers or {}).get('Cookie', ''))
                if '/cas/login?service=' in url:
                    return (
                        302,
                        {'Location': 'http://jxglstu.hfut.edu.cn/eams5-student/neusoft-sso/login?ticket=ST-sample'},
                        b'',
                        url,
                    )
                # 模拟 ticket 换 SESSION：给 opener 的 jar 种 SESSION Cookie
                import http.cookiejar as cj
                for h in opener.handlers:
                    jar = getattr(h, 'cookiejar', None)
                    if jar is not None:
                        c = cj.Cookie(
                            version=0, name='SESSION', value='new-sess-via-tgc',
                            port=None, port_specified=False,
                            domain='jxglstu.hfut.edu.cn', domain_specified=True, domain_initial_dot=False,
                            path='/eams5-student', path_specified=True, secure=False,
                            expires=None, discard=True, comment=None, comment_url=None, rest={},
                        )
                        jar.set_cookie(c)
                return (200, {}, b'<html>home</html>', url)

            cli._http = fake_http
            res = cli.login(force=True, use_webvpn=False)
            self.assertTrue(res.get('ok'))
            self.assertEqual(res.get('via'), 'tgc')
            self.assertIn('TGC=TGT-fake-sample-001', seen_cookies[0])
            self.assertIn('SESSION=new-sess-via-tgc', cli.session_cookie)
            self.assertTrue(cli._session_valid())

    def test_refresh_via_tgc_clears_tgc_only_on_200_expired(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td))
            cli.cas_tgc = 'TGT-fake-expired'
            # 网络异常不清空 TGC
            cli.next_resp = OSError('network down')
            r1 = cli.refresh_via_tgc(use_webvpn=False)
            self.assertFalse(r1.get('ok'))
            self.assertEqual(cli.cas_tgc, 'TGT-fake-expired')
            # 返回 200 登录页才确认过期并清空 TGC
            cli.next_resp = (200, {}, b'<html>login</html>', 'https://cas.hfut.edu.cn/cas/login')
            r2 = cli.refresh_via_tgc(use_webvpn=False)
            self.assertFalse(r2.get('ok'))
            self.assertTrue(r2.get('tgcExpired'))
            self.assertEqual(cli.cas_tgc, '')

    def test_uniapp_rsa_encrypt_and_parsers_and_fallback(self):
        import base64
        import json

        ct1 = jwapi.rsa_pkcs1_encrypt_b64('SamplePass123')
        ct2 = jwapi.rsa_pkcs1_encrypt_b64('SamplePass123')
        self.assertEqual(len(base64.b64decode(ct1)), 128)
        self.assertNotEqual(ct1, ct2)  # PKCS#1 v1.5 随机非零填充

        # 课表 / 考试 / 学籍解析器对齐测试
        courses, w1 = jwapi.parse_uniapp_courses({
            'data': [{
                'id': 801, 'code': 'CS101',
                'course': {'nameZh': '数据结构', 'credits': 3.5},
                'teacherAssignmentList': ['王老师'],
                'schedules': [{
                    'date': '2026-09-07', 'weekday': 1,
                    'startTime': 800, 'endTime': 950,
                    'teacherName': '王老师', 'room': {'nameZh': '西教201'}, 'weekIndex': 1,
                }],
            }]
        })
        self.assertEqual(len(courses), 1)
        self.assertEqual(courses[0]['name'], '数据结构')
        self.assertEqual(courses[0]['room'], '西教201')
        self.assertEqual(courses[0]['startTime'], '08:00')
        self.assertEqual(w1, '2026-09-07')

        exams = jwapi.parse_uniapp_exams({
            'data': [{
                'courseNameZh': '操作系统', 'examDate': '2099-06-20',
                'startTime': 900, 'endTime': 1100,
                'place': '翡翠科教楼A101', 'examType': {'nameZh': '期末考试'},
            }]
        })
        self.assertEqual(len(exams), 1)
        self.assertEqual(exams[0]['name'], '操作系统')
        self.assertGreater(exams[0]['daysLeft'], 0)

        prof = jwapi.parse_uniapp_profile({
            'data': [{
                'code': '2023999999',
                'cultivateType': {'nameZh': '本科'},
                'department': {'nameZh': '计算机与信息学院'},
                'major': {'nameZh': '计算机科学与技术'},
                'adminclass': {'nameZh': '计科23-1班'},
                'campus': {'nameZh': '翡翠湖校区'},
                'stdStatus': {'nameZh': '在籍'},
                'program': {'nameZh': '2023培养方案'},
                'personInfo': {
                    'nameZh': '测试同学', 'idCardNumber': '340100200501011234',
                    'enterSchoolDate': '2023-09-01', 'studyYears': 4.0,
                },
            }]
        })
        self.assertEqual(prof['name'], '测试同学')
        self.assertIn('****', prof['idNo'])

        # 当 EAMS5 失败时 fetch_exams 自动走 UniApp JWT 兜底成功
        with tempfile.TemporaryDirectory() as td:
            cli = _FakeClient(Path(td))
            cli._get_credentials = lambda: ('2023999999', 'SamplePass123')
            cli.session_at = 0.0
            cli.session_cookie = ''

            def fake_http(opener, method, url, data=None, headers=None, timeout=15):
                if 'passwordLogin' in url:
                    return (200, {}, json.dumps({'data': {'idToken': 'jwt-sample-dummy-ok'}}).encode('utf-8'), url)
                if '/exam/student/exam' in url:
                    return (200, {}, json.dumps({'data': [{
                        'courseNameZh': '计算机网络', 'examDate': '2099-06-25',
                        'startTime': 1400, 'endTime': 1600,
                        'place': '西二教101', 'examType': {'nameZh': '期末'},
                    }]}).encode('utf-8'), url)
                raise OSError('eams5 blocked')

            cli._http = fake_http
            cli.detect_channel = lambda force=False: False
            res = cli.fetch_exams(force=True)
            self.assertTrue(res['ok'])
            self.assertEqual(res.get('via'), 'uniapp')
            self.assertEqual(res['exams'][0]['name'], '计算机网络')
            self.assertTrue(cli.cached_payload()['uniappReady'])

    def test_account_switch_preserves_new_tgc_and_multi_set_cookie(self):
        with tempfile.TemporaryDirectory() as td:
            cli = self._make_logged_in(Path(td), student_id='111')
            cli.username = '20220001'
            cli.cas_tgc = 'TGT-old-account'

            # 1) 多条 Set-Cookie 合并解析测试
            class _FakeHdrs:
                def items(self):
                    return [('Set-Cookie', 'JSESSIONID=xyz; Path=/cas')]
                def get_all(self, k):
                    if k == 'Set-Cookie':
                        return ['TGC=TGT-multi-sample; Path=/cas; HttpOnly', 'JSESSIONID=xyz; Path=/cas']
                    return []

            merged = cli._collect_headers(_FakeHdrs())
            self.assertEqual(cli._extract_tgc([], merged), 'TGT-multi-sample')

            # 2) 切换学号时，先清空旧数据，再写入新账号的 TGC（不能被 _reset_user_data 误清）
            def fake_http(opener, method, url, data=None, headers=None, timeout=15):
                import http.cookiejar as cj
                for h in opener.handlers:
                    jar = getattr(h, 'cookiejar', None)
                    if jar is not None:
                        jar.set_cookie(cj.Cookie(
                            version=0, name='SESSION', value='sess-new-user',
                            port=None, port_specified=False,
                            domain='jxglstu.hfut.edu.cn', domain_specified=True, domain_initial_dot=False,
                            path='/eams5-student', path_specified=True, secure=False,
                            expires=None, discard=True, comment=None, comment_url=None, rest={},
                        ))
                return (200, {}, b'<html>ok</html>', url)

            cli._http = fake_http
            res = cli._exchange_ticket_for_session(
                'http://jxglstu.hfut.edu.cn/eams5-student/neusoft-sso/login?ticket=ST-new',
                None,
                username='20230002',
                new_tgc='TGT-new-account-sample',
            )
            self.assertTrue(res['ok'])
            self.assertEqual(cli.username, '20230002')
            self.assertEqual(cli.student_id, '')
            self.assertEqual(cli.cas_tgc, 'TGT-new-account-sample')

    def test_campus_layout_extract_and_course_inference(self):
        # 1) get-data JSON 提取 timeTableLayoutId 与官方名称
        self.assertEqual(jwapi._extract_layout_id_from_obj({'lessonIds': [1], 'timeTableLayoutId': 22}), 22)
        self.assertEqual(
            jwapi.parse_layout_name({'result': {'nameZh': '屯溪路校区课表布局'}}),
            '屯溪路校区作息',
        )
        # 2) 按真实课表时间推算翡翠湖/屯溪路作息（45 分钟一节）
        inferred = jwapi.infer_layout_from_courses([
            {'startUnit': 1, 'endUnit': 2, 'startTime': '08:10', 'endTime': '09:50'},
            {'startUnit': 7, 'endUnit': 8, 'startTime': '15:50', 'endTime': '17:30'},
            {'startUnit': 9, 'endUnit': 10, 'startTime': '19:20', 'endTime': '21:00'},
        ])
        by_idx = {u['index']: (u['startTime'], u['endTime']) for u in inferred}
        self.assertEqual(by_idx[1], ('08:10', '08:55'))
        self.assertEqual(by_idx[2], ('09:05', '09:50'))
        self.assertEqual(by_idx[7], ('15:50', '16:35'))
        self.assertEqual(by_idx[8], ('16:45', '17:30'))
        self.assertEqual(by_idx[9], ('19:20', '20:05'))
        self.assertEqual(by_idx[10], ('20:15', '21:00'))

        # 3) 旧版错误 50 分钟缓存加载时自动自愈
        with tempfile.TemporaryDirectory() as td:
            cache_p = Path(td) / 'jw-cache.json'
            legacy_layout = [
                {'index': 1, 'name': '第1节', 'startTime': '08:00', 'endTime': '08:50'},
                {'index': 2, 'name': '第2节', 'startTime': '09:00', 'endTime': '09:50'},
                {'index': 3, 'name': '第3节', 'startTime': '10:10', 'endTime': '11:00'},
                {'index': 4, 'name': '第4节', 'startTime': '11:10', 'endTime': '12:00'},
                {'index': 5, 'name': '第5节', 'startTime': '14:00', 'endTime': '14:50'},
                {'index': 6, 'name': '第6节', 'startTime': '15:00', 'endTime': '15:50'},
                {'index': 7, 'name': '第7节', 'startTime': '16:10', 'endTime': '17:00'},
            ]
            cache_p.write_text(json.dumps({
                'layoutId': 0,
                'layout': legacy_layout,
                'courses': [{'startUnit': 1, 'endUnit': 2, 'startTime': '08:00', 'endTime': '09:40'}],
            }), 'utf-8')
            cli = jwapi.JwClient(cache_path=cache_p)
            self.assertEqual(cli.layout[0]['endTime'], '08:45')
            self.assertEqual(cli.layout[1]['startTime'], '08:55')
            self.assertEqual(cli.layout[1]['endTime'], '09:40')
            self.assertEqual(cli.layout[6]['startTime'], '15:50')


if __name__ == '__main__':
    unittest.main()
