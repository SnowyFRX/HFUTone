"""rtmp2flv.py 单测：AMF0 编解码、RTMP 1.0 握手与分块解复、无损 FLV 封装、Aggregate 拆包、H.264 关键帧抽取与 StreamHub/yktqr 集成。"""
from __future__ import annotations

import socket
import struct
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import rtmp2flv  # noqa: E402
import streamhub  # noqa: E402
import yktqr  # noqa: E402


def _make_avcc(sps: bytes, pps: bytes) -> bytes:
    return (
        b'\x01\x64\x00\x1f\xff'                                # configVersion=1, profile/compat/level, lengthSizeMinusOne=3 (4B)
        + bytes([0xE1]) + struct.pack('>H', len(sps)) + sps
        + bytes([0x01]) + struct.pack('>H', len(pps)) + pps
    )


def _send_chunked(sock: socket.socket, csid: int, msg_type: int, payload: bytes,
                  *, ts: int = 0, sid: int = 0, chunk_size: int = 128) -> None:
    n = len(payload)
    ext = ts >= 0xFFFFFF
    ts_hdr = 0xFFFFFF if ext else ts
    hdr = bytearray([
        csid & 0x3F,
        (ts_hdr >> 16) & 0xFF, (ts_hdr >> 8) & 0xFF, ts_hdr & 0xFF,
        (n >> 16) & 0xFF, (n >> 8) & 0xFF, n & 0xFF,
        msg_type & 0xFF,
    ])
    hdr.extend(struct.pack('<I', sid))
    if ext:
        hdr.extend(struct.pack('>I', ts))
    first = min(chunk_size, n)
    out = bytearray(hdr)
    out.extend(payload[:first])
    pos = first
    while pos < n:
        out.append(0xC0 | (csid & 0x3F))
        if ext:
            out.extend(struct.pack('>I', ts))
        end = min(pos + chunk_size, n)
        out.extend(payload[pos:end])
        pos = end
    sock.sendall(bytes(out))


def _read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError('mock server eof')
        buf.extend(chunk)
    return bytes(buf)


def _read_rtmp_cmd(sock: socket.socket, chunk_size_box: list[int]) -> list:
    """极简服务端读客户端命令（用于本机回环单测）。"""
    while True:
        b0 = _read_exact(sock, 1)[0]
        fmt = (b0 >> 6) & 0x03
        csid = b0 & 0x3F
        if fmt != 0:
            raise RuntimeError(f'unexpected fmt {fmt} in test')
        hdr = _read_exact(sock, 11)
        length = (hdr[3] << 16) | (hdr[4] << 8) | hdr[5]
        mtype = hdr[6]
        body = bytearray()
        while len(body) < length:
            need = min(chunk_size_box[0], length - len(body))
            body.extend(_read_exact(sock, need))
            if len(body) < length:
                _read_exact(sock, 1)                           # fmt=3 cont header
        if mtype == rtmp2flv.MSG_SET_CHUNK_SIZE:
            chunk_size_box[0] = struct.unpack('>I', body[:4])[0]
            continue
        if mtype in (rtmp2flv.MSG_WINDOW_ACK_SIZE, rtmp2flv.MSG_USER_CONTROL, rtmp2flv.MSG_ACK):
            continue
        if mtype == rtmp2flv.MSG_CMD_AMF0:
            return rtmp2flv.amf0_decode_all(bytes(body))


class _MockRtmpServer:
    """本机回环 RTMP 1.0 模拟服务器：完整走通握手 + connect/createStream/play + 音视频/Aggregate 推流。"""

    def __init__(self, *, use_aggregate: bool = False,
                 p_first: bool = False, early_audio: bool = False) -> None:
        self.use_aggregate = use_aggregate
        self.p_first = p_first
        self.early_audio = early_audio
        self.received_cmds: list[list] = []
        self.got_ping_resp = False
        self.sps = b'\x67\x64\x00\x1f\xac\xd9\x40\x78\x02\x27\xe5\xc0\x44\x00\x00\x03'
        self.pps = b'\x68\xee\x3c\xb0'
        self.idr_nalu = b'\x65\x88\x84\x00\x33' + (b'\xab' * 200)
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(('127.0.0.1', 0))
        self.port = self._srv.getsockname()[1]
        self._srv.listen(4)
        self._stop = False
        self._th = threading.Thread(target=self._serve, daemon=True)
        self._th.start()

    @property
    def url(self) -> str:
        return f'rtmp://127.0.0.1:{self.port}/live/room101_4_1?token=abc'

    def close(self) -> None:
        self._stop = True
        try:
            self._srv.close()
        except OSError:
            pass
        self._th.join(timeout=1.5)

    def _serve(self) -> None:
        self._srv.settimeout(3.0)
        while not self._stop:
            try:
                conn, _ = self._srv.accept()
            except OSError:
                break
            try:
                self._handle(conn)
            except Exception:                                  # noqa: BLE001
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(3.0)
        # 1) RTMP 1.0 握手
        c0 = _read_exact(conn, 1)
        assert c0 == b'\x03'
        c1 = _read_exact(conn, rtmp2flv.HANDSHAKE_SIZE)
        s1 = b'\x00' * 8 + b'\x5a' * (rtmp2flv.HANDSHAKE_SIZE - 8)
        conn.sendall(b'\x03' + s1 + c1)
        c2 = _read_exact(conn, rtmp2flv.HANDSHAKE_SIZE)
        assert c2 == s1

        chunk_box = [128]
        # 2) connect
        cmd1 = _read_rtmp_cmd(conn, chunk_box)
        self.received_cmds.append(cmd1)
        assert cmd1[0] == 'connect'
        _send_chunked(conn, 2, rtmp2flv.MSG_WINDOW_ACK_SIZE, struct.pack('>I', 2500000))
        _send_chunked(conn, 2, rtmp2flv.MSG_SET_CHUNK_SIZE, struct.pack('>I', 256))
        _send_chunked(
            conn, 3, rtmp2flv.MSG_CMD_AMF0,
            rtmp2flv.amf0_encode('_result') + rtmp2flv.amf0_encode(1)
            + rtmp2flv.amf0_encode({'fmsVer': 'FMS/3,0'}) + rtmp2flv.amf0_encode({'code': 'NetConnection.Connect.Success'}),
            chunk_size=256,
        )

        # 3) createStream
        cmd2 = _read_rtmp_cmd(conn, chunk_box)
        self.received_cmds.append(cmd2)
        assert cmd2[0] == 'createStream'
        _send_chunked(
            conn, 3, rtmp2flv.MSG_CMD_AMF0,
            rtmp2flv.amf0_encode('_result') + rtmp2flv.amf0_encode(2)
            + rtmp2flv.amf0_encode(None) + rtmp2flv.amf0_encode(1),
            chunk_size=256,
        )

        # 4) play
        cmd3 = _read_rtmp_cmd(conn, chunk_box)
        self.received_cmds.append(cmd3)
        assert cmd3[0] == 'play'

        # 发一次 PingRequest 验证客户端自动回 PingResponse 不阻塞
        _send_chunked(conn, 2, rtmp2flv.MSG_USER_CONTROL, struct.pack('>HI', rtmp2flv.UC_PING_REQUEST, 12345), chunk_size=256)

        # 发 onMetaData（带 @setDataFrame 前缀）
        meta = (
            rtmp2flv.amf0_encode('@setDataFrame')
            + rtmp2flv.amf0_encode('onMetaData')
            + rtmp2flv.amf0_encode({'width': 1920, 'height': 1080})
        )
        _send_chunked(conn, 4, rtmp2flv.MSG_DATA_AMF0, meta, ts=0, sid=1, chunk_size=256)

        # 发 AVC Sequence Header (SPS/PPS)
        seq_payload = b'\x17\x00\x00\x00\x00' + _make_avcc(self.sps, self.pps)
        _send_chunked(conn, 6, rtmp2flv.MSG_VIDEO, seq_payload, ts=50000, sid=1, chunk_size=256)

        # 发 AAC Sequence Header + 1 帧音频
        aac_seq = b'\xaf\x00\x12\x10'
        aac_raw = b'\xaf\x01\xde\xad\xbe\xef'
        # 发 H.264 IDR 关键帧（高起始时间戳 50040，测试零基对齐与跨 256B 分块）
        idr_payload = b'\x17\x01\x00\x00\x00' + struct.pack('>I', len(self.idr_nalu)) + self.idr_nalu
        p_nalu = b'\x41\x9a\x01\x02\x03'
        p_payload = b'\x27\x01\x00\x00\x00' + struct.pack('>I', len(p_nalu)) + p_nalu

        if self.use_aggregate:
            if self.p_first or self.early_audio:
                raise ValueError('aggregate 模式不支持 p_first/early_audio')
            agg = (
                rtmp2flv.flv_tag(rtmp2flv.MSG_VIDEO, 50040, idr_payload)
                + rtmp2flv.flv_tag(rtmp2flv.MSG_AUDIO, 50040, aac_raw)
                + rtmp2flv.flv_tag(rtmp2flv.MSG_VIDEO, 50080, p_payload)
            )
            _send_chunked(conn, 6, rtmp2flv.MSG_AGGREGATE, agg, ts=50040, sid=1, chunk_size=256)
        else:
            _send_chunked(conn, 5, rtmp2flv.MSG_AUDIO, aac_seq, ts=50000, sid=1, chunk_size=256)
            if self.p_first:
                # 中途加入：先推半路 P 帧（早于首个关键帧），随后才来 IDR
                _send_chunked(conn, 6, rtmp2flv.MSG_VIDEO, p_payload, ts=50020, sid=1, chunk_size=256)
            if self.early_audio:
                # 音频包时间戳早于首个关键帧，且关键帧后还有一帧正常音频
                _send_chunked(conn, 5, rtmp2flv.MSG_AUDIO, aac_raw, ts=50030, sid=1, chunk_size=256)
            _send_chunked(conn, 6, rtmp2flv.MSG_VIDEO, idr_payload, ts=50040, sid=1, chunk_size=256)
            _send_chunked(conn, 5, rtmp2flv.MSG_AUDIO, aac_raw,
                          ts=50060 if self.early_audio else 50040, sid=1, chunk_size=256)
            _send_chunked(conn, 6, rtmp2flv.MSG_VIDEO, p_payload, ts=50080, sid=1, chunk_size=256)

        # 发 NetStream.Play.Stop 优雅收尾
        stop_cmd = (
            rtmp2flv.amf0_encode('onStatus') + rtmp2flv.amf0_encode(0)
            + rtmp2flv.amf0_encode(None) + rtmp2flv.amf0_encode({'code': 'NetStream.Play.Stop'})
        )
        _send_chunked(conn, 3, rtmp2flv.MSG_CMD_AMF0, stop_cmd, ts=50100, sid=1, chunk_size=256)
        # Windows 下若接收缓冲里还有未读的 SetBufferLength/PingResponse 就直接 close() 会发 RST 截断发送缓冲，
        # 先发 FIN 再排空接收端即可优雅收尾。
        try:
            conn.shutdown(socket.SHUT_WR)
            conn.settimeout(0.5)
            while conn.recv(4096):
                pass
        except OSError:
            pass


def _parse_flv_stream(raw: bytes) -> tuple[int, list[tuple[int, int, bytes]]]:
    assert raw[:4] == b'FLV\x01'
    flags = raw[4]
    header_len = struct.unpack('>I', raw[5:9])[0]
    assert header_len == 9
    assert struct.unpack('>I', raw[9:13])[0] == 0
    pos = 13
    tags: list[tuple[int, int, bytes]] = []
    while pos + 11 <= len(raw):
        ttype = raw[pos]
        sz = (raw[pos + 1] << 16) | (raw[pos + 2] << 8) | raw[pos + 3]
        ts = ((raw[pos + 4] << 16) | (raw[pos + 5] << 8) | raw[pos + 6]) | (raw[pos + 7] << 24)
        body = raw[pos + 11:pos + 11 + sz]
        prev_sz = struct.unpack('>I', raw[pos + 11 + sz:pos + 15 + sz])[0]
        assert prev_sz == 11 + sz
        tags.append((ttype, ts, body))
        pos += 15 + sz
    assert pos == len(raw)
    return flags, tags


class Rtmp2FlvTest(unittest.TestCase):
    def test_amf0_roundtrip(self):
        encoded = b''.join([
            rtmp2flv.amf0_encode('connect'),
            rtmp2flv.amf0_encode(1.5),
            rtmp2flv.amf0_encode(True),
            rtmp2flv.amf0_encode(None),
            rtmp2flv.amf0_encode({'app': 'live', 'code': 200, 'ok': False}),
        ])
        decoded = rtmp2flv.amf0_decode_all(encoded)
        self.assertEqual(decoded[0], 'connect')
        self.assertAlmostEqual(decoded[1], 1.5)
        self.assertIs(decoded[2], True)
        self.assertIsNone(decoded[3])
        self.assertEqual(decoded[4], {'app': 'live', 'code': 200.0, 'ok': False})

    def test_parse_rtmp_url(self):
        info = rtmp2flv.parse_rtmp_url('rtmp://172.31.241.177/live/abc_4_1?auth=xyz')
        self.assertEqual(info['host'], '172.31.241.177')
        self.assertEqual(info['port'], 1935)
        self.assertEqual(info['app'], 'live')
        self.assertEqual(info['stream'], 'abc_4_1?auth=xyz')
        self.assertEqual(info['tc_url'], 'rtmp://172.31.241.177/live')
        self.assertFalse(info['use_tls'])

        tls_info = rtmp2flv.parse_rtmp_url('rtmps://live.hfut.edu.cn:8443/app/ch/1')
        self.assertTrue(tls_info['use_tls'])
        self.assertEqual(tls_info['port'], 8443)
        self.assertEqual(tls_info['app'], 'app')
        self.assertEqual(tls_info['stream'], 'ch/1')

    def test_flv_remux_strips_audio_and_rebases_timestamps(self):
        srv = _MockRtmpServer(use_aggregate=False)
        try:
            raw_no_audio = b''.join(rtmp2flv.iter_flv_chunks(srv.url, with_audio=False))
            flags, tags = _parse_flv_stream(raw_no_audio)
            self.assertEqual(flags, 0x01)                      # 仅视频
            types = [t[0] for t in tags]
            self.assertNotIn(rtmp2flv.MSG_AUDIO, types)
            self.assertIn(rtmp2flv.MSG_DATA_AMF0, types)
            self.assertIn(rtmp2flv.MSG_VIDEO, types)
            # @setDataFrame 前缀已剥离
            meta_tag = [t for t in tags if t[0] == rtmp2flv.MSG_DATA_AMF0][0]
            self.assertEqual(rtmp2flv.amf0_decode_all(meta_tag[2])[0], 'onMetaData')
            # 视频时间戳零基对齐：SeqHdr=0, IDR=0, P=40
            v_ts = [t[1] for t in tags if t[0] == rtmp2flv.MSG_VIDEO]
            self.assertEqual(v_ts, [0, 0, 40])

            raw_with_audio = b''.join(rtmp2flv.iter_flv_chunks(srv.url, with_audio=True))
            flags_a, tags_a = _parse_flv_stream(raw_with_audio)
            self.assertEqual(flags_a, 0x05)                    # 视频 + 音频
            self.assertIn(rtmp2flv.MSG_AUDIO, [t[0] for t in tags_a])
        finally:
            srv.close()

    def test_aggregate_message_unpacking(self):
        srv = _MockRtmpServer(use_aggregate=True)
        try:
            raw = b''.join(rtmp2flv.iter_flv_chunks(srv.url, with_audio=True))
            flags, tags = _parse_flv_stream(raw)
            self.assertEqual(flags, 0x05)
            v_tags = [t for t in tags if t[0] == rtmp2flv.MSG_VIDEO]
            a_tags = [t for t in tags if t[0] == rtmp2flv.MSG_AUDIO]
            self.assertEqual(len(v_tags), 3)                   # SeqHdr + IDR + P
            self.assertEqual(len(a_tags), 1)
            self.assertEqual([t[1] for t in v_tags], [0, 0, 40])
        finally:
            srv.close()

    def test_flv_drops_p_frames_until_first_keyframe(self):
        """中途加入先收到 P 帧时必须丢弃，首个视频媒体帧必须是关键帧且 ts=0。"""
        srv = _MockRtmpServer(use_aggregate=False, p_first=True)
        try:
            raw = b''.join(rtmp2flv.iter_flv_chunks(srv.url, with_audio=False))
            _flags, tags = _parse_flv_stream(raw)
            v_tags = [t for t in tags if t[0] == rtmp2flv.MSG_VIDEO]
            # SeqHdr(0) + 首个关键帧(0) + 关键帧后的 P(40)；半路 P(50020) 必须被丢弃
            self.assertEqual([t[1] for t in v_tags], [0, 0, 40])
            media = [t for t in v_tags if t[2][1] != 0]
            self.assertEqual((media[0][2][0] >> 4) & 0x0F, 1)
            self.assertEqual(media[0][1], 0)
        finally:
            srv.close()

    def test_flv_drops_audio_earlier_than_first_keyframe(self):
        """早于首个关键帧的音频包直接丢弃，不能钳成 0 制造乱序时间戳。"""
        srv = _MockRtmpServer(use_aggregate=False, p_first=True, early_audio=True)
        try:
            raw = b''.join(rtmp2flv.iter_flv_chunks(srv.url, with_audio=True))
            _flags, tags = _parse_flv_stream(raw)
            v_media = [t for t in tags if t[0] == rtmp2flv.MSG_VIDEO and t[2][1] != 0]
            a_tags = [t for t in tags if t[0] == rtmp2flv.MSG_AUDIO]
            # 音频 SeqHdr(0) + 关键帧后的音频(20)；早于关键帧的 50030 被丢弃
            self.assertEqual([t[1] for t in a_tags], [0, 20])
            self.assertEqual([t[1] for t in v_media], [0, 40])
            self.assertTrue(all(0 <= t[1] <= 100 for t in tags))
        finally:
            srv.close()

    def test_flv_keyframe_wait_timeout(self):
        """一直等不到首个关键帧时抛 TimeoutError，避免连接无限挂起。"""
        srv = _MockRtmpServer(use_aggregate=False, p_first=True)
        try:
            with self.assertRaises(TimeoutError):
                b''.join(rtmp2flv.iter_flv_chunks(
                    srv.url, with_audio=False, first_keyframe_timeout=0.0))
        finally:
            srv.close()

    def test_flv_audio_only_stream_times_out_with_audio_disabled(self):
        """只有音频的源 + with_audio=False：音频被剔除也必须照常计时超时，不能无限循环。"""
        class _AudioOnlyClient:
            def __init__(self):
                self.closed = False

            def iter_media_messages(self):
                for i in range(200):
                    time.sleep(0.02)
                    yield rtmp2flv.MSG_AUDIO, 1000 + i * 20, b'\xaf\x01\xde\xad'

            def close(self):
                self.closed = True

        client = _AudioOnlyClient()
        gen = rtmp2flv.iter_flv_from_client(
            client, with_audio=False, first_keyframe_timeout=0.12)
        self.assertEqual(next(gen), rtmp2flv.flv_header(has_video=True, has_audio=False))
        with self.assertRaises(TimeoutError):
            for _ in gen:
                pass
        self.assertTrue(client.closed)

    def test_grab_h264_keyframe_extracts_annex_b(self):
        srv = _MockRtmpServer(use_aggregate=False)
        try:
            kf = rtmp2flv.grab_h264_keyframe(srv.url, timeout=3.0)
            self.assertIsNotNone(kf)
            self.assertEqual(kf['width'], 1920)
            self.assertEqual(kf['height'], 1080)
            self.assertEqual(kf['sps'], b'\x00\x00\x00\x01' + srv.sps)
            self.assertEqual(kf['pps'], b'\x00\x00\x00\x01' + srv.pps)
            self.assertEqual(kf['idr'], b'\x00\x00\x00\x01' + srv.idr_nalu)
        finally:
            srv.close()

    def test_iter_h264_keyframes_single_connection(self):
        srv = _MockRtmpServer(use_aggregate=False)
        try:
            kfs = list(rtmp2flv.iter_h264_keyframes(srv.url, min_interval=0.0, connect_timeout=3.0, rw_timeout=3.0))
            self.assertEqual(len(kfs), 1)
            self.assertEqual(kfs[0]['width'], 1920)
            self.assertEqual(kfs[0]['height'], 1080)
            self.assertEqual(kfs[0]['idr'], b'\x00\x00\x00\x01' + srv.idr_nalu)
        finally:
            srv.close()

    def test_streamhub_uses_pure_rtmp_when_no_ffmpeg(self):
        srv = _MockRtmpServer(use_aggregate=False)
        try:
            hub = streamhub.StreamHub(max_streams=2, ffmpeg_finder=lambda: None)
            self.assertFalse(hub.has_ffmpeg())
            self.assertTrue(hub.can_flv(srv.url))
            self.assertFalse(hub.can_flv('http://172.31.241.177:81/live/a.m3u8'))
            snap0 = hub.snapshot()
            self.assertTrue(snap0['canFlv'])
            self.assertEqual(snap0['flvBackend'], 'rtmp2flv')

            sess = hub.open_flv('ppt', srv.url, with_audio=False)
            self.assertIsInstance(sess, streamhub.PureRtmpFlvSession)
            data = b''.join(sess.iter_chunks())
            flags, tags = _parse_flv_stream(data)
            self.assertEqual(flags, 0x01)
            self.assertGreaterEqual(len(tags), 3)
            sess.close()
            self.assertEqual(hub.snapshot()['activeCount'], 0)
        finally:
            srv.close()

    def test_flv_remux_buffers_keyframe_until_late_aac_seq_header(self):
        """老师流首帧关键帧先于 AAC AudioSpecificConfig 到达时，必须先吐 AAC Sequence Header 再吐关键帧。"""
        avc_seq = b'\x17\x00\x00\x00\x00\x01\x42\x00\x1f\xff\xe1\x00\x04\x67\x42\x00\x1f\x01\x00\x04\x68\xce\x3c\x80'
        idr = b'\x17\x01\x00\x00\x00' + struct.pack('>I', 5) + b'\x65\x88\x84\x21\xa0'
        aac_seq = b'\xaf\x00\x12\x10'
        aac_raw = b'\xaf\x01\x21\x10\x04\x60'

        class _LateAudioClient:
            def iter_media_messages(self):
                yield (rtmp2flv.MSG_VIDEO, 50000, avc_seq)
                yield (rtmp2flv.MSG_VIDEO, 50040, idr)       # 关键帧先到
                yield (rtmp2flv.MSG_AUDIO, 50045, aac_seq)   # AAC Sequence Header 晚到
                yield (rtmp2flv.MSG_AUDIO, 50060, aac_raw)

            def close(self):
                pass

        raw = b''.join(rtmp2flv.iter_flv_from_client(_LateAudioClient(), with_audio=True))
        flags, tags = _parse_flv_stream(raw)
        self.assertEqual(flags, 0x05)
        # 顺序必须是：video_seq(0) -> audio_seq(0) -> idr(0) -> audio_raw(20)
        self.assertEqual(len(tags), 4)
        self.assertEqual((tags[0][0], tags[0][1], tags[0][2][:2]), (rtmp2flv.MSG_VIDEO, 0, b'\x17\x00'))
        self.assertEqual((tags[1][0], tags[1][1], tags[1][2][:2]), (rtmp2flv.MSG_AUDIO, 0, b'\xaf\x00'))
        self.assertEqual((tags[2][0], tags[2][1], tags[2][2][:2]), (rtmp2flv.MSG_VIDEO, 0, b'\x17\x01'))
        self.assertEqual((tags[3][0], tags[3][1], tags[3][2][:2]), (rtmp2flv.MSG_AUDIO, 20, b'\xaf\x01'))

    def test_flv_remux_flushes_buffered_keyframe_after_timeout_without_audio_seq(self):
        """有音轨流始终等不到 AAC Sequence Header 时，缓存关键帧最多等 0.6s 必须放行，不得卡死首帧。"""
        avc_seq = b'\x17\x00\x00\x00\x00' + _make_avcc(b'\x67\x42\x00\x1f', b'\x68\xce\x3c\x80')
        idr = b'\x17\x01\x00\x00\x00' + struct.pack('>I', 5) + b'\x65\x88\x84\x21\xa0'
        aac_raw = b'\xaf\x01\x21\x10\x04\x60'

        class _NoSeqClient:
            def iter_media_messages(self):
                yield (rtmp2flv.MSG_VIDEO, 50000, avc_seq)
                yield (rtmp2flv.MSG_VIDEO, 50040, idr)
                yield (rtmp2flv.MSG_AUDIO, 50060, aac_raw)

            def close(self):
                pass

        # monotonic 调用顺序：wait_t0 -> avc_seq 超时检查 -> 关键帧记 pending_t0 -> aac_raw 判定超过 0.6s
        with mock.patch.object(rtmp2flv.time, 'monotonic', side_effect=[0.0, 0.1, 10.0, 10.7]):
            raw = b''.join(rtmp2flv.iter_flv_from_client(_NoSeqClient(), with_audio=True))
        flags, tags = _parse_flv_stream(raw)
        self.assertEqual(flags, 0x05)
        self.assertEqual([(t[0], t[1], t[2][:2]) for t in tags], [
            (rtmp2flv.MSG_VIDEO, 0, b'\x17\x00'),
            (rtmp2flv.MSG_VIDEO, 0, b'\x17\x01'),
            (rtmp2flv.MSG_AUDIO, 20, b'\xaf\x01'),
        ])

    def test_flv_remux_releases_keyframe_immediately_for_non_aac_audio(self):
        """非 AAC 音轨无需 AudioSpecificConfig，关键帧不得为等 seq 白等超时。"""
        avc_seq = b'\x17\x00\x00\x00\x00' + _make_avcc(b'\x67\x42\x00\x1f', b'\x68\xce\x3c\x80')
        idr = b'\x17\x01\x00\x00\x00' + struct.pack('>I', 5) + b'\x65\x88\x84\x21\xa0'
        mp3_raw = b'\x2f\x01\x21\x10'          # soundFormat=2 (MP3)
        pframe = b'\x27\x01\x00\x00\x00' + struct.pack('>I', 5) + b'\x41\x9a\x00'

        class _Mp3Client:
            def iter_media_messages(self):
                yield (rtmp2flv.MSG_VIDEO, 50000, avc_seq)
                yield (rtmp2flv.MSG_VIDEO, 50040, idr)
                yield (rtmp2flv.MSG_AUDIO, 50050, mp3_raw)
                yield (rtmp2flv.MSG_VIDEO, 50060, pframe)

            def close(self):
                pass

        raw = b''.join(rtmp2flv.iter_flv_from_client(_Mp3Client(), with_audio=True))
        flags, tags = _parse_flv_stream(raw)
        self.assertEqual(flags, 0x05)
        self.assertEqual([(t[0], t[1], t[2][:2]) for t in tags], [
            (rtmp2flv.MSG_VIDEO, 0, b'\x17\x00'),
            (rtmp2flv.MSG_VIDEO, 0, b'\x17\x01'),
            (rtmp2flv.MSG_AUDIO, 10, b'\x2f\x01'),
            (rtmp2flv.MSG_VIDEO, 20, b'\x27\x01'),
        ])

    def test_yktqr_decode_h264_keyframe_bridge(self):
        orig_java = yktqr._java_decoder

        class _FakeJavaOk:
            @staticmethod
            def decodeH264Keyframe(sps, pps, idr, w, h):
                return ['https://changjiang.yuketang.cn/api/v3/lesson/check-in/dynamic-qr-code?t=1']

        class _FakeJavaNone:
            @staticmethod
            def decodeH264Keyframe(sps, pps, idr, w, h):
                return None

        try:
            yktqr._java_decoder = lambda: _FakeJavaOk()
            r1 = yktqr.decode_h264_keyframe(b'\x00\x00\x00\x01\x67', b'\x00\x00\x00\x01\x68', b'\x00\x00\x00\x01\x65',
                                            1920, 1080, hosts=yktqr.YKT_HOSTS, label='雨课堂')
            self.assertTrue(r1['ok'])
            self.assertEqual(len(r1['urls']), 1)

            yktqr._java_decoder = lambda: _FakeJavaNone()
            r2 = yktqr.decode_h264_keyframe(b'\x00\x00\x00\x01\x67', b'\x00\x00\x00\x01\x68', b'\x00\x00\x00\x01\x65',
                                            1920, 1080, hosts=yktqr.YKT_HOSTS, label='雨课堂')
            self.assertFalse(r2['ok'])
            self.assertTrue(r2.get('codecError'))
        finally:
            yktqr._java_decoder = orig_java


if __name__ == '__main__':
    unittest.main()
