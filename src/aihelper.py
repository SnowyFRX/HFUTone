"""aihelper.py —— 纯标准库多协议 AI 随堂题辅助解析模块（零第三方依赖）。

支持用户自带 API Key（BYOK）与多种主流接口协议：
- openai            : OpenAI Chat Completions 兼容（DeepSeek / 通义千问 / 智谱 / 硅基流动 / OpenAI / Ollama / 中转站）
- anthropic         : Anthropic Messages API（Claude 官方与兼容中转站）
- gemini            : Google Gemini REST API（Google AI Studio 与兼容中转站）
- openai-responses  : OpenAI Responses API（/v1/responses）

仅提供审题思路与推荐选项供用户人工参考，不执行任何自动提交。
"""
from __future__ import annotations

import base64
import json
import re
import struct
import time
import urllib.error
import urllib.request
import zlib

import aicache

PROTOCOLS = {
    'openai': 'OpenAI Chat 兼容 (/chat/completions)',
    'anthropic': 'Anthropic Messages (/messages)',
    'gemini': 'Google Gemini (:generateContent)',
    'openai-responses': 'OpenAI Responses (/responses)',
}

PRESETS = {
    'deepseek': {
        'label': 'DeepSeek',
        'protocol': 'openai',
        'baseUrl': 'https://api.deepseek.com/v1',
        'model': 'deepseek-reasoner',
    },
    'qwen': {
        'label': '通义千问 (DashScope)',
        'protocol': 'openai',
        'baseUrl': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        'model': 'qwq-plus',
    },
    'zhipu': {
        'label': '智谱 GLM',
        'protocol': 'openai',
        'baseUrl': 'https://open.bigmodel.cn/api/paas/v4',
        'model': 'glm-z1-flash',
    },
    'siliconflow': {
        'label': '硅基流动 (SiliconFlow)',
        'protocol': 'openai',
        'baseUrl': 'https://api.siliconflow.cn/v1',
        'model': 'deepseek-ai/DeepSeek-R1',
    },
    'openai': {
        'label': 'OpenAI',
        'protocol': 'openai',
        'baseUrl': 'https://api.openai.com/v1',
        'model': 'o4-mini',
    },
    'anthropic': {
        'label': 'Anthropic Claude',
        'protocol': 'anthropic',
        'baseUrl': 'https://api.anthropic.com/v1',
        'model': 'claude-sonnet-4-20250514',
    },
    'gemini': {
        'label': 'Google Gemini',
        'protocol': 'gemini',
        'baseUrl': 'https://generativelanguage.googleapis.com/v1beta',
        'model': 'gemini-2.5-flash',
    },
    'custom': {
        'label': '自定义接口',
        'protocol': 'openai',
        'baseUrl': '',
        'model': '',
    },
}

SYSTEM_PROMPT = (
    '你是一位严谨的大学课程助教。请根据学生提供的随堂题题干、选项或课件图片，'
    '快速给出准确的参考答案和 2~4 句精炼解析。'
    '请严格按如下格式回复：\n'
    '推荐答案：<如 A、AB、正确，或简短填空/要点>\n'
    '解析：<简洁明了的推理过程，不超过 120 字>\n'
    '预计耗时：<普通中等水平学生独立完成本题大约需要几分钟，只写整数>\n'
    '置信度：<高/中/低，仅写一个字；若题干残缺、公式图片模糊或依赖老师口述请写低>'
)

# 按题型补充约束：让同一套 SYSTEM_PROMPT 在不同题型下给出可用的答案形态。
TYPE_PROMPTS = {
    '单选': '这是单选题：只有一个正确选项，推荐答案只给一个选项字母。',
    '多选': '这是多选题：可能有多个正确选项，推荐答案给出全部正确字母，用英文逗号分隔。',
    '判断': '这是判断题：推荐答案只写「正确」或「错误」。',
    '填空': '这是填空题：多个空按顺序用逗号分隔给出，不要写无关解释。',
    '主观': '这是主观题：用 1~3 个核心要点作答，简明扼要。',
}


# 思考强度：低/中/高，对应各协议不同的预算
EFFORT_LEVELS = ('low', 'medium', 'high')
EFFORT_BUDGET = {'low': 1024, 'medium': 4096, 'high': 8192}
DEFAULT_EFFORT = 'high'

# 已知支持深度思考的模型（保存设置时校验用；不匹配就报错要求换模型）
THINKING_MODEL_HINTS = (
    'o1', 'o3', 'o4', 'gpt-5', 'deepseek-reasoner', 'deepseek-r1',
    'claude-3-7', 'claude-4', 'claude-sonnet-4', 'claude-opus-4',
    'gemini-2.5', 'qwq', 'qwen3', 'glm-z1', 'kimi-k2-thinking', 'magistral',
)


def model_supports_thinking(model: str) -> bool:
    """按模型名粗判是否支持深度思考。宁严勿松：不支持就在保存设置时拦下。"""
    m = str(model or '').lower()
    return any(k in m for k in THINKING_MODEL_HINTS)


def _is_openai_reasoning_model(model: str) -> bool:
    """OpenAI o1/o3/o4/gpt-5 系列要求 max_completion_tokens 且拒绝非默认 temperature。"""
    m = str(model or '').strip().lower()
    return bool(re.search(r'(?:^|/)(?:o[134](?:[-.]|$)|gpt-5(?:[-.]|$))', m))


def normalize_effort(value) -> str:
    v = str(value or '').strip().lower()
    return v if v in EFFORT_LEVELS else DEFAULT_EFFORT


def build_system_prompt(type_name: str = '') -> str:
    """按题型在基础 SYSTEM_PROMPT 后追加一条约束。"""
    base = SYSTEM_PROMPT
    t = str(type_name or '').strip()
    if not t:
        return base
    for key, hint in TYPE_PROMPTS.items():
        if key in t:
            return base + '\n' + hint
    return base


def normalize_protocol(proto: str | None) -> str:
    p = str(proto or 'openai').strip().lower()
    return p if p in PROTOCOLS else 'openai'


def _endpoint(base_url: str, protocol: str = 'openai', model: str = '',
              stream: bool = False) -> str:
    b = (base_url or '').strip().rstrip('/')
    if not b:
        return ''
    proto = normalize_protocol(protocol)
    if proto == 'anthropic':
        if b.endswith('/messages'):
            return b
        return b + '/messages'
    if proto == 'openai-responses':
        if b.endswith('/responses'):
            return b
        return b + '/responses'
    if proto == 'gemini':
        action = 'streamGenerateContent?alt=sse' if stream else 'generateContent'
        # baseUrl 已写到具体动作为止时，按 stream 与否替换动作，别把流式请求发到非流式端点
        if ':streamGenerateContent' in b:
            return b if stream else b.replace(':streamGenerateContent?alt=sse', ':generateContent')
        if ':generateContent' in b:
            return b.replace(':generateContent', ':' + action) if stream else b
        m = (model or '').strip()
        if not m:
            return ''
        if m.startswith('models/'):
            m = m[len('models/'):]
        if b.endswith('/models'):
            return f'{b}/{m}:{action}'
        return f'{b}/models/{m}:{action}'
    # 默认 openai chat completions
    if b.endswith('/chat/completions'):
        return b
    return b + '/chat/completions'


def _auth_headers(api_key: str, protocol: str) -> dict[str, str]:
    proto = normalize_protocol(protocol)
    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'User-Agent': 'HFUTone/2.1',
    }
    if proto == 'anthropic':
        headers['anthropic-version'] = '2023-06-01'
        if api_key:
            headers['x-api-key'] = api_key
    elif proto == 'gemini':
        if api_key:
            headers['x-goog-api-key'] = api_key
    else:
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
    return headers


def _post_json(url: str, api_key: str, payload: dict,
               timeout: int = 30, protocol: str = 'openai') -> tuple[int, dict, str]:
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    headers = _auth_headers(api_key, protocol)
    req = urllib.request.Request(url, data=data, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8', 'replace')
            return resp.status, json.loads(raw), ''
    except urllib.error.HTTPError as e:
        return e.code, {}, _http_error_message(e)
    except Exception as e:
        return 0, {}, f'连接失败：{e}'


# ---------------------------------------------------------------- 错误分类与重试
ERROR_HINTS = {
    'auth': 'API Key 无效或未授权：检查 Key 是否正确、是否过期。',
    'rate_limit': '请求被限流或额度不足：稍后重试，或更换 Key。',
    'not_found': '接口或模型不存在：检查 Base URL，并点「拉取模型」重新选择。',
    'bad_request': '请求被拒绝：检查模型名称、参数或图片格式。',
    'context_length': '输入超出模型上下文长度：已自动截断，可直接重试。',
    'vision_unsupported': '当前模型不支持识图：请换用视觉模型，或改用文字题干。',
    'server': '服务端错误：稍后重试。',
    'network': '网络连接失败：检查网络、代理或 Base URL。',
    'timeout': '请求超时：稍后重试。',
    'config': 'AI 接口尚未配置完整：请先在设置里填写 Base URL、模型与 Key。',
}
RETRYABLE_KINDS = {'rate_limit', 'server', 'network', 'timeout', 'context_length'}


def classify_error(code: int, msg: str = '') -> str:
    """把 HTTP 状态与错误文本归成可指导用户处理的一类。"""
    m = str(msg or '').lower()
    if code in (401, 403):
        return 'auth'
    if code == 429:
        return 'rate_limit'
    if code in (404, 405):
        return 'not_found'
    if 500 <= code < 600:
        return 'server'
    if code == 0:
        return 'timeout' if ('timed out' in m or 'timeout' in m or '超时' in m) else 'network'
    if code == 400:
        if any(w in m for w in ('image', 'vision', 'visual', 'multimodal', '图片', '识图', 'image_url')):
            return 'vision_unsupported'
        if any(w in m for w in ('context', 'too long', 'maximum', 'token', 'length', 'too large', '超长')):
            return 'context_length'
        return 'bad_request'
    return 'bad_request'


def error_result(kind: str, error: str, **extra) -> dict:
    d = {
        'ok': False,
        'error': error,
        'kind': kind,
        'hint': ERROR_HINTS.get(kind, ''),
        'retryable': kind in RETRYABLE_KINDS,
    }
    d.update(extra)
    return d


def _call_post_retry(post_fn, url: str, key: str, payload: dict, timeout: int,
                     protocol: str, retries: int = 1):
    """429 / 5xx 退避重试一次；其它错误立即返回。"""
    code, body, err = _call_post(post_fn, url, key, payload, timeout, protocol)
    if retries > 0 and (code == 429 or 500 <= code < 600):
        time.sleep(0.8)
        return _call_post(post_fn, url, key, payload, timeout, protocol)
    return code, body, err


def _http_error_message(e: urllib.error.HTTPError) -> str:
    raw = ''
    try:
        raw = e.read().decode('utf-8', 'replace')
    except Exception:                                # noqa: BLE001
        pass
    msg = f'HTTP {e.code}'
    try:
        err_obj = json.loads(raw)
        err_inner = err_obj.get('error')
        em = (err_inner.get('message') if isinstance(err_inner, dict) else err_inner) or err_obj.get('message')
        if em:
            msg = f'HTTP {e.code}：{str(em)[:160]}'
    except ValueError:
        if raw:
            msg = f'HTTP {e.code}：{raw[:120]}'
    return msg


def _post_stream(url: str, api_key: str, payload: dict,
                 timeout: int = 90, protocol: str = 'openai'):
    """发起流式请求，返回 (status, response_or_None, error)。

    response 由调用方负责 close；读取时按行取 SSE 事件。
    """
    data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    headers = _auth_headers(api_key, protocol)
    headers['Accept'] = 'text/event-stream'
    req = urllib.request.Request(url, data=data, headers=headers, method='POST')
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
        return resp.status, resp, ''
    except urllib.error.HTTPError as e:
        return e.code, None, _http_error_message(e)
    except Exception as e:                           # noqa: BLE001
        return 0, None, f'连接失败：{e}'


def _iter_sse(resp):
    """逐事件产出 SSE 的 data 字段（多行 data 以换行拼接）。"""
    buf: list[str] = []
    while True:
        line = resp.readline()
        if not line:
            break
        s = line.decode('utf-8', 'replace').rstrip('\r\n')
        if not s:
            if buf:
                yield '\n'.join(buf)
                buf = []
            continue
        if s.startswith('data:'):
            buf.append(s[5:].lstrip())
        # event: / id: / 注释行忽略
    if buf:
        yield '\n'.join(buf)


def _delta_from_event(protocol: str, data: str) -> str:
    """从一条 SSE 事件里取出增量文本。"""
    if not data or data.strip() == '[DONE]':
        return ''
    try:
        obj = json.loads(data)
    except ValueError:
        return ''
    if not isinstance(obj, dict):
        return ''
    proto = normalize_protocol(protocol)
    if proto == 'anthropic':
        if obj.get('type') == 'content_block_delta':
            return str(((obj.get('delta') or {}).get('text')) or '')
        return ''
    if proto == 'gemini':
        cands = obj.get('candidates') or []
        if cands and isinstance(cands[0], dict):
            parts = ((cands[0].get('content') or {}).get('parts')) or []
            return ''.join(
                str(p.get('text') or '')
                for p in parts
                if isinstance(p, dict) and not p.get('thought')
            )
        return ''
    if proto == 'openai-responses':
        if obj.get('type') == 'response.output_text.delta':
            return str(obj.get('delta') or '')
        return ''
    # 默认 openai chat completions
    choices = obj.get('choices') or []
    if choices and isinstance(choices[0], dict):
        return str(((choices[0].get('delta') or {}).get('content')) or '')
    return ''


def _build_payload(protocol: str, *, model: str, system_prompt: str,
                   prompt_text: str, image_bytes: bytes | None = None,
                   image_mime: str = 'image/jpeg',
                   extra_images: list[tuple[bytes, str]] | None = None,
                   max_tokens: int = 360, temperature: float = 0.2,
                   stream: bool = False, reasoning_effort: str = '') -> dict:
    proto = normalize_protocol(protocol)
    imgs: list[tuple[str, str]] = []
    if image_bytes:
        imgs.append((base64.b64encode(image_bytes).decode('ascii'), image_mime or 'image/jpeg'))
    for eb, em in (extra_images or []):
        if eb:
            imgs.append((base64.b64encode(eb).decode('ascii'), em or 'image/jpeg'))

    if proto == 'anthropic':
        if imgs:
            content: str | list = [
                {'type': 'image', 'source': {'type': 'base64', 'media_type': m, 'data': d}}
                for d, m in imgs
            ] + [{'type': 'text', 'text': prompt_text}]
        else:
            content = prompt_text
        payload: dict = {
            'model': model,
            'max_tokens': max_tokens,
            'messages': [{'role': 'user', 'content': content}],
        }
        if system_prompt:
            payload['system'] = system_prompt
        if reasoning_effort:
            budget = EFFORT_BUDGET.get(reasoning_effort, 4096)
            # Anthropic 强制要求 max_tokens > budget_tokens，且开启 thinking 时禁止传非 1 的 temperature
            payload['max_tokens'] = max(max_tokens, budget + max_tokens)
            payload['thinking'] = {
                'type': 'enabled',
                'budget_tokens': budget,
            }
        else:
            payload['temperature'] = temperature
        if stream:
            payload['stream'] = True
        return payload

    if proto == 'gemini':
        parts: list[dict] = [{'text': prompt_text}]
        for d, m in imgs:
            parts.append({'inlineData': {'mimeType': m, 'data': d}})
        gen_cfg: dict = {
            'maxOutputTokens': max_tokens,
            'temperature': temperature,
        }
        if reasoning_effort:
            budget = EFFORT_BUDGET.get(reasoning_effort, 4096)
            # Gemini 2.5 的 maxOutputTokens 计入思考 token，须大于等于思考预算 + 正文余量
            gen_cfg['maxOutputTokens'] = max(max_tokens, budget + max_tokens)
            gen_cfg['thinkingConfig'] = {'thinkingBudget': budget}
        payload = {
            'contents': [{'role': 'user', 'parts': parts}],
            'generationConfig': gen_cfg,
        }
        if system_prompt:
            payload['systemInstruction'] = {'parts': [{'text': system_prompt}]}
        return payload

    if proto == 'openai-responses':
        if imgs:
            inp: str | list = [{
                'role': 'user',
                'content': [{'type': 'input_text', 'text': prompt_text}] + [
                    {'type': 'input_image', 'image_url': f'data:{m};base64,{d}'}
                    for d, m in imgs
                ],
            }]
        else:
            inp = prompt_text
        out_tokens = max_tokens
        if reasoning_effort:
            budget = EFFORT_BUDGET.get(reasoning_effort, 4096)
            out_tokens = max(max_tokens, budget + max_tokens)
        payload = {
            'model': model,
            'input': inp,
            'max_output_tokens': out_tokens,
        }
        if system_prompt:
            payload['instructions'] = system_prompt
        if reasoning_effort:
            payload['reasoning'] = {'effort': reasoning_effort}
        if stream:
            payload['stream'] = True
        return payload

    # 默认 openai chat completions
    if imgs:
        user_content: str | list = [{'type': 'text', 'text': prompt_text}] + [
            {'type': 'image_url', 'image_url': {'url': f'data:{m};base64,{d}'}}
            for d, m in imgs
        ]
    else:
        user_content = prompt_text
    msgs = []
    if system_prompt:
        msgs.append({'role': 'system', 'content': system_prompt})
    msgs.append({'role': 'user', 'content': user_content})
    oai_reasoning = _is_openai_reasoning_model(model)
    token_limit = max_tokens
    if reasoning_effort:
        budget = EFFORT_BUDGET.get(reasoning_effort, 4096)
        token_limit = max(max_tokens, budget + max_tokens)
    elif oai_reasoning:
        # 连通测试等轻量请求也需给推理模型留足内部思考余量
        token_limit = max(max_tokens, 256)
    payload = {
        'model': model,
        'messages': msgs,
    }
    if oai_reasoning:
        payload['max_completion_tokens'] = token_limit
    else:
        payload['max_tokens'] = token_limit
        payload['temperature'] = temperature
    if reasoning_effort:
        payload['reasoning_effort'] = reasoning_effort
    if stream:
        payload['stream'] = True
    return payload


def _extract_reply(protocol: str, resp: dict) -> str:
    if not isinstance(resp, dict):
        return ''
    proto = normalize_protocol(protocol)
    if proto == 'anthropic':
        blocks = resp.get('content') or []
        texts = [
            str(b.get('text') or '')
            for b in blocks
            if isinstance(b, dict) and b.get('type') == 'text'
        ]
        return '\n'.join(t for t in texts if t).strip()

    if proto == 'gemini':
        cands = resp.get('candidates') or []
        if cands and isinstance(cands[0], dict):
            parts = ((cands[0].get('content') or {}).get('parts')) or []
            texts = [
                str(p.get('text') or '')
                for p in parts
                if isinstance(p, dict) and p.get('text') and not p.get('thought')
            ]
            return '\n'.join(texts).strip()
        return ''

    if proto == 'openai-responses':
        ot = resp.get('output_text')
        if isinstance(ot, str) and ot.strip():
            return ot.strip()
        texts = []
        for item in resp.get('output') or []:
            if not isinstance(item, dict):
                continue
            for c in item.get('content') or []:
                if isinstance(c, dict) and c.get('text'):
                    texts.append(str(c['text']))
        return '\n'.join(texts).strip()

    # 默认 openai chat completions
    choices = resp.get('choices') or []
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get('message') or {}
        c = msg.get('content')
        if isinstance(c, list):
            parts = [str(x.get('text') or '') for x in c if isinstance(x, dict) and x.get('text')]
            return '\n'.join(parts).strip()
        if c:
            return str(c).strip()
        rc = msg.get('reasoning_content')
        if rc:
            return str(rc).strip()
    return ''


def _call_post(post_fn, url: str, key: str, payload: dict, timeout: int, protocol: str):
    """兼容仅接收 4 参数的旧测试 stub 与接收 protocol 的新实现。"""
    try:
        return post_fn(url, key, payload, timeout=timeout, protocol=protocol)
    except TypeError:
        return post_fn(url, key, payload, timeout=timeout)


def _norm_letters(raw: str) -> str:
    """把 "a、c d" 这类选项串归成 "A,C,D"。"""
    m = re.match(r'^[A-Ha-h](?:[,，、\s]*[A-Ha-h])*', str(raw or '').strip())
    if not m:
        return ''
    return re.sub(r'[\s,，、]+', ',', m.group(0).upper())


def extract_confidence(text: str) -> str:
    """从 AI 回复中解析置信度：返回 'high' / 'medium' / 'low' / ''。"""
    s = (text or '').strip()
    if not s:
        return ''
    m = re.search(r'置信度\s*[:：]\s*(高|中|低|high|medium|low)', s, re.I)
    if not m:
        return ''
    raw = m.group(1).strip().lower()
    return {'高': 'high', '中': 'medium', '低': 'low'}.get(raw, raw)


def extract_answer_and_reason(text: str) -> tuple[str, str, float]:
    """从模型回复中提取「推荐答案」与「解析」。

    模型不严格按格式输出时做宽松兜底：单独一行的字母、应选/正确选项、
    判断题的「正确/错误」都能认；解析缺失时把答案行之外的正文当解析。
    """
    s = (text or '').strip()
    if not s:
        return '', '', 0.0
    suggested = ''
    reason = s
    # 「预计耗时」：只在不限时题的 AI 推测模式下用。先抠出来，再从解析正文里删掉。
    est_minutes = 0.0
    m_est = re.search(r'预计耗时(?:\*\*)?\s*[:：]\s*(?:约\s*)?(\d+(?:\.\d+)?)', s)
    if m_est:
        try:
            est_minutes = max(0.0, float(m_est.group(1)))
        except (TypeError, ValueError):
            est_minutes = 0.0
    m = re.search(r'(?:推荐答案|参考答案|正确答案|答案)\s*[:：]?\s*([^\n\r]+)', s)
    if m:
        suggested = _norm_letters(m.group(1).strip().strip('*`[]()（） '))
    if not suggested:
        m2 = re.search(r'(?m)^\s*([A-Ha-h](?:[,，、\s]*[A-Ha-h])*)\s*$', s)
        if m2:
            suggested = _norm_letters(m2.group(1))
    if not suggested:
        m3 = re.search(r'(?:应选|正确选项|选择|选)\s*[:：]?\s*([A-Ha-h](?:[,，、\s]*[A-Ha-h])*)', s)
        if m3:
            suggested = _norm_letters(m3.group(1))
    if not suggested:
        mj = re.search(r'(?:答案|结论)\s*[:：]?\s*(正确|错误|对|错|√|×|true|false)', s, re.I)
        if mj:
            word = mj.group(1)
            suggested = {'对': '正确', '√': '正确', '错': '错误', '×': '错误'}.get(
                word, word.upper() if word.isascii() else word)
    if not suggested:
        # 判断题只回一个词的情况（模型常见输出）
        bare = s.strip().strip('。.!！ ')
        if bare in ('正确', '错误', '对', '错', '√', '×', 'True', 'False', 'true', 'false'):
            suggested = {'对': '正确', '√': '正确', '错': '错误', '×': '错误'}.get(bare, bare)
    est_line_pat = r'\n?\s*(?:\*\*)?预计耗时(?:\*\*)?\s*[:：]\s*[^\n]*'
    m_exp = re.search(r'(?:解析|理由|分析)\s*[:：]\s*([\s\S]+)', s)
    if m_exp:
        reason = m_exp.group(1).strip()
        # 解析正文里可能粘着「预计耗时：N」和「置信度：高」，剔掉
        reason = re.sub(est_line_pat, '', reason)
        reason = re.sub(r'\n?\s*置信度\s*[:：]\s*[^\n]*', '', reason).strip()
    elif suggested:
        cleaned = re.sub(
            r'^.*?(?:推荐答案|参考答案|正确答案|答案|应选|正确选项)\s*[:：]?[^\n\r]*[\r\n]*',
            '', s, count=1).strip()
        if cleaned:
            reason = re.sub(r'\n?\s*置信度\s*[:：]\s*[^\n]*', '', cleaned).strip()
    # 2026-12-17 用户反馈：模型不按「解析：」标签输出时（走上面的 elif 分支），
    # 「预计耗时： 1」会残留在解析正文里被前端渲染出来——孤零零一个数字没人看得懂。
    # 统一在 return 前再剥一次，覆盖所有分支（兼容纯整数、带「分/分钟」或 Markdown 加粗）。
    reason = re.sub(est_line_pat, '', reason).strip()
    return suggested, reason, est_minutes


def _models_endpoint(base_url: str, protocol: str = 'openai') -> str:
    b = (base_url or '').strip().rstrip('/')
    if not b:
        return ''
    for suffix in ('/chat/completions', '/messages', '/responses'):
        if b.endswith(suffix):
            b = b[:-len(suffix)].rstrip('/')
            break
    if ':generateContent' in b:
        b = b.split('/models/', 1)[0].rstrip('/')
    if b.endswith('/models'):
        return b
    return b + '/models'


def _get_json(url: str, api_key: str, timeout: int = 20, protocol: str = 'openai') -> tuple[int, dict, str]:
    headers = _auth_headers(api_key, protocol)
    headers.pop('Content-Type', None)
    req = urllib.request.Request(url, headers=headers, method='GET')
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode('utf-8', 'replace')
            return resp.status, json.loads(raw), ''
    except urllib.error.HTTPError as e:
        return e.code, {}, _http_error_message(e)
    except Exception as e:
        return 0, {}, f'连接失败：{e}'


def list_models(cfg: dict, get_fn=_get_json) -> dict:
    """拉取当前接口可用的模型列表（支持 OpenAI / Anthropic / Gemini / Responses）。"""
    proto = normalize_protocol((cfg or {}).get('protocol'))
    base = str((cfg or {}).get('baseUrl') or '').strip()
    key = str((cfg or {}).get('apiKey') or '').strip()
    url = _models_endpoint(base, proto)
    if not url:
        return error_result('config', '请先填写 API Base URL')
    if not key and 'localhost' not in url and '127.0.0.1' not in url:
        return error_result('config', '请先填写 API Key')
    code, body, err = get_fn(url, key, timeout=20, protocol=proto)
    if err or code != 200:
        msg = err or f'拉取模型失败（HTTP {code}）'
        return error_result(classify_error(code, msg), msg)

    ids: list[str] = []
    if proto == 'gemini':
        for m in body.get('models') or []:
            if not isinstance(m, dict):
                continue
            methods = m.get('supportedGenerationMethods')
            if isinstance(methods, list) and methods and 'generateContent' not in methods:
                continue
            name = str(m.get('name') or '').strip()
            if name.startswith('models/'):
                name = name[len('models/'):]
            if name:
                ids.append(name)
    else:
        for item in body.get('data') or body.get('models') or []:
            if isinstance(item, dict):
                mid = str(item.get('id') or item.get('name') or '').strip()
                if mid:
                    ids.append(mid)
            elif isinstance(item, str) and item.strip():
                ids.append(item.strip())

    seen = set()
    uniq = []
    for mid in sorted(ids):
        if mid not in seen:
            seen.add(mid)
            uniq.append(mid)
    if not uniq:
        return error_result('not_found', '接口未返回模型列表，请手动输入模型名称')
    return {'ok': True, 'models': uniq, 'count': len(uniq), 'protocol': proto}


def _make_probe_png(size: int = 32) -> bytes:
    """生成一张合法的 32×32 纯白 PNG（约 110 字节），满足 Qwen-VL / Anthropic 等 >=28px 最小尺寸要求。"""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack('>I', len(data))
            + tag
            + data
            + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack('>IIBBBBB', size, size, 8, 2, 0, 0, 0)
    raw_scanlines = b''.join(b'\x00' + b'\xff\xff\xff' * size for _ in range(size))
    idat = zlib.compress(raw_scanlines, 9)
    return (
        b'\x89PNG\r\n\x1a\n'
        + _chunk(b'IHDR', ihdr)
        + _chunk(b'IDAT', idat)
        + _chunk(b'IEND', b'')
    )


_VISION_PROBE_PNG = _make_probe_png(32)


def test_connection(cfg: dict, post_fn=_post_json,
                    check_vision: bool = True) -> dict:
    """用最小 token 请求测试 AI 接口连通性，并顺带用极小 32×32 PNG 探测当前模型/网关是否支持看图。"""
    proto = normalize_protocol((cfg or {}).get('protocol'))
    base = str((cfg or {}).get('baseUrl') or '').strip()
    model = str((cfg or {}).get('model') or '').strip()
    key = str((cfg or {}).get('apiKey') or '').strip()
    url = _endpoint(base, proto, model)
    if not url or not model:
        return error_result('config', '请先填写 API Base URL 与模型名称')
    if not key and 'localhost' not in url and '127.0.0.1' not in url:
        return error_result('config', '请先填写 API Key')
    payload = _build_payload(
        proto,
        model=model,
        system_prompt='',
        prompt_text='只回复两个字：正常',
        max_tokens=128,
        temperature=0,
    )
    code, body, err = _call_post_retry(post_fn, url, key, payload, timeout=20, protocol=proto)
    if err or code != 200:
        msg = err or f'接口返回 HTTP {code}'
        return error_result(classify_error(code, msg), msg, model=model, protocol=proto)
    reply = _extract_reply(proto, body)

    vision: bool | None = None
    vision_note = ''
    if check_vision:
        v_payload = _build_payload(
            proto,
            model=model,
            system_prompt='',
            prompt_text='看图只回复一个字：白',
            image_bytes=_VISION_PROBE_PNG,
            image_mime='image/png',
            max_tokens=32,
            temperature=0,
        )
        v_code, _v_body, v_err = _call_post(post_fn, url, key, v_payload, timeout=15, protocol=proto)
        if not v_err and v_code == 200:
            vision = True
            vision_note = '支持看图（可识别公式/题图）'
        else:
            v_msg = v_err or f'HTTP {v_code}'
            v_kind = classify_error(v_code, v_msg)
            if v_kind in ('vision_unsupported', 'bad_request') or v_code in (400, 415, 422):
                vision = False
                vision_note = '不支持看图（遇公式/图片题将暂停自动提交并提醒）'
            else:
                vision = None
                vision_note = f'看图探测暂未确认（{v_msg[:40]}）'

    return {
        'ok': True,
        'reply': reply or '连接成功',
        'model': model,
        'protocol': proto,
        'vision': vision,
        'visionNote': vision_note,
    }


def _compose_prompt(type_name: str, body: str, options, context_text: str,
                    *, truncate: bool = False) -> str:
    """拼题干/选项/上下文。truncate=True 用于上下文超长后的自动重试。"""
    lim_body = 1200 if truncate else 0
    lim_opt = 120 if truncate else 0
    lines = []
    if type_name:
        lines.append(f'【题型】{type_name}')
    if body:
        lines.append(f'【题干】{body[:lim_body] if truncate else body}')
    if options:
        opts_txt = '\n'.join(
            f"{o.get('key', '')}. "
            + (str(o.get('value', ''))[:lim_opt] if truncate else str(o.get('value', '')))
            for o in options if isinstance(o, dict)
        )
        if opts_txt:
            lines.append(f'【选项】\n{opts_txt}')
    if context_text and not truncate:
        lines.append(f'【相邻课件上下文】{context_text[:600]}')
    return '\n'.join(lines).strip()


def is_configured(cfg: dict | None) -> bool:
    """快速判断 AI 接口是否已配齐 Base URL、模型和（非本地时的）API Key。"""
    proto = normalize_protocol((cfg or {}).get('protocol'))
    base = str((cfg or {}).get('baseUrl') or '').strip()
    model = str((cfg or {}).get('model') or '').strip()
    key = str((cfg or {}).get('apiKey') or '').strip()
    url = _endpoint(base, proto, model)
    if not url or not model:
        return False
    if not key and 'localhost' not in url and '127.0.0.1' not in url:
        return False
    return True


def explain_question(cfg: dict, *,
                     type_name: str = '',
                     body: str = '',
                     options: list[dict] | None = None,
                     context_text: str = '',
                     image_bytes: bytes | None = None,
                     image_mime: str = 'image/jpeg',
                     problem_id: str = '',
                     use_cache: bool = True,
                     post_fn=_post_json) -> dict:
    """调用已配置的 AI 接口生成随堂题参考答案与精炼解析。"""
    proto = normalize_protocol((cfg or {}).get('protocol'))
    effort = normalize_effort((cfg or {}).get('reasoningEffort'))
    # 先查共享缓存：即使 API Key 被清空，也还能显示预生成/别处解析过的答案
    pid = str(problem_id or '')
    h = aicache.body_hash(body, options) if pid else ''
    if pid and use_cache:
        cached = aicache.get(pid, h)
        if cached and cached.get('suggested'):
            return {
                'ok': True,
                'suggested': str(cached.get('suggested') or ''),
                'explanation': str(cached.get('explanation') or ''),
                'raw': str(cached.get('explanation') or ''),
                'model': str(cached.get('model') or ''),
                'protocol': proto,
                'cached': True,
                'estMinutes': float(cached.get('estMinutes') or 0),
                'confidence': str(cached.get('confidence') or ''),
            }

    base = str((cfg or {}).get('baseUrl') or '').strip()
    model = str((cfg or {}).get('model') or '').strip()
    key = str((cfg or {}).get('apiKey') or '').strip()
    url = _endpoint(base, proto, model)
    if not url or not model:
        return error_result('config', '请先在「设置 → 其他 → AI 随堂题辅助」中配置接口与模型')
    if not key and 'localhost' not in url and '127.0.0.1' not in url:
        return error_result('config', '请先在设置中填写 AI API Key')

    prompt_text = _compose_prompt(type_name, body, options, context_text)
    if not prompt_text:
        prompt_text = '请识别图片中的题目并给出参考答案与简短解析。'

    payload = _build_payload(
        proto,
        model=model,
        system_prompt=build_system_prompt(type_name),
        prompt_text=prompt_text,
        image_bytes=image_bytes,
        image_mime=image_mime,
        max_tokens=1024,
        temperature=0.2,
        reasoning_effort=effort,
    )
    vision_fallback = False
    code, resp, err = _call_post_retry(post_fn, url, key, payload, timeout=60, protocol=proto)
    if err or code != 200:
        msg = err or f'AI 接口返回 HTTP {code}'
        kind = classify_error(code, msg)
        # 纯文本模型收到图片常报 vision_unsupported / HTTP 400：有文字题干时自动降级纯文本重试一次
        if kind in ('vision_unsupported', 'bad_request') and image_bytes and (body or '').strip():
            text_payload = _build_payload(
                proto, model=model, system_prompt=build_system_prompt(type_name),
                prompt_text=prompt_text, image_bytes=None,
                max_tokens=1024, temperature=0.2, reasoning_effort=effort)
            code, resp, err = _call_post(post_fn, url, key, text_payload, timeout=60, protocol=proto)
            msg = err or f'AI 接口返回 HTTP {code}'
            kind = classify_error(code, msg)
            if not err and code == 200:
                vision_fallback = True
        # 上下文超长时自动裁掉上下文与长选项，再试一次
        if (err or code != 200) and kind == 'context_length':
            short = _compose_prompt(type_name, body, options, context_text, truncate=True)
            if short:
                payload = _build_payload(
                    proto, model=model, system_prompt=build_system_prompt(type_name),
                    prompt_text=short, image_bytes=image_bytes, image_mime=image_mime,
                    max_tokens=1024, temperature=0.2, reasoning_effort=effort)
                code, resp, err = _call_post(post_fn, url, key, payload, timeout=60, protocol=proto)
                msg = err or f'AI 接口返回 HTTP {code}'
                kind = classify_error(code, msg)
        if err or code != 200:
            return error_result(kind, msg, model=model, protocol=proto)
    raw_reply = _extract_reply(proto, resp)
    if not raw_reply:
        return error_result('bad_request', 'AI 未返回有效解析内容', model=model, protocol=proto)
    suggested, reason, est_minutes = extract_answer_and_reason(raw_reply)
    confidence = extract_confidence(raw_reply)
    if vision_fallback:
        reason = '（当前模型不支持识图，已按文字题干解析）\n' + (reason or '')
    if pid:
        aicache.put(pid, suggested=suggested, explanation=reason,
                    model=model, h=h, est_minutes=est_minutes,
                    confidence=confidence)
    return {
        'ok': True,
        'suggested': suggested,
        'explanation': reason,
        'raw': raw_reply,
        'model': model,
        'protocol': proto,
        'visionFallback': vision_fallback,
        'estMinutes': est_minutes,
        'confidence': confidence,
    }


def explain_question_stream(cfg: dict, *,
                            type_name: str = '',
                            body: str = '',
                            options: list[dict] | None = None,
                            context_text: str = '',
                            image_bytes: bytes | None = None,
                            image_mime: str = 'image/jpeg',
                            problem_id: str = '',
                            use_cache: bool = True,
                            emit=None,
                            timeout: int = 90,
                            post_fn=_post_json,
                            stream_fn=_post_stream) -> dict:
    """流式解析：逐块 emit(delta_text)，结束时返回与非流式相同的结构。

    兼容不支持 SSE 的接口：若一个增量都没收到，自动退回 explain_question()。
    共享缓存命中时不发任何流式请求，直接返回。
    """
    proto = normalize_protocol((cfg or {}).get('protocol'))
    effort = normalize_effort((cfg or {}).get('reasoningEffort'))
    pid = str(problem_id or '')
    h = aicache.body_hash(body, options) if pid else ''
    if pid and use_cache:
        cached = aicache.get(pid, h)
        if cached and cached.get('suggested'):
            return {
                'ok': True,
                'suggested': str(cached.get('suggested') or ''),
                'explanation': str(cached.get('explanation') or ''),
                'raw': str(cached.get('explanation') or ''),
                'model': str(cached.get('model') or ''),
                'protocol': proto,
                'cached': True,
                'estMinutes': float(cached.get('estMinutes') or 0),
                'confidence': str(cached.get('confidence') or ''),
            }

    base = str((cfg or {}).get('baseUrl') or '').strip()
    model = str((cfg or {}).get('model') or '').strip()
    key = str((cfg or {}).get('apiKey') or '').strip()
    url = _endpoint(base, proto, model, stream=True)
    if not url or not model:
        return error_result('config', '请先在「设置 → 其他 → AI 随堂题辅助」中配置接口与模型')
    if not key and 'localhost' not in url and '127.0.0.1' not in url:
        return error_result('config', '请先在设置中填写 AI API Key')

    prompt_text = _compose_prompt(type_name, body, options, context_text)
    if not prompt_text:
        prompt_text = '请识别图片中的题目并给出参考答案与简短解析。'
    payload = _build_payload(
        proto, model=model, system_prompt=build_system_prompt(type_name),
        prompt_text=prompt_text, image_bytes=image_bytes, image_mime=image_mime,
        max_tokens=1024, temperature=0.2, stream=True, reasoning_effort=effort)

    status, resp, err = stream_fn(url, key, payload, timeout=timeout, protocol=proto)
    if err or status != 200 or resp is None:
        msg = err or f'AI 接口返回 HTTP {status}'
        kind = classify_error(status, msg)
        # 尚未输出任何增量时，遇限流/服务端抖动/上下文超长/带图拒收，退回非流式（自带重试、截断与纯文本降级）
        if kind in ('rate_limit', 'server', 'context_length') or (kind in ('vision_unsupported', 'bad_request') and image_bytes and (body or '').strip()):
            return explain_question(
                cfg, type_name=type_name, body=body, options=options,
                context_text=context_text, image_bytes=image_bytes,
                image_mime=image_mime, problem_id=problem_id,
                use_cache=use_cache, post_fn=post_fn)
        return error_result(kind, msg, model=model, protocol=proto)

    chunks: list[str] = []
    client_gone = False
    try:
        for data in _iter_sse(resp):
            piece = _delta_from_event(proto, data)
            if not piece:
                continue
            chunks.append(piece)
            if emit:
                try:
                    emit(piece)
                except Exception:                    # noqa: BLE001
                    client_gone = True
                    break
    except Exception as e:                           # noqa: BLE001
        if not chunks:
            return error_result('network', f'流式连接中断：{e}', model=model, protocol=proto)
    finally:
        try:
            resp.close()
        except Exception:                            # noqa: BLE001
            pass

    raw_reply = ''.join(chunks).strip()
    if client_gone:
        # 客户端中途断开时，chunks 只是残缺片段，绝不能写入共享缓存污染后续 24 小时
        return error_result('network', '客户端已断开', model=model, protocol=proto)
    if not raw_reply:
        # 有些兼容接口不支持流式，退回一次性请求
        return explain_question(
            cfg, type_name=type_name, body=body, options=options,
            context_text=context_text, image_bytes=image_bytes,
            image_mime=image_mime, problem_id=problem_id,
            use_cache=use_cache, post_fn=post_fn)
    suggested, reason, est_minutes = extract_answer_and_reason(raw_reply)
    confidence = extract_confidence(raw_reply)
    if problem_id:
        aicache.put(str(problem_id), suggested=suggested, explanation=reason,
                    model=model, h=aicache.body_hash(body, options),
                    est_minutes=est_minutes, confidence=confidence)
    return {
        'ok': True,
        'suggested': suggested,
        'explanation': reason,
        'raw': raw_reply,
        'model': model,
        'protocol': proto,
        'estMinutes': est_minutes,
        'confidence': confidence,
    }


_PLACEHOLDER_REF_RE = re.compile(
    r'^(?:答案略|略|无|无标准答案|见教材|参考教材|言之有理即可|酌情给分|开放题|开放性题目|自主作答)[。！!.\s]*$'
)

# 防 AI 自爆 / 拒答元话语拦截（精准匹配第一人称露馅、英文自爆与拒答，不误杀人工智能课程学术作答）
_SKIP_TOKEN_RE = re.compile(r'\[\[\s*SKIP\s*\]\]|^\s*\[?\s*SKIP\s*\]?\s*$', re.IGNORECASE)
_AI_SELF_EXPOSE_RE = re.compile(
    r'(?:'
    r'我(?:是|只是|并非|不是)\s*(?:一个|一名|一位)?\s*(?:AI|人工智能|大语言模型|语言模型|大模型|智能助手|聊天机器人|机器|程序)'
    r'|我是由.{0,18}(?:开发|训练|构建)'
    r'|作为\s*(?:一个|一名|一位)?\s*(?:AI|人工智能|大语言模型|语言模型|大模型|智能助手|聊天机器人)'
    r'|作为课堂简答题'
    r'|(?:AI|人工智能)\s*(?:不具备|没有性取向|没有性别)'
    r'|这个问题不适用于我'
    r'|我没有(?:个人|真实|自己的)?(?:感情|情感|隐私|生活|座位|经历|身体|性取向|性别)'
    r'|(?:抱歉|对不起)[，,、\s]*(?:我)?(?:无法|不能|不便)'
    r'|我(?:无法|不能|没办法)(?:得知|知道|获取|确认|查看|回答|代答|替你)'
    r'|\b(?:as an ai|i am an ai|i\'m an ai|ai language model|large language model)\b'
    r')',
    re.IGNORECASE,
)


_LATEX_SYMBOLS = {
    # 希腊字母（大小写）
    'Phi': 'Φ', 'phi': 'φ', 'varphi': 'φ',
    'Alpha': 'Α', 'alpha': 'α', 'Beta': 'Β', 'beta': 'β',
    'Gamma': 'Γ', 'gamma': 'γ', 'Delta': 'Δ', 'delta': 'δ',
    'epsilon': 'ε', 'varepsilon': 'ε', 'zeta': 'ζ', 'eta': 'η',
    'Theta': 'Θ', 'theta': 'θ', 'vartheta': 'θ', 'iota': 'ι',
    'kappa': 'κ', 'Lambda': 'Λ', 'lambda': 'λ', 'mu': 'μ',
    'nu': 'ν', 'Xi': 'Ξ', 'xi': 'ξ', 'Pi': 'Π', 'pi': 'π',
    'rho': 'ρ', 'varrho': 'ρ', 'Sigma': 'Σ', 'sigma': 'σ', 'varsigma': 'σ',
    'tau': 'τ', 'Upsilon': 'Υ', 'upsilon': 'υ', 'chi': 'χ',
    'Psi': 'Ψ', 'psi': 'ψ', 'Omega': 'Ω', 'omega': 'ω',
    # 运算 / 关系 / 集合 / 逻辑 / 微积分符号
    'approx': '≈', 'le': '≤', 'leq': '≤', 'leqslant': '≤',
    'ge': '≥', 'geq': '≥', 'geqslant': '≥', 'ne': '≠', 'neq': '≠',
    'equiv': '≡', 'sim': '~', 'simeq': '≃', 'cong': '≅', 'propto': '∝',
    'pm': '±', 'mp': '∓', 'times': '×', 'div': '÷', 'cdot': '·', 'ast': '*',
    'infty': '∞', 'partial': '∂', 'nabla': '∇',
    'sum': '∑', 'prod': '∏', 'int': '∫', 'iint': '∬', 'oint': '∮',
    'to': '→', 'rightarrow': '→', 'leftarrow': '←', 'leftrightarrow': '↔',
    'Rightarrow': '⇒', 'implies': '⇒', 'Leftarrow': '⇐', 'Leftrightarrow': '⇔', 'iff': '⇔',
    'in': '∈', 'notin': '∉', 'subset': '⊂', 'subseteq': '⊆', 'supset': '⊃', 'supseteq': '⊇',
    'cup': '∪', 'cap': '∩', 'emptyset': '∅', 'varnothing': '∅',
    'forall': '∀', 'exists': '∃', 'neg': '¬', 'land': '∧', 'lor': '∨',
    'therefore': '∴', 'because': '∵', 'angle': '∠', 'perp': '⊥', 'parallel': '∥',
    'circ': '°', 'degree': '°', 'prime': '′',
    'ldots': '…', 'cdots': '…', 'dots': '…',
    'sin': 'sin', 'cos': 'cos', 'tan': 'tan', 'cot': 'cot',
    'sinh': 'sinh', 'cosh': 'cosh', 'tanh': 'tanh',
    'sec': 'sec', 'csc': 'csc', 'arcsin': 'arcsin', 'arccos': 'arccos', 'arctan': 'arctan',
    'ln': 'ln', 'log': 'log', 'exp': 'exp', 'lim': 'lim', 'max': 'max', 'min': 'min',
    'det': 'det', 'mod': 'mod', 'bmod': 'mod', 'pmod': 'mod',
    'ni': '∋', 'langle': '⟨', 'rangle': '⟩', 'lceil': '⌈', 'rceil': '⌉', 'lfloor': '⌊', 'rfloor': '⌋',
    'top': '⊤', 'bot': '⊥', 'triangle': '△',
    'nleq': '≰', 'ngeq': '≱', 'nless': '≮', 'ngtr': '≯',
    'nsim': '≁', 'ncong': '≇', 'nparallel': '∦', 'nmid': '∤',
    'nleftarrow': '↚', 'nrightarrow': '↛', 'nLeftarrow': '⇍', 'nRightarrow': '⇏',
    'flat': '♭', 'natural': '♮', 'sharp': '♯',
}

_LATEX_STRUCT_CMDS = frozenset({
    'frac', 'dfrac', 'tfrac', 'sqrt', 'binom', 'dbinom', 'tbinom',
    'bar', 'overline', 'hat', 'tilde', 'vec',
    'boxed', 'not', 'begin', 'end', 'boldsymbol', 'bm', 'color',
    'left', 'right', 'big', 'Big', 'bigg', 'Bigg', 'bigl', 'bigr', 'Bigl', 'Bigr',
    'displaystyle', 'textstyle', 'limits', 'nolimits',
    'text', 'textrm', 'textbf', 'textit', 'mathrm', 'mathbf', 'mathit', 'mathbb',
    'mathcal', 'mathsf', 'mathtt', 'operatorname', 'quad', 'qquad',
})
_ALL_LATEX_CMDS = frozenset(_LATEX_SYMBOLS.keys()) | _LATEX_STRUCT_CMDS

_VISION_ERR_RE = re.compile(
    r'image|vision|multimodal|media|picture|image_url|inline_data|content_part|'
    r'图片|视觉|多模态|看图|不支持图',
    re.IGNORECASE,
)


def _is_vision_rejection(code: int, msg: str, kind: str) -> bool:
    if kind == 'vision_unsupported':
        return True
    if code in (400, 415, 422) and _VISION_ERR_RE.search(str(msg or '')):
        return True
    return False

_LATEX_CMD_RE = re.compile(
    r'\\(' + '|'.join(sorted(_LATEX_SYMBOLS.keys(), key=len, reverse=True)) + r')(?![A-Za-z])'
)
_LATEX_NOOP_RE = re.compile(
    r'\\(?:left|right|big|Big|bigg|Bigg|bigl|bigr|Bigl|Bigr|displaystyle|textstyle|limits|nolimits)(?![A-Za-z])'
)
_LATEX_WRAP_RE = re.compile(
    r'\\(?:text|textrm|textbf|textit|mathrm|mathbf|mathit|mathbb|mathcal|mathsf|mathtt|operatorname|boxed|boldsymbol|bm)\s*\{([^{}]*)\}'
)


def _read_braced(s: str, pos: int) -> tuple[str, int] | None:
    """从 pos 处跳过空白并读取一组平衡花括号 {...} 内的文本，返回 (内容, 结束下标)。"""
    n = len(s)
    while pos < n and s[pos] in ' \t':
        pos += 1
    if pos >= n or s[pos] != '{':
        return None
    depth = 0
    start = pos + 1
    i = pos
    while i < n:
        ch = s[i]
        if ch == '\\' and i + 1 < n:
            i += 2
            continue
        if ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        i += 1
    return None


def _needs_frac_parens(expr: str) -> bool:
    """仅当表达式在最外层（括号深度为 0）含二元运算符或空白时加括号，避免 (a)+(b)/c 歧义。"""
    t = expr.strip()
    if not t:
        return False
    depth = 0
    for i, ch in enumerate(t):
        if ch in '([{':
            depth += 1
        elif ch in ')]}':
            depth = max(0, depth - 1)
        elif depth == 0 and i > 0 and ch in '+-*/×÷ \t':
            return True
    return False


def _replace_latex_frac_sqrt(s: str) -> str:
    """把嵌套的 \\frac{a}{b}、\\sqrt{x}、\\binom{n}{k} 与 \\bar/\\overline/\\hat/\\tilde/\\vec 展开成自然纯文本。"""
    for _ in range(12):
        changed = False
        # \frac / \dfrac / \tfrac
        m = re.search(r'\\[dt]?frac(?![A-Za-z])', s)
        if m:
            a_res = _read_braced(s, m.end())
            if a_res:
                b_res = _read_braced(s, a_res[1])
                if b_res:
                    a_txt = a_res[0].strip()
                    b_txt = b_res[0].strip()
                    a_out = f'({a_txt})' if _needs_frac_parens(a_txt) else a_txt
                    b_out = f'({b_txt})' if _needs_frac_parens(b_txt) else b_txt
                    s = s[:m.start()] + f'{a_out}/{b_out}' + s[b_res[1]:]
                    changed = True
        # \binom{n}{k} -> C(n,k)
        mb = re.search(r'\\[dt]?binom(?![A-Za-z])', s)
        if mb:
            n_res = _read_braced(s, mb.end())
            if n_res:
                k_res = _read_braced(s, n_res[1])
                if k_res:
                    s = s[:mb.start()] + f'C({n_res[0].strip()},{k_res[0].strip()})' + s[k_res[1]:]
                    changed = True
        # \sqrt[n]{x} 或 \sqrt{x}
        ms = re.search(r'\\sqrt(?:\[([^\[\]]+)\])?(?![A-Za-z])', s)
        if ms:
            x_res = _read_braced(s, ms.end())
            if x_res:
                inner = x_res[0].strip()
                root_n = (ms.group(1) or '').strip()
                if root_n and root_n != '2':
                    base = f'({inner})' if len(inner) > 1 else inner
                    rep = f'{base}^(1/{root_n})'
                else:
                    rep = f'√({inner})' if len(inner) > 1 and not re.match(r'^\w+$', inner) else f'√{inner}'
                s = s[:ms.start()] + rep + s[x_res[1]:]
                changed = True
        # \bar{X} / \overline{X} / \hat{X} / \tilde{X} / \vec{X}
        md = re.search(r'\\(bar|overline|hat|tilde|vec)(?![A-Za-z])', s)
        if md:
            d_res = _read_braced(s, md.end())
            if d_res:
                inner = _LATEX_CMD_RE.sub(lambda mm: _LATEX_SYMBOLS[mm.group(1)], d_res[0].strip())
                cmd = md.group(1)
                if cmd == 'vec':
                    rep = inner
                else:
                    comb = {'hat': '\u0302', 'tilde': '\u0303'}.get(cmd, '\u0304')
                    rep = (inner + comb) if len(inner) == 1 else ''.join(ch + comb if ch.strip() else ch for ch in inner)
                s = s[:md.start()] + rep + s[d_res[1]:]
                changed = True
        if not changed:
            break
    return s


def _escape_json_latex_backslashes(raw_arr: str) -> str:
    """扫描 JSON 字符串字面量，将漏双转义的 LaTeX 命令反斜杠补为 \\\\，彻底避免 \\tan/\\frac/\\beta 被吞成控制字符或报 Invalid escape。"""
    out: list[str] = []
    in_str = False
    i = 0
    n = len(raw_arr)
    while i < n:
        ch = raw_arr[i]
        if not in_str:
            out.append(ch)
            if ch == '"':
                in_str = True
            i += 1
            continue
        if ch == '"':
            out.append(ch)
            in_str = False
            i += 1
            continue
        if ch != '\\':
            out.append(ch)
            i += 1
            continue
        if i + 1 >= n:
            out.append('\\\\')
            i += 1
            continue
        nxt = raw_arr[i + 1]
        # 合法的双反斜杠、引号、斜杠原样保留
        if nxt in ('\\', '"', '/'):
            out.append(ch)
            out.append(nxt)
            i += 2
            continue
        # 合法的 \uXXXX Unicode 转义原样保留
        if nxt == 'u' and i + 5 < n and all(c in '0123456789abcdefABCDEF' for c in raw_arr[i + 2:i + 6]):
            out.append(raw_arr[i:i + 6])
            i += 6
            continue
        if nxt.isalpha():
            j = i + 1
            while j < n and raw_arr[j].isalpha():
                j += 1
            word = raw_arr[i + 1:j]
            # 命中完整 LaTeX 命令表，或首字母本身就不是合法 JSON 转义字符（bfnrt）：补双反斜杠
            if word in _ALL_LATEX_CMDS or nxt not in 'bfnrt':
                out.append('\\\\')
                out.append(word)
                i = j
                continue
            # 否则保留标准 JSON 转义（\b \f \n \r \t）
            out.append(ch)
            out.append(nxt)
            i += 2
            continue
        # 其他非字母（\{ \} \( \) \[ \] \% \, \; \! \ ）在 JSON 中一律非法，补双反斜杠
        out.append('\\\\')
        out.append(nxt)
        i += 2
    return ''.join(out)


def _safe_loads_json_array(raw_arr: str) -> list | None:
    """解析 AI 输出的 JSON 字符串数组；兼容模型漏双转义 LaTeX 反斜杠（如 ["\\tan(1)", "\\Phi(1)", "\\frac{1}{2}"]）。"""
    fixed = _escape_json_latex_backslashes(raw_arr)
    for cand in (fixed, raw_arr):
        try:
            obj = json.loads(cand)
            if isinstance(obj, list):
                return obj
        except ValueError:
            continue
    return None


def _extract_json_array(raw: str, expected_len: int = 0) -> list | None:
    """从 AI 回复中稳健提取 JSON 数组，避免贪婪正则被前缀/后缀中的方括号（如 [注]）干扰。"""
    direct = _safe_loads_json_array(raw)
    if isinstance(direct, list):
        return direct
    decoder = json.JSONDecoder()
    found: list[list] = []
    pos = 0
    while True:
        idx = raw.find('[', pos)
        if idx < 0:
            break
        sub = raw[idx:]
        matched = None
        for cand in (_escape_json_latex_backslashes(sub), sub):
            try:
                obj, _ = decoder.raw_decode(cand)
                if isinstance(obj, list):
                    matched = obj
                    break
            except ValueError:
                continue
        if matched is not None:
            if expected_len and len(matched) == expected_len:
                return matched
            found.append(matched)
        pos = idx + 1
    return found[-1] if found else None


def clean_math_latex(text: str) -> str:
    """将 AI 输出中的 LaTeX 公式（如 $\\Phi(1)$、\\frac{1}{2}、\\le）转成自然 Unicode 纯文本（Φ(1)、1/2、≤）。

    学习通简答/填空输入框是纯文本，不渲染 LaTeX；同时小心保留正常代码、货币金额（如 $100）和中文标点。
    """
    s = str(text or '')
    if not s:
        return ''
    # 无任何 LaTeX 特征直接原样返回，零副作用
    if '\\' not in s and '$' not in s and '^{' not in s and '_{' not in s:
        return s
    # 1) 剥离 \(...\)、\[...\]、$$...$$ 与行内 $...$（避开 $100元 和 $200元 这类价格写法）
    s = re.sub(r'\\\(([\s\S]*?)\\\)', r'\1', s)
    s = re.sub(r'\\\[([\s\S]*?)\\\]', r'\1', s)
    s = re.sub(r'\$\$([\s\S]*?)\$\$', r'\1', s)

    def _unwrap_inline_dollar(m):
        inner = m.group(1)
        # 含中文且不含反斜杠时，极可能是两处价格 $100元 和 $200元 误配对，原样保留
        if '\\' not in inner and re.search(r'[\u4e00-\u9fff]', inner):
            return m.group(0)
        return inner

    s = re.sub(
        r'\$(?!\s)([^$\r\n]+?)(?<!\s)\$(?![A-Za-z0-9_])',
        _unwrap_inline_dollar,
        s,
    )
    # 2) 剥离缩放/排版控制符与 \text{...}/\mathrm{...} 包裹
    s = _LATEX_NOOP_RE.sub('', s)
    s = re.sub(r'\\(?:quad|qquad|[,;!])\s*', ' ', s)
    s = s.replace(r'\ ', ' ')
    for _ in range(4):
        nxt = _LATEX_WRAP_RE.sub(r'\1', s)
        if nxt == s:
            break
        s = nxt
    # 3) 处理 \frac 和 \sqrt
    s = _replace_latex_frac_sqrt(s)
    # 4) 处理常见转义符号（\{ \} \%）、\not= 与希腊字母/数学运算符
    s = s.replace(r'\{', '{').replace(r'\}', '}').replace(r'\%', '%')
    s = re.sub(r'\\not\s*=', '≠', s)
    s = re.sub(r'\^\s*\\circ(?![A-Za-z])', '°', s)
    s = _LATEX_CMD_RE.sub(lambda m: _LATEX_SYMBOLS[m.group(1)], s)
    # 5) 清理单段上/下标花括号：x^{2} -> x^2、e^{-\lambda} -> e^(-λ)、X_{1} -> X_1
    def _clean_script(m):
        op, body = m.group(1), m.group(2).strip()
        if not body:
            return ''
        if re.match(r'^[A-Za-z0-9.]+$', body):
            return f'{op}{body}'
        return f'{op}({body})'
    s = re.sub(r'([_^])\{([^{}]+)\}', _clean_script, s)
    # 6) 收敛函数名与左括号间多余空格（如 "Φ (1)" -> "Φ(1)"）和连续空格
    s = re.sub(r'([ΦφΨψΓΔΘΛΞΠΣΩ])\s+\(', r'\1(', s)
    s = re.sub(r'[ \t]{2,}', ' ', s)
    return s.strip()


def answer_subjective(cfg: dict | None, *,
                      question: str,
                      reference: str = '',
                      course_name: str = '',
                      image_bytes: bytes | None = None,
                      image_mime: str = 'image/jpeg',
                      extra_images: list[tuple[bytes, str]] | None = None,
                      post_fn=_post_json) -> dict:
    """学习通简答题专用：未配置 AI 直接返回 config 错误；支持附带题干图片识图作答。"""
    if not is_configured(cfg):
        return error_result('config', '未配置 AI 接口或 API Key')
    q_txt = str(question or '').strip()
    ref_txt = str(reference or '').strip()
    if ref_txt and _PLACEHOLDER_REF_RE.match(ref_txt):
        ref_txt = ''
    has_img = bool(image_bytes or extra_images)
    if not q_txt and not ref_txt and not has_img:
        return error_result('bad_request', '简答题题干为空')

    proto = normalize_protocol((cfg or {}).get('protocol'))
    effort = normalize_effort((cfg or {}).get('reasoningEffort'))
    base = str((cfg or {}).get('baseUrl') or '').strip()
    model = str((cfg or {}).get('model') or '').strip()
    key = str((cfg or {}).get('apiKey') or '').strip()
    url = _endpoint(base, proto, model)

    sys_prompt = (
        '你是正在上大学课程的普通学生，需要完成随堂简答题。'
        '请直接输出作答正文：严禁自称AI、人工智能、大模型或助手，严禁输出任何开场白、免责声明、'
        '“作为课堂简答题/可以回答”等元话语、Markdown 标题或代码块，'
        '不要用“答：”开头，语言自然简洁，1 到 3 句话讲清要点即可。'
        '严禁使用任何 LaTeX 语法或 $...$、\\(...\\) 等公式定界符；所有数学符号必须直接写标准 Unicode 纯文本'
        '（例如写 Φ(1)、≤、≥、≈、±、×、∞、π、μ、σ、λ、1/2、x^2，绝不写 \\Phi(1)、\\le、\\frac{1}{2}）。'
        '如果题目附带了图片（含公式、图表或题干截图），请结合图片与文字完整理解题意后再作答。'
        '如果题目询问学生个人情况/隐私、课堂现场实时信息（如座位、小组分工、刚才老师口述内容），'
        '或无法以普通学生身份合理作答，请只输出 [[SKIP]]，不要编造或解释。'
    )
    parts = []
    if course_name:
        parts.append(f'【课程】{course_name}')
    if q_txt:
        parts.append(f'【简答题】{q_txt[:1500]}')
    elif has_img:
        parts.append('【简答题】题干见附带图片，请识别图片中的公式/文字并直接作答。')
    if ref_txt:
        parts.append(f'【参考要点】{ref_txt[:1200]}')
        parts.append('请保留核心要点，用自然的学生作答口吻适当换种表述写出答案。')
    else:
        parts.append('请直接给出简洁准确的作答正文；若无法以学生身份合理作答则只输出 [[SKIP]]。')

    payload = _build_payload(
        proto,
        model=model,
        system_prompt=sys_prompt,
        prompt_text='\n'.join(parts),
        image_bytes=image_bytes,
        image_mime=image_mime or 'image/jpeg',
        extra_images=extra_images,
        max_tokens=1024,
        temperature=0.4,
        reasoning_effort=effort,
    )
    code, resp, err = _call_post_retry(post_fn, url, key, payload, timeout=45, protocol=proto)
    if err or code != 200:
        msg = err or f'AI 接口返回 HTTP {code}'
        kind = classify_error(code, msg)
        if has_img and _is_vision_rejection(code, msg, kind):
            kind = 'vision_unsupported'
        return error_result(kind, msg, model=model, protocol=proto)
    ans = str(_extract_reply(proto, resp) or '').strip()
    ans = re.sub(r'^```[a-zA-Z]*\s*|\s*```$', '', ans).strip()
    ans = re.sub(r'^(?:答|参考答案|作答)[:：]\s*', '', ans).strip()
    ans = clean_math_latex(ans)
    if not ans:
        return error_result('empty', 'AI 返回内容为空', model=model, protocol=proto)
    if _SKIP_TOKEN_RE.search(ans):
        return error_result('skip', '题目涉及个人情况或现场信息，AI 已主动跳过', model=model, protocol=proto)
    if _AI_SELF_EXPOSE_RE.search(ans):
        return error_result('unsafe_reply', 'AI 回复疑似暴露身份或拒答，已拦截防误交', model=model, protocol=proto)
    return {'ok': True, 'answer': ans[:1200], 'model': model, 'protocol': proto}


def answer_fill_blanks(cfg: dict | None, *,
                       question: str,
                       blank_count: int = 1,
                       reference_blanks: list[str] | None = None,
                       course_name: str = '',
                       image_bytes: bytes | None = None,
                       image_mime: str = 'image/jpeg',
                       extra_images: list[tuple[bytes, str]] | None = None,
                       post_fn=_post_json) -> dict:
    """学习通填空题专用：按空位数量严格返回 JSON 数组，支持附带题干图片识图、防自爆与 [[SKIP]] 跳过。"""
    if not is_configured(cfg):
        return error_result('config', '未配置 AI 接口或 API Key')
    n = max(1, min(int(blank_count or 1), 20))
    q_txt = str(question or '').strip()
    refs = [
        ('' if x is None else str(x)).replace('\xa0', ' ').strip()
        for x in (reference_blanks or [])
    ]
    refs = ['' if _PLACEHOLDER_REF_RE.match(x) else x for x in refs]
    has_img = bool(image_bytes or extra_images)
    if not q_txt and not any(refs) and not has_img:
        return error_result('bad_request', '填空题题干为空')

    proto = normalize_protocol((cfg or {}).get('protocol'))
    effort = normalize_effort((cfg or {}).get('reasoningEffort'))
    base = str((cfg or {}).get('baseUrl') or '').strip()
    model = str((cfg or {}).get('model') or '').strip()
    key = str((cfg or {}).get('apiKey') or '').strip()
    url = _endpoint(base, proto, model)

    sys_prompt = (
        '你是正在上大学课程的学生，需要完成随堂填空题。'
        f'本题共有 {n} 个空，请严格只输出一个 JSON 字符串数组，长度必须恰好为 {n}，'
        '按顺序对应第 1 空到第 N 空的简短精准答案（例如 ["0.42"] 或 ["Φ(1)", "1/2"]）。'
        '不要输出任何解释、标号、前缀或 Markdown 代码块；不要包含多余空格。'
        '严禁使用任何 LaTeX 语法或 $...$ 定界符；数学符号一律直接用标准 Unicode 纯文本'
        '（如 Φ(1)、≤、≥、≈、±、∞、π、μ、σ、λ、1/2、√2，绝不写 \\Phi(1)、\\frac{1}{2}）。'
        '如果题目附带了图片（含数学公式、电路图或题干截图），请仔细识别图片内容并结合文字作答。'
        '如果题目缺少关键条件（如课堂口述内容、个人信息或看不清的公式），'
        '或你无法确定全部空的准确答案，请只输出 [[SKIP]]，不要编造。'
    )
    parts = []
    if course_name:
        parts.append(f'【课程】{course_name}')
    if q_txt:
        parts.append(f'【填空题（共 {n} 空）】{q_txt[:1500]}')
    elif has_img:
        parts.append(f'【填空题（共 {n} 空）】题干见附带图片，请识别图片中的公式/文字并按顺序填写全部 {n} 个空。')
    if any(refs):
        parts.append('【已有参考线索】' + json.dumps(refs[:n], ensure_ascii=False))
    parts.append(f'请严格输出长度为 {n} 的 JSON 字符串数组；若无法确定请只输出 [[SKIP]]。')

    payload = _build_payload(
        proto,
        model=model,
        system_prompt=sys_prompt,
        prompt_text='\n'.join(parts),
        image_bytes=image_bytes,
        image_mime=image_mime or 'image/jpeg',
        extra_images=extra_images,
        max_tokens=512,
        temperature=0.1,
        reasoning_effort=effort,
    )
    code, resp, err = _call_post_retry(post_fn, url, key, payload, timeout=45, protocol=proto)
    if err or code != 200:
        msg = err or f'AI 接口返回 HTTP {code}'
        kind = classify_error(code, msg)
        if has_img and _is_vision_rejection(code, msg, kind):
            kind = 'vision_unsupported'
        return error_result(kind, msg, model=model, protocol=proto)
    raw = str(_extract_reply(proto, resp) or '').strip()
    raw = re.sub(r'^```[a-zA-Z]*\s*|\s*```$', '', raw).strip()
    if not raw:
        return error_result('empty', 'AI 返回内容为空', model=model, protocol=proto)
    if _SKIP_TOKEN_RE.search(raw):
        return error_result('skip', '填空题缺少条件或无法确定，AI 已主动跳过', model=model, protocol=proto)
    if _AI_SELF_EXPOSE_RE.search(raw):
        return error_result('unsafe_reply', 'AI 回复疑似暴露身份或拒答，已拦截防误交', model=model, protocol=proto)

    parsed: list[str] | None = None
    obj = _extract_json_array(raw, expected_len=n)
    if isinstance(obj, list):
        parsed = [('' if x is None else str(x)).replace('\xa0', ' ').strip() for x in obj]
    if parsed is None:
        if n == 1:
            one = re.sub(r'^(?:答案|参考答案|第1空)[:：]\s*', '', raw).strip().strip('"\' ')
            parsed = [one.replace('\xa0', ' ').strip()]
        else:
            lines = [
                re.sub(r'^(?:第?\s*\d+\s*空?[.、:：\s]+)', '', ln.strip())
                for ln in raw.splitlines()
                if ln.strip()
            ]
            if len(lines) == n:
                parsed = [ln.replace('\xa0', ' ').strip() for ln in lines]

    if not parsed or len(parsed) != n or not all(parsed):
        return error_result(
            'bad_reply',
            f'AI 返回空位数量不匹配（期望 {n} 空）',
            model=model,
            protocol=proto,
        )
    for item in parsed:
        if _SKIP_TOKEN_RE.search(item) or _AI_SELF_EXPOSE_RE.search(item) or _PLACEHOLDER_REF_RE.match(item):
            return error_result('unsafe_reply', 'AI 填空答案含占位或拒答内容，已拦截防误交', model=model, protocol=proto)
    cleaned_blanks = [clean_math_latex(x)[:300] for x in parsed]
    if not all(cleaned_blanks):
        return error_result('bad_reply', 'AI 填空答案清洗后为空', model=model, protocol=proto)
    return {'ok': True, 'blanks': cleaned_blanks, 'model': model, 'protocol': proto}
