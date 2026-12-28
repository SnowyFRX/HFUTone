"""autosign_liveqr.py —— 自动签到引擎的课前/课间 PPT 动态码预盯流 Mixin。"""
from __future__ import annotations

import sys
from datetime import datetime

import cxapi
import jwschedule
import yktcore as core
import yktqr


def _as_mod():
    return sys.modules['autosign']


def _now_str(ts: float | None = None) -> str:
    return _as_mod()._now_str(ts)


MAX_ATTEMPTS = 3
BREAK_QR_LEAD_SEC = 30
BREAK_QR_TAIL_SEC = 60
BREAK_QR_MAX_WATCH_SEC = 720.0
BREAK_QR_NO_STREAM_RETRIES = 28


class _AutoSignLiveQrMixin:
    """课前预盯流、课间条件补盯与雨课堂后台动态码接力方法集合。"""

    # ------------------------------------------------------------ 课前预盯流

    def _prelive_platforms(self, cfg: dict, cx_on: bool, ykt_on: bool) -> tuple[bool, bool]:
        """当前可用的预盯流平台（已登录 + 开关开启 + 学习通未封禁）。"""
        cx_ok = False
        ykt_ok = False
        if cx_on and ((cfg.get('cx') or {}).get('autoLiveQr', True) is not False):
            try:
                cx_st = self._get_cx()
                if getattr(cx_st, 'logged_in', False):
                    bpath = getattr(getattr(cx_st.signer, 'api', None), 'block_path', None)
                    cx_ok = not cxapi.blocked_until(bpath)
            except Exception:                                # noqa: BLE001
                cx_ok = False
        if ykt_on and self._ykt_qr_auto_sign(cfg):
            try:
                ykt_ok = bool(getattr(self._get_ykt(), 'logged_in', False))
            except Exception:                                # noqa: BLE001
                ykt_ok = False
        return cx_ok, ykt_ok

    def _find_cx_course(self, cx_st, course_name: str) -> dict | None:
        if not course_name:
            return None
        courses: list[dict] = []
        try:
            courses = list(cx_st.signer.cached_courses() or [])
        except Exception:                                    # noqa: BLE001
            courses = []
        if not courses:
            try:
                courses = list(cx_st.signer.api.courses(include_rest=True) or [])
            except Exception:                                # noqa: BLE001
                courses = []
        for c in courses:
            if not isinstance(c, dict):
                continue
            if jwschedule.course_names_match(str(c.get('name') or ''), course_name):
                return c
        return None

    def _has_official_watch_for_course(self, course_name: str) -> bool:
        watcher = self._live_qr_watcher
        if watcher is None or not course_name:
            return False
        try:
            snap = watcher.snapshot() or {}
        except Exception:                                    # noqa: BLE001
            return False
        for k, info in (snap.get('tasks') or {}).items():
            if str(k or '').startswith('pre:'):
                continue
            if jwschedule.course_names_match(str((info or {}).get('course') or ''), course_name):
                return True
        return False

    def _release_prelive_for_course(self, course_name: str) -> list[str]:
        """取消同课程正在跑的 pre:* 任务，返回被取消的 key（暂不标 done）。"""
        watcher = self._live_qr_watcher
        if watcher is None or not course_name:
            return []
        try:
            snap = watcher.snapshot() or {}
        except Exception:                                    # noqa: BLE001
            return []
        released: list[str] = []
        for k, info in (snap.get('tasks') or {}).items():
            ks = str(k or '')
            if not ks.startswith('pre:'):
                continue
            if jwschedule.course_names_match(str((info or {}).get('course') or ''), course_name):
                if watcher.cancel(ks):
                    released.append(ks)
        return released

    def _mark_prelive_done(self, keys: list[str], mark: str) -> None:
        if not keys:
            return
        with self.lock:
            for k in keys:
                self._prelive_done[str(k)] = str(mark)

    def _handoff_prelive_for_course(self, course_name: str, mark: str = 'handoff') -> list[str]:
        released = self._release_prelive_for_course(course_name)
        self._mark_prelive_done(released, mark)
        return released

    def _cancel_prelive_tasks(self, kind: str = 'all') -> None:
        """取消预盯流任务：kind='pre' 仅课前预盯，'brk' 仅课间补盯，'all' 全部。"""
        watcher = self._live_qr_watcher
        if watcher is None:
            return
        try:
            snap = watcher.snapshot() or {}
        except Exception:                                    # noqa: BLE001
            return
        for k in list((snap.get('tasks') or {}).keys()):
            ks = str(k or '')
            if not ks.startswith('pre:'):
                continue
            is_brk = ':brk' in ks
            if kind == 'pre' and is_brk:
                continue
            if kind == 'brk' and not is_brk:
                continue
            try:
                watcher.cancel(ks)
            except Exception:                                # noqa: BLE001
                pass

    def _cancel_all_prelive(self) -> None:
        self._cancel_prelive_tasks('all')

    def _break_qr_watch_on(self, cfg: dict | None = None) -> bool:
        c = cfg if cfg is not None else self._cfg()
        return (c.get('autoSign') or {}).get('breakQrWatch') is not False

    def _break_pending_local(self, course_name: str) -> tuple[list[dict], list[dict]]:
        """本地挂着「未签且未截止」的二维码活动：学习通 qr_watch_done 未 done，雨课堂 awaiting_scan 未 done。"""
        cx_items: list[dict] = []
        ykt_items: list[dict] = []
        expired_aids: list[str] = []
        if not course_name:
            return cx_items, ykt_items
        with self.lock:
            for aid_key, tr in self._cx_track.items():
                if tr.get('done') or not tr.get('qr_watch_done'):
                    continue
                it = tr.get('qr_item')
                if not isinstance(it, dict):
                    continue
                if not jwschedule.course_names_match(
                        str(it.get('courseName') or ''), course_name):
                    continue
                if self._cx_expired(it):
                    tr['done'] = True
                    tr['qr_watch_done'] = False
                    expired_aids.append(str(it.get('activeId') or aid_key))
                    continue
                cx_items.append(dict(it))
        # 过期活动走统一结案：历史 need_action 翻成「签到已结束」，不再挂在「需人工」
        for _aid in expired_aids:
            if _aid:
                try:
                    self.mark_resolved('cx', _aid, detail='签到已结束', count_signed=False)
                except Exception:                            # noqa: BLE001
                    pass
        try:
            ykt_st = self._get_ykt()
        except Exception:                                    # noqa: BLE001
            ykt_st = None
        if ykt_st is not None:
            try:
                with ykt_st.lock:
                    rows = [dict(r) for r in (ykt_st.lessons or [])]
            except Exception:                                # noqa: BLE001
                rows = []
            by_lid = {str(r.get('lessonId') or ''): r for r in rows}
            with self.lock:
                for lid, tr in self._ykt_track.items():
                    if tr.get('done') or not tr.get('awaiting_scan') or tr.get('verify_blocked'):
                        continue
                    row = by_lid.get(lid)
                    if not row:
                        continue
                    nm = str(row.get('name') or row.get('courseName') or '')
                    if not jwschedule.course_names_match(nm, course_name):
                        continue
                    if row.get('checkedAt') or row.get('signinStatus'):
                        continue
                    ykt_items.append({
                        'lid': lid,
                        'classroomId': str(row.get('classroomId') or ''),
                        'name': nm,
                    })
        return cx_items, ykt_items

    def _cx_course_for_item(self, cx_st, item: dict, course_name: str) -> dict | None:
        """优先用活动快照自带的 courseId/classId/cpi 定位课程，缺失再按课名兜底查找。"""
        cid = str(item.get('courseId') or '').strip()
        cls = str(item.get('classId') or '').strip()
        cpi = str(item.get('cpi') or '').strip()
        cname = str(item.get('courseName') or course_name or '')
        if cid and cls and cpi:
            return {'courseId': cid, 'classId': cls, 'cpi': cpi, 'name': cname}
        course = self._find_cx_course(cx_st, course_name)
        if course is not None:
            return course
        if cid and cls:
            return {'courseId': cid, 'classId': cls, 'cpi': cpi, 'name': cname}
        return None

    def _break_course_lookup(self, cx_st, item: dict, course_name: str,
                             now: float) -> dict | None:
        """课间活性确认用的课程定位，结果缓存 60s，避免窗口内每拍都打一次课程列表接口。"""
        key = str(course_name or '')
        hit = self._break_course_memo.get(key)
        if hit is not None and now - hit[0] < 60.0:
            return hit[1]
        course = self._cx_course_for_item(cx_st, item, course_name)
        self._break_course_memo[key] = (now, course)
        return course

    def _confirm_break_pending(self, course_name: str, now: float,
                               cx_ok: bool, ykt_ok: bool) -> tuple[list[dict], list[dict]]:
        """课间起流前的活性确认：学习通轻量查在播列表，已签/已结束直接结案不拉流。

        关键区分（2026-12-17 代码评审修复）：
          - `live_active_ids` 异常返回 None：视为「本轮无法确认」，不标 done、不拉流，下一拍重试，
            绝不把一次网络抖动当成活动已消失而永久放弃课间补盯；
          - 活动确实不在进行中列表：查 `attend_info` 区分「已签到」和「已结束」，
            走 `mark_resolved` 把历史 need_action 翻成已签/已结束，不留僵尸「需人工」。
        """
        cx_items, ykt_items = self._break_pending_local(course_name)
        if not cx_ok:
            cx_items = []
        if not ykt_ok:
            ykt_items = []
        if not cx_items:
            return [], ykt_items
        try:
            cx_st = self._get_cx()
            if not getattr(cx_st, 'logged_in', False):
                return [], ykt_items
            api = getattr(getattr(cx_st, 'signer', None), 'api', None)
            if cxapi.blocked_until(getattr(api, 'block_path', None)):
                return [], ykt_items
        except Exception as exc:                             # noqa: BLE001
            core.log(f'[课间补盯] {course_name} 活性确认异常：{exc}')
            return [], ykt_items
        alive_cx: list[dict] = []
        # 同一拍内同班多个活动共用一次在播列表查询，避免重复打接口
        live_memo: dict[tuple[str, str], set | None] = {}
        live_warned: set[tuple[str, str]] = set()
        for it in cx_items:
            aid = str(it.get('activeId') or '')
            if not aid:
                continue
            try:
                course = self._break_course_lookup(cx_st, it, course_name, now)
                if course is None:
                    continue
                ckey = (str(course.get('courseId') or ''), str(course.get('classId') or ''))
                if ckey in live_memo:
                    live = live_memo[ckey]
                else:
                    live = None
                    if api is not None and hasattr(api, 'live_active_ids'):
                        try:
                            live = api.live_active_ids(ckey[0], ckey[1])
                        except Exception:                        # noqa: BLE001
                            live = None
                    live_memo[ckey] = live
                if live is None:
                    # 无法确认（网络/接口异常）：本轮不标 done 不拉流，下一拍再试
                    if ckey not in live_warned:
                        live_warned.add(ckey)
                        core.log(f'[课间补盯] {course_name} 在播列表查询失败，本轮不确认，下一拍重试')
                    continue
                if aid not in live:
                    # 不在进行中列表：必须拿到明确的签到状态才结案；接口异常/空回包视为
                    # 「本轮无法确认」，不能把一次查询失败当成活动已结束而永久放弃补盯
                    att = None
                    if api is not None and hasattr(api, 'attend_info'):
                        try:
                            att = api.attend_info(aid)
                        except Exception as exc:                 # noqa: BLE001
                            core.log(f'[课间补盯] {course_name} 签到状态查询异常：{exc}')
                            att = None
                    if (not isinstance(att, dict)
                            or att.get('status') in (None, '')):
                        continue
                    try:
                        st_code = int(att.get('status') or 0)
                    except (TypeError, ValueError):
                        st_code = 0
                    if st_code == 1:
                        self.mark_resolved('cx', aid, detail='已签到（课间确认）',
                                           count_signed=True, trigger='课间补盯')
                    elif st_code == 2:
                        self.mark_resolved('cx', aid, detail='已签到（代签，课间确认）',
                                           count_signed=False, trigger='课间补盯')
                    else:
                        self.mark_resolved('cx', aid, detail='签到已结束',
                                           count_signed=False, trigger='课间补盯')
                    continue
                # 仍在进行中：尽量刷新一次活动快照（拿到最新 endTime），失败沿用旧快照
                fresh: dict | None = None
                try:
                    fresh_list = cx_st.signer.rescan_course(course) or []
                    for cand in fresh_list:
                        if isinstance(cand, dict) and str(cand.get('activeId') or '') == aid:
                            fresh = cand
                            break
                except Exception:                            # noqa: BLE001
                    fresh = None
                if fresh is not None:
                    if fresh.get('signed'):
                        self.mark_resolved('cx', aid, detail='已签到（课间确认）',
                                           count_signed=True, trigger='课间补盯')
                        continue
                    if fresh.get('ended') or self._cx_expired(fresh):
                        self.mark_resolved('cx', aid, detail='签到已结束',
                                           count_signed=False, trigger='课间补盯')
                        continue
                    with self.lock:
                        tr = self._cx_track.get(aid)
                        if tr is not None:
                            tr['qr_item'] = dict(fresh)
                    alive_cx.append(fresh)
                else:
                    if self._cx_expired(it):
                        self.mark_resolved('cx', aid, detail='签到已结束',
                                           count_signed=False, trigger='课间补盯')
                        continue
                    alive_cx.append(dict(it))
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[课间补盯] {course_name} 活性确认异常：{exc}')
                continue
        return alive_cx, ykt_items

    def _maybe_notify_break_retry(self, course_name: str,
                                  status: str = '') -> None:
        """课前预盯结束仍未签：开了课间补盯且有本地待补盯活动时，按 notified_need 去重提醒一次。"""
        if not self._break_qr_watch_on():
            return
        cx_items, ykt_items = self._break_pending_local(course_name)
        if not cx_items and not ykt_items:
            return
        if status == 'failed':
            detail = '识别到二维码但自动提交未成功，可手动签；课间若补亮码会自动再试'
        else:
            detail = '暂未截到二维码，活动仍在进行，可手动签；课间若补亮码会自动再试'
        if cx_items:
            it = cx_items[0]
            aid = str(it.get('activeId') or '')
            should = False
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is not None and not tr.get('done') and not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should = True
            if should:
                label = (f"{it.get('courseName') or course_name} · "
                         f"{it.get('name') or '签到'}").strip(' ·')
                self._record('cx', 'need_action', label, detail,
                             trigger='课前预盯流', notify=True, ref_id=aid, item=dict(it))
        if ykt_items:
            row = ykt_items[0]
            lid = str(row.get('lid') or '')
            should = False
            with self.lock:
                tr = self._ykt_track.get(lid)
                if tr is not None and not tr.get('done') and not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should = True
            if should:
                self._record('ykt', 'need_action', str(row.get('name') or course_name),
                             detail, trigger='课前预盯流', notify=True, ref_id=lid)

    def _prelive_cx_sign(self, slot_name: str, url: str, state: dict | None = None) -> dict:
        if state is None:
            state = {}
        cx_st = self._get_cx()
        qr_data, qr_err = cx_st.signer.parse_qr(url)
        if qr_err or not qr_data or not qr_data.get('enc'):
            return {'done': False, 'detail': qr_err or '二维码解析失败'}
        aid = str(qr_data.get('activeId') or '')
        if not aid:
            # 没有 activeId 就无法安全映射到具体活动；宁可放弃这张码，也绝不拿 rescan 的第一条乱签
            return {'done': False, 'detail': '二维码缺少 activeId，无法安全匹配活动'}
        item = None
        for it in list(getattr(cx_st.signer, '_last_signs', []) or []):
            if str(it.get('activeId') or '') == aid:
                item = it
                break
        if item is None:
            now = self._clock()
            # 封禁期内绝不发 rescan 请求，直接放弃这张码
            try:
                bpath = getattr(getattr(cx_st.signer, 'api', None), 'block_path', None)
                if cxapi.blocked_until(bpath):
                    return {'done': True, 'signed': False, 'status': 'blocked', 'detail': '学习通封禁中'}
            except Exception:                                # noqa: BLE001
                pass
            # 预盯流 rescan 防抖：同一任务 60s 内不重复扫，且单窗口最多 2 次
            last_at = float(state.get('last_cx_rescan_at') or 0.0)
            count = int(state.get('cx_rescan_count') or 0)
            if count >= 2 or (last_at > 0.0 and now - last_at < 60.0):
                return {'done': False, 'detail': '活动未同步，等待 IM 或冷却后再扫'}
            state['last_cx_rescan_at'] = now
            state['cx_rescan_count'] = count + 1
            course = self._find_cx_course(cx_st, slot_name)
            if course is not None:
                try:
                    fresh = cx_st.signer.rescan_course(course) or []
                except Exception:                            # noqa: BLE001
                    fresh = []
                for it in fresh:
                    if not isinstance(it, dict):
                        continue
                    if str(it.get('activeId') or '') == aid:
                        item = it
                        break
        if item is None:
            return {'done': False, 'detail': '尚未拿到对应的学习通签到活动'}
        raw0 = {'_prelive_platform': 'cx', '_aid': aid, '_item': dict(item),
                '_course_id': str(item.get('courseId') or ''), '_course': slot_name}
        if item.get('signed'):
            if self._other_break_pending(slot_name, 'cx', aid):
                # 同课还有别的待补盯活动：不能因为这张码对应的活动已签就停掉整个任务
                return {'done': False, 'detail': '该活动已签到，继续等待其他活动二维码'}
            return {'done': True, 'signed': False, 'status': 'already', 'detail': '已签到', 'raw': raw0}
        if item.get('ended'):
            if self._other_break_pending(slot_name, 'cx', aid):
                return {'done': False, 'detail': '该活动已结束，继续等待其他活动二维码'}
            return {'done': True, 'signed': False, 'status': 'ended', 'detail': '签到已结束', 'raw': raw0}
        out = self._sign_cx_qr_item(item, qr_data)
        raw = dict(out.get('raw') or {}) if isinstance(out.get('raw'), dict) else {}
        raw.update({
            '_prelive_platform': 'cx',
            '_aid': str(item.get('activeId') or aid),
            '_item': dict(item),
            '_course_id': str(item.get('courseId') or ''),
            '_label': (f"{item.get('courseName') or slot_name} · {item.get('name') or '签到'}").strip(' ·'),
            '_course': str(item.get('courseName') or slot_name),
        })
        out['raw'] = raw
        return out

    def _prelive_ykt_sign(self, slot_name: str, url: str, state: dict | None = None) -> dict:
        if state is None:
            state = {}
        ykt_st = self._get_ykt()
        now = self._clock()
        norm = jwschedule.normalize_course_name(slot_name) or slot_name

        def _rows() -> list[dict]:
            with ykt_st.lock:
                return [dict(r) for r in (ykt_st.lessons or [])]

        def _match_lesson() -> tuple[dict | None, bool]:
            """返回 (同名 lesson 行, 是否已签)；精确归一化同名优先，其次模糊同名，未签优先。"""
            rows = _rows()
            exact: list[dict] = []
            fuzzy: list[dict] = []
            for r in rows:
                nm = str(r.get('name') or r.get('courseName') or '')
                if not jwschedule.course_names_match(nm, slot_name):
                    continue
                if norm and jwschedule.normalize_course_name(nm) == norm:
                    exact.append(r)
                else:
                    fuzzy.append(r)
            for group in (exact, fuzzy):
                for r in group:
                    if not (r.get('checkedAt') or r.get('signinStatus')):
                        return r, False
            signed_row = (exact or fuzzy or [None])[0]
            return signed_row, bool(signed_row)

        def _single_unsigned_lesson() -> dict | None:
            """兜底：当前账号恰好只有 1 节进行中且未签的课堂时，直接返回该课堂。"""
            cands = [r for r in _rows()
                     if str(r.get('lessonId') or '')
                     and not (r.get('checkedAt') or r.get('signinStatus'))]
            return cands[0] if len(cands) == 1 else None

        row, is_signed = _match_lesson()
        if row is None:
            # 按课名没匹配到：先看是不是只有唯一一节进行中且未签的课堂
            row = _single_unsigned_lesson()
            if row is not None:
                is_signed = False
        if row is None:
            # 仍无对应课堂：照常缓存二维码，但按任务 30s 冷却限制 refresh 频率，
            # 不再清零 _next_ykt_poll / 不再 _wake.set()，避免每张新码都触发一次刷新+唤醒
            with self.lock:
                self._prelive_last_ykt_qr[norm] = (url, now)
            last_miss = float(state.get('last_ykt_miss_at') or 0.0)
            if last_miss > 0.0 and now - last_miss < 30.0:
                return {'done': False, 'detail': '课堂尚未出现（冷却中）'}
            attempted = False
            try:
                if not getattr(ykt_st, 'busy', False):
                    attempted = True
                    ykt_st.refresh(force=True)
                    row, is_signed = _match_lesson()
                    if row is None:
                        row = _single_unsigned_lesson()
                        if row is not None:
                            is_signed = False
            except Exception:                                # noqa: BLE001
                attempted = True
            if row is None:
                # 只有真正发起过 refresh 仍未命中才进入 30s 冷却；
                # busy（已有刷新在跑）时不记冷却，避免白白错过下一张新码的秒签时机
                if attempted:
                    state['last_ykt_miss_at'] = now
                return {'done': False, 'detail': '雨课堂课堂尚未出现，已缓存二维码待下一拍秒签'}
        if is_signed and row is not None:
            with self.lock:
                self._prelive_last_ykt_qr.pop(norm, None)
            return {'done': True, 'signed': False, 'status': 'already', 'detail': '雨课堂已签到',
                    'raw': {'_prelive_platform': 'ykt',
                            '_lid': str(row.get('lessonId') or ''),
                            '_ykt_name': str(row.get('name') or row.get('courseName') or slot_name)}}
        lid = str((row or {}).get('lessonId') or '')
        if not lid:
            # 防御：lesson 行缺 lessonId 时不拿空 lid 去调 signin_full，先缓存二维码等下一拍
            with self.lock:
                self._prelive_last_ykt_qr[norm] = (url, now)
            return {'done': False, 'detail': '雨课堂课堂尚未出现，已缓存二维码待下一拍秒签'}
        try:
            res = ykt_st.ykt.signin_full(
                lid,
                str(row.get('classroomId') or ''),
                str(row.get('name') or row.get('courseName') or slot_name),
                allow_wait=False,
                signin_status=int(row.get('signinStatus') or 0),
                sign_mode='scan',
                qr_url=url,
                allow_lid_fetch=False,
                scan_free_first=self._ykt_scan_free_first(),
            )
        except Exception as exc:                             # noqa: BLE001
            return {'done': False, 'detail': str(exc)[:120]}
        out = self._map_ykt_qr_result(res)
        if out.get('done'):
            raw = dict(out.get('raw') or {}) if isinstance(out.get('raw'), dict) else {}
            raw.update({
                '_prelive_platform': 'ykt',
                '_lid': lid,
                '_ykt_name': str(row.get('name') or row.get('courseName') or slot_name),
            })
            out['raw'] = raw
            with self.lock:
                # done（signed / blocked / ended）都清掉缓存码，避免 poll_ykt_once 20s 内再消费旧码
                self._prelive_last_ykt_qr.pop(norm, None)
        return out

    def _prelive_on_done(self, key: str, slot_name: str, outcome: dict) -> None:
        outcome = outcome if isinstance(outcome, dict) else {}
        signed = bool(outcome.get('signed'))
        status = str(outcome.get('status') or '')
        raw = outcome.get('raw') if isinstance(outcome.get('raw'), dict) else {}
        now = self._clock()
        is_break = ':brk' in str(key or '')
        trig = '课间补盯' if is_break else '课前预盯流'
        if signed:
            plat = str(raw.get('_prelive_platform') or '')
            detail = str(outcome.get('detail') or '')
            if plat == 'cx':
                aid = str(raw.get('_aid') or '')
                label = str(raw.get('_label') or slot_name)
                if aid:
                    with self.lock:
                        _tr = self._cx_track.get(aid)
                        _already_done = bool(_tr and _tr.get('done'))
                    if not _already_done:
                        # 正式任务/IM 已先签上并记过事件，不重复写 signed
                        used_loc = raw.get('usedLocation')
                        if (self._on_location_used is not None
                                and isinstance(used_loc, dict)
                                and used_loc.get('lat') is not None
                                and used_loc.get('lng') is not None):
                            try:
                                self._on_location_used(
                                    {'courseId': str(raw.get('_course_id') or ''),
                                     'courseName': str(raw.get('_course') or slot_name)},
                                    used_loc,
                                )
                            except Exception:                # noqa: BLE001
                                pass
                        _resolved = self.mark_resolved(
                            'cx', aid, detail=detail or '从 PPT 直播画面识别二维码签到成功',
                            count_signed=False, trigger=trig)
                        if not _resolved:
                            # mark_resolved 已把历史 need_action 翻成 signed 时不再重复写
                            self._record('cx', 'signed', label,
                                         detail or '从 PPT 直播画面识别二维码签到成功',
                                         trigger=trig, notify=True, ref_id=aid)
            elif plat == 'ykt':
                lid = str(raw.get('_lid') or '')
                ykt_name = str(raw.get('_ykt_name') or slot_name)
                if lid:
                    with self.lock:
                        _tr = self._ykt_track.get(lid)
                        _already_done = bool(_tr and _tr.get('done'))
                    if not _already_done:
                        # 先落事件（关键路径）；下面同步 lessons/store 失败不能吞掉战报
                        _resolved = self.mark_resolved(
                            'ykt', lid, detail=detail or '从 PPT 直播画面动态码签到成功',
                            count_signed=False, trigger=trig)
                        if not _resolved:
                            self._record('ykt', 'signed', ykt_name,
                                         detail or '从 PPT 直播画面动态码签到成功',
                                         trigger=trig, notify=True, ref_id=lid)
                        try:
                            ykt_st = self._get_ykt()
                            try:
                                checked_at = ykt_st.ykt.store.load_checked().get(lid, '')
                            except Exception:            # noqa: BLE001
                                checked_at = ''
                            with ykt_st.lock:
                                for it in (ykt_st.lessons or []):
                                    if str(it.get('lessonId') or '') == lid:
                                        it['checkedAt'] = checked_at or _now_str(now)
                                        it['signinStatus'] = 1
                            with self.lock:
                                tr = self._ykt_track.get(lid)
                                if tr is not None:
                                    tr['first_seen'] = 0.0
                                    tr['due_at'] = 0.0
                                    tr['scan_tries'] = 0
                            self.wake_ykt_questions()
                        except Exception as exc:         # noqa: BLE001
                            core.log(f'[预盯流] 雨课堂签上后同步状态异常：{exc}')
        elif status == 'need' and raw.get('_prelive_platform') == 'cx':
            # 截到码但需验证码/人脸等人工环节：静默停止会漏签，按正式任务同款记 need_action
            aid = str(raw.get('_aid') or '')
            if aid:
                should_notify = False
                with self.lock:
                    tr = self._cx_track.setdefault(aid, {
                        'done': False, 'attempts': 0, 'next_try': 0.0, 'notified_need': False,
                    })
                    if not tr.get('done'):
                        tr['attempts'] = MAX_ATTEMPTS
                        if not tr.get('notified_need'):
                            tr['notified_need'] = True
                            should_notify = True
                if should_notify:
                    snap = raw.get('_item') if isinstance(raw.get('_item'), dict) else {}
                    snap = dict(snap) if snap else {
                        'activeId': aid,
                        'courseId': str(raw.get('_course_id') or ''),
                        'courseName': str(raw.get('_course') or slot_name),
                    }
                    if '验证码' in list(raw.get('needs') or []):
                        snap['needCaptcha'] = True
                    self._record('cx', 'need_action', str(raw.get('_label') or slot_name),
                                 str(outcome.get('detail') or '需人工完成验证'),
                                 trigger=trig, notify=True, ref_id=aid, item=snap)
        elif status == 'blocked' and raw.get('_prelive_platform') == 'ykt':
            # 51203/50000 等要求新版客户端或手动扫码：对齐正式流程进入 awaiting_scan 轻探态，
            # 手机官方 App 扫完由 poll_ykt_once 的 probe_joined 自动同步；need_action 只通知一次
            lid = str(raw.get('_lid') or '')
            if lid:
                should_notify = False
                with self.lock:
                    tr = self._ykt_track.setdefault(lid, {
                        'done': False, 'attempts': 0, 'next_try': 0.0, 'notified_need': False,
                    })
                    if not tr.get('done'):
                        tr['awaiting_scan'] = True
                        tr['probe_since'] = tr.get('probe_since') or now
                        tr['next_try'] = now + 15.0
                        tr['probed_once'] = True
                        if raw.get('needUpgrade'):
                            tr['verify_blocked'] = True
                        if not tr.get('notified_need'):
                            tr['notified_need'] = True
                            should_notify = True
                        # 与 mark_ykt_awaiting_scan 同款：把下一拍轮询钳到 15s 内并立即唤醒，
                        # 否则课间 _next_ykt_poll 可能还在 120s 外，官方 App 扫完要等两分钟才同步
                        self._next_ykt_poll = min(self._next_ykt_poll or (now + 15.0), now + 15.0)
                self._wake.set()
                if should_notify:
                    self._record('ykt', 'need_action', str(raw.get('_ykt_name') or slot_name),
                                 str(outcome.get('detail') or '服务端要求手动扫码'),
                                 trigger=trig, notify=True, ref_id=lid)
        if not signed and status not in ('offline', 'already', 'ended', 'need', 'blocked'):
            if is_break:
                why = ('识别到二维码但自动提交未成功'
                       if status == 'failed' else '未截到二维码')
                core.log(f'[课间补盯] {slot_name} 结束仍未签上（{why}：'
                         f'{outcome.get("detail") or status}）')
            else:
                self._maybe_notify_break_retry(slot_name, status)
        with self.lock:
            if signed:
                self._prelive_done[key] = 'signed'
            elif status != 'offline':
                self._prelive_done[key] = 'expired'

    def _tick_prelive_qr(self, now: float, cfg: dict, cx_on: bool, ykt_on: bool) -> float | None:
        acfg = cfg.get('autoSign') or {}
        pre_on = acfg.get('preLiveQrWatch') is not False
        break_on = acfg.get('breakQrWatch') is not False
        if not pre_on:
            self._cancel_prelive_tasks('pre')
        if not break_on:
            self._cancel_prelive_tasks('brk')
        if not (pre_on or break_on):
            return None
        if self._paused.is_set() or self._stop.is_set():
            return None
        # 跨日清理放在最前：即使当天无课/平台不可用，也要清掉昨天残留
        dt = datetime.fromtimestamp(now)
        day = dt.date().isoformat()
        with self.lock:
            if self._prelive_day != day:
                self._prelive_day = day
                self._prelive_done.clear()
                self._prelive_last_ykt_qr.clear()
                self._break_course_memo.clear()
        watcher = self._live_qr_watcher
        if watcher is None or self._get_jw is None:
            return None
        if self.is_sleeping(cfg):
            self._cancel_all_prelive()
            return None
        try:
            jw_data = self._get_jw()
        except Exception:                                    # noqa: BLE001
            return None
        if not isinstance(jw_data, dict) or not jw_data.get('courses'):
            return None
        # 仅合工大具备教室 PPT 直播源，安大与免教务模式绝不尝试匹配合工大直播教室
        if str(jw_data.get('school') or 'hfut') != 'hfut':
            return None
        try:
            lead = max(0, min(300, int(acfg.get('preLiveQrLeadSec', 60))))
        except (TypeError, ValueError):
            lead = 60
        try:
            hold = max(60, min(600, int(acfg.get('preLiveQrHoldSec', 180))))
        except (TypeError, ValueError):
            hold = 180
        active_slots: list[dict] = []
        next_wake: float | None = None
        if pre_on:
            try:
                ctx = jwschedule.prelive_qr_context(jw_data, dt, lead, hold)
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[预盯流] 计算窗口异常：{exc}')
                ctx = {'active': [], 'nextWakeSec': None}
            active_slots.extend(ctx.get('active') or [])
            next_wake = ctx.get('nextWakeSec')
        if break_on:
            try:
                bctx = jwschedule.break_qr_context(
                    jw_data, dt, BREAK_QR_LEAD_SEC, BREAK_QR_TAIL_SEC)
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[预盯流] 计算课间窗口异常：{exc}')
                bctx = {'active': [], 'nextWakeSec': None}
            for bslot in (bctx.get('active') or []):
                if isinstance(bslot, dict):
                    item_slot = dict(bslot)
                    item_slot['brk'] = True
                    active_slots.append(item_slot)
            b_wake = bctx.get('nextWakeSec')
            if b_wake is not None:
                next_wake = b_wake if next_wake is None else min(float(next_wake), float(b_wake))
        if not active_slots:
            # 没有预盯/课间窗口时直接返回：不在全天每 15s 探一次校园网/平台登录态
            return next_wake
        # 课间补盯只在「本地确实挂着未签且未截止的二维码活动」时才起流，否则直接跳过不探校园网
        filtered: list[dict] = []
        for s in active_slots:
            if s.get('brk'):
                cx_p, ykt_p = self._break_pending_local(str(s.get('name') or ''))
                if not cx_p and not ykt_p:
                    continue
            filtered.append(s)
        active_slots = filtered
        if not active_slots:
            return next_wake
        # 确有窗口才做校园网与平台可用性检查（校内直播网探测有 1.2s 超时，不能空转）
        if self._campus_reachable is not None:
            try:
                if not bool(self._campus_reachable()):
                    self._cancel_all_prelive()
                    return next_wake
            except Exception:                                # noqa: BLE001
                pass
        cx_ok, ykt_ok = self._prelive_platforms(cfg, cx_on, ykt_on)
        if not (cx_ok or ykt_ok):
            self._cancel_all_prelive()
            return next_wake
        retry_wake: float | None = None
        for slot in active_slots:
            key = str(slot.get('key') or '')
            name = str(slot.get('name') or '')
            is_break = bool(slot.get('brk')) or ':brk' in key
            if not key or not name:
                continue
            with self.lock:
                if key in self._prelive_done:
                    continue
            if getattr(watcher, 'is_watching', None) and watcher.is_watching(key):
                continue
            if self._has_official_watch_for_course(name):
                continue
            max_watch = float(slot.get('remSec') or 60.0)
            if is_break:
                # 起流前确认活动死活：已签/已截止直接放弃，零拉流
                cx_alive, ykt_alive = self._confirm_break_pending(name, now, cx_ok, ykt_ok)
                if not cx_alive and not ykt_alive:
                    cx_rest, ykt_rest = self._break_pending_local(name)
                    if not cx_rest and not ykt_rest:
                        with self.lock:
                            self._prelive_done[key] = 'expired'
                    continue
                # 以最晚结束的存活活动为准：同一门课多个活动时，不能因为其中一个
                # 快截止就把整个课程的补盯任务提前结案
                if cx_alive and all(int(_it.get('endTime') or 0) > 0 for _it in cx_alive):
                    _end_rem = max(max(5.0, int(_it.get('endTime') or 0) / 1000.0 - now)
                                   for _it in cx_alive)
                    max_watch = min(max_watch, _end_rem)
                max_watch = min(max_watch, BREAK_QR_MAX_WATCH_SEC)
                if max_watch < 10.0:
                    # 剩余可盯时长不足 10s（活动即将截止/窗口将结束）：直接结案，避免每拍重复确认
                    with self.lock:
                        self._prelive_done[key] = 'expired'
                    continue

            # 单个预盯任务窗口内的防抖/风控状态：雨课堂「课堂尚未出现」30s 冷却，
            # 学习通 rescan 60s 防抖且单窗口最多 2 次
            prelive_state: dict = {
                'last_ykt_miss_at': 0.0,
                'last_cx_rescan_at': 0.0,
                'cx_rescan_count': 0,
            }

            def _sign(url: str, _name=name, _key=key, _state=prelive_state,
                      _is_break=is_break) -> dict:
                plat = self._classify_qr_platform(url)
                # 每次抓码都读最新配置，避免运行中关闭开关后仍用旧快照继续签
                cfg_now = self._cfg()
                acfg_now = cfg_now.get('autoSign') or {}
                if _is_break:
                    if acfg_now.get('breakQrWatch') is False:
                        self._cancel_prelive_tasks('brk')
                        return {'done': False, 'detail': '课间补盯开关已关闭'}
                elif acfg_now.get('preLiveQrWatch') is False:
                    self._cancel_prelive_tasks('pre')
                    return {'done': False, 'detail': '预盯流开关已关闭'}
                cx_now, ykt_now = self._prelive_platforms(
                    cfg_now, self._cx_enabled(cfg_now), self._ykt_enabled(cfg_now))
                if not (cx_now or ykt_now):
                    self._cancel_all_prelive()
                    return {'done': False, 'detail': '平台开关已关闭或登录失效'}
                if plat == 'cx' and cx_now:
                    out = self._prelive_cx_sign(_name, url, state=_state)
                elif plat == 'ykt' and ykt_now:
                    out = self._prelive_ykt_sign(_name, url, state=_state)
                else:
                    return {'done': False, 'detail': '忽略非目标平台或未开启平台的二维码'}
                if isinstance(out, dict) and out.get('done'):
                    # 先占位，堵住 watcher 弹出任务到 on_done 落盘之间的微秒级重启窗口
                    with self.lock:
                        self._prelive_done[_key] = 'signed' if out.get('signed') else 'expired'
                return out

            def _on_done(outcome: dict, _key=key, _name=name) -> None:
                self._prelive_on_done(_key, _name, outcome)

            started = False
            try:
                started = watcher.watch(
                    key=key,
                    course_name=name,
                    hosts=tuple(yktqr.CX_HOSTS) + tuple(yktqr.YKT_HOSTS),
                    label='课间补盯' if is_break else '预盯流',
                    max_duration=max_watch,
                    sign_fn=_sign,
                    on_done=_on_done,
                    on_still_watching=None,
                    soft_notify_after=0.0,
                    match_url=lambda u: bool(self._classify_qr_platform(u)),
                    max_no_stream_retries=(BREAK_QR_NO_STREAM_RETRIES if is_break else 10),
                )
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[预盯流] 启动异常 {name}：{exc}')
                started = False
            if started:
                if is_break:
                    self._record('system', 'info', name,
                                 f'课间补盯已启动（{slot.get("breakStart") or ""}–'
                                 f'{slot.get("breakEnd") or ""}），截到二维码自动签',
                                 trigger='课间补盯', notify=False, ref_id=key)
                    core.log(f'[课间补盯] {name} 已开启课间静默补盯（最长 {int(max_watch)}s）')
                else:
                    core.log(f'[预盯流] {name} 已开启课前静默预盯流（至 {slot.get("startTime")} + {hold}s）')
            else:
                retry_wake = 5.0
        if retry_wake is not None:
            next_wake = retry_wake if next_wake is None else min(float(next_wake), retry_wake)
        return next_wake

    def _start_cx_live_qr_watch(
        self,
        item: dict,
        *,
        aid: str,
        label: str,
        trigger: str,
        allow_notify_need: bool,
        now: float,
    ) -> bool:
        """启动学习通二维码签到后台异步盯流（单连接持续出帧 + 换码自动重交 + 35s 静默宽限）。"""
        watcher = self._live_qr_watcher
        if watcher is None:
            return False
        import yktqr
        item_copy = dict(item)
        course_name = str(item_copy.get('courseName') or '')
        end_ms = int(item_copy.get('endTime') or 0)
        if end_ms > 0:
            rem_sec = max(30.0, (end_ms / 1000.0) - now)
            max_dur = min(300.0, rem_sec)
        else:
            max_dur = 300.0

        def _match_url(url: str) -> bool:
            cx_st = self._get_cx()
            qr_data, qr_err = cx_st.signer.parse_qr(url)
            if qr_err or not qr_data or not qr_data.get('enc'):
                return False
            aid_in_qr = str(qr_data.get('activeId') or '')
            return (not aid_in_qr) or (aid_in_qr == aid)

        def _sign_url(url: str) -> dict:
            cx_st = self._get_cx()
            qr_data, qr_err = cx_st.signer.parse_qr(url)
            if qr_err or not qr_data or not qr_data.get('enc'):
                return {'done': False, 'detail': qr_err or '二维码解析失败'}
            return self._sign_cx_qr_item(item_copy, qr_data)

        def _on_still_watching(_info: dict) -> None:
            if not allow_notify_need:
                return
            should_notify = False
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is None or tr.get('done'):
                    return
                if not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                why = '需人工完成：二维码（直播暂未出现，后台仍在持续盯流，如在现场也可提前扫码）'
                if self._break_qr_watch_on():
                    why += '；课间若补亮码会自动再试'
                self._record('cx', 'need_action', label, why, trigger=trigger,
                             notify=True, ref_id=aid, item=item_copy)

        def _on_done(outcome: dict) -> None:
            if outcome.get('signed'):
                raw = outcome.get('raw') or {}
                used_loc = raw.get('usedLocation') if isinstance(raw, dict) else None
                if (self._on_location_used is not None
                        and isinstance(used_loc, dict)
                        and used_loc.get('lat') is not None
                        and used_loc.get('lng') is not None):
                    try:
                        self._on_location_used(item_copy, used_loc)
                    except Exception:                    # noqa: BLE001
                        pass
                detail = str(outcome.get('detail') or '从 PPT 直播画面识别二维码签到成功')
                self.mark_resolved('cx', aid, detail=detail, count_signed=False)
                self._record('cx', 'signed', label, detail, trigger='直播截码',
                             notify=True, ref_id=aid)
                return

            st_out = str(outcome.get('status') or 'not_seen')
            detail = str(outcome.get('detail') or '')
            raw = outcome.get('raw') or {}
            should_notify = False
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is None or tr.get('done'):
                    return
                tr['qr_watch_done'] = True
                if st_out == 'need':
                    tr['attempts'] = MAX_ATTEMPTS
                if not tr.get('notified_need') and allow_notify_need:
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                if st_out == 'need':
                    why = detail or '需人工完成：验证'
                    snap = dict(item_copy)
                    if '验证码' in list((raw.get('needs') or []) if isinstance(raw, dict) else []):
                        snap['needCaptcha'] = True
                    self._record('cx', 'need_action', label, why, trigger=trigger,
                                 notify=True, ref_id=aid, item=snap)
                else:
                    why = '需人工完成：二维码' + (f'（{detail}）' if detail else '')
                    self._record('cx', 'need_action', label, why, trigger=trigger,
                                 notify=True, ref_id=aid, item=item_copy)

        released_pre = self._release_prelive_for_course(course_name)
        ok = watcher.watch(
            key=f'cx:{aid}',
            course_name=course_name,
            hosts=yktqr.CX_HOSTS,
            label='学习通',
            max_duration=max_dur,
            sign_fn=_sign_url,
            on_done=_on_done,
            on_still_watching=_on_still_watching,
            soft_notify_after=35.0,
            match_url=_match_url,
        )
        if ok:
            self._mark_prelive_done(released_pre, 'handoff')
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is not None:
                    tr['qr_watch_done'] = False
                    # 留存活动快照：课间条件补盯时据此判断是否还有未签的二维码活动
                    tr['qr_item'] = dict(item_copy)
            core.log(f'[自动签到] {label} 已启动后台 PPT 直播盯流（最长 {int(max_dur)}s）')
        return bool(ok)

    def _start_ykt_live_qr_watch(
        self,
        *,
        lid: str,
        classroom_id: str,
        name: str,
        signin_status: int,
        trigger: str,
    ) -> bool:
        """启动雨课堂动态码后台异步盯流（不阻塞主轮询，换码自动重交，遇 51203/ended 立即停止）。"""
        watcher = self._live_qr_watcher
        if watcher is None:
            return False
        import yktqr
        max_dur = 150.0

        def _sign_url(url: str) -> dict:
            ykt_st = self._get_ykt()
            res = ykt_st.ykt.signin_full(
                lid,
                classroom_id,
                name,
                allow_wait=False,
                signin_status=signin_status,
                sign_mode='scan',
                qr_url=url,
                allow_lid_fetch=False,
                scan_free_first=self._ykt_scan_free_first(),
            )
            return self._map_ykt_qr_result(res)

        def _on_still_watching(_info: dict) -> None:
            should_notify = False
            with self.lock:
                tr = self._ykt_track.get(lid)
                if tr is None or tr.get('done'):
                    return
                if not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                why = '需要动态码签到（后台仍在盯 PPT 直播流，也可直接用官方 App 扫码）'
                if self._break_qr_watch_on():
                    why += '；课间若补亮码会自动再试'
                self._record(
                    'ykt', 'need_action', name, why,
                    trigger=trigger, notify=True, ref_id=lid,
                )

        def _on_done(outcome: dict) -> None:
            now_done = self._clock()
            ykt_st = self._get_ykt()
            if outcome.get('signed'):
                detail = str(outcome.get('detail') or '从 PPT 直播画面动态码签到成功')
                self.mark_resolved('ykt', lid, detail=detail, count_signed=False)
                try:
                    checked_at = ykt_st.ykt.store.load_checked().get(lid, '')
                except Exception:                        # noqa: BLE001
                    checked_at = _now_str(now_done)
                with ykt_st.lock:
                    for it in ykt_st.lessons:
                        if str(it.get('lessonId') or '') == lid:
                            it['checkedAt'] = checked_at or _now_str(now_done)
                            it['signinStatus'] = 1
                with self.lock:
                    tr = self._ykt_track.get(lid)
                    if tr is not None:
                        tr['first_seen'] = 0.0
                        tr['due_at'] = 0.0
                        tr['scan_tries'] = 0
                self._record('ykt', 'signed', name, detail, trigger='直播截码',
                             notify=True, ref_id=lid)
                self.wake_ykt_questions()
                return

            raw = outcome.get('raw') if isinstance(outcome.get('raw'), dict) else {}
            need_upgrade = bool(raw.get('needUpgrade'))
            st_out = str(outcome.get('status') or '')
            detail = str(outcome.get('detail') or '')
            should_notify = False
            with self.lock:
                tr = self._ykt_track.get(lid)
                if tr is None or tr.get('done'):
                    return
                if st_out == 'ended':
                    tr['done'] = True
                    return
                tr['awaiting_scan'] = True
                tr['probe_since'] = tr.get('probe_since') or now_done
                if need_upgrade:
                    tr['verify_blocked'] = True
                tr['next_try'] = now_done + 15.0
                if not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                why = '服务端要求最新版客户端扫码（51203）' if need_upgrade else (
                    (detail or '需要手动扫码') + '（手机官方 App 扫码后会自动同步）'
                )
                self._record('ykt', 'need_action', name, why, trigger=trigger,
                             notify=True, ref_id=lid)

        released_pre = self._release_prelive_for_course(name)
        ok = watcher.watch(
            key=f'ykt:{lid}',
            course_name=name,
            hosts=yktqr.YKT_HOSTS,
            label='雨课堂',
            max_duration=max_dur,
            sign_fn=_sign_url,
            on_done=_on_done,
            on_still_watching=_on_still_watching,
            soft_notify_after=35.0,
        )
        if ok:
            self._mark_prelive_done(released_pre, 'handoff')
            core.log(f'[雨课堂] {name} 已启动后台 PPT 动态码盯流（最长 {int(max_dur)}s）')
        return bool(ok)
