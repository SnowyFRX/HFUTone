"""autosign_ai.py —— 自动签到引擎的随堂题 AI 自动作答与课件预生成 Mixin。"""
from __future__ import annotations

import concurrent.futures
import re
import sys
import threading

import aicache
import aihelper
import jwschedule
import yktapi
import yktcore as core


def _as_mod():
    return sys.modules['autosign']


def _autosign_const(name: str, default):
    mod = sys.modules.get('autosign')
    return getattr(mod, name, default) if mod is not None else default


def _now_str(ts: float | None = None) -> str:
    return _as_mod()._now_str(ts)


MIN_POLL_INTERVAL = 60
CX_POLL_IM_ONLINE_SEC = 600.0
CX_POLL_IM_OFFLINE_SEC = 180.0
CX_UNBLOCK_QUIET_SEC = 600.0
CX_UNBLOCK_QUIET_INTERVAL = 900.0
TRACK_TTL_SEC = 86400.0
AI_ANSWER_TYPES = (1, 2, 4)
AI_ANSWER_MAX_ATTEMPTS = 3
AI_ANSWER_RATIO_SHORT = 0.50
AI_ANSWER_RATIO_LONG = 0.85
AI_ANSWER_RATIO_RAMP_SEC = 240.0
AI_ANSWER_MIN_REMAIN = 30.0
AI_ANSWER_MIN_RATIO = 0.40
AI_ANSWER_PREP_SEC = 8.0
AI_ANSWER_CACHE_PREP = 2.0
AI_ANSWER_RETRY = (5.0, 10.0, 20.0)
AI_ANSWER_GRACE_SEC = 120.0
AI_ANSWER_PRE_NOTIFY_MIN_SEC = 5.0
AI_PREPARE_FAIL_MAX = 3
AI_PREPARE_COOLDOWN_SEC = 600.0
PRES_REFRESH_SEC = 120.0
AI_ANSWER_CACHE_MAX = 500


class _AutoSignAiMixin:
    """雨课堂随堂题同步、自适应提交、AI 预生成与轮询策略计算方法集合。"""

    # ------------------------------------------------------------ AI 自动作答

    def _ykt_ai_enabled(self, cfg: dict | None = None) -> bool:
        c = cfg if cfg is not None else self._cfg()
        return bool((c.get('ykt') or {}).get('aiAutoAnswer'))

    def poll_ykt_questions_once(self, trigger: str = 'AI 自动作答') -> dict:
        """同步雨课堂随堂题；客观题到自适应提交点（限时 50%~85%）由 AI 作答并提交。

        提交点由 _submit_at 计算：比例随限时递增（60s→50%，300s+→85%），
        再扣掉发现延迟（下限 40%），并保证不晚于截止前 30 秒、不早于发现时刻+准备时间。
        未到点的题存进 _q_pending，由 _poll_loop 按 _next_q_fire 精确唤醒提交。
        """
        cfg = self._cfg()
        if not self._ykt_ai_enabled(cfg):
            return {'ok': True, 'skipped': 'disabled'}
        ykt_state = self._get_ykt()
        if not getattr(ykt_state, 'logged_in', False):
            return {'ok': True, 'skipped': 'not_logged_in'}
        if getattr(ykt_state, 'busy', False):
            return {'ok': True, 'skipped': 'busy'}

        now = self._clock()
        with ykt_state.lock:
            lessons = [dict(r) for r in (ykt_state.lessons or [])]
        # 没有进行中课堂：题目本来就不存在，只低频探测 on_lesson（60 秒一次）
        if not lessons:
            refreshed = False
            if (now - self._last_q_refresh) >= 60:
                try:
                    ykt_state.refresh(force=True)
                    refreshed = True
                    self._last_q_refresh = now
                    with ykt_state.lock:
                        lessons = [dict(r) for r in (ykt_state.lessons or [])]
                except Exception:                    # noqa: BLE001
                    pass
            if not lessons:
                # 课堂都结束了：缓存里没交出去的题别再等到点提交（服务端已收题）
                if refreshed:
                    with self.lock:
                        self._q_pending.clear()
                        self._next_q_fire = 0.0
                return {'ok': True, 'skipped': 'no_lesson', 'lessons': 0}
        # 只开 AI 作答、没开自动签到时，也要保持课堂列表新鲜
        elif (now - self._last_ykt_poll) > 60:
            try:
                ykt_state.refresh(force=True)
                self._last_ykt_poll = now
                with ykt_state.lock:
                    lessons = [dict(r) for r in (ykt_state.lessons or [])]
            except Exception:                        # noqa: BLE001
                pass
        cfg_ai = dict((cfg.get('ai') or {}))
        targets = [row for row in lessons
                   if str(row.get('lessonId') or '')
                   and (row.get('checkedAt') or row.get('signinStatus'))]
        # 课件里的未发布题：每节课 120 秒拉一次，后台预生成答案
        for row in targets:
            lid = str(row.get('lessonId') or '')
            if (now - float(self._pres_at.get(lid) or 0)) > PRES_REFRESH_SEC:
                self._pres_at[lid] = now
                threading.Thread(
                    target=self._prepare_from_presentation,
                    args=(ykt_state, lid), daemon=True).start()
        fetched: dict[str, tuple] = {}
        if targets:
            # 每节课一条独立 WS，串行拉 3 节要 12 秒；并发后整轮 ≈4 秒
            workers = min(4, len(targets))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {
                    ex.submit(ykt_state.ykt.questions,
                              str(row.get('lessonId') or ''), wait=4.0): row
                    for row in targets
                }
                for fut in concurrent.futures.as_completed(futs):
                    row = futs[fut]
                    lid = str(row.get('lessonId') or '')
                    try:
                        fetched[lid] = fut.result()
                    except Exception as exc:         # noqa: BLE001
                        fetched[lid] = ([], str(exc), 0)

        handled = 0
        for row in targets:
            lid = str(row.get('lessonId') or '')
            qs, err, cur_si = fetched.get(lid, ([], 'no result', 0))
            if err or not qs:
                continue
            # 这里拿到的是 WS timeline 里的**已发布题**，一律不按页过滤：
            # 页号不能当时间线用 —— 老师可能翻到第 30 页之后才发布挂在第 10 页
            # 的题，按「页号 < 当前页」判断会漏掉真正需要作答的题。
            # 要不要处理由 _handle_ykt_question 依据 closed / answered 决定。
            for q in qs:
                if self._handle_ykt_question(ykt_state, q, row, cfg_ai, trigger):
                    handled += 1

        # 顺手清掉一天前的题目跟踪
        with self.lock:
            for pid in list(self._q_track):
                tr = self._q_track.get(pid) or {}
                if (now - float(tr.get('updated_at') or 0)) > TRACK_TTL_SEC:
                    self._q_track.pop(pid, None)
            for pid in list(self._q_answers):
                if (now - float(self._q_answers[pid].get('at') or 0)) > TRACK_TTL_SEC:
                    self._q_answers.pop(pid, None)
            for pid in list(self._q_media):
                if (now - float(self._q_media[pid].get('at') or 0)) > TRACK_TTL_SEC:
                    self._q_media.pop(pid, None)
            # 快照过期（超过截止 60 秒）或已答的丢弃；expire_at == 0 表示不限时题，
            # 不按截止时间清理（仍受 24h 跟踪 TTL 与课堂结束清理约束）。
            for pid in list(self._q_pending):
                snap = self._q_pending[pid]
                tr = self._q_track.get(pid) or {}
                raw_exp = snap.get('expire_at')
                if raw_exp is None:
                    _exp = float(snap.get('submit_at') or 0) + 60.0
                else:
                    _exp = float(raw_exp)
                expired = (_exp > 0) and (now > _exp)
                if tr.get('answered') or expired:
                    self._q_pending.pop(pid, None)
            self._next_q_fire = min(
                (float(s.get('submit_at') or 0) for s in self._q_pending.values()),
                default=0.0)
        return {'ok': True, 'handled': handled, 'lessons': len(lessons)}

    def _run_due_questions(self, now: float) -> int:
        """到点提交：用已缓存的题目快照，不再重新拉题。"""
        cfg = self._cfg()
        if not self._ykt_ai_enabled(cfg):
            return 0
        with self.lock:
            due = [(pid, dict(snap)) for pid, snap in self._q_pending.items()
                   if float(snap.get('submit_at') or 0) <= now]
        if not due:
            with self.lock:
                self._next_q_fire = min(
                    (float(s.get('submit_at') or 0) for s in self._q_pending.values()),
                    default=0.0)
            return 0
        ykt_state = self._get_ykt()
        if not getattr(ykt_state, 'logged_in', False):
            return 0
        cfg_ai = dict((cfg.get('ai') or {}))
        n = 0
        for pid, snap in due:
            try:
                if self._handle_ykt_question(ykt_state, snap.get('q') or {},
                                             snap.get('row') or {}, cfg_ai,
                                             'AI 到点提交'):
                    n += 1
            except Exception as exc:                 # noqa: BLE001
                core.log(f'[AI 作答] 到点提交异常：{exc}')
            with self.lock:
                cur = self._q_pending.get(pid)
                # _handle 可能因为准备时间变长又存了更晚的快照，别误删
                if not cur or float(cur.get('submit_at') or 0) <= now:
                    self._q_pending.pop(pid, None)
        with self.lock:
            self._next_q_fire = min(
                (float(s.get('submit_at') or 0) for s in self._q_pending.values()),
                default=0.0)
        return n

    def _handle_ykt_question(self, ykt_state, q: dict, row: dict,
                             cfg_ai: dict, trigger: str) -> bool:
        if not isinstance(q, dict):
            return False
        pid = str(q.get('problemId') or '')
        if not pid or q.get('closed') or q.get('answered'):
            return False
        ptype = int(q.get('problemType') or 1)
        name = str(row.get('name') or row.get('courseName') or '课堂')
        type_name = str(q.get('typeName') or yktapi.TYPE_NAME.get(ptype, '题目'))
        now = self._clock()

        # 主观/填空：不代答，只提醒（桌面托盘 + 安卓悬浮窗/通知）
        if ptype not in AI_ANSWER_TYPES:
            with self.lock:
                tr = self._q_track.setdefault(pid, {'notified': False, 'answered': False})
                tr['updated_at'] = now
                if tr.get('notified'):
                    return False
                tr['notified'] = True
            self._record('ykt', 'notice', name,
                         f'{type_name}已发布，请手动作答（AI 只提供解析）',
                         trigger=trigger, notify=True, ref_id=pid)
            return True

        dt = int(q.get('dt') or 0)
        limit = int(q.get('limitSec') or 0)
        ext = int(q.get('extendSec') or 0)
        if dt <= 0:
            return False
        # 不限时（服务端没给单题时限）：交给独立策略，不再一律跳过
        if q.get('unlimited') or limit <= 0:
            return self._handle_unlimited_question(
                ykt_state, q, row, cfg_ai, trigger, pid, name, type_name, ptype, now)
        window = limit + ext
        due = dt + window
        with self.lock:
            tr = self._q_track.setdefault(pid, {
                'notified': False, 'answered': False, 'attempts': 0,
                'next_try': 0.0, 'found_at': now})
            tr['updated_at'] = now
            found_at = float(tr.get('found_at') or now)
        cached_answer = self._answer_from_cache(pid, q)
        # 预生成答案若已被判定为低置信度：限时题不要白等到 85% 提交点，立刻通知人工确认！
        if cached_answer and self._q_confidence(pid, q) == 'low':
            return self._q_low_confidence(pid, name, tr, cached_answer, trigger)
        prep = AI_ANSWER_CACHE_PREP if cached_answer else AI_ANSWER_PREP_SEC
        submit_at = self._submit_at(dt, window, found_at, prep)
        # 超过截止 + 缓冲期才算真没戏；之前一到 due 就 return，等于放弃服务端
        # 给的那段容错窗口（见 AI_ANSWER_GRACE_SEC 注释）。
        if now >= due + AI_ANSWER_GRACE_SEC:
            with self.lock:
                self._q_pending.pop(pid, None)
            return False
        if now < submit_at:
            # 还没到提交点：把题目快照留到内存里，让 _poll_loop 到点精确提交。
            # expire_at 记截止 + 缓冲期：快照要活到缓冲期末尾，否则提交失败后
            # 还没来得及重试就被清理掉了。
            with self.lock:
                self._q_pending[pid] = {'q': dict(q), 'row': dict(row),
                                        'submit_at': submit_at,
                                        'expire_at': due + AI_ANSWER_GRACE_SEC}
                if not self._next_q_fire or submit_at < self._next_q_fire:
                    self._next_q_fire = submit_at
            self._notify_scheduled_submit(
                pid, name, type_name, submit_at, now, cached_answer)
            return False

        with self.lock:
            tr = self._q_track.get(pid) or tr
            if tr.get('answered') or (tr.get('next_try') and now < tr['next_try']):
                return False
            if int(tr.get('attempts') or 0) >= AI_ANSWER_MAX_ATTEMPTS:
                return False

        return self._submit_answer(ykt_state, q, row, cfg_ai, trigger,
                                   pid, name, ptype, tr)

    def _notify_scheduled_submit(self, pid: str, name: str, type_name: str,
                                 submit_at: float, now: float,
                                 cached_answer: str = '') -> bool:
        """进入自动提交倒计时排程时第一时间推预告（按 pid 去重，临近 ≤5s 跳过防连弹）。"""
        if (submit_at - now) <= AI_ANSWER_PRE_NOTIFY_MIN_SEC:
            return False
        with self.lock:
            tr = self._q_track.get(pid)
            if not tr or tr.get('scheduled_notified') or tr.get('answered'):
                return False
            tr['scheduled_notified'] = True
        eta_str = _now_str(submit_at)
        ans_hint = f'（预计选 {cached_answer}）' if cached_answer else ''
        self._record(
            'ykt', 'notice', name,
            f'{type_name}即将于 {eta_str} 自动提交{ans_hint}',
            trigger='AI 自动答题预告',
            notify=True,
            ref_id=pid,
        )
        return True

    def _est_minutes(self, pid: str, q: dict) -> float:
        """取 AI 对「中等学生完成本题预计耗时」的估算（分钟）。0 = 没估过。"""
        h = self._body_hash(q)
        with self.lock:
            c = self._q_answers.get(pid)
            if c and c.get('hash') == h and c.get('est'):
                return float(c['est'])
        try:
            shared = aicache.get(pid, h)
            if shared:
                return float(shared.get('estMinutes') or 0)
        except Exception:                            # noqa: BLE001
            pass
        return 0.0

    def _handle_unlimited_question(self, ykt_state, q: dict, row: dict,
                                   cfg_ai: dict, trigger: str, pid: str,
                                   name: str, type_name: str, ptype: int,
                                   now: float) -> bool:
        """不限时题目的提交策略（设置 ykt.unlimitedMode）：

        - notice：只提醒一次，不提交（默认）
        - delay ：发题后 ykt.unlimitedDelayMin 分钟提交
        - ai    ：由 AI 估算「普通中等水平学生完成本题所需分钟数」，到点提交
        """
        cfg = self._cfg()
        cfg_ykt = (cfg.get('ykt') or {})
        mode = str(cfg_ykt.get('unlimitedMode') or 'notice').strip().lower()
        if mode not in ('notice', 'delay', 'ai'):
            mode = 'notice'
        dt = int(q.get('dt') or 0)

        with self.lock:
            tr = self._q_track.setdefault(pid, {
                'notified': False, 'answered': False, 'attempts': 0,
                'next_try': 0.0, 'found_at': now})
            tr['updated_at'] = now

        if mode == 'notice':
            with self.lock:
                if tr.get('notified'):
                    return False
                tr['notified'] = True
            self._record('ykt', 'notice', name,
                         f'{type_name}不限时，请手动作答（AI 只提供解析）',
                         trigger=trigger, notify=True, ref_id=pid)
            return False

        cached_answer = self._answer_from_cache(pid, q)
        est = 0.0
        if mode == 'delay':
            try:
                delay_min = int(cfg_ykt.get('unlimitedDelayMin') or 5)
            except (TypeError, ValueError):
                delay_min = 5
            delay_min = max(1, delay_min)
            target = dt + delay_min * 60
        else:  # ai
            if cached_answer:
                if self._q_confidence(pid, q) == 'low':
                    return self._q_low_confidence(pid, name, tr, cached_answer, trigger)
                est = self._est_minutes(pid, q)
            else:
                if self._should_fetch_ai_media(cfg_ai):
                    img_bytes, img_mime, ctx_text = self._resolve_q_media(
                        ykt_state, str(row.get('lessonId') or ''), pid)
                else:
                    img_bytes, img_mime, ctx_text = None, 'image/jpeg', ''
                res = aihelper.explain_question(
                    cfg_ai, type_name=type_name,
                    body=str(q.get('body') or ''),
                    options=q.get('options') or [],
                    context_text=ctx_text,
                    image_bytes=img_bytes,
                    image_mime=img_mime,
                    problem_id=pid)
                if not res.get('ok'):
                    return self._q_fail(pid, name, tr, f'AI 解析失败：{res.get("error")}', trigger)
                answer = self._answer_key(ptype, str(res.get('suggested') or ''),
                                          q.get('options') or [])
                if not answer:
                    return self._q_fail(pid, name, tr, 'AI 没给出可用答案', trigger)
                est = float(res.get('estMinutes') or 0)
                conf = str(res.get('confidence') or '').strip().lower()
                with self.lock:
                    self._q_answers[pid] = {'answer': answer, 'hash': self._body_hash(q),
                                            'at': now, 'est': est,
                                            'confidence': conf}
                if conf == 'low':
                    return self._q_low_confidence(pid, name, tr, answer, trigger)
                cached_answer = answer
            if est <= 0:
                est = 5.0            # AI 没给估时就按 5 分钟兜底
            # 防止模型偶发输出异常大数字（如题号/年份）导致永远不提交
            est = max(1.0, min(120.0, est))
            target = dt + int(est * 60)

        prep = AI_ANSWER_CACHE_PREP if cached_answer else AI_ANSWER_PREP_SEC
        # 已经过了目标时间就立即提交；只有还没到点时才预留准备时间。
        # 否则每到点都会被 now+prep 再推后，永远交不上。
        submit_at = int(now) if target <= now else max(int(target), int(now + prep))
        with self.lock:
            tr2 = self._q_track.get(pid) or tr
            if tr2.get('answered') or (tr2.get('next_try') and now < tr2['next_try']):
                return False
            if int(tr2.get('attempts') or 0) >= AI_ANSWER_MAX_ATTEMPTS:
                return False
        if now < submit_at:
            with self.lock:
                self._q_pending[pid] = {'q': dict(q), 'row': dict(row),
                                        'submit_at': submit_at,
                                        'expire_at': 0}   # 0 = 不限时，不按截止清理
                if not self._next_q_fire or submit_at < self._next_q_fire:
                    self._next_q_fire = submit_at
            self._notify_scheduled_submit(
                pid, name, type_name, submit_at, now, cached_answer)
            return False
        # 到点：复用正常提交路径（答案已在缓存里）
        return self._submit_answer(ykt_state, q, row, cfg_ai, trigger, pid, name, ptype, tr)

    def _submit_answer(self, ykt_state, q: dict, row: dict, cfg_ai: dict,
                       trigger: str, pid: str, name: str, ptype: int, tr: dict) -> bool:
        """真正提交一道题（正常题与不限时题共用）。"""
        cached_answer = self._answer_from_cache(pid, q)
        answer = cached_answer
        conf = self._q_confidence(pid, q) if answer else ''
        if not answer:
            if self._should_fetch_ai_media(cfg_ai):
                img_bytes, img_mime, ctx_text = self._resolve_q_media(
                    ykt_state, str(row.get('lessonId') or ''), pid)
            else:
                img_bytes, img_mime, ctx_text = None, 'image/jpeg', ''
            res = aihelper.explain_question(
                cfg_ai, type_name=str(q.get('typeName') or ''),
                body=str(q.get('body') or ''),
                options=q.get('options') or [],
                context_text=ctx_text,
                image_bytes=img_bytes,
                image_mime=img_mime,
                problem_id=pid)
            if not res.get('ok'):
                return self._q_fail(pid, name, tr, f'AI 解析失败：{res.get("error")}', trigger)
            answer = self._answer_key(ptype, str(res.get('suggested') or ''),
                                      q.get('options') or [])
            if not answer:
                return self._q_fail(pid, name, tr, 'AI 没给出可用答案', trigger)
            conf = str(res.get('confidence') or '').strip().lower()
            with self.lock:
                self._q_answers[pid] = {'answer': answer, 'hash': self._body_hash(q),
                                        'at': self._clock(),
                                        'est': float(res.get('estMinutes') or 0),
                                        'confidence': conf}
        # 低置信度护栏：AI 明确判断「图看不清 / 题干残缺 / 依赖口述」时，
        # 不冒险盲交，改发强提醒把参考答案推给用户人工确认。
        if conf == 'low':
            return self._q_low_confidence(pid, name, tr, answer, trigger)
        try:
            bearer = ykt_state.ykt.creds_for(str(row.get('lessonId') or '')).bearer
        except Exception:                            # noqa: BLE001
            bearer = ''
        out = ykt_state.ykt.submit_auto(
            pid, ptype, yktapi.normalize_result(ptype, answer),
            yktapi.now_dt_ms(), bearer=bearer,
            lesson_id=str(row.get('lessonId') or ''))
        if out.get('ok'):
            with self.lock:
                tr['answered'] = True
                tr['next_try'] = 0.0
            self._record('ykt', 'answered', name,
                         f'AI 自动作答：{answer}', trigger=trigger, ref_id=pid)
            return True
        return self._q_fail(pid, name, tr, f'提交失败：{out.get("error") or out}', trigger)

    def _q_low_confidence(self, pid: str, name: str, tr: dict,
                          answer: str, trigger: str) -> bool:
        """AI 置信度为低时降级为人工确认提醒，绝不盲交。"""
        should_notify = False
        with self.lock:
            tr['attempts'] = AI_ANSWER_MAX_ATTEMPTS
            tr['next_try'] = 0.0
            if not tr.get('notified'):
                tr['notified'] = True
                should_notify = True
            self._q_pending.pop(pid, None)
        if should_notify:
            self._record(
                'ykt', 'need_action', name,
                f'AI 把握较低（参考：{answer}），已暂停自动提交，请人工确认',
                trigger=trigger, notify=True, ref_id=pid,
            )
        core.log(f'[AI 作答] {name} {pid} 置信度低（参考 {answer}），降级人工确认')
        return False

    def _q_fail(self, pid: str, name: str, tr: dict, detail: str, trigger: str) -> bool:
        with self.lock:
            attempts = int(tr.get('attempts') or 0) + 1
            tr['attempts'] = attempts
            idx = min(attempts - 1, len(_autosign_const('AI_ANSWER_RETRY', AI_ANSWER_RETRY)) - 1)
            tr['next_try'] = self._clock() + _autosign_const('AI_ANSWER_RETRY', AI_ANSWER_RETRY)[idx]
            final = attempts >= AI_ANSWER_MAX_ATTEMPTS and not tr.get('notified')
            if final:
                tr['notified'] = True
        if final:
            self._record('ykt', 'notice', name, detail + '（请手动作答）',
                         trigger=trigger, notify=True, ref_id=pid)
        core.log(f'[AI 作答] {name} {pid} 失败：{detail}')
        return False

    @staticmethod
    def _submit_at(dt: int, window: int, found_at: float, prep: float = AI_ANSWER_PREP_SEC) -> int:
        """提交点：比例随限时递增（60s 50% → 300s+ 85%），再扣发现延迟。

        - 短题受"截止前 30 秒"约束，不会晚于 50%；
        - 长题没有 65% 上限，300 秒以上按 85% 提交；
        - 发现越晚比例越提前（下限 40%），并保证发现后留出准备时间；
        - 已预生成答案时 prep 只需 2 秒，否则按一次 AI 调用估 8 秒。
        """
        if window <= 0:
            return int(dt)
        ramp = min(1.0, max(0.0, (window - 60.0) / AI_ANSWER_RATIO_RAMP_SEC))
        base_ratio = AI_ANSWER_RATIO_SHORT + (AI_ANSWER_RATIO_LONG - AI_ANSWER_RATIO_SHORT) * ramp
        delay = max(0.0, float(found_at) - float(dt))
        ratio = base_ratio - delay / window
        ratio = max(AI_ANSWER_MIN_RATIO, min(AI_ANSWER_RATIO_LONG, ratio))
        target = dt + int(ratio * window)
        target = min(target, dt + int(window - AI_ANSWER_MIN_REMAIN))
        target = max(target, int(found_at + prep))
        return min(target, dt + int(window) - 1)

    @staticmethod
    def _answer_key(ptype: int, suggested: str, options: list) -> str:
        """把 AI 的「推荐答案」映射成题目选项 key。"""
        s = str(suggested or '').strip()
        if not s:
            return ''
        if ptype == 2:
            return re.sub(r'[，、\s]+', ',', s).strip(',').upper()
        letters = re.findall(r'[A-Ha-h]', s)
        if len(s) == 1 and letters:
            return letters[0].upper()
        for opt in options or []:
            if not isinstance(opt, dict):
                continue
            val = str(opt.get('value') or '').strip()
            key = str(opt.get('key') or '').strip()
            if val and (val == s or s in val or val in s):
                return key.upper()
        if ptype == 4:
            if '正确' in s or s in ('对', '√', 'T', 'true'):
                return 'A'
            if '错误' in s or s in ('错', '×', 'F', 'false'):
                return 'B'
        return s[:1].upper()

    # ------------------------------------------------------------ 提前备答案

    @staticmethod
    def _body_hash(q: dict) -> str:
        return aicache.body_hash(q.get('body') or '', q.get('options') or [])

    @staticmethod
    def _build_slide_context(slides: list, pos: int, deck_title: str = '') -> str:
        """抽取相邻 2~3 页课件文本作为推理上下文（老师常在前一两页放公式/定义）。"""
        if not isinstance(slides, list) or not slides:
            return f'课件标题：{deck_title}' if deck_title else ''
        snippets: list[str] = []
        if deck_title:
            snippets.append(f'课件：{deck_title}')
        lo = max(0, pos - 2)
        hi = min(len(slides), pos + 2)
        for i in range(lo, hi):
            if i == pos:
                continue
            s = slides[i]
            if not isinstance(s, dict):
                continue
            parts: list[str] = []
            for k in ('title', 'text', 'note'):
                v = str(s.get(k) or '').strip()
                if v:
                    parts.append(v)
            pr = s.get('problem')
            if isinstance(pr, dict):
                pb = str(pr.get('body') or '').strip()
                if pb:
                    parts.append(pb)
            if parts:
                pno = s.get('index') or (i + 1)
                snippets.append(f'[第{pno}页] ' + ' '.join(parts))
        return '\n'.join(snippets)[:600]

    @staticmethod
    def _fetch_slide_image(url: str) -> tuple[bytes | None, str]:
        """下载随堂题对应的 PPT 原图（≤4MB），供多模态思考模型读公式/电路/图表。"""
        u = str(url or '').strip()
        if not u.startswith(('http://', 'https://')):
            return None, 'image/jpeg'
        try:
            # 必须走 core.fetch_bytes（yktcore.Resp 仅存解码后文本 body，没有 .raw）
            raw = core.fetch_bytes(u, referer=core.SERVER + '/', timeout=12)
            if not raw or len(raw) > 4 * 1024 * 1024:
                return None, 'image/jpeg'
            if raw.startswith(b'\x89PNG\r\n\x1a\n'):
                mime = 'image/png'
            elif raw.startswith(b'RIFF') and raw[8:12] == b'WEBP':
                mime = 'image/webp'
            elif raw.startswith((b'GIF87a', b'GIF89a')):
                mime = 'image/gif'
            else:
                mime = 'image/jpeg'
            return raw, mime
        except Exception:                            # noqa: BLE001
            return None, 'image/jpeg'

    def _index_presentation_media(self, items: list | None) -> None:
        """从 lesson_info() 结果里索引每道题的 PPT 原图 URL 与相邻课件上下文。"""
        now = self._clock()
        updates: dict[str, dict] = {}
        for item in items or []:
            if not isinstance(item, dict):
                continue
            slides = item.get('slides') or []
            if not isinstance(slides, list):
                continue
            deck_title = str(item.get('title') or '').strip()
            for pos, slide in enumerate(slides):
                if not isinstance(slide, dict):
                    continue
                prob = slide.get('problem')
                if not isinstance(prob, dict):
                    continue
                pid = str(prob.get('problemId') or '').strip()
                if not pid:
                    continue
                img_url = str(slide.get('url') or prob.get('cover') or '').strip()
                ctx = self._build_slide_context(slides, pos, deck_title=deck_title)
                if img_url or ctx:
                    updates[pid] = {'imageUrl': img_url, 'context': ctx, 'at': now}
        if updates:
            with self.lock:
                self._q_media.update(updates)
                if len(self._q_media) > AI_ANSWER_CACHE_MAX:
                    oldest = sorted(self._q_media,
                                    key=lambda k: float(self._q_media[k].get('at') or 0))
                    for k in oldest[:len(self._q_media) - AI_ANSWER_CACHE_MAX]:
                        self._q_media.pop(k, None)

    def _resolve_q_media(self, ykt_state, lid: str, pid: str) -> tuple[bytes | None, str, str]:
        """获取一道题的 (PPT原图字节, mime, 相邻课件文本上下文)。"""
        with self.lock:
            entry = dict(self._q_media.get(pid) or {})
        if not entry and lid and ykt_state is not None:
            try:
                fn = getattr(getattr(ykt_state, 'ykt', None), 'lesson_info', None)
                if callable(fn):
                    self._index_presentation_media(fn(lid))
                    with self.lock:
                        entry = dict(self._q_media.get(pid) or {})
            except Exception:                        # noqa: BLE001
                pass
        img_url = str(entry.get('imageUrl') or '')
        ctx = str(entry.get('context') or '')
        img_bytes, img_mime = self._fetch_slide_image(img_url) if img_url else (None, 'image/jpeg')
        return img_bytes, img_mime, ctx

    def _q_confidence(self, pid: str, q: dict) -> str:
        h = self._body_hash(q)
        with self.lock:
            c = self._q_answers.get(pid)
            if c and c.get('hash') == h and c.get('confidence'):
                return str(c['confidence'])
        try:
            shared = aicache.get(pid, h)
            if shared and shared.get('confidence'):
                return str(shared['confidence'])
        except Exception:                            # noqa: BLE001
            pass
        return ''

    def _schedule_prepare(self, pid: str, prob: dict,
                          image_url: str = '', context: str = '') -> None:
        pid = str(pid or '')
        if not pid or not isinstance(prob, dict):
            return
        # 纯图片题（题干文字为空但有 PPT 原图）也要允许预生成！
        if not (prob.get('body') or prob.get('options') or image_url):
            return
        h = self._body_hash(prob)
        now = self._clock()
        with self.lock:
            if image_url or context:
                self._q_media[pid] = {'imageUrl': str(image_url or ''),
                                      'context': str(context or ''), 'at': now}
            cached = self._q_answers.get(pid)
            if cached and cached.get('hash') == h:
                return
            fail = self._prepare_fail.get(pid)
            if fail and float(fail.get('next_at') or 0) > now:
                return          # 冷却中，跳过
            if pid in self._q_prepare_set:
                return
            self._q_prepare_set.add(pid)
            item = dict(prob)
            if image_url:
                item['_imageUrl'] = str(image_url)
            if context:
                item['_context'] = str(context)
            self._q_prepare_q.append((pid, item))

    @staticmethod
    def _should_fetch_ai_media(cfg_ai: dict | None) -> bool:
        """未配齐 AI 接口/模型/Key 时跳过 PPT 图片下载，避免白等最高 12 秒超时。"""
        # 仅在走真实 explain_question 时拦截，不影响单测 stub 替换 explain_question
        fn = getattr(aihelper, 'explain_question', None)
        if getattr(fn, '__module__', '') == 'aihelper' and getattr(fn, '__name__', '') == 'explain_question':
            return aihelper.is_configured(cfg_ai)
        return True

    def _prepare_one(self, pid: str, prob: dict) -> bool:
        """预生成一道题的答案（同时发送 PPT 原图与相邻课件上下文）。返回 True=成功（含跳过）。"""
        cfg = self._cfg()
        if not self._ykt_ai_enabled(cfg):
            return True
        cfg_ai = dict(cfg.get('ai') or {})
        if not self._should_fetch_ai_media(cfg_ai):
            return False
        # presentation/fetch 返回的题型键名是 'type' 而非 'problemType'，
        # 必须两处兼顾，否则多选题（type=2）会被当单选截断、主观/填空题（type=3/5）也会白跑预生成。
        ptype = int(prob.get('problemType') or prob.get('type') or 1)
        if ptype not in AI_ANSWER_TYPES:
            return True
        img_url = str(prob.get('_imageUrl') or '')
        ctx_text = str(prob.get('_context') or '')
        if not img_url or not ctx_text:
            with self.lock:
                m = self._q_media.get(pid) or {}
            img_url = img_url or str(m.get('imageUrl') or '')
            ctx_text = ctx_text or str(m.get('context') or '')
        img_bytes, img_mime = self._fetch_slide_image(img_url) if img_url else (None, 'image/jpeg')
        type_name = str(prob.get('typeName') or yktapi.TYPE_NAME.get(ptype, '') or '')
        res = aihelper.explain_question(
            cfg_ai,
            type_name=type_name,
            body=str(prob.get('body') or ''),
            options=prob.get('options') or [],
            context_text=ctx_text,
            image_bytes=img_bytes,
            image_mime=img_mime,
            problem_id=pid,
        )
        if not res.get('ok'):
            return False
        answer = self._answer_key(ptype, str(res.get('suggested') or ''),
                                  prob.get('options') or [])
        if not answer:
            return False
        with self.lock:
            self._q_answers[pid] = {'answer': answer,
                                    'hash': self._body_hash(prob),
                                    'at': self._clock(),
                                    'est': float(res.get('estMinutes') or 0),
                                    'confidence': str(res.get('confidence') or '').strip().lower()}
            if len(self._q_answers) > AI_ANSWER_CACHE_MAX:
                oldest = sorted(self._q_answers,
                                key=lambda k: float(self._q_answers[k].get('at') or 0))
                for k in oldest[:len(self._q_answers) - AI_ANSWER_CACHE_MAX]:
                    self._q_answers.pop(k, None)
        return True

    def ai_prepare_status(self, problem_ids: list[str] | None = None) -> dict[str, str]:
        """返回指定题号（或全部队列）的后台 AI 预生成状态：preparing / queued。"""
        wanted = {str(p) for p in problem_ids if p} if problem_ids is not None else None
        out: dict[str, str] = {}
        with self.lock:
            cur = str(getattr(self, '_q_preparing_pid', '') or '')
            if cur and (wanted is None or cur in wanted):
                out[cur] = 'preparing'
            for q_pid, _ in self._q_prepare_q:
                spid = str(q_pid or '')
                if not spid or spid in out:
                    continue
                if wanted is None or spid in wanted:
                    out[spid] = 'queued'
        return out

    def _prepare_loop(self) -> None:
        while not self._stop.is_set():
            # 出队与登记 preparing 必须在同一把锁内：ai_prepare_status() 会持锁遍历队列，
            # 若 popleft 在锁外，CPython deque 迭代期间被修改会抛 RuntimeError。
            item = None
            with self.lock:
                if self._q_prepare_q:
                    item = self._q_prepare_q.popleft()
                    self._q_preparing_pid = item[0]
            if item is None:
                self._stop.wait(2.0)
                continue
            pid, prob = item
            ok = True
            try:
                ok = self._prepare_one(pid, prob)
            except Exception as exc:                 # noqa: BLE001
                ok = False
                core.log(f'[AI 作答] 预生成异常 {pid}: {exc}')
            finally:
                with self.lock:
                    if getattr(self, '_q_preparing_pid', '') == pid:
                        self._q_preparing_pid = ''
                    self._q_prepare_set.discard(pid)
            with self.lock:
                if ok:
                    self._prepare_fail.pop(pid, None)          # 成功清零
                else:
                    f = self._prepare_fail.setdefault(pid, {'count': 0, 'next_at': 0.0})
                    f['count'] = int(f.get('count') or 0) + 1
                    if f['count'] >= AI_PREPARE_FAIL_MAX:
                        f['next_at'] = self._clock() + AI_PREPARE_COOLDOWN_SEC
                        core.log(f'[AI 作答] {pid} 连续失败 {f["count"]} 次，'
                                 f'冷却 {int(AI_PREPARE_COOLDOWN_SEC/60)} 分钟')

    def _prepare_from_presentation(self, ykt_state, lesson_id: str) -> None:
        lid = str(lesson_id or '')
        with self.lock:
            if lid in self._pres_busy:
                return
            self._pres_busy.add(lid)
        try:
            items = ykt_state.ykt.lesson_info(lid)
            # 先把整份课件的原图 URL 与相邻页上下文索引下来，后续自动作答直接复用
            self._index_presentation_media(items)
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                # 只给「老师当前页及之后」的题预生成答案：前面讲过的页不再浪费
                # AI 调用（今天从第 30 多页开始上课，前 30 页的预埋题就没意义）。
                _ci = item.get('currentIndex')
                # 别用 `or -1`：currentIndex == 0 是合法的「第 1 页」，
                # 会被 falsy 判成 -1。显式判 None。
                cur = int(_ci) if isinstance(_ci, (int, float)) else -1
                slides = item.get('slides') or []
                deck_title = str(item.get('title') or '').strip()
                for pos, slide in enumerate(slides):
                    prob = slide.get('problem') if isinstance(slide, dict) else None
                    if not isinstance(prob, dict):
                        continue
                    idx = int(slide.get('index') or 0)
                    if cur >= 0 and idx < cur - 1:
                        continue
                    img_url = str(slide.get('url') or prob.get('cover') or '').strip()
                    ctx = self._build_slide_context(slides, pos, deck_title=deck_title)
                    self._schedule_prepare(str(prob.get('problemId') or ''), prob,
                                           image_url=img_url, context=ctx)
        except Exception as exc:                     # noqa: BLE001
            core.log(f'[AI 作答] 拉课件失败 {lid}: {exc}')
        finally:
            with self.lock:
                self._pres_busy.discard(lid)

    def _answer_from_cache(self, pid: str, q: dict) -> str:
        h = self._body_hash(q)
        with self.lock:
            cached = self._q_answers.get(pid)
        if cached and cached.get('hash') == h:
            return str(cached.get('answer') or '')
        # 共享缓存里可能已经有前端手动解析过的答案，直接复用并回填
        try:
            shared = aicache.get(pid, h)
        except Exception:                            # noqa: BLE001
            shared = None
        if shared and shared.get('suggested'):
            answer = self._answer_key(int(q.get('problemType') or q.get('type') or 1),
                                      str(shared.get('suggested') or ''),
                                      q.get('options') or [])
            if answer:
                with self.lock:
                    self._q_answers[pid] = {'answer': answer,
                                            'hash': h,
                                            'at': self._clock(),
                                            'est': float(shared.get('estMinutes') or 0),
                                            'confidence': str(shared.get('confidence') or '').strip().lower()}
                return answer
        return ''

    def _jitter(self, base: float) -> float:
        factor = self._rng(0.85, 1.15)
        return max(10.0, base * factor)

    def _im_status(self) -> tuple[bool, dict]:
        """统一读取后端 IM 状态快照；未挂载状态函数时按在线处理。"""
        if self._im_status_fn is None:
            return True, {}
        try:
            st = self._im_status_fn() or {}
            return bool(st.get('connected')), st if isinstance(st, dict) else {}
        except Exception:                                # noqa: BLE001
            return False, {}

    def _im_connected(self) -> bool:
        ok, _st = self._im_status()
        return ok

    def wake_ykt_questions(self) -> None:
        """立刻唤醒 _poll_loop 去拉课件与随堂题。

        HTTP 线程（手动标记已签）和轮询线程都可能调，所以除了改时间戳
        还要 set 事件，否则最多要睡满 120 秒才醒。
        """
        with self.lock:
            self._next_q_poll = 0.0
        try:
            self._wake.set()
        except Exception:                            # noqa: BLE001
            pass

    def unmark_ykt(self, lesson_id: str) -> None:
        """取消「已签到」标记：把跟踪状态复位，允许重新探测。"""
        lid = str(lesson_id or '').strip()
        if not lid:
            return
        with self.lock:
            tr = self._ykt_track.setdefault(lid, {
                'done': False, 'attempts': 0, 'next_try': 0.0,
                'notified_need': False, 'updated_at': self._clock(),
            })
            tr['done'] = False
            tr['awaiting_scan'] = False
            tr['verify_blocked'] = False
            tr['next_try'] = 0.0
            tr['probe_since'] = 0.0
            tr['probed_once'] = False
            tr['scan_tries'] = 0
            tr['notified_need'] = False
            tr['updated_at'] = self._clock()

    @staticmethod
    def _probe_interval_for(elapsed: float) -> float:
        """官方 App 扫码探测三档智能退避：前 3 分钟 15s → 3~15 分钟 45s → 超过 15 分钟 120s。"""
        if elapsed < 180.0:
            return 15.0
        if elapsed < 900.0:
            return 45.0
        return 120.0

    def mark_ykt_awaiting_scan(self, lesson_id: str,
                               verify_blocked: bool = False) -> None:
        """手动点击签到命中 need_scan / 51203 时，同步进入 awaiting_scan 轻探态。"""
        lid = str(lesson_id or '').strip()
        if not lid:
            return
        now = self._clock()
        with self.lock:
            tr = self._ykt_track.setdefault(lid, {
                'done': False, 'attempts': 0, 'next_try': 0.0,
                'notified_need': False, 'updated_at': now,
            })
            if tr.get('done'):
                return
            tr['awaiting_scan'] = True
            tr['probe_since'] = tr.get('probe_since') or now
            if verify_blocked:
                tr['verify_blocked'] = True
            tr['next_try'] = now + 15.0
            tr['probed_once'] = True
            tr['updated_at'] = now
            self._next_ykt_poll = min(self._next_ykt_poll or (now + 15.0), now + 15.0)
        try:
            self._wake.set()
        except Exception:                            # noqa: BLE001
            pass

    def reset_ykt_probe(self, lesson_id: str) -> None:
        """用户手动点「我已扫码/重新探测」时，把该课探测节奏重置回 15s 快速档并立即唤醒。"""
        lid = str(lesson_id or '').strip()
        if not lid:
            return
        now = self._clock()
        with self.lock:
            tr = self._ykt_track.get(lid)
            if tr is not None and not tr.get('done'):
                tr['awaiting_scan'] = True
                tr['probe_since'] = now
                tr['next_try'] = now + 15.0
                self._next_ykt_poll = min(self._next_ykt_poll or (now + 15.0), now + 15.0)
        try:
            self._wake.set()
        except Exception:                            # noqa: BLE001
            pass

    def _probe_payload(self) -> dict:
        """给前端的探测状态快照。

        awaiting: 正在等官方 App 扫码的 lessonId 列表
        blocked:  命中 51203（服务端要求最新版客户端）而停掉截帧的 lessonId
        interval: 当前探测节奏（秒），3 分钟内 15s，3~15 分钟 45s，15 分钟后 120s
        """
        awaiting: list[str] = []
        blocked: list[str] = []
        now = self._clock()
        with self.lock:
            for lid, tr in self._ykt_track.items():
                if tr.get('done') or not tr.get('awaiting_scan'):
                    continue
                awaiting.append(lid)
                if tr.get('verify_blocked'):
                    blocked.append(lid)
                _ = now
        waiting = bool(awaiting)
        # 节奏按「最早那节课的 probe_since」算，前端只需一句提示文案
        interval = 0
        if waiting:
            since = 0.0
            with self.lock:
                for lid in awaiting:
                    tr = self._ykt_track.get(lid) or {}
                    s0 = float(tr.get('probe_since') or 0.0)
                    if s0 and (not since or s0 < since):
                        since = s0
            elapsed = (now - since) if since else 0.0
            interval = int(self._probe_interval_for(elapsed))
        return {'awaiting': awaiting, 'blocked': blocked,
                'waiting': waiting, 'interval': interval}

    def _next_ykt_probe(self, now: float) -> float | None:
        """离最近一次「等待官方 App 扫码」探测还有多久（秒）。没有就返回 None。

        没有这个钳制，_next_ykt_poll 在课间是 120 秒，而动态码窗口只有 10~30 秒，
        手机扫完了这边还要傻等两分钟。
        """
        best = None
        with self.lock:
            for tr in self._ykt_track.values():
                if tr.get('done') or not tr.get('awaiting_scan'):
                    continue
                nt = float(tr.get('next_try') or 0.0)
                if nt <= 0:
                    continue
                rem = max(1.0, nt - now)
                best = rem if best is None else min(best, rem)
        return best

    def _effective_cx_interval(self, cfg: dict | None = None) -> float:
        """学习通轮询间隔。签到走 IM 实时推送，轮询只做兜底。"""
        base = float(self._poll_interval(cfg))
        # 刚解封：先低频冷静一段时间，别一放出来就全量扫
        if self._last_unblock_at and \
                (self._clock() - self._last_unblock_at) < CX_UNBLOCK_QUIET_SEC:
            return max(base, CX_UNBLOCK_QUIET_INTERVAL)
        if self._im_connected():
            # IM 在线：至少 10 分钟一轮
            return max(base, CX_POLL_IM_ONLINE_SEC)
        # IM 掉线：最多 3 分钟一轮（先重连，别靠疯扫兜底）
        return max(min(base, CX_POLL_IM_OFFLINE_SEC), MIN_POLL_INTERVAL)

    def _prune_tracks(self, now: float | None = None,
                      ttl: float = TRACK_TTL_SEC) -> int:
        """清理超过 ttl 秒未更新的旧活动跟踪记录，防止长驻进程内存缓慢增长。"""
        ts = self._clock() if now is None else now
        cutoff = ts - ttl
        removed = 0
        with self.lock:
            for table in (self._cx_track, self._ykt_track):
                stale = [
                    k for k, v in table.items()
                    if float(v.get('updated_at') or v.get('next_try') or 0) < cutoff
                ]
                for k in stale:
                    table.pop(k, None)
                    removed += 1
        return removed

    def _course_rule(self, item: dict, cfg: dict | None = None) -> dict:
        cid = str(item.get('courseId') or '').strip()
        c = cfg if cfg is not None else self._cfg()
        rules = ((c.get('autoSign') or {}).get('courseRules')) or {}
        if cid:
            rule = rules.get(cid)
            if isinstance(rule, dict):
                return rule
        # 跨平台课程名兜底：教务课表(jw:xxx)或另一平台设定的策略按归一化课名同步生效
        nm = str(item.get('courseName') or item.get('name') or '').strip()
        if nm and isinstance(rules, dict):
            for rk, rv in rules.items():
                if not isinstance(rv, dict):
                    continue
                rname = str(rv.get('courseName') or '').strip()
                if not rname and str(rk).startswith('jw:'):
                    rname = str(rk)[3:]
                if rname and jwschedule.course_names_match(nm, rname):
                    return rv
        return {}

    def _has_jw_cache(self) -> bool:
        if self._get_jw is None:
            return False
        try:
            data = self._get_jw()
        except Exception:                                  # noqa: BLE001
            return False
        if not isinstance(data, dict):
            return False
        return bool((data.get('courses') or []) or (data.get('exams') or []))
