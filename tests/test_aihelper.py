"""离线测试 src/aihelper.py：多协议（OpenAI / Anthropic / Gemini / Responses）解析与连通性验证。"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

import aihelper  # noqa: E402


class AIHelperTest(unittest.TestCase):
    def test_extract_single_choice(self):
        ans, reason, _est = aihelper.extract_answer_and_reason(
            '推荐答案：C 事业型机会\n解析：为了国富民强而创业属于事业型机会。'
        )
        self.assertEqual(ans, 'C')
        self.assertIn('事业型机会', reason)

    def test_extract_multi_choice(self):
        ans, reason, _est = aihelper.extract_answer_and_reason(
            '推荐答案：A、B、D\n解析：三者均符合题意。'
        )
        self.assertEqual(ans, 'A,B,D')
        self.assertEqual(reason, '三者均符合题意。')

    def test_endpoints_and_headers(self):
        self.assertEqual(
            aihelper._endpoint('https://api.deepseek.com/v1', 'openai'),
            'https://api.deepseek.com/v1/chat/completions',
        )
        self.assertEqual(
            aihelper._endpoint('https://api.anthropic.com/v1', 'anthropic'),
            'https://api.anthropic.com/v1/messages',
        )
        self.assertEqual(
            aihelper._endpoint('https://generativelanguage.googleapis.com/v1beta', 'gemini', 'gemini-2.5-flash'),
            'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent',
        )
        self.assertEqual(
            aihelper._endpoint('https://api.openai.com/v1', 'openai-responses'),
            'https://api.openai.com/v1/responses',
        )
        h_ant = aihelper._auth_headers('sk-ant-1', 'anthropic')
        self.assertEqual(h_ant['x-api-key'], 'sk-ant-1')
        self.assertEqual(h_ant['anthropic-version'], '2023-06-01')
        h_gem = aihelper._auth_headers('AIza-1', 'gemini')
        self.assertEqual(h_gem['x-goog-api-key'], 'AIza-1')
        h_oai = aihelper._auth_headers('sk-1', 'openai')
        self.assertEqual(h_oai['Authorization'], 'Bearer sk-1')

    def test_explain_openai_with_vision(self):
        captured = {}

        def fake_post(url, key, payload, timeout=30, protocol='openai'):
            captured['url'] = url
            captured['key'] = key
            captured['payload'] = payload
            captured['protocol'] = protocol
            return 200, {
                'choices': [{
                    'message': {'content': '推荐答案：C\n解析：为国家发展富国强民属于事业型机会。'}
                }]
            }, ''

        res = aihelper.explain_question(
            {'protocol': 'openai', 'baseUrl': 'https://api.deepseek.com/v1', 'model': 'deepseek-chat', 'apiKey': 'sk-test'},
            type_name='单选',
            body='为了国富民强而创业属于以下哪一种创业机会？',
            options=[{'key': 'A', 'value': '职业型机会'}, {'key': 'C', 'value': '事业型机会'}],
            image_bytes=b'\xff\xd8\xff',
            post_fn=fake_post,
        )
        self.assertTrue(res['ok'])
        self.assertEqual(res['suggested'], 'C')
        self.assertEqual(captured['url'], 'https://api.deepseek.com/v1/chat/completions')
        self.assertIsInstance(captured['payload']['messages'][1]['content'], list)

    def test_explain_anthropic_with_vision(self):
        captured = {}

        def fake_post(url, key, payload, timeout=30, protocol='anthropic'):
            captured['url'] = url
            captured['payload'] = payload
            captured['protocol'] = protocol
            return 200, {
                'content': [{'type': 'text', 'text': '推荐答案：A\n解析：疑人不用，用人不疑。'}]
            }, ''

        res = aihelper.explain_question(
            {'protocol': 'anthropic', 'baseUrl': 'https://api.anthropic.com/v1', 'model': 'claude-3-5-haiku-latest', 'apiKey': 'sk-ant'},
            type_name='判断',
            body='测试题干',
            image_bytes=b'\x89PNG',
            image_mime='image/png',
            post_fn=fake_post,
        )
        self.assertTrue(res['ok'])
        self.assertEqual(res['suggested'], 'A')
        self.assertEqual(captured['url'], 'https://api.anthropic.com/v1/messages')
        self.assertEqual(captured['payload']['messages'][0]['content'][0]['type'], 'image')
        self.assertIn('system', captured['payload'])

    def test_explain_gemini_with_vision(self):
        captured = {}

        def fake_post(url, key, payload, timeout=30, protocol='gemini'):
            captured['url'] = url
            captured['payload'] = payload
            return 200, {
                'candidates': [{
                    'content': {'parts': [{'text': '推荐答案：B\n解析：Gemini 解析结果。'}]}
                }]
            }, ''

        res = aihelper.explain_question(
            {'protocol': 'gemini', 'baseUrl': 'https://generativelanguage.googleapis.com/v1beta', 'model': 'gemini-2.5-flash', 'apiKey': 'AIza-test'},
            type_name='单选',
            body='测试题干',
            image_bytes=b'\xff\xd8',
            post_fn=fake_post,
        )
        self.assertTrue(res['ok'])
        self.assertEqual(res['suggested'], 'B')
        self.assertIn('/models/gemini-2.5-flash:generateContent', captured['url'])
        self.assertIn('inlineData', captured['payload']['contents'][0]['parts'][1])

    def test_explain_openai_responses(self):
        captured = {}

        def fake_post(url, key, payload, timeout=30, protocol='openai-responses'):
            captured['url'] = url
            captured['payload'] = payload
            return 200, {
                'output_text': '推荐答案：D\n解析：Responses 接口返回。'
            }, ''

        res = aihelper.explain_question(
            {'protocol': 'openai-responses', 'baseUrl': 'https://api.openai.com/v1', 'model': 'gpt-4o-mini', 'apiKey': 'sk-test'},
            type_name='单选',
            body='测试题干',
            post_fn=fake_post,
        )
        self.assertTrue(res['ok'])
        self.assertEqual(res['suggested'], 'D')
        self.assertEqual(captured['url'], 'https://api.openai.com/v1/responses')
        self.assertIn('instructions', captured['payload'])

    def test_connection_requires_key(self):
        res = aihelper.test_connection({'baseUrl': 'https://api.deepseek.com/v1', 'model': 'deepseek-chat', 'apiKey': ''})
        self.assertFalse(res['ok'])
        self.assertIn('API Key', res['error'])

    def test_connection_multi_protocol(self):
        def fake_post(url, key, payload, timeout=15, protocol='openai'):
            if protocol == 'anthropic':
                return 200, {'content': [{'type': 'text', 'text': '正常'}]}, ''
            if protocol == 'gemini':
                return 200, {'candidates': [{'content': {'parts': [{'text': '正常'}]}}]}, ''
            if protocol == 'openai-responses':
                return 200, {'output_text': '正常'}, ''
            return 200, {'choices': [{'message': {'content': '正常'}}]}, ''

        for proto, base, model in (
            ('openai', 'https://api.openai.com/v1', 'gpt-4o-mini'),
            ('anthropic', 'https://api.anthropic.com/v1', 'claude-3-5-haiku-latest'),
            ('gemini', 'https://generativelanguage.googleapis.com/v1beta', 'gemini-2.5-flash'),
            ('openai-responses', 'https://api.openai.com/v1', 'gpt-4o-mini'),
        ):
            r = aihelper.test_connection({'protocol': proto, 'baseUrl': base, 'model': model, 'apiKey': 'k'}, post_fn=fake_post)
            self.assertTrue(r['ok'], proto)
            self.assertEqual(r['reply'], '正常')
            self.assertIs(r['vision'], True, proto)

    def test_connection_vision_probe_states(self):
        # 校验内置探测图是合法 >=32x32 PNG
        png = aihelper._VISION_PROBE_PNG
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        w = int.from_bytes(png[16:20], 'big')
        h = int.from_bytes(png[20:24], 'big')
        self.assertGreaterEqual(w, 32)
        self.assertGreaterEqual(h, 32)

        cfg = {'protocol': 'openai', 'baseUrl': 'https://api.example.com/v1', 'model': 'deepseek-chat', 'apiKey': 'k'}

        # 1) 文本 200、看图 400 -> ok=True 且 vision=False
        def _text_only_post(url, key, payload, timeout=15, protocol='openai'):
            msgs = payload.get('messages') or []
            if msgs and isinstance(msgs[-1].get('content'), list):
                return 400, {}, 'image_url is not supported by this model'
            return 200, {'choices': [{'message': {'content': '正常'}}]}, ''

        r_no_vis = aihelper.test_connection(cfg, post_fn=_text_only_post)
        self.assertTrue(r_no_vis['ok'])
        self.assertIs(r_no_vis['vision'], False)
        self.assertIn('不支持看图', r_no_vis['visionNote'])

        # 2) 文本 200、看图限流 429 -> ok=True 且 vision=None（不误报不支持）
        def _rate_limit_vis(url, key, payload, timeout=15, protocol='openai'):
            msgs = payload.get('messages') or []
            if msgs and isinstance(msgs[-1].get('content'), list):
                return 429, {}, 'Too Many Requests'
            return 200, {'choices': [{'message': {'content': '正常'}}]}, ''

        r_unk = aihelper.test_connection(cfg, post_fn=_rate_limit_vis)
        self.assertTrue(r_unk['ok'])
        self.assertIsNone(r_unk['vision'])

    def test_clean_math_latex_and_quiz_answers(self):
        # 常见 LaTeX 数学符号/分式/根号/上下标全部自动转自然纯文本
        self.assertEqual(aihelper.clean_math_latex(r'$\Phi(1)$'), 'Φ(1)')
        self.assertEqual(aihelper.clean_math_latex(r'\(\Phi(1)\)'), 'Φ(1)')
        self.assertEqual(
            aihelper.clean_math_latex(r'P\{X \le 13\} \approx \Phi\left(\frac{13-10}{3}\right) = \Phi(1)'),
            'P{X ≤ 13} ≈ Φ((13-10)/3) = Φ(1)',
        )
        self.assertEqual(aihelper.clean_math_latex(r'\frac{1}{2} \pm \sqrt{2} + \mu - \sigma^{2}'), '1/2 ± √2 + μ - σ^2')
        self.assertEqual(aihelper.clean_math_latex(r'x \in [-\infty, +\infty), \alpha \ne \beta'), 'x ∈ [-∞, +∞), α ≠ β')
        # 普通文本、代码变量 $a+$b 与多处货币价格不受影响
        self.assertEqual(aihelper.clean_math_latex('价格 $100 元，正常中文。'), '价格 $100 元，正常中文。')
        self.assertEqual(aihelper.clean_math_latex('费用 $100元 和 $200元'), '费用 $100元 和 $200元')
        self.assertEqual(aihelper.clean_math_latex('$a+$b'), '$a+$b')
        # 顶层加减括号保护：\frac{(a)+(b)}{c} -> ((a)+(b))/c
        self.assertEqual(aihelper.clean_math_latex(r'\frac{(a)+(b)}{c}'), '((a)+(b))/c')
        # 概率统计常用 \bar / \hat / \binom
        self.assertEqual(aihelper.clean_math_latex(r'$\bar{X} + \hat{\theta} + \binom{n}{k}$'), 'X\u0304 + θ\u0302 + C(n,k)')

        cfg = {'protocol': 'openai', 'baseUrl': 'https://api.example.com/v1', 'model': 'm', 'apiKey': 'k'}
        r_s = aihelper.answer_subjective(
            cfg, question='设 X~B(100,0.1)',
            post_fn=lambda u, k, p, timeout=45, protocol='openai': (
                200, {'choices': [{'message': {'content': r'$\Phi(1)$'}}]}, ''
            ),
        )
        self.assertTrue(r_s['ok'])
        self.assertEqual(r_s['answer'], 'Φ(1)')

        # 覆盖 JSON 中未双转义的 \Phi / \frac / \tan / \tanh / \vec / \bmod / \top / \not= / \triangle / \boxed / \nleq
        r_b = aihelper.answer_fill_blanks(
            cfg, question='八空', blank_count=8,
            post_fn=lambda u, k, p, timeout=45, protocol='openai': (
                200, {'choices': [{'message': {'content': r'["$\Phi(1)$", "\frac{1}{2}", "\tan(1)", "\top", "\not=", "\triangle ABC", "\boxed{2}", "\nleq"]'}}]}, ''
            ),
        )
        self.assertTrue(r_b['ok'])
        self.assertEqual(r_b['blanks'], ['Φ(1)', '1/2', 'tan(1)', '⊤', '≠', '△ ABC', '2', '≰'])

        # 带图 400 非视觉报错（如模型名无效）不得误报 vision_unsupported
        r_bad_model = aihelper.answer_subjective(
            cfg, question='测试', image_bytes=b'\x89PNG\r\n\x1a\n', image_mime='image/png',
            post_fn=lambda u, k, p, timeout=45, protocol='openai': (400, {}, 'invalid model name: foo'),
        )
        self.assertFalse(r_bad_model['ok'])
        self.assertEqual(r_bad_model['kind'], 'bad_request')

        # 数值 0 不能被真值判断吞掉
        r_zero = aihelper.answer_fill_blanks(
            cfg, question='0+0=___', blank_count=1,
            post_fn=lambda u, k, p, timeout=45, protocol='openai': (
                200, {'choices': [{'message': {'content': '[0]'}}]}, ''
            ),
        )
        self.assertTrue(r_zero['ok'])
        self.assertEqual(r_zero['blanks'], ['0'])

    def test_cache_shared(self):
        import aicache
        aicache.configure(None)
        calls = {'n': 0}

        def fake_post(url, key, payload, timeout=30, protocol='openai'):
            calls['n'] += 1
            return 200, {
                'choices': [{'message': {'content': '推荐答案：B\n解析：缓存测试'}}]
            }, ''

        cfg = {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'm', 'apiKey': 'k'}
        opts = [{'key': 'A', 'value': '甲'}, {'key': 'B', 'value': '乙'}]
        r1 = aihelper.explain_question(cfg, body='q', options=opts,
                                       problem_id='P_CACHE', post_fn=fake_post)
        r2 = aihelper.explain_question(cfg, body='q', options=opts,
                                       problem_id='P_CACHE', post_fn=fake_post)
        self.assertTrue(r1.get('ok'))
        self.assertTrue(r2.get('cached'))
        self.assertEqual(calls['n'], 1)
        self.assertEqual(r2.get('suggested'), 'B')

    def test_list_models_multi_protocol(self):
        def fake_get(url, key, timeout=20, protocol='openai'):
            if protocol == 'gemini':
                return 200, {
                    'models': [
                        {'name': 'models/gemini-2.5-flash', 'supportedGenerationMethods': ['generateContent']},
                        {'name': 'models/text-embedding-004', 'supportedGenerationMethods': ['embedContent']},
                    ]
                }, ''
            return 200, {
                'data': [{'id': 'gpt-4o-mini'}, {'id': 'deepseek-chat'}]
            }, ''

        r1 = aihelper.list_models({'protocol': 'openai', 'baseUrl': 'https://api.deepseek.com/v1/chat/completions', 'apiKey': 'k'}, get_fn=fake_get)
        self.assertTrue(r1['ok'])
        self.assertEqual(r1['models'], ['deepseek-chat', 'gpt-4o-mini'])

        r2 = aihelper.list_models({'protocol': 'gemini', 'baseUrl': 'https://generativelanguage.googleapis.com/v1beta', 'apiKey': 'k'}, get_fn=fake_get)
        self.assertTrue(r2['ok'])
        self.assertEqual(r2['models'], ['gemini-2.5-flash'])


# ------------------------------------------------------------ 错误兜底
    def test_error_classification(self):
        cases = [
            (401, 'HTTP 401', 'auth'),
            (403, '', 'auth'),
            (429, '', 'rate_limit'),
            (404, '', 'not_found'),
            (500, '', 'server'),
            (0, 'timed out', 'timeout'),
            (0, 'Connection refused', 'network'),
            (400, 'image is not supported by this model', 'vision_unsupported'),
            (400, 'context length exceeded', 'context_length'),
            (400, 'bad param', 'bad_request'),
        ]
        for code, msg, want in cases:
            self.assertEqual(aihelper.classify_error(code, msg), want, (code, msg))

    def test_error_result_structure(self):
        r = aihelper.error_result('auth', 'Key 错')
        self.assertFalse(r['ok'])
        self.assertEqual(r['kind'], 'auth')
        self.assertFalse(r['retryable'])
        self.assertIn('Key', r['hint'])
        r2 = aihelper.error_result('rate_limit', '限流')
        self.assertTrue(r2['retryable'])

    def test_extract_loose_format(self):
        self.assertEqual(aihelper.extract_answer_and_reason('B')[0], 'B')
        self.assertEqual(aihelper.extract_answer_and_reason('答案：错误')[0], '错误')
        ans, reason, _est = aihelper.extract_answer_and_reason('答案：A、C\n其余解释文字')
        self.assertEqual(ans, 'A,C')
        self.assertIn('其余解释', reason)
        ans2, msg2, _est2 = aihelper.extract_answer_and_reason('抱歉我无法确定')
        self.assertEqual(ans2, '')
        self.assertIn('抱歉', msg2)

    def test_explain_error_kind(self):
        def fake_post(url, key, payload, timeout=30, protocol='openai'):
            return 401, {}, 'HTTP 401：invalid api key'

        res = aihelper.explain_question(
            {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'm', 'apiKey': 'k'},
            body='q', post_fn=fake_post)
        self.assertFalse(res['ok'])
        self.assertEqual(res['kind'], 'auth')

    def test_retry_on_429(self):
        calls = {'n': 0}

        def fake_post(url, key, payload, timeout=30, protocol='openai'):
            calls['n'] += 1
            if calls['n'] == 1:
                return 429, {}, 'HTTP 429'
            return 200, {'choices': [{'message': {'content': '推荐答案：A\n解析：ok'}}]}, ''

        res = aihelper.explain_question(
            {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'm', 'apiKey': 'k'},
            body='q', post_fn=fake_post)
        self.assertTrue(res['ok'])
        self.assertEqual(calls['n'], 2)

    def test_context_length_retry(self):
        calls = {'n': 0, 'payloads': []}

        def fake_post(url, key, payload, timeout=30, protocol='openai'):
            calls['n'] += 1
            calls['payloads'].append(payload)
            if calls['n'] == 1:
                return 400, {}, 'HTTP 400：context length exceeded'
            return 200, {'choices': [{'message': {'content': '推荐答案：B\n解析：截断后成功'}}]}, ''

        res = aihelper.explain_question(
            {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'm', 'apiKey': 'k'},
            type_name='单选', body='长题干' * 500,
            options=[{'key': 'A', 'value': 'x' * 500}],
            context_text='上下文' * 300, post_fn=fake_post)
        self.assertTrue(res['ok'])
        self.assertEqual(calls['n'], 2)
        second = calls['payloads'][1]['messages'][1]['content']
        self.assertNotIn('相邻课件上下文', second)

    # ------------------------------------------------------------ 流式
    def test_stream_payload_and_endpoint(self):
        p = aihelper._build_payload('openai', model='m', system_prompt='s',
                                    prompt_text='q', stream=True)
        self.assertTrue(p['stream'])
        self.assertTrue(aihelper._build_payload('anthropic', model='m', system_prompt='s',
                                               prompt_text='q', stream=True)['stream'])
        self.assertTrue(aihelper._build_payload('openai-responses', model='m', system_prompt='s',
                                               prompt_text='q', stream=True)['stream'])
        u = aihelper._endpoint('https://generativelanguage.googleapis.com/v1beta',
                               'gemini', 'gemini-2.5-flash', stream=True)
        self.assertIn(':streamGenerateContent', u)

    def test_stream_delta_parsing(self):
        self.assertEqual(aihelper._delta_from_event(
            'openai', json.dumps({'choices': [{'delta': {'content': '甲'}}]})), '甲')
        self.assertEqual(aihelper._delta_from_event(
            'anthropic', json.dumps({'type': 'content_block_delta', 'delta': {'text': '乙'}})), '乙')
        self.assertEqual(aihelper._delta_from_event(
            'gemini', json.dumps({'candidates': [{'content': {'parts': [{'text': '丙'}]}}]})), '丙')
        self.assertEqual(aihelper._delta_from_event(
            'openai-responses', json.dumps({'type': 'response.output_text.delta', 'delta': '丁'})), '丁')
        self.assertEqual(aihelper._delta_from_event('openai', '[DONE]'), '')

    class _FakeStream:
        def __init__(self, lines):
            self._lines = [line.encode('utf-8') + b'\n' for line in lines]
            self._i = 0
            self.closed = False

        def readline(self):
            if self._i >= len(self._lines):
                return b''
            line = self._lines[self._i]
            self._i += 1
            return line

        def close(self):
            self.closed = True

    def test_explain_stream_mock(self):
        def sse(obj):
            return 'data: ' + json.dumps(obj, ensure_ascii=False)

        lines = [
            sse({'choices': [{'delta': {'content': '推荐答案：'}}]}), '',
            sse({'choices': [{'delta': {'content': 'C\n解析：流式解析'}}]}), '',
            'data: [DONE]', '',
        ]
        fake = self._FakeStream(lines)

        def fake_stream(url, key, payload, timeout=90, protocol='openai'):
            self.assertTrue(payload.get('stream'))
            return 200, fake, ''

        got = []
        res = aihelper.explain_question_stream(
            {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'm', 'apiKey': 'k'},
            body='q', emit=got.append, stream_fn=fake_stream)
        self.assertTrue(res['ok'])
        self.assertEqual(res['suggested'], 'C')
        self.assertTrue(fake.closed)

    def test_explain_stream_falls_back(self):
        fake = self._FakeStream([])

        def fake_stream(url, key, payload, timeout=90, protocol='openai'):
            return 200, fake, ''

        def fake_post(url, key, payload, timeout=30, protocol='openai'):
            return 200, {'choices': [{'message': {'content': '推荐答案：D\n解析：回退成功'}}]}, ''

        res = aihelper.explain_question_stream(
            {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'm', 'apiKey': 'k'},
            body='q', stream_fn=fake_stream, post_fn=fake_post)
        self.assertTrue(res['ok'])
        self.assertEqual(res['suggested'], 'D')

    def test_explain_stream_abort_does_not_cache(self):
        import aicache
        aicache.configure(None)
        lines = [
            'data: {"choices":[{"delta":{"content":"推荐答案：A"}}]}',
            '',
            'data: {"choices":[{"delta":{"content":"\\n解析：半句"}}]}',
            '',
        ]
        fake = self._FakeStream(lines)

        def fake_stream(url, key, payload, timeout=90, protocol='openai'):
            return 200, fake, ''

        def broken_emit(_piece):
            raise BrokenPipeError('client disconnected')

        res = aihelper.explain_question_stream(
            {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'm', 'apiKey': 'k'},
            body='q_abort', problem_id='pid_abort_1', emit=broken_emit, stream_fn=fake_stream)
        self.assertFalse(res['ok'])
        self.assertIsNone(aicache.get('pid_abort_1'))

    def test_explain_stream_429_falls_back(self):
        def fake_stream(url, key, payload, timeout=90, protocol='openai'):
            return 429, None, 'HTTP 429: rate limit'

        def fake_post(url, key, payload, timeout=30, protocol='openai'):
            return 200, {'choices': [{'message': {'content': '推荐答案：B\n解析：降级成功'}}]}, ''

        res = aihelper.explain_question_stream(
            {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'm', 'apiKey': 'k'},
            body='q', stream_fn=fake_stream, post_fn=fake_post)
        self.assertTrue(res['ok'])
        self.assertEqual(res['suggested'], 'B')

    def test_vision_bad_request_falls_back_to_text(self):
        calls = []

        def fake_post(url, key, payload, timeout=35, protocol='openai'):
            calls.append(payload)
            if len(calls) == 1:
                return 400, {}, 'HTTP 400：image_url is not supported'
            return 200, {'choices': [{'message': {'content': '推荐答案：A\n解析：按文字题干推导。'}}]}, ''

        res = aihelper.explain_question(
            {'protocol': 'openai', 'baseUrl': 'https://api.deepseek.com/v1', 'model': 'deepseek-chat', 'apiKey': 'k'},
            type_name='单选',
            body='如图所示，求某量',
            image_bytes=b'\xff\xd8\xff',
            use_cache=False,
            post_fn=fake_post,
        )
        self.assertTrue(res['ok'])
        self.assertTrue(res['visionFallback'])
        self.assertEqual(res['suggested'], 'A')
        self.assertIn('不支持识图', res['explanation'])
        self.assertEqual(len(calls), 2)
        self.assertGreaterEqual(calls[0]['max_tokens'], 800)

    def test_explain_stream_force_bypasses_cache(self):
        import aicache
        aicache.configure(None)
        aicache.put('pid_force_1', suggested='A', explanation='旧缓存', model='old-m',
                    h=aicache.body_hash('题干', []))

        lines = [
            'data: {"choices":[{"delta":{"content":"推荐答案：B\\n解析：新结果"}}]}',
            '',
            'data: [DONE]',
            '',
        ]
        fake = self._FakeStream(lines)

        def fake_stream(url, key, payload, timeout=90, protocol='openai'):
            return 200, fake, ''

        res = aihelper.explain_question_stream(
            {'protocol': 'openai', 'baseUrl': 'https://x/v1', 'model': 'new-m', 'apiKey': 'k'},
            body='题干', problem_id='pid_force_1', use_cache=False, stream_fn=fake_stream)
        self.assertTrue(res['ok'])
        self.assertEqual(res['suggested'], 'B')
        self.assertEqual(res['model'], 'new-m')


class ThinkingEffortTest(unittest.TestCase):
    """思考强度必须真正写进请求体（用户要求拒绝无深度思考的快速模式）。"""

    def _payload(self, proto, effort):
        return aihelper._build_payload(
            proto, model='x', system_prompt='', prompt_text='hi',
            reasoning_effort=effort)

    def test_openai_reasoning_effort(self):
        self.assertEqual(self._payload('openai', 'high').get('reasoning_effort'), 'high')

    def test_openai_responses_reasoning(self):
        self.assertEqual(self._payload('openai-responses', 'medium')['reasoning']['effort'], 'medium')

    def test_anthropic_thinking_budget(self):
        p = self._payload('anthropic', 'high')
        self.assertEqual(p['thinking']['type'], 'enabled')
        self.assertEqual(p['thinking']['budget_tokens'], aihelper.EFFORT_BUDGET['high'])
        self.assertGreater(p['max_tokens'], p['thinking']['budget_tokens'])
        self.assertNotIn('temperature', p)

    def test_gemini_thinking_budget(self):
        p = self._payload('gemini', 'low')
        self.assertEqual(p['generationConfig']['thinkingConfig']['thinkingBudget'],
                         aihelper.EFFORT_BUDGET['low'])
        self.assertGreater(p['generationConfig']['maxOutputTokens'],
                           p['generationConfig']['thinkingConfig']['thinkingBudget'])

    def test_openai_reasoning_model_uses_max_completion_tokens(self):
        p = aihelper._build_payload(
            'openai', model='o4-mini', system_prompt='', prompt_text='hi',
            max_tokens=1024, temperature=0.2, reasoning_effort='high')
        self.assertIn('max_completion_tokens', p)
        self.assertNotIn('max_tokens', p)
        self.assertNotIn('temperature', p)
        self.assertGreater(p['max_completion_tokens'], aihelper.EFFORT_BUDGET['high'])

    def test_openai_responses_budget_margin(self):
        p = self._payload('openai-responses', 'high')
        self.assertGreater(p['max_output_tokens'], aihelper.EFFORT_BUDGET['high'])

    def test_gemini_extract_skips_thought_parts(self):
        resp = {
            'candidates': [{
                'content': {
                    'parts': [
                        {'thought': True, 'text': '内部思考过程：排除 A 选 B'},
                        {'text': '推荐答案：B\n解析：正式答案'},
                    ]
                }
            }]
        }
        self.assertEqual(aihelper._extract_reply('gemini', resp), '推荐答案：B\n解析：正式答案')
        delta = aihelper._delta_from_event('gemini', json.dumps(resp))
        self.assertEqual(delta, '推荐答案：B\n解析：正式答案')

    def test_all_presets_support_thinking(self):
        for k, pr in aihelper.PRESETS.items():
            if k == 'custom':
                continue
            self.assertTrue(
                aihelper.model_supports_thinking(pr['model']),
                f'预设 {k} 的模型 {pr["model"]} 必须支持深度思考',
            )

    def test_default_effort_is_high(self):
        self.assertEqual(aihelper.normalize_effort(None), 'high')
        self.assertEqual(aihelper.normalize_effort('bogus'), 'high')

    def test_model_support_check(self):
        self.assertTrue(aihelper.model_supports_thinking('deepseek-reasoner'))
        self.assertTrue(aihelper.model_supports_thinking('o3-mini'))
        self.assertFalse(aihelper.model_supports_thinking('deepseek-chat'))
        self.assertFalse(aihelper.model_supports_thinking('gpt-4o-mini'))

    def test_extract_confidence_and_strip_from_reason(self):
        raw = '推荐答案：B\n解析：根据基尔霍夫电流定律可得。\n预计耗时：3\n置信度：低'
        ans, reason, est = aihelper.extract_answer_and_reason(raw)
        conf = aihelper.extract_confidence(raw)
        self.assertEqual(ans, 'B')
        self.assertEqual(est, 3.0)
        self.assertEqual(conf, 'low')
        self.assertNotIn('置信度', reason)
        self.assertNotIn('预计耗时', reason)
        self.assertEqual(reason, '根据基尔霍夫电流定律可得。')

        # 覆盖无「解析：」标签、纯整数无单位、带单位、Markdown 加粗等形态
        for sample, exp_est in (
            ('推荐答案：B\n图中标注猪指商家。\n预计耗时：1\n置信度：高', 1.0),
            ('推荐答案：A\n解析：直接套公式。\n**预计耗时**：2 分钟\n置信度：中', 2.0),
            ('推荐答案：C\n解析：该步骤预计耗时较长。\n预计耗时：约 4 分钟', 4.0),
        ):
            _, r, e = aihelper.extract_answer_and_reason(sample)
            self.assertEqual(e, exp_est)
            self.assertNotRegex(r, r'预计耗时\s*[:：]')
        self.assertEqual(aihelper.extract_confidence('置信度：高'), 'high')
        self.assertEqual(aihelper.extract_confidence('置信度: 中'), 'medium')

    def test_fill_blanks_extract_json_array_with_brackets_and_extra_images(self):
        """前后夹带 [注]/[完] 等方括号说明时仍能正确提取 JSON 数组，且仅传 extra_images 不误判空题干。"""
        base_url = aihelper.PRESETS['deepseek']['baseUrl']
        cfg = {'protocol': 'openai', 'baseUrl': base_url, 'model': 'm', 'apiKey': 'k'}

        def fake_post(url, key, payload, timeout=45, protocol='openai'):
            return 200, {'choices': [{'message': {'content': r'[注] ["\Phi(1)", "\frac{1}{2}"] [完]'}}]}, ''

        res = aihelper.answer_fill_blanks(
            cfg,
            question='',
            blank_count=2,
            image_bytes=None,
            extra_images=[(b'\x89PNG\r\n\x1a\n', 'image/png')],
            post_fn=fake_post,
        )
        self.assertTrue(res['ok'], res)
        self.assertEqual(res['blanks'], ['Φ(1)', '1/2'])


if __name__ == '__main__':
    unittest.main()
