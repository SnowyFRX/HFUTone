"""学习通封禁熔断的离线验证。

背景（2026-12-10 实测）：清数据后重新登录学习通，3 秒后自动全量扫 173 门课
（10 线程并发 ≈ 数百请求），服务端判定「陌生设备暴走」，返回

    {"result":0,"code":"API_ACCESS_BLOCKED",
     "errorMsg":"您已被限制访问，解除时间 2026-12-11 23:31:32"}

封禁 24 小时。这组测试锁住四条：
  1. 解除时间能正确解析成时间戳；
  2. 命中后 blocked_until() 返回解除时间；
  3. 封禁期内 _get/_post 一个请求都不发（返回合成响应）；
  4. 过期后自动恢复；clear_block() 能手动清。

另外验证轮询间隔：IM 在线 10 分钟 / 掉线 3 分钟 / 解封后 10 分钟冷静期。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

# 配置目录必须隔离，否则会读写真实 .config/cx.json
_cfg = Path(tempfile.mkdtemp(prefix='hfutone-cxblock-'))
os.environ['YKT_CONFIG_DIR'] = str(_cfg)

import cxapi           # noqa: E402
import yktcore         # noqa: E402

# 解除时间必须动态生成：写死具体日期的话，测试跑到那天之后就被判「已过期」，
# blocked_until() 正确返回 0，测试反而红。这是 2026-12-12 踩过的坑。
def _blocked_body(days_ahead: float = 1.0) -> str:
    import datetime as _dt
    until = (_dt.datetime.now() + _dt.timedelta(days=days_ahead)).strftime('%Y-%m-%d %H:%M:%S')
    return ('{"result":0,"code":"API_ACCESS_BLOCKED",'
            f'"errorMsg":"您已被限制访问，解除时间 {until}"}}')


BLOCKED_BODY = _blocked_body()


def _ts(text: str) -> float:
    from datetime import datetime
    return datetime.strptime(text, '%Y-%m-%d %H:%M:%S').timestamp()


class ParseBlockTest(unittest.TestCase):

    def test_parse_until(self):
        got = cxapi._parse_block_until(BLOCKED_BODY)
        self.assertGreater(got, 0, '应从 body 里解析出解除时间')
        self.assertGreater(got, __import__('time').time(), '解除时间应在未来')

    def test_parse_missing(self):
        self.assertEqual(cxapi._parse_block_until('{"code":0}'), 0.0)
        self.assertEqual(cxapi._parse_block_until(''), 0.0)

    def test_parse_bad_date(self):
        self.assertEqual(
            cxapi._parse_block_until('解除时间 2026-13-99 99:99:99'), 0.0)


class BlockStateTest(unittest.TestCase):

    def setUp(self):
        cxapi.clear_block()

    def tearDown(self):
        cxapi.clear_block()

    def test_note_block_records(self):
        until = cxapi.note_block(BLOCKED_BODY)
        self.assertGreater(until, 0)
        self.assertAlmostEqual(cxapi.blocked_until(), until, places=0)

    def test_non_block_body_ignored(self):
        self.assertEqual(cxapi.note_block('{"code":0}'), 0.0)
        self.assertEqual(cxapi.blocked_until(), 0.0)

    def test_expired_returns_zero(self):
        # 手动塞一个过去的时间戳
        cxapi._BLOCK_UNTIL = time.time() - 10
        cxapi._BLOCK_LOADED = True
        self.assertEqual(cxapi.blocked_until(), 0.0)

    def test_clear_block(self):
        cxapi.note_block(BLOCKED_BODY)
        self.assertGreater(cxapi.blocked_until(), 0)
        cxapi.clear_block()
        self.assertEqual(cxapi.blocked_until(), 0.0)

    def test_persisted_to_disk(self):
        """封禁状态存独立文件 cx-block.json，不再读改写整个 cx.json
        （避免并发刷新 cookie 时把旧快照写回、冲掉新 cookie）。"""
        cxapi.note_block(BLOCKED_BODY)
        f = cxapi._block_file()
        self.assertTrue(f.exists(), '封禁应落到独立文件')
        saved = json.loads(f.read_text('utf-8')).get('blockedUntil')
        self.assertGreater(float(saved or 0), 0)
        # 同时确认没有污染 cx.json
        self.assertNotIn('blockedUntil', cxapi.CxStore().read())


class FuseTest(unittest.TestCase):
    """封禁期内请求入口必须直接返回合成响应，不发真实请求。"""

    def setUp(self):
        cxapi.clear_block()
        self.calls = []
        self._orig = yktcore.request

        def fake(method, url, **kw):
            self.calls.append((method, url))
            return yktcore.Resp(200, '{"result":1,"data":{}}', '', 0, 0)

        yktcore.request = fake
        self.cx = cxapi.Cx()

    def tearDown(self):
        yktcore.request = self._orig
        cxapi.clear_block()

    def test_get_blocked_no_request(self):
        cxapi.note_block(BLOCKED_BODY)
        before = len(self.calls)
        r = self.cx._get('https://example.com/x')
        self.assertEqual(len(self.calls), before, '封禁期不该发出任何请求')
        self.assertIn('API_ACCESS_BLOCKED', r.body)

    def test_post_blocked_no_request(self):
        cxapi.note_block(BLOCKED_BODY)
        before = len(self.calls)
        r = self.cx._post('https://example.com/y')
        self.assertEqual(len(self.calls), before)
        self.assertIn('API_ACCESS_BLOCKED', r.body)

    def test_normal_request_still_works(self):
        r = self.cx._get('https://example.com/ok')
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(r.status, 200)

    def test_block_detected_from_response(self):
        def fake_block(method, url, **kw):
            self.calls.append((method, url))
            return yktcore.Resp(200, BLOCKED_BODY, '', 0, 0)

        yktcore.request = fake_block
        self.cx._get('https://example.com/boom')
        self.assertGreater(cxapi.blocked_until(), 0, '响应里的封禁应被识别')


class LoginClearsBlockTest(unittest.TestCase):
    """换账号/重新登录必须清掉旧封禁，否则新会话一进来就被自己拦死。"""

    def setUp(self):
        cxapi.clear_block()
        self._orig = yktcore.request
        yktcore.request = lambda m, u, **kw: yktcore.Resp(
            200, json.dumps({
                'status': True, 'result': 1, 'url': 'x',
                'data': {'uid': '1', 'name': '测试'},
            }, ensure_ascii=False), 'set-auth: t\r\n', 0, 0)

    def tearDown(self):
        yktcore.request = self._orig
        cxapi.clear_block()

    def test_qr_login_clears_block(self):
        cxapi.note_block(BLOCKED_BODY)
        self.assertGreater(cxapi.blocked_until(), 0, '先要有封禁')
        cx = cxapi.Cx()
        st, _msg = cx.login_qr_poll('u', 'e')
        self.assertEqual(st, 'ok', f'扫码登录应成功，实际 {st}')
        self.assertEqual(cxapi.blocked_until(), 0.0, '扫码登录成功后应清空封禁')


class LogoutKeepsBlockTest(unittest.TestCase):
    """登出只清会话，不清封禁：封禁按账号/设备算，登出再登不能绕过。"""

    def setUp(self):
        cxapi.clear_block()

    def tearDown(self):
        cxapi.clear_block()

    def test_logout_keeps_block(self):
        cxapi.note_block(BLOCKED_BODY)
        until = cxapi.blocked_until()
        self.assertGreater(until, 0)
        cx = cxapi.Cx()
        cx.logout()
        self.assertAlmostEqual(cxapi.blocked_until(), until, places=0,
                               msg='登出不应清空封禁')

    def test_block_survives_reload_from_disk(self):
        cxapi.note_block(BLOCKED_BODY)
        until = cxapi.blocked_until()
        # 模拟进程重启：内存态清零后重新从独立文件读
        cxapi._BLOCK_UNTIL = 0.0
        cxapi._BLOCK_LOADED = False
        self.assertAlmostEqual(cxapi.blocked_until(), until, places=0)


class BypassBlockTest(unittest.TestCase):
    """登录/扫码相关请求显式豁免熔断，但仍会把封禁响应记下来。"""

    def setUp(self):
        cxapi.clear_block()
        self.calls = []
        self._orig = yktcore.request

        def fake(method, url, **kw):
            self.calls.append((method, url))
            return yktcore.Resp(200, BLOCKED_BODY, '', 0, 0)

        yktcore.request = fake
        self.cx = cxapi.Cx()

    def tearDown(self):
        yktcore.request = self._orig
        cxapi.clear_block()

    def test_bypass_sends_request_and_records_block(self):
        cxapi.note_block(BLOCKED_BODY)
        before = len(self.calls)
        self.cx._post('https://example.com/login', {}, bypass_block=True)
        self.assertEqual(len(self.calls), before + 1, '豁免的请求应真正发出')
        self.assertGreater(cxapi.blocked_until(), 0)

    def test_qr_poll_reports_block_as_fail(self):
        st, msg = self.cx.login_qr_poll('u', 'e')
        self.assertEqual(st, 'fail')
        self.assertIn('限制访问', msg)


class RescanBackoffTest(unittest.TestCase):
    """失败重扫看到活动变化时，必须清退避，否则 _handle_cx_item 直接返回 cooldown。"""

    def test_rescan_clears_next_try(self):
        import autosign
        handled = []

        class _Signer:
            def rescan_course(self, course):
                return [{'activeId': 'A1', 'courseId': 'C', 'classId': 'K',
                         'signed': False, 'canAuto': True}]

        class _Cx:
            signer = _Signer()

        eng = autosign.AutoSignEngine(
            get_settings=lambda: {'cx': {'autoSign': True}},
            get_cx=lambda: _Cx(),
            get_ykt=lambda: None,
        )
        eng._cx_track['A1'] = {'next_try': time.time() + 999, 'attempts': 1}
        eng._handle_cx_item = lambda fresh, trigger, allow_notify_need=True: (
            handled.append(eng._cx_track['A1']['next_try']))
        eng._rescan_course_once({'activeId': 'A1', 'courseId': 'C',
                                 'classId': 'K', 'courseName': 'x'})
        self.assertEqual(handled, [0.0], '重试前应已清掉退避')
        self.assertEqual(eng._cx_track['A1']['attempts'], 1, 'attempts 必须保留')


class IntervalTest(unittest.TestCase):
    """轮询间隔：IM 在线 10 分钟 / 掉线 3 分钟 / 解封后冷静期。"""

    def _engine(self, poll_sec, im_online, unblock_at=0.0, clock=None):
        import autosign
        im = [im_online]
        eng = autosign.AutoSignEngine(
            get_settings=lambda: {'cx': {'autoSign': True},
                                  'ykt': {'autoSign': False},
                                  'autoSign': {'pollIntervalSec': poll_sec}},
            get_cx=lambda: None,
            get_ykt=lambda: None,
            im_status_fn=lambda: {'connected': im[0]},
            clock=clock or time.time,
        )
        eng._last_unblock_at = unblock_at
        return eng

    def test_im_online_ten_minutes(self):
        eng = self._engine(180, True)
        self.assertEqual(eng._effective_cx_interval(), 600.0)

    def test_im_offline_three_minutes(self):
        eng = self._engine(180, False)
        self.assertEqual(eng._effective_cx_interval(), 180.0)

    def test_user_max_setting_online(self):
        # 设置范围 60~600，用户拉到上限时 IM 在线仍按 600
        eng = self._engine(600, True)
        self.assertEqual(eng._effective_cx_interval(), 600.0)

    def test_user_small_setting_respected_offline(self):
        eng = self._engine(60, False)
        self.assertEqual(eng._effective_cx_interval(), 60.0)

    def test_quiet_after_unblock(self):
        fixed = [1_000_000.0]
        eng = self._engine(180, True, unblock_at=fixed[0], clock=lambda: fixed[0] + 30)
        self.assertEqual(eng._effective_cx_interval(), 900.0)
        # 冷静期过后恢复为 IM 在线的 10 分钟
        eng2 = self._engine(180, True, unblock_at=fixed[0], clock=lambda: fixed[0] + 700)
        self.assertEqual(eng2._effective_cx_interval(), 600.0)


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass
    ok = True
    try:
        res = unittest.main(verbosity=2, exit=False)
        ok = bool(res.result.wasSuccessful())
    finally:
        shutil.rmtree(_cfg, ignore_errors=True)
    sys.exit(0 if ok else 1)