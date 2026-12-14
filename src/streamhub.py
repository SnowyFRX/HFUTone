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
    cmd = [
        ff, '-hide_banner', '-nostdin', '-loglevel', 'error',
        '-rw_timeout', str(int(rw_timeout_us)),
        '-fflags', '+nobuffer+discardcorrupt', '-flags', 'low_delay',
        '-probesize', '65536', '-analyzeduration', '300000',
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


class StreamHub:
    """全局单通道互斥的流转发管理器。"""

    def __init__(self, max_streams: int = MAX_ACTIVE_STREAMS,
                 ffmpeg_finder=None, spawner=None) -> None:
        self._max_streams = max(1, int(max_streams))
        self._find_ffmpeg = ffmpeg_finder or hfutplay.find_ffmpeg
        self._spawner = spawner
        self._lock = threading.Lock()
        self._active: dict[str, FlvSession] = {}

    def has_ffmpeg(self) -> bool:
        return bool(self._find_ffmpeg())

    def open_flv(self, channel: str, url: str, *, with_audio: bool = False) -> FlvSession:
        """为指定通道打开 HTTP-FLV 转发会话；同通道旧进程会被立即清理。"""
        ch = re.sub(r'[^a-zA-Z0-9_-]', '', str(channel or 'ppt'))[:24] or 'ppt'
        ff = self._find_ffmpeg()
        if not ff:
            raise RuntimeError('未找到 ffmpeg，无法进行 HTTP-FLV 转封装')
        cmd = build_flv_cmd(ff, url, with_audio=with_audio)

        evict: list[FlvSession] = []
        with self._lock:
            old = self._active.pop(ch, None)
            if old is not None:
                evict.append(old)
            while len(self._active) >= self._max_streams:
                oldest_key = min(self._active, key=lambda k: self._active[k].started_at)
                evict.append(self._active.pop(oldest_key))
        for sess in evict:
            sess.close()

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
        with self._lock:
            prev = self._active.get(ch)
            self._active[ch] = sess
        if prev is not None and prev is not sess:
            prev.close()
        return sess

    def _detach(self, channel: str, sess: FlvSession) -> None:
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
                    'bytes': s.bytes_sent,
                    'seconds': int(max(0.0, time.time() - s.started_at)),
                    'error': s._err_tail,
                }
                for ch, s in self._active.items()
            }
        return {
            'hasFfmpeg': self.has_ffmpeg(),
            'activeCount': len(channels),
            'channels': channels,
        }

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
        if url.lower().startswith(('rtmp://', 'rtmps://')):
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
