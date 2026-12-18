"""test_preliveqr.py —— 课前 1 分钟预盯流截码单测。

覆盖：
  1. jwschedule.prelive_qr_context 精确到秒的窗口与 key 格式；
  2. LiveQrWatcher max_no_stream_retries 语义（退避次数，总尝试 = +1）；
  3. 二维码平台纯离线分类；
  4. 正式任务接管：只取消同课 pre:* 任务并标 handoff，watch 失败不标；
  5. 跨日清理 _prelive_done / _prelive_last_ykt_qr；
  6. 零拉流门控（校外 / 开关关闭 / 平台不可用 / 正常启动）；
  7. 学习通预盯流签上（_last_signs 命中 / 单课重扫命中）；
  8. 雨课堂预盯流缓存与 poll_ykt_once 消费秒签；
  9. 严格按目标课定位直播流（_resolve_ppt_for_course strict / _iter_live_qr_codes）；
 10. _prelive_on_done 健壮性（落事件不被 store 异常吞掉 / blocked 去重与探测态）。
"""
from __future__ import annotations

import datetime
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'
WEB = ROOT / 'web'
for p in (str(SRC), str(WEB)):
    if p not in sys.path:
        sys.path.insert(0, p)

import autosign  # noqa: E402
import jwschedule  # noqa: E402
import liveqr  # noqa: E402
import yktqr  # noqa: E402


def _local_ts(y: int, mo: int, d: int, h: int, mi: int, s: int = 0) -> float:
    """按本地时区构造时间戳（时区无关，禁止写死 CST）。"""
    return time.mktime((y, mo, d, h, mi, s, 0, 0, -1))


def _jw_data() -> dict:
    # 2026-12-17 为第 15 教学周周四（week1Monday=2026-09-07 周一）
    return {
        'week1Monday': '2026-09-07',
        'courses': [{
            'name': '高等数学',
            'room': 'A101',
            'weekday': 4,
            'weeks': [15],
            'startTime': '08:00',
            'endTime': '09:40',
            'startUnit': 1,
            'endUnit': 2,
        }],
    }


class _FakeWatcher:
    """记录 watch/cancel 调用并维护 tasks 快照的 watcher 替身。"""

    def __init__(self, tasks=None, watch_result=True):
        self.tasks = dict(tasks or {})
        self.watch_calls: list[dict] = []
        self.cancelled: list[str] = []
        self.watch_result = watch_result

    def snapshot(self):
        return {
            'activeCount': len(self.tasks),
            'tasks': dict(self.tasks),
            'list': list(self.tasks.values()),
        }

    def is_watching(self, key: str) -> bool:
        return key in self.tasks

    def cancel(self, key: str) -> bool:
        self.cancelled.append(key)
        if key in self.tasks:
            self.tasks.pop(key, None)
            return True
        return False

    def watch(self, **kw):
        self.watch_calls.append(kw)
        if self.watch_result:
            self.tasks[kw['key']] = {
                'key': kw['key'], 'course': kw['course_name'], 'label': kw['label'],
            }
            return True
        return False


def _make_engine(**kw):
    settings = kw.pop('settings', None) or {
        'cx': {'autoSign': True, 'autoLiveQr': True},
        'ykt': {'autoSign': True, 'qrAutoSign': True, 'signMode': 'both'},
        'autoSign': {'pollIntervalSec': 180, 'preLiveQrWatch': True},
    }
    eng = autosign.AutoSignEngine(
        get_settings=lambda: settings,
        get_cx=kw.pop('get_cx', lambda: _FakeCx()),
        get_ykt=kw.pop('get_ykt', lambda: _FakeYktState()),
        **kw,
    )
    eng._persist_event = lambda ev: None
    return eng


class _FakeCxSigner:
    def __init__(self, last_signs=None, rescan_items=None, sign_result=None, courses=None,
                 live_ids=None, attend=None, live_error=False):
        self._last_signs = list(last_signs or [])
        self.rescan_items = list(rescan_items or [])
        self.courses = list(courses or [{'courseId': 'c1', 'classId': 'cl1', 'cpi': 'p1', 'name': '高等数学'}])
        self.sign_calls: list[tuple] = []
        self.rescan_calls: list[dict] = []
        self.sign_result = dict(sign_result or {'ok': True, 'status': 'signed', 'detail': '签到成功', 'needs': []})
        # 课间活性确认替身：live_ids=None 时按 rescan_items 推导在播集合；
        # live_error=True 模拟接口异常（live_active_ids 返回 None）
        self.live_ids = None if live_ids is None else set(live_ids)
        self.attend = dict(attend or {})
        self.live_error = bool(live_error)
        self.live_calls: list[tuple] = []
        self.attend_calls: list[str] = []
        bpath = str(Path(tempfile.gettempdir()) / 'hfutone-prelive-test-block-none.json')
        outer = self

        class _Api:
            block_path = bpath

            def courses(self, include_rest=False):
                return []

            def live_active_ids(self, course_id, class_id):
                outer.live_calls.append((course_id, class_id))
                if outer.live_error:
                    return None
                if outer.live_ids is not None:
                    return set(outer.live_ids)
                return {str(it.get('activeId') or '') for it in outer.rescan_items
                        if isinstance(it, dict)
                        and not it.get('signed') and not it.get('ended')}

            def attend_info(self, active_id):
                outer.attend_calls.append(str(active_id))
                return dict(outer.attend)

        self.api = _Api()

    def parse_qr(self, url: str):
        return {'activeId': '555', 'enc': 'e1', 'code': '1'}, ''

    def sign(self, item, **kw):
        self.sign_calls.append((item.get('activeId'), kw.get('enc'), kw.get('code')))
        return dict(self.sign_result)

    def cached_courses(self):
        return list(self.courses)

    def rescan_course(self, course):
        self.rescan_calls.append(dict(course))
        return list(self.rescan_items)


class _FakeCx:
    def __init__(self, signer=None):
        self.logged_in = True
        self.signer = signer or _FakeCxSigner()


class _FakeYktStore:
    def __init__(self, checked=None, raise_err=False):
        self.checked = dict(checked or {})
        self.raise_err = raise_err

    def load_checked(self):
        if self.raise_err:
            raise RuntimeError('store boom')
        return dict(self.checked)


class _FakeYktApi:
    def __init__(self, sign_result=None, raise_err=False):
        self.calls: list[dict] = []
        self.sign_result = dict(sign_result or {'ok': True, 'status': 'checked', 'detail': '签到成功'})
        self.store = _FakeYktStore(raise_err=raise_err)

    def signin_full(self, lid, cid, name, **kw):
        self.calls.append({'lid': lid, 'cid': cid, 'name': name, **kw})
        return dict(self.sign_result)


class _FakeYktState:
    def __init__(self, lessons=None, api=None, last_refresh_at=None):
        self.logged_in = True
        self.busy = False
        self.loaded = True
        self.lock = threading.RLock()
        self.lessons = list(lessons or [])
        self.ykt = api or _FakeYktApi()
        self.last_refresh_at = time.time() if last_refresh_at is None else last_refresh_at
        self.refresh_calls = 0

    def refresh(self, force=False):
        self.refresh_calls += 1
        return {'ok': True, 'lessons': list(self.lessons)}


class PreliveContextTest(unittest.TestCase):
    def test_window_boundaries_and_key(self):
        jw = _jw_data()
        # 07:58:59 未进窗，1 秒后唤醒
        ctx = jwschedule.prelive_qr_context(jw, __import__('datetime').datetime(2026, 12, 17, 7, 58, 59))
        self.assertEqual(ctx['active'], [])
        self.assertAlmostEqual(ctx['nextWakeSec'], 1.0, places=3)
        # 07:59:00 进窗，key 以 pre: 开头，remSec 到 08:03:00
        ctx = jwschedule.prelive_qr_context(jw, __import__('datetime').datetime(2026, 12, 17, 7, 59, 0))
        self.assertEqual(len(ctx['active']), 1)
        slot = ctx['active'][0]
        self.assertEqual(slot['key'], 'pre:2026-12-17:高等数学:08:00')
        self.assertEqual(slot['name'], '高等数学')
        self.assertAlmostEqual(slot['remSec'], 240.0, places=3)
        # 08:03:00 仍在窗内（remSec 下限 5s）；08:03:01 出窗
        ctx = jwschedule.prelive_qr_context(jw, __import__('datetime').datetime(2026, 12, 17, 8, 3, 0))
        self.assertEqual(len(ctx['active']), 1)
        self.assertAlmostEqual(ctx['active'][0]['remSec'], 5.0, places=3)
        ctx = jwschedule.prelive_qr_context(jw, __import__('datetime').datetime(2026, 12, 17, 8, 3, 1))
        self.assertEqual(ctx['active'], [])
        self.assertIsNone(ctx['nextWakeSec'])

    def test_break_window_and_key(self):
        jw = _jw_data()
        # 08:44:29 未进课间窗，1 秒后唤醒（08:45 - 30s = 08:44:30）
        ctx = jwschedule.break_qr_context(jw, datetime.datetime(2026, 12, 17, 8, 44, 29))
        self.assertEqual(ctx['active'], [])
        self.assertAlmostEqual(ctx['nextWakeSec'], 1.0, places=3)
        # 08:45:00 进窗：key 带 :brk1 后缀，窗口至 08:56:00
        ctx = jwschedule.break_qr_context(jw, datetime.datetime(2026, 12, 17, 8, 45, 0))
        self.assertEqual(len(ctx['active']), 1)
        slot = ctx['active'][0]
        self.assertEqual(slot['key'], 'pre:2026-12-17:高等数学:08:00:brk1')
        self.assertEqual(slot['name'], '高等数学')
        self.assertEqual(slot['breakStart'], '08:45')
        self.assertEqual(slot['breakEnd'], '08:55')
        self.assertTrue(slot['brk'])
        self.assertAlmostEqual(slot['remSec'], 660.0, places=3)
        # 08:56:00 仍在窗内；08:56:01 出窗
        ctx = jwschedule.break_qr_context(jw, datetime.datetime(2026, 12, 17, 8, 56, 0))
        self.assertEqual(len(ctx['active']), 1)
        ctx = jwschedule.break_qr_context(jw, datetime.datetime(2026, 12, 17, 8, 56, 1))
        self.assertEqual(ctx['active'], [])
        # 单节课（非连堂）没有课间补盯窗口
        jw_single = {
            'week1Monday': '2026-09-07',
            'courses': [{
                'name': '大学物理', 'room': 'B101', 'weekday': 4, 'weeks': [15],
                'startTime': '08:00', 'endTime': '08:45', 'startUnit': 1, 'endUnit': 1,
            }],
        }
        ctx = jwschedule.break_qr_context(jw_single, datetime.datetime(2026, 12, 17, 8, 45, 0))
        self.assertEqual(ctx['active'], [])


class WatcherRetryTest(unittest.TestCase):
    def test_max_no_stream_retries_semantics(self):
        def _run(retries):
            calls = [0]
            done_ev = threading.Event()
            outcomes: list[dict] = []

            def source(course, hosts, label, stop_ev, on_frame):
                calls[0] += 1
                yield {'fatal': True, 'no_stream': True, 'note': '无流'}

            watcher = liveqr.LiveQrWatcher(source, restart_delay=0.01)
            watcher.NO_STREAM_BACKOFF = (0.02, 0.02)
            kw = {} if retries is None else {'max_no_stream_retries': retries}
            watcher.watch(
                key='pre:2026-12-17:高等数学:08:00',
                course_name='高等数学',
                hosts=tuple(yktqr.CX_HOSTS) + tuple(yktqr.YKT_HOSTS),
                label='预盯流',
                max_duration=10.0,
                sign_fn=lambda u: {'done': False},
                on_done=lambda out: (outcomes.append(out), done_ev.set()),
                soft_notify_after=0.0,
                **kw,
            )
            self.assertTrue(done_ev.wait(timeout=3.0))
            return calls[0], outcomes[0]

        # 不传：len(NO_STREAM_BACKOFF)=2 → 首探 + 2 次退避 = 3 次（与现有语义一致）
        calls, out = _run(None)
        self.assertEqual(calls, 3)
        self.assertEqual(out['status'], 'not_seen')
        # 传 5：首探 + 5 次退避 = 6 次
        calls, out = _run(5)
        self.assertEqual(calls, 6)
        self.assertEqual(out['status'], 'not_seen')


class PlatformClassifyTest(unittest.TestCase):
    def test_classify_pure_string(self):
        cls = autosign.AutoSignEngine._classify_qr_platform
        self.assertEqual(cls('https://mobilelearn.chaoxing.com/widget/sign/e?id=1&c=2&enc=3'), 'cx')
        self.assertEqual(cls('https://www.yuketang.cn/v2/api/web/x'), 'ykt')
        self.assertEqual(cls('https://changjiang.yuketang.cn/api/v3/lesson/x'), 'ykt')
        self.assertEqual(cls('https://example.com/x'), '')


class HandoffTest(unittest.TestCase):
    def test_handoff_cancels_only_pre_and_marks_done(self):
        pre_key = 'pre:2026-12-17:高等数学:08:00'
        watcher = _FakeWatcher(tasks={
            pre_key: {'key': pre_key, 'course': '高等数学'},
            'cx:9': {'key': 'cx:9', 'course': '高等数学'},
        })
        eng = _make_engine(live_qr_watcher=watcher)
        released = eng._handoff_prelive_for_course('高等数学')
        self.assertEqual(released, [pre_key])
        self.assertEqual(eng._prelive_done.get(pre_key), 'handoff')
        self.assertIn('cx:9', watcher.tasks)
        self.assertEqual(watcher.cancelled, [pre_key])

    def test_start_cx_watch_marks_handoff_only_on_success(self):
        pre_key = 'pre:2026-12-17:高等数学:08:00'
        item = {'courseName': '高等数学', 'name': '二维码签到', 'courseId': 'c1', 'endTime': 0}

        ok_watcher = _FakeWatcher(tasks={pre_key: {'key': pre_key, 'course': '高等数学'}}, watch_result=True)
        eng = _make_engine(live_qr_watcher=ok_watcher)
        ok = eng._start_cx_live_qr_watch(
            item, aid='9', label='高等数学 · 二维码签到',
            trigger='IM推送', allow_notify_need=True, now=100.0,
        )
        self.assertTrue(ok)
        self.assertEqual(eng._prelive_done.get(pre_key), 'handoff')

        fail_watcher = _FakeWatcher(tasks={pre_key: {'key': pre_key, 'course': '高等数学'}}, watch_result=False)
        eng2 = _make_engine(live_qr_watcher=fail_watcher)
        ok2 = eng2._start_cx_live_qr_watch(
            item, aid='9', label='高等数学 · 二维码签到',
            trigger='IM推送', allow_notify_need=True, now=100.0,
        )
        self.assertFalse(ok2)
        self.assertNotIn(pre_key, eng2._prelive_done)


class CrossDayCleanupTest(unittest.TestCase):
    def test_cross_day_clears_state(self):
        eng = _make_engine()
        eng._prelive_day = '2026-12-16'
        eng._prelive_done = {'pre:2026-12-16:高等数学:08:00': 'signed'}
        eng._prelive_last_ykt_qr = {'x': ('u', 1.0)}
        now = _local_ts(2026, 12, 17, 7, 0, 0)
        eng._tick_prelive_qr(now, {'autoSign': {'preLiveQrWatch': True}}, False, False)
        self.assertEqual(eng._prelive_day, '2026-12-17')
        self.assertEqual(eng._prelive_done, {})
        self.assertEqual(eng._prelive_last_ykt_qr, {})


class GateTest(unittest.TestCase):
    def test_off_campus_switch_off_and_no_platform_skip_watch(self):
        now = _local_ts(2026, 12, 17, 7, 59, 0)
        cfg = {'autoSign': {'preLiveQrWatch': True}}

        # 校外：不启动
        w1 = _FakeWatcher()
        eng1 = _make_engine(
            live_qr_watcher=w1, get_jw=_jw_data,
            campus_reachable=lambda: False,
        )
        eng1._tick_prelive_qr(now, cfg, True, True)
        self.assertEqual(w1.watch_calls, [])

        # 总闸关闭：不启动
        w2 = _FakeWatcher()
        eng2 = _make_engine(live_qr_watcher=w2, get_jw=_jw_data, campus_reachable=lambda: True)
        eng2._tick_prelive_qr(now, {'autoSign': {'preLiveQrWatch': False}}, True, True)
        self.assertEqual(w2.watch_calls, [])

        # 两平台 autoSign 均关闭：不启动
        w3 = _FakeWatcher()
        eng3 = _make_engine(live_qr_watcher=w3, get_jw=_jw_data, campus_reachable=lambda: True)
        eng3._tick_prelive_qr(now, {'autoSign': {'preLiveQrWatch': True}}, False, False)
        self.assertEqual(w3.watch_calls, [])

    def test_no_active_window_does_not_probe_campus(self):
        # 07:00 离 08:00 课还远：不探校园网、不启动任务，只返回准点唤醒秒数
        now = _local_ts(2026, 12, 17, 7, 0, 0)
        cfg = {'autoSign': {'preLiveQrWatch': True, 'preLiveQrLeadSec': 60, 'preLiveQrHoldSec': 180}}
        campus_calls = [0]

        def _campus():
            campus_calls[0] += 1
            return True

        w = _FakeWatcher()
        eng = _make_engine(live_qr_watcher=w, get_jw=_jw_data, campus_reachable=_campus)
        wake = eng._tick_prelive_qr(now, cfg, True, True)
        self.assertEqual(campus_calls[0], 0)
        self.assertEqual(w.watch_calls, [])
        self.assertAlmostEqual(wake, 3540.0, places=3)   # 07:59:00 - 07:00:00

    def test_active_window_starts_prelive_watch(self):
        now = _local_ts(2026, 12, 17, 7, 59, 0)
        cfg = {'autoSign': {'preLiveQrWatch': True, 'preLiveQrLeadSec': 60, 'preLiveQrHoldSec': 180}}
        w = _FakeWatcher()
        eng = _make_engine(
            live_qr_watcher=w, get_jw=_jw_data, campus_reachable=lambda: True,
        )
        eng._tick_prelive_qr(now, cfg, True, True)
        self.assertEqual(len(w.watch_calls), 1)
        call = w.watch_calls[0]
        self.assertEqual(call['key'], 'pre:2026-12-17:高等数学:08:00')
        self.assertEqual(call['hosts'], tuple(yktqr.CX_HOSTS) + tuple(yktqr.YKT_HOSTS))
        self.assertEqual(call['max_no_stream_retries'], 10)
        self.assertEqual(call['soft_notify_after'], 0.0)
        self.assertIsNone(call['on_still_watching'])
        self.assertAlmostEqual(call['max_duration'], 240.0, places=3)
        # 同一拍再调一次：已在 watching 不重复启动
        eng._tick_prelive_qr(now, cfg, True, True)
        self.assertEqual(len(w.watch_calls), 1)


class CxPreliveSignTest(unittest.TestCase):
    def test_last_signs_hit(self):
        item = {'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学',
                'name': '二维码签到', 'signinStatus': 0}
        signer = _FakeCxSigner(last_signs=[item])
        eng = _make_engine(get_cx=lambda: _FakeCx(signer))
        out = eng._prelive_cx_sign('高等数学', 'https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1')
        self.assertTrue(out['done'])
        self.assertTrue(out['signed'])
        self.assertEqual(out['raw']['_prelive_platform'], 'cx')
        self.assertEqual(out['raw']['_aid'], '555')
        self.assertEqual(out['raw']['_course_id'], 'c1')
        self.assertEqual(signer.sign_calls, [('555', 'e1', '1')])
        self.assertEqual(signer.rescan_calls, [])

    def test_rescan_course_fallback(self):
        item = {'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学',
                'name': '二维码签到', 'signinStatus': 0}
        signer = _FakeCxSigner(last_signs=[], rescan_items=[item])
        eng = _make_engine(get_cx=lambda: _FakeCx(signer))
        out = eng._prelive_cx_sign('高等数学', 'https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1')
        self.assertTrue(out['done'])
        self.assertTrue(out['signed'])
        self.assertEqual(len(signer.rescan_calls), 1)
        self.assertEqual(signer.rescan_calls[0]['name'], '高等数学')
        self.assertEqual(signer.sign_calls, [('555', 'e1', '1')])

    def test_missing_active_id_gives_up_without_signing(self):
        signer = _FakeCxSigner(last_signs=[{'activeId': '999'}])
        signer.parse_qr = lambda url: ({'activeId': '', 'enc': 'e1', 'code': '1'}, '')
        eng = _make_engine(get_cx=lambda: _FakeCx(signer))
        out = eng._prelive_cx_sign('高等数学', 'https://mobilelearn.chaoxing.com/widget/sign/e?enc=e1')
        self.assertFalse(out['done'])
        self.assertEqual(signer.sign_calls, [])


class YktPreliveTest(unittest.TestCase):
    def test_no_lesson_caches_qr_and_cools_down_without_wake(self):
        state = _FakeYktState(lessons=[], last_refresh_at=time.time())
        eng = _make_engine(get_ykt=lambda: state)
        eng._next_ykt_poll = 42.0
        eng._wake.clear()
        url = 'https://changjiang.yuketang.cn/v2/api/web/checkin/qr?k=1'
        out = eng._prelive_ykt_sign('高等数学', url)
        self.assertFalse(out['done'])
        self.assertEqual(state.refresh_calls, 1)
        self.assertEqual(eng._prelive_last_ykt_qr.get('高等数学', ('', 0))[0], url)
        # 不再清零 _next_ykt_poll、不再 _wake.set()
        self.assertEqual(eng._next_ykt_poll, 42.0)
        self.assertFalse(eng._wake.is_set())

    def test_single_unsigned_lesson_fallback_when_name_unmatched(self):
        lesson = {'lessonId': 'L9', 'classroomId': 'C9', 'name': '线性代数', 'signinStatus': 0}
        api = _FakeYktApi(sign_result={'ok': True, 'status': 'checked', 'detail': '已签'})
        state = _FakeYktState(lessons=[lesson], api=api, last_refresh_at=time.time())
        eng = _make_engine(get_ykt=lambda: state)
        out = eng._prelive_ykt_sign('高等数学', 'https://changjiang.yuketang.cn/v2/qr')
        self.assertTrue(out['done'])
        self.assertTrue(out['signed'])
        self.assertEqual(state.refresh_calls, 0)
        self.assertEqual(len(api.calls), 1)
        self.assertEqual(api.calls[0]['lid'], 'L9')

    def test_cached_lesson_used_without_refresh_and_signed(self):
        lesson = {'lessonId': 'L1', 'classroomId': 'C1', 'name': '高等数学', 'signinStatus': 0}
        api = _FakeYktApi(sign_result={'ok': True, 'status': 'checked', 'detail': '已签'})
        state = _FakeYktState(lessons=[lesson], api=api, last_refresh_at=time.time())
        eng = _make_engine(get_ykt=lambda: state)
        url = 'https://changjiang.yuketang.cn/v2/api/web/checkin/qr?k=1'
        out = eng._prelive_ykt_sign('高等数学', url)
        self.assertTrue(out['done'])
        self.assertTrue(out['signed'])
        self.assertEqual(out['raw']['_prelive_platform'], 'ykt')
        self.assertEqual(out['raw']['_lid'], 'L1')
        self.assertEqual(state.refresh_calls, 0)
        self.assertEqual(len(api.calls), 1)
        call = api.calls[0]
        self.assertEqual(call['qr_url'], url)
        self.assertEqual(call['sign_mode'], 'scan')
        self.assertFalse(call['allow_lid_fetch'])

    def test_already_signed_lesson_returns_already_and_clears_cache(self):
        lesson = {'lessonId': 'L1', 'classroomId': 'C1', 'name': '高等数学', 'signinStatus': 1}
        api = _FakeYktApi()
        state = _FakeYktState(lessons=[lesson], api=api, last_refresh_at=time.time())
        eng = _make_engine(get_ykt=lambda: state)
        eng._prelive_last_ykt_qr['高等数学'] = ('old', 1.0)
        out = eng._prelive_ykt_sign('高等数学', 'https://changjiang.yuketang.cn/v2/qr')
        self.assertTrue(out['done'])
        self.assertFalse(out['signed'])
        self.assertEqual(out['status'], 'already')
        self.assertEqual(api.calls, [])
        self.assertNotIn('高等数学', eng._prelive_last_ykt_qr)

    def test_exact_name_preferred_over_fuzzy_match(self):
        lessons = [
            {'lessonId': 'LB', 'classroomId': 'C2', 'name': '高等数学B', 'signinStatus': 0},
            {'lessonId': 'LA', 'classroomId': 'C1', 'name': '高等数学', 'signinStatus': 0},
        ]
        api = _FakeYktApi(sign_result={'ok': True, 'status': 'checked', 'detail': '已签'})
        state = _FakeYktState(lessons=lessons, api=api, last_refresh_at=time.time())
        eng = _make_engine(get_ykt=lambda: state)
        out = eng._prelive_ykt_sign('高等数学', 'https://changjiang.yuketang.cn/v2/qr')
        self.assertTrue(out['done'])
        self.assertEqual(len(api.calls), 1)
        self.assertEqual(api.calls[0]['lid'], 'LA')

    def test_poll_ykt_once_consumes_cached_qr_and_hands_off(self):
        lesson = {'lessonId': 'L2', 'classroomId': 'C2', 'name': '高等数学A', 'signinStatus': 0}
        api = _FakeYktApi(sign_result={'ok': True, 'status': 'checked', 'detail': '已签'})
        state = _FakeYktState(lessons=[lesson], api=api, last_refresh_at=time.time())
        pre_key = 'pre:2026-12-17:高等数学:08:00'
        watcher = _FakeWatcher(tasks={pre_key: {'key': pre_key, 'course': '高等数学A'}})
        eng = _make_engine(get_ykt=lambda: state, live_qr_watcher=watcher)
        url = 'https://changjiang.yuketang.cn/v2/api/web/checkin/qr?k=2'
        # 缓存键与 lesson 名不完全一致，需经 course_names_match 模糊命中
        eng._prelive_last_ykt_qr['高等数学'] = (url, time.time())
        eng.poll_ykt_once(trigger='雨课堂轮询')
        self.assertEqual(len(api.calls), 1)
        call = api.calls[0]
        self.assertEqual(call['qr_url'], url)
        self.assertEqual(call['sign_mode'], 'scan')
        self.assertFalse(call['allow_lid_fetch'])
        self.assertEqual(eng._prelive_done.get(pre_key), 'signed')
        self.assertNotIn('高等数学', eng._prelive_last_ykt_qr)
        self.assertEqual(api.calls[0]['lid'], 'L2')


class StrictStreamResolveTest(unittest.TestCase):
    def test_resolve_strict_and_iter_prelive(self):
        import server
        orig = {
            '_is_campus_live_reachable': server._is_campus_live_reachable,
            '_is_campus_reachable_for_watch': server._is_campus_reachable_for_watch,
            'read_creds': server.read_creds,
            '_fresh_live_courses': server._fresh_live_courses,
            'get_streams': server.get_streams,
        }
        orig_ensure = server.STATE.ensure_api
        try:
            server._is_campus_live_reachable = lambda *a, **k: True
            server._is_campus_reachable_for_watch = lambda: True
            server.read_creds = lambda: ('u', 'p')
            server.STATE.ensure_api = lambda: object()
            server._fresh_live_courses = lambda api, course_name='', max_age=60.0: [
                {'id': '1', 'name': '大学体育'},
            ]
            server.get_streams = lambda api, lid: [{'name': 'PPT', 'rtmp': 'rtmp://x/ppt', 'hls': ''}]

            # 非 strict：目标课不在播会回退到别的课（既有行为）
            rtmp, hls = server._resolve_ppt_for_course('高等数学')
            self.assertEqual(rtmp, 'rtmp://x/ppt')
            # strict：只认目标课，不返回其它课的流
            self.assertEqual(server._resolve_ppt_for_course('高等数学', strict=True), ('', ''))

            # 预盯流（合并 hosts）走 strict，无目标课流时首项为 no_stream，不拉别的课
            gen = server._iter_live_qr_codes(
                '高等数学',
                tuple(yktqr.CX_HOSTS) + tuple(yktqr.YKT_HOSTS),
                '预盯流',
                threading.Event(),
                lambda b: None,
            )
            try:
                first = next(gen)
            finally:
                gen.close()
            self.assertTrue(first.get('fatal'))
            self.assertTrue(first.get('no_stream'))
        finally:
            for k, v in orig.items():
                setattr(server, k, v)
            server.STATE.ensure_api = orig_ensure


class OnDoneRobustnessTest(unittest.TestCase):
    def test_store_failure_does_not_swallow_signed_event(self):
        state = _FakeYktState(
            lessons=[{'lessonId': 'L1', 'classroomId': 'C1', 'name': '高等数学', 'signinStatus': 0}],
            api=_FakeYktApi(raise_err=True),
        )
        eng = _make_engine(get_ykt=lambda: state)
        pre_key = 'pre:2026-12-17:高等数学:08:00'
        eng._prelive_on_done(pre_key, '高等数学', {
            'signed': True,
            'status': 'checked',
            'detail': '从 PPT 直播画面动态码签到成功',
            'raw': {'_prelive_platform': 'ykt', '_lid': 'L1', '_ykt_name': '高等数学'},
        })
        signed_evs = [ev for ev in eng._events
                      if ev.get('platform') == 'ykt' and ev.get('status') == 'signed'
                      and ev.get('refId') == 'L1']
        self.assertEqual(len(signed_evs), 1)
        self.assertEqual(signed_evs[0].get('trigger'), '课前预盯流')
        self.assertEqual(eng._prelive_done.get(pre_key), 'signed')

    def test_blocked_sets_awaiting_scan_and_notifies_once(self):
        eng = _make_engine()
        pre_key = 'pre:2026-12-17:线性代数:10:00'
        outcome = {
            'signed': False,
            'status': 'blocked',
            'detail': '服务端要求最新版客户端扫码',
            'raw': {'_prelive_platform': 'ykt', '_lid': 'L2',
                    '_ykt_name': '线性代数', 'needUpgrade': True},
        }
        eng._prelive_on_done(pre_key, '线性代数', outcome)
        tr = eng._ykt_track.get('L2') or {}
        self.assertTrue(tr.get('awaiting_scan'))
        self.assertTrue(tr.get('verify_blocked'))
        need1 = [ev for ev in eng._events
                 if ev.get('platform') == 'ykt' and ev.get('status') == 'need_action'
                 and ev.get('refId') == 'L2']
        self.assertEqual(len(need1), 1)
        # 再调一次不重复通知
        eng._prelive_on_done(pre_key, '线性代数', outcome)
        need2 = [ev for ev in eng._events
                 if ev.get('platform') == 'ykt' and ev.get('status') == 'need_action'
                 and ev.get('refId') == 'L2']
        self.assertEqual(len(need2), 1)
        self.assertEqual(eng._prelive_done.get(pre_key), 'expired')


class PreliveCooldownTest(unittest.TestCase):
    """P2-1 / P2-2：预盯流防抖与风控保护回归。"""

    def _prelive_sign_fn(self, eng, w, now, cfg, cx_on, ykt_on):
        eng._tick_prelive_qr(now, cfg, cx_on, ykt_on)
        self.assertEqual(len(w.watch_calls), 1)
        return w.watch_calls[0]['sign_fn']

    def test_ykt_no_lesson_refresh_cooldown_30s(self):
        now = [_local_ts(2026, 12, 17, 7, 59, 0)]
        state = _FakeYktState(lessons=[], last_refresh_at=time.time())
        w = _FakeWatcher()
        eng = _make_engine(
            get_ykt=lambda: state, live_qr_watcher=w,
            get_jw=_jw_data, campus_reachable=lambda: True,
            clock=lambda: now[0],
        )
        eng._next_ykt_poll = 123.0
        cfg = {'autoSign': {'preLiveQrWatch': True, 'preLiveQrLeadSec': 60, 'preLiveQrHoldSec': 180}}
        sign_fn = self._prelive_sign_fn(eng, w, now[0], cfg, False, True)
        eng._wake.clear()
        # 连续喂 5 张码且 lessons 为空：只允许 1 次 refresh，不重复清零轮询时间/唤醒
        for i in range(5):
            out = sign_fn(f'https://changjiang.yuketang.cn/v2/api/web/checkin/qr?k={i}')
            self.assertFalse(out['done'])
        self.assertEqual(state.refresh_calls, 1)
        self.assertEqual(eng._next_ykt_poll, 123.0)
        self.assertFalse(eng._wake.is_set())
        # 推进 31s 后再喂新码：才允许第 2 次 refresh
        now[0] += 31.0
        out = sign_fn('https://changjiang.yuketang.cn/v2/api/web/checkin/qr?k=5')
        self.assertFalse(out['done'])
        self.assertEqual(state.refresh_calls, 2)
        # 冷却期内的新码不 refresh
        now[0] += 10.0
        out = sign_fn('https://changjiang.yuketang.cn/v2/api/web/checkin/qr?k=6')
        self.assertFalse(out['done'])
        self.assertIn('冷却中', out['detail'])
        self.assertEqual(state.refresh_calls, 2)

    def test_cx_rescan_debounce_60s_and_max_two(self):
        now = [_local_ts(2026, 12, 17, 7, 59, 0)]
        signer = _FakeCxSigner(last_signs=[], rescan_items=[])
        w = _FakeWatcher()
        eng = _make_engine(
            get_cx=lambda: _FakeCx(signer), live_qr_watcher=w,
            get_jw=_jw_data, campus_reachable=lambda: True,
            clock=lambda: now[0],
        )
        cfg = {'autoSign': {'preLiveQrWatch': True, 'preLiveQrLeadSec': 60, 'preLiveQrHoldSec': 180}}
        sign_fn = self._prelive_sign_fn(eng, w, now[0], cfg, True, False)
        # 连续 5 张码：只 rescan 1 次
        for i in range(5):
            out = sign_fn(f'https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1&k={i}')
            self.assertFalse(out['done'])
        self.assertEqual(len(signer.rescan_calls), 1)
        self.assertEqual(signer.rescan_calls[0]['name'], '高等数学')
        # 满 60s 后才允许第 2 次
        now[0] += 61.0
        out = sign_fn('https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1&k=5')
        self.assertFalse(out['done'])
        self.assertEqual(len(signer.rescan_calls), 2)
        # 单窗口上限 2 次：再满 60s 也被上限拦截
        now[0] += 61.0
        out = sign_fn('https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1&k=6')
        self.assertFalse(out['done'])
        self.assertIn('等待 IM', out['detail'])
        self.assertEqual(len(signer.rescan_calls), 2)

    def test_cx_blocked_returns_blocked_without_rescan(self):
        now = [_local_ts(2026, 12, 17, 7, 59, 0)]
        signer = _FakeCxSigner(last_signs=[], rescan_items=[])
        bpath = Path(tempfile.gettempdir()) / f'hfutone-prelive-test-block-{time.time_ns()}.json'
        bpath.write_text(json.dumps({'blockedUntil': time.time() + 600}), 'utf-8')
        signer.api.block_path = str(bpath)
        eng = _make_engine(get_cx=lambda: _FakeCx(signer), clock=lambda: now[0])
        try:
            out = eng._prelive_cx_sign(
                '高等数学', 'https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1')
            self.assertTrue(out['done'])
            self.assertFalse(out['signed'])
            self.assertEqual(out['status'], 'blocked')
            self.assertEqual(out['detail'], '学习通封禁中')
            self.assertEqual(signer.rescan_calls, [])
        finally:
            try:
                bpath.unlink()
            except OSError:
                pass

    def test_ykt_busy_does_not_enter_cooldown(self):
        now = [_local_ts(2026, 12, 17, 7, 59, 0)]
        state = _FakeYktState(lessons=[], last_refresh_at=time.time())
        state.busy = True
        eng = _make_engine(get_ykt=lambda: state, clock=lambda: now[0])
        st: dict = {}
        out = eng._prelive_ykt_sign(
            '高等数学', 'https://changjiang.yuketang.cn/v2/qr?k=1', state=st)
        self.assertFalse(out['done'])
        self.assertEqual(state.refresh_calls, 0)
        self.assertNotIn('last_ykt_miss_at', st)
        # busy 解除后同一窗口内立刻刷新命中，不被误冷却 30s
        state.busy = False
        state.lessons = [{'lessonId': 'L1', 'classroomId': 'C1',
                          'name': '高等数学', 'signinStatus': 0}]
        out = eng._prelive_ykt_sign(
            '高等数学', 'https://changjiang.yuketang.cn/v2/qr?k=2', state=st)
        self.assertTrue(out['done'])
        self.assertEqual(state.ykt.calls[0]['lid'], 'L1')

    def test_ykt_row_without_lesson_id_does_not_call_signin(self):
        state = _FakeYktState(lessons=[
            {'lessonId': '', 'classroomId': 'C1', 'name': '高等数学', 'signinStatus': 0},
        ])
        eng = _make_engine(get_ykt=lambda: state)
        out = eng._prelive_ykt_sign(
            '高等数学', 'https://changjiang.yuketang.cn/v2/qr?k=3')
        self.assertFalse(out['done'])
        self.assertEqual(state.ykt.calls, [])


class BreakQrWatchTest(unittest.TestCase):
    """课间条件补盯：连堂课课间仅在有待补盯二维码活动时才起流。"""

    def _cfg(self, **kw):
        base = {'preLiveQrWatch': True, 'preLiveQrLeadSec': 60,
                'preLiveQrHoldSec': 180, 'breakQrWatch': True}
        base.update(kw)
        return {'autoSign': base}

    def _cx_pending_engine(self, rescan_items, **signer_kw):
        now_ref = [_local_ts(2026, 12, 17, 8, 45, 0)]
        signer = _FakeCxSigner(last_signs=[], rescan_items=rescan_items, **signer_kw)
        w = _FakeWatcher()
        eng = _make_engine(
            get_cx=lambda: _FakeCx(signer), live_qr_watcher=w,
            get_jw=_jw_data, campus_reachable=lambda: True,
            clock=lambda: now_ref[0],
        )
        eng._cx_track['555'] = {
            'done': False, 'attempts': 0, 'next_try': 0.0, 'notified_need': False,
            'qr_watch_done': True,
            'qr_item': {'activeId': '555', 'courseId': 'c1', 'classId': 'cl1',
                        'courseName': '高等数学', 'name': '二维码签到',
                        'signType': 'qrcode', 'endTime': 0},
        }
        return eng, w, signer, now_ref

    def test_break_no_pending_skips_watch_and_campus(self):
        now = _local_ts(2026, 12, 17, 8, 45, 0)
        w = _FakeWatcher()
        campus_calls = [0]

        def _campus():
            campus_calls[0] += 1
            return True

        eng = _make_engine(live_qr_watcher=w, get_jw=_jw_data,
                           campus_reachable=_campus, clock=lambda: now)
        eng._tick_prelive_qr(now, self._cfg(), True, True)
        self.assertEqual(w.watch_calls, [])
        self.assertEqual(campus_calls[0], 0)

    def test_break_cx_pending_confirmed_starts_watch_and_signs(self):
        fresh = {'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学',
                 'name': '二维码签到', 'signType': 'qrcode', 'endTime': 0}
        eng, w, signer, now_ref = self._cx_pending_engine([fresh])
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(len(w.watch_calls), 1)
        call = w.watch_calls[0]
        self.assertEqual(call['key'], 'pre:2026-12-17:高等数学:08:00:brk1')
        self.assertEqual(call['label'], '课间补盯')
        self.assertEqual(call['max_no_stream_retries'], 28)
        self.assertAlmostEqual(call['max_duration'], 660.0, places=3)
        self.assertEqual(len(signer.rescan_calls), 1)
        self.assertEqual(signer.rescan_calls[0]['name'], '高等数学')
        # 课间截到码后复用预盯流签名路径，签上即停
        out = call['sign_fn']('https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1')
        self.assertTrue(out['done'])
        self.assertTrue(out['signed'])
        self.assertEqual(signer.sign_calls, [('555', 'e1', '1')])
        self.assertEqual(eng._prelive_done.get(call['key']), 'signed')

    def test_break_cx_signed_skips_watch_and_marks_done(self):
        # 真实情况：已签活动会从 live_active_ids 列表消失，attend_info 回 status=1
        eng, w, signer, now_ref = self._cx_pending_engine(
            [], live_ids=set(), attend={'status': 1})
        eng._record('cx', 'need_action', '高等数学 · 二维码签到', '需人工完成：二维码',
                    trigger='课前预盯流', notify=True, ref_id='555',
                    item={'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学'})
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(w.watch_calls, [])
        self.assertTrue(eng._cx_track['555'].get('done'))
        self.assertIn('pre:2026-12-17:高等数学:08:00:brk1', eng._prelive_done)
        evs = [ev for ev in eng._events
               if ev.get('platform') == 'cx' and ev.get('refId') == '555']
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].get('status'), 'signed')
        self.assertEqual(evs[0].get('detail'), '已签到（课间确认）')
        self.assertEqual(evs[0].get('trigger'), '课间补盯')
        self.assertEqual(signer.attend_calls, ['555'])
        self.assertEqual(eng._stats['signed'], 1)

    def test_break_cx_ended_resolves_without_watch(self):
        eng, w, signer, now_ref = self._cx_pending_engine(
            [], live_ids=set(), attend={'status': 0})
        eng._record('cx', 'need_action', '高等数学 · 二维码签到', '需人工完成：二维码',
                    trigger='课前预盯流', notify=True, ref_id='555',
                    item={'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学'})
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(w.watch_calls, [])
        self.assertTrue(eng._cx_track['555'].get('done'))
        self.assertIn('pre:2026-12-17:高等数学:08:00:brk1', eng._prelive_done)
        evs = [ev for ev in eng._events
               if ev.get('platform') == 'cx' and ev.get('refId') == '555']
        self.assertEqual(evs[0].get('status'), 'signed')
        self.assertEqual(evs[0].get('detail'), '签到已结束')
        self.assertEqual(eng._stats['signed'], 0)

    def test_break_cx_liveness_unknown_retries_next_tick(self):
        # live_active_ids 返回 None（网络/接口异常）：不标 done、不拉流，下一拍恢复后能起流
        fresh = {'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学',
                 'name': '二维码签到', 'signType': 'qrcode', 'endTime': 0}
        eng, w, signer, now_ref = self._cx_pending_engine(
            [fresh], live_error=True)
        key = 'pre:2026-12-17:高等数学:08:00:brk1'
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(w.watch_calls, [])
        self.assertFalse(eng._cx_track['555'].get('done'))
        self.assertNotIn(key, eng._prelive_done)
        self.assertEqual(signer.attend_calls, [])
        # 下一拍接口恢复
        signer.live_error = False
        signer.live_ids = {'555'}
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(len(w.watch_calls), 1)
        self.assertEqual(w.watch_calls[0]['key'], key)

    def test_break_cx_attend_unknown_does_not_resolve(self):
        # 不在在播列表但 attend_info 空回包/异常：不能把「查不到状态」当「已结束」结案，
        # 本轮不标 done、不拉流，下一拍拿到明确状态后再结案
        eng, w, signer, now_ref = self._cx_pending_engine(
            [], live_ids=set(), attend={})
        eng._record('cx', 'need_action', '高等数学 · 二维码签到', '需人工完成：二维码',
                    trigger='课前预盯流', notify=True, ref_id='555',
                    item={'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学'})
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(w.watch_calls, [])
        self.assertFalse(eng._cx_track['555'].get('done'))
        self.assertNotIn('pre:2026-12-17:高等数学:08:00:brk1', eng._prelive_done)
        evs = [ev for ev in eng._events
               if ev.get('platform') == 'cx' and ev.get('refId') == '555']
        self.assertEqual(evs[0].get('status'), 'need_action')
        self.assertEqual(signer.attend_calls, ['555'])
        # 下一拍拿到明确状态（已签）
        signer.attend = {'status': 1}
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertTrue(eng._cx_track['555'].get('done'))
        self.assertIn('pre:2026-12-17:高等数学:08:00:brk1', eng._prelive_done)

    def test_break_cx_attend_status_daiquan_resolves_not_counted(self):
        eng, w, signer, now_ref = self._cx_pending_engine(
            [], live_ids=set(), attend={'status': 2})
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(w.watch_calls, [])
        self.assertTrue(eng._cx_track['555'].get('done'))
        self.assertEqual(eng._stats['signed'], 0)

    def test_break_cx_same_course_two_activities_keeps_other_prelive(self):
        # 同一门课两个二维码活动：签掉一个不能取消另一个还在跑的课间补盯/预盯任务
        eng, w, signer, now_ref = self._cx_pending_engine([])
        key = 'pre:2026-12-17:高等数学:08:00:brk1'
        w.tasks[key] = {'key': key, 'course': '高等数学', 'label': '课间补盯'}
        eng._cx_track['556'] = {
            'done': False, 'attempts': 0, 'next_try': 0.0, 'notified_need': False,
            'qr_watch_done': True,
            'qr_item': {'activeId': '556', 'courseId': 'c1', 'classId': 'cl1',
                        'courseName': '高等数学', 'name': '普通签到',
                        'signType': 'qrcode', 'endTime': 0},
        }
        eng.mark_resolved('cx', '555', detail='已签到（课间确认）',
                          count_signed=True, trigger='课间补盯')
        self.assertNotIn(key, w.cancelled)
        self.assertNotIn(key, eng._prelive_done)
        # 另一个活动也结案后，才取消任务并按结果语义标 done
        eng.mark_resolved('cx', '556', detail='签到已结束', trigger='课间补盯')
        self.assertIn(key, w.cancelled)
        self.assertEqual(eng._prelive_done.get(key), 'expired')

    def test_prelive_cx_signed_activity_does_not_stop_other_pending(self):
        # 同课程还有另一个待补盯活动时，截到已签活动的二维码不能结束整个预盯/课间任务
        signer = _FakeCxSigner(last_signs=[
            {'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学',
             'name': '签到A', 'signed': True},
            {'activeId': '556', 'courseId': 'c1', 'courseName': '高等数学',
             'name': '签到B', 'signed': False},
        ])
        eng = _make_engine(get_cx=lambda: _FakeCx(signer))
        eng._cx_track['555'] = {'done': True, 'qr_watch_done': False,
                                'qr_item': {'activeId': '555', 'courseName': '高等数学'}}
        eng._cx_track['556'] = {
            'done': False, 'qr_watch_done': True,
            'qr_item': {'activeId': '556', 'courseId': 'c1', 'courseName': '高等数学',
                        'endTime': 0},
        }
        out = eng._prelive_cx_sign(
            '高等数学', 'https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1')
        self.assertFalse(out['done'])
        self.assertIn('继续等待', out['detail'])
        # 另一个活动也结案后，已签活动的二维码才结束任务
        eng._cx_track['556']['done'] = True
        out2 = eng._prelive_cx_sign(
            '高等数学', 'https://mobilelearn.chaoxing.com/widget/sign/e?id=555&enc=e1')
        self.assertTrue(out2['done'])
        self.assertEqual(out2['status'], 'already')

    def test_break_cx_two_activities_uses_latest_end_time(self):
        # 同一门课两个活动：一个 5s 后截止、一个 300s 后截止，不能因为前者快截止就把整个补盯标 expired
        now_ref = [_local_ts(2026, 12, 17, 8, 45, 0)]
        now_ms = int(now_ref[0] * 1000)
        soon = {'activeId': '555', 'courseId': 'c1', 'classId': 'cl1', 'courseName': '高等数学',
                'name': '签到A', 'signType': 'qrcode', 'endTime': now_ms + 5000}
        later = {'activeId': '556', 'courseId': 'c1', 'classId': 'cl1', 'courseName': '高等数学',
                 'name': '签到B', 'signType': 'qrcode', 'endTime': now_ms + 300000}
        signer = _FakeCxSigner(rescan_items=[soon, later], live_ids={'555', '556'})
        w = _FakeWatcher()
        eng = _make_engine(get_cx=lambda: _FakeCx(signer), live_qr_watcher=w,
                           get_jw=_jw_data, campus_reachable=lambda: True,
                           clock=lambda: now_ref[0])
        for it in (soon, later):
            eng._cx_track[it['activeId']] = {
                'done': False, 'attempts': 0, 'next_try': 0.0, 'notified_need': False,
                'qr_watch_done': True, 'qr_item': dict(it),
            }
        key = 'pre:2026-12-17:高等数学:08:00:brk1'
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(len(w.watch_calls), 1)
        self.assertEqual(w.watch_calls[0]['key'], key)
        # 以较晚截止的活动为准（300s，小于窗口剩余 660s）
        self.assertAlmostEqual(w.watch_calls[0]['max_duration'], 300.0, places=1)
        self.assertNotIn(key, eng._prelive_done)

    def test_break_cx_uses_item_course_ids_without_lookup(self):
        # qr_item 自带 courseId/classId/cpi 时直接用，不再按课名找课程（cached_courses 为空也不受影响）
        fresh = {'activeId': '555', 'courseId': 'c9', 'classId': 'cl9', 'cpi': 'p9',
                 'courseName': '高等数学', 'name': '二维码签到',
                 'signType': 'qrcode', 'endTime': 0}
        eng, w, signer, now_ref = self._cx_pending_engine([fresh], live_ids={'555'})
        signer.courses = []
        eng._cx_track['555']['qr_item'].update({'courseId': 'c9', 'classId': 'cl9', 'cpi': 'p9'})
        eng._tick_prelive_qr(now_ref[0], self._cfg(), True, True)
        self.assertEqual(len(w.watch_calls), 1)
        self.assertEqual(signer.live_calls, [('c9', 'cl9')])

    def test_break_ykt_pending_starts_and_verify_blocked_skips(self):
        lesson = {'lessonId': 'L1', 'classroomId': 'C1', 'name': '高等数学', 'signinStatus': 0}
        now = _local_ts(2026, 12, 17, 8, 45, 0)
        state = _FakeYktState(lessons=[lesson], last_refresh_at=time.time())
        w = _FakeWatcher()
        eng = _make_engine(get_ykt=lambda: state, live_qr_watcher=w,
                           get_jw=_jw_data, campus_reachable=lambda: True,
                           clock=lambda: now)
        eng._ykt_track['L1'] = {'done': False, 'attempts': 0, 'next_try': 0.0,
                                'notified_need': True, 'awaiting_scan': True,
                                'verify_blocked': False}
        eng._tick_prelive_qr(now, self._cfg(), True, True)
        self.assertEqual(len(w.watch_calls), 1)
        self.assertEqual(w.watch_calls[0]['key'], 'pre:2026-12-17:高等数学:08:00:brk1')
        self.assertEqual(w.watch_calls[0]['label'], '课间补盯')

        # 51203 需新版客户端（verify_blocked）的课不白拉流
        state2 = _FakeYktState(lessons=[lesson], last_refresh_at=time.time())
        w2 = _FakeWatcher()
        eng2 = _make_engine(get_ykt=lambda: state2, live_qr_watcher=w2,
                            get_jw=_jw_data, campus_reachable=lambda: True,
                            clock=lambda: now)
        eng2._ykt_track['L1'] = {'done': False, 'attempts': 0, 'next_try': 0.0,
                                 'notified_need': True, 'awaiting_scan': True,
                                 'verify_blocked': True}
        eng2._tick_prelive_qr(now, self._cfg(), True, True)
        self.assertEqual(w2.watch_calls, [])

    def test_break_switch_off_and_prelive_off_independent(self):
        fresh = {'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学',
                 'name': '二维码签到', 'signType': 'qrcode', 'endTime': 0}
        eng, w, signer, now_ref = self._cx_pending_engine([fresh])
        eng._tick_prelive_qr(now_ref[0], self._cfg(breakQrWatch=False), True, True)
        self.assertEqual(w.watch_calls, [])
        self.assertEqual(signer.rescan_calls, [])
        # 关闭课前预盯不影响独立开启的课间补盯
        eng2, w2, signer2, now2 = self._cx_pending_engine([fresh])
        eng2._tick_prelive_qr(now2[0], self._cfg(preLiveQrWatch=False), True, True)
        self.assertEqual(len(w2.watch_calls), 1)
        self.assertEqual(w2.watch_calls[0]['label'], '课间补盯')

    def test_break_sign_done_records_break_trigger(self):
        eng = _make_engine()
        key = 'pre:2026-12-17:高等数学:08:00:brk1'
        eng._prelive_on_done(key, '高等数学', {
            'signed': True, 'status': 'signed', 'detail': '课间截码签到成功',
            'raw': {'_prelive_platform': 'cx', '_aid': '555',
                    '_item': {'activeId': '555', 'courseId': 'c1', 'courseName': '高等数学'},
                    '_label': '高等数学 · 二维码签到', '_course_id': 'c1',
                    '_course': '高等数学'},
        })
        evs = [ev for ev in eng._events
               if ev.get('status') == 'signed' and ev.get('refId') == '555']
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0].get('trigger'), '课间补盯')
        self.assertEqual(eng._prelive_done.get(key), 'signed')

    def test_prelive_end_reminds_once_with_break_hint(self):
        eng, w, signer, now_ref = self._cx_pending_engine([])
        eng._prelive_on_done('pre:2026-12-17:高等数学:08:00', '高等数学',
                             {'signed': False, 'status': 'not_seen', 'detail': ''})
        evs = [ev for ev in eng._events
               if ev.get('status') == 'need_action' and ev.get('refId') == '555']
        self.assertEqual(len(evs), 1)
        self.assertIn('课间若补亮码会自动再试', evs[0].get('detail'))
        self.assertTrue(eng._cx_track['555'].get('notified_need'))
        # 已提醒过不再重复推送（课间补盯结束也不重复）
        eng._prelive_on_done('pre:2026-12-17:高等数学:08:00:brk1', '高等数学',
                             {'signed': False, 'status': 'not_seen', 'detail': ''})
        evs2 = [ev for ev in eng._events
                if ev.get('status') == 'need_action' and ev.get('refId') == '555']
        self.assertEqual(len(evs2), 1)


class LiveActiveIdsTest(unittest.TestCase):
    """cxapi.live_active_ids 不再强依赖 status==1：按起止时间窗判断在播。"""

    def _api_with(self, rows):
        import cxapi
        api = cxapi.Cx.__new__(cxapi.Cx)
        api._get = lambda url, params=None, **kw: None
        api._json = lambda r: {'data': {'activeList': rows}}
        return api

    def test_window_based_without_status(self):
        now_ms = int(time.time() * 1000)
        api = self._api_with([
            {'id': 'a1', 'startTime': now_ms - 60000, 'endTime': now_ms + 60000},
            {'id': 'a2', 'startTime': now_ms - 60000, 'endTime': now_ms - 1000},
            {'id': 'a3', 'startTime': now_ms + 60000, 'endTime': now_ms + 120000},
            {'id': 'a4'},                                   # 无时间无 status：列表本身即进行中
            {'id': 'a5', 'status': 0},                      # 无时间但明确非进行中
            {'id': 'a6', 'endTime': now_ms + 60000},        # 缺开始时间：没结束就算在播
        ])
        self.assertEqual(api.live_active_ids('c1', 'cl1'), {'a1', 'a4', 'a6'})

    def test_bad_payload_returns_none(self):
        import cxapi
        api = cxapi.Cx.__new__(cxapi.Cx)
        api._get = lambda url, params=None, **kw: None
        api._json = lambda r: {'result': 0}
        self.assertIsNone(api.live_active_ids('c1', 'cl1'))
        self.assertIsNone(api.live_active_ids('', 'cl1'))


if __name__ == '__main__':
    unittest.main()
