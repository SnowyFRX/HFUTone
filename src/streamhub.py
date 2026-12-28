"""streamhub.py —— 低延迟直播无损转封装转发器（RTMP → HTTP-FLV）与 HLS 代理辅助。

设计目标：
  1. 桌面端 WebView2 原生支持 H.264/AAC 硬解，不再需要 mpv 独立进程与 ffmpeg 软解 MJPEG；
  2. 通过 `ffmpeg -c:v copy -f flv pipe:1` 无损转封装，保留 RTMP 1~2s 低延迟且 CPU 近乎 0%；
  3. 非老师流（PPT/学生）强制 `-an` 剥离音轨，避免学生流异常音频包击穿浏览器 MSE 解码器；
  4. 单通道互斥（刷新/切流立刻杀旧进程）、`-rw_timeout` 断流防挂死、Windows Job Object
     保证主进程意外退出时内核自动清理全部 `ffmpeg` 子进程。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
from typing import Iterator

import hfutplay
import rtmp2flv


MAX_ACTIVE_STREAMS = 4
DEFAULT_RW_TIMEOUT_US = 10_000_000       # 10s 无数据自动退出，防 stdout.read() 死等


class _WindowsJobObject:
    """Windows Job Object：主进程退出（含强杀）时内核自动终止所有子 ffmpeg 进程。"""

    def __init__(self) -> None:
        self._handle = None
        if sys.platform != 'win32':
            return
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.windll.kernel32
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return

            class _BasicLimit(ctypes.Structure):
                _fields_ = [
                    ('PerProcessUserTimeLimit', ctypes.c_int64),
                    ('PerJobUserTimeLimit', ctypes.c_int64),
                    ('LimitFlags', wintypes.DWORD),
                    ('MinimumWorkingSetSize', ctypes.c_size_t),
                    ('MaximumWorkingSetSize', ctypes.c_size_t),
                    ('ActiveProcessLimit', wintypes.DWORD),
                    ('Affinity', ctypes.c_size_t),
                    ('PriorityClass', wintypes.DWORD),
                    ('SchedulingClass', wintypes.DWORD),
                ]

            class _IoCounters(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in (
                    'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                    'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount',
                )]

            class _ExtLimit(ctypes.Structure):
                _fields_ = [
                    ('BasicLimitInformation', _BasicLimit),
                    ('IoInfo', _IoCounters),
                    ('ProcessMemoryLimit', ctypes.c_size_t),
                    ('JobMemoryLimit', ctypes.c_size_t),
                    ('PeakProcessMemoryUsed', ctypes.c_size_t),
                    ('PeakJobMemoryUsed', ctypes.c_size_t),
                ]

            info = _ExtLimit()
            info.BasicLimitInformation.LimitFlags = 0x2000      # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = k32.SetInformationJobObject(
                job, 9, ctypes.byref(info), ctypes.sizeof(info))
            if ok:
                self._handle = job
            else:
                k32.CloseHandle(job)
        except Exception:                                       # noqa: BLE001
            self._handle = None

    def assign(self, pid: int) -> bool:
        if not self._handle or not pid or sys.platform != 'win32':
            return False
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            # PROCESS_SET_QUOTA (0x0100) | PROCESS_TERMINATE (0x0001)
            hproc = k32.OpenProcess(0x0101, False, int(pid))
            if not hproc:
                return False
            try:
                return bool(k32.AssignProcessToJobObject(self._handle, hproc))
            finally:
                k32.CloseHandle(hproc)
        except Exception:                                       # noqa: BLE001
            return False


_JOB = _WindowsJobObject()


def is_allowed_stream_url(url: str, extra_hosts: set[str] | None = None) -> bool:
    """校验待转发的流地址，防止本地 HTTP 代理被滥用为任意内网 SSRF。"""
    s = str(url or '').strip()
    if not s:
        return False
    try:
        p = urllib.parse.urlsplit(s)
    except ValueError:
        return False
    if p.scheme.lower() not in ('rtmp', 'rtmps', 'http', 'https'):
        return False
    host = (p.hostname or '').lower()
    if not host or host in ('localhost', '127.0.0.1', '::1', '0.0.0.0'):
        return False
    if host.startswith('169.254.'):
        return False
    if extra_hosts and host in {h.lower() for h in extra_hosts if h}:
        return True
    if host.startswith('172.31.') or host.endswith('.hfut.edu.cn') or host == 'hfut.edu.cn':
        return True
    return False


def build_flv_cmd(ff: str, url: str, *, with_audio: bool = False,
                  rw_timeout_us: int = DEFAULT_RW_TIMEOUT_US) -> list[str]:
    """构造低延迟无损转封装 HTTP-FLV 的 ffmpeg 命令。

    PPT/学生流必须加 `-an`：实测学生流存在异常音频包，不剥离会击穿浏览器 MSE。
    """
    # 有音轨的老师摄像头流码率高，单个 1080p 关键帧常超 64KB；探测窗口过小会导致
    # ffmpeg 在读到 AAC 音频流参数前就结束探测，首次打开输出无声 FLV。
    probesize = '524288' if with_audio else '65536'
    analyzeduration = '1000000' if with_audio else '300000'
    cmd = [
        ff, '-hide_banner', '-nostdin', '-loglevel', 'error',
        '-rw_timeout', str(int(rw_timeout_us)),
        '-fflags', '+nobuffer+discardcorrupt', '-flags', 'low_delay',
        '-probesize', probesize, '-analyzeduration', analyzeduration,
    ]
    if url.lower().startswith(('rtmp://', 'rtmps://')):
        cmd += ['-rtmp_live', 'live', '-rtmp_buffer', '100']
    cmd += ['-i', url, '-c:v', 'copy']
    if with_audio:
        cmd += ['-c:a', 'copy']
    else:
        cmd += ['-an']
    cmd += [
        '-sn', '-dn',
        '-flush_packets', '1', '-max_delay', '0',
        '-f', 'flv', '-flvflags', 'no_duration_filesize', 'pipe:1',
    ]
    return cmd


def rewrite_hls_playlist(text: str, base_url: str,
                         proxy_prefix: str = '/api/live/hls?url=') -> str:
    """将 m3u8 内的相对/绝对分片与密钥 URI 重写为本地代理地址，消除浏览器 CORS 拦截。"""
    def _wrap(uri: str) -> str:
        full = urllib.parse.urljoin(base_url, uri.strip())
        return proxy_prefix + urllib.parse.quote(full, safe='')

    out: list[str] = []
    for raw_line in (text or '').splitlines():
        line = raw_line.strip()
        if not line:
            out.append(raw_line)
            continue
        if line.startswith('#'):
            if 'URI="' in line:
                line = re.sub(
                    r'URI="([^"]+)"',
                    lambda m: 'URI="' + _wrap(m.group(1)) + '"',
                    line,
                )
            out.append(line)
            continue
        out.append(_wrap(line))
    return '\n'.join(out) + '\n'


def _terminate_proc(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    pass
    except OSError:
        pass
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None:
            try:
                pipe.close()
            except OSError:
                pass


class JpegFrameSplitter:
    """把 ffmpeg `image2pipe -vcodec mjpeg` 字节流按 SOI(FFD8)/EOI(FFD9) 切成完整 JPEG 帧。"""

    MAX_PENDING = 16 * 1024 * 1024

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, chunk: bytes) -> list[bytes]:
        if not chunk:
            return []
        self._buf.extend(chunk)
        frames: list[bytes] = []
        data = self._buf
        search_from = 0
        consumed = 0
        while True:
            soi = data.find(b'\xff\xd8', search_from)
            if soi < 0:
                # 保留末尾 1 字节，防 FF | D8 跨 chunk 断裂
                consumed = max(consumed, len(data) - 1)
                break
            eoi = data.find(b'\xff\xd9', soi + 2)
            if eoi < 0:
                consumed = soi
                break
            frames.append(bytes(data[soi:eoi + 2]))
            consumed = eoi + 2
            search_from = consumed
        if consumed > 0:
            del data[:consumed]
        if len(data) > self.MAX_PENDING:
            data.clear()
        return frames


def build_frame_stream_cmd(
    ff: str,
    url: str,
    *,
    fps: float = 1.0,
    rw_timeout_us: int = DEFAULT_RW_TIMEOUT_US,
) -> list[str]:
    """构造单连接持续吐 JPEG 帧的 ffmpeg 命令，避免逐帧冷启动重握手。"""
    safe_fps = max(0.2, min(float(fps or 1.0), 5.0))
    cmd = [
        ff, '-hide_banner', '-nostdin', '-loglevel', 'error',
        '-rw_timeout', str(int(rw_timeout_us)),
        '-fflags', '+nobuffer+discardcorrupt', '-flags', 'low_delay',
        '-probesize', '131072', '-analyzeduration', '500000',
    ]
    low = url.lower()
    if '.m3u8' in low:
        cmd += ['-live_start_index', '-1']
    if low.startswith(('rtmp://', 'rtmps://')):
        cmd += ['-rtmp_live', 'live', '-rtmp_buffer', '100']
    cmd += [
        '-i', url, '-map', '0:v:0', '-an', '-sn', '-dn',
        '-vf', f'fps={safe_fps:.2f}',
        '-pix_fmt', 'yuvj420p', '-q:v', '3', '-threads', '1',
        '-flush_packets', '1', '-max_delay', '0',
        '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1',
    ]
    return cmd


class FlvSession:
    """单路 HTTP-FLV 转发会话，确保退出/断开时必杀子进程。"""

    def __init__(self, hub: 'StreamHub', channel: str, url: str,
                 proc: subprocess.Popen, with_audio: bool) -> None:
        self._hub = hub
        self.channel = channel
        self.url = url
        self.with_audio = bool(with_audio)
        self.proc = proc
        self.started_at = time.time()
        self.bytes_sent = 0
        self._closed = False
        self._lock = threading.Lock()
        self._err_tail = ''
        threading.Thread(target=self._drain_stderr, name=f'flv-err-{channel}', daemon=True).start()

    def _drain_stderr(self) -> None:
        err = self.proc.stderr
        if err is None:
            return
        while True:
            try:
                line = err.readline()
            except (OSError, ValueError):
                break
            if not line:
                break
            s = line.decode('utf-8', 'replace').strip()
            if s:
                self._err_tail = (self._err_tail + '\n' + s)[-800:]

    @property
    def alive(self) -> bool:
        return not self._closed and self.proc.poll() is None

    def iter_chunks(self, chunk_size: int = 16384) -> Iterator[bytes]:
        out = self.proc.stdout
        if out is None:
            return
        while not self._closed:
            try:
                chunk = out.read(chunk_size)
            except (OSError, ValueError):
                break
            if not chunk:
                break
            self.bytes_sent += len(chunk)
            yield chunk

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        _terminate_proc(self.proc)
        self._hub._detach(self.channel, self)


class PureRtmpFlvSession:
    """无 ffmpeg 环境（安卓端）使用的纯 Python RTMP → HTTP-FLV 无损转发会话。"""

    def __init__(self, hub: 'StreamHub', channel: str, url: str,
                 client: rtmp2flv.RtmpClient, with_audio: bool) -> None:
        self._hub = hub
        self.channel = channel
        self.url = url
        self.with_audio = bool(with_audio)
        self.client = client
        self.backend = 'rtmp2flv'
        self.started_at = time.time()
        self.bytes_sent = 0
        self._closed = False
        self._lock = threading.Lock()
        self._err_tail = ''

    @property
    def alive(self) -> bool:
        return not self._closed and not self.client.closed

    def iter_chunks(self, chunk_size: int = 16384) -> Iterator[bytes]:
        try:
            for tag_chunk in rtmp2flv.iter_flv_from_client(self.client, with_audio=self.with_audio):
                if self._closed:
                    break
                self.bytes_sent += len(tag_chunk)
                yield tag_chunk
        except Exception as e:                                  # noqa: BLE001
            if not self._closed:
                self._err_tail = str(e)[-400:]

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.client.close()
        self._hub._detach(self.channel, self)


class StreamHub:
    """全局单通道互斥的流转发管理器（桌面优先 ffmpeg，安卓自动走纯 Python RTMP→FLV）。"""

    def __init__(self, max_streams: int = MAX_ACTIVE_STREAMS,
                 ffmpeg_finder=None, spawner=None, rtmp_factory=None) -> None:
        self._max_streams = max(1, int(max_streams))
        self._find_ffmpeg = ffmpeg_finder or hfutplay.find_ffmpeg
        self._spawner = spawner
        self._rtmp_factory = rtmp_factory or rtmp2flv.RtmpClient
        self._lock = threading.Lock()
        self._active: dict[str, FlvSession | PureRtmpFlvSession] = {}

    def has_ffmpeg(self) -> bool:
        return bool(self._find_ffmpeg())

    def can_flv(self, url: str = '') -> bool:
        """当前环境是否支持低延迟 HTTP-FLV 转发：有 ffmpeg 均可，无 ffmpeg 时 RTMP 源走纯 Python 转发。"""
        if self.has_ffmpeg():
            return True
        if not url:
            return True
        return str(url).strip().lower().startswith(('rtmp://', 'rtmps://'))

    def open_flv(self, channel: str, url: str, *, with_audio: bool = False) -> FlvSession | PureRtmpFlvSession:
        """为指定通道打开 HTTP-FLV 转发会话；同通道旧进程/旧连接会被立即清理。"""
        ch = re.sub(r'[^a-zA-Z0-9_-]', '', str(channel or 'ppt'))[:24] or 'ppt'
        ff = self._find_ffmpeg()
        use_pure_rtmp = (not ff) and str(url or '').strip().lower().startswith(('rtmp://', 'rtmps://'))
        if not ff and not use_pure_rtmp:
            raise RuntimeError('未找到 ffmpeg，且该流不是 RTMP 地址，无法进行 HTTP-FLV 转封装')

        evict: list[FlvSession | PureRtmpFlvSession] = []
        with self._lock:
            old = self._active.pop(ch, None)
            if old is not None:
                evict.append(old)
            while len(self._active) >= self._max_streams:
                oldest_key = min(self._active, key=lambda k: self._active[k].started_at)
                evict.append(self._active.pop(oldest_key))
        for sess in evict:
            sess.close()
        if evict:
            # 关掉旧 RTMP 会话后给源端一点时间释放连接。
            # 切换流时如果立刻起新 ffmpeg，源端可能还认为旧会话在，
            # 新连接被拒或首帧很慢 —— 前端 10 秒看门狗就会误判 FLV 不可用，
            # 进而降级 HLS（延迟 7 秒）。150ms 换切流成功率，值得。
            time.sleep(0.15)

        if use_pure_rtmp:
            client = self._rtmp_factory(url, connect_timeout=5.0, rw_timeout=10.0)
            try:
                client.connect_and_play()
            except Exception:
                client.close()
                raise
            sess: FlvSession | PureRtmpFlvSession = PureRtmpFlvSession(
                self, ch, url, client, with_audio=with_audio,
            )
        else:
            cmd = build_flv_cmd(ff, url, with_audio=with_audio)
            kw: dict = {
                'stdout': subprocess.PIPE,
                'stderr': subprocess.PIPE,
                'stdin': subprocess.DEVNULL,
                'bufsize': 0,
            }
            if sys.platform == 'win32':
                kw['creationflags'] = 0x08000000                    # CREATE_NO_WINDOW
            proc = self._spawner(cmd, **kw) if self._spawner else subprocess.Popen(cmd, **kw)
            _JOB.assign(getattr(proc, 'pid', 0))
            sess = FlvSession(self, ch, url, proc, with_audio=with_audio)

        extra_evict: list[FlvSession | PureRtmpFlvSession] = []
        with self._lock:
            prev = self._active.get(ch)
            self._active[ch] = sess
            while len(self._active) > self._max_streams:
                oldest_key = min(
                    (k for k in self._active if k != ch),
                    key=lambda k: self._active[k].started_at,
                    default=None,
                )
                if oldest_key is None:
                    break
                extra_evict.append(self._active.pop(oldest_key))
        if prev is not None and prev is not sess:
            prev.close()
        for old_sess in extra_evict:
            old_sess.close()
        return sess

    def _detach(self, channel: str, sess: FlvSession | PureRtmpFlvSession) -> None:
        with self._lock:
            if self._active.get(channel) is sess:
                self._active.pop(channel, None)

    def stop_channel(self, channel: str) -> bool:
        ch = re.sub(r'[^a-zA-Z0-9_-]', '', str(channel or ''))[:24]
        with self._lock:
            sess = self._active.pop(ch, None)
        if sess is not None:
            sess.close()
            return True
        return False

    def stop_all(self) -> int:
        with self._lock:
            items = list(self._active.values())
            self._active.clear()
        for s in items:
            s.close()
        return len(items)

    def snapshot(self) -> dict:
        with self._lock:
            channels = {
                ch: {
                    'url': s.url,
                    'alive': s.alive,
                    'withAudio': s.with_audio,
                    'backend': getattr(s, 'backend', 'ffmpeg'),
                    'bytes': s.bytes_sent,
                    'seconds': int(max(0.0, time.time() - s.started_at)),
                    'error': s._err_tail,
                }
                for ch, s in self._active.items()
            }
        has_ff = self.has_ffmpeg()
        return {
            'hasFfmpeg': has_ff,
            'canFlv': True,
            'flvBackend': 'ffmpeg' if has_ff else 'rtmp2flv',
            'activeCount': len(channels),
            'channels': channels,
        }

    def active_channel_url(self, channel: str = 'ppt') -> str:
        """返回指定通道当前活跃的 FLV 源地址（无则返回任意活跃通道或空串）。"""
        ch = re.sub(r'[^a-zA-Z0-9_-]', '', str(channel or 'ppt'))[:24] or 'ppt'
        with self._lock:
            sess = self._active.get(ch)
            if sess is not None and sess.alive:
                return sess.url
            for s in self._active.values():
                if s.alive:
                    return s.url
        return ''

    def iter_frames(
        self,
        url: str,
        *,
        fps: float = 1.0,
        stop_event: threading.Event | None = None,
        rw_timeout_us: int = DEFAULT_RW_TIMEOUT_US,
    ) -> Iterator[bytes]:
        """单条 ffmpeg 长连接持续输出 JPEG 帧；stop_event 置位时立即终止子进程。"""
        ff = self._find_ffmpeg()
        if not ff or not url:
            return
        cmd = build_frame_stream_cmd(ff, url, fps=fps, rw_timeout_us=rw_timeout_us)
        kw: dict = {
            'stdout': subprocess.PIPE,
            'stderr': subprocess.DEVNULL,
            'stdin': subprocess.DEVNULL,
            'bufsize': 0,
        }
        if sys.platform == 'win32':
            kw['creationflags'] = 0x08000000
        try:
            proc = self._spawner(cmd, **kw) if self._spawner else subprocess.Popen(cmd, **kw)
        except OSError:
            return
        _JOB.assign(getattr(proc, 'pid', 0))

        watch_done = threading.Event()
        if stop_event is not None:
            def _killer() -> None:
                while not watch_done.is_set():
                    if stop_event.wait(0.25):
                        _terminate_proc(proc)
                        break
            threading.Thread(target=_killer, name='ff-frame-stop', daemon=True).start()

        splitter = JpegFrameSplitter()
        out = proc.stdout
        try:
            if out is None:
                return
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                try:
                    chunk = out.read(16384)
                except (OSError, ValueError):
                    break
                if not chunk:
                    break
                for frame in splitter.feed(chunk):
                    if stop_event is not None and stop_event.is_set():
                        return
                    yield frame
        finally:
            watch_done.set()
            _terminate_proc(proc)

    def grab_frame(self, url: str, timeout: float = 5.0) -> bytes | None:
        """按需抓一帧 JPEG（0 常驻 CPU），供雨课堂/学习通动态码服务端兜底扫描。"""
        ff = self._find_ffmpeg()
        if not ff or not url:
            return None
        cmd = [
            ff, '-hide_banner', '-nostdin', '-loglevel', 'error',
            '-rw_timeout', str(int(max(2.0, timeout) * 1_000_000)),
            '-fflags', '+nobuffer+discardcorrupt', '-flags', 'low_delay',
            '-probesize', '65536', '-analyzeduration', '0',
            '-thread_type', 'slice',
        ]
        low = url.lower()
        if '.m3u8' in low:
            cmd += ['-live_start_index', '-1']
        if low.startswith(('rtmp://', 'rtmps://')):
            cmd += ['-rtmp_live', 'live', '-rtmp_buffer', '100']
        cmd += [
            '-i', url, '-an', '-sn', '-dn',
            '-vframes', '1', '-pix_fmt', 'yuvj420p', '-q:v', '4',
            '-flush_packets', '1', '-max_delay', '0',
            '-f', 'image2pipe', '-vcodec', 'mjpeg', 'pipe:1',
        ]
        kw: dict = {'stdout': subprocess.PIPE, 'stderr': subprocess.DEVNULL, 'stdin': subprocess.DEVNULL}
        if sys.platform == 'win32':
            kw['creationflags'] = 0x08000000
        try:
            proc = subprocess.Popen(cmd, **kw)
            _JOB.assign(getattr(proc, 'pid', 0))
            try:
                out, _ = proc.communicate(timeout=max(2.0, timeout + 1.0))
            except subprocess.TimeoutExpired:
                _terminate_proc(proc)
                return None
            if out and out.startswith(b'\xff\xd8'):
                return out
            return None
        except OSError:
            return None


HUB = StreamHub()
