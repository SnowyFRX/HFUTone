"""yktapi.py —— 雨课堂的业务动作：登录 / 课表 / 签到 / 课件 / 答题。

对应 ykt_ui 里的 YktApi.cs + YktClient 里那几段业务逻辑。传输和解析在
yktcore 里，这里只写"怎么用这些接口"，并把结果整理成前端能直接吃的字典。

接口清单（全部挂在 https://changjiang.yuketang.cn）:

  GET  /api/v3/user/login/pre-info                       取扫码 token + 二维码图
  POST /api/v3/user/login                                {token} 长轮询, 扫码成功回 Set-Cookie
  GET  /api/v3/classroom/on-lesson                        进行中的课堂
  POST /api/v3/lesson/checkin                             {source, lessonId, joinIfNotIn}
  GET  /v2/api/web/lesson/rollcall?lesson_id=&classroom_id=  考勤签到活动（判"我签上了没"）
  GET  /v/lesson/lesson_info_v2?lesson_id=                课件清单（不要 Bearer）
  GET  /api/v3/lesson/presentation/fetch?presentation_id=  课件页（要 Bearer = set-auth）
  POST /api/v3/lesson/problem/answer                      时限内交卷
  POST /api/v3/lesson/problem/retry                       超时补交
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime

import yktcore as core
from yktcore import Resp, log

SERVER = core.SERVER
CDN = core.CDN_BASE

# 50026 实测是 LESSON_PROBLEM_FINISHED（题目已结束），**不是**认证失败：
#   2026-12-10 补交一道已收题的多选题，服务端明确回
#   {"code":50026,"msg":"LESSON_PROBLEM_FINISHED"}，而同一会话的 on-lesson
#   正常返回。以前把它列进来会让拉课堂列表偶发误判成"登录过期"。
AUTH_FAIL_CODES = (50000, 50005)

# 实验性「免扫码」通道：签到请求的 source 从 21 换成 91 时服务端不校验动态码
# （实测）。只在设置 ykt.scanFreeFirst 打开时由 signin_full 优先尝试一次，
# 失败自动回退原有流程；默认关闭，不影响任何现有链路。
SCANFREE_SOURCE = 91


class AuthExpired(RuntimeError):
    """登录态失效（cookie 过期 / 被顶号）。调用方应该清掉 cookie 让用户重扫。"""


# ---------------------------------------------------------------- 结果归一化

def normalize_result(problem_type: int, text: str):
    """用户在一行里填的东西 -> 雨课堂要的结构。

    1 单选 / 4 判断: "A" / "B"（大写）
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


def _split_multi(s: str, keep_empty: bool = False):
    import re
    # 分隔符：半角逗号/分号/竖线/空白，以及全角逗号、中文分号、中文顿号。
    # 顿号（、）必须在内：多选答案最常见的手写形态就是「A、B、C」，
    # 少了它整串会被当成单个选项提交，服务端按集合收就变成错答。
    return re.split(r'[,，、|；; \n\r\t]+', s)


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


# ------------------------------------------------------------------- 会话


def _loc_fallback() -> tuple | None:
    """设置里填的坐标，位置签到兜底用。读不到就返回 None。"""
    try:
        import json as _json
        import os as _os
        p = core.CONFIG_DIR / 'settings.json'
        if not p.exists():
            return None
        cfg = _json.loads(p.read_text('utf-8'))
        loc = (cfg.get('cx') or {}).get('location') or {}
        lat, lng = loc.get('lat'), loc.get('lng')
        if lat is None or lng is None:
            return None
        return (float(lat), float(lng))
    except Exception:                                    # noqa: BLE001
        return None

class Cred:
    """一节课的凭据：签到成功才拿得到，课件和答题都要它。"""

    __slots__ = ('lesson_id', 'bearer', 'lesson_token', 'active_pres', 'at')

    def __init__(self, lesson_id: str = '', bearer: str = '', lesson_token: str = ''):
        self.lesson_id = lesson_id
        self.bearer = bearer
        self.lesson_token = lesson_token
        self.active_pres = ''
        self.at = datetime.now()

    @property
    def ready(self) -> bool:
        return bool(self.bearer or self.lesson_token)

    def as_dict(self) -> dict:
        return {'lessonId': self.lesson_id,
                'bearer': bool(self.bearer),
                'lessonToken': bool(self.lesson_token),
                'at': self.at.strftime('%H:%M:%S')}


class Ykt:
    """一个雨课堂账号会话。cookie 存 Store，签到凭据只活在内存里。"""

    def __init__(self, store: core.Store | None = None, account_id: str = ''):
        self.store = store or core.Store()
        # 多账号：每个实例有独立 store 与 identity，不再往 core 的模块级
        # 全局变量里写 uid/uuid（那样两个实例会互相覆盖，签到串号）。
        self.account_id = str(account_id or '')
        self._names_path = core.CONFIG_DIR / 'ykt-lessons.json'
        self._courses_path = core.CONFIG_DIR / 'ykt-courses.json'
        self._names_saved_at = 0.0
        self._creds: dict[str, Cred] = {}
        # 上一次 scan() 的元信息（qr_expired / channel），供 signin_full 读取
        self._last_scan_meta: dict = {}
        # lessonId -> (timestamp, {problemId: {type, answered, myResult}})
        # 课件元数据缓存：题型/已作答状态只在 presentation/fetch 里有，
        # timeline 的 problem 事件不带这些字段。TTL 5 分钟。
        self._pres_meta_cache: dict[str, tuple] = {}
        # 课件元数据缓存会被 autosign 线程池与 HTTP 线程同时读写，必须加锁
        self._pres_meta_lock = threading.RLock()
        # questions() 结果短缓存：前端「随堂题轮询 15s」和「课件放映页同步 20s」
        # 打的是同一个接口，后端每次都要新开一条 WebSocket。缓存 5 秒能把
        # 两条定时器的重复连接合并掉，也顺带减轻自动作答轮询的压力。
        self._q_cache: dict[str, tuple] = {}
        self._q_cache_lock = threading.RLock()
        self._lock = threading.RLock()
        self.user = self.store.get_user()          # 上次登录的人，先拿出来显示
        # 仅默认单账号模式同步全局 x-uid；多账号实例绝不改写模块级全局
        if not self.account_id:
            try:
                core.set_app_uid(user_id_from_cookie(self.cookie))
            except Exception:                      # noqa: BLE001
                core.set_app_uid('')

    # -- cookie -----------------------------------------------------------
    @property
    def cookie(self) -> str:
        """当前身份对应的凭据：App 身份用 app_cookie，web 身份用 cookie。

        两套永远不互相覆盖。App 身份下如果没有 app_cookie（被清掉/老配置），
        退回 web cookie 并告警——总比拿个空 cookie 把所有接口都打成 50000 好。
        """
        if self.app_identity:
            ck = self.store.get_app_cookie()
            if ck:
                return ck
            core.log('[身份] App 身份下缺 app_cookie，临时退回 web 凭据')
            return self.store.get_cookie()
        return self.store.get_cookie()

    @property
    def app_identity(self) -> bool:
        """这个账号是不是 App 身份。

        优先读自己 store 里显式落盘的 app_identity；未落盘时：
        - 多账号子实例：有 app_cookie 即视为 App 身份，绝不受全局污染；
        - 默认单账号：退回全局 core.APP_IDENTITY 保持旧配置兼容。
        """
        try:
            raw = self.store.read_raw()
            if 'app_identity' in raw:
                return bool(raw.get('app_identity'))
            if self.account_id:
                return bool(self.store.get_app_cookie())
        except Exception:                            # noqa: BLE001
            pass
        return bool(core.APP_IDENTITY)

    @property
    def identity(self) -> tuple[bool, str, str]:
        """(app_identity, uid, device_uuid)，供 request(identity=...) 显式传入。"""
        try:
            uid = int(self._resolve_uid() or 0)
        except Exception:                            # noqa: BLE001
            uid = 0
        try:
            uuid = str(self.store.get_device_uuid() or '')
        except Exception:                            # noqa: BLE001
            uuid = ''
        return (self.app_identity, str(uid) if uid > 0 else '', uuid)

    def _req(self, method: str, url: str, **kw):
        """本账号的请求入口：自动带上自己的 identity，绝不读全局。"""
        kw.setdefault('identity', self.identity)
        return core.request(method, url, **kw)

    def _clear_runtime_caches(self) -> None:
        with self._q_cache_lock:
            self._q_cache.clear()
        with self._pres_meta_lock:
            self._pres_meta_cache.clear()

    def set_cookie(self, cookie: str) -> bool:
        self._clear_runtime_caches()
        return self.store.save_cookie(cookie)

    def set_app_cookie(self, cookie: str) -> bool:
        self._clear_runtime_caches()
        return self.store.save_app_cookie(cookie)

    def clear_cookie(self) -> bool:
        """退出登录：彻底清掉本账号两套凭据（App + Web）与内存用户信息。"""
        self._clear_runtime_caches()
        with self._lock:
            self.user = {}
        self.store.clear_app_cookie()
        if self.account_id:
            self.store.save_app_identity(False)
        else:
            core.set_identity(False, self.store)
            try:
                core.set_app_uid('')
            except Exception:                        # noqa: BLE001
                pass
        self.store.save_user({})
        return self.store.clear_cookie()

    # -- 用户信息 ---------------------------------------------------------
    def profile(self) -> dict:
        """用 cookie 换"我是谁"：姓名 / 学校 / user_id。

        走 App 端那条 /v/course_meta/user_info（一次就够，比 /api/v3/user/profile 稳），
        它要 App 的 UA 和一套自定义头，缺了会回 403。
        """
        cookie = self.cookie
        if not cookie:
            return {}
        hdr = {
            'Accept': 'application/json',
            'User-Agent': 'Android',
            'brand': 'google Pixel 9 Pro',
            'xtua': 'client=app&tag=1.3.7&platform=Android',
            'systemversion': '16',
            'xtbz': 'ykt',
            'x-client': 'app',
        }
        r = self._req('GET', SERVER + '/v/course_meta/user_info', cookie=cookie,
                         referer=SERVER + '/', timeout=15, extra_headers=hdr,
                         tag='user-info')
        if r.status != 200 or r.looks_like_html:
            log(f'[用户] 拿不到用户信息 HTTP {r.status} {core.head(r.body, 120)}')
            return {}
        d = core.jdata(r.body)
        prof = None
        if isinstance(d, dict):
            prof = d.get('user_profile')
            if not isinstance(prof, dict) and ('name' in d or 'user_id' in d):
                prof = d
        if not isinstance(prof, dict):
            log(f'[用户] 响应里没有 user_profile {core.head(r.body, 160)}')
            return {}
        user = {
            'userId': str(core.js(prof, 'user_id', 'userId') or ''),
            'name': str(core.js(prof, 'name', 'nick', 'nickname') or ''),
            'school': str(core.js(prof, 'school', 'school_name') or ''),
            'avatar': str(core.js(prof, 'avatar', 'avatar_url') or ''),
        }
        if user['name']:
            with self._lock:
                self.user = user
            self.store.save_user(user)
            # 仅默认单账号同步全局 x-uid；多账号实例通过 self.identity 显式透传
            if not self.account_id:
                try:
                    uid = user['userId'] or str(user_id_from_cookie(self.cookie) or '')
                    core.set_app_uid(uid)
                except Exception:                  # noqa: BLE001
                    pass
            log(f'[用户] {user["name"]}'
                + (f' · {user["school"]}' if user['school'] else '')
                + (f' (id={user["userId"]})' if user['userId'] else ''))
        return user

    def ensure_user(self) -> dict:
        """没缓存就去拉一次；拉不到也不影响签到。"""
        if self.user.get('name'):
            return self.user
        return self.profile()

    # -- 课程 -------------------------------------------------------------
    def lesson_names(self) -> dict[str, str]:
        """lessonId -> 课程名缓存（on_lesson 时顺手记下，补录战报用）。"""
        with self._lock:
            try:
                d = json.loads(self._names_path.read_text('utf-8'))
            except (OSError, ValueError):
                return {}
        if not isinstance(d, dict):
            return {}
        return {str(k): str(v) for k, v in d.items() if v}

    def known_courses(self) -> dict[str, str]:
        """courseId -> 课程名缓存（下课后也能在策略设置里选到雨课堂课程）。"""
        with self._lock:
            try:
                d = json.loads(self._courses_path.read_text('utf-8'))
            except (OSError, ValueError):
                return {}
        if not isinstance(d, dict):
            return {}
        return {str(k): str(v) for k, v in d.items() if v}

    def _remember_lesson_names(self, rows: list[dict]) -> None:
        # 前端每 15 秒刷新一次课程列表，别每次都读盘 + 写盘；写盘与读盘共用一把锁
        now = time.time()
        with self._lock:
            if now - self._names_saved_at < 60:
                return
            self._names_saved_at = now
            try:
                names = self.lesson_names()
                courses = self.known_courses()
                for row in rows or []:
                    if not isinstance(row, dict):
                        continue
                    lid = str(row.get('lessonId') or '')
                    nm = str(row.get('name') or row.get('courseName') or '')
                    if lid and nm:
                        names[lid] = nm
                    cid = str(row.get('courseId') or '')
                    cnm = str(row.get('courseName') or row.get('name') or '')
                    if cid and cnm:
                        courses[cid] = cnm
                if len(names) > 500:
                    names = dict(list(names.items())[-500:])
                if len(courses) > 200:
                    courses = dict(list(courses.items())[-200:])
                self._names_path.parent.mkdir(parents=True, exist_ok=True)
                self._names_path.write_text(
                    json.dumps(names, ensure_ascii=False, indent=2), 'utf-8')
                self._courses_path.write_text(
                    json.dumps(courses, ensure_ascii=False, indent=2), 'utf-8')
            except OSError:
                pass

    def on_lesson(self) -> list[dict]:
        """进行中的课堂。返回 [{lessonId, name, courseName, classroomName, classroomId}]。"""
        c = self.cookie
        if not c:
            raise RuntimeError('未登录')
        r = self._req('GET', SERVER + '/api/v3/classroom/on-lesson', cookie=c,
                         referer=SERVER + '/lesson/fullscreen/v3/', timeout=20, tag='on-lesson')
        if r.looks_like_html:
            raise RuntimeError('网关返回网页（TLS 指纹被拦），检查 curl 是否内置版')
        code = core.jcode(r.body)
        msg = str(core.jstr(r.body, 'msg') or '')
        if code in AUTH_FAIL_CODES or 'UNAUTHENTICATED' in msg.upper():
            raise AuthExpired('登录已过期，请重新扫码')
        if r.status != 200 or (code is not None and code != 0):
            raise RuntimeError(f'获取课堂列表失败 HTTP {r.status} code={code} '
                               f'{msg or core.head(r.body, 120)}')
        d = core.jdata(r.body)
        rows = []
        if isinstance(d, dict):
            arr = d.get('onLessonClassrooms') or d.get('lessons') or []
        elif isinstance(d, list):
            arr = d
        else:
            arr = []
        hist = self.store.load_checked()
        for item in arr:
            if not isinstance(item, dict):
                continue
            lid = core.js(item, 'lessonId', 'lesson_id', 'id')
            if not lid:
                continue
            course = core.js(item, 'courseName')
            room = core.js(item, 'classroomName')
            name = core.js(item, 'name', 'lesson_name') or \
                (f'{course} · {room}' if room else course)
            # signinStatus 在长江雨课堂的 on-lesson 里**不存在**（实测
            # 2026-11-24，课堂进行中和已结束都一样，item 只有 classroomId/
            # classroomName/courseId/courseName/lessonId/role/openTeacher/
            # teacherAvatar/clone）。这里把常见变体都列出来，是为了将来
            # 服务端真加了字段能自动生效；现在恒为 False，签到判据见
            # signin_full 里的 rollcall 活动数分支。
            signed = _truthy(core.js(item, 'signinStatus', 'signin_status',
                                      'signInStatus', 'attendanceStatus',
                                      'checked', 'isSignin'))
            rows.append({
                'lessonId': str(lid),
                'courseId': str(core.js(item, 'courseId') or ''),
                'name': str(name),
                'courseName': str(course),
                'classroomName': str(room),
                'classroomId': str(core.js(item, 'classroomId') or ''),
                'teacher': str(core.js(item, 'teacherName', 'teacher') or ''),
                'checkedAt': hist.get(str(lid), '') or ('服务器' if signed else ''),
                'signinStatus': 1 if signed else 0,
            })
        log(f'[课程] 进行中课堂 {len(rows)} 节')
        self._remember_lesson_names(rows)
        return rows

    # -- 签到 -------------------------------------------------------------
    def checkin(self, lesson_id: str, source: int = SCANFREE_SOURCE,
                extra_headers: dict | None = None,
                ticket: str = '') -> tuple[Resp, Cred]:
        """进班。默认 source=SCANFREE_SOURCE，带课堂 Referer（web 身份的正常形态）。"""
        data = {'source': source, 'lessonId': lesson_id, 'joinIfNotIn': True}
        t = str(ticket or '').strip()
        if t:
            data['ticket'] = t
        r = self._req('POST', SERVER + '/api/v3/lesson/checkin', cookie=self.cookie,
                         referer=SERVER + '/lesson/fullscreen/v3/' + lesson_id,
                         data=data, with_headers=True, timeout=25,
                         extra_headers=extra_headers, tag=f'checkin src={source}')
        cred = Cred(lesson_id,
                    bearer=r.header('set-auth'),
                    lesson_token=str(core.jstr(r.body, 'lessonToken') or ''))
        if cred.ready:
            with self._lock:
                self._creds[lesson_id] = cred
        return r, cred

    # ---- 工小湖同款: 伪装 Android App 客户端签到 ----
    # 关键: 服务端按 x-client/xtua 判定客户端类型。官方 App 的扫码是 UI 层行为,
    # API 层对 App 客户端不强制动态码校验(实测工小湖就是这么过 50070 的)。
    # 三件套缺一不可: 全套 App 头 / x-uid / 不能带桌面 Referer。
    # App 头现在由 yktcore 统一带（每个雨课堂请求都带），这里留个引用方便阅读
    APP_HEADERS = core.APP_HEADERS

    def app_checkin(self, lesson_id: str, user_id=None,
                    ticket: str = '', source: int = SCANFREE_SOURCE) -> tuple[Resp, Cred]:
        """伪装 App 客户端进班（设置里 signMode=app 或 both 走这条）。

        只在这一次请求上换 App 头 + 空 Referer，不动整个会话：
        实测长江雨课堂的 web cookie 在纯 App 身份下会 UNAUTHENTICATED，
        所以不能全局伪装，只能"借"一次。能不能过 50070 要看真课。
        source 默认 21；实验性免扫码通道传 SCANFREE_SOURCE(91)。
        """
        uid = str(user_id or '').strip()
        if not uid or uid == '0':
            try:
                uid = str(self._resolve_uid() or '')
            except Exception:
                uid = ''
        hdr = {}
        if uid and uid != '0':
            hdr['x-uid'] = uid

        data = {'source': source, 'lessonId': str(lesson_id), 'joinIfNotIn': True}
        t = str(ticket or '').strip()
        if t:
            data['ticket'] = t
        # referer 必须留空：App 不会带桌面 Referer，带了就自相矛盾
        r = self._req('POST', SERVER + '/api/v3/lesson/checkin',
                         cookie=self.cookie, referer='',
                         data=data, with_headers=True, timeout=25,
                         extra_headers=hdr, tag=f'checkin-app src={source}')
        cred = Cred(lesson_id,
                    bearer=r.header('set-auth'),
                    lesson_token=str(core.jstr(r.body, 'lessonToken') or ''))
        if cred.ready:
            with self._lock:
                self._creds[lesson_id] = cred
        log(f'[App签到] lesson={lesson_id} uid={uid or "?"} ticket={"有" if t else "无"} '
            f'code={core.jcode(r.body)} msg={core.jstr(r.body, "msg") or ""}')
        return r, cred

    def _scanfree_checkin(self, lesson_id: str) -> tuple[Resp, Cred]:
        """实验性免扫码进班：按当前身份用 source=91 调一次 checkin。

        身份规则与普通路径一致：App 身份必须走 App 头 + 空 Referer，
        web 身份走普通 checkin，不能混搭。
        """
        if self.app_identity:
            return self.app_checkin(lesson_id, self._resolve_uid(),
                                    source=SCANFREE_SOURCE)
        return self.checkin(lesson_id, source=SCANFREE_SOURCE)

    def rollcall(self, lesson_id: str, classroom_id: str) -> tuple[int, str, bool]:
        """考勤签到活动。返回 (活动数, 明细, 是否确认我有记录)。

        data 实际长这样：{"2688": 56088391}——键是签到活动 id，值是班号/时间戳。
        以前这里写的是"遍历前 5 个键，任意值 > 0 就算我有记录"，那是脑补：
        56088391 是 id 不是"我签了到"，老师一发起点全班都会被判成已签。
        所以 mine 一律返回 False，"我签没签"只认 on-lesson 的 signinStatus。
        """
        if not lesson_id or not classroom_id:
            return -1, '缺少 lessonId / classroomId', False
        q = (f'{SERVER}/v2/api/web/lesson/rollcall?lesson_id='
             f'{core.urllib.parse.quote(lesson_id)}&classroom_id='
             f'{core.urllib.parse.quote(classroom_id)}')
        r = self._req('GET', q, cookie=self.cookie,
                         referer=SERVER + '/lesson/fullscreen/v3/' + lesson_id,
                         timeout=15, tag='rollcall')
        if r.status != 200:
            return -1, f'HTTP {r.status}', False
        d = core.jdata(r.body)
        if not isinstance(d, dict):
            return 0, '(没有签到活动)', False
        detail = []
        for k, v in list(d.items())[:5]:
            detail.append(f'{k}=>{v}')
        log(f'[签到] 签到活动 {len(d)} 个  {"  ".join(detail)}')
        return len(d), '  '.join(detail), False   # mine 见 docstring，不从这份数据推

    def _signed_on_server(self, lesson_id: str) -> bool:
        """问一次 on-lesson：这堂课服务器记我签到了吗。

        on-lesson 里每堂课都带 signinStatus，那才是服务器眼中的"我签没签"。
        rollcall 的 data 是活动清单（键=活动 id），推断不出"我"，别从那里猜。
        """
        try:
            for row in self.on_lesson():
                if row.get('lessonId') == str(lesson_id):
                    return bool(row.get('signinStatus'))
        except (RuntimeError, OSError):
            pass
        return False

    # -- 位置签到 ---------------------------------------------------------
    # 参考 course_helper 的 RCCourseApi.getCheckIn / submitLocationCheckIn：
    # 签到的**中心点与半径是服务端下发的**（老师建签到时就定了），所以位置签到
    # 本来就该全自动，不该让用户自己去地图上抠经纬度。设置里的坐标只当兜底。
    LOCATION_ELIG = '/api/v3/lesson/location-checkin/eligibility'
    LOCATION_SUBMIT = '/api/v3/lesson/location-checkin/submit'

    def location_status(self, bearer: str = '') -> dict:
        """问一次这次课有没有位置签到、以及服务端给的签到点。"""
        if core.replay_dir():
            return {'ok': False, 'need': False, 'replay': True,
                    'reason': '离线回放模式不查位置签到'}
        hdr = {'Accept': 'application/json'}
        if bearer:
            hdr['Authorization'] = 'Bearer ' + bearer
        r = self._req('GET', SERVER + self.LOCATION_ELIG, cookie=self.cookie,
                         referer=SERVER + '/lesson/fullscreen/v3/', timeout=20,
                         extra_headers=hdr, tag='location-elig')
        code = core.jcode(r.body)
        data = core.jdata(r.body) or {}
        if code != 0 or not isinstance(data, dict):
            return {'ok': False, 'need': False, 'code': code,
                    'reason': str(core.jstr(r.body, 'msg') or '')}
        need = bool(data.get('needLocationSignIn'))
        sess = data.get('session') if isinstance(data.get('session'), dict) else {}
        return {'ok': True, 'need': need,
                'canSign': data.get('canSign'),
                'reason': str(data.get('reason') or ''),
                'lat': sess.get('centerLat'), 'lng': sess.get('centerLng'),
                'name': str(sess.get('locationName') or ''),
                'radius': sess.get('radiusM'),
                'endMs': sess.get('endMs'),
                'session': sess}

    def location_checkin(self, lesson_id: str, bearer: str = '',
                         fallback: tuple | None = None) -> dict:
        """有位置签到就按服务端给的中心点提交；没这回事就返回 skipped。

        返回 {status: ok|need_location|skipped|failed, detail, lat, lng, source}
        source 说明坐标来路：server=老师设的点，config=设置里填的兜底。
        """
        st = self.location_status(bearer)
        if not st.get('ok'):
            # 查不到 ≠ 签到失败。探测失败必须让调用方按原逻辑继续，
            # 否则一次网络抖动就能把「已进班待签到」判成 signin 失败。
            return {'status': 'unknown',
                    'detail': st.get('reason') or '查不到位置签到状态'}
        if not st.get('need'):
            return {'status': 'skipped', 'detail': '这次课不是位置签到'}
        lat, lng, source = st.get('lat'), st.get('lng'), 'server'
        if lat is None or lng is None:
            if fallback and fallback[0] is not None and fallback[1] is not None:
                lat, lng, source = fallback[0], fallback[1], 'config'
            else:
                return {'status': 'need_location',
                        'detail': '需要位置签到，但服务端没给签到点'}
        if st.get('canSign') is False:
            return {'status': 'need_location', 'lat': lat, 'lng': lng,
                    'source': source,
                    'detail': st.get('reason') or '当前不在可签到状态（可能超时或不在范围）'}
        hdr = {'Accept': 'application/json', 'Content-Type': 'application/json'}
        if bearer:
            hdr['Authorization'] = 'Bearer ' + bearer
        body = {'lat': str(lat), 'lng': str(lng), 'lessonId': str(lesson_id),
                'source': 27, 'address': st.get('name') or ''}
        r = self._req('POST', SERVER + self.LOCATION_SUBMIT, cookie=self.cookie,
                         referer=SERVER + '/lesson/fullscreen/v3/', timeout=20,
                         data=body, with_headers=True, extra_headers=hdr,
                         tag='location-submit')
        code = core.jcode(r.body)
        msg = str(core.jstr(r.body, 'msg') or '')
        log(f'[位置签到] code={code} msg={msg} src={source} @{lat},{lng}')
        if code == 0:
            return {'status': 'ok', 'lat': lat, 'lng': lng, 'source': source,
                    'detail': f'位置签到成功（签到点来自{("服务端" if source == "server" else "设置")}）'}
        return {'status': 'failed', 'lat': lat, 'lng': lng, 'source': source,
                'code': code, 'detail': msg or f'位置签到失败 code={code}'}

    def verify_qr(self, qr_text: str, lesson_id: str = '',
                  allow_lid_fetch: bool = True) -> tuple[Resp, Cred, dict]:
        """官方 1.3.7 动态码校验与进班链路：

        2026-12-13 实测更正：
          POST /api/v3/app/qr-code/verify 必须带请求头 ``X-App-Flow: v3``，
          且 body 字段名为 ``qrContent``（附带毫秒级 ``qrTime``），而非 ``plainText``。
          带齐这两项后，假码响应由 51203（请升级）转为 51201（动态二维码不合规范），
          确认已进入动态码业务逻辑。

        完整三段链路：
          1. （若缺 lessonId）POST /api/v3/app/scan ``{"url": qr}`` → lessonId
          2. POST /api/v3/app/qr-code/verify（头 X-App-Flow: v3）
             ``{"qrContent": qr, "qrTime": <ms>}`` → ticket
          3. POST /api/v3/lesson/checkin ``{..., "ticket": ticket}`` → 完成签到

        严格兜底：若返回 ticket，**仅当** ``checkin(ticket)`` 返回 ``code == 0``
        才算签到成功；任何失败均原样返回错误，由上层无痛落入路线②（放大扫码 +
        手机官方 App 扫 + 自动探测同步）。
        """
        text = str(qr_text or '').strip()
        if not text:
            return Resp(0, '{"code":-1,"msg":"empty qr text"}', ''), Cred(), \
                {'channel': 'verify', 'qr_expired': False, 'need_upgrade': False,
                 'qr_invalid': False, 'ticket_checked': False, 'skipped_role': False}
        extra = ({'X-App-Flow': 'v3'} if self.app_identity
                 else {**self.APP_HEADERS, 'X-App-Flow': 'v3'})
        r = self._req('POST', SERVER + '/api/v3/app/qr-code/verify',
                         cookie=self.cookie, referer='',
                         data={'qrContent': text, 'qrTime': int(time.time() * 1000)},
                         with_headers=True, extra_headers=extra,
                         timeout=20, tag='qr-verify')
        code = core.jcode(r.body)
        msg = str(core.jstr(r.body, 'msg') or '')
        # 无论成败都记一行完整前缀：第一堂真课跑一次就能看清服务端真实返回结构
        log(f'[动态码校验] status={r.status} code={code} msg={msg} '
            f'raw={core.head(r.body, 400)}')
        meta = {'channel': 'verify', 'qr_expired': False, 'need_upgrade': False,
                'qr_invalid': False, 'ticket_checked': False, 'skipped_role': False}
        blob = f'{msg} {r.body or ""}'.upper()
        if code == 51203:
            # 51203 = 动态码无效/过期。
            #
            # 依据：zt-campus / rain-course / ykt_assistant / course_helper /
            # hyacinthus 五家独立实现一致把它当"动态二维码过期"处理。
            # 服务端文案「请升级到最新版本后或前往微信扫码签到」是给直接拿官方
            # App 扫码的真人看的提示，**不是**"你的客户端版本不够"。
            #
            # 绝不能据此熔断：动态码约 5 秒一换，第一张过期就永久停掉截帧的话，
            # 后面几十张新码全被放弃，自动签到等于废掉（2026-12-15 修）。
            meta['qr_expired'] = True
        elif code == 51201:
            # 51201「动态二维码不合规范」：已进动态码业务逻辑，既不是客户端过期，
            # 也不是码超时过期，不要误置 verify_blocked。
            meta['qr_invalid'] = True
        elif any(k in blob for k in ('EXPIRED', '过期', '失效', 'INVALID')):
            meta['qr_expired'] = True
        cred = Cred()
        if code == 0:
            # role==5 是学生。教师/助教等非学生角色调 checkin 会把自己写进
            # 学生名单，也可能在教师端留下异常记录。拿到 ticket 也直接跳过。
            role_raw = None
            try:
                _obj = json.loads(r.body or '')
                if isinstance(_obj, dict):
                    _data = _obj.get('data')
                    if isinstance(_data, dict):
                        role_raw = _data.get('role')
            except (ValueError, TypeError):
                role_raw = None
            if role_raw is not None and str(role_raw).strip() != '':
                try:
                    if int(role_raw) != 5:
                        log(f'[动态码] 非学生角色 role={role_raw}，跳过签到')
                        meta['skipped_role'] = True
                        return (Resp(r.status, '{"code":0,"msg":"skipped non-student"}', ''),
                                Cred(), meta)
                except (TypeError, ValueError):
                    pass
            ticket = self._ticket_from_body(r.body)
            # 以二维码 verify 回包里服务端解析出的真实 lessonId 为第一权威，入参仅作兜底：
            # 防止多节在播课时误点另一节课导致拿 B 课 ticket 去打 A 课 checkin；
            # 同时绝不留空键，否则课件和自动答题拿不到凭据（_creds[''] 谁都查不到）。
            qr_lid = self._lid_from_body(r.body)
            lid = str(qr_lid or lesson_id or '').strip()
            if ticket:
                meta['ticket_checked'] = True
                if not lid and allow_lid_fetch:
                    # 兜底：手动扫码等场景可能没带 lessonId，补一次 app/scan 换。
                    # 但自动签到链路（autosign 已从 on-lesson 拿到 lid）必须传
                    # allow_lid_fetch=False —— 动态码只有约 5 秒，这一次网络往返
                    # 会把整个窗口吃光（2026-12-14 对照 hyacinthus 后确认）。
                    lid = self._resolve_lid_via_scan(text)
                if not lid:
                    log('[动态码进班] 拿到 ticket 但解析不到 lessonId，不误报已签')
                    return (Resp(r.status,
                                 '{"code":-1,"msg":"missing lessonId for ticket checkin"}', ''),
                            Cred(), meta)
                try:
                    if self.app_identity:
                        cr, ccred = self.app_checkin(lid, self._resolve_uid(), ticket=ticket)
                    else:
                        cr, ccred = self.checkin(lid, source=SCANFREE_SOURCE, ticket=ticket)
                except Exception as exc:                 # noqa: BLE001
                    log(f'[动态码进班] lid={lid} ticket=有 请求异常：{exc}')
                    err = json.dumps({'code': -1, 'msg': str(exc)}, ensure_ascii=False)
                    return Resp(0, err, ''), Cred(), meta
                ccode = core.jcode(cr.body)
                cmsg = str(core.jstr(cr.body, 'msg') or '')
                log(f'[动态码进班] lid={lid} ticket=有 status={cr.status} code={ccode} '
                    f'msg={cmsg} raw={core.head(cr.body, 400)}')
                cblob = f'{cmsg} {cr.body or ""}'.upper()
                # checkin 回 51203 同样表示"ticket 对应的码已过期"，不是版本问题。
                # 抓下一张码即可，别熔断。
                if ccode == 51203:
                    meta['qr_expired'] = True
                elif ccode != 0 and any(k in cblob for k in ('EXPIRED', '过期', '失效')):
                    meta['qr_expired'] = True
                if ccode == 0:
                    if not ccred.ready:
                        vcred = Cred(lid,
                                     bearer=r.header('set-auth'),
                                     lesson_token=str(core.jstr(r.body, 'lessonToken') or ''))
                        if vcred.ready:
                            ccred = vcred
                            with self._lock:
                                self._creds[lid] = vcred
                    return cr, ccred, meta
                return cr, Cred(), meta

            # 兼容服务端直接完成签到（未返回 ticket）的响应形态
            cred = Cred(lid,
                        bearer=r.header('set-auth'),
                        lesson_token=str(core.jstr(r.body, 'lessonToken') or ''))
            if cred.ready and lid:
                with self._lock:
                    self._creds[lid] = cred
            elif lid:
                # 签到已成功但响应没返凭据：静默补调一次换 Bearer/lessonToken，
                # 供后续看课件/自动答题。
                # 若服务端明确回 50070/51203/鉴权失效，说明 verify 实际并未完成进班，
                # 不能误报已签；仅网络异常等不推翻 verify 结论。
                try:
                    if self.app_identity:
                        er, extra_cred = self.app_checkin(lid)
                    else:
                        er, extra_cred = self.checkin(lid, source=SCANFREE_SOURCE)
                    ecode = core.jcode(er.body)
                    emsg = str(core.jstr(er.body, 'msg') or '')
                    eblob = f'{emsg} {er.body or ""}'.upper()
                    # 同上：51203 是码过期，不是客户端版本要求
                    if ecode == 51203:
                        meta['qr_expired'] = True
                        return er, Cred(), meta
                    if ecode == 50070 or 'DYNAMIC_QR' in eblob or ecode in AUTH_FAIL_CODES:
                        log(f'[动态码校验] 补调进班被服务端明确拒绝 code={ecode} msg={emsg}，不误报已签')
                        return er, Cred(), meta
                    if extra_cred.ready:
                        cred = extra_cred
                        if extra_cred.lesson_id:
                            with self._lock:
                                self._creds[extra_cred.lesson_id] = extra_cred
                except Exception as exc:                 # noqa: BLE001
                    log(f'[动态码校验] 补调凭据失败（不影响签到结果）：{exc}')
        return r, cred, meta

    @staticmethod
    def _lid_from_body(body: str) -> str:
        """从 verify 响应里捞 lessonId / value，捞不到返回空。"""
        for key in ('lessonId', 'lesson_id', 'value'):
            v = str(core.jstr(body, key) or '').strip()
            if v and v.isdigit():
                return v
        return ''

    @staticmethod
    def _ticket_from_body(body: str) -> str:
        """从 verify 响应里提取 ticket（兼容 data.ticket / data.ScanBean.ticket / 顶层）。"""
        keys = ('ticket', 'scanTicket', 'checkinTicket', 'qrTicket')
        try:
            obj = json.loads(body or '')
        except Exception:                                # noqa: BLE001
            obj = None
        if isinstance(obj, dict):
            containers = [obj]
            data = obj.get('data')
            if isinstance(data, dict):
                containers.insert(0, data)
                for sub_k in ('scanBean', 'ScanBean', 'qrCode', 'qr', 'result'):
                    sub = data.get(sub_k)
                    if isinstance(sub, dict):
                        containers.insert(0, sub)
            for box in containers:
                for k in keys:
                    v = box.get(k)
                    if isinstance(v, str) and v.strip():
                        return v.strip()
        for k in keys:
            v = str(core.jstr(body, k) or '').strip()
            if v:
                return v
        return ''

    def _resolve_lid_via_scan(self, url: str) -> str:
        """拿到 ticket 但缺 lessonId 时，按官方链路步骤①调一次 app/scan 换 lessonId。"""
        extra = None if self.app_identity else self.APP_HEADERS
        try:
            r = self._req('POST', SERVER + '/api/v3/app/scan', cookie=self.cookie,
                             referer='', data={'url': url}, with_headers=True,
                             extra_headers=extra, timeout=20, tag='scan-lid')
        except Exception as exc:                         # noqa: BLE001
            log(f'[动态码换课号] 请求异常：{exc}')
            return ''
        code = core.jcode(r.body)
        lid = str(core.jstr(r.body, 'value') or '').strip() if code == 0 else ''
        log(f'[动态码换课号] status={r.status} code={code} lid={lid or "?"} '
            f'raw={core.head(r.body, 200)}')
        return lid

    def scan(self, qr_url: str, lesson_id: str = '',
             allow_lid_fetch: bool = True) -> tuple[Resp, Cred]:
        """二维码签到入口：优先走 1.3.7 的 qr-code/verify（含 ticket 进班），接口不在才回退旧流程。

        顺序很重要：verify + ticket 是官方 1.3.7 链路，旧两步（app/scan 拿 lessonId →
        裸 lesson/checkin）在动态码课堂会 50070。但旧路径不能删——普通课、静态码可能还在用。
        """
        url = str(qr_url or '').strip()
        if not url:
            return Resp(0, '{"code":-1,"msg":"empty url"}', ''), Cred()

        r, cred, meta = self.verify_qr(url, lesson_id=lesson_id,
                                       allow_lid_fetch=allow_lid_fetch)
        code = core.jcode(r.body)
        if code == 0:
            self._set_scan_meta(meta)
            return r, cred

        # 鉴权失效：回退也没意义，直接把错误交给上层
        if code in AUTH_FAIL_CODES:
            self._set_scan_meta(meta)
            return r, Cred()

        # 已拿 ticket 并完成 checkin 尝试但被拒：不再回退旧接口（无 ticket 更过不了）
        if meta.get('ticket_checked'):
            self._set_scan_meta(meta)
            return r, Cred()

        # 码已过期：正确的做法是**重抓一帧**，不是回退旧接口
        if meta.get('qr_expired'):
            self._set_scan_meta(meta)
            return r, Cred()

        # 服务端要求升级客户端：回退旧接口必然同样被拒，省下这次请求
        if meta.get('need_upgrade'):
            # 注意：scan() 作用域里没有 msg 变量（它在 verify_qr 内部），
            # 这里必须重新从响应取，否则 NameError（2026-12-12 测试抓到）。
            _m = str(core.jstr(r.body, 'msg') or '')
            log(f'[扫码] 服务端要求升级客户端（code={code} {_m}），不回退旧接口')
            self._set_scan_meta(meta)
            return r, Cred()

        # 其余情况一律回退试一次旧流程：
        #  - HTTP 404/405（接口不存在/方法不对）
        #  - 业务拒绝（50070 / 51201 等，静态码可能仍走 app/scan）
        #  - 服务端把静/动态码合流、行为不一致
        # 请求量只多 1 个，但能覆盖「静态码」这一类场景，值得。
        log(f'[扫码] verify 未通过(status={r.status} code={code})，回退 app/scan 再试')
        lr, lcred = self._scan_legacy(url)
        if core.jcode(lr.body) == 0:
            self._set_scan_meta({'channel': 'scan', 'qr_expired': False})
            return lr, lcred
        # 两条都不通：返回信息更丰富的那个（verify 的，它带诊断日志）
        self._set_scan_meta(meta)
        return r, Cred()

    def _set_scan_meta(self, meta: dict) -> None:
        """写扫码元信息。轮询线程和 HTTP 线程会并发调 signin_full，
        不加锁会出现「A 课设的 qr_expired 被 B 课读到」的错判。

        用 getattr 兜底：测试里的 FakeYkt 是鸭子类型，没有 _lock，
        不能因为测试替身缺属性就让生产路径炸掉。
        """
        lock = getattr(self, '_lock', None)
        if lock is None:
            self._last_scan_meta = dict(meta or {})
            return
        with lock:
            self._last_scan_meta = dict(meta or {})

    def _get_scan_meta(self) -> dict:
        lock = getattr(self, '_lock', None)
        raw = getattr(self, '_last_scan_meta', {}) or {}
        if lock is None:
            return dict(raw)
        with lock:
            return dict(raw)

    def _scan_legacy(self, url: str) -> tuple[Resp, Cred]:
        """旧流程（1.3.6 及以前）：app/scan 换 lessonId，再 checkin 进班。"""
        extra = None if self.app_identity else self.APP_HEADERS
        r = self._req('POST', SERVER + '/api/v3/app/scan', cookie=self.cookie,
                         referer='', data={'url': url}, with_headers=True,
                         extra_headers=extra, timeout=20, tag='scan')
        code = core.jcode(r.body)
        msg = str(core.jstr(r.body, 'msg') or '')
        log(f'[扫码] 旧流程 code={code} msg={msg} url={url[:80]}')
        if code != 0:
            return r, Cred()
        lesson_id = str(core.jstr(r.body, 'value') or '')
        if not lesson_id:
            return r, Cred()
        return self.checkin(lesson_id, source=SCANFREE_SOURCE)

    def signin_full(self, lesson_id: str, classroom_id: str = '',
                    name: str = '', allow_wait: bool = False,
                    signin_status: int | bool = 0,
                    sign_mode: str = 'both', qr_url: str = '',
                    allow_lid_fetch: bool = True,
                    scan_free_first: bool = False) -> dict:
        """完整签到判定：进班 -> 签到结论 -> 动态码等窗口 -> 结论。

        返回 {ok, status, detail, code, msg, cred}，status 取
        checked / already / joined / need_scan / ended / failed。

        只有 checked / already 才算签到完成、才写本地"已签到"标记。
        checkin 的 code 0 只说明"进班成功"——老师还没发起签到时它照样返回 0，
        那时候报 joined（已进班 · 待签到），绝不能提前把红点关掉：真签到一开，
        用户要能立刻看到还没签。

        scan_free_first=True（设置 ykt.scanFreeFirst，默认关）：先走一次
        source=91 的免扫码进班；只有 code==0 才采纳（走下面统一的成功判定），
        非 0 / 异常一律丢弃并原样回退现有流程。
        """
        result = {'ok': False, 'status': 'failed', 'detail': '', 'code': None,
                  'msg': '', 'lessonId': lesson_id, 'name': name,
                  'channel': ''}
        signed = _truthy(signin_status)
        mode = (sign_mode or 'both').strip().lower()
        if mode not in ('app', 'scan', 'both'):
            mode = 'both'
        qr = str(qr_url or '').strip()

        r, cred = None, Cred()
        code, msg = None, ''
        self._last_scan_meta = {}
        # 记住本次是否开了免扫码：creds_for 静默补签时沿用同一 source（默认 21）
        self._scanfree_hint = bool(scan_free_first)

        # 实验性免扫码优先：只在开关打开时尝试一次，失败不留痕、不改变后续流程。
        # 空 lessonId 不试：scan_signin 允许先不给 lid（靠 verify 回包解析），
        # 拿空 id 打 checkin 只会多一个必然失败的请求。
        scan_free_ok = False
        if scan_free_first and not signed and str(lesson_id or '').strip():
            try:
                r, cred = self._scanfree_checkin(lesson_id)
                code = core.jcode(r.body)
                msg = str(core.jstr(r.body, 'msg') or '')
            except Exception as exc:                     # noqa: BLE001
                log(f'[免扫码] 请求异常，回退正常流程：{exc}')
                r, cred, code, msg = None, Cred(), None, ''
            if code == 0:
                scan_free_ok = True
                result['channel'] = 'scanfree'
                log(f'[免扫码] source={SCANFREE_SOURCE} 进班成功')
            else:
                log(f'[免扫码] source={SCANFREE_SOURCE} 未通过 code={code} msg={msg}，回退正常流程')
                r, cred, code, msg = None, Cred(), None, ''

        # 只走 scan 模式却没给码：直接说清楚，别偷偷退回 App 头
        if not scan_free_ok and mode == 'scan' and not qr:
            result.update(status='need_scan', channel='scan',
                          detail='当前设置只走扫码通道，需要二维码')
            return result

        # 有二维码 URL 且模式允许：走扫码通道（1.3.7 verify 优先，旧流程兜底）
        if not scan_free_ok and qr and mode in ('scan', 'both'):
            r, cred = self.scan(qr, lesson_id=lesson_id,
                                allow_lid_fetch=allow_lid_fetch)
            code = core.jcode(r.body)
            msg = str(core.jstr(r.body, 'msg') or '')
            scan_meta = self._get_scan_meta()
            ch = scan_meta.get('channel') or 'scan'
            result['channel'] = ch
            if code == 0:
                # verify 直接完成签到或 ticket 进班成功；回退到 legacy 成功时文案要如实写，
                # 否则日志里全是"qr-code/verify 成功"，排查时被误导。
                if scan_meta.get('ticket_checked'):
                    detail = '动态码签到成功（qr-code/verify → ticket checkin）'
                elif ch == 'verify':
                    detail = '动态码签到成功（qr-code/verify）'
                else:
                    detail = '动态码签到成功（scan 换房间号 → checkin）'
                result.update(ok=True, status='checked', code=code, msg=msg,
                              detail=detail)
                if cred.ready:
                    result['cred'] = cred.as_dict()
                real_lid = str(cred.lesson_id or lesson_id or '').strip()
                if real_lid:                      # 空 lid 不写 checked，免得污染
                    result['lessonId'] = real_lid
                    self.store.mark_checked(real_lid)
                return result
            if scan_meta.get('qr_expired'):
                # 码过期必须立刻返回给上层重抓：继续往下走会进 app 通道，
                # 那里 allow_wait 会连等 12×5=60 秒，把轮询线程一起拖死。
                result.update(qrExpired=True, status='need_scan',
                              code=code, msg=msg,
                              detail='二维码已过期，需要重新截取')
                return result
            if scan_meta.get('need_upgrade'):
                # 服务端明确要求升级客户端：这不是重抓能解决的，立刻返回，
                # 让上层提示用户，而不是继续走 app 通道白等。
                result.update(needUpgrade=True, status='need_scan',
                              code=code, msg=msg,
                              detail=f'服务端要求升级客户端：{msg or code}')
                return result
            if mode == 'scan' and (scan_meta.get('qr_invalid') or scan_meta.get('ticket_checked')):
                # 严格兜底：51201 或 ticket 进班未过（排除登录失效/已签到/已结束），
                # 统一转入 need_scan，无痛衔接路线②（放大扫码 + 官方 App 扫 + 轻探同步）。
                if (code not in AUTH_FAIL_CODES
                        and 'LESSON_END' not in msg.upper()
                        and not ('ALREADY' in msg.upper() or '已签到' in msg or '请勿重复' in msg)):
                    if scan_meta.get('qr_invalid'):
                        result['qrInvalid'] = True
                        why = f'动态码格式未通过校验（{msg or code}），请用手机官方 App 扫码'
                    else:
                        why = f'动态码 ticket 进班未通过（{msg or code}），请用手机官方 App 扫码'
                    result.update(status='need_scan', code=code, msg=msg, detail=why)
                    return result
            elif mode == 'both':
                log(f'[签到] 扫码通道失败(code={code})，回退 App 头通道')

        # scan 没成（或没给码、或只走 app）：用伪装 App 头那条
        if not scan_free_ok and (r is None or (mode in ('app', 'both') and code != 0)):
            # App 头通道（工小湖同款，能过动态码 50070）
            # user_id 从 cookie 的 JWT 里解，解不出就留空（app_checkin 内部会再兜一次）
            r, cred = self.app_checkin(lesson_id, user_id_from_cookie(self.cookie))
            code = core.jcode(r.body)
            msg = str(core.jstr(r.body, 'msg') or '')
            result['channel'] = 'app'
            # 50070 时再试普通通道做对照（有课可测时看哪个通）
            if code == 50070:
                log('[签到] App 通道仍 50070，回退普通通道对照')
                r, cred = self.checkin(lesson_id, source=SCANFREE_SOURCE)
                code = core.jcode(r.body)
                msg = str(core.jstr(r.body, 'msg') or '')
                result['channel'] = 'plain'

        # 动态二维码拒绝：换个 source 通道再试一次，多试无副作用
        if not scan_free_ok and code == 50070:
            time.sleep(0.4)
            r2, cred2 = self.checkin(lesson_id, source=9)
            if core.jcode(r2.body) != 50070:
                r, cred, code, msg = r2, cred2, core.jcode(r2.body), str(core.jstr(r2.body, 'msg') or '')

        n_act, detail, _ = self.rollcall(lesson_id, classroom_id)
        result.update(code=code, msg=msg, detail=f'活动{n_act}条 {detail}'.strip())

        def _ok(status: str, why: str):
            if result.get('channel') == 'scanfree':
                if status == 'checked':
                    why = f'免扫码通道签到成功：{why}'
                elif status == 'already':
                    why = f'免扫码通道：{why}'
            result.update(ok=True, status=status, detail=why)
            if cred.ready:
                result['cred'] = cred.as_dict()
            self.store.mark_checked(lesson_id)
            return result

        data = core.jdata(r.body) or {}

        def _already(msg: str) -> bool:
            # 雨课堂三种说法都出现过：ALREADY_*、"已签到, 请勿重复签到"、"您已签到"
            return ('ALREADY' in msg.upper() or '已签到' in msg
                    or '请勿重复' in msg)

        if code == 0:
            if '签到成功' in msg or _truthy(core.js(data, 'status')):
                return _ok('checked', f'签到成功（{msg or "code 0"}）')
            if _already(msg):
                return _ok('already', f'服务器提示已签到（{msg}）')
            if signed or self._signed_on_server(lesson_id):
                return _ok('already', '服务器已记录这堂课的签到')
            # on-lesson 的课堂对象**没有 signinStatus 字段**（实测
            # 2026-11-24：item 只有 classroomId/classroomName/courseId/
            # courseName/lessonId/role/openTeacher/teacherAvatar/clone），
            # 所以上面的 _signed_on_server 永远拿不到东西。真正能问的是
            # rollcall：老师发起签到后会有一条活动记录；此时 App 身份
            # 进班返回 code 0 就等于签到完成（这正是工小湖免扫那条路）。
            # 反过来活动数为 0 说明老师还没发起签到，那才叫"已进班待签到"。
            if n_act > 0:
                # 进班成功 + 有活动，还有一种可能：这是**位置签到**，光进班不算签。
                # 先问服务端要不要位置，要就按它下发的中心点直接提交（坐标本来就
                # 是老师建签到定的点，不需要用户去地图上抠）。
                # 任何异常都不阻断原有判定，只是少一次机会。
                loc = None
                try:
                    loc = self.location_checkin(lesson_id, cred.bearer, fallback=_loc_fallback())
                except Exception as exc:                 # noqa: BLE001
                    log(f'[位置签到] 探测失败，按原逻辑继续：{exc}')
                if loc:
                    if loc.get('status') == 'ok':
                        return _ok('checked', loc.get('detail') or '位置签到成功')
                    if loc.get('status') == 'need_location':
                        result.update(status='need_location',
                                      detail=loc.get('detail') or '需要位置签到')
                        if loc.get('lat') is not None:
                            result['loc'] = {'lat': loc.get('lat'), 'lng': loc.get('lng'),
                                             'source': loc.get('source')}
                        return result
                    if loc.get('status') == 'failed':
                        result.update(status='failed',
                                      detail=loc.get('detail') or '位置签到失败')
                        return result
                return _ok('checked', f'已进班且老师已发起签到（活动 {n_act} 条）')
            result.update(ok=True, status='joined',
                          detail='进班成功，老师还没发起签到')
            return result
        if _already(msg):
            return _ok('already', f'服务器提示已签到（{msg}）')

        is_qr = code == 50070 or 'DYNAMIC_QR' in msg.upper()
        if is_qr:
            if signed or self._signed_on_server(lesson_id):
                return _ok('checked', '动态码课堂：进班被拒(50070)，但服务器记录我已签到')
            if allow_wait:
                # 动态码只在窗口内有效，老师退出窗口后接口立刻放行
                for k in range(12):
                    time.sleep(5)
                    r3, cred3 = self.checkin(lesson_id, source=9)
                    c3 = core.jcode(r3.body)
                    if c3 != 50070:
                        result.update(code=c3, msg=str(core.jstr(r3.body, 'msg') or ''))
                        if c3 == 0:
                            return _ok('checked', f'动态码窗口关闭后第{k + 1}次重试成功')
                        break
            result.update(status='need_scan', detail='动态二维码签到：需手机扫码')
            return result

        if 'LESSON_END' in msg.upper():
            result.update(status='ended', detail='签到已结束（LESSON_END）')
            return result

        result.update(detail=f'签到失败 code={code} {msg}'.strip())
        return result

    def _resolve_uid(self) -> int:
        """当前账号 uid：优先用登录时存下的 user.userId，再退回 cookie JWT。

        App 身份的 cookie 是 "sessionid=xxx; sid=xxx"，不是 JWT，
        user_id_from_cookie 对它恒返回 0，不能作为唯一来源。
        """
        try:
            uid = int(str((self.store.get_user() or {}).get('userId') or 0) or 0)
            if uid > 0:
                return uid
        except (TypeError, ValueError):
            pass
        try:
            return int(user_id_from_cookie(self.cookie) or 0)
        except Exception:                            # noqa: BLE001
            return 0

    def probe_joined(self, lesson_id: str, classroom_id: str = '') -> dict:
        """轻量探针：只回答「我到底进没进班」，顺带缓存凭据。

        为什么单独一条而不是复用 signin_full：
          signin_full 会受 sign_mode='scan'、截帧回退、qr-code/verify(51203) 牵制，
          而这里的唯一目的是「官方 App 扫完了没有」。所以只调一次 app_checkin，
          不截帧、不调 qr-code/verify、不混发 source=5。

        返回 {ok, status, cred, code, msg}，status 取
          checked / joined / need_scan / ended / failed
        """
        lid = str(lesson_id or '').strip()
        result = {'ok': False, 'status': 'failed', 'cred': None,
                  'code': None, 'msg': ''}
        if not lid:
            return result
        try:
            r, cred = self.app_checkin(lid, self._resolve_uid())
        except Exception as exc:                     # noqa: BLE001
            result['msg'] = f'{type(exc).__name__}: {exc}'[:120]
            return result
        code = core.jcode(r.body)
        msg = str(core.jstr(r.body, 'msg') or '')
        result.update(code=code, msg=msg)

        # 动态码课堂被拒：等官方 App 扫完，服务端放行后再探
        if code == 50070 or 'DYNAMIC_QR' in msg.upper():
            result['status'] = 'need_scan'
            return result
        if 'LESSON_END' in msg.upper():
            result['status'] = 'ended'
            return result
        if code != 0:
            return result

        # code==0：进班成功。判是否真的算签到
        already = ('ALREADY' in msg.upper() or '已签到' in msg
                   or '请勿重复' in msg or '签到成功' in msg)
        # 文案已经明说签上了就不用再打一次 rollcall —— 探测每 15 秒跑一次，
        # 省掉这个请求能把一轮从 2 个降到 1 个（40 分钟的课差 160 个请求）。
        n_act = 0
        if not already:
            try:
                n_act, _detail, _confirmed = self.rollcall(lid, classroom_id)
            except Exception:                        # noqa: BLE001
                n_act = -1
        if already or n_act > 0:
            if cred.ready:
                with self._lock:
                    self._creds[lid] = cred
                result['cred'] = cred.as_dict()
            self.store.mark_checked(lid)
            result.update(ok=True, status='checked')
            return result
        # n_act == 0：进班成功但老师还没发起签到；
        # n_act < 0：rollcall 本身失败（网络/接口异常），此时 checkin 已经
        # code=0，不能反过来把一次成功的进班判成 failed。
        if n_act <= 0:
            result.update(ok=True, status='joined')
            return result
        return result

    # -- 课件 -------------------------------------------------------------
    def creds_for(self, lesson_id: str) -> Cred:
        with self._lock:
            cred = self._creds.get(lesson_id)
        if cred and cred.ready:
            return cred
        log('[课件] 没有凭据，静默签到一次')
        # 与 signin_full 保持一致：最近一次开了免扫码就优先用 source=91，
        # 否则维持原来的 21；91 没换到凭据时再回退 21 一次。
        src = SCANFREE_SOURCE if getattr(self, '_scanfree_hint', False) else SCANFREE_SOURCE
        if self.app_identity:
            # App 身份下普通 checkin（带桌面 Referer）会被判自相矛盾，
            # 走 app_checkin：空 Referer + App 头才是同一种身份
            _, cred = self.app_checkin(lesson_id, self._resolve_uid(), source=src)
            if not cred.ready and src != SCANFREE_SOURCE:
                _, cred = self.app_checkin(lesson_id, self._resolve_uid())
        else:
            _, cred = self.checkin(lesson_id, source=src)
            if not cred.ready and src != SCANFREE_SOURCE:
                _, cred = self.checkin(lesson_id, source=SCANFREE_SOURCE)
        return cred

    def lesson_info(self, lesson_id: str) -> list[dict]:
        """课件清单。

        **不要用 /v/lesson/lesson_info_v2**：那个接口对任何请求都返回
        500（body 是服务端自己的异常 NoneType.set_cookie），网页版
        2026-11 起也早就不调它了——实测用 Edge 抓网页版真实请求，
        整条链路里根本没有 lesson_info_v2。

        网页版的做法是：WebSocket 连 /wsapp/ 发 hello，回包里带
        timeline，里面每条 slide 都有 {"type":"slide","pres":"<19位ID>",
        "si":当前页,...}，那个 pres 就是 presentation_id；拿到之后
        再调 /api/v3/lesson/presentation/fetch?presentation_id=<pres>
        取全部页。这里照抄这条路。
        """
        import yktws

        cred = self.creds_for(lesson_id)
        if not cred.lesson_token:
            raise RuntimeError('没有 lessonToken（签到没成功，或这堂课不允许）')

        uid = 0
        try:
            uid = int(str((self.store.get_user() or {}).get('userId') or 0) or 0)
        except (TypeError, ValueError):
            uid = 0

        headers = {
            'Accept': '*/*',
            'User-Agent': core.UA,
            'Origin': SERVER,
            'Referer': SERVER + '/lesson/fullscreen/v3/' + lesson_id,
            'Accept-Language': 'zh-CN,zh;q=0.9',
        }
        if self.cookie:
            headers['Cookie'] = self.cookie

        pres_ids: list[str] = []
        titles: dict[str, str] = {}
        # 当前放映页（1-based）。timeline 里 slide 事件会一路累积，取最后一个
        # 的 si 才是老师此刻停的那一页；只取 pres 会把这条信息丢掉。
        current_si = 0
        ws = None
        try:
            ws = yktws.WS(_ws_endpoint(), headers, timeout=12)
            ws.connect()
            ws.send_text(json.dumps({
                'op': 'hello', 'userid': str(uid or ''), 'avatar': '',
                'role': 'student', 'auth': cred.lesson_token or '',
                'lessonid': lesson_id or '', 'ver': 1,
            }, ensure_ascii=False, separators=(',', ':')))

            deadline = time.time() + 12
            while time.time() < deadline:
                msg = ws.recv_json(timeout=max(1.0, deadline - time.time()))
                if msg is None:
                    if ws._closed:
                        break
                    continue
                # hello / fetchtimeline 都可能带 timeline
                timeline = msg.get('timeline')
                if isinstance(timeline, list):
                    for ev in timeline:
                        if not isinstance(ev, dict):
                            continue
                        if ev.get('type') == 'event' and ev.get('code') == 'SHOW_PRESENTATION':
                            rep = ev.get('replace')
                            if isinstance(rep, list) and rep:
                                last = ''
                                if pres_ids:
                                    titles[pres_ids[-1]] = str(rep[0])
                        elif ev.get('type') == 'slide':
                            p = str(ev.get('pres') or '')
                            if p and p not in pres_ids:
                                pres_ids.append(p)
                            _si = _num(ev.get('si'))
                            if _si > 0:
                                current_si = _si
                # slidenav 也带当前 pres 与页码
                slide = msg.get('slide')
                if isinstance(slide, dict):
                    p = str(slide.get('pres') or '')
                    if p and p not in pres_ids:
                        pres_ids.append(p)
                    _si = _num(slide.get('si'))
                    if _si > 0:
                        current_si = _si
                if msg.get('op') == 'hello' and isinstance(msg.get('timeline'), list):
                    break
        except Exception as exc:                          # noqa: BLE001
            log(f'[课件] WS 取 presentation_id 失败: {exc}')
        finally:
            if ws is not None:
                try:
                    ws.close()
                except Exception:                          # noqa: BLE001
                    pass

        if not pres_ids:
            raise RuntimeError('这堂课还没有推送过课件（老师没放映 PPT）')

        out = []
        for p in pres_ids:
            try:
                title, slides = self.presentation(p, cred.bearer)
            except Exception as exc:                       # noqa: BLE001
                log(f'[课件] pres={p} 取页失败: {exc}')
                continue
            out.append({'id': p, 'title': title or titles.get(p) or '课堂课件',
                        'slideCount': len(slides), 'slides': slides,
                        # currentIndex 是 0-based 页序号（-1 = 还没拿到）。
                        # 前端用它显示「老师放映至第 N 页」并过滤历史题。
                        'currentIndex': current_si - 1 if current_si > 0 else -1})
        if not out:
            raise RuntimeError('课件页拉取失败')
        return out

    def presentation(self, pres_id: str, bearer: str) -> tuple[str, list[dict]]:
        """拉课件页。cover 可能是相对路径，补成 CDN 绝对地址。"""
        if not pres_id:
            raise RuntimeError('没有 presentation_id')
        hdr = {'Accept': 'application/json'}
        if bearer:
            hdr['Authorization'] = 'Bearer ' + bearer
        r = self._req('GET',
                         f'{SERVER}/api/v3/lesson/presentation/fetch?presentation_id='
                         f'{core.urllib.parse.quote(pres_id)}',
                         cookie=self.cookie, referer=SERVER + '/lesson/fullscreen/v3/',
                         timeout=25, extra_headers=hdr, tag='presentation')
        if r.status != 200:
            raise RuntimeError(f'HTTP {r.status}')
        d = core.jdata(r.body)
        if not isinstance(d, dict):
            raise RuntimeError('没有 data 字段')
        title = str(core.js(d, 'title', 'Title') or '课堂课件')
        arr = d.get('slides')
        if not isinstance(arr, list):
            raise RuntimeError('没有 slides')
        slides = []
        for idx, item in enumerate(arr):
            if not isinstance(item, dict):
                continue
            cover = str(core.js(item, 'cover', 'src', 'image') or '')
            url = cover if cover.startswith('http') else (CDN + cover.lstrip('/') if cover else '')
            slide = {'index': idx, 'cover': cover, 'url': url,
                     'title': str(core.js(item, 'title') or '')}
            # 课件里可能预埋了随堂题（老师用雨课堂的"插入习题"做的）。
            # presentation/fetch 会把这些题连同题干、选项一起返回，**即使还没发布**。
            # 参考 course_helper 的 PresentationSlide.problem(Problem)：
            #   problemId / problemType / body / options / blanks / dt
            # 这里原样保留，前端就能在老师翻到那页之前把题目摆出来。
            prob = item.get('problem')
            if isinstance(prob, dict):
                opts = prob.get('options')
                blanks = prob.get('blanks')
                my_res = prob.get('result')
                has_res = bool(my_res) and str(my_res).strip() not in ('[]', '{}', 'null', 'None')
                _pt2 = (prob.get('problemType') or prob.get('problemtype')
                        or prob.get('problem_type'))
                if _pt2 is None:
                    _tp2 = prob.get('type')
                    if isinstance(_tp2, (int, float)) or (isinstance(_tp2, str) and _tp2.isdigit()):
                        _pt2 = _tp2
                slide['problem'] = {
                    'problemId': str(prob.get('problemId') or ''),
                    'type': int(_pt2 or 0),
                    'body': str(prob.get('body') or ''),
                    'dt': int(prob.get('dt') or 0),
                    'published': bool(prob.get('dt')),
                    'answered': has_res,
                    'myResult': my_res if has_res else None,
                    'options': opts if isinstance(opts, list) else [],
                    'blanks': blanks if isinstance(blanks, list) else [],
                }
            slides.append(slide)
        log(f'[课件] pres={pres_id}  title={title}  页数={len(slides)}')
        return title, slides

    def download(self, url: str, referer: str = '') -> bytes | None:
        """下载一页图片（七牛 CDN，不需要 cookie）。回放模式退化成空。"""
        if not url:
            return None
        if core.replay_dir():
            return None
        return core.fetch_bytes(url, referer=referer, timeout=25)

    # -- 随堂题 -----------------------------------------------------------
    def questions(self, lesson_id: str, wait: float = 12.0) -> tuple[list[dict], str, int]:
        """拉这节课已经下发的随堂题。需要签到拿到的 lessonToken。

        返回 (题目列表, 错误说明, 当前放映页 si)。
        """
        if core.replay_dir():
            return [], '离线回放模式：随堂题需要真实网关', 0
        now = time.time()
        with self._q_cache_lock:
            hit = self._q_cache.get(str(lesson_id or ''))
            if hit and (now - hit[0]) < 5.0:
                return [dict(q) for q in hit[1]], hit[2], hit[3]
        cred = self.creds_for(lesson_id)
        if not cred.lesson_token:
            return [], '没有 lessonToken（签到没成功，或这堂课不允许）', 0
        # userid 必须带对，网关按它认人。App 身份的 sessionid 是
        # "sessionid=xxx; sid=xxx"，不是 JWT，user_id_from_cookie 解不出来
        # （返回 0）——于是 hello 里 userid 为空，网关不认，连接一直等到超时。
        # 优先用登录时存下来的 userId，再退回 cookie 解析。
        uid = 0
        try:
            uid = int(str((self.store.get_user() or {}).get('userId') or 0) or 0)
        except (TypeError, ValueError):
            uid = 0
        if not uid:
            uid = user_id_from_cookie(self.cookie)
        qs, err, cur_si = fetch_questions(lesson_id, cred.lesson_token, uid, self.cookie, wait)
        if qs:
            self._merge_pres_meta(lesson_id, qs)
        if not err:
            with self._q_cache_lock:
                self._q_cache[str(lesson_id or '')] = (
                    time.time(), [dict(q) for q in qs], '', cur_si)
        return qs, err, cur_si

    def _pres_meta(self, lesson_id: str) -> dict:
        """从课件拿每道题的权威元数据（题型 / 是否已作答）。

        为什么必须合并：WS timeline 里的 problem 事件只有
            {"type":"problem","prob":"...","si":40,"dt":...,"limit":45}
        **没有 problemType**。题型只在 presentation/fetch 的 slide.problem 里。
        不合并的话 parse_timeline 会把所有题默认成单选（`or 1`），多选题就
        显示成"单选"，提交时 result 传字符串而不是数组，服务端直接 500。
        """
        now = time.time()
        with self._pres_meta_lock:
            cached = self._pres_meta_cache.get(lesson_id)
            if cached and (now - cached[0]) < 300:
                return cached[1]
        meta: dict[str, dict] = {}
        try:
            for it in self.lesson_info(lesson_id) or []:
                for slide in it.get('slides') or []:
                    prob = slide.get('problem') if isinstance(slide, dict) else None
                    if not isinstance(prob, dict):
                        continue
                    pid = str(prob.get('problemId') or '')
                    if not pid:
                        continue
                    meta[pid] = {
                        'type': int(prob.get('type') or 0),
                        'answered': bool(prob.get('answered')),
                        'myResult': prob.get('myResult'),
                    }
        except Exception as exc:                     # noqa: BLE001
            # 拉课件失败时**不要写缓存**：写进去会让接下来 5 分钟所有多选题
            # 都失去题型纠偏（退回单选），提交必然 500。这次失败，下次再试。
            log(f'[题目] 合并课件元数据失败 {lesson_id}（不缓存，下次重试）: {exc}')
            return {}
        with self._pres_meta_lock:
            self._pres_meta_cache[lesson_id] = (now, meta)
        return meta

    def _merge_pres_meta(self, lesson_id: str, qs: list) -> None:
        """把课件里的题型/已作答状态覆盖到 timeline 题目上（原地修改）。"""
        meta = self._pres_meta(lesson_id)
        if not meta:
            return
        fixed = 0
        for q in qs:
            if not isinstance(q, dict):
                continue
            pid = str(q.get('problemId') or '')
            m = meta.get(pid)
            if not m:
                continue
            t = int(m.get('type') or 0)
            if 1 <= t <= 5 and q.get('problemType') != t:
                q['problemType'] = t
                q['typeName'] = TYPE_NAME.get(t, f'类型{t}')
                fixed += 1
            if m.get('answered') and not q.get('answered'):
                q['answered'] = True
                if m.get('myResult') is not None:
                    q['myResult'] = m['myResult']
        if fixed:
            log(f'[题目] {lesson_id} 用课件元数据纠正 {fixed} 道题的题型')

    def _mark_pres_answered(self, lesson_id: str, problem_id: str, result=None) -> None:
        """提交成功后把课件元数据缓存里这道题标成已作答（带锁）。"""
        lid = str(lesson_id or '')
        pid = str(problem_id or '')
        if not lid or not pid:
            return
        with self._pres_meta_lock:
            cached = self._pres_meta_cache.get(lid)
            if not cached:
                return
            meta = cached[1]
            item = meta.get(pid)
            if not isinstance(item, dict):
                return
            item['answered'] = True
            if item.get('myResult') is None and result is not None:
                item['myResult'] = result
        # 题目的短缓存也要失效，否则 5 秒内再拉还是「未作答」
        with self._q_cache_lock:
            self._q_cache.pop(lid, None)

    # -- 答题 -------------------------------------------------------------
    def submit(self, problem_id: str, problem_type: int, result, dt: int,
               *, bearer: str = '',
               lesson_id: str = '') -> tuple[str | None, int]:
        """返回 (错误文本|None, code)。code=-1 表示没走到服务端。

        请求体严格照 2026-12-10 官方网页版抓包（HAR 实测 200 OK）：

            POST /api/v3/lesson/problem/answer
            X-Client: h5
            Referer: .../lesson/fullscreen/v3/<lessonId>/exercise/<n>
            {"problemId": "...", "problemType": 2, "dt": 1796883795670, "result": ["B"]}

        要点：
          - dt 是**毫秒**时间戳（见 norm_dt）；
          - body 里**不带 lessonId**，课堂靠 Referer 定位（早先版本多塞了这个
            字段，是 400 的次要原因之一）；
          - 必须带 X-Client: h5，服务端按它选鉴权分支。
        """
        if not problem_id:
            return '题目 ID 不能为空', -1
        payload = {'problemId': problem_id, 'dt': int(dt),
                   'problemType': int(problem_type), 'result': result}
        path = '/api/v3/lesson/problem/answer'
        hdr = {
            'Accept': 'application/json',
            'Origin': SERVER,
        }
        # X-Client 必须和当前身份配套，且**不能与 APP_HEADERS 撞出两个同名头**：
        #   - web 身份：网页版实测就是 X-Client: h5（2026-12-10 HAR）；
        #   - App 身份：core.request 会把 APP_HEADERS 合并进来，里面已有小写的
        #     'x-client': 'app'。Python dict 大小写敏感，若这里再塞 'X-Client'，
        #     curl 会同时发出 `x-client: app` 和 `X-Client: h5` 两个头，
        #     服务端取哪个不确定——所以 App 身份下交给 APP_HEADERS，这里不塞。
        if not self.app_identity:
            hdr['X-Client'] = 'h5'
        if bearer:
            hdr['Authorization'] = 'Bearer ' + bearer
        # Referer：两次成功抓包（2026-12-10 14:23 与 15:27）都是
        #   .../lesson/fullscreen/v3/<lessonId>/exercise
        #   .../lesson/fullscreen/v3/<lessonId>/exercise/10
        # 关键是有 /exercise 这一段，后面的数字可有可无。以前只到 /v3/<lessonId>，
        # 少了这一段。这里固定带上 /exercise。
        referer = (f'{SERVER}/lesson/fullscreen/v3/{lesson_id}/exercise' if lesson_id
                   else SERVER + '/')
        r = self._req('POST', SERVER + path, cookie=self.cookie,
                         referer=referer, data=payload, timeout=25,
                         extra_headers=hdr, tag='answer')
        if r.status != 200:
            return f'HTTP {r.status}' + ('（网关拦截页）' if r.looks_like_html else ''), -1
        code = core.jcode(r.body)
        msg = str(core.jstr(r.body, 'msg') or '')
        if code == 0:
            # 提交成功：同步把课件元数据缓存里的 answered 标真。
            # 否则 15 秒后轮询命中 5 分钟旧缓存，会把刚交的题翻回「未作答」。
            self._mark_pres_answered(lesson_id, problem_id, result)
            return None, 0
        if is_already_answered(code, r.body):
            self._mark_pres_answered(lesson_id, problem_id, result)
            return None, 50028
        return f'code={code} {msg or core.head(r.body, 200)}'.strip(), (code if code is not None else -1)

    def submit_auto(self, problem_id: str, problem_type: int, result, dt: int,
                    bearer: str = '', lesson_id: str = '') -> dict:
        """提交一道题的答案。

        **没有「补交通道」**：实测（工小湖作者实战结论 + 2026-12-10 本地抓包
        200）服务端在老师点「结束作答 / 生成成绩分析」之前一直收同一个
        POST /api/v3/lesson/problem/answer，倒计时归零后还有一段容错缓冲期，
        且多次提交幂等覆盖。早先假设的 /problem/retry 补交接口毫无必要，
        已删除。

        重试交给上层：自动作答走 _q_fail 的退避（5/10/20 秒），手动提交由
        用户再点一次。这里只发一次，失败就把真实错误原样带回去。
        """
        err, code = self.submit(problem_id, problem_type, result, dt,
                                bearer=bearer, lesson_id=lesson_id)
        if err is None:
            return {'ok': True, 'code': code, 'retried': False,
                    'note': '已作答过' if code == 50028 else '提交成功'}
        return {'ok': False, 'code': code, 'retried': False, 'error': err}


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


# ------------------------------------------------------------ 随堂题（WS）

TYPE_NAME = {1: '单选', 2: '多选', 3: '填空', 4: '判断', 5: '主观'}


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
    import base64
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


# --------------------------------------------------------------------- 自检

def selftest() -> int:
    """命令行自检：打印环境、跑一次 on-lesson，结论写日志。"""
    import sys
    try:
        sys.stdout.reconfigure(encoding='utf-8')      # 别让控制台把中文编码成 GBK
    except (AttributeError, OSError):
        pass
    out = []
    out.append(f'解释器    {__import__("sys").executable}')
    out.append(f'配置目录  {core.CONFIG_DIR}')
    out.append(f'curl      {core.curl_path()}')
    out.append(f'日志      {core.LOG_DIR}')
    out.append(f'回放模式  {core.replay_dir() or "关"}')
    y = Ykt()
    c = y.cookie
    out.append(f'cookie    {"有(%d 字符)" % len(c) if c else "无"}')
    out.append(f'身份      {"App" if core.APP_IDENTITY else "web"}')
    if c:
        try:
            rows = y.on_lesson()
            out.append(f'课堂列表  {len(rows)} 节')
            for r in rows[:5]:
                out.append(f'   · {r["lessonId"]}  {r["name"]}')
        except RuntimeError as exc:
            out.append(f'课堂列表  失败 {exc}')
    text = '\n'.join(out)
    print(text)
    log('[selftest]\n' + text)
    return 0


if __name__ == '__main__':
    import sys
    sys.exit(selftest())