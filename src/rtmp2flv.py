"""rtmp2flv.py —— 纯 Python 标准库 RTMP 1.0 → HTTP-FLV 无损转发器与 H.264 关键帧抽取器。

为什么需要它：
  1. 桌面端有 ffmpeg，可以 `ffmpeg -c:v copy -f flv pipe:1` 直连校内 RTMP（1~2s 延迟）；
  2. 安卓端 APK 不打包 ffmpeg（否则暴涨 25~40MB），只能退回 HLS 切片（10~18s 延迟），
     且后台自动截码等 `.ts` 落盘天然慢 5~8 秒，追雨课堂 5 秒动态码很吃力；
  3. RTMP 协议承载的音视频消息本身就是 FLV Tag（Video=9 / Audio=8 / Script=18），
     无损转封装为 HTTP-FLV 只需要标准库 socket + struct，零编解码、零原生库、0 KB 体积增长；
  4. 同一条 RTMP 连接还能直接抽取 H.264 的 SPS/PPS + 首个 IDR 关键帧，交给安卓原生
     MediaCodec 硬解成 YUV 亮度面送 ZXing 识码，彻底摆脱 HLS `.ts` 分片延迟。
"""
from __future__ import annotations

import os
import socket
import ssl
import struct
import threading
import time
import urllib.parse
import zlib
from typing import Any, Iterator

# RTMP 消息类型常量
MSG_SET_CHUNK_SIZE = 1
MSG_ABORT = 2
MSG_ACK = 3
MSG_USER_CONTROL = 4
MSG_WINDOW_ACK_SIZE = 5
MSG_SET_PEER_BW = 6
MSG_AUDIO = 8
MSG_VIDEO = 9
MSG_DATA_AMF3 = 15
MSG_DATA_AMF0 = 18
MSG_CMD_AMF3 = 17
MSG_CMD_AMF0 = 20
MSG_AGGREGATE = 22

# User Control Event 类型
UC_STREAM_BEGIN = 0
UC_SET_BUFFER_LENGTH = 3
UC_PING_REQUEST = 6
UC_PING_RESPONSE = 7

# 默认安全上限，防止畸形包导致 OOM
DEFAULT_CHUNK_SIZE = 128
MAX_CHUNK_SIZE = 16 * 1024 * 1024
MAX_MESSAGE_SIZE = 8 * 1024 * 1024
HANDSHAKE_SIZE = 1536


# ==================================================================== AMF0 编解码

def amf0_encode_number(val: float) -> bytes:
    return b'\x00' + struct.pack('>d', float(val))


def amf0_encode_bool(val: bool) -> bytes:
    return b'\x01' + (b'\x01' if val else b'\x00')


def amf0_encode_string(val: str) -> bytes:
    raw = val.encode('utf-8')
    if len(raw) <= 0xFFFF:
        return b'\x02' + struct.pack('>H', len(raw)) + raw
    return b'\x0c' + struct.pack('>I', len(raw)) + raw


def amf0_encode_null() -> bytes:
    return b'\x05'


def amf0_encode_object(props: dict[str, Any]) -> bytes:
    parts = [b'\x03']
    for k, v in props.items():
        kb = str(k).encode('utf-8')
        parts.append(struct.pack('>H', len(kb)) + kb)
        parts.append(amf0_encode(v))
    parts.append(b'\x00\x00\x09')
    return b''.join(parts)


def amf0_encode(val: Any) -> bytes:
    if val is None:
        return amf0_encode_null()
    if isinstance(val, bool):
        return amf0_encode_bool(val)
    if isinstance(val, (int, float)):
        return amf0_encode_number(val)
    if isinstance(val, str):
        return amf0_encode_string(val)
    if isinstance(val, dict):
        return amf0_encode_object(val)
    raise TypeError(f'Unsupported AMF0 type: {type(val)!r}')


def _amf0_decode_one(buf: bytes, pos: int) -> tuple[Any, int]:
    if pos >= len(buf):
        raise ValueError('AMF0 unexpected EOF')
    marker = buf[pos]
    pos += 1
    if marker == 0x00:                                         # Number
        if pos + 8 > len(buf):
            raise ValueError('AMF0 number truncated')
        val = struct.unpack('>d', buf[pos:pos + 8])[0]
        return val, pos + 8
    if marker == 0x01:                                         # Boolean
        if pos + 1 > len(buf):
            raise ValueError('AMF0 boolean truncated')
        return bool(buf[pos]), pos + 1
    if marker == 0x02:                                         # String
        if pos + 2 > len(buf):
            raise ValueError('AMF0 string length truncated')
        n = struct.unpack('>H', buf[pos:pos + 2])[0]
        pos += 2
        if pos + n > len(buf):
            raise ValueError('AMF0 string truncated')
        return buf[pos:pos + n].decode('utf-8', 'replace'), pos + n
    if marker == 0x03:                                         # Object
        obj: dict[str, Any] = {}
        while pos + 3 <= len(buf):
            if buf[pos:pos + 3] == b'\x00\x00\x09':
                return obj, pos + 3
            klen = struct.unpack('>H', buf[pos:pos + 2])[0]
            pos += 2
            if pos + klen > len(buf):
                raise ValueError('AMF0 object key truncated')
            key = buf[pos:pos + klen].decode('utf-8', 'replace')
            pos += klen
            val, pos = _amf0_decode_one(buf, pos)
            obj[key] = val
        return obj, len(buf)
    if marker in (0x05, 0x06):                                 # Null / Undefined
        return None, pos
    if marker == 0x08:                                         # ECMA Array
        if pos + 4 > len(buf):
            raise ValueError('AMF0 ecma array truncated')
        pos += 4                                               # associative count
        obj = {}
        while pos + 3 <= len(buf):
            if buf[pos:pos + 3] == b'\x00\x00\x09':
                return obj, pos + 3
            klen = struct.unpack('>H', buf[pos:pos + 2])[0]
            pos += 2
            if pos + klen > len(buf):
                raise ValueError('AMF0 ecma key truncated')
            key = buf[pos:pos + klen].decode('utf-8', 'replace')
            pos += klen
            val, pos = _amf0_decode_one(buf, pos)
            obj[key] = val
        return obj, len(buf)
    if marker == 0x0A:                                         # Strict Array
        if pos + 4 > len(buf):
            raise ValueError('AMF0 strict array truncated')
        count = struct.unpack('>I', buf[pos:pos + 4])[0]
        pos += 4
        arr = []
        for _ in range(min(count, 4096)):
            val, pos = _amf0_decode_one(buf, pos)
            arr.append(val)
        return arr, pos
    if marker == 0x0B:                                         # Date
        if pos + 10 > len(buf):
            raise ValueError('AMF0 date truncated')
        val = struct.unpack('>d', buf[pos:pos + 8])[0]
        return val, pos + 10
    if marker == 0x0C:                                         # Long String
        if pos + 4 > len(buf):
            raise ValueError('AMF0 long string truncated')
        n = struct.unpack('>I', buf[pos:pos + 4])[0]
        pos += 4
        if pos + n > len(buf):
            raise ValueError('AMF0 long string body truncated')
        return buf[pos:pos + n].decode('utf-8', 'replace'), pos + n
    raise ValueError(f'Unsupported AMF0 marker: 0x{marker:02x}')


def amf0_decode_all(buf: bytes) -> list[Any]:
    out: list[Any] = []
    pos = 0
    n = len(buf)
    while pos < n:
        val, pos = _amf0_decode_one(buf, pos)
        out.append(val)
    return out


# ==================================================================== URL 解析

def parse_rtmp_url(url: str) -> dict[str, Any]:
    """解析 rtmp(s)://host[:port]/app/stream[?query] -> 连接参数。"""
    s = str(url or '').strip()
    p = urllib.parse.urlsplit(s)
    scheme = (p.scheme or '').lower()
    if scheme not in ('rtmp', 'rtmps'):
        raise ValueError(f'仅支持 rtmp/rtmps 地址：{s}')
    host = p.hostname or ''
    if not host:
        raise ValueError(f'RTMP 地址缺少主机名：{s}')
    default_port = 443 if scheme == 'rtmps' else 1935
    port = int(p.port or default_port)
    path = (p.path or '').lstrip('/')
    parts = [seg for seg in path.split('/') if seg]
    if not parts:
        raise ValueError(f'RTMP 地址缺少 app/stream：{s}')
    if len(parts) == 1:
        app = parts[0]
        stream = ''
    else:
        app = parts[0]
        stream = '/'.join(parts[1:])
    if p.query:
        # 多数校内/SRS/nginx-rtmp 流鉴权参数挂在 stream 名尾部
        stream = f'{stream}?{p.query}' if stream else f'?{p.query}'
    tc_url = f'{scheme}://{host}:{port}/{app}' if p.port else f'{scheme}://{host}/{app}'
    return {
        'scheme': scheme,
        'host': host,
        'port': port,
        'app': app,
        'stream': stream,
        'tc_url': tc_url,
        'use_tls': scheme == 'rtmps',
    }


# ==================================================================== FLV 封装与 H.264 解析

def flv_header(*, has_video: bool = True, has_audio: bool = False) -> bytes:
    flags = (0x01 if has_video else 0x00) | (0x04 if has_audio else 0x00)
    return b'FLV\x01' + bytes([flags]) + struct.pack('>II', 9, 0)


def flv_tag(tag_type: int, timestamp_ms: int, payload: bytes) -> bytes:
    size = len(payload)
    ts = max(0, int(timestamp_ms)) & 0xFFFFFFFF
    ts_lo = ts & 0xFFFFFF
    ts_ext = (ts >> 24) & 0xFF
    header = bytes([
        tag_type & 0xFF,
        (size >> 16) & 0xFF, (size >> 8) & 0xFF, size & 0xFF,
        (ts_lo >> 16) & 0xFF, (ts_lo >> 8) & 0xFF, ts_lo & 0xFF,
        ts_ext,
        0, 0, 0,                                               # StreamID = 0
    ])
    prev_size = struct.pack('>I', 11 + size)
    return header + payload + prev_size


def unpack_aggregate(payload: bytes, base_ts: int) -> list[tuple[int, int, bytes]]:
    """拆解 RTMP Aggregate Message (type 22) 内嵌的多条 FLV 子 Tag。"""
    out: list[tuple[int, int, bytes]] = []
    pos = 0
    n = len(payload)
    first_ts: int | None = None
    while pos + 11 <= n:
        sub_type = payload[pos]
        sub_size = (payload[pos + 1] << 16) | (payload[pos + 2] << 8) | payload[pos + 3]
        ts_lo = (payload[pos + 4] << 16) | (payload[pos + 5] << 8) | payload[pos + 6]
        ts_ext = payload[pos + 7]
        sub_ts = ts_lo | (ts_ext << 24)
        # pos + 8..10 为 StreamID
        body_start = pos + 11
        body_end = body_start + sub_size
        if body_end > n:
            break
        if first_ts is None:
            first_ts = sub_ts
        adj_ts = base_ts + max(0, sub_ts - first_ts)
        out.append((sub_type, adj_ts, payload[body_start:body_end]))
        pos = body_end + 4                                     # 跳过 BackPointer (4 字节)
    return out


def parse_avc_decoder_config(record: bytes) -> tuple[int, list[bytes], list[bytes]]:
    """解析 AVCDecoderConfigurationRecord，返回 (nalu_len_size, sps_list, pps_list)。"""
    if len(record) < 7 or record[0] != 1:
        return 4, [], []
    nalu_len_size = (record[4] & 0x03) + 1
    num_sps = record[5] & 0x1F
    pos = 6
    sps_list: list[bytes] = []
    for _ in range(num_sps):
        if pos + 2 > len(record):
            return nalu_len_size, sps_list, []
        slen = struct.unpack('>H', record[pos:pos + 2])[0]
        pos += 2
        if pos + slen > len(record):
            return nalu_len_size, sps_list, []
        if slen > 0:
            sps_list.append(record[pos:pos + slen])
        pos += slen
    pps_list: list[bytes] = []
    if pos >= len(record):
        return nalu_len_size, sps_list, pps_list
    num_pps = record[pos]
    pos += 1
    for _ in range(num_pps):
        if pos + 2 > len(record):
            break
        plen = struct.unpack('>H', record[pos:pos + 2])[0]
        pos += 2
        if pos + plen > len(record):
            break
        if plen > 0:
            pps_list.append(record[pos:pos + plen])
        pos += plen
    return nalu_len_size, sps_list, pps_list


def avcc_to_annex_b(data: bytes, nalu_len_size: int = 4) -> tuple[bytes, bool]:
    """把 FLV/AVCC 长度前缀 NALU 序列转为 Annex-B (`00 00 00 01` 前缀)，并标记是否含 IDR(type 5)。"""
    if nalu_len_size not in (1, 2, 3, 4):
        nalu_len_size = 4
    pos = 0
    n = len(data)
    parts: list[bytes] = []
    has_idr = False
    while pos + nalu_len_size <= n:
        nalu_len = int.from_bytes(data[pos:pos + nalu_len_size], 'big')
        pos += nalu_len_size
        if nalu_len <= 0 or pos + nalu_len > n:
            break
        nalu = data[pos:pos + nalu_len]
        pos += nalu_len
        nalu_type = nalu[0] & 0x1F
        if nalu_type == 5:
            has_idr = True
        parts.append(b'\x00\x00\x00\x01' + nalu)
    return b''.join(parts), has_idr


# ==================================================================== RTMP 1.0 客户端

class _ChunkState:
    __slots__ = (
        'timestamp', 'timestamp_delta', 'msg_len', 'msg_type',
        'msg_stream_id', 'has_ext_ts', 'last_fmt', 'buf',
    )

    def __init__(self) -> None:
        self.timestamp: int = 0
        self.timestamp_delta: int = 0
        self.msg_len: int = 0
        self.msg_type: int = 0
        self.msg_stream_id: int = 0
        self.has_ext_ts: bool = False
        self.last_fmt: int = 0
        self.buf = bytearray()


class RtmpClient:
    """轻量级 RTMP 1.0 播放客户端（仅标准库），支持流式吐出 RTMP 消息与立即关闭。"""

    def __init__(self, url: str, *, connect_timeout: float = 6.0,
                 rw_timeout: float = 10.0) -> None:
        self.url = str(url or '').strip()
        self.info = parse_rtmp_url(self.url)
        self._connect_timeout = max(2.0, float(connect_timeout))
        self._rw_timeout = max(2.0, float(rw_timeout))
        self._sock: socket.socket | None = None
        self._rbuf = bytearray()
        self._rpos = 0
        self._in_chunk_size = DEFAULT_CHUNK_SIZE
        self._out_chunk_size = 4096
        self._window_ack_size = 2_500_000
        self._bytes_in = 0
        self._last_ack_sent = 0
        self._chunk_states: dict[int, _ChunkState] = {}
        self._stream_id = 1
        self._closed = False
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            sock = self._sock
            self._sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    @property
    def closed(self) -> bool:
        return self._closed

    def _read_exact(self, n: int) -> bytes:
        if n <= 0:
            return b''
        while (len(self._rbuf) - self._rpos) < n:
            if self._closed or self._sock is None:
                raise EOFError('RTMP connection closed')
            if self._rpos > 65536:
                del self._rbuf[:self._rpos]
                self._rpos = 0
            chunk = self._sock.recv(max(16384, n - (len(self._rbuf) - self._rpos)))
            if not chunk:
                raise EOFError('RTMP upstream EOF')
            self._rbuf.extend(chunk)
            self._bytes_in += len(chunk)
        start = self._rpos
        self._rpos += n
        data = bytes(self._rbuf[start:start + n])
        if self._rpos == len(self._rbuf):
            self._rbuf.clear()
            self._rpos = 0
        return data

    def _send_all(self, data: bytes) -> None:
        sock = self._sock
        if self._closed or sock is None:
            raise EOFError('RTMP connection closed')
        sock.sendall(data)

    def _handshake(self) -> None:
        # Simple RTMP 1.0 handshake: C0 (0x03) + C1 (1536B)
        c1 = struct.pack('>II', 0, 0) + os.urandom(HANDSHAKE_SIZE - 8)
        self._send_all(b'\x03' + c1)
        s0 = self._read_exact(1)
        if s0[0] != 3:
            raise RuntimeError(f'Unsupported RTMP version: {s0[0]}')
        s1 = self._read_exact(HANDSHAKE_SIZE)
        # 立即回 C2 (echo S1)，同时消费 S2
        self._send_all(s1)
        self._read_exact(HANDSHAKE_SIZE)

    def _send_message(self, csid: int, msg_type: int, payload: bytes,
                      *, msg_stream_id: int = 0, timestamp: int = 0) -> None:
        length = len(payload)
        ts = timestamp & 0xFFFFFFFF
        ext_ts = ts >= 0xFFFFFF
        ts_hdr = 0xFFFFFF if ext_ts else ts
        out = bytearray()
        # fmt=0 完整消息头
        if csid < 64:
            out.append(csid & 0x3F)
        elif csid < 320:
            out.append(0)
            out.append(csid - 64)
        else:
            out.append(1)
            v = csid - 64
            out.append(v & 0xFF)
            out.append((v >> 8) & 0xFF)
        out.extend(bytes([
            (ts_hdr >> 16) & 0xFF, (ts_hdr >> 8) & 0xFF, ts_hdr & 0xFF,
            (length >> 16) & 0xFF, (length >> 8) & 0xFF, length & 0xFF,
            msg_type & 0xFF,
        ]))
        out.extend(struct.pack('<I', msg_stream_id))
        if ext_ts:
            out.extend(struct.pack('>I', ts))

        chunk_sz = max(128, self._out_chunk_size)
        first = min(chunk_sz, length)
        out.extend(payload[:first])
        pos = first
        while pos < length:
            # fmt=3 续传块头
            if csid < 64:
                out.append(0xC0 | (csid & 0x3F))
            elif csid < 320:
                out.append(0xC0)
                out.append(csid - 64)
            else:
                out.append(0xC1)
                v = csid - 64
                out.append(v & 0xFF)
                out.append((v >> 8) & 0xFF)
            if ext_ts:
                out.extend(struct.pack('>I', ts))
            end = min(pos + chunk_sz, length)
            out.extend(payload[pos:end])
            pos = end
        self._send_all(bytes(out))

    def _send_set_chunk_size(self, size: int) -> None:
        self._out_chunk_size = max(128, min(size, MAX_CHUNK_SIZE))
        self._send_message(2, MSG_SET_CHUNK_SIZE, struct.pack('>I', self._out_chunk_size))

    def _send_window_ack_size(self, size: int) -> None:
        self._send_message(2, MSG_WINDOW_ACK_SIZE, struct.pack('>I', size))

    def _send_ack(self, seq_bytes: int) -> None:
        self._send_message(2, MSG_ACK, struct.pack('>I', seq_bytes & 0xFFFFFFFF))

    def _send_user_control(self, event_type: int, data: bytes) -> None:
        self._send_message(2, MSG_USER_CONTROL, struct.pack('>H', event_type) + data)

    def _maybe_ack(self) -> None:
        win = self._window_ack_size
        if win > 0 and (self._bytes_in - self._last_ack_sent) >= max(65536, win // 2):
            self._last_ack_sent = self._bytes_in
            try:
                self._send_ack(self._bytes_in)
            except OSError:
                pass

    def _read_message(self) -> tuple[int, int, int, bytes]:
        """读取一条完整 RTMP 消息，返回 (msg_type, timestamp_ms, msg_stream_id, payload)。"""
        while True:
            self._maybe_ack()
            b0 = self._read_exact(1)[0]
            fmt = (b0 >> 6) & 0x03
            csid = b0 & 0x3F
            if csid == 0:
                csid = 64 + self._read_exact(1)[0]
            elif csid == 1:
                ext = self._read_exact(2)
                csid = 64 + ext[0] + (ext[1] << 8)

            st = self._chunk_states.get(csid)
            if st is None:
                st = _ChunkState()
                self._chunk_states[csid] = st

            if fmt == 0:
                hdr = self._read_exact(11)
                ts = (hdr[0] << 16) | (hdr[1] << 8) | hdr[2]
                st.msg_len = (hdr[3] << 16) | (hdr[4] << 8) | hdr[5]
                st.msg_type = hdr[6]
                st.msg_stream_id = struct.unpack('<I', hdr[7:11])[0]
                st.has_ext_ts = (ts == 0xFFFFFF)
                if st.has_ext_ts:
                    ts = struct.unpack('>I', self._read_exact(4))[0]
                st.timestamp = ts
                st.timestamp_delta = 0
                st.last_fmt = 0
            elif fmt == 1:
                hdr = self._read_exact(7)
                delta = (hdr[0] << 16) | (hdr[1] << 8) | hdr[2]
                st.msg_len = (hdr[3] << 16) | (hdr[4] << 8) | hdr[5]
                st.msg_type = hdr[6]
                st.has_ext_ts = (delta == 0xFFFFFF)
                if st.has_ext_ts:
                    delta = struct.unpack('>I', self._read_exact(4))[0]
                st.timestamp_delta = delta
                st.timestamp = (st.timestamp + delta) & 0xFFFFFFFF
                st.last_fmt = 1
            elif fmt == 2:
                hdr = self._read_exact(3)
                delta = (hdr[0] << 16) | (hdr[1] << 8) | hdr[2]
                st.has_ext_ts = (delta == 0xFFFFFF)
                if st.has_ext_ts:
                    delta = struct.unpack('>I', self._read_exact(4))[0]
                st.timestamp_delta = delta
                st.timestamp = (st.timestamp + delta) & 0xFFFFFFFF
                st.last_fmt = 2
            else:
                # fmt == 3: 规范要求仅当上一块头带 0xFFFFFF 扩展时间戳时才跟 4 字节扩展时间戳
                if not st.buf:
                    if st.has_ext_ts:
                        ext_val = struct.unpack('>I', self._read_exact(4))[0]
                        if st.last_fmt == 0:
                            st.timestamp = ext_val
                        else:
                            st.timestamp = (st.timestamp + ext_val) & 0xFFFFFFFF
                    else:
                        st.timestamp = (st.timestamp + st.timestamp_delta) & 0xFFFFFFFF
                elif st.has_ext_ts:
                    self._read_exact(4)

            if st.msg_len > MAX_MESSAGE_SIZE:
                raise RuntimeError(f'RTMP message too large: {st.msg_len}')

            remain = st.msg_len - len(st.buf)
            to_read = min(remain, self._in_chunk_size) if remain > 0 else 0
            if to_read > 0:
                st.buf.extend(self._read_exact(to_read))

            if len(st.buf) >= st.msg_len:
                payload = bytes(st.buf[:st.msg_len])
                st.buf.clear()
                if self._handle_protocol_msg(st.msg_type, payload):
                    continue
                return st.msg_type, st.timestamp, st.msg_stream_id, payload

    def _handle_protocol_msg(self, msg_type: int, payload: bytes) -> bool:
        if msg_type == MSG_SET_CHUNK_SIZE and len(payload) >= 4:
            sz = struct.unpack('>I', payload[:4])[0] & 0x7FFFFFFF
            if 1 <= sz <= MAX_CHUNK_SIZE:
                self._in_chunk_size = sz
            return True
        if msg_type == MSG_ABORT and len(payload) >= 4:
            csid = struct.unpack('>I', payload[:4])[0]
            st = self._chunk_states.get(csid)
            if st is not None:
                st.buf.clear()
            return True
        if msg_type == MSG_ACK:
            return True
        if msg_type == MSG_WINDOW_ACK_SIZE and len(payload) >= 4:
            self._window_ack_size = struct.unpack('>I', payload[:4])[0]
            return True
        if msg_type == MSG_SET_PEER_BW and len(payload) >= 4:
            win = struct.unpack('>I', payload[:4])[0]
            if win > 0:
                self._window_ack_size = win
                try:
                    self._send_window_ack_size(win)
                except OSError:
                    pass
            return True
        if msg_type == MSG_USER_CONTROL and len(payload) >= 2:
            ev = struct.unpack('>H', payload[:2])[0]
            if ev == UC_PING_REQUEST and len(payload) >= 6:
                try:
                    self._send_user_control(UC_PING_RESPONSE, payload[2:6])
                except OSError:
                    pass
            return True
        return False

    def connect_and_play(self) -> None:
        raw_sock = socket.create_connection(
            (self.info['host'], self.info['port']),
            timeout=self._connect_timeout,
        )
        try:
            raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        if self.info['use_tls']:
            ctx = ssl.create_default_context()
            raw_sock = ctx.wrap_socket(raw_sock, server_hostname=self.info['host'])
        raw_sock.settimeout(self._rw_timeout)
        with self._lock:
            if self._closed:
                raw_sock.close()
                raise EOFError('RTMP closed during connect')
            self._sock = raw_sock

        self._handshake()
        self._send_set_chunk_size(4096)
        self._send_window_ack_size(self._window_ack_size)

        # 1) connect(app)
        connect_cmd = b''.join([
            amf0_encode('connect'),
            amf0_encode(1),
            amf0_encode({
                'app': self.info['app'],
                'type': 'nonprivate',
                'flashVer': 'FMLE/3.0 (compatible; HFUTone/1.0)',
                'tcUrl': self.info['tc_url'],
                'fpad': False,
                'capabilities': 15,
                'audioCodecs': 3191,
                'videoCodecs': 252,
                'videoFunction': 1,
                'objectEncoding': 0,
            }),
        ])
        self._send_message(3, MSG_CMD_AMF0, connect_cmd)

        # 2) 等待 connect _result，随后发 createStream
        self._wait_tx_result(1, deadline=time.monotonic() + self._connect_timeout)

        create_cmd = b''.join([
            amf0_encode('createStream'),
            amf0_encode(2),
            amf0_encode(None),
        ])
        self._send_message(3, MSG_CMD_AMF0, create_cmd)
        res = self._wait_tx_result(2, deadline=time.monotonic() + self._connect_timeout)
        if len(res) >= 4 and isinstance(res[3], (int, float)) and res[3] >= 1:
            self._stream_id = int(res[3])

        # 3) play(stream, start=-2 live/recorded, duration=-1, reset=True)
        play_cmd = b''.join([
            amf0_encode('play'),
            amf0_encode(0),
            amf0_encode(None),
            amf0_encode(self.info['stream']),
            amf0_encode(-2),
            amf0_encode(-1),
            amf0_encode(True),
        ])
        self._send_message(8, MSG_CMD_AMF0, play_cmd, msg_stream_id=self._stream_id)
        # SetBufferLength = 100ms 低延迟
        self._send_user_control(
            UC_SET_BUFFER_LENGTH,
            struct.pack('>II', self._stream_id, 100),
        )

    def _wait_tx_result(self, tx_id: int, *, deadline: float) -> list[Any]:
        while time.monotonic() < deadline:
            msg_type, _ts, _sid, payload = self._read_message()
            if msg_type == MSG_CMD_AMF3 and payload:
                payload = payload[1:]
                msg_type = MSG_CMD_AMF0
            if msg_type != MSG_CMD_AMF0:
                continue
            try:
                vals = amf0_decode_all(payload)
            except Exception:
                continue
            if len(vals) >= 2 and isinstance(vals[1], (int, float)) and int(vals[1]) == tx_id:
                cmd = str(vals[0] or '')
                if cmd == '_error':
                    detail = vals[3] if len(vals) > 3 else vals
                    raise RuntimeError(f'RTMP server rejected tx {tx_id}: {detail}')
                if cmd == '_result':
                    return vals
        raise TimeoutError(f'RTMP timeout waiting for tx {tx_id}')

    def iter_media_messages(self) -> Iterator[tuple[int, int, bytes]]:
        """持续迭代 (tag_type, timestamp_ms, payload)，自动拆解 Aggregate 并响应断流/拒绝事件。"""
        while not self._closed:
            try:
                msg_type, ts, _sid, payload = self._read_message()
            except (EOFError, OSError, socket.timeout):
                break
            if msg_type in (MSG_VIDEO, MSG_AUDIO, MSG_DATA_AMF0):
                if payload:
                    yield msg_type, ts, payload
            elif msg_type == MSG_DATA_AMF3 and len(payload) > 1:
                yield MSG_DATA_AMF0, ts, payload[1:]
            elif msg_type == MSG_AGGREGATE and payload:
                for sub_type, sub_ts, sub_payload in unpack_aggregate(payload, ts):
                    if sub_type in (MSG_VIDEO, MSG_AUDIO, MSG_DATA_AMF0) and sub_payload:
                        yield sub_type, sub_ts, sub_payload
            elif msg_type in (MSG_CMD_AMF0, MSG_CMD_AMF3):
                raw = payload[1:] if (msg_type == MSG_CMD_AMF3 and payload) else payload
                try:
                    vals = amf0_decode_all(raw)
                except Exception:
                    continue
                if vals and vals[0] == 'onStatus' and len(vals) >= 4 and isinstance(vals[3], dict):
                    code = str(vals[3].get('code') or '')
                    if code in (
                        'NetStream.Play.StreamNotFound',
                        'NetStream.Play.Failed',
                        'NetStream.Play.Stop',
                        'NetStream.Play.UnpublishNotify',
                    ):
                        break


# ==================================================================== 高层封装：FLV 流与 H.264 关键帧

# 等待首个视频关键帧的最长时间（秒）：超时结束本次转封装（抛 TimeoutError），
# 避免只有音频/残缺流把 HTTP-FLV 连接无限挂住，让前端能感知并重连。
FIRST_KEYFRAME_TIMEOUT_SEC = 12.0


def iter_flv_from_client(
    client: RtmpClient,
    *,
    with_audio: bool = False,
    first_keyframe_timeout: float | None = FIRST_KEYFRAME_TIMEOUT_SEC,
) -> Iterator[bytes]:
    """从已完成 connect_and_play() 的 RtmpClient 无损生成 HTTP-FLV 字节块。

    关键点（2026-12-17 修复安卓端所有流首帧卡死）：
      1. 发完 FLV 头 / Sequence Header / Metadata 后，必须等到第一个视频关键帧
         （frame_type == 1，AVC 还要求 AVCPacketType == 1）才开始转发媒体帧；
         中途加入时源端可能先推半路 P 帧，直接喂给 MSE 会静默卡死不出画。
      2. 以首个关键帧的时间戳作为 ts_base；之后早于 ts_base 的包（典型是与视频交错、
         比关键帧早几十毫秒的音频包）直接丢弃，不再钳成 0 制造重复/乱序时间戳。
      3. 等待首个关键帧超过 first_keyframe_timeout 抛 TimeoutError，防止无视频关键帧的流
         无限挂起。
    """
    try:
        yield flv_header(has_video=True, has_audio=bool(with_audio))
        ts_base: int | None = None
        wait_t0 = time.monotonic()
        # 有音轨的流（老师流）：若首个视频关键帧先于 AAC AudioSpecificConfig 到达，
        # 短暂缓存（最多 0.6s）等音频 Sequence Header 到齐后优先发出，避免 MSE 初始化时丢音轨。
        need_audio_seq = bool(with_audio)
        pending_after_key: list[bytes] = []
        pending_t0 = 0.0
        for tag_type, ts, payload in client.iter_media_messages():
            is_key = (
                tag_type == MSG_VIDEO and len(payload) >= 2
                and ((payload[0] >> 4) & 0x0F) == 1
                and ((payload[0] & 0x0F) != 7 or payload[1] == 1)
            )
            # 超时检查必须放在「剔除音频 / 丢弃非关键帧」之前：
            # 否则只有音频的流（with_audio=False 时音频被提前 continue 掉）永远走不到
            # 超时判断，HTTP-FLV 连接会被无限挂住
            if (ts_base is None and not is_key and first_keyframe_timeout is not None
                    and time.monotonic() - wait_t0 >= float(first_keyframe_timeout)):
                raise TimeoutError('等待首个视频关键帧超时')
            if tag_type == MSG_AUDIO and not with_audio:
                continue
            if tag_type == MSG_DATA_AMF0:
                if payload.startswith(b'\x02\x00\x0d@setDataFrame'):
                    payload = payload[16:]
                yield flv_tag(MSG_DATA_AMF0, 0, payload)
                continue
            is_audio_seq = (
                tag_type == MSG_AUDIO and len(payload) >= 2
                and ((payload[0] >> 4) & 0x0F) == 10 and payload[1] == 0
            )
            is_video_seq = (
                tag_type == MSG_VIDEO and len(payload) >= 2
                and (payload[0] & 0x0F) == 7 and payload[1] == 0
            )
            if is_video_seq or is_audio_seq:
                yield flv_tag(tag_type, 0, payload)
                if is_audio_seq and need_audio_seq:
                    need_audio_seq = False
                    if pending_after_key:
                        for chunk in pending_after_key:
                            yield chunk
                        pending_after_key.clear()
                continue
            # 非 AAC 音轨（无需 AudioSpecificConfig）：直接释放缓存不再等待
            if tag_type == MSG_AUDIO and need_audio_seq and len(payload) >= 1 and ((payload[0] >> 4) & 0x0F) != 10:
                need_audio_seq = False
                if pending_after_key:
                    for chunk in pending_after_key:
                        yield chunk
                    pending_after_key.clear()
            if ts_base is None:
                if not is_key:
                    continue
                ts_base = ts
                tag_bytes = flv_tag(MSG_VIDEO, 0, payload)
                if need_audio_seq:
                    pending_t0 = time.monotonic()
                    pending_after_key.append(tag_bytes)
                else:
                    yield tag_bytes
                continue
            rel_ts = (ts - ts_base) & 0xFFFFFFFF
            if rel_ts > 0x7FFFFFFF:
                # 早于基准时间戳的包（常见于关键帧前已入队的音频帧）直接丢弃
                continue
            tag_bytes = flv_tag(tag_type, rel_ts, payload)
            if need_audio_seq:
                pending_after_key.append(tag_bytes)
                if time.monotonic() - pending_t0 >= 0.6 or len(pending_after_key) >= 48:
                    need_audio_seq = False
                    for chunk in pending_after_key:
                        yield chunk
                    pending_after_key.clear()
                continue
            yield tag_bytes
        if pending_after_key:
            for chunk in pending_after_key:
                yield chunk
    finally:
        client.close()


def iter_flv_chunks(
    url: str,
    *,
    with_audio: bool = False,
    connect_timeout: float = 6.0,
    rw_timeout: float = 10.0,
    client_holder: list[RtmpClient] | None = None,
    first_keyframe_timeout: float | None = FIRST_KEYFRAME_TIMEOUT_SEC,
) -> Iterator[bytes]:
    """直连 RTMP 源并无损封装为标准 HTTP-FLV 字节块流。

    - with_audio=False 时彻底剔除音频 Tag（与桌面 ffmpeg -an 行为一致），
      避免校内学生流异常音频包击穿浏览器 MSE；
    - 等待首个视频关键帧后才开始转发媒体帧，以关键帧时间戳做零基对齐
      （Sequence Header 保持 0），防止 mpegts.js 遇到高基准时间戳或 P 帧开头卡缓冲。
    """
    client = RtmpClient(url, connect_timeout=connect_timeout, rw_timeout=rw_timeout)
    if client_holder is not None:
        client_holder.append(client)
    try:
        client.connect_and_play()
    except Exception:
        client.close()
        raise
    yield from iter_flv_from_client(
        client, with_audio=with_audio, first_keyframe_timeout=first_keyframe_timeout)


def _extract_meta_dimensions(payload: bytes) -> tuple[int, int]:
    raw = payload[16:] if payload.startswith(b'\x02\x00\x0d@setDataFrame') else payload
    try:
        vals = amf0_decode_all(raw)
    except Exception:
        return 0, 0
    for item in vals:
        if isinstance(item, dict):
            w = item.get('width')
            h = item.get('height')
            if isinstance(w, (int, float)) and isinstance(h, (int, float)) and w > 0 and h > 0:
                return int(w), int(h)
    return 0, 0


def iter_h264_keyframes(
    url: str,
    *,
    stop_event: threading.Event | None = None,
    min_interval: float = 1.0,
    skip_identical: bool = True,
    connect_timeout: float = 5.0,
    rw_timeout: float = 10.0,
) -> Iterator[dict[str, Any]]:
    """单条 RTMP 长连接持续产出 H.264 IDR 关键帧，供安卓后台 LiveQrWatcher 零重连持续盯流。

    每个产出字典为 {'sps': bytes, 'pps': bytes, 'idr': bytes, 'width': int, 'height': int}。
    skip_identical=True 时自动跳过 8 秒内完全相同的静态 PPT 压缩关键帧（留足余量避免触发 20s 断流看门狗），
    省去无意义的硬解与识码功耗。
    stop_event 置位时立即关闭底层 socket 退出阻塞 recv。
    """
    client = RtmpClient(url, connect_timeout=connect_timeout, rw_timeout=rw_timeout)
    done = threading.Event()
    if stop_event is not None:
        def _stopper() -> None:
            while not done.is_set():
                if stop_event.wait(0.25):
                    client.close()
                    break
        threading.Thread(target=_stopper, name='rtmp-kf-stop', daemon=True).start()
    try:
        client.connect_and_play()
        nalu_len_size = 4
        sps = b''
        pps = b''
        width = 0
        height = 0
        last_emit = 0.0
        last_sig: tuple[int, int] | None = None
        last_sig_at = 0.0
        gap = max(0.0, float(min_interval or 0.0))
        for tag_type, _ts, payload in client.iter_media_messages():
            if stop_event is not None and stop_event.is_set():
                break
            if tag_type == MSG_DATA_AMF0 and (width == 0 or height == 0):
                w, h = _extract_meta_dimensions(payload)
                if w > 0 and h > 0:
                    width, height = w, h
                continue
            if tag_type != MSG_VIDEO or len(payload) < 5:
                continue
            frame_type = (payload[0] >> 4) & 0x0F
            codec_id = payload[0] & 0x0F
            if codec_id != 7:
                continue
            avc_pkt_type = payload[1]
            body = payload[5:]
            if avc_pkt_type == 0:
                nalu_len_size, sps_list, pps_list = parse_avc_decoder_config(body)
                if sps_list:
                    sps = b''.join(b'\x00\x00\x00\x01' + s for s in sps_list)
                if pps_list:
                    pps = b''.join(b'\x00\x00\x00\x01' + p for p in pps_list)
                last_sig = None
                continue
            if avc_pkt_type == 1 and frame_type == 1 and sps and pps:
                now_m = time.monotonic()
                if last_emit > 0.0 and (now_m - last_emit) < gap:
                    continue
                sig = (len(body), zlib.crc32(body))
                if skip_identical and last_sig == sig and (now_m - last_sig_at) < 8.0:
                    continue
                annex_b, has_idr = avcc_to_annex_b(body, nalu_len_size)
                if annex_b and has_idr:
                    last_emit = now_m
                    last_sig = sig
                    last_sig_at = now_m
                    yield {
                        'sps': sps,
                        'pps': pps,
                        'idr': annex_b,
                        'width': width,
                        'height': height,
                    }
    finally:
        done.set()
        client.close()


def grab_h264_keyframe(
    url: str,
    *,
    timeout: float = 4.5,
) -> dict[str, Any] | None:
    """从 RTMP 实时流抽取 H.264 SPS/PPS 与首个 IDR 关键帧（Annex-B 字节），供安卓 MediaCodec 硬解识码。

    返回 {'sps': bytes, 'pps': bytes, 'idr': bytes, 'width': int, 'height': int} 或 None。
    """
    deadline = time.monotonic() + max(1.5, float(timeout))
    client = RtmpClient(url, connect_timeout=min(4.0, timeout), rw_timeout=min(4.0, timeout))
    try:
        client.connect_and_play()
        nalu_len_size = 4
        sps = b''
        pps = b''
        width = 0
        height = 0
        for tag_type, _ts, payload in client.iter_media_messages():
            if time.monotonic() > deadline:
                break
            if tag_type == MSG_DATA_AMF0 and (width == 0 or height == 0):
                w, h = _extract_meta_dimensions(payload)
                if w > 0 and h > 0:
                    width, height = w, h
                continue
            if tag_type != MSG_VIDEO or len(payload) < 5:
                continue
            frame_type = (payload[0] >> 4) & 0x0F
            codec_id = payload[0] & 0x0F
            if codec_id != 7:                                  # 仅支持 H.264 / AVC
                continue
            avc_pkt_type = payload[1]
            # payload[2:5] 为 CompositionTime (SI24)
            body = payload[5:]
            if avc_pkt_type == 0:
                nalu_len_size, sps_list, pps_list = parse_avc_decoder_config(body)
                if sps_list:
                    sps = b''.join(b'\x00\x00\x00\x01' + s for s in sps_list)
                if pps_list:
                    pps = b''.join(b'\x00\x00\x00\x01' + p for p in pps_list)
                continue
            if avc_pkt_type == 1 and frame_type == 1 and sps and pps:
                annex_b, has_idr = avcc_to_annex_b(body, nalu_len_size)
                if annex_b and has_idr:
                    return {
                        'sps': sps,
                        'pps': pps,
                        'idr': annex_b,
                        'width': width,
                        'height': height,
                    }
        return None
    except Exception:                                          # noqa: BLE001
        return None
    finally:
        client.close()
