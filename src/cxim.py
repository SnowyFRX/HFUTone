"""cxim.py —— 纯 Python 标准库实现的环信 IM 长连接客户端（MSYNC over SockJS/WebSocket）。

为什么要把环信长连接从前端 WebView（web/im.js）下沉到 Python 后端：
  - Android 切后台或锁屏后，WebView 的 JS 定时器与回调会被系统节流；
  - 当 Activity 被销毁或 KeepAliveService 经 START_STICKY 后台重建时，
    进程里根本没有 WebView，前端 im.js 完全不存在，IM 秒签 100% 失效。
  - 下沉到 Python 守护线程后，桌面端与 Android（KeepAliveService 前台服务）
    均由后端直接维护 WebSocket 长连接、心跳、断线重连与漫游补录，真正实现
    不依赖界面的全天候秒签。

协议依据（直接取自仓库内 web/im/Easemob.js）：
  1. 传输层：SockJS Raw WebSocket
     wss://im-api-vip6-v2.easecdn.com/ws/<3位数字>/<8位随机>/websocket
     下行：o（打开）、h（心跳）、a["<base64>",...]（消息数组）、c[code,"reason"]（关闭）
     上行：["<base64>"]
  2. 帧内载荷：Base64 编码的 easemob.pb.MSync Protobuf
     - command=3 PROVISION：建连鉴权（auth="$t$"+access_token）
     - command=1 UNREAD：心跳与未读队列拉取（下行 CommUnreadDL）
     - command=2 NOTICE：服务端实时推送有新消息的队列（下行 CommNotice）
     - command=0 SYNC：上行 CommSyncUL 拉队列，下行 CommSyncDL 返回 Meta 列表
  3. 群聊签到消息位于 Meta(ns=1 CHAT).payload -> MessageBody.ext(key="attachment")
     的 JSON 字段 att_chat_course 中。
  4. 历史漫游消息：POST /users/{uid}/messageroaming，返回每条 base64 Meta。

零第三方依赖（仅用标准库 socket/ssl/struct/base64/json/threading），
兼容 Windows 桌面版与 Android Chaquopy 环境。
"""
from __future__ import annotations

import base64
from collections import OrderedDict
import hashlib
import json
import os
import random
import socket
import ssl
import string
import struct
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import cxchat
import yktcore as core

WS_HOST = 'im-api-vip6-v2.easecdn.com'
WS_PORT = 443
WS_BASE_PATH = '/ws'
DOMAIN = 'easemob.com'
APP_KEY = cxchat.APP_KEY          # 'cx-dev#cxstudy'
SDK_VERSION = '3.6.3'
OS_TYPE_OTHER = 16
HEARTBEAT_INTERVAL = 25.0
HEARTBEAT_ACTIVE_SYNC_INTERVAL = 55.0
HEARTBEAT_ACK_TIMEOUT = 15.0
PROVISION_TIMEOUT = 15.0
RX_IDLE_TIMEOUT = 50.0
SIGN_ATYPES = (2, 74, 54)
INTERACTION_ATYPES = (42, 43, 14, 11, 5)
WS_MAGIC_GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'


# ============================================================================
# 1. 极简 Protobuf 编解码（纯标准库，仅覆盖 easemob.pb 所需字段）
# ============================================================================

def _enc_varint(v: int) -> bytes:
    if v < 0:
        v &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_varint(field: int, val: int) -> bytes:
    return _enc_varint((field << 3) | 0) + _enc_varint(val)


def _pb_bytes(field: int, data: bytes) -> bytes:
    return _enc_varint((field << 3) | 2) + _enc_varint(len(data)) + data


def _pb_str(field: int, text: str) -> bytes:
    return _pb_bytes(field, text.encode('utf-8'))


def _dec_varint(buf: bytes, pos: int) -> tuple[int, int]:
    shift = 0
    val = 0
    n = len(buf)
    while pos < n:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 70:
            raise ValueError('varint overflow')
    raise ValueError('truncated varint')


def _pb_parse(buf: bytes) -> list[tuple[int, int, Any]]:
    """把 protobuf 二进制解析为 [(field_number, wire_type, value), ...]。"""
    out: list[tuple[int, int, Any]] = []
    pos = 0
    n = len(buf)
    while pos < n:
        tag, pos = _dec_varint(buf, pos)
        field = tag >> 3
        wtype = tag & 0x07
        if wtype == 0:
            v, pos = _dec_varint(buf, pos)
            out.append((field, 0, v))
        elif wtype == 1:
            if pos + 8 > n:
                break
            out.append((field, 1, buf[pos:pos + 8]))
            pos += 8
        elif wtype == 2:
            length, pos = _dec_varint(buf, pos)
            if pos + length > n:
                break
            out.append((field, 2, buf[pos:pos + length]))
            pos += length
        elif wtype == 5:
            if pos + 4 > n:
                break
            out.append((field, 5, buf[pos:pos + 4]))
            pos += 4
        else:
            break
    return out


# ---- easemob.pb 消息构造 ---------------------------------------------------

def encode_jid(app_key: str = '', name: str = '', domain: str = '',
               client_resource: str = '') -> bytes:
    parts = []
    if app_key:
        parts.append(_pb_str(1, app_key))
    if name:
        parts.append(_pb_str(2, name))
    if domain:
        parts.append(_pb_str(3, domain))
    if client_resource:
        parts.append(_pb_str(4, client_resource))
    return b''.join(parts)


def decode_jid(buf: bytes) -> dict[str, str]:
    d = {'appKey': '', 'name': '', 'domain': '', 'clientResource': ''}
    for f, wt, v in _pb_parse(buf):
        if wt != 2:
            continue
        s = v.decode('utf-8', errors='replace')
        if f == 1:
            d['appKey'] = s
        elif f == 2:
            d['name'] = s
        elif f == 3:
            d['domain'] = s
        elif f == 4:
            d['clientResource'] = s
    return d


def encode_msync(command: int, payload: bytes = b'', guid: bytes = b'',
                 auth: str = '') -> bytes:
    parts = [_pb_varint(1, 0)]             # version = MSYNC_V1 (0)
    if guid:
        parts.append(_pb_bytes(2, guid))
    if auth:
        parts.append(_pb_str(3, auth))
    parts.append(_pb_varint(8, command))
    if payload:
        parts.append(_pb_bytes(9, payload))
    parts.append(_pb_varint(11, 0))        # encryptType = [ENCRYPT_NONE]
    return b''.join(parts)


def encode_provision(uid: str, token: str, app_key: str = APP_KEY,
                     domain: str = DOMAIN) -> tuple[bytes, str]:
    ts = str(int(time.time() * 1000))
    resource = f'webim_{ts}'
    auth = f'$t${token}'
    prov = b''.join([
        _pb_varint(1, OS_TYPE_OTHER),      # osType = OS_OTHER (16)
        _pb_str(2, SDK_VERSION),           # version = "3.6.3"
        _pb_varint(5, 0),                  # compressType = [COMPRESS_NONE]
        _pb_varint(6, 0),                  # encryptType = [ENCRYPT_NONE]
        _pb_str(9, ts),                    # deviceUuid
        _pb_str(12, 'webim'),              # deviceName
        _pb_str(13, resource),             # resource
        _pb_str(14, auth),                 # auth
    ])
    guid = encode_jid(app_key=app_key, name=uid, domain=domain,
                      client_resource=resource)
    return encode_msync(command=3, payload=prov, guid=guid, auth=auth), resource


def encode_unread() -> bytes:
    return encode_msync(command=1)


def encode_rebuild() -> bytes:
    stat = _pb_varint(1, 0)                # StatisticsBody.operation = INFORMATION
    meta = b''.join([
        _pb_varint(1, int(time.time() * 1000)),
        _pb_varint(5, 0),                  # NameSpace.STATISTIC
        _pb_bytes(6, stat),
    ])
    sync_ul = _pb_bytes(1, meta)
    return encode_msync(command=0, payload=sync_ul)


def encode_sync_queue(queue_jid: dict[str, str], key: int = 0) -> bytes:
    q = encode_jid(
        app_key=queue_jid.get('appKey', ''),
        name=queue_jid.get('name', ''),
        domain=queue_jid.get('domain', ''),
        client_resource=queue_jid.get('clientResource', ''),
    )
    parts = []
    if key:
        parts.append(_pb_varint(2, key))
    parts.append(_pb_bytes(3, q))
    return encode_msync(command=0, payload=b''.join(parts))


# ---- easemob.pb 下行解析 ---------------------------------------------------

def decode_status(buf: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {'errorCode': 0, 'reason': ''}
    for f, wt, v in _pb_parse(buf):
        if f == 1 and wt == 0:
            out['errorCode'] = int(v)
        elif f == 2 and wt == 2:
            out['reason'] = v.decode('utf-8', errors='replace')
    return out


def decode_msync(buf: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {'command': -1, 'payload': b''}
    for f, wt, v in _pb_parse(buf):
        if f == 8 and wt == 0:
            out['command'] = int(v)
        elif f == 9 and wt == 2:
            out['payload'] = v
    return out


def decode_provision_dl(buf: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {'status': {'errorCode': 0, 'reason': ''}, 'resource': ''}
    for f, wt, v in _pb_parse(buf):
        if f == 8 and wt == 2:
            out['status'] = decode_status(v)
        elif f == 13 and wt == 2:
            out['resource'] = v.decode('utf-8', errors='replace')
    return out


def decode_unread_dl(buf: bytes) -> list[dict[str, Any]]:
    queues: list[dict[str, Any]] = []
    for f, wt, v in _pb_parse(buf):
        if f == 2 and wt == 2:             # MetaQueue {1: queue(JID), 2: n(uint32)}
            jid = None
            cnt = 0
            for mf, mwt, mv in _pb_parse(v):
                if mf == 1 and mwt == 2:
                    jid = decode_jid(mv)
                elif mf == 2 and mwt == 0:
                    cnt = int(mv)
            if jid is not None:
                jid['n'] = cnt
                queues.append(jid)
    return queues


def decode_notice(buf: bytes) -> dict[str, str] | None:
    for f, wt, v in _pb_parse(buf):
        if f == 1 and wt == 2:
            return decode_jid(v)
    return None


def decode_sync_dl(buf: bytes) -> dict[str, Any]:
    # Protobuf bool 默认值为 False；置 True 会把多页未读误判成“已到末页”而漏掉最新消息
    out: dict[str, Any] = {
        'status': {'errorCode': 0, 'reason': ''},
        'metas': [],
        'nextKey': 0,
        'queue': None,
        'isLast': False,
    }
    for f, wt, v in _pb_parse(buf):
        if f == 1 and wt == 2:
            out['status'] = decode_status(v)
        elif f == 4 and wt == 2:
            out['metas'].append(v)
        elif f == 5 and wt == 0:
            out['nextKey'] = int(v)
        elif f == 6 and wt == 2:
            out['queue'] = decode_jid(v)
        elif f == 7 and wt == 0:
            out['isLast'] = bool(v)
    return out


def _norm_msg_time(v: Any) -> int:
    """环信消息时间统一成毫秒时间戳；秒级自动换算，异常值归 0。"""
    try:
        ms = int(v or 0)
    except (TypeError, ValueError):
        return 0
    if ms <= 0:
        return 0
    if ms < 10_000_000_000:
        ms *= 1000
    return ms


def _decode_meta_course_att(meta_bytes: bytes) -> tuple[int, dict[str, Any] | None, int]:
    """把 easemob.pb.Meta（ns=1 CHAT）解出 (msg_id, att_chat_course, msg_time_ms)。

    easemob.pb.Meta 字段：1=id、5=ns、6=payload、7=服务器时间戳（毫秒）。
    时间戳是区分「刚发的互动」和「漫游翻出来的上午历史」的唯一可靠依据。
    """
    msg_id = 0
    ns = -1
    msg_time = 0
    payload = b''
    for f, wt, v in _pb_parse(meta_bytes):
        if f == 1 and wt == 0:
            msg_id = int(v)
        elif f == 5 and wt == 0:
            ns = int(v)
        elif f == 6 and wt == 2:
            payload = v
        elif f == 7 and wt == 0:
            msg_time = _norm_msg_time(v)
    if ns != 1 or not payload:
        return 0, None, 0

    # MessageBody: field 5 = repeated KeyValue ext
    ext: dict[str, Any] = {}
    for f, wt, v in _pb_parse(payload):
        if f != 5 or wt != 2:
            continue
        k = ''
        ktype = 0
        sval = ''
        ival = None
        for kf, kwt, kv in _pb_parse(v):
            if kf == 1 and kwt == 2:
                k = kv.decode('utf-8', errors='replace')
            elif kf == 2 and kwt == 0:
                ktype = int(kv)
            elif kf == 3 and kwt == 0:
                ival = int(kv)
            elif kf == 6 and kwt == 2:
                sval = kv.decode('utf-8', errors='replace')
        if not k:
            continue
        if ktype == 8 and sval:            # JSON_STRING
            try:
                ext[k] = json.loads(sval)
            except ValueError:
                ext[k] = sval
        elif sval:
            ext[k] = sval
        elif ival is not None:
            ext[k] = ival

    att = ext.get('attachment')
    if isinstance(att, str):
        try:
            att = json.loads(att)
        except ValueError:
            att = None
    if not isinstance(att, dict):
        return 0, None, 0
    course_att = att.get('att_chat_course')
    if not isinstance(course_att, dict):
        return 0, None, 0
    return msg_id, course_att, msg_time


def decode_meta_to_activity(meta_bytes: bytes, ts_hint: Any = 0) -> dict[str, Any] | None:
    """把一条 easemob.pb.Meta（ns=1 CHAT）解码为学习通签到活动，非签到返回 None。

    ts_hint：漫游接口条目上的 time 字段，Meta 里没有时间戳时兜底。
    """
    msg_id, course_att, msg_time = _decode_meta_course_att(meta_bytes)
    if not course_att:
        return None
    if not msg_time:
        msg_time = _norm_msg_time(ts_hint)
    aid = str(course_att.get('aid') or '').strip()
    if not aid:
        return None

    atype_raw = course_att.get('atype')
    try:
        atype_int = int(atype_raw) if atype_raw is not None else -1
    except (TypeError, ValueError):
        atype_int = -1
    atype_name = str(course_att.get('atypeName') or '')
    title = str(course_att.get('title') or atype_name or '签到')
    label = atype_name + title
    if atype_int not in SIGN_ATYPES and '签到' not in label and '签退' not in label:
        return None

    ci = course_att.get('courseInfo')
    ci = ci if isinstance(ci, dict) else {}
    return {
        'activeId': aid,
        'courseId': str(ci.get('courseid') or ''),
        'classId': str(ci.get('classid') or ''),
        'courseName': str(ci.get('coursename') or ''),
        'title': title,
        'atypeName': atype_name,
        'url': str(course_att.get('url') or ''),
        'msgId': str(msg_id) if msg_id else '',
        'msgTime': msg_time,
    }


def decode_meta_to_interaction(meta_bytes: bytes, ts_hint: Any = 0) -> dict[str, Any] | None:
    """把一条 easemob.pb.Meta 解码为课堂互动活动（42/43/14/11），非互动返回 None。

    ts_hint：漫游接口条目上的 time 字段，Meta 里没有时间戳时兜底。
    """
    msg_id, course_att, msg_time = _decode_meta_course_att(meta_bytes)
    if not course_att:
        return None
    if not msg_time:
        msg_time = _norm_msg_time(ts_hint)
    aid = str(course_att.get('aid') or '').strip()
    if not aid:
        return None
    atype_raw = course_att.get('atype')
    try:
        atype_int = int(atype_raw) if atype_raw is not None else -1
    except (TypeError, ValueError):
        atype_int = -1
    if atype_int not in INTERACTION_ATYPES:
        return None
    atype_name = str(course_att.get('atypeName') or '')
    title = str(course_att.get('title') or atype_name or '课堂互动')
    ci = course_att.get('courseInfo')
    ci = ci if isinstance(ci, dict) else {}
    return {
        'activeId': aid,
        'courseId': str(ci.get('courseid') or ''),
        'classId': str(ci.get('classid') or ''),
        'courseName': str(ci.get('coursename') or ''),
        'type': atype_int,
        'name': title,
        'url': str(course_att.get('url') or ''),
        'startTime': 0,
        'endTime': 0,
        'status': 1,
        'msgId': str(msg_id) if msg_id else '',
        'msgTime': msg_time,
    }


# ============================================================================
# 2. 极简 RFC 6455 TLS WebSocket 客户端（纯标准库）
# ============================================================================

class SimpleWebSocket:
    """仅实现客户端所需的 RFC 6455 TLS WebSocket 握手与文本/控制帧收发。"""

    def __init__(self, host: str, port: int, path: str, timeout: float = 10.0):
        self.host = host
        self.port = port
        self.path = path
        self.timeout = timeout
        self._sock: ssl.SSLSocket | None = None
        self._buf = bytearray()
        self._send_lock = threading.Lock()

    def connect(self) -> None:
        raw = socket.create_connection((self.host, self.port), timeout=self.timeout)
        try:
            raw.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            # Linux/Android 默认 TCP_KEEPIDLE 高达 2 小时，压到 30s 让内核更快感知 NAT 断流
            if hasattr(socket, 'TCP_KEEPIDLE'):
                raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPIDLE, 30)
            if hasattr(socket, 'TCP_KEEPINTVL'):
                raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL, 10)
            if hasattr(socket, 'TCP_KEEPCNT'):
                raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT, 3)
        except OSError:
            pass
        ctx = ssl.create_default_context()
        ssock = ctx.wrap_socket(raw, server_hostname=self.host)
        ssock.settimeout(self.timeout)

        key = base64.b64encode(os.urandom(16)).decode('ascii')
        req = (
            f'GET {self.path} HTTP/1.1\r\n'
            f'Host: {self.host}\r\n'
            f'Upgrade: websocket\r\n'
            f'Connection: Upgrade\r\n'
            f'Sec-WebSocket-Key: {key}\r\n'
            f'Sec-WebSocket-Version: 13\r\n'
            f'Origin: https://{self.host}\r\n'
            f'User-Agent: Mozilla/5.0\r\n'
            f'\r\n'
        ).encode('ascii')
        ssock.sendall(req)

        # 读取 HTTP 101 响应头
        resp = bytearray()
        while b'\r\n\r\n' not in resp:
            chunk = ssock.recv(4096)
            if not chunk:
                ssock.close()
                raise ConnectionError('WebSocket 握手时连接关闭')
            resp.extend(chunk)
            if len(resp) > 16384:
                ssock.close()
                raise ConnectionError('WebSocket 握手响应头异常')

        sep = resp.index(b'\r\n\r\n') + 4
        head = bytes(resp[:sep]).decode('latin-1', errors='replace')
        self._buf.extend(resp[sep:])
        first_line = head.split('\r\n', 1)[0]
        if '101' not in first_line:
            ssock.close()
            raise ConnectionError(f'WebSocket 握手被拒: {first_line}')

        expected = base64.b64encode(
            hashlib.sha1((key + WS_MAGIC_GUID).encode('ascii')).digest()
        ).decode('ascii')
        if expected.lower() not in head.lower():
            ssock.close()
            raise ConnectionError('WebSocket Sec-WebSocket-Accept 校验失败')

        ssock.settimeout(5.0)
        self._sock = ssock

    def _recv_exact(self, n: int) -> bytes:
        assert self._sock is not None
        while len(self._buf) < n:
            chunk = self._sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError('WebSocket 对端关闭')
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def send_frame(self, opcode: int, payload: bytes) -> None:
        with self._send_lock:
            if self._sock is None:
                raise ConnectionError('WebSocket 未连接')
            length = len(payload)
            header = bytearray([0x80 | (opcode & 0x0F)])
            if length < 126:
                header.append(0x80 | length)
            elif length < 65536:
                header.append(0x80 | 126)
                header.extend(struct.pack('!H', length))
            else:
                header.append(0x80 | 127)
                header.extend(struct.pack('!Q', length))
            mask = os.urandom(4)
            header.extend(mask)
            masked = bytes(payload[i] ^ mask[i & 3] for i in range(length))
            self._sock.sendall(bytes(header) + masked)

    def send_text(self, text: str) -> None:
        self.send_frame(0x1, text.encode('utf-8'))

    def recv_text(self) -> str | None:
        """读取一条完整文本消息。读超时返回 None，对端关闭抛 ConnectionError。"""
        fragments: list[bytes] = []
        while True:
            try:
                b1, b2 = self._recv_exact(2)
            except socket.timeout:
                if not fragments:
                    return None
                continue
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack('!H', self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack('!Q', self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b''
            data = self._recv_exact(length) if length else b''
            if masked:
                data = bytes(data[i] ^ mask[i & 3] for i in range(len(data)))

            if opcode == 0x8:              # Close
                raise ConnectionError('收到 WebSocket Close 帧')
            if opcode == 0x9:              # Ping -> Pong
                self.send_frame(0xA, data)
                continue
            if opcode == 0xA:              # Pong
                continue
            if opcode in (0x0, 0x1, 0x2):
                fragments.append(data)
                if fin:
                    return b''.join(fragments).decode('utf-8', errors='replace')

    def close(self) -> None:
        s = self._sock
        self._sock = None
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass


# ============================================================================
# 3. 漫游历史消息拉取（纯 Python，不依赖 WebView）
# ============================================================================

# 漫游历史签到只补扫最近 2 小时内的活动，避免几天/几周前的旧班级群签到在首次连上 IM 时灌屏
ROAMING_SIGN_MAX_AGE_SEC = 2 * 3600


def fetch_roaming_activities(token: str, uid: str, groups: list[dict],
                             max_groups: int = 10, on_interaction=None,
                             max_age_sec: int = ROAMING_SIGN_MAX_AGE_SEC) -> list[dict]:
    """用环信 messageroaming 接口拉取各班级群最近历史消息并解出签到活动。

    顺带发现课堂互动（42/43/14/11）时通过 on_interaction(inter) 回调交给调用方，
    不混入返回的签到列表。
    """
    if not token or not uid or not groups:
        return []

    url = f'{cxchat.BASE}/users/{urllib.parse.quote(uid)}/messageroaming'
    headers = {
        'Accept': 'application/json',
        'Authorization': 'Bearer ' + token,
    }
    now_ms = int(time.time() * 1000)
    max_age_ms = max(0, int(max_age_sec or 0)) * 1000

    def _one_group(g: dict) -> list[dict]:
        gid = str(g.get('groupId') or '').strip()
        if not gid:
            return []
        body = {'queue': f'{gid}@conference.easemob.com', 'start': -1, 'end': -1}
        try:
            r = core.request('POST', url, cookie='', referer='',
                             data=body, extra_headers=headers,
                             with_headers=True, timeout=15, tag='cxim-roam')
            if r.status != 200:
                return []
            d = json.loads(r.body)
        except Exception:                                # noqa: BLE001
            return []
        msgs = ((d.get('data') or {}).get('msgs') or []) if isinstance(d, dict) else []
        found: list[dict] = []
        for entry in msgs:
            raw_b64 = entry.get('msg') if isinstance(entry, dict) else ''
            if not raw_b64:
                continue
            ts_hint = (entry.get('time') or 0) if isinstance(entry, dict) else 0
            try:
                raw_meta = base64.b64decode(raw_b64)
                act = decode_meta_to_activity(raw_meta, ts_hint=ts_hint)
            except Exception:                            # noqa: BLE001
                raw_meta = b''
                act = None
            if act:
                msg_t = int(act.get('msgTime') or 0)
                if max_age_ms > 0 and msg_t > 0 and (now_ms - msg_t) > max_age_ms:
                    continue
                found.append(act)
                continue
            if raw_meta and on_interaction:
                try:
                    inter = decode_meta_to_interaction(raw_meta, ts_hint=ts_hint)
                except Exception:                        # noqa: BLE001
                    inter = None
                if inter and inter.get('msgTime'):
                    try:
                        on_interaction(inter)
                    except Exception:                    # noqa: BLE001
                        pass
        return found

    out: list[dict] = []
    seen: set[str] = set()
    target = list(groups)[:max_groups]
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            batches = list(pool.map(_one_group, target))
    except Exception:                                    # noqa: BLE001
        batches = [_one_group(g) for g in target]

    for batch in batches:
        for act in batch:
            aid = act.get('activeId') or ''
            if aid and aid not in seen:
                seen.add(aid)
                out.append(act)
    return out


# ============================================================================
# 4. 后端常驻环信 IM 守护客户端
# ============================================================================

def _sockjs_path() -> str:
    srv_id = f'{random.randint(0, 999):03d}'
    sess_id = ''.join(random.choices(string.ascii_lowercase + string.digits, k=8))
    return f'{WS_BASE_PATH}/{srv_id}/{sess_id}/websocket'


class BackendIMClient:
    """常驻后端线程维护环信 WebSocket 长连接，彻底摆脱 WebView 节流与生命周期限制。"""

    def __init__(
        self,
        get_cx_state: Callable[[], Any],
        on_activities: Callable[[list[dict], bool], None],
        should_connect: Callable[[], tuple[bool, str]] | None = None,
        priority_courses_fn: Callable[[], list[str]] | None = None,
        on_interaction: Callable[[dict, str], None] | None = None,
        on_connecting: Callable[[bool], None] | None = None,
    ):
        self._get_cx = get_cx_state
        self._on_activities = on_activities
        self._should_connect = should_connect
        self._priority_courses_fn = priority_courses_fn
        self._on_interaction = on_interaction
        self._on_connecting = on_connecting
        self._account_uid = ''

        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._started = False
        self._ws: SimpleWebSocket | None = None

        self._connected = False
        self._state = 'idle'       # idle | connecting | connected | backoff | disabled
        self._detail = '未连接'
        self._error = ''
        self._groups_count = 0
        self._received = 0
        self._last_heartbeat = 0.0
        self._last_message = 0.0
        self._connecting_since = 0.0
        self._provisioned_at = 0.0
        self._reset_backoff = False
        self._last_allow = True
        self._cached_token = ''
        self._cached_token_uid = ''
        self._cached_token_exp = 0.0
        self._cached_groups: list[dict] = []
        self._seen_msg_ids: OrderedDict[str, None] = OrderedDict()
        self._roaming_done_uid = ''
        # 漫游补录节流（秒）：每次重连都拉太贵（20 个群 × 1 请求），
        # 5 分钟内只拉一次；断线期间漏的群消息靠这次补回来。
        self._last_roaming_at = 0.0
        self._last_groups_fetch_at = 0.0
        # groupId -> 最近一次收到该群消息的时间戳。
        # 环信 joined_chatgroups 不返回「群最近消息时间」，只能自己记：
        # 漫游时按这个排序，只拉最活跃的 10 个群（20 个太多，且多数是死群）。
        self._group_last_active: dict[str, float] = {}

    @property
    def connected(self) -> bool:
        with self.lock:
            return self._connected

    def start(self) -> None:
        with self.lock:
            if self._started:
                return
            self._started = True
            self._stop.clear()
        threading.Thread(target=self._run_loop, name='cx-im-ws', daemon=True).start()
        core.log('[后端IM] 环信长连接守护线程已启动')

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        ws = self._ws
        if ws is not None:
            ws.close()

    def notify_login_changed(self) -> None:
        """学习通登录或退出时唤醒守护线程，立刻建连或断开。"""
        with self.lock:
            self._roaming_done_uid = ''
            # 换账号要重置漫游节流：否则新账号会继承上一个账号的 5 分钟冷却，
            # 断线期间的群消息补不回来。
            self._last_roaming_at = 0.0
            self._last_groups_fetch_at = 0.0
            self._cached_token = ''
            self._cached_token_uid = ''
            self._cached_token_exp = 0.0
            self._cached_groups = []
            self._groups_count = 0
            self._reset_backoff = True
        ws = self._ws
        if ws is not None:
            ws.close()
        self._wake.set()

    def reset_for_account_switch(self) -> None:
        """切号：清空旧账号的消息去重与漫游游标，并断开旧连接。"""
        with self.lock:
            self._roaming_done_uid = ''
            self._last_roaming_at = 0.0
            self._last_groups_fetch_at = 0.0
            self._cached_token = ''
            self._cached_token_uid = ''
            self._cached_token_exp = 0.0
            self._cached_groups = []
            self._groups_count = 0
            self._reset_backoff = True
            self._seen_msg_ids.clear()
            self._group_last_active.clear()
            self._account_uid = ''
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:                            # noqa: BLE001
                pass
        self._wake.set()

    def notify_policy_changed(self) -> None:
        """前后台切换、网络通断或夜间休眠状态变化时唤醒守护线程。"""
        allow = True
        if self._should_connect is not None:
            try:
                allow, _ = self._should_connect()
            except Exception:                            # noqa: BLE001
                allow = True
            if not allow:
                ws = self._ws
                if ws is not None:
                    ws.close()
        with self.lock:
            prev_allow = self._last_allow
            self._last_allow = bool(allow)
            # 仅在策略由禁止切换为允许（例如 07:00 退出休眠、断网恢复、重新开启自动签到）时重置退避，
            # 避免常规 lifecycle 心跳在服务端异常期间反复把退避打回 2 秒。
            if (not prev_allow) and allow:
                self._reset_backoff = True
        self._wake.set()

    def notify_network_changed(self) -> None:
        """Wi-Fi/5G 切换或网络恢复：立即掐掉旧网卡上的半开死连接并重置退避重连。"""
        with self.lock:
            self._reset_backoff = True
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:                            # noqa: BLE001
                pass
        self._wake.set()

    def ensure_connected(self) -> None:
        """若当前未连接（或卡在建连态超过 25s），立刻打断退避/僵死连接并重试。"""
        kick_ws = None
        with self.lock:
            if self._connected:
                return
            self._reset_backoff = True
            if (self._state == 'connecting' and self._connecting_since
                    and (time.time() - self._connecting_since) >= 25.0):
                kick_ws = self._ws
        if kick_ws is not None:
            try:
                kick_ws.close()
            except Exception:                            # noqa: BLE001
                pass
        self._wake.set()

    def _notify_connecting(self, active: bool) -> None:
        cb = self._on_connecting
        if cb is None:
            return
        try:
            cb(bool(active))
        except Exception:                                # noqa: BLE001
            pass

    def _allow_now(self) -> tuple[bool, str]:
        if self._should_connect is None:
            with self.lock:
                self._last_allow = True
            return True, ''
        try:
            allow, reason = self._should_connect()
        except Exception:                                # noqa: BLE001
            allow, reason = True, ''
        with self.lock:
            self._last_allow = bool(allow)
        return allow, reason

    def _set_state(self, connected: bool, state: str, detail: str, error: str = '') -> None:
        with self.lock:
            self._connected = connected
            self._state = state
            self._detail = detail
            self._error = error

    def _credentials(self) -> tuple[str, str, str]:
        """从学习通登录态取出 (im_uid, im_pwd, err)。缺 imAccount 时现场补拉一次。"""
        cx_state = self._get_cx()
        try:
            self._account_uid = str(getattr(getattr(cx_state, 'signer', None), 'api', None).uid or '')
        except Exception:                                # noqa: BLE001
            self._account_uid = ''
        if not getattr(cx_state, 'logged_in', False):
            return '', '', '学习通未登录'
        store = cx_state.signer.api.store
        user_obj = store.get_user() or {}
        im = user_obj.get('imAccount') or {}
        u = str(im.get('userName') or '').strip()
        p = str(im.get('password') or '')
        if not u or not p:
            try:
                cx_state.signer.api.refresh_user()
            except Exception as exc:                     # noqa: BLE001
                core.log(f'[后端IM] 现场补拉 IM 账号失败：{exc}')
            user_obj = store.get_user() or {}
            im = user_obj.get('imAccount') or {}
            u = str(im.get('userName') or '').strip()
            p = str(im.get('password') or '')
        if not u or not p:
            return '', '', '未获取到 IM 账号'
        return u, p, ''

    def _send_pb(self, ws: SimpleWebSocket, raw: bytes) -> None:
        b64 = base64.b64encode(raw).decode('ascii')
        ws.send_text(json.dumps([b64]))

    def _get_token(self, uid: str, pwd: str) -> tuple[str, str]:
        """优先复用有效期内缓存的环信 access_token，避免网络抖动重连时多一次 /token 往返。"""
        now = time.time()
        with self.lock:
            if (self._cached_token and self._cached_token_uid == uid
                    and now < self._cached_token_exp - 300.0):
                return self._cached_token, ''
        try:
            if hasattr(cxchat, 'login_ex'):
                token, exp_sec, lerr = cxchat.login_ex(uid, pwd)
            else:
                token, lerr = cxchat.login(uid, pwd)
                exp_sec = 0
        except Exception as exc:                         # noqa: BLE001
            return '', str(exc)[:120]
        if token:
            ttl = float(exp_sec) if exp_sec and exp_sec > 600 else 12 * 3600.0
            with self.lock:
                self._cached_token = token
                self._cached_token_uid = uid
                self._cached_token_exp = time.time() + min(ttl, 48 * 3600.0)
        return token, lerr

    def _invalidate_token(self) -> None:
        with self.lock:
            self._cached_token = ''
            self._cached_token_uid = ''
            self._cached_token_exp = 0.0

    def _run_loop(self) -> None:
        backoff = 2.0
        # 仅短暂让出 0.2s 供启动收尾，避免用户打开 App 立刻息屏时错失首连窗口
        self._wake.wait(timeout=0.2)

        while not self._stop.is_set():
            self._wake.clear()
            with self.lock:
                if self._reset_backoff:
                    backoff = 2.0
                    self._reset_backoff = False
            allow, reason = self._allow_now()
            if not allow:
                self._set_state(False, 'paused', reason or '省电暂停')
                backoff = 2.0
                self._wake.wait(timeout=30.0)
                continue
            uid, pwd, err = self._credentials()
            if err:
                self._set_state(False, 'idle', err)
                backoff = 2.0
                self._wake.wait(timeout=15.0)
                continue

            with self.lock:
                self._connecting_since = time.time()
                self._provisioned_at = 0.0
            self._set_state(False, 'connecting', '正在连接环信…')
            self._notify_connecting(True)
            try:
                token, lerr = self._get_token(uid, pwd)
                if not token:
                    self._set_state(False, 'backoff', f'环信登录失败，{int(backoff)}s 后重试', lerr)
                    core.log(f'[后端IM] 环信登录失败：{lerr}')
                else:
                    # 不在建连前同步阻塞拉 joined_groups（最多省掉 20 秒首连延迟）：
                    # 先直接建立 WebSocket + Provision，鉴权就绪后再由后台漫游线程补拉群列表。
                    with self.lock:
                        cached_groups = list(self._cached_groups)
                    ok_session = self._session_once(uid, token, cached_groups)
                    if ok_session:
                        backoff = 2.0
            except Exception as exc:                     # noqa: BLE001
                msg = str(exc)[:120]
                # 已稳定在线 >= 60s 后才断线（如 Wi-Fi 抖动）：这是「新故障」而不是「连续失败」，退避从头开始，
                # 否则跨越数小时的多次断线会把退避累加到 30s 上限。
                with self.lock:
                    stable_for = (time.time() - self._provisioned_at) if self._provisioned_at else 0.0
                if stable_for >= 60.0:
                    backoff = 2.0
                # 无论是 Provision 明确报错、Provision 超时沉默，还是 SockJS 拒绝，都立刻作废缓存 token，
                # 避免服务端因旧 token 失效而静默丢包时被坏 token 卡死长达 12~48 小时。
                if ('Provision' in msg) or ('SockJS 拒绝' in msg):
                    self._invalidate_token()
                core.log(f'[后端IM] 连接断开：{msg}')
                self._set_state(False, 'backoff', f'连接断开，{int(backoff)}s 后重连', msg)
            finally:
                self._notify_connecting(False)
                ws = self._ws
                self._ws = None
                if ws is not None:
                    ws.close()
                with self.lock:
                    self._connected = False
                    self._connecting_since = 0.0

            if self._stop.is_set():
                break
            with self.lock:
                if self._reset_backoff:
                    backoff = 2.0
                    self._reset_backoff = False
            self._wake.wait(timeout=backoff)
            backoff = min(30.0, backoff * 2)

    def _session_once(self, uid: str, token: str,
                      groups: list[dict] | None = None) -> bool:
        """执行一次完整的 SockJS-WebSocket 建连 -> Provision -> 实时监听循环。"""
        ws = SimpleWebSocket(WS_HOST, WS_PORT, _sockjs_path(), timeout=12.0)
        self._ws = ws
        ws.connect()

        # 等待 SockJS 'o' 帧
        opened = False
        deadline = time.time() + 10.0
        while not self._stop.is_set() and time.time() < deadline:
            frame = ws.recv_text()
            if frame is None:
                continue
            if frame == 'o':
                opened = True
                break
            if frame.startswith('c'):
                raise ConnectionError(f'SockJS 拒绝连接: {frame}')
        if not opened:
            raise ConnectionError('等待 SockJS open 帧超时')

        # 发送 MSYNC Provision 鉴权
        prov_bytes, _res = encode_provision(uid, token)
        self._send_pb(ws, prov_bytes)
        prov_sent_at = time.time()

        provisioned = False
        first_unread_done = False
        last_hb = time.time()
        last_rx = time.time()
        # 发完心跳包后开始计等待回执时间：15 秒无任何下行帧即判定假活，
        # 主动断连走指数退避重连，比等 50 秒 RX_IDLE_TIMEOUT 快 3 倍以上。
        hb_waiting_since = 0.0
        # 非阻塞按队列防抖与分页计数：避免旧串行 pending_queues 因单条回包未匹配而永久死锁
        last_sync_at: dict[tuple[str, str], float] = {}
        page_hops: dict[tuple[str, str], int] = {}
        last_next_key: dict[tuple[str, str], int] = {}

        def _sync_queue_now(q: dict[str, Any] | None, *, key: int = 0,
                            force: bool = False) -> None:
            if not q or not q.get('name'):
                return
            qkey = (str(q.get('name') or ''), str(q.get('domain') or ''))
            now_t = time.time()
            # 实时 CommNotice（force=True）始终立刻拉取；心跳 UNREAD_DL 做 2s 防抖
            if not force and not key and now_t - last_sync_at.get(qkey, 0.0) < 2.0:
                return
            last_sync_at[qkey] = now_t
            if not key:
                page_hops[qkey] = 0
                last_next_key.pop(qkey, None)
            self._send_pb(ws, encode_sync_queue(q, key=key))

        while not self._stop.is_set():
            # 检查登录态是否已退出或进入省电暂停/断网
            if not getattr(self._get_cx(), 'logged_in', False):
                self._set_state(False, 'idle', '学习通已退出')
                return True
            allow, reason = self._allow_now()
            if not allow:
                self._set_state(False, 'paused', reason or '省电暂停')
                return True

            frame = ws.recv_text()
            now = time.time()
            # 硬超时保护：即使服务端持续发 SockJS 'h' 心跳帧，Provision 15s 未回执也必须断连重试，
            # 绝不能永久卡死在 connected=False！
            if not provisioned and (now - prov_sent_at) >= PROVISION_TIMEOUT:
                raise ConnectionError(f'Provision 鉴权回执超时（{int(PROVISION_TIMEOUT)}s）')
            if frame is None:
                # 协议层去冗余：持续收到服务端 'h'/业务帧时拉长上行探活到 55s（保活 NAT + 防漏推），
                # 一旦连续 25s 无任何下行立即主动探活，保持 15s 假活快检不退化。
                need_hb = (
                    provisioned
                    and (now - last_hb) >= HEARTBEAT_INTERVAL
                    and (
                        (now - last_rx) >= HEARTBEAT_INTERVAL
                        or (now - last_hb) >= HEARTBEAT_ACTIVE_SYNC_INTERVAL
                    )
                )
                if need_hb:
                    self._send_pb(ws, encode_unread())
                    last_hb = now
                    if not hb_waiting_since:
                        hb_waiting_since = now
                    with self.lock:
                        self._last_heartbeat = now
                # 发心跳后 15s 内无任何下行回执，立即判定连接假活并重连
                if hb_waiting_since and (now - hb_waiting_since) >= HEARTBEAT_ACK_TIMEOUT:
                    raise ConnectionError(
                        f'心跳回执超时（{int(HEARTBEAT_ACK_TIMEOUT)}s 无响应，判定假活重连）'
                    )
                # 超过 RX_IDLE_TIMEOUT（50s）无任何下行帧则判定断流并快速重连
                if now - last_rx > RX_IDLE_TIMEOUT:
                    raise ConnectionError(f'心跳超时（{int(RX_IDLE_TIMEOUT)}s 无下行）')
                continue

            last_rx = now
            hb_waiting_since = 0.0
            if frame == 'h':
                with self.lock:
                    self._last_heartbeat = now
                continue
            if frame.startswith('c'):
                raise ConnectionError(f'服务端关闭连接: {frame}')
            if not frame.startswith('a['):
                continue

            try:
                items = json.loads(frame[1:])
            except ValueError:
                continue

            for b64_msg in items:
                if not isinstance(b64_msg, str):
                    continue
                try:
                    raw = base64.b64decode(b64_msg)
                    ms = decode_msync(raw)
                except Exception:                        # noqa: BLE001
                    continue

                cmd = ms['command']
                pl = ms['payload']

                if cmd == 3:                             # PROVISION 回执
                    pdl = decode_provision_dl(pl)
                    ec = pdl['status']['errorCode']
                    if ec != 0:
                        raise ConnectionError(
                            f"Provision 失败 code={ec} {pdl['status']['reason']}"
                        )
                    provisioned = True
                    last_hb = now
                    # 建连鉴权成功：立刻释放安卓短暂建连 WakeLock，恢复零锁待机
                    self._notify_connecting(False)
                    with self.lock:
                        self._last_heartbeat = now
                        self._connecting_since = 0.0
                        self._provisioned_at = now
                        gcnt = self._groups_count
                    detail = f'实时在线（{gcnt} 群 · 秒签）' if gcnt else '实时在线（秒签）'
                    self._set_state(True, 'connected', detail)
                    core.log(f'[后端IM] 环信长连接已就绪（{gcnt} 个群）')
                    # 鉴权成功后立刻拉未读 + 发统计重建 + 后台补拉群列表与漫游历史
                    self._send_pb(ws, encode_unread())
                    hb_waiting_since = now
                    self._send_pb(ws, encode_rebuild())
                    now_roam = time.time()
                    need_roam = (now_roam - self._last_roaming_at) >= 300.0
                    need_groups = (not groups) and (now_roam - self._last_groups_fetch_at) >= 300.0
                    if need_roam or need_groups:
                        self._last_roaming_at = now_roam
                        self._last_groups_fetch_at = now_roam
                        self._roaming_done_uid = uid
                        threading.Thread(
                            target=self._pull_roaming_bg,
                            args=(token, uid, list(groups or []), str(self._account_uid or '')),
                            name='cx-im-roam',
                            daemon=True,
                        ).start()

                elif cmd == 1:                           # CommUnreadDL
                    queues = decode_unread_dl(pl)
                    pulled = 0
                    for q in queues:
                        # 首次建连全部同步一次；后续心跳仅拉未读数 > 0 的队列
                        if (not first_unread_done) or int(q.get('n') or 0) > 0:
                            _sync_queue_now(q, force=not first_unread_done)
                            pulled += 1
                    first_unread_done = True
                    if pulled:
                        self._send_pb(ws, encode_rebuild())

                elif cmd == 2:                           # CommNotice（实时推送！）
                    q = decode_notice(pl)
                    if q and q.get('name'):
                        core.log(f'[后端IM] 收到实时推送通知 queue={q.get("name")}')
                        _sync_queue_now(q, force=True)

                elif cmd == 0:                           # CommSyncDL（消息体！）
                    sdl = decode_sync_dl(pl)
                    acts: list[dict] = []
                    for mbytes in sdl['metas']:
                        act = decode_meta_to_activity(mbytes)
                        if act:
                            mid = act.get('msgId') or ''
                            if not self._remember_msg_id(mid):
                                continue
                            acts.append(act)
                            continue
                        inter = decode_meta_to_interaction(mbytes)
                        if not inter:
                            continue
                        mid = inter.get('msgId') or ''
                        if not self._remember_msg_id(mid):
                            continue
                        if self._on_interaction:
                            try:
                                self._on_interaction(inter, self._account_uid)
                            except Exception as exc:     # noqa: BLE001
                                core.log(f'[后端IM] 分发互动事件异常：{exc}')

                    if acts:
                        with self.lock:
                            self._received += len(acts)
                            self._last_message = now
                        core.log(f'[后端IM] 实时收到 {len(acts)} 条群聊签到通知')
                        try:
                            self._on_activities(acts, True, self._account_uid)
                        except Exception as exc:         # noqa: BLE001
                            core.log(f'[后端IM] 分发签到事件异常：{exc}')

                    # 多页未读与游标确认（ACK）：
                    # 环信 MSYNC 返回 isLast=False 且带 nextKey 时，必须再发一次带 key=nextKey
                    # 的 CommSyncUL 才能拉下一页并推进服务端未读游标（直到服务端回 isLast=True），
                    # 否则未读永远滞留、后续实时 CommNotice 也会被漏推。
                    q_done = sdl.get('queue')
                    if q_done and q_done.get('name'):
                        self._group_last_active[str(q_done['name'])] = now
                        qkey = (str(q_done.get('name') or ''), str(q_done.get('domain') or ''))
                        nkey = int(sdl.get('nextKey') or 0)
                        if sdl.get('isLast'):
                            page_hops.pop(qkey, None)
                            last_next_key.pop(qkey, None)
                        elif nkey and last_next_key.get(qkey) != nkey:
                            hops = page_hops.get(qkey, 0) + 1
                            if hops <= 30:
                                last_next_key[qkey] = nkey
                                page_hops[qkey] = hops
                                _sync_queue_now(q_done, key=nkey, force=True)

            if provisioned and (now - last_hb) >= HEARTBEAT_ACTIVE_SYNC_INTERVAL:
                self._send_pb(ws, encode_unread())
                last_hb = now
                if not hb_waiting_since:
                    hb_waiting_since = now
                with self.lock:
                    self._last_heartbeat = now

        return provisioned

    def _rank_groups(self, groups: list[dict]) -> list[dict]:
        """漫游群排序：命中今日教务课表的班级群强制置顶，其余按最近活跃时间降序。"""
        priority_names: list[str] = []
        if self._priority_courses_fn is not None:
            try:
                raw_names = self._priority_courses_fn() or []
                priority_names = [str(n or '').strip() for n in raw_names if str(n or '').strip()]
            except Exception:                            # noqa: BLE001
                priority_names = []

        match_fn = None
        if priority_names:
            try:
                import jwschedule
                match_fn = jwschedule.course_names_match
            except Exception:                            # noqa: BLE001
                def _fallback_match(a, b):
                    return (a.lower() in b.lower()) or (b.lower() in a.lower())
                match_fn = _fallback_match

        def _is_today(g: dict) -> int:
            if not priority_names or match_fn is None:
                return 1
            gname = str(g.get('groupName') or g.get('name') or '').strip()
            if not gname:
                return 1
            for cname in priority_names:
                try:
                    if match_fn(cname, gname):
                        return 0
                except Exception:                        # noqa: BLE001
                    continue
            return 1

        return sorted(
            groups,
            key=lambda g: (
                _is_today(g),
                -self._group_last_active.get(str(g.get('groupId') or ''), 0.0),
            ),
        )

    def _remember_msg_id(self, mid: str, limit: int = 500) -> bool:
        """FIFO 去重：已见过返回 False；新消息记入并按先进先出淘汰最老记录。"""
        if not mid:
            return True
        with self.lock:
            if mid in self._seen_msg_ids:
                return False
            self._seen_msg_ids[mid] = None
            while len(self._seen_msg_ids) > limit:
                self._seen_msg_ids.popitem(last=False)
            return True

    def _pull_roaming_bg(self, token: str, uid: str, groups: list[dict],
                         account_uid: str = '') -> None:
        # P1-4 / P2-7（2026-12-17 审查）：
        # 优先用调用方在启动线程时冻结的 account_uid；没有才退回现读。
        # 拉取期间用户可能切号，若回调里读 self._account_uid，
        # 旧号的漫游结果会被打上新号的 uid，绕过 _cx_identity_ok 的身份过滤。
        if not account_uid:
            account_uid = str(self._account_uid or '')
        try:
            # 异步补拉群列表（绝不阻塞 WebSocket 建连），并更新在线状态文案
            fetched: list[dict] = []
            try:
                fetched = cxchat.joined_groups(token, uid) or []
            except Exception as exc:                     # noqa: BLE001
                core.log(f'[后端IM] 异步拉取群列表异常：{exc}')
                fetched = []
            if fetched:
                groups = fetched
                with self.lock:
                    if not account_uid or account_uid == str(self._account_uid or ''):
                        self._cached_groups = list(fetched)
                        self._groups_count = len(fetched)
                        if self._connected:
                            self._detail = f'实时在线（{self._groups_count} 群 · 秒签）'
            if not groups:
                return
            ranked = self._rank_groups(groups)
            cb = None
            if self._on_interaction:
                def cb(inter):
                    # 漫游每次重连都会把各群最近历史整段重放一遍：不按 msgId 去重，
                    # 上午的互动会在缓存过期后被重新灌回来（_first_seen 重新计时），
                    # 于是一直挂在列表上。
                    mid = str(inter.get('msgId') or '')
                    if mid and not self._remember_msg_id(mid):
                        return
                    self._on_interaction(inter, account_uid)
            acts = fetch_roaming_activities(token, uid, ranked, on_interaction=cb)
            if acts:
                with self.lock:
                    self._received += len(acts)
                core.log(f'[后端IM] 漫游补录 {len(acts)} 条群聊签到历史')
                self._on_activities(acts, False, account_uid)
        except Exception as exc:                         # noqa: BLE001
            core.log(f'[后端IM] 漫游补录异常：{exc}')

    def status_payload(self) -> dict[str, Any]:
        with self.lock:
            return {
                'ok': True,
                'backend': True,
                'connected': self._connected,
                'state': self._state,
                'detail': self._detail,
                'error': self._error,
                'groups': self._groups_count,
                'received': self._received,
                'lastHeartbeat': int(self._last_heartbeat),
                'lastMessage': int(self._last_message),
            }
