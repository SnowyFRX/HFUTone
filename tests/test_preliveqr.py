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
    def __init__(self, last_signs=None, rescan_items=None, sign_result=None, courses=None):
        self._last_signs = list(last_signs or [])
        self.rescan_items = list(rescan_items or [])
        self.courses = list(courses or [{'courseId': 'c1', 'classId': 'cl1', 'cpi': 'p1', 'name': '高等数学'}])
        self.sign_calls: list[tuple] = []
        self.rescan_calls: list[dict] = []
        self.sign_result = dict(sign_result or {'ok': True, 'status': 'signed', 'detail': '签到成功', 'needs': []})
        bpath = str(Path(tempfile.gettempdir()) / 'hfutone-prelive-test-block-none.json')
        self.api = type('Api', (), {'block_path': bpath, 'courses': lambda _s, include_rest=False: []})()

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
    def test_no_lesson_caches_qr_and_wakes_poll(self):
        state = _FakeYktState(lessons=[], last_refresh_at=time.time())
        eng = _make_engine(get_ykt=lambda: state)
        url = 'https://changjiang.yuketang.cn/v2/api/web/checkin/qr?k=1'
        out = eng._prelive_ykt_sign('高等数学', url)
        self.assertFalse(out['done'])
        self.assertEqual(state.refresh_calls, 0)
        self.assertEqual(eng._prelive_last_ykt_qr.get('高等数学', ('', 0))[0], url)
        self.assertEqual(eng._next_ykt_poll, 0.0)
        self.assertTrue(eng._wake.is_set())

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


if __name__ == '__main__':
    unittest.main()
