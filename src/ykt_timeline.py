"""ykt_timeline.py —— 雨课堂答题结果归一化、时间线解析与 WebSocket 拉题。

从 `src/yktapi.py` 拆出的纯解析与 WS 拉题层，`src/yktapi.py` 保持全部符号兼容导出。
"""
from __future__ import annotations

import base64
import json
import re
import time

import yktcore as core
from yktcore import log

SERVER = core.SERVER
TYPE_NAME = {1: '单选', 2: '多选', 3: '填空', 4: '判断', 5: '主观'}


def _split_multi(s: str, keep_empty: bool = False):
    # 分隔符：半角逗号/分号/竖线/空白，以及全角逗号、中文分号、中文顿号。
    # 顿号（、）必须在内：多选答案最常见的手写形态就是「A、B、C」，
    # 少了它整串会被当成单个选项提交，服务端按集合收就变成错答。
    return re.split(r'[,，、|；; \n\r\t]+', s)


def normalize_result(problem_type: int, text: str):
    """用户在一行里填的东西 -> 雨课堂要的结构。

    1 单选 / 4 判断: ["A"] / ["B"]（大写）
    2 多选:          ["A","B"]（排序去重，服务端按集合收）
    3 填空:          ["空1","空2"]（单空也必须是数组）
    5 主观:          {content, pics:[{pic,thumb}], videos:[]}
    """
    s = (text or '').strip()
    if problem_type == 2:
        seen = []
        for piece in _split_multi(s):
            p = piece.strip().upper()
            if p and p not in seen:
                seen.append(p)
        seen.sort()
        return seen
    if problem_type == 3:
        arr = [p.strip() for p in _split_multi(s, keep_empty=False)]
        return arr or [s]
    if problem_type == 5:
        return {'content': s, 'pics': [{'pic': '', 'thumb': ''}], 'videos': []}
    # 单选(1) / 判断(4)：服务端同样要 **JSON 数组**，不是裸字符串。
    # 2026-12-10 实测：result 传 "B" → HTTP 500，body 是
    #   class java.lang.String cannot be cast to io.vertx.core.json.JsonArray
    # 改成 ["B"] → HTTP 200（code 50028 已作答，说明格式被接受）。
    return [s.upper()]


def norm_dt(dt: int, fallback: int) -> int:
    """作答时间统一成**毫秒**。

    2026-12-10 用官方网页版抓包确认（HAR，POST /api/v3/lesson/problem/answer
    返回 200）：请求体里的 dt 是 13 位毫秒时间戳，且等于**提交那一刻**：

        "dt": 1796883795670   → 2026-12-10 14:23:15.670

    以前这里把毫秒 //= 1000 折成秒再发，服务端格式校验不过，直接 HTTP 400
    —— 这就是「提交和补交通道都用不了」的根因。
    """
    dt = int(dt or 0)
    if dt <= 0:
        dt = int(fallback or 0)
    if dt <= 0:
        return 0
    # 秒级（10 位）补成毫秒；已经是毫秒（13 位）就原样保留。
    if dt < 10_000_000_000:
        dt *= 1000
    return dt


def now_dt_ms() -> int:
    """当前时刻的毫秒时间戳——答题请求的 dt 就该是这个。"""
    return int(time.time() * 1000)


def is_already_answered(code: int | None, raw: str) -> bool:
    """雨课堂用 50028；各端文案不同，所以码和文案都看。"""
    if code == 50028:
        return True
    if not raw:
        return False
    up = raw.upper()
    return ('ALREADY_ANSWERED' in up or 'ALREADY' in up
            or '已作答' in raw or '已提交' in raw)


def _cookie_from_body(body: str) -> str:
    """少数情况下服务端把 sessionid 放 data 里而不是 Set-Cookie。"""
    d = core.jdata(body)
    if not isinstance(d, dict):
        return ''
    parts = []
    for k in ('sessionid', 'csrftoken'):
        v = core.js(d, k)
        if v:
            parts.append(f'{k}={v}')
    return '; '.join(parts)


def _num(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return 0


def _truthy(v) -> bool:
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ('true', '1', 'yes')


def _norm_id(s) -> str:
    if not s:
        return ''
    s = str(s).strip()
    if s.lower().startswith('prob-'):
        s = s[5:]
    return s


def _probelm_id_from(t: dict) -> str:
    p = t.get('problem')
    if isinstance(p, dict):
        for k in ('id', 'prob', 'problemId', 'problemid'):
            if p.get(k):
                return str(p[k])
    return ''


def parse_timeline(items: list) -> list[dict]:
    """timeline / unlockedproblem 里的条目 -> 题目列表。

    解析规则照抄客户端：题目类事件带 prob/problemid/problemId/problem；
    收题事件（problemfinished 等）标记 closed；extendtime 累加延时。
    """
    extend: dict[str, list[int]] = {}
    closed: set[str] = set()
    out: list[dict] = []
    seen: set[str] = set()

    for t in items:
        if not isinstance(t, dict):
            continue
        op = str(t.get('op') or t.get('type') or '')
        pid = _norm_id(t.get('prob') or t.get('problemid') or t.get('problemId') or _probelm_id_from(t))
        if op == 'extendtime' and pid:
            box = extend.setdefault(pid, [0, 0])
            ex, lim = _num(t.get('extend')), _num(t.get('limit'))
            if ex > 0:
                box[0] += ex
            if lim > 0:
                box[1] = lim
            continue
        if op in ('problemfinished', 'closeproblem', 'problemoff', 'finishproblem',
                  'stopproblem', 'problemstop', 'close_problem') and pid:
            closed.add(pid)

    close_ops = ('problemfinished', 'closeproblem', 'problemoff', 'finishproblem',
                 'stopproblem', 'problemstop', 'close_problem')

    for t in items:
        if not isinstance(t, dict):
            continue
        typ = str(t.get('type') or t.get('op') or '')
        # extendtime / 收题事件本身不是题目：它们只是修改别的题目的属性，
        # 放进去会凭空多出一条"类型1 dt=0"的假题，还会把真题的 id 占掉。
        if typ == 'extendtime' or typ in close_ops:
            continue
        is_problem = (typ in ('problem', 'unlockproblem')
                      or t.get('prob') is not None or t.get('problemid') is not None
                      or t.get('problemId') is not None)
        if not is_problem:
            continue
        pid = _norm_id(t.get('prob') or t.get('problemid') or t.get('problemId')
                       or t.get('id') or _probelm_id_from(t))
        if not pid or pid in seen:
            continue
        seen.add(pid)

        inner = t.get('problem') if isinstance(t.get('problem'), dict) else None
        # 题型字段可能出现在三个地方：
        #   1) 顶层 problemType / problemtype / problem_type（最常见）
        #   2) problem 子对象里的 problemType / type
        #   3) 顶层 type **且值是数字**——unlockedproblem 这类条目会把题型
        #      直接放在 type 上（'problem'/'slide' 这种事件名则是字符串）
        # 以前只看 1、2，第 3 种会解析成 0，兜底 `or 1` 变成"单选"，多选题
        # 就被按单选渲染、按单选提交（result 传字符串而不是数组）→ 服务端 500。
        _pt = (t.get('problemType') or t.get('problemtype') or t.get('problem_type')
               or (inner or {}).get('problemType') or (inner or {}).get('problemtype')
               or (inner or {}).get('type'))
        if _pt is None:
            _tp = t.get('type')
            if isinstance(_tp, (int, float)) or (isinstance(_tp, str) and _tp.isdigit()):
                _pt = _tp
        ptype = _num(_pt) or 1
        dt = _num(t.get('dt'))
        if dt > 10_000_000_000:
            dt //= 1000
        si = _num(t.get('si'))
        ex = extend.get(pid, [0, 0])

        lim = _num(t.get('limit')) or _num(t.get('timelimit'))
        if not lim and inner:
            lim = _num(inner.get('limit') or inner.get('timelimit'))
        if not lim:
            lim = ex[1]

        is_closed = (pid in closed or _truthy(t.get('isClosed'))
                     or _truthy((inner or {}).get('isClosed')))
        answered = _truthy(t.get('isAnswered') or t.get('is_answered') or t.get('has_answered'))
        if not answered and inner:
            answered = _truthy(inner.get('isAnswered') or inner.get('is_answered')
                               or inner.get('has_answered'))
        if not answered:
            ua = t.get('user_answer') or t.get('userAnswer')
            if ua is None and inner:
                ua = inner.get('user_answer')
            s = '' if ua is None else str(ua).strip()
            answered = bool(s) and s not in ('null', '[]')

        out.append({
            'problemId': pid,
            'problemType': ptype,
            'typeName': TYPE_NAME.get(ptype, f'类型{ptype}'),
            'dt': dt,
            'index': si - 1 if si > 0 else -1,
            'closed': is_closed,
            'answered': answered,
            'unlimited': lim < 0,
            'extendSec': ex[0],
            'limitSec': 0 if lim < 0 else lim,
        })
    out.sort(key=lambda q: (q['index'] < 0, q['index'], q['dt']))
    return out


def user_id_from_cookie(cookie: str) -> int:
    """从 sessionid 里的 JWT 解 user_id；解不出返回 0（hello 的 userid 不严格）。"""
    for part in (cookie or '').split(';'):
        k, _, v = part.strip().partition('=')
        if k.strip() != 'sessionid' or v.count('.') != 2:
            continue
        body = v.split('.')[1]
        body += '=' * (-len(body) % 4)
        try:
            data = json.loads(base64.urlsafe_b64decode(body).decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            continue
        for key in ('user_id', 'userId', 'uid', 'id'):
            n = _num(data.get(key))
            if n > 0:
                return n
    return 0


def _ws_endpoint() -> str:
    return SERVER.replace('https://', 'wss://').replace('http://', 'ws://') + '/wsapp/'


def fetch_questions(lesson_id: str, lesson_token: str, user_id: int = 0,
                    cookie: str = '', wait: float = 12.0) -> tuple[list[dict], str, int]:
    """连一次网关，收 hello 回包里的 timeline / unlockedproblem，解析成题目。

    返回 (题目列表, 错误说明, 当前放映页 si)。同步阻塞，调用方放后台线程。
    si 是 1-based 的 slide 序号（0 表示没拿到），老师翻页后会变，用它过滤
    「已经讲过去的历史题」并给前端显示「老师放映至第 N 页」。
    """
    import yktws
    headers = {
        'Accept': '*/*',
        'User-Agent': core.UA,
        'Origin': SERVER,
        'Referer': SERVER + '/lesson/fullscreen/v3/',
        'Accept-Language': 'zh-CN,zh;q=0.9',
    }
    if cookie:
        headers['Cookie'] = cookie

    collected: list[dict] = []
    unlocked: list[dict] = []
    auth_fail = ''
    got_hello = False
    ws = None
    # 老师当前放映到第几页：timeline 里最后一个 slide 事件的 si（1-based）。
    # 工小湖的「老师放映至第 N 页」就是这条数据；以前我们只取 pres、把 si 丢了。
    current_si = 0
    try:
        ws = yktws.WS(_ws_endpoint(), headers, timeout=wait)
        ws.connect()
        ws.send_text(json.dumps({
            'op': 'hello', 'userid': str(user_id or ''), 'avatar': '',
            'role': 'student', 'auth': lesson_token or '',
            'lessonid': lesson_id or '', 'ver': 1,
        }, ensure_ascii=False, separators=(',', ':')))
        log(f'[WS] 已发 hello lesson={lesson_id} userid={user_id or "?"}')

        deadline = time.time() + max(4.0, wait)
        while time.time() < deadline:
            msg = ws.recv_json(timeout=max(1.0, deadline - time.time()))
            if msg is None:
                if ws._closed:
                    break
                continue
            op = str(msg.get('op') or '')
            if op == 'hello':
                m = str(msg.get('message') or '')
                st = msg.get('status')
                if 'authorize failed' in m.lower() or str(st).lower() == 'false':
                    auth_fail = m or 'authorize failed'
                    break
                got_hello = True
                for one in (msg.get('timeline') or []):
                    if isinstance(one, dict):
                        collected.append(one)
                        if str(one.get('type') or '') == 'slide':
                            _si = _num(one.get('si'))
                            if _si > 0:
                                current_si = _si
                for one in (msg.get('unlockedproblem') or []):
                    unlocked.append(one if isinstance(one, dict) else {'prob': one})
                break
            for one in (msg.get('timeline') or []):
                if isinstance(one, dict):
                    collected.append(one)
                    if str(one.get('type') or '') == 'slide':
                        _si = _num(one.get('si'))
                        if _si > 0:
                            current_si = _si
            # slidenav 帧也带当前页
            _sl = msg.get('slide')
            if isinstance(_sl, dict):
                _si = _num(_sl.get('si'))
                if _si > 0:
                    current_si = _si
            for one in (msg.get('unlockedproblem') or []):
                unlocked.append(one if isinstance(one, dict) else {'prob': one})

        if auth_fail:
            return [], f'鉴权失败：{auth_fail}（lessonToken 无效或已过期，重新签到一次再试）', current_si
        if not got_hello and not collected and not unlocked:
            return [], '网关没有回 hello（可能超时或 lessonToken 不被接受）', current_si

        items = list(collected)
        for one in unlocked:
            if not any(i.get('prob') == one.get('prob') for i in items):
                items.append({'op': 'unlockproblem', **one})
        qs = parse_timeline(items)
        log(f'[WS] timeline {len(collected)} 项 + unlocked {len(unlocked)} 项 -> 题目 {len(qs)} 道')
        for q in qs[:6]:
            log(f'     · {q["problemId"]} {q["typeName"]} dt={q["dt"]} '
                f'limit={q["limitSec"]} closed={q["closed"]} answered={q["answered"]}')
        return qs, '', current_si
    except Exception as exc:                     # noqa: BLE001
        return [], f'{type(exc).__name__}: {exc}', 0
    finally:
        if ws:
            try:
                ws.close()
            except OSError:
                pass
