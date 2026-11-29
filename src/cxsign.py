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

import cxapi as cx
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
_CHAT_SIGNS: list[dict] = []


def set_chat_signs(items: list[dict]) -> int:
    """前端把 IM 消息里解析出的活动交过来，这里存着等 scan() 合并。

    环信的消息只能由客户端 SDK 收（REST 拿不到历史消息），所以「群聊签到」
    的数据来源是前端那条 WebSocket，不是后端。存最近 200 条，按 activeId 去重。
    """
    seen = {str(x.get('activeId') or '') for x in _CHAT_SIGNS}
    added = 0
    for it in items or []:
        aid = str(it.get('activeId') or it.get('aid') or '')
        if not aid or aid in seen:
            continue
        item = {
            'activeId': aid,
            'courseId': str(it.get('courseId') or ''),
            'classId': str(it.get('classId') or ''),
            'courseName': str(it.get('courseName') or ''),
            'title': str(it.get('title') or it.get('atypeName') or '签到'),
            'desc': str(it.get('atypeName') or ''),
            'url': str(it.get('url') or ''),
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

    def __init__(self, api: cx.Cx | None = None):
        self.api = api or cx.Cx()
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

    # -- 账号 --------------------------------------------------------------

    def _signed_file(self):
        return core.CONFIG_DIR / 'cx-signed.json'

    def _load_local_signed(self) -> None:
        try:
            raw = json.loads(self._signed_file().read_text('utf-8'))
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
            self._signed_file().write_text(
                json.dumps(keep, ensure_ascii=False), 'utf-8')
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
        """给前端留纸条：能不能探测、距离要不要提醒。

        第三层（三角定位）不该被距离一刀切掉 —— 手动点的人自己承担代价，
        超过提示线只是提醒「可能不是这个校区」。
        """
        if probe:
            return
        notes['probeAvailable'] = True
        notes['probeHint'] = '自动定位没成功；换个地点，或直接填坐标'

    @property
    def ready(self) -> bool:
        return self.api.ready

    def profile(self) -> dict:
        return self.api.profile()

    # -- 扫描 --------------------------------------------------------------

    def scan(self, force: bool = False, ttl: float = 30.0) -> dict:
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
        if rest:
            core.log(f'[学习通] 其中 {len(rest)} 门未激活（也一并扫签到）')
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

        # 27 门课串行请求要 15~17 秒，手机上感觉像卡死（点什么都排不上队）。
        # 这里改成并发取活动：urllib 是 IO 阻塞，多线程能真正并行；线程数压到 6，
        # 免得把服务端打得太狠反过来更慢。任一课失败不影响其它课。
        def _one(course: dict):
            try:
                return course, self.api.activities(course['courseId'],
                                                   course['classId'],
                                                   course['cpi'])
            except Exception as exc:                       # noqa: BLE001
                core.log(f'[学习通] 取活动失败 {course.get("name")}: {exc}')
                return course, []

        try:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=10) as pool:
                results = list(pool.map(_one, courses))
        except ImportError:                                # 极老环境兜底
            results = [_one(c) for c in courses]

        for course, acts in results:
            for a in acts or []:
                if a['type'] not in SIGN_ACTIVE_TYPES or not a['status']:
                    continue
                signs.append(self._describe(course, a))

        # 群聊里的签到通知并进同一份列表：普通签到、群聊签到对用户是同一件事，
        # 分成两个列表只会让人不知道该点哪个。去重按 activeId。
        have = {s['activeId'] for s in signs}
        for item in self._chat_signs():
            if item['activeId'] in have:
                continue
            have.add(item['activeId'])
            signs.append(item)

        with self._lock:
            self._cache = {c['courseId']: c for c in courses}
            self._last_scan = now
            self._last_signs = signs
        return self._snapshot()

    def _snapshot(self) -> dict:
        rows = list(self._cache.values())
        return {'ok': True, 'courses': rows,
                'inactive': sum(1 for c in rows if c.get('inactive')),
                'signs': list(getattr(self, '_last_signs', [])), 'error': ''}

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

    def _chat_signs(self, max_groups: int = 10, max_msgs: int = 15) -> list[dict]:
        """从班级群里捞签到通知。

        课程中心不收的班（教务后台直接排的）在活动列表里查不到，但群里会收到
        签到消息——course_helper 覆盖这块就是靠 IM（push/easemob.dart）。
        这里只做"刷新时顺手看一眼"，不是常驻监听。

        进来的活动和扫出来的走同一套 _describe，前端不用区分来源；
        只额外带一个 fromChat，用来在行上标一下"群聊"。
        """
        out: list[dict] = []
        # 前端 Web SDK 推上来的活动（唯一能拿到群消息的途径）
        chat_items = list(_CHAT_SIGNS)
        if chat_items:
            with self._lock:
                pending = [it for it in chat_items
                           if str(it.get('activeId') or '') not in self._dead_chat_ids]

            def _one_chat(it: dict):
                course = {'courseId': it.get('courseId') or '',
                          'classId': it.get('classId') or '',
                          'cpi': '', 'name': it.get('courseName') or '',
                          'teacher': '', 'manual': False, 'inactive': False}
                act = {'activeId': it['activeId'], 'name': it.get('title') or '签到',
                       'desc': it.get('desc') or '', 'url': it.get('url') or '',
                       'startTime': 0, 'endTime': 0, 'signType': '', 'status': 0}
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
                    if is_expired or item.get('signed'):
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

    def _describe(self, course: dict, act: dict) -> dict:
        """把一个活动补成「前端能直接渲染」的样子。"""
        aid = act['activeId']
        info = {}
        try:
            info = self.api.active_info(aid)
        except Exception:                                  # noqa: BLE001
            pass

        sign_type = act.get('signType')
        if not sign_type and info.get('otherId') is not None:
            sign_type = cx._sign_type_from_index(cx._int(info.get('otherId')))
        sign_type = sign_type or 'normal'

        attend = act.get('_attend') if isinstance(act.get('_attend'), dict) else None
        if attend is None:
            attend = {}
            try:
                attend = self.api.attend_info(aid)
            except Exception:                              # noqa: BLE001
                pass
        status = cx._int(attend.get('status'), 0)

        need_captcha = cx._int(info.get('showVCode')) == 1
        need_face = cx._int(info.get('openCheckFaceFlag')) == 1
        need_photo = cx._int(info.get('ifphoto')) == 1
        # 只有位置签到会给这两个
        place = str(info.get('locationText') or '')
        rng = str(info.get('locationRange') or '')

        missing = []
        if status == 1:
            pass
        elif sign_type in NEEDS_TEXT:
            missing.append(NEEDS_TEXT[sign_type])
        if need_captcha and status != 1:
            missing.append('验证码')
        if need_face and status != 1:
            missing.append('人脸')

        # 截止时间：活动列表没给 endTime 的（实测商益学老位置签到是 0），
# 用 active_info 的 starttime + createPageTimeLong 推出来。推出来了
# 前端才能把已截止的剔掉，canAuto 也不会把过期签到算进去。
        end_ts = cx._int(act.get('endTime'), 0)
        if not end_ts:
            st0 = cx._int(info.get('starttime'), 0)
            dur = cx._int(info.get('createPageTimeLong'), 0)
            if st0 and dur:
                end_ts = st0 + dur
        expired = bool(end_ts) and time.time() * 1000 > end_ts

        # 位置签到只有在设置里配了坐标才算能自动——没坐标的话
        # 一键签到跑到它那儿必然停在「缺位置」，不如老实标成要输入。
        loc = self.default_location or {}
        has_loc = bool(str(loc.get('address') or '') and loc.get('lat') is not None
                       and loc.get('lng') is not None)
        can_auto = (status == 0 and sign_type in AUTO_TYPES
                    and not need_captcha and not expired
                    and (sign_type != 'location' or has_loc))
        if sign_type == 'location' and not has_loc and status == 0 and '位置' not in missing:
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
            'startTime': act['startTime'],
            'endTime': end_ts,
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
            'numberCount': cx._int(info.get('numberCount')),
            'place': place,
            'range': rng,
        }

    # -- 签到 --------------------------------------------------------------

    def sign(self, item: dict, *, pattern: str = '', code: str = '',
             enc: str = '', address: str = '', lat: float | None = None,
             lng: float | None = None, validate: str = '',
             photo_path: str = '', with_face: bool = False,
             probe: bool = True) -> dict:
        """签一个。item 是 scan() 里那一项，缺什么就传什么。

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
                                 address, lat, lng, validate, photo_path, with_face,
                                 probe)
        finally:
            with self._lock:
                self._signing.discard(aid)

    def _locate_by_distance(self, cid: str, aid: str, url: str, addr: str,
                            lat: float, lng: float, d0: float,
                            validate: str = '', face_id: str = '',
                            face_enc: str = '', offset: float = 0.01,
                            submit_fn=None
                            ) -> tuple[float | None, float | None, int, bool]:
        """用多次提交的距离反推老师设的签到点。

        第一次（调用方已经做过）得到 d0。再补两个探测点构成三角形，
        三次观测解出目标点；窗口足够长时这套比"让用户自己抠经纬度"可靠得多。
        探测点的偏移取 0.01 度（约 1.1 km），保证三个圆不退化。

        返回 (lat, lng, 探测次数, 探测过程中是否已直接签到成功)；解不出来时 lat 为 None。
        """
        api = self.api
        if submit_fn is None:
            def submit_fn(plat, plng):
                return api.sign_location(cid, aid, addr, plat, plng, url,
                                         validate=validate, face_id=face_id,
                                         face_enc=face_enc)
        probes = [(lat + offset, lng), (lat, lng + offset)]
        obs = [(lat, lng, d0)]
        for plat, plng in probes:
            try:
                pok, pmsg = submit_fn(plat, plng)
            except Exception as exc:                       # noqa: BLE001
                core.log(f'[学习通] 坐标探测失败：{exc}')
                continue
            if pok or '已签到' in str(pmsg or ''):
                core.log(f'[学习通] 坐标探测直接命中签到范围：{plat:.6f},{plng:.6f}')
                return plat, plng, len(obs) + 1, True
            d = _parse_meters(pmsg)
            if d is None:
                # 探测点没有返回距离（可能是验证码等），停止继续探测
                return plat, plng, len(obs) + 1, False
            obs.append((plat, plng, d))
            core.log(f'[学习通] 坐标探测 {len(obs)}：距离 {d:.1f} 米')
        pt = _solve_point(obs)
        if not pt:
            return None, None, len(obs), False
        core.log(f'[学习通] 三点定位结果：{pt[0]:.6f},{pt[1]:.6f}（残差已校验）')
        return pt[0], pt[1], len(obs), False

    def _calibrate_by_distance(self, cid: str, aid: str, url: str, addr: str,
                               la: float, ln: float, d0: float, item: dict,
                               submit_fn, validate: str = '',
                               face_id: str = '', face_enc: str = ''
                               ) -> tuple[bool, str]:
        """两轮三点定位反推老师设的签到点（位置/手势/签到码带范围限制均适用）。"""
        total = 0
        base_lat, base_lng, base_d = la, ln, d0
        ok, msg = False, f'距离签到点 {d0:.1f} 米'
        for rnd, off in ((1, 0.01), (2, 0.003)):
            lat2, lng2, tries, hit_ok = self._locate_by_distance(
                cid, aid, url, addr, base_lat, base_lng, base_d,
                validate=validate, face_id=face_id, face_enc=face_enc,
                offset=off, submit_fn=submit_fn)
            total += tries
            if lat2 is None:
                break
            base_lat, base_lng = lat2, lng2
            self.default_location = {'address': addr, 'lat': lat2, 'lng': lng2}
            item['_calibrated'] = {'lat': lat2, 'lng': lng2}
            if hit_ok:
                return True, f'签到成功（坐标探测直接命中，累计 {total} 次）'
            ok2, msg2 = submit_fn(lat2, lng2)
            core.log(f'[学习通] 第 {rnd} 轮定位 {lat2:.6f},{lng2:.6f} -> '
                     f'{"成功" if ok2 else "仍失败"}（累计 {total} 次探测）')
            if ok2 or '已签到' in str(msg2 or ''):
                return True, msg2 or '签到成功'
            d2 = _parse_meters(msg2)
            msg = (msg2 or msg) + (f'（已校准 {total} 次）' if d2 is None else '')
            if d2 is None or d2 <= 0:
                break
            base_d = d2
        return ok, msg

    @staticmethod
    def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
        r = 6371.0
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = p2 - p1
        dl = math.radians(lng2 - lng1)
        a = (math.sin(dp / 2) ** 2
             + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2)
        return 2 * r * math.asin(min(1.0, math.sqrt(a)))

    def _locate_only(self, la: float, ln: float, d0: float, submit_fn,
                     offset: float = 0.01):
        """只定位，不顺带把「探测点命中」当成功。

        和 _calibrate_by_distance 的差别：那个一旦探测点进了范围就返回成功，
        地址已经固定成旧的了；这里拿到坐标就返回，由调用方逆地理出新地址
        再提交一次。
        """
        obs = [(la, ln, d0)]
        hit = None
        for plat, plng in ((la + offset, ln), (la, ln + offset)):
            try:
                pok, pmsg = submit_fn(plat, plng)
            except Exception as exc:                     # noqa: BLE001
                core.log(f'[学习通] 坐标探测失败：{exc}')
                continue
            if pok or '已签到' in str(pmsg or ''):
                core.log(f'[学习通] 探测点直接命中：{plat:.6f},{plng:.6f}')
                hit = (plat, plng)
                break
            d = _parse_meters(pmsg)
            if d is None:
                core.log('[学习通] 探测点没回距离，停止定位')
                break
            obs.append((plat, plng, d))
        if hit:
            return hit
        pt = _solve_point(obs)
        return (pt[0], pt[1]) if pt else None

    def _reverse_addr(self, lat: float, lng: float) -> str:
        """坐标 → 地址描述。没配 key 或地图服务挂了就沿用旧地址。"""
        key = str(getattr(self, 'map_key', '') or '')
        if not key:
            return ''
        try:
            import cxgeo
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
                            face_id: str = '', face_enc: str = '',
                            validate: str = '', depth: int = 0):
        """两层：主地点附近定位 → 逆地理 → 用新地址提交；离主地点太远才切次地点。

        submit(lat, lng, addr) 由调用方闭包提供（带 validate / face）。
        """
        if depth > 1:
            return False, f'两个主要地点都没命中（距签到点 {d0:.0f} 米）'

        target = self._locate_only(la, ln, d0, lambda a, b: submit(a, b, addr))
        if not target:
            return False, f'坐标探测失败（距签到点 {d0:.0f} 米）'
        t_lat, t_lng = target
        new_addr = self._reverse_addr(t_lat, t_lng) or addr
        item['_calibrated'] = {'lat': t_lat, 'lng': t_lng, 'address': new_addr}
        ok, msg = submit(t_lat, t_lng, new_addr)
        if ok or '已签到' in str(msg or ''):
            return True, msg or '签到成功（坐标已自动校准）'

        primary = self.primary_location or {}
        sec = self.secondary_location or {}
        switch_km = float(getattr(self, 'place_switch_km', 10.0) or 10.0)
        far_from_primary = (
            primary.get('lat') is not None
            and self._haversine_km(t_lat, t_lng, float(primary['lat']),
                                   float(primary['lng'])) > switch_km
        )
        if far_from_primary and sec.get('lat') is not None and sec.get('lng') is not None:
            core.log('[学习通] 定位点不在主地点附近，切次地点重试')
            s_addr = str(sec.get('address') or addr)
            s_lat, s_lng = float(sec['lat']), float(sec['lng'])
            ok2, msg2 = submit(s_lat, s_lng, s_addr)
            if ok2 or '已签到' in str(msg2 or ''):
                item['_calibrated'] = {'lat': s_lat, 'lng': s_lng, 'address': s_addr}
                return True, msg2 or '签到成功（次地点）'
            d2 = _parse_meters(msg2)
            if d2 is not None and d2 > 0:
                return self._sign_location_auto(
                    cid, aid, url, s_addr, s_lat, s_lng, d2, item, submit,
                    face_id=face_id, face_enc=face_enc, validate=validate,
                    depth=depth + 1)
        return False, msg

    def _do_sign(self, item, st, aid, cid, url, pattern, code, enc,
                 address, lat, lng, validate, photo_path, with_face,
                 probe=False) -> dict:
        api = self.api
        # 给前端的小纸条：能不能自动定位、为什么不行。不参与签到本身
        notes: dict = {}

        # 人脸：needFace（openCheckFaceFlag=1）的活动不带就签不上。只对
        # location / qrcode 两类带，course_helper 的 normal.dart 也不带。
        # 之前默认不带，是因为带上去会被判「环境异常」。查下来是三个 bug 让上传
        # 从未生效（faceId 始终是历史那个）：图床 301 没跟随、multipart 的
        # content-type 被 App 头盖掉、文件字节没变导致 CRC 命中复用。修完后已实测
        # 能换到新 objectId。真撞上环境异常时去掉人脸重交一次。
        want_face = bool(with_face or item.get('needFace')) and st in ('location', 'qrcode')
        face_id = face_enc = ''
        if want_face:
            try:
                face_id, ferr = cx.CxFace(api).face_id()
                if face_id:
                    face_enc, ferr2 = cx.CxFace(api).face_enc(aid, face_id)
                    if not face_enc:
                        core.log(f'[学习通] 人脸凭据不可用：{ferr2}')
                elif ferr:
                    core.log(f'[学习通] 人脸不可用：{ferr}')
            except Exception as exc:                       # noqa: BLE001
                core.log(f'[学习通] 人脸流程异常：{exc}')

        # 坐标来源：调用方传的（课程记忆/弹窗）> 主地点 > 次地点 > 默认地点（旧）。
        # 地址跟着坐标来源走；都没有才用老师填的 locationText。
        addr = (address or '').strip()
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
        if not addr:
            addr = str(item.get('place') or '').strip()

        try:
            if st == 'normal':
                object_id = ''
                if item.get('needPhoto') and photo_path:
                    object_id, perr = cx.upload_image(api, photo_path, tag='photo')
                    if perr:
                        core.log(f'[学习通] 照片上传失败：{perr}')
                ok, msg = api.sign_normal(cid, aid, url, object_id=object_id,
                                          validate=validate)
            elif st == 'pattern':
                if not pattern:
                    return {'ok': False, 'status': 'need', 'detail': '要手势',
                            'needs': ['手势']}
                def _sub_pat(plat, plng):
                    return api.sign_code(cid, aid, pattern, url, validate=validate,
                                         address=addr or '校区', lat=plat, lng=plng)
                ok, msg = api.sign_code(cid, aid, pattern, url, validate=validate,
                                        address=addr,
                                        lat=la if addr else None,
                                        lng=ln if addr else None)
                if not ok and la is not None and ln is not None:
                    d0 = _parse_meters(msg)
                    if d0 is not None and d0 > 0:
                        self._note_probe(notes, d0, probe)
                        if probe:
                            ok, msg = self._calibrate_by_distance(
                                cid, aid, url, addr or '校区', la, ln, d0, item,
                                submit_fn=_sub_pat, validate=validate)
            elif st == 'code':
                if not code:
                    return {'ok': False, 'status': 'need', 'detail': '要签到码',
                            'needs': ['签到码']}
                def _sub_code(plat, plng):
                    return api.sign_code(cid, aid, code, url, validate=validate,
                                         address=addr or '校区', lat=plat, lng=plng)
                ok, msg = api.sign_code(cid, aid, code, url, validate=validate,
                                        address=addr,
                                        lat=la if addr else None,
                                        lng=ln if addr else None)
                if not ok and la is not None and ln is not None:
                    d0 = _parse_meters(msg)
                    if d0 is not None and d0 > 0:
                        self._note_probe(notes, d0, probe)
                        if probe:
                            ok, msg = self._calibrate_by_distance(
                                cid, aid, url, addr or '校区', la, ln, d0, item,
                                submit_fn=_sub_code, validate=validate)
            elif st == 'location':
                if not addr or la is None or ln is None:
                    return {'ok': False, 'status': 'need',
                            'detail': '要位置', 'needs': ['位置']}

                def _sub_loc(plat, plng, paddr=None):
                    return api.sign_location(cid, aid, paddr or addr, plat, plng, url,
                                             validate=validate, face_id=face_id,
                                             face_enc=face_enc)

                ok, msg = _sub_loc(la, ln)
                if not ok:
                    d0 = _parse_meters(msg)
                    if d0 is not None and d0 > 0:
                        self._note_probe(notes, d0, probe)
                        if probe:
                            ok, msg = self._sign_location_auto(
                                cid, aid, url, addr, la, ln, d0, item, _sub_loc,
                                face_id=face_id, face_enc=face_enc,
                                validate=validate)
            elif st == 'qrcode':
                if not enc:
                    return {'ok': False, 'status': 'need', 'detail': '要扫二维码',
                            'needs': ['二维码']}
                ok, msg = api.sign_qrcode(cid, aid, enc, url, address=addr,
                                          lat=la, lng=ln, validate=validate,
                                          face_id=face_id, face_enc=face_enc)
            else:
                return {'ok': False, 'status': 'failed',
                        'detail': f'不认识的签到类型 {st}', 'needs': []}
        except Exception as exc:                           # noqa: BLE001
            return {'ok': False, 'status': 'failed',
                    'detail': core.head(str(exc), 120), 'needs': []}

        # 带了人脸仍被判「环境异常」：去掉人脸重交一次。强制人脸的活动不带也签不上，
        # 但不至于因为一张脸把整次提交弄废 —— 这是旧行为的兜底，不是退回到默认。
        if (not ok) and face_id and '环境异常' in str(msg or ''):
            core.log('[学习通] 带人脸被判环境异常，去掉人脸重交一次')
            face_id = face_enc = ''
            try:
                if st == 'location':
                    ok, msg = api.sign_location(cid, aid, addr, la, ln, url,
                                                validate=validate)
                elif st == 'qrcode':
                    ok, msg = api.sign_qrcode(cid, aid, enc, url, address=addr,
                                              lat=la, lng=ln, validate=validate)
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
            if addr and la is not None and ln is not None:
                out['usedLocation'] = {'address': addr, 'lat': la, 'lng': ln}
            out.update(notes)
            return out

        # 要验证码：回执是 validate_<enc2>
        if msg.startswith('validate'):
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

    def parse_qr(self, text: str) -> tuple[dict, str]:
        """解析扫到的二维码，返回 (参数, 错误)。

        学习通签到码的 URL 长这样：
          https://mobilelearn.chaoxing.com/widget/sign/e?id=<activeId>&c=<code>&enc=<enc>

        签到接口只认 enc，c（signCode）只是老师那边的展示码。所以 c 过期
        不影响提交——原来这里 c 对不上就直接拦，等于把本来能签的路堵死了。
        现在只把过期标出来，让上层决定提不提交。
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
        aid = (q.get('id') or [''])[0]
        enc = (q.get('enc') or [''])[0]
        code = (q.get('c') or [''])[0]
        if not aid or not enc:
            return {}, '签到码缺 id 或 enc'

        expired = False
        fresh_enc = ''
        detail: dict = {}
        try:
            detail = self.api.sign_detail(aid, code)
            # 只记字段名，不记值：用来判断服务端有没有回「当前有效 enc」
            core.log(f'[学习通] signDetail 字段 {sorted(detail.keys())}')
            cfg = detail.get('configJson')
            cfg_keys: list = []
            if isinstance(cfg, dict):
                cfg_keys = sorted(cfg.keys())
            elif isinstance(cfg, str) and cfg.strip():
                try:
                    obj = json.loads(cfg)
                    if isinstance(obj, dict):
                        cfg_keys = sorted(obj.keys())
                except ValueError:
                    pass
            if cfg_keys:
                core.log(f'[学习通] configJson 字段 {cfg_keys}')
            core.log('[学习通] signDetail ifRefreshEwm=%s'
                     % detail.get('ifRefreshEwm'))
            # signDetail 没有 enc 字段，但 url 往往就是「当前」的签到链接，
            # 里面带 enc。拿它去提交，过期的图也能签。
            raw_url = str(detail.get('url') or '')
            if raw_url:
                q2 = urllib.parse.parse_qs(urllib.parse.urlparse(raw_url).query)
                fresh_enc = str((q2.get('enc') or [''])[0] or '')
                core.log('[学习通] signDetail.url %s enc'
                         % ('带' if fresh_enc else '没带'))
            else:
                core.log('[学习通] signDetail 没有 url')
            server_code = str(detail.get('signCode') or '')
            expired = bool(server_code and code and code != server_code)
        except Exception as exc:                           # noqa: BLE001
            core.log(f'[学习通] 签到码复核失败（不影响提交）：{exc}')
        # 优先用服务端给的当前 enc；拿不到才退回图里的
        return {'activeId': aid, 'enc': fresh_enc or enc, 'code': code,
                'expired': expired, 'fresh': bool(fresh_enc)}, ''
