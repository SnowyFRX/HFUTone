"""cxsign.py —— 学习通签到编排层。

cxapi 只管「怎么发一个请求」，这里管「什么时候发、发哪几个、结果怎么算」。

和雨课堂那套的区别，先讲清楚，免得用起来别扭：

雨课堂的签到是「老师开一次，进班就算」——一个 checkin 接口通吃。
学习通的签到是五种形态（普通/二维码/手势/位置/签到码），
每种要的参数不一样，能自动化的程度也不一样：

  普通签到      全自动（有照片要求时用配置里那张图）
  手势签到      半自动——手势得先知道，拿到后自动提交
  签到码签到    半自动——同上，码得先知道
  位置签到      全自动（要坐标，用配置里的默认位置）
  二维码签到    只能扫，扫完自动提交

所以这里的设计是：轮询只负责「发现 + 预检」，把每个签到标成
可自动 / 待输入 / 已签，前端照着渲染。自动的当场签掉，待输入的
把缺什么（手势/码/二维码/验证码）明确写进 missing 字段。

验证码和二维码一样，是「人机」环节，不硬猜。原项目也是弹框让人滑。
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from pathlib import Path

import cxapi as cx
import jwschedule
import yktcore as core

# 签到活动类型：2 签到 / 74 签退 / 54 定时签到
SIGN_ACTIVE_TYPES = (2, 74, 54)

# 能全自动的类型（手势和签到码要人先给，二维码要扫）
AUTO_TYPES = ('normal', 'location')

# 待输入类型缺什么
NEEDS_TEXT = {
    'pattern': '手势',
    'code': '签到码',
    'qrcode': '二维码',
}


# 群聊里收到的签到活动（由前端环信 Web SDK 推送上来，server 调用 set_chat_signs）
_CHAT_LOCK = threading.Lock()
_CHAT_SIGNS: list[dict] = []


def clear_chat_signs(account_uid: str = '') -> int:
    """清空群聊签到池。

    P1-4（2026-12-17 审查）：`_CHAT_SIGNS` 是模块级全局，切号后不清空的话，
    账号 A 收到的群聊签到会串进账号 B 的列表并由 B 发起探测/签到。
    传 account_uid 时只清该账号的条目，不传则全清。
    """
    au = str(account_uid or '').strip()
    with _CHAT_LOCK:
        if not au:
            n = len(_CHAT_SIGNS)
            _CHAT_SIGNS.clear()
            return n
        keep = [x for x in _CHAT_SIGNS if str(x.get('_accountUid') or '') != au]
        n = len(_CHAT_SIGNS) - len(keep)
        _CHAT_SIGNS[:] = keep
        return n


def set_chat_signs(items: list[dict], account_uid: str = '') -> int:
    """前端把 IM 消息里解析出的活动交过来，这里存着等 scan() 合并。

    环信的消息只能由客户端 SDK 收（REST 拿不到历史消息），所以「群聊签到」
    的数据来源是前端那条 WebSocket，不是后端。存最近 200 条，按 activeId 去重。
    """
    added = 0
    au = str(account_uid or '').strip()
    with _CHAT_LOCK:
        # 去重只在本账号范围内做：不同账号可能上同一位老师的课，activeId 相同
        # 但归属不同，全局去重会让后来的账号漏掉这条通知。
        seen = {str(x.get('activeId') or '').strip()
                for x in _CHAT_SIGNS
                if not au or str(x.get('_accountUid') or '') == au}
        for it in items or []:
            aid = str(it.get('activeId') or it.get('aid') or '').strip()
            if not aid or aid in seen:
                continue
            item = {
                'activeId': aid,
                'courseId': str(it.get('courseId') or '').strip(),
                'classId': str(it.get('classId') or '').strip(),
                'courseName': str(it.get('courseName') or '').strip(),
                'title': str(it.get('title') or it.get('atypeName') or '签到'),
                'desc': str(it.get('atypeName') or ''),
                'url': str(it.get('url') or ''),
                'msgTime': cx._int(it.get('msgTime'), 0),
                # P1-4：记录归属账号，读时按当前账号过滤
                '_accountUid': au,
            }
            _CHAT_SIGNS.append(item)
            seen.add(aid)
            added += 1
        del _CHAT_SIGNS[:-200]
    return added


_DIST_RE = re.compile(r'距教师指定签到地点\s*([\d.]+)\s*米')
_ERR_LOC_RE = re.compile(r'errorLocation\d*_([\d.]+)', re.IGNORECASE)


def _parse_meters(msg: str) -> float | None:
    """从「距教师指定签到地点885.0米…」或「errorLocation2_885.0」里取出距离。"""
    s = str(msg or '')
    m = _DIST_RE.search(s) or _ERR_LOC_RE.search(s)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _det3(m: list[list[float]]) -> float:
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def _solve3(rows: list[list[float]], rhs: list[float]) -> tuple[float, float, float] | None:
    """三元一次方程（Cramer）。不用 numpy —— 安卓 Chaquopy 里没有它。"""
    if len(rows) != 3 or len(rhs) != 3:
        return None
    det = _det3(rows)
    if abs(det) < 1e-9:
        return None
    out = []
    for col in range(3):
        m = [list(r) for r in rows]
        for i in range(3):
            m[i][col] = rhs[i]
        out.append(_det3(m) / det)
    return out[0], out[1], out[2]


def _solve_point(obs: list[tuple[float, float, float]]) -> tuple[float, float] | None:
    """三点定位：给定 (lat, lng, 距离米)，求目标点。

    局部平面近似（校园尺度够用）：X = lng*K*cos(lat0)、Y = lat*K，K=111320。
    每次观测给出 d^2 = (X-Xi)^2 + (Y-Yi)^2，展开后对 (X, Y, X^2+Y^2) 是线性的：

        -2*Xi*u - 2*Yi*v + w = d^2 - Xi^2 - Yi^2 ,  u=X, v=Y, w=X^2+Y^2

    三次观测解三元一次方程即可。返回 (lat, lng)，失败返回 None。
    """
    if len(obs) < 3:
        return None
    K = 111320.0
    lat0 = obs[0][0]
    coslat = math.cos(math.radians(lat0)) or 1e-6

    import itertools
    best = None
    # 取任意三点组合，解出候选点后选残差最小的一组（有噪声时更稳）
    for trio in itertools.combinations(obs, 3):
        rows, rhs = [], []
        for la, ln, d in trio:
            Xi = ln * K * coslat
            Yi = la * K
            rows.append([-2 * Xi, -2 * Yi, 1.0])
            rhs.append(d * d - Xi * Xi - Yi * Yi)
        sol = _solve3(rows, rhs)
        if sol is None:
            continue
        X, Y = sol[0], sol[1]
        la = Y / K
        ln = X / (K * coslat)
        if not (-90 <= la <= 90 and -180 <= ln <= 180):
            continue
        # 残差检验：解出来的点必须能同时解释三次观测
        resid = 0.0
        for ola, oln, d in obs:
            dx = (ln - oln) * K * coslat
            dy = (la - ola) * K
            resid += abs(math.hypot(dx, dy) - d)
        if best is None or resid < best[0]:
            best = (resid, la, ln)
    if not best:
        return None
    return best[1], best[2]


class CxSigner:
    """一个学习通账号的签到器。线程安全性交给外层 STATE.lock。"""

    def __init__(self, api: cx.Cx | None = None, signed_path: Path | None = None):
        self.api = api or cx.Cx()
        self._signed_path = Path(signed_path) if signed_path is not None else None
        self._lock = threading.RLock()
        self._cache: dict[str, dict] = {}      # courseId -> 课程
        self._last_scan = 0.0
        self._signing: set[str] = set()        # 正在签的 activeId，防重入
        # 位置签到的默认坐标，由 server 从设置里灌进来。
        # 放在这里而不是让前端每次传：5 秒窗口里没人来得及输坐标。
        self.default_location: dict = {}
        # 三角定位的提示线（公里）：超过只提示「可能跨校区」，不禁止探测
        self.probe_warn_km = 5.0
        # 腾讯地图 key（用户自己配）：地名搜索 + 坐标逆解析
        self.map_key = ''
        # 主/次两个主要地点，由 server 从设置灌入
        self.primary_location: dict = {}
        self.secondary_location: dict = {}
        # 定位点离主地点超过这个距离，判定「老师不在主地点」，切次地点
        self.place_switch_km = 10.0
        # 自动路径的探测冷却：courseId -> 冷却截止时间戳。
        # 只挡住「后台自动签到」，用户手动点永远照常探测（见 _do_sign）。
        self._probe_cool: dict[str, float] = {}
        self.probe_cooldown_sec = 30 * 60
        # 扫描时是否连「未激活」的课一起扫。教务排的课常是未激活状态，
        # 关掉会漏签到，所以默认开；但未激活课多的时候扫得慢，可在设置里关。
        self.scan_inactive = True
        # 后台补扫未激活课程的线程标记，避免重复起
        self._inactive_filling = False
        # 本地已签记录：activeId -> 时间戳。attend_info 有时回 0（接口延迟、
        # 换头），不能因此把刚签上的显示成「未签 / 已结束」。
        self._local_signed: dict = {}
        self._load_local_signed()
        # 手动加课：课程中心没收录但老师在上课的课（如商益学）。
        # 由 server 从设置灌进来，scan 时和 backclazzdata 的课合并。
        self.extra_courses: list[dict] = []
        # cpi 现查缓存：courseId|classId -> cpi
        self._cpi_cache: dict[str, str] = {}
        # 已确认过期或已签的群聊历史活动，后续扫描不再重复查 active_info + attend_info
        self._dead_chat_ids: set[str] = set()
        # 教务当前时段正在上课的课程名列表提供器：scan 时把它们置顶优先并发扫描
        self.priority_names_fn = None
        # 最近一次 scan() 顺带收集的课堂互动活动（activeType 42/43/14/11）
        self._last_interactions: list[dict] = []

    # -- 账号 --------------------------------------------------------------

    def _signed_file(self):
        return self._signed_path if self._signed_path is not None else (
            core.CONFIG_DIR / 'cx-signed.json')

    def _load_local_signed(self) -> None:
        try:
            p = self._signed_file()
            if p is None:
                return
            raw = json.loads(p.read_text('utf-8'))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        cutoff = time.time() - 30 * 86400
        for k, v in raw.items():
            try:
                ts = float(v)
            except (TypeError, ValueError):
                continue
            if ts >= cutoff:
                self._local_signed[str(k)] = ts

    def _save_local_signed(self) -> None:
        try:
            cutoff = time.time() - 30 * 86400
            keep = {k: v for k, v in self._local_signed.items() if v >= cutoff}
            if len(keep) > 200:
                keep = dict(sorted(keep.items(), key=lambda kv: kv[1])[-200:])
            self._local_signed = keep
            p = self._signed_file()
            if p is None:
                return
            p.write_text(json.dumps(keep, ensure_ascii=False), 'utf-8')
        except OSError:
            pass

    def _mark_local_signed(self, aid: str) -> None:
        if not aid:
            return
        self._local_signed[aid] = time.time()
        self._save_local_signed()

    def is_local_signed(self, aid: str) -> bool:
        return bool(aid) and aid in self._local_signed

    def _note_probe(self, notes: dict, meters: float, probe: bool) -> None:
        """探测失败时给前端留提示。

        probe=True 是自动路径：不打断、不留纸条，直接返回失败。
        probe=False 是手动路径：告诉用户还能不能再试，以及距离是否离谱。
        提示线 probe_warn_km 就在这里生效（设置 → 位置里可改）。
        """
        if probe:
            return
        notes['probeAvailable'] = True
        km = float(meters or 0) / 1000.0
        warn = float(getattr(self, 'probe_warn_km', 5.0) or 5.0)
        if km >= warn:
            notes['probeHint'] = ('距签到点约 %.1f 公里，可能不是这个校区；'
                                  '仍可点「自动定位」再试' % km)

    def _probe_cooled(self, course_id: str) -> bool:
        """这门课是不是刚探测失败过、还在冷却期里。"""
        if not course_id:
            return False
        until = self._probe_cool.get(course_id) or 0.0
        if until <= time.time():
            self._probe_cool.pop(course_id, None)
            return False
        return True

    def _probe_mark_failed(self, course_id: str) -> None:
        if not course_id:
            return
        self._probe_cool[course_id] = time.time() + float(self.probe_cooldown_sec or 0)
        if len(self._probe_cool) > 200:
            now = time.time()
            self._probe_cool = {k: v for k, v in self._probe_cool.items() if v > now}

    def _probe_mark_ok(self, course_id: str) -> None:
        if course_id:
            self._probe_cool.pop(course_id, None)

    @property
    def ready(self) -> bool:
        return self.api.ready

    def profile(self) -> dict:
        return self.api.profile()

    # -- 扫描 --------------------------------------------------------------

    def rescan_course(self, course: dict) -> list[dict]:
        """只扫一门课，返回当前活动的 described 列表（签到失败后用，1~2 个请求）。

        与 scan() 的区别：不遍历课程列表、不扫未激活课，只问这一门课有没有变化。
        老师重新发起活动、换了 enc 时，重扫能拿到最新状态，比死磕旧 item 有用。
        """
        cid = str((course or {}).get('courseId') or '')
        cls = str((course or {}).get('classId') or '')
        if not (cid and cls):
            return []
        try:
            acts = self.api.activities(cid, cls, str((course or {}).get('cpi') or '')) or []
        except Exception as exc:                     # noqa: BLE001
            core.log(f'[学习通] 失败重扫课程异常 {course.get("name")}: {exc}')
            return []
        out: list[dict] = []
        for a in acts:
            if not isinstance(a, dict):
                continue
            try:
                out.append(self._describe(course, a))
            except Exception:                        # noqa: BLE001
                continue
        return out

    # 并发数：10 → 3。请求总数不变，但摊开时间，不在几秒内打出几百个请求
    # （2026-12-10 被封 24 小时：清数据重登后 3 秒内 10 线程扫全部课程）。
    SCAN_WORKERS = 3

    def _scan_batch(self, courses: list[dict], workers: int | None = None):
        """并发扫一批课程的活动。返回 (signs, ok_course_ids, ok_course_names, have, course_live, interactions)。"""
        def _one(course: dict):
            try:
                return course, self.api._raw_activities(course['courseId'],
                                                        course['classId'],
                                                        course['cpi']), True
            except Exception as exc:                       # noqa: BLE001
                core.log(f'[学习通] 取活动失败 {course.get("name")}: {exc}')
                return course, [], False

        try:
            from concurrent.futures import ThreadPoolExecutor
            n = int(workers or self.SCAN_WORKERS or 3)
            with ThreadPoolExecutor(max_workers=max(1, n)) as pool:
                results = list(pool.map(_one, courses))
        except ImportError:                                # 极老环境兜底
            results = [_one(c) for c in courses]

        signs: list[dict] = []
        interactions: list[dict] = []
        have: set[str] = set()
        ok_course_ids: set[str] = set()
        ok_course_names: set[str] = set()
        # 每门课本次实际扫到的签到活动 id：用来判断群聊活动是不是真的结束，
        # 而不是把「这门课这次没扫到（可能 joinclasstime 失败）」当成「没有活动」。
        course_live: dict[str, set[str]] = {}
        name_counts: dict[str, int] = {}
        for c in courses:
            nm = str(c.get('name') or '').strip()
            if nm:
                name_counts[nm] = name_counts.get(nm, 0) + 1
        for course, acts, ok_flag in results:
            cid0 = str(course.get('courseId') or '').strip()
            nm0 = str(course.get('name') or '').strip()
            if ok_flag:
                if cid0:
                    ok_course_ids.add(cid0)
                    course_live.setdefault(cid0, set())
                if nm0 and name_counts.get(nm0) == 1:
                    ok_course_names.add(nm0)
            for a in acts or []:
                if not a.get('status'):
                    continue
                t = cx._int(a.get('type'), 0)
                _nm = str(a.get('name') or '') + str(a.get('desc') or '')
                if t in SIGN_ACTIVE_TYPES or '签到' in _nm:
                    aid = str(a.get('activeId') or '').strip()
                    if not aid:
                        continue
                    if cid0:
                        course_live.setdefault(cid0, set()).add(aid)
                    if aid in have:
                        continue
                    attend = {}
                    try:
                        attend = self.api.attend_info(aid)
                    except Exception:                      # noqa: BLE001
                        pass
                    if cx._int(attend.get('status'), 0) == 1:
                        continue
                    a['_attend'] = attend
                    item = self._describe(course, a)
                    if item.get('ended') or item.get('signed'):
                        continue
                    have.add(aid)
                    signs.append(item)
                elif t in (42, 43, 14, 11, 5):
                    row = dict(a)
                    row['courseId'] = cid0
                    row['classId'] = str(course.get('classId') or '')
                    row['courseName'] = nm0
                    interactions.append(row)
        return signs, ok_course_ids, ok_course_names, have, course_live, interactions

    def scan(self, force: bool = False, ttl: float = 90.0,
             fast: bool = False) -> dict:
        """扫一遍所有在上的课，收集进行中的签到活动。

        返回 {ok, courses, signs, error}。signs 里每项都带 can_auto / missing，
        前端照这个渲染按钮，不用自己猜类型。
        """
        if not self.ready:
            return {'ok': False, 'courses': [], 'signs': [], 'error': '未登录'}
        now = time.time()
        if not force and now - self._last_scan < ttl and self._cache:
            return self._snapshot()

        # 位置签到要拿 sc/cid 做签名，而它们来自 getUserInfo 的 clientId。
        # 老登录态（尤其之前 RSA 解包有 bug 时期登录的）里 device 是空的，
        # 直接签会 500。这里补一次，拿到就落盘，下次不用再补。
        if not self.api.device.get('sc'):
            try:
                self.api.refresh_user()
                core.log(f'[学习通] 补拉 device: sc={bool(self.api.device.get("sc"))}')
            except Exception as exc:                        # noqa: BLE001
                core.log(f'[学习通] 补拉 device 失败: {exc}')

        # include_rest=True：state=0 的班也扫。教务排的课常常还没"激活"，
        # 早先过滤掉它们，结果老师发起签到这边一片空白。
        try:
            courses = self.api.courses(include_rest=True)
        except TypeError:                                  # 老签名兜底
            courses = self.api.courses()
        rest = [c for c in courses if c.get('inactive')]
        if not self.scan_inactive:
            # 用户在设置里关掉了「扫未激活课程」：直接从待扫列表剔除
            if rest:
                core.log(f'[学习通] {len(rest)} 门未激活已按设置跳过')
            courses = [c for c in courses if not c.get('inactive')]
            rest = []
        elif rest:
            core.log(f'[学习通] 其中 {len(rest)} 门未激活')
        # 合并手动加课：课程中心没收录、但老师在上课的课（如商益学"乐"）。
        for ec in self.extra_courses:
            cid = str(ec.get('courseId') or '')
            lid = str(ec.get('classId') or '')
            if not cid or not lid:
                continue
            # 课程中心已有就跳过，避免重扫
            if any(c['courseId'] == cid and c['classId'] == lid for c in courses):
                continue
            cpi = str(ec.get('cpi') or '')
            if not cpi:
                cpi = self._lookup_cpi(cid, lid)
            courses.append({
                'courseId': cid, 'classId': lid, 'cpi': cpi,
                'name': str(ec.get('name') or '') or f'{cid}',
                'teacher': '',
                'manual': True,
            })
        if not courses:
            return {'ok': False, 'courses': [], 'signs': [],
                    'error': '没有取到课程（登录可能已失效）'}

        signs: list[dict] = []

        # 按教务课表当前在上的课程置顶优先并发扫描（且在 fast 模式下也不跳过）
        priority_ids: set[str] = set()
        if callable(getattr(self, 'priority_names_fn', None)):
            try:
                active_names = [str(n) for n in (self.priority_names_fn() or []) if n]
            except Exception:                              # noqa: BLE001
                active_names = []
            if active_names:
                for c in courses:
                    cname = str(c.get('name') or '')
                    if cname and any(jwschedule.course_names_match(cname, an) for an in active_names):
                        priority_ids.add(str(c.get('courseId') or ''))

        # fast 模式：先只扫「已激活」及当前正在上课的课程，未激活且不在上的放后台补扫
        pending_rest = [c for c in rest if str(c.get('courseId') or '') not in priority_ids] if (fast and rest) else []
        skip_ids = {str(c.get('courseId') or '') for c in pending_rest}
        target = ([c for c in courses
                   if str(c.get('courseId') or '') not in skip_ids]
                  if skip_ids else list(courses))
        if priority_ids and target:
            target.sort(key=lambda c: 0 if str(c.get('courseId') or '') in priority_ids else 1)
        signs, ok_course_ids, ok_course_names, have, course_live, interactions = self._scan_batch(target)

        # 群聊里的签到通知并进同一份列表：只补「课程中心没收录的班」或「本次未扫到的进行中活动」，
        # 已经在 ok_course_ids 扫过但不在 have 里的旧群聊通知说明早已结束或已签，直接淘汰。
        for item in self._chat_signs(ok_course_ids=ok_course_ids,
                                     ok_course_names=ok_course_names,
                                     known_live_ids=have,
                                     known_live_by_course=course_live):
            aid = str(item.get('activeId') or '').strip()
            if not aid or aid in have:
                continue
            have.add(aid)
            signs.append(item)

        # 最新发起的签到排在最前面，避免同名多场时误点老签到
        signs.sort(key=lambda x: cx._int(x.get('startTime'), 0), reverse=True)

        with self._lock:
            now_ms = int(time.time() * 1000)
            have_ids = {str(s.get('activeId') or '') for s in signs}
            preserved = []
            for old in getattr(self, '_last_signs', []):
                oid = str(old.get('activeId') or '')
                if not oid or oid in have_ids or not old.get('fromChat'):
                    continue
                end_ts = cx._int(old.get('endTime'), 0)
                if 0 < end_ts < 10**12:
                    end_ts *= 1000
                start_ts = cx._int(old.get('startTime'), 0)
                if 0 < start_ts < 10**12:
                    start_ts *= 1000
                undated_fresh = (not end_ts) and (
                    not start_ts or (now_ms - start_ts) <= 2 * 3600 * 1000
                )
                if not old.get('ended') and (
                    (end_ts and end_ts > now_ms) or undated_fresh
                ):
                    preserved.append(old)
                    have_ids.add(oid)
            self._cache = {c['courseId']: c for c in courses}
            self._last_scan = now
            self._last_signs = (preserved + signs)[:80]
            self._last_interactions = interactions

        if pending_rest and not self._inactive_filling:
            self._inactive_filling = True

            def _fill_inactive():
                try:
                    extra, _, _, _, _, extra_inter = self._scan_batch(pending_rest)
                    if extra:
                        with self._lock:
                            merged = {str(x.get('activeId')): x
                                      for x in getattr(self, '_last_signs', [])}
                            for x in extra:
                                merged.setdefault(str(x.get('activeId')), x)
                            self._last_signs = sorted(
                                merged.values(),
                                key=lambda z: cx._int(z.get('startTime'), 0),
                                reverse=True)
                        core.log(f'[学习通] 后台补扫未激活课程，再补 {len(extra)} 条签到')
                    if extra_inter:
                        with self._lock:
                            merged_i = {str(x.get('activeId')): x
                                        for x in getattr(self, '_last_interactions', [])}
                            for x in extra_inter:
                                merged_i.setdefault(str(x.get('activeId')), x)
                            self._last_interactions = list(merged_i.values())
                except Exception as exc:               # noqa: BLE001
                    core.log(f'[学习通] 补扫未激活课程失败：{exc}')
                finally:
                    self._inactive_filling = False

            threading.Thread(target=_fill_inactive, name='cx-fill-inactive',
                             daemon=True).start()

        return self._snapshot()

    def clear_runtime_cache(self) -> None:
        """登出或切号时清空本账号在内存里的课程/签到/互动缓存，避免跨号残留。"""
        with self._lock:
            self._cache.clear()
            self._last_signs = []
            self._last_interactions = []
            self._dead_chat_ids.clear()
            self._cpi_cache.clear()
            self._last_scan = 0.0

    def _snapshot(self) -> dict:
        with self._lock:
            rows = list(self._cache.values())
            signs = list(getattr(self, '_last_signs', []))
        return {'ok': True, 'courses': rows,
                'inactive': sum(1 for c in rows if c.get('inactive')),
                'signs': signs, 'error': ''}

    def upsert_im_sign(self, item: dict) -> bool:
        """零网络把 IM 实时推送或秒签补全的活动并入 _last_signs，课堂页无需手动刷新即可看到。"""
        if not isinstance(item, dict):
            return False
        aid = str(item.get('activeId') or item.get('aid') or '').strip()
        if not aid:
            return False
        row = dict(item)
        row['activeId'] = aid
        row['fromChat'] = True
        row.setdefault('courseName', str(item.get('courseName') or '班级群签到'))
        row.setdefault('name', str(item.get('name') or item.get('title')
                                   or item.get('atypeName') or '签到'))
        row.setdefault('typeName', str(item.get('typeName')
                                       or item.get('atypeName') or '签到'))
        row.setdefault('signed', bool(item.get('signed')))
        row.setdefault('ended', bool(item.get('ended')))
        if 'missing' not in row or not isinstance(row.get('missing'), list):
            row['missing'] = list(item.get('missing') or [])
        with self._lock:
            signs = list(getattr(self, '_last_signs', []))
            for idx, old in enumerate(signs):
                if str(old.get('activeId') or '') != aid:
                    continue
                if old.get('signed') and not row.get('signed'):
                    return False
                merged = dict(old)
                for k, v in row.items():
                    if k == 'missing':
                        if v or row.get('signed'):
                            merged[k] = list(v)
                    elif k == 'startTime':
                        if cx._int(v, 0) > 0:
                            merged[k] = v
                    elif v not in ('', None):
                        merged[k] = v
                if not cx._int(merged.get('startTime'), 0):
                    merged['startTime'] = (cx._int(merged.get('msgTime'), 0)
                                           or int(time.time() * 1000))
                signs[idx] = merged
                self._last_signs = signs
                return True
            if not cx._int(row.get('startTime'), 0):
                row['startTime'] = (cx._int(row.get('msgTime'), 0)
                                    or int(time.time() * 1000))
            signs.insert(0, row)
            self._last_signs = signs[:80]
            return True

    def mark_signed(self, item: dict) -> bool:
        """单一真相源：把指定签到活动标记为已签并写入 _last_signs。"""
        if not isinstance(item, dict):
            return False
        done_item = dict(item)
        done_item.update({
            'signed': True,
            'status': 1,
            'statusText': '已签到',
            'canAuto': False,
            'missing': [],
            'ended': False,
        })
        return self.upsert_im_sign(done_item)

    def cached_courses(self) -> list[dict]:
        """最近一次 scan() 拿到的课程列表（只读副本）。"""
        with self._lock:
            return list(self._cache.values())

    def cached_raw_interactions(self) -> list[dict]:
        """最近一次 scan() 顺带收集的课堂互动活动（activeType 42/43/14/11/5）。"""
        with self._lock:
            return list(getattr(self, '_last_interactions', []))

    def _lookup_cpi(self, course_id: str, class_id: str) -> str:
        """手动加课没填 cpi 时，用 clazzperson 现查一次（结果缓存）。"""
        key = f'{course_id}|{class_id}'
        if key in self._cpi_cache:
            return self._cpi_cache[key]
        cpi = ''
        try:
            data = self.api._get(
                cx.MOOC_API + '/gas/clazzperson',
                {'courseid': course_id, 'clazzid': class_id, 'userid': self.api.uid,
                 'personid': '', 'view': 'json',
                 'fields': 'clazzid,popupagreement,personid'})
            d = self.api._json(data)
            rows = d.get('data') or []
            if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                cpi = str(rows[0].get('personid') or '')
        except Exception:                                   # noqa: BLE001
            cpi = ''
        self._cpi_cache[key] = cpi
        return cpi

    def _chat_signs(self, max_groups: int = 10, max_msgs: int = 15,
                    ok_course_ids: set[str] | None = None,
                    ok_course_names: set[str] | None = None,
                    known_live_ids: set[str] | None = None,
                    known_live_by_course: dict[str, set[str]] | None = None) -> list[dict]:
        """从班级群里捞签到通知。

        课程中心不收的班（教务后台直接排的）在活动列表里查不到，但群里会收到
        签到消息——course_helper 覆盖这块就是靠 IM（push/easemob.dart）。
        这里只做"刷新时顺手看一眼"，不是常驻监听。

        进来的活动和扫出来的走同一套 _describe，前端不用区分来源；
        只额外带一个 fromChat，用来在行上标一下"群聊"。
        """
        out: list[dict] = []
        ok_cids = ok_course_ids or set()
        ok_names = ok_course_names or set()
        live_aids = known_live_ids or set()
        # 前端/后端 IM 推上来的活动
        # P1-4：只取本账号的条目。未标记归属的（旧数据）一并放行，保持兼容。
        _self_uid = str(getattr(self.api, 'uid', '') or '').strip()
        with _CHAT_LOCK:
            if _self_uid:
                chat_items = [
                    x for x in _CHAT_SIGNS
                    if not str(x.get('_accountUid') or '').strip()
                    or str(x.get('_accountUid') or '').strip() == _self_uid
                ]
            else:
                chat_items = list(_CHAT_SIGNS)
        if chat_items:
            early_dead: list[str] = []
            candidates: list[dict] = []
            with self._lock:
                dead_snapshot = set(self._dead_chat_ids)
            now_ms0 = time.time() * 1000
            for it in chat_items:
                aid0 = str(it.get('activeId') or '').strip()
                if not aid0 or aid0 in dead_snapshot or self.is_local_signed(aid0):
                    continue
                cid0 = str(it.get('courseId') or '').strip()
                klid0 = str(it.get('classId') or '').strip()
                nm0 = str(it.get('courseName') or '').strip()
                # 环信群聊消息有时不带 courseId/classId，从 sign_detail 补齐并直接检查活动生死
                if (not cid0 or cid0 not in ok_cids) and hasattr(self.api, 'sign_detail'):
                    try:
                        sd = self.api.sign_detail(aid0) or {}
                        if isinstance(sd, dict) and sd:
                            cid0 = cid0 or str(sd.get('courseId') or '').strip()
                            klid0 = klid0 or str(sd.get('clazzId') or sd.get('classId') or '').strip()
                            it['courseId'] = cid0
                            it['classId'] = klid0
                            sd_st = sd.get('status') if sd.get('status') is not None else sd.get('activeStatus')
                            sd_end = cx._int(sd.get('endTime') or sd.get('endtime'), 0)
                            if ((sd_st is not None and cx._int(sd_st, 1) == 2)
                                    or (sd_end > 0 and now_ms0 > sd_end)):
                                early_dead.append(aid0)
                                continue
                    except Exception:                      # noqa: BLE001
                        pass
                # 如果这门课刚刚在课程中心成功扫过（按 ID 或唯一课名匹配），而不在存活列表里 -> 必然已结束或已签
                if (cid0 and cid0 in ok_cids) or (not cid0 and nm0 and nm0 in ok_names):
                    if cid0:
                        live_set = None
                        if known_live_by_course is not None:
                            live_set = known_live_by_course.get(cid0)
                        # 只有这门课本次确实扫到了活动、且该 aid 不在其中，才判群聊通知已结束；
                        # 扫到 0 个（可能 joinclasstime 失败漏检）时保留，别两路一起丢。
                        if live_set and aid0 not in live_set:
                            early_dead.append(aid0)
                            continue
                    elif aid0 not in live_aids:
                        # 缺 courseId 的群聊消息只能按课程名匹配，用全局存活集合判死
                        early_dead.append(aid0)
                        continue
                candidates.append(it)

            # 对课程中心未收录的群聊班级，按 (courseId, classId) 查一次 student/activelist 判存活
            live_by_cls: dict[tuple[str, str], set[str] | None] = {}
            if hasattr(self.api, 'live_active_ids'):
                for it in candidates:
                    cid0 = str(it.get('courseId') or '').strip()
                    klid0 = str(it.get('classId') or '').strip()
                    if cid0 and klid0 and cid0 not in ok_cids and (cid0, klid0) not in live_by_cls:
                        try:
                            live_by_cls[(cid0, klid0)] = self.api.live_active_ids(cid0, klid0)
                        except Exception:                  # noqa: BLE001
                            live_by_cls[(cid0, klid0)] = None

            pending: list[dict] = []
            for it in candidates:
                aid0 = str(it.get('activeId') or '').strip()
                cid0 = str(it.get('courseId') or '').strip()
                klid0 = str(it.get('classId') or '').strip()
                cls_live = live_by_cls.get((cid0, klid0))
                if cls_live is not None and aid0 not in cls_live:
                    early_dead.append(aid0)
                    continue
                pending.append(it)

            if early_dead:
                with self._lock:
                    self._dead_chat_ids.update(early_dead)

            def _one_chat(it: dict):
                course = {'courseId': it.get('courseId') or '',
                          'classId': it.get('classId') or '',
                          'cpi': '', 'name': it.get('courseName') or '',
                          'teacher': '', 'manual': False, 'inactive': False}
                act = {'activeId': it['activeId'], 'name': it.get('title') or '签到',
                       'desc': it.get('desc') or '', 'url': it.get('url') or '',
                       'startTime': 0, 'endTime': 0, 'signType': '', 'status': 0,
                       'msgTime': cx._int(it.get('msgTime'), 0)}
                try:
                    item = self._describe(course, act)
                except Exception as exc:                   # noqa: BLE001
                    core.log(f'[群聊] 活动 {it["activeId"]} 解析失败：{exc}')
                    return None
                item['fromChat'] = True
                return item

            if pending:
                try:
                    from concurrent.futures import ThreadPoolExecutor
                    with ThreadPoolExecutor(max_workers=8) as pool:
                        described = list(pool.map(_one_chat, pending))
                except ImportError:                        # 极老环境兜底
                    described = [_one_chat(it) for it in pending]
                now_ms = time.time() * 1000
                dead: list[str] = []
                for item in described:
                    if not item:
                        continue
                    end_ts = cx._int(item.get('endTime'), 0)
                    is_expired = bool(end_ts) and now_ms > end_ts
                    if item.get('ended') or is_expired or item.get('signed'):
                        dead.append(str(item.get('activeId') or ''))
                        continue
                    out.append(item)
                if dead:
                    with self._lock:
                        self._dead_chat_ids.update(d for d in dead if d)
            # 只要 Web SDK 已经有数据，绝不回落到必 404 的 REST 拉取
            return out
        im = (self.api.store.get_user() or {}).get('imAccount') or {}
        user = str(im.get('userName') or '')
        pwd = str(im.get('password') or '')
        if not user or not pwd:
            return []
        try:
            import cxchat
            tok, err = cxchat.login(user, pwd)
            if err:
                core.log(f'[群聊] 登录失败：{err}')
                return []
            groups = cxchat.joined_groups(tok, user)
            for g in groups[:max_groups]:
                try:
                    msgs = cxchat.group_messages(tok, g['groupId'], limit=max_msgs)
                except Exception:                          # noqa: BLE001
                    continue
                for a in cxchat.activities_from_messages(msgs):
                    # 群里也发作业/讨论，只留签到
                    label = (a.get('atypeName') or '') + (a.get('title') or '') \
                        + (a.get('subTitle') or '')
                    if '签到' not in label:
                        continue
                    course = {'courseId': a.get('courseId') or '',
                              'classId': a.get('classId') or '',
                              'cpi': '', 'name': a.get('courseName') or '',
                              'teacher': '', 'manual': False, 'inactive': False}
                    act = {'activeId': a['activeId'],
                           'name': a.get('title') or '签到',
                           'desc': a.get('subTitle') or '',
                           'url': a.get('url') or '',
                           'startTime': 0, 'endTime': 0,
                           'signType': '', 'status': 0}
                    try:
                        item = self._describe(course, act)
                    except Exception as exc:               # noqa: BLE001
                        core.log(f'[群聊] 活动 {a["activeId"]} 解析失败：{exc}')
                        continue
                    item['fromChat'] = True
                    out.append(item)
        except Exception as exc:                           # noqa: BLE001
            core.log(f'[群聊] 拉取失败（不影响课程扫描）：{exc}')
        return out

    @staticmethod
    def _infer_sign_type_from_label(name: str, desc: str = '') -> str:
        """active_info 超时/限流失败时，根据群聊标题兜底推断签到类型，避免手势/二维码误标成「可直接签」。"""
        label = f'{name or ""} {desc or ""}'
        if '二维码' in label:
            return 'qrcode'
        if '手势' in label:
            return 'pattern'
        if '签到码' in label:
            return 'code'
        if '位置' in label or '定位' in label:
            return 'location'
        if '普通签到' in label:
            return 'normal'
        return ''

    def _describe(self, course: dict, act: dict) -> dict:
        """把一个活动补成「前端能直接渲染」的样子。"""
        aid = act['activeId']
        info = {}
        try:
            info = self.api.active_info(aid) or {}
        except Exception:                                  # noqa: BLE001
            info = {}
        info_ok = isinstance(info, dict) and bool(info)

        sign_type = act.get('signType')
        inferred_type = ''
        if not sign_type and info.get('otherId') is not None:
            sign_type = cx._sign_type_from_index(cx._int(info.get('otherId')))
        if not sign_type:
            inferred_type = self._infer_sign_type_from_label(
                str(act.get('name') or ''), str(act.get('desc') or ''))
            sign_type = inferred_type
        sign_type = sign_type or 'normal'

        attend = act.get('_attend') if isinstance(act.get('_attend'), dict) else None
        if attend is None:
            attend = {}
            try:
                attend = self.api.attend_info(aid) or {}
            except Exception:                              # noqa: BLE001
                attend = {}
        status = cx._int(attend.get('status'), 0)

        need_captcha = cx._int(info.get('showVCode')) == 1
        need_face = cx._int(info.get('openCheckFaceFlag')) == 1
        need_photo = cx._int(info.get('ifphoto')) == 1
        # 位置限制不限于 location 类型：二维码/手势/签到码/普通都可能叠加范围限制
        place = str(info.get('locationText') or '')
        rng = str(info.get('locationRange') or '')
        need_location = (sign_type == 'location') or bool(place) or (cx._int(rng, 0) > 0)

        missing = []
        if status == 1:
            pass
        elif sign_type in NEEDS_TEXT:
            missing.append(NEEDS_TEXT[sign_type])
        if need_captcha and status != 1:
            missing.append('验证码')
        if need_face and status != 1:
            missing.append('人脸')
        if need_photo and status != 1:
            missing.append('照片')

        # 发起时间与截止时间：群聊通知的 act 里 startTime/endTime 都是 0，
        # 必须从 active_info 补齐，同时检查 getPPTActiveInfo.status == 2（教师已手动结束）。
        start_ts = (cx._int(act.get('startTime'), 0)
                    or cx._int(info.get('starttime'), 0)
                    or cx._int(act.get('msgTime'), 0))
        end_ts = (cx._int(act.get('endTime'), 0)
                  or cx._int(info.get('endtime'), 0)
                  or cx._int(info.get('endTime'), 0))
        if not end_ts and start_ts:
            dur = (cx._int(info.get('createPageTimeLong'), 0)
                   or cx._int(info.get('timeLong'), 0))
            if dur > 0:
                end_ts = start_ts + dur
        active_ended = (
            (info.get('status') is not None and cx._int(info.get('status'), 1) == 2)
            or (info.get('activeStatus') is not None and cx._int(info.get('activeStatus'), 1) == 2)
            or status in (5, 11)
        )
        expired = active_ended or (bool(end_ts) and time.time() * 1000 > end_ts)

        # 位置签到只有在设置里配了坐标才算能自动——没坐标的话
        # 一键签到跑到它那儿必然停在「缺位置」，不如老实标成要输入。
        def _valid_loc(d: dict | None) -> bool:
            return bool(d and str(d.get('address') or '')
                        and d.get('lat') is not None and d.get('lng') is not None)

        has_loc = (_valid_loc(self.primary_location)
                   or _valid_loc(self.secondary_location)
                   or _valid_loc(self.default_location))
        # 若既没从课程列表/标题拿到明确类型、也没拉到 active_info（例如群聊旧活动被限流/已失效），
        # 不能草率标成「可直接签」；但实时 IM 明确标注「普通签到 / 位置签到」时保留自动签资格。
        verified_type = info_ok or bool(act.get('signType')) or bool(inferred_type)
        can_auto = (status == 0 and verified_type and sign_type in AUTO_TYPES
                    and not need_captcha and not need_photo and not expired
                    and (not need_face or cx.has_local_face())
                    and (not need_location or has_loc))
        if need_location and not has_loc and status == 0 and '位置' not in missing:
            missing.append('位置')

        # attend_info 回 0 但本地刚签成功：只在「活动已结束」或「状态没拿到」
        # 这两种情况下用本地记录兜底。进行中且服务端明确回 0 时仍然信服务端，
        # 免得把一次真失败说成已签。
        local_signed = self.is_local_signed(aid)
        attend_missing = not attend
        eff_status = 1 if (status == 0 and local_signed
                           and (expired or attend_missing)) else status

        return {
            'activeId': aid,
            'courseId': course['courseId'],
            'classId': course['classId'],
            'cpi': course['cpi'],
            'courseName': course['name'],
            'name': act['name'],
            'desc': act['desc'],
            'url': act['url'],
            'startTime': start_ts,
            'endTime': end_ts,
            'ended': bool(expired),
            'signType': sign_type,
            'status': eff_status,
            'statusText': cx.STATUS_TEXT.get(
                eff_status, '未签到' if eff_status == 0 else ''),
            'signed': eff_status != 0,
            # 要验证码的不算「能自动」：验证码是人机环节，一键自动签不了，
            # 放进 canAuto 只会让一键签到每次多一条必然失败，没意义。
            'canAuto': can_auto,
            'missing': missing,
            'needCaptcha': need_captcha,
            'needFace': need_face,
            'needPhoto': need_photo,
            'needLocation': need_location,
            'numberCount': cx._int(info.get('numberCount')),
            'place': place,
            'range': rng,
            'infoOk': info_ok,
        }

    # -- 签到 --------------------------------------------------------------

    def sign(self, item: dict, *, pattern: str = '', code: str = '',
             enc: str = '', enc2: str = '', address: str = '',
             lat: float | None = None, lng: float | None = None,
             validate: str = '', photo_path: str = '', face_path: str = '',
             with_face: bool = False, probe: bool = True,
             trigger: str = 'manual') -> dict:
        """签一个。item 是 scan() 里那一项，支持多种签到条件正交堆叠。

        返回 {ok, status, detail, needs}：
          needs 非空表示还差东西，前端拿它决定弹什么框。
        """
        aid = str(item.get('activeId') or '')
        cid = str(item.get('courseId') or '')
        url = str(item.get('url') or '')
        st = str(item.get('signType') or 'normal')

        if not aid or not cid:
            return {'ok': False, 'status': 'failed', 'detail': '缺少活动或课程 id',
                    'needs': []}

        with self._lock:
            if aid in self._signing:
                return {'ok': False, 'status': 'busy', 'detail': '这一条正在签',
                        'needs': []}
            self._signing.add(aid)
        try:
            return self._do_sign(item, st, aid, cid, url, pattern, code, enc,
                                 address, lat, lng, validate, photo_path,
                                 face_path, with_face, probe, enc2=enc2,
                                 trigger=trigger)
        finally:
            with self._lock:
                self._signing.discard(aid)

    @staticmethod
    def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
        r = 6371.0
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = p2 - p1
        dl = math.radians(lng2 - lng1)
        a = (math.sin(dp / 2) ** 2
             + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
        return 2 * r * math.asin(min(1.0, math.sqrt(a)))

    def _probe_offset_deg(self, d0: float, lat: float) -> tuple[float, float]:
        """按当前距离自适应探测偏移，返回 (纬度偏移, 经度偏移)，单位度。

        固定 0.01°（约 1.1km）在两头都不合适：d0 只有几百米时探测点可能直接
        跳出范围、三角形病态；d0 十几公里时位移相对误差太小，解出来的点偏。
        取 d0 的 55% 作目标位移，夹在 350m ~ 3km。经度 1° 的实际长度随纬度
        收缩，所以要除以 cos(lat)，否则两个探测点不等距，解会系统偏。
        """
        km = max(0.0, float(d0 or 0)) / 1000.0
        want = max(0.35, min(3.0, km * 0.55))
        d_lat = want / 111.32
        cos_lat = math.cos(math.radians(max(-80.0, min(80.0, float(lat or 0)))))
        d_lng = want / (111.32 * max(0.15, cos_lat))
        return d_lat, d_lng

    def _locate_only(self, la: float, ln: float, d0: float, submit_fn):
        """三点定位，返回 (lat, lng, hit)；拿不到坐标返回 None。

        hit=True 表示某个探测点直接签上了 —— 服务端已经记账，调用方不要再
        提交一次，否则同一次签到会在老师后台留下两条记录。
        """
        d_lat, d_lng = self._probe_offset_deg(d0, la)
        obs = [(la, ln, d0)]
        for plat, plng in ((la + d_lat, ln), (la, ln + d_lng)):
            try:
                pok, pmsg = submit_fn(plat, plng)
            except Exception as exc:                     # noqa: BLE001
                core.log(f'[学习通] 坐标探测失败：{exc}')
                continue
            if pok or '已签到' in str(pmsg or ''):
                core.log(f'[学习通] 探测点直接命中：{plat:.6f},{plng:.6f}')
                return plat, plng, True
            d = _parse_meters(pmsg)
            if d is None:
                core.log('[学习通] 探测点没回距离，停止定位')
                break
            obs.append((plat, plng, d))
        pt = _solve_point(obs)
        if not pt:
            return None
        return pt[0], pt[1], False

    def _reverse_addr(self, lat: float, lng: float) -> str:
        """坐标 → 地址描述。没配 key 或地图服务挂了就沿用旧地址。"""
        key = str(getattr(self, 'map_key', '') or '')
        try:
            import cxgeo
            # key 留空也可以：cxgeo 里有内置的公共 key，用户不用自己申请
            info, err = cxgeo.reverse(lat, lng, key)
        except Exception as exc:                         # noqa: BLE001
            core.log(f'[学习通] 逆地理不可用：{exc}')
            return ''
        if err or not info:
            if err:
                core.log(f'[学习通] 逆地理失败：{err}')
            return ''
        return str(info.get('address') or info.get('short') or '').strip()

    def _sign_location_auto(self, cid, aid, url, addr, la, ln, d0, item, submit,
                            depth: int = 0):
        """两层：主地点附近定位 → 逆地理 → 用新地址提交；离主地点太远才切次地点。

        submit(lat, lng, addr) 由调用方闭包提供（带 validate / face）。
        """
        if depth > 1:
            return False, f'两个主要地点都没命中（距签到点 {d0:.0f} 米）'

        found = self._locate_only(la, ln, d0, lambda a, b: submit(a, b, addr))
        if not found:
            return False, f'坐标探测失败（距签到点 {d0:.0f} 米）'
        t_lat, t_lng, hit = found

        # 地址优先级：老师填的地点名 > 逆地理 > 本机配置的地址。
        # 老师看到的就是 locationText 那行字，提交它最不会引起疑问，也省一次
        # 逆地理（额度紧张时有用）；没填才去反解。
        teacher_place = str(item.get('place') or '').strip()
        if teacher_place:
            new_addr = teacher_place
            addr_source = 'teacher'
        else:
            fresh_addr = self._reverse_addr(t_lat, t_lng)
            if fresh_addr:
                new_addr = fresh_addr
                addr_source = 'map'
            else:
                new_addr = addr
                addr_source = 'local'
        item['_calibrated'] = {
            'lat': t_lat, 'lng': t_lng, 'address': new_addr,
            'addrSource': addr_source,
        }

        if hit:
            # 探测点已经签上了，不再重复提交。但如果地址和原地址不同（老师
            # 填的名字 / 逆地理结果），补交一次把地址改正，否则页面上会一直
            # 显示「新坐标 + 旧地址」（服务端对已签到的重复提交只会回
            # 「已签到」，不会重复记账）。
            if new_addr and new_addr != addr:
                core.log('[学习通] 探测命中但地址不一致，补交一次修正地址')
                submit(t_lat, t_lng, new_addr)
            return True, '签到成功（坐标已自动校准）'

        ok, msg = submit(t_lat, t_lng, new_addr)
        if ok or '已签到' in str(msg or ''):
            return True, msg or '签到成功（坐标已自动校准）'

        primary = self.primary_location or {}
        sec = self.secondary_location or {}
        switch_km = float(getattr(self, 'place_switch_km', 10.0) or 10.0)
        # 只有第一层（还在主地点附近）才允许切次地点。depth>=1 说明已经在次地点上
        # 试过一轮，再切只会把同一组坐标重复提交一次。
        far_from_primary = (
            depth == 0
            and primary.get('lat') is not None
            and self._haversine_km(t_lat, t_lng, float(primary['lat']),
                                   float(primary['lng'])) > switch_km
        )
        if far_from_primary and sec.get('lat') is not None and sec.get('lng') is not None:
            core.log('[学习通] 定位点不在主地点附近，切次地点重试')
            s_addr = teacher_place or str(sec.get('address') or addr)
            s_lat, s_lng = float(sec['lat']), float(sec['lng'])
            # 先对次地点发起一次真实提交：若次地点已在范围内直接 1 次命中；
            # 否则拿到服务端返回的真实距离 d2 作为下一轮三点定位的 obs[0]，
            # 避免拿第一轮可能有误差的估算点距离混入方程带偏解。
            ok2, msg2 = submit(s_lat, s_lng, s_addr)
            if ok2 or '已签到' in str(msg2 or ''):
                item['_calibrated'] = {
                    'lat': s_lat, 'lng': s_lng, 'address': s_addr,
                    'addrSource': 'teacher' if teacher_place else 'local',
                }
                return True, msg2 or '签到成功（次地点）'
            d2 = _parse_meters(msg2)
            if d2 is not None and d2 > 0:
                core.log('[学习通] 次地点距离签到点约 %.0f 米，就地重新定位' % d2)
                return self._sign_location_auto(
                    cid, aid, url, s_addr, s_lat, s_lng, d2, item, submit,
                    depth=depth + 1)
        return False, msg

    def _do_sign(self, item, st, aid, cid, url, pattern, code, enc,
                 address, lat, lng, validate, photo_path, face_path,
                 with_face, probe=False, enc2: str = '',
                 trigger: str = 'manual') -> dict:
        api = self.api
        notes: dict = {}

        if st not in ('normal', 'pattern', 'code', 'location', 'qrcode'):
            return {'ok': False, 'status': 'failed',
                    'detail': f'不认识的签到类型 {st}', 'needs': []}

        # 坐标来源：调用方传的（课程记忆/弹窗）> 主地点 > 次地点 > 默认地点（旧）。
        # 地址优先级：老师指定的 locationText（item['place']）> 调用方传的 > 本机地点地址。
        # 只要老师设了指定地点名就优先提交它，哪怕首次提交直接命中也能保证后台展示一致。
        teacher_place = str(item.get('place') or '').strip()
        addr = teacher_place or (address or '').strip()
        la, ln = lat, lng
        if la is None or ln is None:
            for cand in (self.primary_location, self.secondary_location,
                         self.default_location):
                if (cand and cand.get('lat') is not None
                        and cand.get('lng') is not None):
                    la, ln = float(cand['lat']), float(cand['lng'])
                    if not addr:
                        addr = str(cand.get('address') or '')
                    break
        # 课程记忆可能只存了坐标（address 为空，避免把旧地址配新坐标）；
        # 若老师也没填 place，用主/次/默认地点地址兜底，避免明明有坐标却判「要位置」。
        if not addr and la is not None and ln is not None:
            for cand in (self.primary_location, self.secondary_location,
                         self.default_location):
                if cand and cand.get('address'):
                    addr = str(cand['address']).strip()
                    if addr:
                        break

        # 1) 统一前置检查所有可堆叠条件（未齐时绝不白打提交请求消耗 enc / validate）
        if st == 'pattern' and not pattern:
            return {'ok': False, 'status': 'need', 'detail': '要手势', 'needs': ['手势']}
        if st == 'code' and not code:
            return {'ok': False, 'status': 'need', 'detail': '要签到码', 'needs': ['签到码']}
        need_loc = (st == 'location') or bool(item.get('needLocation'))
        if need_loc:
            # 只记长度和范围，不记地名本身：用来统计「普通位置签到（没填名字）」
            # 和「指定位置签到（填了名字）」的真实比例，决定地图 key 还要不要留。
            core.log('[学习通] 位置签到 st=%s aid=%s placeLen=%d range=%s'
                     % (st, aid, len(str(item.get('place') or '')),
                        item.get('range') or '0'))
        if need_loc and (not addr or la is None or ln is None):
            return {'ok': False, 'status': 'need', 'detail': '要位置', 'needs': ['位置']}
        if st == 'qrcode' and not enc:
            return {'ok': False, 'status': 'need', 'detail': '要扫二维码', 'needs': ['二维码']}

        # 2) 人脸核验对所有签到类型均生效（支持手势+人脸、二维码+人脸、位置+人脸等任意组合）
        want_face = bool(with_face or item.get('needFace') or face_path)
        face_id = face_enc = ''
        face_err = ''
        if want_face:
            try:
                face_id, ferr = cx.CxFace(api).face_id(image_path=face_path)
                if face_id:
                    face_enc, ferr2 = cx.CxFace(api).face_enc(aid, face_id)
                    if not face_enc:
                        face_err = ferr2 or '人脸校验不通过'
                        core.log(f'[学习通] 人脸凭据不可用：{face_err}')
                elif ferr:
                    face_err = ferr
                    core.log(f'[学习通] 人脸不可用：{ferr}')
            except Exception as exc:                       # noqa: BLE001
                face_err = str(exc)
                core.log(f'[学习通] 人脸流程异常：{exc}')

            if item.get('needFace') and (not face_id or not face_enc):
                detail = (f'{face_err}，请重新现场拍照或选图'
                          if face_path and face_err
                          else '要人脸（请现场拍照或选择照片）')
                return {'ok': False, 'status': 'need',
                        'detail': detail, 'needs': ['人脸']}

        # 3) 拍照条件（ifphoto=1）对所有签到类型统一处理
        object_id = ''
        if item.get('needPhoto'):
            src_photo = photo_path or face_path
            if not src_photo:
                return {'ok': False, 'status': 'need', 'detail': '要现场照片', 'needs': ['照片']}
            object_id, perr = cx.upload_image(api, src_photo, tag='photo')
            if perr or not object_id:
                core.log(f'[学习通] 照片上传失败：{perr}')
                return {'ok': False, 'status': 'need',
                        'detail': perr or '照片上传失败，请重选照片', 'needs': ['照片']}

        # 4) 统一提交闭包：任意签到类型均可叠加位置、验证码(validate/enc2)、人脸、照片、手势/签到码
        cur_enc = [enc]
        cur_face = [face_id, face_enc]
        extra_code = pattern or code

        def _submit_any(plat, plng, paddr=None):
            use_addr = paddr if paddr is not None else addr
            fid, fenc = cur_face[0], cur_face[1]
            kw_opt: dict = {}
            if enc2:
                kw_opt['enc2'] = enc2
            if object_id:
                kw_opt['object_id'] = object_id

            if st == 'normal':
                if use_addr and plat is not None and plng is not None:
                    kw_opt.update(address=use_addr, lat=plat, lng=plng)
                if fid:
                    kw_opt.update(face_id=fid, face_enc=fenc)
                if extra_code:
                    kw_opt['sign_code'] = extra_code
                kw_norm = {k: v for k, v in kw_opt.items() if k != 'object_id'}
                return api.sign_normal(cid, aid, url, object_id=object_id,
                                       validate=validate, **kw_norm)
            if st in ('pattern', 'code'):
                sc = pattern if st == 'pattern' else code
                if fid:
                    kw_opt.update(face_id=fid, face_enc=fenc)
                return api.sign_code(
                    cid, aid, sc, url, validate=validate,
                    address=use_addr,
                    lat=plat if use_addr else None,
                    lng=plng if use_addr else None,
                    **kw_opt,
                )
            if st == 'location':
                if extra_code:
                    kw_opt['sign_code'] = extra_code
                return api.sign_location(
                    cid, aid, use_addr or '校区', plat, plng, url,
                    validate=validate, face_id=fid, face_enc=fenc, **kw_opt,
                )
            # st == 'qrcode'
            if extra_code and extra_code != code:
                kw_opt['sign_code'] = extra_code
            return api.sign_qrcode(
                cid, aid, cur_enc[0], url,
                address=use_addr, lat=plat, lng=plng,
                enc2=enc2, validate=validate,
                face_id=fid, face_enc=fenc,
                **{k: v for k, v in kw_opt.items() if k != 'enc2'},
            )

        try:
            ok, msg = _submit_any(la, ln)
            # 二维码 enc 已被轮换时，按需查一次 signDetail 尝试换取最新 enc 重交
            if (not ok) and st == 'qrcode' and any(
                    k in str(msg or '') for k in ('重新扫描', '二维码过期')):
                fresh = self._try_fresh_qr_enc(aid, code)
                if fresh and fresh != cur_enc[0]:
                    core.log('[学习通] 原二维码 enc 已轮换，用 signDetail 最新 enc 重试')
                    cur_enc[0] = fresh
                    ok, msg = _submit_any(la, ln)

            # 任意签到类型遇到范围距离偏差（距教师指定点 xxx 米 / errorLocation2_xxx）：
            # 统一走两层主次地点 + 三点定位反解 + 逆地理自动校准！
            if (not ok) and la is not None and ln is not None:
                d0 = _parse_meters(msg)
                if d0 is not None and d0 > 0:
                    self._note_probe(notes, d0, probe)
                    # 自动路径若这门课刚探测失败过，先别连发（老师后台能看到
                    # 一串失败提交）。手动点「签到」不受这个限制，永远照探。
                    skip_probe = (trigger == 'auto'
                                  and self._probe_cooled(str(item.get('courseId') or '')))
                    if probe and not skip_probe:
                        ok, msg = self._sign_location_auto(
                            cid, aid, url, addr or '校区', la, ln, d0, item,
                            _submit_any)
                        cal_now = item.get('_calibrated')
                        if cal_now:
                            la = cal_now.get('lat', la)
                            ln = cal_now.get('lng', ln)
                            addr = cal_now.get('address') or addr
                        course_key = str(item.get('courseId') or '')
                        if ok:
                            self._probe_mark_ok(course_key)
                        else:
                            # 探测跑完还是没签上：这门课先冷却，别让自动签到
                            # 每轮都往老师后台打一串失败记录
                            self._probe_mark_failed(course_key)
                    elif skip_probe:
                        core.log('[学习通] 自动路径命中探测冷却，本次只提交不探测')
        except Exception as exc:                           # noqa: BLE001
            return {'ok': False, 'status': 'failed',
                    'detail': core.head(str(exc), 120), 'needs': []}

        # 带了人脸仍被判「环境异常」：去掉人脸重交一次兜底（所有类型通用）
        if (not ok) and cur_face[0] and '环境异常' in str(msg or ''):
            core.log('[学习通] 带人脸被判环境异常，去掉人脸重交一次')
            cur_face[0] = cur_face[1] = ''
            try:
                ok, msg = _submit_any(la, ln)
            except Exception as exc:                       # noqa: BLE001
                core.log(f'[学习通] 去人脸重交失败：{exc}')

        if ok:
            self._refresh_one(item)
            self._mark_local_signed(aid)
            out = {'ok': True, 'status': 'signed', 'detail': '签到成功', 'needs': []}
            # 探测出来的坐标也要回给前端：按课程记下来，下次直接用
            cal = item.get('_calibrated')
            if cal:
                out['calibrated'] = cal
                la = cal.get('lat', la)
                ln = cal.get('lng', ln)
                addr = cal.get('address') or addr
            if la is not None and ln is not None:
                # 地址没反解出来时只回坐标：调用方（前端记忆 / 后端记忆）拿到
                # 空地址就不会把「新坐标 + 旧地址」这种矛盾组合存下来。
                keep_addr = '' if (cal or {}).get('addrSource') == 'local' else addr
                out['usedLocation'] = {'address': keep_addr, 'lat': la, 'lng': ln}
            out.update(notes)
            return out

        # 要验证码：回执是 validate_<enc2>
        if str(msg or '').startswith('validate'):
            enc2 = msg.split('_', 1)[1] if '_' in msg else ''
            out = {'ok': False, 'status': 'need', 'detail': '要验证码',
                   'needs': ['验证码'], 'enc2': enc2}
            # 把这一步已经校准出来的坐标带回前端，滑完验证码重交时用它
            cal = item.get('_calibrated')
            if cal:
                out['calibrated'] = cal
            out.update(notes)
            return out
        if 'errorlocation' in str(msg or '').lower():
            if la is None or ln is None:
                return {'ok': False, 'status': 'need',
                        'detail': '此签到限制位置，需先填位置坐标', 'needs': ['位置']}
            dm = _parse_meters(msg)
            if dm is not None:
                msg = f'位置不在签到范围内（距教师指定点 {dm:.1f} 米）'
                self._note_probe(notes, dm, probe)
        msg_str = str(msg or '')
        if any(k in msg_str for k in ('已结束', '已过截止时间', '已关闭', '活动不存在')):
            with self._lock:
                self._dead_chat_ids.add(aid)
                for row in getattr(self, '_last_signs', []):
                    if str(row.get('activeId') or '') == aid:
                        row['ended'] = True
            return {'ok': False, 'status': 'ended', 'ended': True,
                    'detail': msg_str or '该签到已结束', 'needs': [], **notes}
        out = {'ok': False, 'status': 'failed', 'detail': msg, 'needs': [], **notes}
        cal = item.get('_calibrated')
        if cal:
            out['calibrated'] = cal
        return out

    def _refresh_one(self, item: dict) -> None:
        """签完把这一条的状态就地更新，前端不用等下一轮扫描。"""
        try:
            attend = self.api.attend_info(item['activeId'])
            status = cx._int(attend.get('status'), 0)
        except Exception:                                  # noqa: BLE001
            status = 1
        for row in getattr(self, '_last_signs', []):
            if row.get('activeId') == item.get('activeId'):
                row['status'] = status or 1
                row['signed'] = True
                row['canAuto'] = False
                row['missing'] = []
                row['statusText'] = cx.STATUS_TEXT.get(status, '已签到')

    def sign_all_auto(self, address: str = '', lat: float | None = None,
                      lng: float | None = None) -> dict:
        """把所有能自动签的一次签掉。返回 {done, failed, skipped}。

        调用方临时给的坐标会顶掉设置里的默认值——这样带坐标点「一键签到」
        时，位置签到也进得了 canAuto，不至于被跳过。
        """
        if address and lat is not None and lng is not None:
            self.default_location = {'address': address, 'lat': lat, 'lng': lng}
        data = self.scan()
        done, failed, skipped = [], [], []
        for item in data['signs']:
            if item['signed']:
                skipped.append({'activeId': item['activeId'],
                                'name': item['name'], 'why': '已签到'})
                continue
            if not item['canAuto']:
                skipped.append({'activeId': item['activeId'],
                                'name': item['name'],
                                'why': '缺' + '/'.join(item['missing'] or ['输入'])})
                continue
            res = self.sign(item, address=address, lat=lat, lng=lng)
            row = {'activeId': item['activeId'], 'name': item['name'],
                   'courseName': item['courseName'], 'detail': res['detail']}
            (done if res['ok'] else failed).append(row)
        return {'done': done, 'failed': failed, 'skipped': skipped}

    # -- 二维码 ------------------------------------------------------------

    def _try_fresh_qr_enc(self, aid: str, code: str = '') -> str:
        """仅在旧 enc 被判过期时按需查一次 signDetail，尝试从返回 url 中提取最新 enc。"""
        import urllib.parse
        try:
            detail = self.api.sign_detail(aid, code)
            if not isinstance(detail, dict):
                return ''
            direct = str(detail.get('enc') or '').strip()
            if direct:
                return direct
            raw_url = str(detail.get('url') or '').strip()
            if raw_url:
                q2 = urllib.parse.parse_qs(urllib.parse.urlparse(raw_url).query)
                return str((q2.get('enc') or [''])[0] or '').strip()
        except Exception as exc:                           # noqa: BLE001
            core.log(f'[学习通] 尝试获取最新二维码 enc 失败：{exc}')
        return ''

    def parse_qr(self, text: str) -> tuple[dict, str]:
        """纯本地离线解析学习通签到二维码 URL，返回 (参数, 错误)。

        学习通签到码的 URL 长这样：
          https://mobilelearn.chaoxing.com/widget/sign/e?id=<activeId>&c=<code>&enc=<enc>

        严禁在解析阶段向服务端发 sign_detail 等任何请求：部分动态二维码活动
        在解析期向服务端发请求会触发 enc 刷新/轮换，导致原本还能提交的过期码失效。
        """
        import urllib.parse

        try:
            u = urllib.parse.urlparse(text.strip())
        except ValueError:
            return {}, '二维码内容无法解析'
        base = f'{u.scheme}://{u.netloc}{u.path}'
        if base != 'https://mobilelearn.chaoxing.com/widget/sign/e':
            return {}, '不是学习通签到码'
        q = urllib.parse.parse_qs(u.query)
        aid = (q.get('id') or [''])[0].strip()
        enc = (q.get('enc') or [''])[0].strip()
        code = (q.get('c') or [''])[0].strip()
        if not aid or not enc:
            return {}, '签到码缺 id 或 enc'

        return {'activeId': aid, 'enc': enc, 'code': code,
                'expired': False, 'fresh': False}, ''
