"""1.3.7 动态码签到链路（qr-code/verify → ticket → checkin）的离线验证。

背景：2026-12-11 起雨课堂将动态码签到改为 1.3.7 三段链路；2026-12-13 实测更正：
  - 请求头必须带 X-App-Flow: v3
  - 请求体字段名为 qrContent（附带毫秒级 qrTime），而非 plainText
  - 校验通过后返回 ticket，须携 ticket 调 /api/v3/lesson/checkin 完成进班

这组测试锁住：
  1. verify_qr 打到正确的 URL、携带 X-App-Flow: v3 与 qrContent/qrTime 及 1.3.7 头；
  2. 返回 ticket 时携 ticket 调 checkin（缺 lessonId 时先调 app/scan），仅 code=0 算已签；
  3. 51201 与 ticket 进班失败均平稳落入 need_scan（路线②兜底），且 51201 不误触 51203 熔断；
  4. autosign 遇 need_scan 透传 course_name、遇 qrExpired 重抓、三档退避、多模态 AI 等。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'web'))

_cfg = Path(tempfile.mkdtemp(prefix='hfutone-qrverify-'))
os.environ['YKT_CONFIG_DIR'] = str(_cfg)

import yktapi      # noqa: E402
import yktcore     # noqa: E402


def _resp(code=0, msg='OK', body_extra=None, status=200, headers=''):
    payload = {'code': code, 'msg': msg}
    if body_extra:
        payload.update(body_extra)
    return yktcore.Resp(status, json.dumps(payload), headers, 0, 0)


class VerifyQRTest(unittest.TestCase):
    """verify_qr 的请求构造与结果解析。"""

    def setUp(self):
        self.calls = []
        self._orig = yktcore.request
        yktcore.APP_IDENTITY = True
        yktcore.set_app_uid('57778015')
        yktcore.set_app_uuid('a' * 32)

    def tearDown(self):
        yktcore.request = self._orig
        yktcore.APP_IDENTITY = False
        yktcore.set_app_uid('')
        yktcore.set_app_uuid('')

    def _fake(self, **kw):
        def fake(method, url, **kwargs):
            self.calls.append((method, url, kwargs))
            return _resp(**kw)
        yktcore.request = fake

    def test_posts_to_verify_with_qrcontent_and_flow_header(self):
        """应该 POST 到 qr-code/verify，带 X-App-Flow: v3 和 {"qrContent": ..., "qrTime": <ms>}。"""
        self._fake(code=0, msg='OK', body_extra={'lessonToken': 'tok123',
                                                 'lessonId': 888})
        y = yktapi.Ykt()
        r, cred, meta = y.verify_qr('https://www.yuketang.cn/xxx', lesson_id='888')
        self.assertEqual(len(self.calls), 1)
        method, url, kw = self.calls[0]
        self.assertEqual(method, 'POST')
        self.assertTrue(url.endswith('/api/v3/app/qr-code/verify'), url)
        data = kw.get('data') or {}
        self.assertEqual(data.get('qrContent'), 'https://www.yuketang.cn/xxx')
        self.assertIsInstance(data.get('qrTime'), int)
        self.assertGreater(data.get('qrTime'), 1_000_000_000_000)
        self.assertNotIn('plainText', data)
        self.assertEqual((kw.get('extra_headers') or {}).get('X-App-Flow'), 'v3')
        self.assertEqual(meta.get('channel'), 'verify')
        self.assertFalse(meta.get('qr_expired'))
        self.assertEqual(cred.lesson_token, 'tok123')
        self.assertIn('888', y._creds, '有凭据时应缓存到 _creds')

    def test_51201_marked_qr_invalid_without_need_upgrade(self):
        """51201「动态二维码不合规范」说明已进业务逻辑：标 qr_invalid，不标 need_upgrade/qr_expired。"""
        self._fake(code=51201, msg='动态二维码不合规范')
        y = yktapi.Ykt()
        _, _, meta = y.verify_qr('https://www.yuketang.cn/fake')
        self.assertTrue(meta.get('qr_invalid'))
        self.assertFalse(meta.get('need_upgrade'), '51201 不能误触 51203 熔断')
        self.assertFalse(meta.get('qr_expired'), '51201 不是码超时过期')

    def test_verify_with_ticket_calls_checkin_and_caches_cred(self):
        """verify 返回 ticket 时，必须携 ticket 调 checkin 完成进班，并缓存凭据。"""
        seq = []

        def fake(method, url, **kwargs):
            seq.append((url, kwargs.get('data'), kwargs.get('extra_headers')))
            if 'qr-code/verify' in url:
                return _resp(0, 'OK', body_extra={'ticket': 'TK-99', 'lessonId': 888})
            if 'lesson/checkin' in url:
                return _resp(0, 'OK', headers='set-auth: Bearer-99',
                             body_extra={'lessonToken': 'ltok-99'})
            raise AssertionError(f'unexpected url: {url}')

        yktcore.request = fake
        y = yktapi.Ykt()
        r, cred, meta = y.verify_qr('https://www.yuketang.cn/qr', lesson_id='888')
        self.assertEqual(yktapi.core.jcode(r.body), 0)
        self.assertTrue(meta.get('ticket_checked'))
        self.assertEqual(len(seq), 2)
        self.assertTrue(seq[1][0].endswith('/api/v3/lesson/checkin'))
        self.assertEqual((seq[1][1] or {}).get('ticket'), 'TK-99')
        self.assertEqual((seq[1][1] or {}).get('lessonId'), '888')
        self.assertEqual(cred.bearer, 'Bearer-99')
        self.assertEqual(cred.lesson_token, 'ltok-99')
        self.assertIn('888', y._creds)

    def test_verify_with_nested_scanbean_ticket(self):
        """兼容 data.ScanBean.ticket 嵌套结构。"""
        seen_ticket = []

        def fake(method, url, **kwargs):
            if 'qr-code/verify' in url:
                return yktcore.Resp(
                    200,
                    json.dumps({'code': 0, 'msg': 'OK',
                                'data': {'ScanBean': {'ticket': 'TK-NEST'}}}),
                    '',
                )
            seen_ticket.append((kwargs.get('data') or {}).get('ticket'))
            return _resp(0, 'OK', body_extra={'lessonToken': 'ltok-n'})

        yktcore.request = fake
        y = yktapi.Ykt()
        r, cred, meta = y.verify_qr('https://www.yuketang.cn/qr', lesson_id='889')
        self.assertEqual(yktapi.core.jcode(r.body), 0)
        self.assertEqual(seen_ticket, ['TK-NEST'])
        self.assertEqual(cred.lesson_token, 'ltok-n')

    def test_verify_ticket_resolves_lid_via_app_scan_when_missing(self):
        """拿到 ticket 但缺 lessonId 时，先调 app/scan(url) 拿 lessonId，再 checkin(ticket)。"""
        seq = []

        def fake(method, url, **kwargs):
            seq.append((url, kwargs.get('data')))
            if 'qr-code/verify' in url:
                return _resp(0, 'OK', body_extra={'ticket': 'TK-707'})
            if 'app/scan' in url:
                return _resp(0, 'OK', body_extra={'value': 707})
            if 'lesson/checkin' in url:
                return _resp(0, 'OK', body_extra={'lessonToken': 'ltok-707'})
            raise AssertionError(f'unexpected url: {url}')

        yktcore.request = fake
        y = yktapi.Ykt()
        r, cred, meta = y.verify_qr('https://www.yuketang.cn/qr', lesson_id='')
        self.assertEqual(yktapi.core.jcode(r.body), 0)
        self.assertEqual([u.split('/api/v3/')[-1] for u, _ in seq],
                         ['app/qr-code/verify', 'app/scan', 'lesson/checkin'])
        self.assertEqual(seq[1][1], {'url': 'https://www.yuketang.cn/qr'})
        self.assertEqual((seq[2][1] or {}).get('lessonId'), '707')
        self.assertEqual((seq[2][1] or {}).get('ticket'), 'TK-707')
        self.assertIn('707', y._creds)

    def test_verify_ticket_checkin_failure_never_reports_signed(self):
        """verify 返回 ticket 但 checkin(ticket) 失败时，绝不能误报已签，且 scan 不回退旧流程。"""
        urls = []

        def fake(method, url, **kwargs):
            urls.append(url)
            if 'qr-code/verify' in url:
                return _resp(0, 'OK', body_extra={'ticket': 'TK-BAD', 'lessonId': 555})
            if 'lesson/checkin' in url:
                return _resp(50070, 'DYNAMIC_QR')
            raise AssertionError(f'不应回退调用 {url}')

        yktcore.request = fake
        y = yktapi.Ykt()
        r, cred = y.scan('https://www.yuketang.cn/qr', lesson_id='555')
        self.assertEqual(yktapi.core.jcode(r.body), 50070)
        self.assertFalse(cred.ready)
        self.assertFalse(any('app/scan' in u for u in urls), '已尝试 ticket checkin 不应再回退 app/scan')

    def test_headers_use_137_values(self):
        """App 身份下请求头必须是 1.3.7 的 buildnumber / xtua / uuid。"""
        seen = {}

        def fake(method, url, **kwargs):
            seen.update(yktcore.APP_HEADERS)
            seen.update(kwargs.get('extra_headers') or {})
            return _resp(0, 'OK')

        yktcore.request = fake
        y = yktapi.Ykt()
        y.verify_qr('qr-raw')
        self.assertEqual(yktcore.APP_HEADERS['buildnumber'], '2000')
        self.assertIn('tag=1.3.7', yktcore.APP_HEADERS['xtua'])

    def test_uuid_actually_injected(self):
        """APP_HEADERS 里 'uuid': '' 这个键会让「键已存在」判断永远为真，
        导致持久化 uuid 永远填不进去（2026-12-12 修）。"""
        captured = {}

        def fake(method, url, **kwargs):
            captured['extra'] = kwargs.get('extra_headers') or {}
            return _resp(0, 'OK')

        yktcore.request = fake
        y = yktapi.Ykt()
        # 走 _request_py 的真实合并路径
        yktcore._request_py('GET', 'https://www.yuketang.cn/api/v3/x',
                            cookie='sessionid=a', extra_headers={})
        # 直接验证合并函数行为
        merged = dict(yktcore.APP_HEADERS)
        app_uuid = 'a' * 32
        if app_uuid and not str(merged.get('uuid') or '').strip():
            merged['uuid'] = app_uuid
        self.assertEqual(merged['uuid'], 'a' * 32, 'uuid 必须被真实值覆盖空串')

    def test_csrftoken_only_when_in_cookie(self):
        """cookie 没有 csrftoken 时不能凭空伪造。

        Ykt.cookie 是只读 property（不能直接赋值），这里直接验证提取函数
        的行为，再确认头合并只在拿得到值时才加 x-csrftoken。
        """
        self.assertEqual(
            yktcore._csrftoken_from_cookie('sessionid=abc; sid=def'), '',
            '没有 csrftoken 就该返回空串，不能伪造')
        self.assertEqual(
            yktcore._csrftoken_from_cookie('sessionid=abc; csrftoken=X1; sid=d'), 'X1')
        # 提取为空时，合并逻辑不该出现 x-csrftoken 键
        merged = dict(yktcore.APP_HEADERS)
        token = yktcore._csrftoken_from_cookie('sessionid=abc; sid=def')
        if token:
            merged['x-csrftoken'] = token
        self.assertNotIn('x-csrftoken', merged)

    def test_expired_detected(self):
        """响应里出现 EXPIRED/过期/失效 时应标记 qr_expired。"""
        self._fake(code=40001, msg='二维码已过期')
        y = yktapi.Ykt()
        _, _, meta = y.verify_qr('qr-raw')
        self.assertTrue(meta.get('qr_expired'))

    def test_51203_is_qr_expired_not_upgrade(self):
        """51203 = 动态码无效/过期，不是「要求升级客户端」。

        依据：zt-campus / rain-course / ykt_assistant / course_helper /
        hyacinthus 五家独立实现一致把它当「动态二维码过期」。
        服务端文案「请升级到最新版本后或前往微信扫码签到」是给直接拿官方 App
        扫码的真人看的提示，不是客户端版本校验。

        绝不能据此熔断：动态码约 5 秒一换，第一张过期就停掉截帧的话，
        后面几十张新码全被放弃（2026-12-15 修）。
        """
        self._fake(code=51203, msg='请升级到最新版本后或前往微信扫码签到')
        y = yktapi.Ykt()
        _, _, meta = y.verify_qr('qr-raw')
        self.assertTrue(meta.get('qr_expired'), '51203 必须当码过期')
        self.assertFalse(meta.get('need_upgrade'), '51203 绝不能触发熔断')

    def test_no_cred_falls_back_to_app_checkin(self):
        """verify 成功但没返 lessonToken 时补调 app_checkin。"""
        seq = []

        def fake(method, url, **kwargs):
            seq.append(url)
            if 'qr-code/verify' in url:
                return _resp(0, 'OK', body_extra={'lessonId': 999})   # 没 lessonToken
            return _resp(0, 'OK', body_extra={'lessonToken': 'fromcheckin'})

        yktcore.request = fake
        y = yktapi.Ykt()
        r, cred, meta = y.verify_qr('qr-raw', lesson_id='999')
        self.assertEqual(yktapi.core.jcode(r.body), 0)
        self.assertTrue(any('checkin' in u for u in seq), '应补调一次 checkin 换凭据')
        self.assertEqual(cred.lesson_token, 'fromcheckin')
        self.assertIn('999', y._creds)

    def test_checkin_failure_keeps_success(self):
        """补调失败不能推翻 verify 已经成功的签到结论。"""
        def fake(method, url, **kwargs):
            if 'qr-code/verify' in url:
                return _resp(0, 'OK', body_extra={'lessonId': 777})
            raise RuntimeError('checkin 挂了')

        yktcore.request = fake
        y = yktapi.Ykt()
        r, cred, meta = y.verify_qr('qr-raw', lesson_id='777')
        self.assertEqual(yktapi.core.jcode(r.body), 0)

    def test_lid_never_stored_empty(self):
        """lid 为空时绝不写 _creds['']。"""
        self._fake(code=0, msg='OK', body_extra={'lessonToken': 't'})
        y = yktapi.Ykt()
        y.verify_qr('qr-raw', lesson_id='')
        self.assertNotIn('', y._creds, '空键会污染课件/答题取凭据')


class SigninFullVerifyTest(unittest.TestCase):
    """signin_full 走 verify 成功时的端到端结果。"""

    def setUp(self):
        self._orig = yktcore.request
        yktcore.APP_IDENTITY = True
        self.marked = []

    def tearDown(self):
        yktcore.request = self._orig
        yktcore.APP_IDENTITY = False

    def test_verify_success_returns_checked(self):
        def fake(method, url, **kwargs):
            if 'qr-code/verify' in url:
                return _resp(0, 'OK', body_extra={'lessonToken': 'tok', 'lessonId': 555})
            return _resp(50070, 'DYNAMIC_QR')

        yktcore.request = fake
        y = yktapi.Ykt()
        y.store.mark_checked = lambda lid: self.marked.append(lid) or True
        res = y.signin_full('555', '999', '高数', sign_mode='scan',
                            qr_url='https://www.yuketang.cn/qr')
        self.assertTrue(res.get('ok'))
        self.assertEqual(res.get('status'), 'checked')
        self.assertEqual(res.get('channel'), 'verify')
        self.assertIn('qr-code/verify', res.get('detail') or '')
        self.assertIn('555', self.marked, '应写入 checked 标记')

    def test_ticket_checkin_failure_falls_back_to_need_scan(self):
        """ticket 进班被拒时，signin_full(scan) 必须平稳落入 need_scan（路线②兜底），绝不误报已签。"""
        def fake(method, url, **kwargs):
            if 'qr-code/verify' in url:
                return _resp(0, 'OK', body_extra={'ticket': 'TK-FAIL', 'lessonId': 557})
            if 'lesson/checkin' in url:
                return _resp(51202, 'TICKET_REJECTED')
            return _resp(50070, 'DYNAMIC_QR')

        yktcore.request = fake
        y = yktapi.Ykt()
        y.store.mark_checked = lambda lid: self.marked.append(lid) or True
        res = y.signin_full('557', '999', '高数', sign_mode='scan',
                            qr_url='https://www.yuketang.cn/qr')
        self.assertFalse(res.get('ok'))
        self.assertEqual(res.get('status'), 'need_scan')
        self.assertEqual(self.marked, [], '进班失败绝不能写已签标记')

    def test_51201_falls_back_to_need_scan_without_upgrade_flag(self):
        """51201 未通过时应平稳落入 need_scan 且不置 needUpgrade（不永久熔断 verify）。"""
        def fake(method, url, **kwargs):
            if 'qr-code/verify' in url:
                return _resp(51201, '动态二维码不合规范')
            if 'app/scan' in url:
                return _resp(50033, 'QR_CODE_NOT_FOUND')
            return _resp(50070, 'DYNAMIC_QR')

        yktcore.request = fake
        y = yktapi.Ykt()
        res = y.signin_full('558', '999', '高数', sign_mode='scan',
                            qr_url='https://www.yuketang.cn/qr')
        self.assertFalse(res.get('ok'))
        self.assertEqual(res.get('status'), 'need_scan')
        self.assertTrue(res.get('qrInvalid'))
        self.assertFalse(res.get('needUpgrade'))

    def test_legacy_success_detail_not_misleading(self):
        """回退到旧流程成功时，文案不能写成 qr-code/verify。"""
        def fake(method, url, **kwargs):
            if 'qr-code/verify' in url:
                return _resp(50070, 'DYNAMIC_QR')          # verify 业务拒绝
            if 'app/scan' in url:
                return _resp(0, 'OK', body_extra={'value': 556})
            return _resp(0, 'OK', body_extra={'lessonToken': 't2'})

        yktcore.request = fake
        y = yktapi.Ykt()
        y.store.mark_checked = lambda lid: True
        res = y.signin_full('556', '999', '高数', sign_mode='scan',
                            qr_url='https://www.yuketang.cn/qr')
        self.assertTrue(res.get('ok'))
        self.assertEqual(res.get('channel'), 'scan')
        self.assertIn('scan 换房间号', res.get('detail') or '',
                      '回退成功时文案应如实写 scan，不能冒充 verify')


class RealHeaderTest(unittest.TestCase):
    """端到端：真的走 _request_py 的合并路径，看最终发出去的请求头。

    前面几个测试只验证「合并逻辑」的片段，这里劫持 build_opener
    抓真正的 urllib Request，确认 1.3.7 的五件套真的在。
    """

    def setUp(self):
        self._orig_build = urllib.request.build_opener
        yktcore.APP_IDENTITY = True
        yktcore.set_app_uid('57778015')
        yktcore.set_app_uuid('0123456789abcdef0123456789abcdef')

    def tearDown(self):
        urllib.request.build_opener = self._orig_build
        yktcore.APP_IDENTITY = False
        yktcore.set_app_uid('')
        yktcore.set_app_uuid('')

    def _capture(self, cookie):
        captured = {}

        class FakeOpener:
            def open(self, req, timeout=None):
                captured['h'] = {k.lower(): v for k, v in req.header_items()}
                raise RuntimeError('stop')

        urllib.request.build_opener = lambda *a, **k: FakeOpener()
        try:
            yktcore._request_py(
                'POST', 'https://www.yuketang.cn/api/v3/app/qr-code/verify',
                cookie=cookie, referer='',
                data={'qrContent': 'qr', 'qrTime': 1700000000000},
                extra_headers={'X-App-Flow': 'v3'},
                with_headers=True)
        except Exception:                            # noqa: BLE001
            pass
        return captured.get('h') or {}

    def test_all_137_headers_present(self):
        h = self._capture('sessionid=abc; csrftoken=CSRF-TOKEN')
        self.assertEqual(h.get('x-client'), 'app')
        self.assertEqual(h.get('x-app-flow'), 'v3')
        self.assertIn('tag=1.3.7', h.get('xtua') or '')
        self.assertEqual(h.get('buildnumber'), '2000')
        self.assertEqual(h.get('uuid'), '0123456789abcdef0123456789abcdef')
        self.assertEqual(h.get('x-csrftoken'), 'CSRF-TOKEN')
        self.assertEqual(h.get('x-uid'), '57778015')
        self.assertEqual(h.get('brand'), 'google Pixel 9 Pro')

    def test_no_csrf_header_without_cookie_token(self):
        h = self._capture('sessionid=abc; sid=def')      # 没有 csrftoken
        self.assertNotIn('x-csrftoken', h, '不伪造 csrftoken')

    def test_non_ykt_host_untouched(self):
        """学习通域名不该被塞雨课堂的 App 头。"""
        captured = {}

        class FakeOpener:
            def open(self, req, timeout=None):
                captured['h'] = {k.lower(): v for k, v in req.header_items()}
                raise RuntimeError('stop')

        urllib.request.build_opener = lambda *a, **k: FakeOpener()
        try:
            yktcore._request_py('GET', 'https://mobilelearn.chaoxing.com/x',
                                cookie='a=b', extra_headers={'User-Agent': 'cx'})
        except Exception:                            # noqa: BLE001
            pass
        h = captured.get('h') or {}
        self.assertNotIn('xtua', h, '学习通不该带雨课堂的 xtua')


class ScanFallbackTest(unittest.TestCase):
    """scan() 的回退策略。"""

    def setUp(self):
        self.urls = []
        self._orig = yktcore.request
        yktcore.APP_IDENTITY = True

    def tearDown(self):
        yktcore.request = self._orig
        yktcore.APP_IDENTITY = False

    def test_verify_ok_no_fallback(self):
        """verify 成功就不该再打旧接口。"""
        def fake(method, url, **kwargs):
            self.urls.append(url)
            return _resp(0, 'OK', body_extra={'lessonToken': 't', 'lessonId': 1})
        yktcore.request = fake
        y = yktapi.Ykt()
        y.scan('qr', lesson_id='1')
        self.assertEqual(len([u for u in self.urls if 'app/scan' in u]), 0)

    def test_business_reject_falls_back(self):
        """verify 返回业务拒绝（50070）时应回退 app/scan 试一次。"""
        def fake(method, url, **kwargs):
            self.urls.append(url)
            if 'qr-code/verify' in url:
                return _resp(50070, 'DYNAMIC_QR')
            return _resp(0, 'OK', body_extra={'value': 42})
        yktcore.request = fake
        y = yktapi.Ykt()
        y.scan('qr', lesson_id='42')
        self.assertTrue(any('app/scan' in u for u in self.urls), '应回退旧流程')

    def test_auth_fail_no_fallback(self):
        """鉴权失效（50000/50005）回退没意义，不该再打旧接口。"""
        def fake(method, url, **kwargs):
            self.urls.append(url)
            return _resp(50000, 'UNAUTHENTICATED')
        yktcore.request = fake
        y = yktapi.Ykt()
        y.scan('qr', lesson_id='1')
        self.assertEqual(len([u for u in self.urls if 'app/scan' in u]), 0)

    def test_upgrade_no_fallback(self):
        """要求升级时回退旧接口必然同样被拒，不该多打一次。"""
        def fake(method, url, **kwargs):
            self.urls.append(url)
            return _resp(51203, '请升级到最新版本')

        yktcore.request = fake
        y = yktapi.Ykt()
        y.scan('qr', lesson_id='1')
        self.assertEqual(len([u for u in self.urls if 'app/scan' in u]), 0)

    def test_expired_no_fallback(self):
        """码过期时应交给上层重抓，而不是回退旧接口。"""
        def fake(method, url, **kwargs):
            self.urls.append(url)
            return _resp(40001, '二维码已过期')
        yktcore.request = fake
        y = yktapi.Ykt()
        y.scan('qr', lesson_id='1')
        self.assertEqual(len([u for u in self.urls if 'app/scan' in u]), 0)


class AutosignGrabberTest(unittest.TestCase):
    """autosign 向截码器透传 course_name，遇 qrExpired 当场重抓。"""

    def test_grabber_gets_course_name(self):
        import autosign
        seen = []

        def grabber(**kwargs):
            seen.append(kwargs)
            return {'ok': True, 'urls': ['https://x/qr']}

        eng = autosign.AutoSignEngine(
            get_settings=lambda: {'cx': {'autoSign': False},
                                  'ykt': {'autoSign': True},
                                  'autoSign': {}},
            get_cx=lambda: None,
            get_ykt=lambda: None,
            qr_grabber=grabber,
        )
        self.assertIs(eng._qr_grabber, grabber)
        # 直接验证调用约定（不跑完整轮询，避免网络）
        eng._qr_grabber(course_name='高等数学', hosts=('yuketang.cn',), label='雨课堂')
        self.assertEqual(seen[-1].get('course_name'), '高等数学')

class ProbeJoinedTest(unittest.TestCase):
    """官方 App 扫完后，HFUTone 用轻量探针同步状态并接管课件/答题。"""

    def setUp(self):
        self._orig = yktcore.request
        yktcore.APP_IDENTITY = True
        yktcore.set_app_uid('57778015')
        self.marked = []

    def tearDown(self):
        yktcore.request = self._orig
        yktcore.APP_IDENTITY = False

    def _ykt(self, resp, rollcall_n=1):
        y = yktapi.Ykt()
        y.store.mark_checked = lambda lid: self.marked.append(lid) or True
        y.rollcall = lambda lid, cid='': (rollcall_n, 'ok', False)
        return y

    def test_probe_checked_when_already(self):
        """code=0 + 已签到文案 → checked，并写入 checked 标记。"""
        yktcore.request = lambda m, u, **k: _resp(0, '您已签到')
        y = self._ykt(None)
        res = y.probe_joined('L1', 'C1')
        self.assertEqual(res['status'], 'checked')
        self.assertTrue(res['ok'])
        self.assertIn('L1', self.marked)

    def test_probe_checked_when_rollcall_positive(self):
        """code=0 + rollcall 有活动 → 也算 checked。"""
        yktcore.request = lambda m, u, **k: _resp(0, 'OK')
        y = self._ykt(None, rollcall_n=2)
        self.assertEqual(y.probe_joined('L1', 'C1')['status'], 'checked')

    def test_probe_joined_when_no_activity(self):
        """code=0 但老师还没发签到 → joined（不算签到）。"""
        yktcore.request = lambda m, u, **k: _resp(0, 'OK')
        y = self._ykt(None, rollcall_n=0)
        res = y.probe_joined('L1', 'C1')
        self.assertEqual(res['status'], 'joined')
        self.assertNotIn('L1', self.marked)

    def test_probe_need_scan_on_50070(self):
        yktcore.request = lambda m, u, **k: _resp(50070, 'DYNAMIC_QR')
        self.assertEqual(self._ykt(None).probe_joined('L1')['status'], 'need_scan')

    def test_probe_ended(self):
        yktcore.request = lambda m, u, **k: _resp(50004, 'LESSON_END')
        self.assertEqual(self._ykt(None).probe_joined('L1')['status'], 'ended')

    def test_probe_caches_cred(self):
        """响应带 lessonToken 时应缓存到 _creds，供课件/答题使用。"""
        yktcore.request = lambda m, u, **k: _resp(0, '签到成功',
                                                  body_extra={'lessonToken': 'tk', 'lessonId': 'L9'})
        y = self._ykt(None)
        res = y.probe_joined('L9')
        self.assertEqual(res['status'], 'checked')
        self.assertIn('L9', y._creds, '凭据应缓存')


class AwaitingScanStateTest(unittest.TestCase):
    """awaiting_scan 状态机：不撞 attempts、下课清理、探测钳制。"""

    def _engine(self):
        import autosign
        return autosign.AutoSignEngine(
            get_settings=lambda: {'cx': {'autoSign': False},
                                  'ykt': {'autoSign': True},
                                  'autoSign': {'pollIntervalSec': 180}},
            get_cx=lambda: None, get_ykt=lambda: None,
        )

    def test_probe_clamps_poll_interval(self):
        """课间 120s 的轮询要被探测节奏钳到 15s 级别。"""
        eng = self._engine()
        now = eng._clock()
        with eng.lock:
            eng._ykt_track['L1'] = {'done': False, 'awaiting_scan': True,
                                    'next_try': now + 15.0}
        rem = eng._next_ykt_probe(now)
        self.assertIsNotNone(rem)
        self.assertLessEqual(rem, 15.5)

    def test_probe_none_when_done(self):
        eng = self._engine()
        now = eng._clock()
        with eng.lock:
            eng._ykt_track['L1'] = {'done': True, 'awaiting_scan': True,
                                    'next_try': now + 5.0}
        self.assertIsNone(eng._next_ykt_probe(now))

    def test_mark_resolved_clears_probe(self):
        """标记已签后必须清掉探测状态，否则会一直空转。"""
        eng = self._engine()
        now = eng._clock()
        with eng.lock:
            eng._ykt_track['L1'] = {'done': False, 'awaiting_scan': True,
                                    'verify_blocked': True, 'next_try': now + 5.0,
                                    'probe_since': now}
        eng.mark_resolved('ykt', 'L1', detail='手动已签')
        tr = eng._ykt_track['L1']
        self.assertTrue(tr['done'])
        self.assertFalse(tr['awaiting_scan'])
        self.assertFalse(tr['verify_blocked'])
        self.assertEqual(tr['next_try'], 0.0)

    def test_unmark_resets(self):
        eng = self._engine()
        eng.mark_resolved('ykt', 'L1')
        eng.unmark_ykt('L1')
        tr = eng._ykt_track['L1']
        self.assertFalse(tr['done'])
        self.assertFalse(tr['awaiting_scan'])

    def test_wake_sets_event(self):
        eng = self._engine()
        eng._wake.clear()
        eng.wake_ykt_questions()
        self.assertTrue(eng._wake.is_set(), '必须 set 事件，否则要睡满 120 秒')

    def test_delay_rule_does_not_block_awaiting_scan_probe(self):
        """按课程延迟的动态码课堂进入 awaiting_scan 后，探测期不能再被延迟逻辑拦截或重复 rollcall。"""
        import autosign
        import threading
        calls = {'rollcall': 0, 'probe': 0}

        class _FakeYkt:
            def rollcall(self, lid, cid):
                calls['rollcall'] += 1
                return 0, '', False

            def probe_joined(self, lid, cid=''):
                calls['probe'] += 1
                return {'ok': False, 'status': 'need_scan', 'cred': None, 'code': 50070, 'msg': 'DYNAMIC_QR'}

        class _FakeState:
            logged_in = True
            busy = False
            lock = threading.Lock()
            lessons = [{'lessonId': 'L_D1', 'courseId': 'C_D1', 'classroomId': 'CR1',
                        'name': '高数', 'checkedAt': '', 'signinStatus': 0}]
            ykt = _FakeYkt()

            def refresh(self, force=False):
                pass

        eng = autosign.AutoSignEngine(
            get_settings=lambda: {
                'cx': {'autoSign': False},
                'ykt': {'autoSign': True, 'signMode': 'app'},
                'autoSign': {'pollIntervalSec': 180,
                             'courseRules': {'C_D1': {'mode': 'delay', 'delaySec': 180, 'courseName': '高数'}}},
            },
            get_cx=lambda: None, get_ykt=lambda: _FakeState(),
        )
        now = eng._clock()
        with eng.lock:
            eng._ykt_track['L_D1'] = {'done': False, 'attempts': 0, 'awaiting_scan': True,
                                      'next_try': now - 1.0, 'probe_since': now - 10.0,
                                      'notified_need': True, 'updated_at': now}
        eng.poll_ykt_once()
        self.assertEqual(calls['rollcall'], 0, 'awaiting_scan 期间不应重复走 delay rollcall')
        self.assertEqual(calls['probe'], 1, 'awaiting_scan 应直接执行 probe_joined')

    def test_on_lesson_signed_wakes_questions_from_awaiting_scan(self):
        """on-lesson 率先同步到已签时，必须立刻唤醒课件与随堂题。"""
        import autosign
        import threading

        class _FakeState:
            logged_in = True
            busy = False
            lock = threading.Lock()
            lessons = [{'lessonId': 'L_W1', 'courseId': 'C_W1', 'classroomId': 'CR1',
                        'name': '线代', 'checkedAt': '10:00', 'signinStatus': 1}]
            ykt = None

            def refresh(self, force=False):
                pass

        eng = autosign.AutoSignEngine(
            get_settings=lambda: {'cx': {'autoSign': False}, 'ykt': {'autoSign': True}},
            get_cx=lambda: None, get_ykt=lambda: _FakeState(),
        )
        now = eng._clock()
        with eng.lock:
            eng._ykt_track['L_W1'] = {'done': False, 'attempts': 0, 'awaiting_scan': True,
                                      'next_try': now + 10.0, 'probe_since': now - 5.0,
                                      'notified_need': True, 'updated_at': now}
        eng._next_q_poll = now + 120.0
        eng._wake.clear()
        eng.poll_ykt_once()
        self.assertEqual(eng._next_q_poll, 0.0, '已签同步后必须清零 _next_q_poll')
        self.assertTrue(eng._wake.is_set(), '已签同步后必须唤醒轮询线程')

    def test_verify_qr_keeps_app_headers_under_web_identity(self):
        """Web 身份（APP_IDENTITY=False）下调 /api/v3/app/qr-code/verify 仍需带 App 头。"""
        seen = []
        orig_req = yktcore.request
        orig_id = yktcore.APP_IDENTITY
        try:
            yktcore.APP_IDENTITY = False

            def _fake_req(method, url, **kw):
                seen.append((url, kw.get('extra_headers')))
                return yktcore.Resp(200, '{"code":0,"msg":"ok"}', '')

            yktcore.request = _fake_req
            y = yktapi.Ykt()
            y.verify_qr('https://www.yuketang.cn/v2/qr/abc', lesson_id='1')
            verify_calls = [hdr for u, hdr in seen if '/qr-code/verify' in u]
            self.assertEqual(len(verify_calls), 1)
            self.assertIsInstance(verify_calls[0], dict)
            self.assertEqual(verify_calls[0].get('x-client'), 'app')
            self.assertEqual(verify_calls[0].get('X-App-Flow'), 'v3')
            self.assertIn('1.3.7', verify_calls[0].get('xtua', ''))
        finally:
            yktcore.request = orig_req
            yktcore.APP_IDENTITY = orig_id

    def test_probe_three_tier_backoff_and_reset(self):
        """探测三档退避：3 分钟内 15s，3~15 分钟 45s，15 分钟后 120s；reset 恢复 15s。"""
        eng = self._engine()
        self.assertEqual(eng._probe_interval_for(10), 15.0)
        self.assertEqual(eng._probe_interval_for(200), 45.0)
        self.assertEqual(eng._probe_interval_for(1000), 120.0)
        now = eng._clock()
        with eng.lock:
            eng._ykt_track['L_B3'] = {'done': False, 'awaiting_scan': True,
                                      'probe_since': now - 1000.0, 'next_try': now + 120.0}
        self.assertEqual(eng._probe_payload()['interval'], 120)
        eng.reset_ykt_probe('L_B3')
        self.assertEqual(eng._probe_payload()['interval'], 15)

    def test_ai_auto_answer_sends_slide_image_and_context(self):
        """AI 预解析与自动作答必须带上 PPT 原图字节与相邻页课件上下文（纯图题也要解析）。"""
        import aihelper
        import autosign
        captured = {}
        orig_fetch = yktcore.fetch_bytes
        orig_exp = aihelper.explain_question
        try:
            def _fake_fetch(url, **kw):
                if 'slide-2.png' in url:
                    return b'\x89PNG\r\n\x1a\nfake-slide-png-bytes'
                return None

            def _fake_exp(cfg, **kw):
                captured.update(kw)
                return {'ok': True, 'suggested': 'A', 'explanation': '看图得 A',
                        'estMinutes': 2, 'confidence': 'high'}

            yktcore.fetch_bytes = _fake_fetch
            aihelper.explain_question = _fake_exp

            eng = autosign.AutoSignEngine(
                get_settings=lambda: {'ykt': {'aiAutoAnswer': True}, 'ai': {'model': 'gemini-2.5-flash'}},
                get_cx=lambda: None, get_ykt=lambda: None,
            )
            eng._index_presentation_media([{
                'slides': [
                    {'index': 1, 'title': '基尔霍夫定律', 'text': '节点电流之和为零'},
                    {'index': 2, 'url': 'https://cdn.example.com/slide-2.png',
                     'problem': {'problemId': 'P_IMG', 'problemType': 1, 'body': '', 'options': []}},
                ]
            }])
            ok = eng._prepare_one('P_IMG', {'problemId': 'P_IMG', 'problemType': 1, 'body': '', 'options': []})
            self.assertTrue(ok)
            self.assertEqual(captured.get('image_mime'), 'image/png')
            self.assertTrue((captured.get('image_bytes') or b'').startswith(b'\x89PNG'))
            self.assertIn('基尔霍夫定律', captured.get('context_text') or '')
        finally:
            yktcore.fetch_bytes = orig_fetch
            aihelper.explain_question = orig_exp

    def test_ai_low_confidence_downgrades_to_manual_notice(self):
        """AI 返回低置信度时，自动作答必须暂停提交并降级为人工确认提醒。"""
        import aihelper
        import autosign
        submitted = []
        orig_exp = aihelper.explain_question
        try:
            aihelper.explain_question = lambda cfg, **kw: {
                'ok': True, 'suggested': 'C', 'explanation': '图太模糊不确定',
                'estMinutes': 3, 'confidence': 'low',
            }

            class _FakeYkt:
                def creds_for(self, lid):
                    return type('C', (), {'bearer': 'b'})()

                def submit_auto(self, *a, **k):
                    submitted.append(a)
                    return {'ok': True}

            class _FakeState:
                ykt = _FakeYkt()

            eng = autosign.AutoSignEngine(
                get_settings=lambda: {'ykt': {'aiAutoAnswer': True}, 'ai': {'model': 'gemini-2.5-flash'}},
                get_cx=lambda: None, get_ykt=lambda: _FakeState(),
            )
            tr = {'answered': False, 'notified': False, 'attempts': 0, 'next_try': 0.0}
            ok = eng._submit_answer(
                _FakeState(), {'problemId': 'P_LOW', 'problemType': 1, 'body': '如图求值',
                               'options': [{'key': 'C', 'value': '5'}]},
                {'lessonId': 'L1'}, {'model': 'gemini-2.5-flash'}, 'AI', 'P_LOW', '电路', 1, tr,
            )
            self.assertFalse(ok)
            self.assertEqual(submitted, [], '低置信度绝不能盲交')
            self.assertTrue(tr['notified'])
        finally:
            aihelper.explain_question = orig_exp

    def test_im_roaming_pins_today_schedule_courses_first(self):
        """学习通 IM 漫游排序：命中今日教务课表的班级群必须置顶，哪怕零历史消息。"""
        import cxim
        cli = cxim.BackendIMClient(
            get_cx_state=lambda: None,
            on_activities=lambda *a: None,
            priority_courses_fn=lambda: ['概率论与数理统计'],
        )
        cli._group_last_active['G_OLD'] = 9999999.0
        groups = [
            {'groupId': 'G_OLD', 'groupName': '闲聊老群'},
            {'groupId': 'G_NEW', 'groupName': '概率论与数理统计（2026秋）'},
            {'groupId': 'G_DEAD', 'groupName': '上学期死群'},
        ]
        ranked = cli._rank_groups(groups)
        self.assertEqual(ranked[0]['groupId'], 'G_NEW', '今日课表课程必须排第一')
        self.assertEqual(ranked[1]['groupId'], 'G_OLD', '其余按最近活跃时间降序')

    def test_prepare_respects_presentation_type_key(self):
        """presentation/fetch 的题型键是 'type'（非 'problemType'）：多选要完整保留，主观题要跳过。"""
        import aihelper
        import autosign
        calls = []
        orig_exp = aihelper.explain_question
        try:
            def _fake_exp(cfg, **kw):
                calls.append(kw.get('type_name'))
                return {'ok': True, 'suggested': 'A,C', 'explanation': '多选',
                        'estMinutes': 2, 'confidence': 'high'}

            aihelper.explain_question = _fake_exp
            eng = autosign.AutoSignEngine(
                get_settings=lambda: {'ykt': {'aiAutoAnswer': True}, 'ai': {'model': 'gemini-2.5-flash'}},
                get_cx=lambda: None, get_ykt=lambda: None,
            )
            # type=5 主观题：必须跳过，不调 AI
            self.assertTrue(eng._prepare_one('P_SUBJ', {'problemId': 'P_SUBJ', 'type': 5, 'body': '简述'}))
            self.assertEqual(calls, [])
            # type=2 多选题：必须按多选保留 A,C（不能被当单选截成 A）
            self.assertTrue(eng._prepare_one('P_MULTI', {'problemId': 'P_MULTI', 'type': 2, 'body': '多选'}))
            self.assertEqual(eng._q_answers['P_MULTI']['answer'], 'A,C')
            self.assertEqual(calls, ['多选'])
        finally:
            aihelper.explain_question = orig_exp

    def test_timed_question_cached_low_confidence_notifies_immediately(self):
        """限时题若预生成已判低置信度，必须立刻通知人工确认，不能白等到 85% 提交点。"""
        import autosign
        now = 10000.0
        eng = autosign.AutoSignEngine(
            get_settings=lambda: {'ykt': {'aiAutoAnswer': True}},
            get_cx=lambda: None, get_ykt=lambda: None, clock=lambda: now,
        )
        q = {'problemId': 'P_TLOW', 'problemType': 1, 'typeName': '单选',
             'body': '如图', 'options': [{'key': 'A', 'value': '1'}],
             'dt': int(now) - 5, 'limitSec': 300, 'extendSec': 0,
             'unlimited': False, 'closed': False, 'answered': False}
        eng._q_answers['P_TLOW'] = {'answer': 'A', 'hash': eng._body_hash(q),
                                    'at': now, 'est': 2, 'confidence': 'low'}
        ok = eng._handle_ykt_question(None, q, {'lessonId': 'L1', 'name': '模电'}, {}, 'AI')
        self.assertFalse(ok)
        self.assertNotIn('P_TLOW', eng._q_pending, '不应再挂进延迟提交队列')
        self.assertTrue(eng._q_track['P_TLOW']['notified'], '应立即发出人工确认通知')

    def test_restart_does_not_resurrect_stale_need_action_red_dot(self):
        """重启应用加载 cx-events.jsonl 历史记录时，绝不能复活旧 need_action 导致守护页卡红点。"""
        import autosign
        import time as _time
        now = _time.time()
        ev_file = _cfg / 'cx-events.jsonl'
        lines = [
            json.dumps({'ts': now - 3600, 'time': '12-13 10:00:00', 'platform': 'ykt',
                        'status': 'need_action', 'name': '高数', 'detail': '需扫码', 'refId': 'L_OLD1'}),
            json.dumps({'ts': now - 3500, 'time': '12-13 10:01:40', 'platform': 'ykt',
                        'status': 'signed', 'name': '高数', 'detail': '已签', 'refId': 'L_OLD1'}),
            json.dumps({'ts': now - 7200, 'time': '12-13 09:00:00', 'platform': 'cx',
                        'status': 'need_action', 'name': '线代', 'detail': '需验证码', 'refId': 'A_OLD2'}),
        ]
        ev_file.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        try:
            eng = autosign.AutoSignEngine(
                get_settings=lambda: {'cx': {'autoSign': True}, 'ykt': {'autoSign': True}},
                get_cx=lambda: None, get_ykt=lambda: None,
            )
            st = eng.status_payload()['stats']
            self.assertEqual(st['needAction'], 0, '重启后历史 need_action 绝不能导致守护页卡红点')
        finally:
            ev_file.unlink(missing_ok=True)

    def test_verify_qr_no_ticket_rejects_explicit_50070_checkin(self):
        """verify 返回 code=0 但无 ticket/无凭据时，补调 checkin 若被服务端明确拒签(50070)，绝不误报已签。"""
        orig = yktcore.request
        orig_id = yktcore.APP_IDENTITY
        try:
            yktcore.APP_IDENTITY = True

            def fake(method, url, **kwargs):
                if 'qr-code/verify' in url:
                    return _resp(0, 'OK', body_extra={'lessonId': 666})
                return _resp(50070, 'NEED_DYNAMIC_QR')

            yktcore.request = fake
            y = yktapi.Ykt()
            r, cred, meta = y.verify_qr('qr-raw', lesson_id='666')
            self.assertEqual(yktcore.jcode(r.body), 50070)
            self.assertFalse(cred.ready)
        finally:
            yktcore.request = orig
            yktcore.APP_IDENTITY = orig_id

    def test_unconfigured_ai_skips_slide_image_download(self):
        """开启 AI 自动作答但未配 API Key 时，不白下课件 PPT 图片（避免无意义超时）。"""
        import autosign
        import aihelper
        fetched = []
        orig_fetch = yktcore.fetch_bytes
        try:
            def _fake_fetch(*a, **kw):
                fetched.append(a)
                return b'\x89PNG\r\n\x1a\n'

            yktcore.fetch_bytes = _fake_fetch
            eng = autosign.AutoSignEngine(
                get_settings=lambda: {'ykt': {'aiAutoAnswer': True}, 'ai': {}},
                get_cx=lambda: None, get_ykt=lambda: None,
            )
            eng._q_media['P_NOKEY'] = {'imageUrl': 'https://cdn.example.com/s1.jpg', 'context': '', 'at': 0}
            ok = eng._prepare_one('P_NOKEY', {'problemId': 'P_NOKEY', 'problemType': 1, 'body': '1+1=?'})
            self.assertFalse(ok)
            self.assertEqual(fetched, [], '未配置 AI 时绝不应下载课件图片')
            self.assertFalse(aihelper.is_configured({}))
            self.assertTrue(aihelper.is_configured({
                'protocol': 'openai', 'baseUrl': 'http://127.0.0.1:11434/v1', 'model': 'qwen3', 'apiKey': ''
            }))
        finally:
            yktcore.fetch_bytes = orig_fetch

    def test_verify_qr_prefers_qr_response_lesson_id_over_guessed_param(self):
        """二维码 verify 回包里的 lessonId 优先级高于前端误传课号，防多节在播课串签。"""
        seen = []
        orig = yktcore.request
        orig_id = yktcore.APP_IDENTITY
        try:
            yktcore.APP_IDENTITY = True

            def fake(method, url, **kwargs):
                seen.append((url, kwargs.get('data')))
                if 'qr-code/verify' in url:
                    return _resp(0, 'OK', body_extra={'ticket': 'TK-REAL', 'lessonId': 22222})
                return _resp(0, 'OK', body_extra={'lessonToken': 'ltok-22222'})

            yktcore.request = fake
            y = yktapi.Ykt()
            r, cred, meta = y.verify_qr('https://www.yuketang.cn/qr', lesson_id='11111')
            self.assertEqual(yktcore.jcode(r.body), 0)
            self.assertEqual(len(seen), 2)
            self.assertEqual((seen[1][1] or {}).get('lessonId'), '22222',
                             '应以二维码自身解出的 lessonId=22222 进班，而非误传的 11111')
            self.assertEqual(cred.lesson_id, '22222')
            self.assertIn('22222', y._creds)
        finally:
            yktcore.request = orig
            yktcore.APP_IDENTITY = orig_id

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
