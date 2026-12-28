"""streamhub.py 单测：低延迟 FLV 参数、非老师流剥离音轨、单通道互斥、SSRF 拦截与 HLS 重写。"""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import streamhub  # noqa: E402


class _FakeProc:
    def __init__(self, payload: bytes = b'FLV\x01\x05'):
        self.pid = 4242
        self.stdout = io.BytesIO(payload)
        self.stderr = io.BytesIO(b'')
        self._rc: int | None = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self._rc

    def terminate(self):
        self.terminated = True
        self._rc = 0

    def wait(self, timeout=None):
        self._rc = 0
        return 0

    def kill(self):
        self.killed = True
        self._rc = -9


class StreamHubTest(unittest.TestCase):
    def test_build_flv_cmd_strips_audio_for_ppt_and_student(self):
        cmd_no_audio = streamhub.build_flv_cmd('ffmpeg.exe', 'rtmp://172.31.241.177/live/abc_4_1', with_audio=False)
        self.assertIn('-an', cmd_no_audio)
        self.assertNotIn('-c:a', cmd_no_audio)
        self.assertIn('-c:v', cmd_no_audio)
        self.assertIn('copy', cmd_no_audio)
        self.assertIn('-rw_timeout', cmd_no_audio)
        self.assertIn('-rtmp_live', cmd_no_audio)
        self.assertIn('no_duration_filesize', cmd_no_audio)

        cmd_audio = streamhub.build_flv_cmd('ffmpeg.exe', 'rtmp://172.31.241.177/live/abc_0_1', with_audio=True)
        self.assertIn('-c:a', cmd_audio)
        self.assertNotIn('-an', cmd_audio)
        # 有音轨老师流必须使用更大的 probesize / analyzeduration，避免首帧关键帧撑满 64KB 漏探测音轨
        p_no = int(cmd_no_audio[cmd_no_audio.index('-probesize') + 1])
        p_au = int(cmd_audio[cmd_audio.index('-probesize') + 1])
        a_no = int(cmd_no_audio[cmd_no_audio.index('-analyzeduration') + 1])
        a_au = int(cmd_audio[cmd_audio.index('-analyzeduration') + 1])
        self.assertGreaterEqual(p_au, 262144)
        self.assertGreater(p_au, p_no)
        self.assertGreaterEqual(a_au, 800000)
        self.assertGreater(a_au, a_no)

    def test_ssrf_allowlist(self):
        self.assertTrue(streamhub.is_allowed_stream_url('rtmp://172.31.241.177/live/sid_4_1'))
        self.assertTrue(streamhub.is_allowed_stream_url('http://172.31.241.177:81/live/sid_4_1.m3u8'))
        self.assertTrue(streamhub.is_allowed_stream_url('https://live.hfut.edu.cn/a.m3u8'))
        self.assertTrue(streamhub.is_allowed_stream_url('http://10.0.0.5/live/a.m3u8', extra_hosts={'10.0.0.5'}))
        self.assertFalse(streamhub.is_allowed_stream_url('http://127.0.0.1:8765/api/state'))
        self.assertFalse(streamhub.is_allowed_stream_url('http://localhost/secret'))
        self.assertFalse(streamhub.is_allowed_stream_url('http://169.254.169.254/latest/meta-data'))
        self.assertFalse(streamhub.is_allowed_stream_url('file:///C:/Windows/win.ini'))
        self.assertFalse(streamhub.is_allowed_stream_url('http://evil.example.com/a.m3u8'))

    def test_rewrite_hls_playlist(self):
        m3u8 = (
            '#EXTM3U\n'
            '#EXT-X-VERSION:3\n'
            '#EXT-X-KEY:METHOD=AES-128,URI="key.bin"\n'
            '#EXTINF:4.0,\n'
            'seg_001.ts\n'
            '#EXTINF:4.0,\n'
            '/live/seg_002.ts\n'
        )
        out = streamhub.rewrite_hls_playlist(m3u8, 'http://172.31.241.177:81/live/abc_4_1.m3u8')
        self.assertIn('/api/live/hls?url=http%3A%2F%2F172.31.241.177%3A81%2Flive%2Fkey.bin', out)
        self.assertIn('/api/live/hls?url=http%3A%2F%2F172.31.241.177%3A81%2Flive%2Fseg_001.ts', out)
        self.assertIn('/api/live/hls?url=http%3A%2F%2F172.31.241.177%3A81%2Flive%2Fseg_002.ts', out)

    def test_single_instance_per_channel_and_max_cap(self):
        spawned: list[_FakeProc] = []

        def fake_spawn(cmd, **kw):
            p = _FakeProc()
            spawned.append(p)
            return p

        hub = streamhub.StreamHub(max_streams=2, ffmpeg_finder=lambda: 'ffmpeg.exe', spawner=fake_spawn)
        s1 = hub.open_flv('ppt', 'rtmp://172.31.241.177/live/a_4_1')
        s2 = hub.open_flv('ppt', 'rtmp://172.31.241.177/live/b_4_1')
        self.assertTrue(spawned[0].terminated)
        self.assertEqual(hub.snapshot()['activeCount'], 1)

        s3 = hub.open_flv('teacher', 'rtmp://172.31.241.177/live/b_0_1', with_audio=True)
        self.assertEqual(hub.snapshot()['activeCount'], 2)

        # 超出 max_streams=2 时自动淘汰最老通道
        s4 = hub.open_flv('student', 'rtmp://172.31.241.177/live/b_2_1')
        self.assertEqual(hub.snapshot()['activeCount'], 2)
        self.assertTrue(spawned[1].terminated)

        chunks = list(s4.iter_chunks())
        self.assertEqual(b''.join(chunks), b'FLV\x01\x05')
        s4.close()
        s3.close()
        self.assertEqual(hub.snapshot()['activeCount'], 0)
        self.assertIsNotNone(s1)
        self.assertIsNotNone(s2)

    def test_yktqr_prefers_zxing_and_falls_back_cleanly(self):
        import yktqr
        orig_zx = yktqr._decode_zxing
        orig_cv = yktqr._decode_cv2
        orig_an = yktqr._decode_android
        try:
            yktqr._decode_zxing = lambda buf: ['https://changjiang.yuketang.cn/v2/qr/zx']
            yktqr._decode_cv2 = lambda buf, scale=1.0: ['https://changjiang.yuketang.cn/v2/qr/cv']
            yktqr._decode_android = lambda buf: ['https://changjiang.yuketang.cn/v2/qr/an']
            self.assertEqual(yktqr.decode_bytes(b'fake'), ['https://changjiang.yuketang.cn/v2/qr/zx'])

            yktqr._decode_zxing = lambda buf: []
            self.assertEqual(yktqr.decode_bytes(b'fake'), ['https://changjiang.yuketang.cn/v2/qr/cv'])

            yktqr._decode_cv2 = lambda buf, scale=1.0: []
            self.assertEqual(yktqr.decode_bytes(b'fake'), ['https://changjiang.yuketang.cn/v2/qr/an'])
        finally:
            yktqr._decode_zxing = orig_zx
            yktqr._decode_cv2 = orig_cv
            yktqr._decode_android = orig_an

    def test_campus_lan_hls_rewrite_and_allowlist(self):
        base = 'http://172.31.241.177:81/live/abc_4_1.m3u8'
        self.assertTrue(streamhub.is_allowed_stream_url(base))
        m3u8 = '#EXTM3U\n#EXTINF:4.0,\nseg_001.ts\n'
        rewritten = streamhub.rewrite_hls_playlist(m3u8, base)
        self.assertIn('/api/live/hls?url=http%3A%2F%2F172.31.241.177%3A81%2Flive%2Fseg_001.ts', rewritten)

    def test_yktqr_decode_video_file_android_bridge(self):
        import yktqr
        orig_java = yktqr._java_decoder

        class _FakeJava:
            @staticmethod
            def decodeVideoFile(path):
                return ['https://mobilelearn.chaoxing.com/widget/sign/e?id=999&c=1&enc=deadbeef']

        try:
            yktqr._java_decoder = lambda: None
            r0 = yktqr.decode_video_file('dummy.ts', hosts=yktqr.CX_HOSTS, label='学习通')
            self.assertFalse(r0['ok'])

            yktqr._java_decoder = lambda: _FakeJava()
            r1 = yktqr.decode_video_file('dummy.ts', hosts=yktqr.CX_HOSTS, label='学习通')
            self.assertTrue(r1['ok'])
            self.assertEqual(len(r1['urls']), 1)
            self.assertIn('enc=deadbeef', r1['urls'][0])
        finally:
            yktqr._java_decoder = orig_java


if __name__ == '__main__':
    unittest.main()
