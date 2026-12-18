"""雨课堂答题双通道（时限内 /answer 与补交 /retry）的离线验证。

之前 tests/ 里只有 replay.py 冒烟跑过 submit_auto「有结论」，从未断言过：
  - 请求真的打到 /api/v3/lesson/problem/answer；
  - 被拒后真的改打到 /api/v3/lesson/problem/retry；
  - 哪些 code 值得改道、哪些不值得；
  - payload 形态（单条 answer 是裸对象，retry 是 {problems:[...]} 包一层）；
  - lessonId / Authorization / retry_times 有没有带上。

这里用 mock core.request 拦截全部请求，逐条断言请求本身，不联网。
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

# 配置目录必须隔离：Ykt() 会往 CONFIG_DIR 写课程名/课程缓存
_cfg = Path(tempfile.mkdtemp(prefix='hfutone-submit-cfg-'))
os.environ['YKT_CONFIG_DIR'] = str(_cfg)

import yktapi          # noqa: E402
import yktcore         # noqa: E402


class _Recorder:
    """替换 core.request，记录每次调用并按预设返回。"""

    def __init__(self, replies=None):
        self.calls: list[dict] = []
        self.replies = list(replies or [])
        self.orig = yktcore.request

    def __enter__(self):
        def fake(method, url, **kw):
            self.calls.append({'method': method, 'url': url, **kw})
            if self.replies:
                return self.replies.pop(0)
            return yktcore.Resp(200, '{"code":0,"msg":"ok","data":{}}', '', 0, 0)
        yktcore.request = fake
        # yktapi 里是 `import yktcore as core`，改的是同一个模块对象，自动生效
        return self

    def __exit__(self, *exc):
        yktcore.request = self.orig
        return False

    def paths(self) -> list[str]:
        out = []
        for c in self.calls:
            u = str(c['url'])
            i = u.find('/api/')
            out.append(u[i:] if i >= 0 else u)
        return out


def _resp(code: int, msg: str = '', status: int = 200, body: str | None = None):
    raw = body if body is not None else json.dumps(
        {'code': code, 'msg': msg, 'data': {}}, ensure_ascii=False)
    return yktcore.Resp(status, raw, '', 0, 0)


class SubmitChannelTest(unittest.TestCase):

    def setUp(self):
        self.y = yktapi.Ykt()
        self.y.set_cookie('sessionid=test; csrftoken=test')

    # ---------------------------------------------------------------- 正常路

    def test_answer_channel_success_payload(self):
        """成功时只打一次 /answer；body 形态严格照 2026-12-10 官方 HAR 抓包。

        抓到的真实请求（200 OK）：
            {"problemId":"1837484420387864488","problemType":2,
             "dt":1796883795670,"result":["B"]}
        只有这 4 个字段，**没有 lessonId**；dt 是 13 位毫秒。
        """
        with _Recorder([_resp(0, 'OK')]) as rec:
            err, code = self.y.submit('P1', 2, ['B'], 1796883795670,
                                      bearer='B123', lesson_id='L9')
        self.assertIsNone(err)
        self.assertEqual(code, 0)
        self.assertEqual(rec.paths(), ['/api/v3/lesson/problem/answer'])
        call = rec.calls[0]
        self.assertEqual(call['method'], 'POST')
        payload = call['data']
        self.assertIsInstance(payload, dict, 'answer 通道必须是裸对象，不能包一层')
        self.assertEqual(set(payload.keys()),
                         {'problemId', 'problemType', 'dt', 'result'},
                         'body 只该有这 4 个字段（HAR 实测）')
        self.assertNotIn('lessonId', payload,
                         'body 里不该带 lessonId，课堂靠 Referer 定位')
        self.assertEqual(payload['problemId'], 'P1')
        self.assertEqual(payload['problemType'], 2)
        self.assertEqual(payload['result'], ['B'])
        self.assertEqual(payload['dt'], 1796883795670, 'dt 必须是毫秒原值')
        self.assertEqual(call['extra_headers']['Authorization'], 'Bearer B123')
        self.assertEqual(call['extra_headers']['X-Client'], 'h5',
                         '必须带 X-Client: h5（HAR 实测）')
        self.assertIn('/lesson/fullscreen/v3/L9', call['referer'])

    def test_already_answered_maps_to_50028(self):
        """服务端说已作答 → 视为成功（err=None, code=50028），不改道。"""
        with _Recorder([_resp(50028, '该题目已在其他客户端作答')]) as rec:
            err, code = self.y.submit('P1', 1, 'A', 1795000000, lesson_id='L9')
        self.assertIsNone(err)
        self.assertEqual(code, 50028)
        self.assertEqual(len(rec.calls), 1, '已作答不该再走补交通道')

    def test_already_answered_by_text_without_code(self):
        """网关不给业务 code、只在文案里写「已提交」时也要认出来。"""
        with _Recorder([_resp(0, '', body='{"msg":"该题目已提交"}')]):
            err, code = self.y.submit('P1', 1, 'A', 1795000000)
        self.assertIsNone(err)
        self.assertEqual(code, 50028)

    # ------------------------------------------- 单通道：失败不改道，只发一次

    def test_timeout_error_submits_once(self):
        """超时类错误也只发一次 /answer，不再改走任何补交通道。

        实测：服务端在老师结束作答前一直收 /answer，没有独立的补交接口。
        失败的重试交给上层（自动作答退避 / 用户再点）。
        """
        with _Recorder([_resp(50026, '已超过作答时限')]) as rec:
            out = self.y.submit_auto('P1', 2, ['A', 'B'], 1796883795670,
                                     bearer='B1', lesson_id='L9')
        self.assertFalse(out['ok'])
        self.assertEqual(rec.paths(), ['/api/v3/lesson/problem/answer'],
                         '只该发一次 /answer，不能改道 /retry')
        self.assertIn('50026', out['error'])

    def test_http_400_submits_once(self):
        with _Recorder([_resp(0, '', status=400, body='Bad Request')]) as rec:
            out = self.y.submit_auto('P1', 1, 'A', 1795000000)
        self.assertFalse(out['ok'])
        self.assertEqual(len(rec.calls), 1)
        self.assertIn('400', out['error'])

    def test_http_500_submits_once(self):
        with _Recorder([_resp(0, '', status=500, body='<html>gateway</html>')]) as rec:
            out = self.y.submit_auto('P1', 1, 'A', 1795000000)
        self.assertFalse(out['ok'])
        self.assertEqual(len(rec.calls), 1)

    def test_no_retry_path_exists(self):
        """submit 不接受 retry 参数——补交接口已彻底删除。"""
        import inspect
        sig = inspect.signature(self.y.submit)
        self.assertNotIn('retry', sig.parameters,
                         'submit 不该再有 retry 参数')

    # ---------------------------------------------------------------- 不改道

    def test_business_error_does_not_retry(self):
        """非超时类业务错（如参数错）不该白跑补交通道。"""
        with _Recorder([_resp(40001, '题目不存在')]) as rec:
            out = self.y.submit_auto('P1', 1, 'A', 1795000000)
        self.assertFalse(out['ok'])
        self.assertFalse(out['retried'])
        self.assertEqual(len(rec.calls), 1, '不该改道')
        self.assertIn('40001', out['error'])

    def test_empty_problem_id_short_circuits(self):
        """空 problemId 直接拒绝，一个请求都不发。"""
        with _Recorder() as rec:
            err, code = self.y.submit('', 1, 'A', 1795000000)
        self.assertEqual(code, -1)
        self.assertIn('不能为空', err)
        self.assertEqual(rec.calls, [])

    def test_no_lesson_id_uses_server_root_referer(self):
        """没有 lessonId 时 referer 退回站点根，且 payload 不带 lessonId 键。"""
        with _Recorder([_resp(0, 'ok')]) as rec:
            self.y.submit('P1', 1, 'A', 1795000000)
        call = rec.calls[0]
        self.assertNotIn('lessonId', call['data'])
        self.assertEqual(call['referer'], yktapi.SERVER + '/')

    def test_no_bearer_omits_authorization(self):
        with _Recorder([_resp(0, 'ok')]) as rec:
            self.y.submit('P1', 1, 'A', 1795000000)
        self.assertNotIn('Authorization', rec.calls[0]['extra_headers'])


class NormalizeResultTest(unittest.TestCase):
    """提交前的结果归一化——形态错了服务端一律拒。"""
    def test_single_choice_uppercase(self):
        # 单选也是 JSON 数组（2026-12-10 实测：字符串会 500）
        self.assertEqual(yktapi.normalize_result(1, ' a '), ['A'])

    def test_judge_uppercase(self):
        self.assertEqual(yktapi.normalize_result(4, 'b'), ['B'])

    def test_multi_choice_sorted_deduped(self):
        self.assertEqual(yktapi.normalize_result(2, 'B,a,b'), ['A', 'B'])

    def test_multi_choice_cn_separators(self):
        self.assertEqual(yktapi.normalize_result(2, 'A，B、C'), ['A', 'B', 'C'])

    def test_fill_blank_always_list(self):
        self.assertEqual(yktapi.normalize_result(3, '甲'), ['甲'])
        self.assertEqual(yktapi.normalize_result(3, '甲, 乙'), ['甲', '乙'])

    def test_subjective_object_shape(self):
        out = yktapi.normalize_result(5, '作答')
        self.assertEqual(out['content'], '作答')
        self.assertIsInstance(out['pics'], list)
        self.assertIsInstance(out['videos'], list)


class DtUnitTest(unittest.TestCase):
    """dt 必须是毫秒 —— 这是 2026-12-10 HTTP 400 的直接原因。

    官方 HAR 实测：POST /api/v3/lesson/problem/answer 返回 200 的请求体里
        "dt": 1796883795670     （13 位毫秒，= 提交那一刻）
    以前 norm_dt 把毫秒 //1000 折成秒（10 位），服务端格式校验不过 → 400。
    """

    CAPTURED_DT = 1796883795670      # 抓包原值，13 位

    def test_milliseconds_kept_as_is(self):
        self.assertEqual(yktapi.norm_dt(self.CAPTURED_DT, 0), self.CAPTURED_DT,
                         '毫秒原值必须原样保留，不能再 //1000')

    def test_captured_dt_is_13_digits(self):
        self.assertEqual(len(str(self.CAPTURED_DT)), 13)

    def test_seconds_promoted_to_ms(self):
        sec = 1796883795
        self.assertEqual(yktapi.norm_dt(sec, 0), sec * 1000,
                         '秒级时间戳要补成毫秒')

    def test_zero_uses_fallback(self):
        self.assertEqual(yktapi.norm_dt(0, 1796883795), 1796883795000)

    def test_both_zero_returns_zero(self):
        self.assertEqual(yktapi.norm_dt(0, 0), 0)

    def test_now_dt_ms_is_13_digits(self):
        v = yktapi.now_dt_ms()
        self.assertEqual(len(str(v)), 13, 'now_dt_ms 必须是 13 位毫秒')
        self.assertLess(abs(v - int(time.time() * 1000)), 2000)


class CapturedHarContractTest(unittest.TestCase):
    """直接拿抓包原文当契约：我们组出来的 body 必须与它同形。"""

    def setUp(self):
        self.y = yktapi.Ykt()
        self.y.set_cookie('sessionid=test; csrftoken=test')

    # 官方网页版 2026-12-10 真实请求体（HAR 原文，已脱敏，仅 problemId 打码）
    CAPTURED_BODY = {
        'problemId': '1837484420387864488',
        'problemType': 2,
        'dt': 1796883795670,
        'result': ['B'],
    }

    def test_our_body_matches_captured_shape(self):
        with _Recorder([_resp(0, 'OK')]) as rec:
            self.y.submit(
                self.CAPTURED_BODY['problemId'],
                self.CAPTURED_BODY['problemType'],
                self.CAPTURED_BODY['result'],
                self.CAPTURED_BODY['dt'],
                bearer='B', lesson_id='L1')
        ours = rec.calls[0]['data']
        self.assertEqual(set(ours.keys()), set(self.CAPTURED_BODY.keys()),
                         f'字段集必须与抓包一致：{sorted(self.CAPTURED_BODY)}')
        for k, v in self.CAPTURED_BODY.items():
            self.assertEqual(ours[k], v, f'字段 {k} 的值必须一致')

    def test_captured_headers_present(self):
        """抓包里这几个头是关键，我们必须都带。"""
        with _Recorder([_resp(0, 'OK')]) as rec:
            self.y.submit('P1', 1, 'A', 1796883795670,
                          bearer='B', lesson_id='L1')
        hdr = rec.calls[0]['extra_headers']
        self.assertEqual(hdr.get('X-Client'), 'h5')
        self.assertEqual(hdr.get('Origin'), yktapi.SERVER)
        self.assertTrue(hdr.get('Authorization', '').startswith('Bearer '))


class XClientIdentityTest(unittest.TestCase):
    """X-Client 必须与身份配套，且不能和 APP_HEADERS 撞出两个同名头。

    core.request 在 APP_IDENTITY 打开时会合并 APP_HEADERS（里面有
    'x-client': 'app'）。Python dict 大小写敏感，若 submit 再塞 'X-Client'
    就会同时发出 `x-client: app` 和 `X-Client: h5` 两个头，服务端取哪个
    不确定 —— 这是必须在源头堵掉的坑。
    """

    def setUp(self):
        self.y = yktapi.Ykt()
        self.y.set_cookie('sessionid=test; csrftoken=test')
        self._orig = yktcore.APP_IDENTITY

    def tearDown(self):
        yktcore.APP_IDENTITY = self._orig

    def test_web_identity_sends_h5(self):
        yktcore.APP_IDENTITY = False
        with _Recorder([_resp(0, 'OK')]) as rec:
            self.y.submit('P1', 1, 'A', 1796883795670, bearer='B', lesson_id='L1')
        self.assertEqual(rec.calls[0]['extra_headers'].get('X-Client'), 'h5')

    def test_app_identity_does_not_duplicate_xclient(self):
        yktcore.APP_IDENTITY = True
        with _Recorder([_resp(0, 'OK')]) as rec:
            self.y.submit('P1', 1, 'A', 1796883795670, bearer='B', lesson_id='L1')
        hdr = rec.calls[0]['extra_headers']
        # 大小写都不该出现——交给 core 合并 APP_HEADERS 的 app 那个
        self.assertNotIn('X-Client', hdr,
                         'App 身份下不该再塞 X-Client，否则与 APP_HEADERS 撞车')
        self.assertNotIn('x-client', hdr)


if __name__ == '__main__':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass
    ok = True
    try:
        # exit=False 只跑不退出；必须自己看 wasSuccessful()，
        # 否则断言失败也返回 0，tools/check_all.py 会当成 PASS（CI 假绿）。
        res = unittest.main(verbosity=2, exit=False)
        ok = bool(res.result.wasSuccessful())
    finally:
        shutil.rmtree(_cfg, ignore_errors=True)
    sys.exit(0 if ok else 1)
