"""tests/test_core_robustness.py —— 核心稳健性、新拆模块、路由分发与低覆盖协议单测。

全部离线确定性执行、时区无关（使用 time.mktime 构造本地时间）。覆盖：
  1. 拆分模块单真源引用与凭据跨校隔离（server_creds / server_settings / server_live / cxinteract_parsers / ykt_timeline）；
  2. 新拆路由模块分发（routes/ai.py / routes/autosign.py / routes/live.py / routes/system.py）；
  3. wsserve（RFC6455 握手、三种帧长、带时间戳帧、socketpair peek_close）；
  4. cxdes（FIPS 46-3 向量、PKCS#5 往返、decrypt_hex、异常入参）；
  5. updater 更新日志新旧路径降级（docs/releases/ -> docs/release-）与 HTML 错误页拒收；
  6. cxim 令牌缓存失效、重连通知、消息去重与群优先级排序；
  7. ykt_timeline 与 cxinteract_parsers 边界条件（含本地时间窗口）。
"""
from __future__ import annotations

import atexit
import base64
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path


def _mktmp(tag: str = 'rob') -> Path:
    p = Path(tempfile.mkdtemp(prefix=f'hfutone-{tag}-'))
    atexit.register(shutil.rmtree, p, True)
    return p


# 必须在 import yktcore / server 之前隔离配置目录，防止测试污染或清空本机真实 .config/
_BOOT_CFG = _mktmp('rob-boot')
os.environ['YKT_CONFIG_DIR'] = str(_BOOT_CFG)
os.environ['HFUTLIVE_HOME'] = str(_BOOT_CFG)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'web'))

import aicache                                       # noqa: E402
import aihelper                                      # noqa: E402
import cxdes                                         # noqa: E402
import cxim                                          # noqa: E402
import cxinteract                                    # noqa: E402
import cxinteract_parsers                            # noqa: E402
import server as sv                                  # noqa: E402
import server_creds                                  # noqa: E402
import server_live                                   # noqa: E402
import server_settings                               # noqa: E402
import updater                                       # noqa: E402
import wsserve                                       # noqa: E402
import ykt_timeline                                  # noqa: E402
import yktapi                                        # noqa: E402
import yktcore as core                               # noqa: E402
from routes import ai as ai_routes                   # noqa: E402


class TestSingleSourceOfTruth(unittest.TestCase):
    def test_split_module_constants_identity(self):
        self.assertIs(sv.DEFAULT_SETTINGS, server_settings.DEFAULT_SETTINGS)
        self.assertIs(sv.YKT_SIGN_MODES, server_settings.YKT_SIGN_MODES)
        self.assertIs(sv.LIVE_WORDS, server_live.LIVE_WORDS)
        self.assertIs(sv._PRELIVE_HOSTS, server_live._PRELIVE_HOSTS)
        self.assertIs(sv._MAX_AI_IMAGE_BYTES, ai_routes._MAX_AI_IMAGE_BYTES)
        self.assertIs(sv._MAX_AI_IMAGE_EDGE, ai_routes._MAX_AI_IMAGE_EDGE)
        self.assertIs(cxinteract.ERR_ENDED, cxinteract_parsers.ERR_ENDED)
        self.assertIs(cxinteract.INTERACTION_TYPES, cxinteract_parsers.INTERACTION_TYPES)
        self.assertIs(yktapi.TYPE_NAME, ykt_timeline.TYPE_NAME)


class TestServerCredsAndSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = _mktmp('creds')
        self.orig = (
            sv.CRED_DIR, sv.CRED_FILE, sv.AHU_CRED_FILE,
            sv.CARD_CRED_FILE, sv.LEGACY_CRED_FILE, sv.SETTINGS_FILE,
            sv.JW.school,
        )
        sv.CRED_DIR = self.tmp
        sv.CRED_FILE = self.tmp / 'jw-creds.json'
        sv.AHU_CRED_FILE = self.tmp / 'jw-creds-ahu.json'
        sv.CARD_CRED_FILE = self.tmp / 'card-creds.json'
        sv.LEGACY_CRED_FILE = self.tmp / 'legacy-creds.json'
        sv.SETTINGS_FILE = self.tmp / 'settings.json'

    def tearDown(self):
        (
            sv.CRED_DIR, sv.CRED_FILE, sv.AHU_CRED_FILE,
            sv.CARD_CRED_FILE, sv.LEGACY_CRED_FILE, sv.SETTINGS_FILE,
            old_school,
        ) = self.orig
        sv.JW.school = old_school

    def test_cross_school_cred_isolation_and_migration(self):
        # 旧凭据迁移
        sv.LEGACY_CRED_FILE.write_text(json.dumps({'username': '2024001', 'password': 'fake-legacy-pw'}), 'utf-8')
        self.assertEqual(server_creds.read_creds(), ('2024001', 'fake-legacy-pw'))
        self.assertTrue(sv.CRED_FILE.exists())

        # 合工大 / 安大 / 免教务 凭据严格隔离
        server_creds.write_creds('hfut_u', 'hfut_p')
        server_creds.write_ahu_creds('ahu_u', 'ahu_p')
        server_creds.write_card_creds('', 'card_p')

        sv.JW.school = 'hfut'
        self.assertEqual(server_creds.read_active_jw_creds(), ('hfut_u', 'hfut_p'))
        sv.JW.school = 'ahu'
        self.assertEqual(server_creds.read_active_jw_creds(), ('ahu_u', 'ahu_p'))
        # 校园卡学号留空时自动沿用安大教务学号
        self.assertEqual(server_creds.read_card_creds(), ('ahu_u', 'card_p'))
        sv.JW.school = 'none'
        self.assertEqual(server_creds.read_active_jw_creds(), ('', ''))

        server_creds.clear_ahu_creds()
        server_creds.clear_card_creds()
        self.assertEqual(server_creds.read_ahu_creds(), ('', ''))
        self.assertEqual(server_creds.read_card_creds(), ('', ''))
        # 非法密文安全返回空串不抛异常
        self.assertEqual(server_creds._dec_secret('enc:!!!not-base64!!!'), '')
        self.assertEqual(server_creds._dec_secret(''), '')
        self.assertEqual(server_creds._enc_secret(''), '')

    def test_settings_cleaners_edge_cases(self):
        self.assertEqual(server_settings._clamp(float('nan'), -90, 90), 0.0)
        self.assertEqual(server_settings._clamp('bad', -90, 90), 0.0)
        self.assertEqual(server_settings._clamp(120, -90, 90), 90.0)

        extras = server_settings._clean_extra_courses([
            'not-dict',
            {'courseId': '', 'classId': '2'},
            {'courseId': '1', 'classId': '2', 'name': 'A'},
            {'courseId': '1', 'classId': '2', 'name': 'A-dup'},
        ])
        self.assertEqual(len(extras), 1)

        locs = server_settings._clean_locations([
            {'address': '', 'lat': 0, 'lng': 0},
            {'id': 'l1', 'name': '教学楼', 'address': '翡翠湖', 'lat': 31.7, 'lng': 117.2},
            {'id': 'l1', 'name': '重复', 'address': '重复', 'lat': 31.7, 'lng': 117.2},
        ])
        self.assertEqual(len(locs), 1)

        rules = server_settings._clean_course_rules({
            '': {'mode': 'instant'},
            'c1': {'mode': 'delay', 'delaySec': 3},
            'c2': {'mode': 'unknown', 'delaySec': 9999},
            'c3': {'mode': 'manual', 'courseName': '高数'},
        })
        self.assertEqual(rules['c1']['delaySec'], 60)
        self.assertEqual(rules['c2']['mode'], 'instant')
        self.assertEqual(rules['c3']['mode'], 'manual')

        mem = server_settings._clean_location_memory({
            'c1': {'address': '西二', 'lat': 31.8, 'lng': 117.3, 'at': '10:00'},
            '': {'address': 'skip'},
        })
        self.assertIn('c1', mem)
        self.assertEqual(len(mem), 1)


class TestServerLivePureHelpers(unittest.TestCase):
    def test_stream_serialization_and_scoring(self):
        out = server_live._serialize_live_streams([
            {'name': 'PPT', 'rtmp': 'rtmp://172.31.241.28/ppt', 'hls': 'http://172.31.241.28/ppt.m3u8'},
            {'name': '老师', 'rtmp': 'rtmp://172.31.241.28/tea', 'hls': ''},
            {'name': '学生', 'rtmp': '', 'hls': ''},
            {'name': '全景', 'rtmp': '', 'hls': ''},
            {'name': 'PPT', 'rtmp': '', 'hls': ''},
        ])
        keys = [x['key'] for x in out]
        self.assertEqual(keys[:4], ['ppt', 'teacher', 'student', 'ch3'])
        self.assertEqual(keys[4], 'ppt_4')
        self.assertTrue(out[1]['withAudio'])

        self.assertGreater(
            server_live._course_name_prefix_score('高等数学', '高等数学'),
            server_live._course_name_prefix_score('高等数学', '高等代数'),
        )
        lives = server_live.live_courses([
            {'id': '1', 'statusName': '正在直播'},
            {'id': '2', 'statusName': '已结束'},
            'bad-row',
        ])
        self.assertEqual([x['id'] for x in lives], ['1'])
        self.assertEqual(server_live.ppt_stream([{'name': '老师'}, {'name': 'PPT'}])['name'], 'PPT')
        self.assertIsNone(server_live.ppt_stream([{'name': '老师'}]))


class TestSplitRoutesDispatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = _mktmp('routes-rob')
        cls.orig_cfg = core.CONFIG_DIR
        cls.orig_settings = sv.SETTINGS_FILE
        cls.orig_cred = sv.CRED_DIR
        cls.orig_client_log = sv.CLIENT_LOG
        cls.orig_events_path = sv.AUTOSIGN._events_path
        core.CONFIG_DIR = cls.tmp
        sv.CRED_DIR = cls.tmp
        sv.SETTINGS_FILE = cls.tmp / 'settings.json'
        sv.CLIENT_LOG = cls.tmp / 'client-errors.log'
        sv.AUTOSIGN._events_path = cls.tmp / 'cx-events.jsonl'
        aicache.configure(cls.tmp / 'ai-answers.json')

        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), sv.Handler)
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()
        cls.base = f'http://127.0.0.1:{cls.port}'

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        core.CONFIG_DIR = cls.orig_cfg
        sv.CRED_DIR = cls.orig_cred
        sv.SETTINGS_FILE = cls.orig_settings
        sv.CLIENT_LOG = cls.orig_client_log
        sv.AUTOSIGN._events_path = cls.orig_events_path
        aicache.configure(_BOOT_CFG / 'ai-answers.json')

    def _req(self, method: str, path: str, body: dict | None = None) -> tuple[int, str]:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        r = urllib.request.Request(self.base + path, data=data, method=method)
        r.add_header('Origin', self.base)
        if data is not None:
            r.add_header('Content-Type', 'application/json')
        try:
            with urllib.request.urlopen(r, timeout=5) as resp:
                return resp.status, resp.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode('utf-8', 'replace')

    def test_system_and_unknown_routes(self):
        code, txt = self._req('GET', '/api/settings/export')
        self.assertEqual(code, 200)
        exp = json.loads(txt)
        self.assertTrue(exp['ok'])

        code, txt = self._req('POST', '/api/settings/import', exp)
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        code, txt = self._req('POST', '/api/app/lifecycle', {'foreground': True, 'online': True})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        code, txt = self._req('GET', '/api/diag/text?sections=env')
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        code, txt = self._req('POST', '/api/client_log', {'kind': 'test', 'message': 'ok'})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        # 非法自定义流地址必须被白名单拦住（403），防止向 ffmpeg 注入本地文件或任意地址
        code_bad, txt_bad = self._req('POST', '/api/live/ppt/start', {'url': 'file:///etc/passwd'})
        self.assertEqual(code_bad, 403)
        self.assertFalse(json.loads(txt_bad)['ok'])

        # 非 dict JSON 请求体（如数组）不应导致 4 组路由抛 AttributeError 断连
        for ep in ('/api/jw/school', '/api/cx/scan', '/api/ykt/applogin/start'):
            r = urllib.request.Request(self.base + ep, data=b'[1,2,3]', method='POST')
            r.add_header('Origin', self.base)
            r.add_header('Content-Type', 'application/json')
            try:
                with urllib.request.urlopen(r, timeout=5) as resp:
                    status = resp.status
            except urllib.error.HTTPError as e:
                status = e.code
            self.assertIn(status, (200, 400, 403, 404))

        code, _ = self._req('GET', '/api/nonexistent_xyz')
        self.assertEqual(code, 404)
        code, _ = self._req('POST', '/api/nonexistent_xyz', {})
        self.assertEqual(code, 404)

    def test_ai_routes_cache_stream_and_error(self):
        code, txt = self._req('POST', '/api/ai/cache', {'problemIds': ['p1']})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        orig_stream = aihelper.explain_question_stream
        orig_models = aihelper.list_models
        orig_test = aihelper.test_connection
        try:
            aihelper.list_models = lambda cfg: {'ok': True, 'models': ['deepseek-reasoner']}
            aihelper.test_connection = lambda cfg: {'ok': True, 'model': 'deepseek-reasoner'}
            def _fake_stream(cfg, emit, **kw):
                emit('思考中')
                return {'ok': True, 'suggested': 'A'}
            aihelper.explain_question_stream = _fake_stream

            code, txt = self._req('POST', '/api/ai/models', {'protocol': 'openai'})
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(txt)['models'], ['deepseek-reasoner'])

            code, txt = self._req('POST', '/api/ai/test', {'model': 'deepseek-reasoner'})
            self.assertEqual(code, 200)
            self.assertTrue(json.loads(txt)['ok'])

            code, txt = self._req('POST', '/api/ai/explain_stream', {'body': '1+1=?'})
            self.assertEqual(code, 200)
            self.assertIn('思考中', txt)
            self.assertIn('"done": true', txt)
        finally:
            aihelper.explain_question_stream = orig_stream
            aihelper.list_models = orig_models
            aihelper.test_connection = orig_test

        code, _ = self._req('POST', '/api/ai/unknown', {})
        self.assertEqual(code, 404)

    def test_autosign_and_live_routes(self):
        code, txt = self._req('POST', '/api/autosign/clear', {})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        code, txt = self._req('POST', '/api/autosign/test_notify', {'mode': 'signed'})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        code, txt = self._req('POST', '/api/autosign/report/save', {'image': '!!!bad-b64!!!'})
        self.assertEqual(code, 200)
        self.assertFalse(json.loads(txt)['ok'])

        code, _ = self._req('GET', '/api/autosign/unknown')
        self.assertEqual(code, 404)
        code, _ = self._req('POST', '/api/autosign/unknown', {})
        self.assertEqual(code, 404)

        code, txt = self._req('GET', '/api/live/state')
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        code, _ = self._req('GET', '/api/live/flv?url=http://evil.example/a.flv')
        self.assertEqual(code, 403)
        code, _ = self._req('GET', '/api/live/hls?url=http://evil.example/a.m3u8')
        self.assertEqual(code, 403)
        code, _ = self._req('GET', '/api/live/ppt/ws')
        self.assertEqual(code, 400)

        code, txt = self._req('POST', '/api/live/stop', {'channel': 'ppt'})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])

        code, txt = self._req('POST', '/api/live/qr_frame', {'image': ''})
        self.assertEqual(code, 400)
        self.assertFalse(json.loads(txt)['ok'])

        code, txt = self._req('POST', '/api/close_players', {})
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(txt)['ok'])


class TestWsServeAndCxDes(unittest.TestCase):
    def test_wsserve_handshake_framing_and_peek_close(self):
        # RFC 6455 标准测试向量
        self.assertEqual(
            wsserve.accept_key('dGhlIHNhbXBsZSBub25jZQ=='),
            's3pPLMBiTxaQ9kYGzzhZRbK+xOo=',
        )
        # 短帧 (<126) + 时间戳
        f_small = wsserve.frame(b'abc', opcode=0x2, stamp=1234.5)
        self.assertEqual(f_small[0], 0x82)
        self.assertEqual(f_small[1], 11)
        self.assertAlmostEqual(struct.unpack('<d', f_small[2:10])[0], 1234.5)
        self.assertEqual(f_small[10:], b'abc')

        # 中帧 (126..65535)
        f_med = wsserve.frame(b'x' * 200)
        self.assertEqual(f_med[1], 126)
        self.assertEqual(struct.unpack('>H', f_med[2:4])[0], 200)

        # 大帧 (>=65536)
        f_big = wsserve.frame(b'y' * 70000)
        self.assertEqual(f_big[1], 127)
        self.assertEqual(struct.unpack('>Q', f_big[2:10])[0], 70000)

        # socketpair 实测 peek_close（无数据 -> True；非 close -> True；close 0x88 -> False；EOF -> False）
        s1, s2 = socket.socketpair()
        try:
            self.assertTrue(wsserve.peek_close(s1))
            s2.sendall(bytes([0x89, 0x80, 0, 0, 0, 0]))   # ping frame
            time.sleep(0.01)
            self.assertTrue(wsserve.peek_close(s1))
            s2.sendall(bytes([0x88, 0x80, 0, 0, 0, 0]))   # close frame
            time.sleep(0.01)
            self.assertFalse(wsserve.peek_close(s1))
        finally:
            s1.close()
            s2.close()

    def test_cxdes_fips_vector_and_pkcs5_roundtrip(self):
        key = bytes.fromhex('133457799BBCDFF1')
        cipher = bytes.fromhex('85E813540F0AB405')
        self.assertEqual(cxdes.des_ecb_decrypt(cipher, key, unpad=False).hex().upper(), '0123456789ABCDEF')

        # PKCS#5 加密 -> decrypt_hex 解密往返
        k8 = b'12345678'
        subkeys = cxdes._key_schedule(k8)
        msg = b'hello' + bytes([3, 3, 3])
        enc = cxdes._block(msg, subkeys, decrypt=False)
        self.assertEqual(cxdes.decrypt_hex(enc.hex(), '12345678'), 'hello')

        with self.assertRaises(ValueError):
            cxdes.des_ecb_decrypt(b'123', k8)
        with self.assertRaises(ValueError):
            cxdes.des_ecb_decrypt(b'12345678', b'short')


class TestUpdaterAndCxImRobustness(unittest.TestCase):
    def test_updater_changelog_new_and_legacy_fallback(self):
        orig_req = updater.core.request
        seen: list[str] = []

        class _R:
            def __init__(self, status, body):
                self.status = status
                self.body = body

        try:
            # 1) 新路径 docs/releases/ 命中，且自动跳过 HTML 错误页
            def _mock_new(method, url, **kw):
                seen.append(url)
                if 'fastly.jsdelivr.net' in url:
                    return _R(200, '<html>502 Bad Gateway</html>')
                if '/docs/releases/release-3.3.9.md' in url and 'gh-proxy.com' in url:
                    return _R(200, '# HFUTone 3.3.9\n- 修复')
                return _R(404, '')

            updater.core.request = _mock_new
            txt = updater.fetch_changelog('v3.3.9')
            self.assertIn('HFUTone 3.3.9', txt)
            self.assertTrue(any('/docs/releases/release-3.3.9.md' in u for u in seen))

            # 2) 新路径全部 404 时，兼容回退旧路径 docs/release-3.3.8.md
            seen.clear()
            def _mock_legacy(method, url, **kw):
                seen.append(url)
                if '/docs/release-3.3.8.md' in url and 'fastly.jsdelivr.net' in url:
                    return _R(200, '# HFUTone 3.3.8\n- 历史版本')
                return _R(404, '')

            updater.core.request = _mock_legacy
            txt2 = updater.fetch_changelog('3.3.8')
            self.assertIn('历史版本', txt2)

            # 3) 非法版本号直接返回空串不发请求
            seen.clear()
            self.assertEqual(updater.fetch_changelog('../etc/passwd'), '')
            self.assertEqual(seen, [])
        finally:
            updater.core.request = orig_req

    def test_cxim_token_cache_invalidation_and_dedupe(self):
        client = cxim.BackendIMClient(
            get_cx_state=lambda: None,
            on_activities=lambda items, rt=True: None,
            priority_courses_fn=lambda: ['高等数学'],
        )
        # 消息去重与环形上限
        self.assertTrue(client._remember_msg_id('m1', limit=3))
        self.assertFalse(client._remember_msg_id('m1', limit=3))
        self.assertTrue(client._remember_msg_id('m2', limit=3))
        self.assertTrue(client._remember_msg_id('m3', limit=3))
        self.assertTrue(client._remember_msg_id('m4', limit=3))
        # m1 被挤出后可再次进入
        self.assertTrue(client._remember_msg_id('m1', limit=3))

        # token 缓存与主动失效
        client._cached_token_uid = 'u1'
        client._cached_token = 'fake-cached-tok'
        client._cached_token_exp = time.time() + 3600
        tok, err = client._get_token('u1', 'pwd')
        self.assertEqual((tok, err), ('fake-cached-tok', ''))
        client._invalidate_token()
        self.assertEqual(client._cached_token, '')
        self.assertEqual(client._cached_token_exp, 0.0)

        # 群优先级排序：今日课程优先排在前面
        ranked = client._rank_groups([
            {'groupId': 'g1', 'name': '普通讨论群'},
            {'groupId': 'g2', 'name': '2026高等数学A班'},
        ])
        self.assertEqual(ranked[0]['groupId'], 'g2')

        # 切号清理与网络/策略变更通知
        client.reset_for_account_switch()
        client.notify_network_changed()
        client.notify_policy_changed()
        payload = client.status_payload()
        self.assertIn('state', payload)
        self.assertIn('connected', payload)


class TestTimelineAndInteractEdgeCases(unittest.TestCase):
    def test_ykt_timeline_helpers_and_jwt_uid(self):
        # 构造伪 JWT payload {"user_id": 123456}
        pl = base64.urlsafe_b64encode(json.dumps({'user_id': 123456}).encode('utf-8')).decode('ascii').rstrip('=')
        fake_cookie = f'csrftoken=dummy_csrf; sessionid=aaa.{pl}.sig'
        self.assertEqual(ykt_timeline.user_id_from_cookie(fake_cookie), 123456)
        self.assertEqual(ykt_timeline.user_id_from_cookie('sessionid=not-a-jwt'), 0)

        self.assertEqual(
            ykt_timeline._cookie_from_body(json.dumps({'data': {'sessionid': 'dummy_s', 'csrftoken': 'dummy_c'}})),
            'sessionid=dummy_s; csrftoken=dummy_c',
        )
        self.assertEqual(ykt_timeline.normalize_result(2, 'c、a，b'), ['A', 'B', 'C'])
        self.assertEqual(ykt_timeline.normalize_result(3, '空1;空2'), ['空1', '空2'])
        self.assertEqual(ykt_timeline.normalize_result(5, '简答')['content'], '简答')
        self.assertTrue(ykt_timeline.is_already_answered(50028, ''))
        self.assertTrue(ykt_timeline.is_already_answered(0, 'ALREADY_ANSWERED'))
        self.assertFalse(ykt_timeline.is_already_answered(0, ''))

    def test_activity_display_range_timezone_independent(self):
        # 使用 time.mktime 按本地时区构造今日 10:00，保证跨时区 CI 确定性
        lt = time.localtime()
        today_10 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 10, 0, 0, 0, 0, -1))
        in_range = {'startTime': int((today_10 - 3600) * 1000)}
        old_item = {'startTime': int((today_10 - 5 * 86400) * 1000)}
        self.assertTrue(cxinteract_parsers._activity_in_display_range(in_range, today_10))
        self.assertFalse(cxinteract_parsers._activity_in_display_range(old_item, today_10))

        # XSS HTML 清洗
        cleaned = cxinteract_parsers.sanitize_html(
            '<p>题干<script>alert(1)</script><img src="https://p.ananas.chaoxing.com/a.png">'
            '<img src="https://evil.example/x.png"></p>'
        )
        self.assertNotIn('script', cleaned)
        self.assertNotIn('evil.example', cleaned)
        self.assertIn('p.ananas.chaoxing.com', cleaned)


if __name__ == '__main__':
    unittest.main()
