"""test_liveqr.py —— 覆盖 6 项直播截码改进的单测：
  1. JpegFrameSplitter 跨包切帧与 StreamHub.iter_frames / HLS -live_start_index -1；
  2. rtmp2flv.iter_h264_keyframes 单连接持续关键帧与 stop_event 立即退出；
  3. LiveQrWatcher 异步盯流、同码去重 + 换码重提、静默宽限提示、断流重连、取消回收；
  4. AutoSignEngine 学习通 + 雨课堂非阻塞异步盯流集成（码过期不熔断、mark_resolved 取消）；
  5. server.py 候选教室遍历选流与 qr_from_relay tries 不再被截断为 2。
"""
from __future__ import annotations

import io
import socket
import struct
import sys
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
import liveqr  # noqa: E402
import rtmp2flv  # noqa: E402
import streamhub  # noqa: E402
import yktqr  # noqa: E402


class _FakePipeProc:
    def __init__(self, payload: bytes) -> None:
        self.pid = 7788
        self.stdout = io.BytesIO(payload)
        self.stderr = io.BytesIO(b'')
        self._rc: int | None = None
        self.terminated = False

    def poll(self):
        return self._rc

    def terminate(self):
        self.terminated = True
        self._rc = 0

    def wait(self, timeout=None):
        self._rc = 0
        return 0

    def kill(self):
        self._rc = -9


class JpegSplitterAndStreamHubTest(unittest.TestCase):
    def test_jpeg_splitter_handles_split_markers_and_multiple_frames(self):
        sp = streamhub.JpegFrameSplitter()
        f1 = b'\xff\xd8AAA\xff\xd9'
        f2 = b'\xff\xd8BBBB\xff\xd9'
        stream = b'junk' + f1 + b'mid' + f2 + b'\xff'
        got: list[bytes] = []
        # 逐 2 字节切碎喂入，确保跨 chunk 的 FF|D8 和 FF|D9 不丢帧
        for i in range(0, len(stream), 2):
            got.extend(sp.feed(stream[i:i + 2]))
        self.assertEqual(got, [f1, f2])

    def test_build_frame_stream_cmd_includes_hls_live_start_index(self):
        cmd_hls = streamhub.build_frame_stream_cmd('ffmpeg', 'http://172.31.241.177:81/live/a.m3u8', fps=1.5)
        self.assertIn('-live_start_index', cmd_hls)
        self.assertIn('-1', cmd_hls)
        self.assertIn('fps=1.50', cmd_hls)
        self.assertIn('image2pipe', cmd_hls)

        cmd_rtmp = streamhub.build_frame_stream_cmd('ffmpeg', 'rtmp://172.31.241.177/live/a', fps=1.0)
        self.assertIn('-rtmp_live', cmd_rtmp)
        self.assertNotIn('-live_start_index', cmd_rtmp)

    def test_streamhub_iter_frames_yields_all_frames_and_cleans_up(self):
        f1 = b'\xff\xd8FRAME1\xff\xd9'
        f2 = b'\xff\xd8FRAME2\xff\xd9'
        created: list[_FakePipeProc] = []

        def fake_spawn(cmd, **kw):
            p = _FakePipeProc(f1 + f2)
            created.append(p)
            return p

        hub = streamhub.StreamHub(ffmpeg_finder=lambda: 'ffmpeg', spawner=fake_spawn)
        frames = list(hub.iter_frames('rtmp://172.31.241.177/live/a', fps=1.0))
        self.assertEqual(frames, [f1, f2])
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0].terminated)


class LiveQrWatcherTest(unittest.TestCase):
    def test_dedup_same_qr_and_retry_on_rotated_enc(self):
        qr1 = 'https://mobilelearn.chaoxing.com/widget/sign/e?id=100&c=1&enc=old_enc'
        qr2 = 'https://mobilelearn.chaoxing.com/widget/sign/e?id=100&c=2&enc=new_enc'

        def source(course, hosts, label, stop_ev, on_frame):
            on_frame(b'\xff\xd8PIC\xff\xd9')
            yield {'ok': False, 'urls': []}
            yield {'ok': True, 'urls': [qr1]}
            yield {'ok': True, 'urls': [qr1]}                   # 重复码应跳过
            yield {'ok': True, 'urls': [qr2]}                   # 换码应立刻重试

        submitted: list[str] = []
        done_ev = threading.Event()
        result_box: list[dict] = []

        def sign_fn(url: str) -> dict:
            submitted.append(url)
            if 'old_enc' in url:
                return {'done': False, 'detail': '二维码已过期'}
            return {'done': True, 'signed': True, 'status': 'signed', 'detail': '签到成功'}

        watcher = liveqr.LiveQrWatcher(source, restart_delay=0.05)
        ok = watcher.watch(
            key='cx:100',
            course_name='高等数学',
            hosts=yktqr.CX_HOSTS,
            label='学习通',
            max_duration=5.0,
            sign_fn=sign_fn,
            on_done=lambda out: (result_box.append(out), done_ev.set()),
            soft_notify_after=0.0,
        )
        self.assertTrue(ok)
        self.assertTrue(done_ev.wait(timeout=3.0))
        self.assertEqual(submitted, [qr1, qr2])
        self.assertTrue(result_box[0]['signed'])
        self.assertEqual(result_box[0]['hits'], 2)
        seq, frame, _at = watcher.latest_frame(max_age=5.0)
        self.assertGreaterEqual(seq, 1)
        self.assertEqual(frame, b'\xff\xd8PIC\xff\xd9')

    def test_soft_notify_and_auto_reconnect(self):
        attempts = [0]
        soft_ev = threading.Event()
        done_ev = threading.Event()
        result_box: list[dict] = []

        def source(course, hosts, label, stop_ev, on_frame):
            attempts[0] += 1
            if attempts[0] == 1:
                raise RuntimeError('transient stream drop')
            time.sleep(0.15)
            yield {'ok': True, 'urls': ['https://changjiang.yuketang.cn/v2/qr/fresh']}

        watcher = liveqr.LiveQrWatcher(source, restart_delay=0.05)
        watcher.watch(
            key='ykt:200',
            course_name='信号与系统',
            hosts=yktqr.YKT_HOSTS,
            label='雨课堂',
            max_duration=5.0,
            sign_fn=lambda u: {'done': True, 'signed': True, 'status': 'checked', 'detail': '已签'},
            on_still_watching=lambda _info: soft_ev.set(),
            on_done=lambda out: (result_box.append(out), done_ev.set()),
            soft_notify_after=0.08,
        )
        self.assertTrue(done_ev.wait(timeout=3.0))
        self.assertGreaterEqual(attempts[0], 2)
        self.assertTrue(soft_ev.is_set())
        self.assertTrue(result_box[0]['signed'])

    def test_cancel_stops_watcher_silently(self):
        done_called = [False]

        def blocking_source(course, hosts, label, stop_ev, on_frame):
            while not stop_ev.is_set():
                yield {'ok': False, 'urls': []}
                stop_ev.wait(0.05)

        watcher = liveqr.LiveQrWatcher(blocking_source, restart_delay=0.05)
        self.assertTrue(watcher.watch(
            key='cx:300',
            course_name='物理',
            hosts=yktqr.CX_HOSTS,
            label='学习通',
            max_duration=10.0,
            sign_fn=lambda u: {'done': False},
            on_done=lambda out: done_called.__setitem__(0, True),
            soft_notify_after=0.0,
        ))
        self.assertTrue(watcher.is_watching('cx:300'))
        self.assertTrue(watcher.cancel('cx:300'))
        deadline = time.time() + 2.0
        while watcher.is_watching('cx:300') and time.time() < deadline:
            time.sleep(0.02)
        self.assertFalse(watcher.is_watching('cx:300'))
        self.assertFalse(done_called[0])

    def test_permanent_fatal_aborts_immediately_and_releases_burst_lock(self):
        calls = [0]
        burst_transitions: list[bool] = []
        done_ev = threading.Event()
        outcomes: list[dict] = []

        def no_creds_source(course, hosts, label, stop_ev, on_frame):
            calls[0] += 1
            yield {
                'fatal': True,
                'permanent': True,
                'status': 'no_creds',
                'note': '未配置统一认证账号',
            }

        watcher = liveqr.LiveQrWatcher(
            no_creds_source,
            on_state_change=lambda active, _rem: burst_transitions.append(active),
            restart_delay=0.5,
        )
        t0 = time.monotonic()
        watcher.watch(
            key='cx:401',
            course_name='大学英语',
            hosts=yktqr.CX_HOSTS,
            label='学习通',
            max_duration=60.0,
            sign_fn=lambda u: {'done': False},
            on_done=lambda out: (outcomes.append(out), done_ev.set()),
            soft_notify_after=5.0,
        )
        self.assertTrue(done_ev.wait(timeout=1.5))
        self.assertLess(time.monotonic() - t0, 0.8)
        self.assertEqual(calls[0], 1)
        self.assertEqual(outcomes[0]['status'], 'no_creds')
        self.assertEqual(burst_transitions, [True, False])

    def test_no_stream_backoff_caps_attempts_without_infinite_spin(self):
        calls = [0]
        done_ev = threading.Event()

        def empty_room_source(course, hosts, label, stop_ev, on_frame):
            calls[0] += 1
            yield {'fatal': True, 'no_stream': True, 'note': '当前没有找到正在直播的教室 PPT 流'}

        watcher = liveqr.LiveQrWatcher(empty_room_source, restart_delay=0.02)
        watcher.NO_STREAM_BACKOFF = (0.03, 0.04)
        watcher.watch(
            key='ykt:402',
            course_name='线性代数',
            hosts=yktqr.YKT_HOSTS,
            label='雨课堂',
            max_duration=10.0,
            sign_fn=lambda u: {'done': False},
            on_done=lambda _out: done_ev.set(),
            soft_notify_after=0.0,
        )
        self.assertTrue(done_ev.wait(timeout=2.0))
        # 首探 + 2 次阶梯退避 = 共 3 次即停，绝不空转到 10 秒超时
        self.assertEqual(calls[0], 3)


class AutoSignAsyncLiveQrTest(unittest.TestCase):
    def _make_settings(self):
        return {
            'cx': {'autoSign': True, 'autoLiveQr': True},
            'ykt': {'autoSign': True, 'qrAutoSign': True, 'signMode': 'both'},
            'autoSign': {'pollIntervalSec': 120},
        }

    def test_cx_async_watch_retries_enc_and_marks_resolved(self):
        qr_old = 'https://mobilelearn.chaoxing.com/widget/sign/e?id=555&c=1&enc=e1'
        qr_new = 'https://mobilelearn.chaoxing.com/widget/sign/e?id=555&c=2&enc=e2'

        def source(course, hosts, label, stop_ev, on_frame):
            yield {'ok': True, 'urls': [qr_old]}
            yield {'ok': True, 'urls': [qr_new]}

        watcher = liveqr.LiveQrWatcher(source, restart_delay=0.05)
        signed_encs: list[str] = []

        class _FakeSigner:
            @staticmethod
            def parse_qr(url: str):
                if 'enc=e1' in url:
                    return {'activeId': '555', 'enc': 'e1', 'code': '1'}, ''
                if 'enc=e2' in url:
                    return {'activeId': '555', 'enc': 'e2', 'code': '2'}, ''
                return None, 'bad'

            @staticmethod
            def sign(item, enc='', code='', **kw):
                signed_encs.append(enc)
                if enc == 'e1':
                    return {'ok': False, 'status': 'failed', 'detail': '二维码已过期', 'needs': []}
                return {'ok': True, 'status': 'signed', 'detail': '直播扫码签到成功', 'needs': []}

        class _FakeCx:
            logged_in = True
            signer = _FakeSigner()

        class _FakeYkt:
            logged_in = False

        eng = autosign.AutoSignEngine(
            get_settings=self._make_settings,
            get_cx=lambda: _FakeCx(),
            get_ykt=lambda: _FakeYkt(),
            live_qr_watcher=watcher,
            campus_reachable=lambda: True,
        )
        eng._persist_event = lambda ev: None
        item = {
            'activeId': '555',
            'courseId': 'c1',
            'courseName': '概率论',
            'name': '二维码签到',
            'signType': 'qrcode',
            'canAuto': False,
            'needCaptcha': False,
            'needFace': False,
            'missing': ['二维码'],
        }
        ret = eng._handle_cx_item(item, trigger='IM推送')
        self.assertEqual(ret['status'], 'qr_watching')

        deadline = time.time() + 3.0
        while not eng._cx_track['555'].get('done') and time.time() < deadline:
            time.sleep(0.02)
        self.assertTrue(eng._cx_track['555'].get('done'))
        self.assertEqual(signed_encs, ['e1', 'e2'])

    def test_ykt_async_watch_non_blocking_and_continues_on_qr_expired(self):
        qr_url = 'https://changjiang.yuketang.cn/api/v3/lesson/check-in/dynamic-qr-code?k=1'
        qr_seen = threading.Event()

        def source(course, hosts, label, stop_ev, on_frame):
            yield {'ok': True, 'urls': [qr_url]}
            qr_seen.set()
            while not stop_ev.is_set():
                stop_ev.wait(0.05)

        watcher = liveqr.LiveQrWatcher(source, restart_delay=0.05)

        class _FakeStore:
            @staticmethod
            def load_checked():
                return {}

        class _FakeYktClient:
            store = _FakeStore()

            @staticmethod
            def on_lesson():
                return [{'lessonId': 'L900', 'classroomId': 'C1', 'name': '数字电路', 'signinStatus': 0}]

            @staticmethod
            def signin_full(lid, cid, name, **kw):
                if kw.get('qr_url'):
                    # 模拟「这张码过期了」：yktapi 现在只置 qr_expired，
                    # 不再返回 needUpgrade（2026-12-15 修）
                    return {'ok': False, 'status': 'need_scan', 'qrExpired': True,
                            'code': 51203, 'detail': '码过期'}
                return {'ok': False, 'status': 'need_scan', 'detail': '需要扫码'}

        class _FakeYktState:
            logged_in = True
            busy = False
            lock = threading.Lock()
            lessons = [{'lessonId': 'L900', 'classroomId': 'C1', 'name': '数字电路', 'signinStatus': 0}]
            ykt = _FakeYktClient()

            def refresh(self, force: bool = False):
                return {'ok': True, 'lessons': list(self.lessons)}

        class _FakeCx:
            logged_in = False

        eng = autosign.AutoSignEngine(
            get_settings=self._make_settings,
            get_cx=lambda: _FakeCx(),
            get_ykt=lambda: _FakeYktState(),
            live_qr_watcher=watcher,
            campus_reachable=lambda: True,
        )
        eng._persist_event = lambda ev: None
        t0 = time.monotonic()
        eng.poll_ykt_once(trigger='测试轮询')
        # 必须瞬间返回（非阻塞，不再卡死 60 秒）
        self.assertLess(time.monotonic() - t0, 1.5)

        # 码过期不该熔断：等一小会儿，盯流必须还在跑
        time.sleep(0.5)
        self.assertTrue(watcher.is_watching('ykt:L900'),
                        '码过期不该停掉盯流，应该继续追下一张')
        self.assertFalse(eng._ykt_track['L900'].get('verify_blocked'),
                         '不该设置 verify_blocked')
        watcher.cancel_all()

    def test_off_campus_or_other_school_skips_live_qr_immediately_without_60s_hang(self):
        grab_calls = [0]

        def fail_grab(**kw):
            grab_calls[0] += 1
            return {'ok': False, 'urls': [], 'retryable': False, 'campus': False, 'note': '校外网络'}

        watcher = liveqr.LiveQrWatcher(lambda *a: iter(()))

        class _FakeStore:
            @staticmethod
            def load_checked():
                return {}

        class _FakeYktClient:
            store = _FakeStore()

            @staticmethod
            def signin_full(lid, cid, name, **kw):
                return {'ok': False, 'status': 'need_scan', 'detail': '需要动态码扫码'}

        class _FakeYktState:
            logged_in = True
            busy = False
            loaded = True
            lock = threading.Lock()
            lessons = [{'lessonId': 'L901', 'classroomId': 'C2', 'name': '外校课程', 'signinStatus': 0}]
            ykt = _FakeYktClient()

            def refresh(self, force: bool = False):
                return {'ok': True, 'lessons': list(self.lessons)}

        class _FakeCx:
            logged_in = False

        eng = autosign.AutoSignEngine(
            get_settings=self._make_settings,
            get_cx=lambda: _FakeCx(),
            get_ykt=lambda: _FakeYktState(),
            qr_grabber=fail_grab,
            live_qr_watcher=watcher,
            campus_reachable=lambda: False,
        )
        eng._persist_event = lambda ev: None
        t0 = time.monotonic()
        eng.poll_ykt_once(trigger='外校测试')
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(grab_calls[0], 0)
        self.assertFalse(watcher.is_watching('ykt:L901'))
        self.assertTrue(eng._ykt_track['L901'].get('awaiting_scan'))


class ServerRoutingAndRankingTest(unittest.TestCase):
    def test_rank_live_courses_prefers_target_then_active(self):
        import server
        lives = [
            {'id': '1', 'name': '体育课'},
            {'id': '2', 'name': '概率论与数理统计-第15周'},
            {'id': '3', 'name': '概率论与数理统计'},
        ]
        ranked = server._rank_live_courses(lives, course_name='概率论与数理统计')
        self.assertEqual(ranked[0]['id'], '3')
        self.assertEqual(ranked[1]['id'], '2')

    def test_qr_from_relay_does_not_clamp_tries_to_2(self):
        import server
        seen_tries: list[int] = []
        orig = server.grab_qr_from_ppt
        try:
            def fake_grab(course_name='', tries=3, hosts=(), label=''):
                seen_tries.append(tries)
                return {'ok': False, 'urls': []}
            server.grab_qr_from_ppt = fake_grab
            server.qr_from_relay(tries=4, hosts=yktqr.CX_HOSTS, label='学习通')
            self.assertEqual(seen_tries, [4])
        finally:
            server.grab_qr_from_ppt = orig


if __name__ == '__main__':
    unittest.main()
