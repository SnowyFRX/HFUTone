"""liveqr.py —— 学习通 / 雨课堂统一后台异步直播截码监视器（LiveQrWatcher）。

设计要点（吸收 hfut-classroom LiveQrWatcher 架构并针对 HFUTone 双端双平台增强）：
  1. 后台异步盯流，彻底不阻塞 AutoSignEngine 主轮询线程；
  2. 同一活动（platform:id）严格去重防重入，全局并发上限（默认 2 路）防资源泄漏；
  3. 桌面端复用单条 ffmpeg 长连接（StreamHub.iter_frames），安卓端优先单条 RTMP
     长连接持续关键帧（rtmp2flv.iter_h264_keyframes + MediaCodec）并无缝回退 HLS .ts；
  4. 按 last_text 去重：同一张未刷新的二维码绝不重复提交，画面一换新码（学习通 ~10s /
     雨课堂 ~5s）立即重提，直到签上、活动结束或超时；
  5. 断流自动检测（stall_timeout=20s）+ 间隔重连（restart_delay=3s）；
  6. 静默宽限期（默认 35s）：先静默盯流，签上零打扰；超时未出码再温和提示一次，
     同时后台继续盯流直至结束，且手动签上/切校外/停守护时随时 cancel 回收连接。
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable, Iterator


class _WatchTask:
    __slots__ = (
        'key', 'platform', 'course_name', 'label', 'stop_event', 'started_at',
        'max_duration', 'frames', 'hits', 'last_error',
    )

    def __init__(self, key: str, course_name: str, label: str, max_duration: float) -> None:
        self.key = key
        self.platform = key.split(':', 1)[0] if ':' in key else 'live'
        self.course_name = course_name
        self.label = label
        self.stop_event = threading.Event()
        self.started_at = time.time()
        self.max_duration = float(max_duration)
        self.frames = 0
        self.hits = 0
        self.last_error = ''


class LiveQrWatcher:
    """学习通 + 雨课堂共用的后台异步 PPT 直播二维码监视器。"""

    # 教室暂未推流时的阶梯退避（秒）：最多探 4 次（约 55s）仍无流即停，不空转 5 分钟耗电
    NO_STREAM_BACKOFF = (12.0, 18.0, 25.0)

    def __init__(
        self,
        code_stream_factory: Callable[
            [str, tuple, str, threading.Event, Callable[[bytes], None]],
            Iterator[dict],
        ],
        *,
        campus_check: Callable[[], bool] | None = None,
        on_state_change: Callable[[bool, float], None] | None = None,
        max_concurrent: int = 2,
        stall_timeout: float = 20.0,
        restart_delay: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._stream_factory = code_stream_factory
        self._campus_check = campus_check
        self._on_state_change = on_state_change
        self._max_concurrent = max(1, int(max_concurrent))
        self._stall_timeout = max(2.0, float(stall_timeout))
        self._restart_delay = max(0.05, float(restart_delay))
        self._clock = clock

        self._lock = threading.Lock()
        self._tasks: dict[str, _WatchTask] = {}
        self._latest_frame: bytes = b''
        self._latest_frame_at: float = 0.0
        self._latest_frame_seq: int = 0

    def is_watching(self, key: str) -> bool:
        with self._lock:
            return str(key or '') in self._tasks

    def latest_frame(self, max_age: float = 3.0) -> tuple[int, bytes, float]:
        """返回最近一次直播截帧缓存 (seq, jpeg_bytes, wall_ts)，供 /api/ykt/live_qr 零开销复用。"""
        with self._lock:
            if self._latest_frame and (time.time() - self._latest_frame_at) <= max_age:
                return self._latest_frame_seq, self._latest_frame, self._latest_frame_at
        return 0, b'', 0.0

    def _record_frame(self, frame: bytes) -> None:
        if not frame:
            return
        with self._lock:
            self._latest_frame = frame
            self._latest_frame_at = time.time()
            self._latest_frame_seq += 1

    def _emit_state_change(self) -> None:
        cb = self._on_state_change
        if cb is None:
            return
        now = time.time()
        with self._lock:
            if not self._tasks:
                active = False
                max_rem = 0.0
            else:
                active = True
                max_rem = max(
                    (max(10.0, t.max_duration - max(0.0, now - t.started_at)) for t in self._tasks.values()),
                    default=60.0,
                ) + 12.0
        try:
            cb(active, max_rem)
        except Exception:                                      # noqa: BLE001
            pass

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            active: dict[str, dict[str, Any]] = {}
            items: list[dict[str, Any]] = []
            for k, t in self._tasks.items():
                entry = {
                    'key': k,
                    'platform': t.platform,
                    'course': t.course_name,
                    'label': t.label,
                    'frames': t.frames,
                    'hits': t.hits,
                    'seconds': int(max(0.0, now - t.started_at)),
                    'maxDuration': int(t.max_duration),
                }
                active[k] = entry
                items.append(entry)
        return {'activeCount': len(items), 'tasks': active, 'list': items}

    def cancel(self, key: str) -> bool:
        k = str(key or '')
        with self._lock:
            task = self._tasks.get(k)
        if task is None:
            return False
        task.stop_event.set()
        return True

    def cancel_all(self) -> int:
        with self._lock:
            tasks = list(self._tasks.values())
        for t in tasks:
            t.stop_event.set()
        return len(tasks)

    def watch(
        self,
        *,
        key: str,
        course_name: str,
        hosts: tuple,
        label: str,
        max_duration: float,
        sign_fn: Callable[[str], dict],
        on_done: Callable[[dict], None] | None = None,
        on_still_watching: Callable[[dict], None] | None = None,
        soft_notify_after: float = 35.0,
        match_url: Callable[[str], bool] | None = None,
        max_no_stream_retries: int | None = None,
    ) -> bool:
        """启动后台异步盯流；已在盯同一 key 或成功启动返回 True，满载/非法参数返回 False。"""
        k = str(key or '').strip()
        if not k:
            return False
        with self._lock:
            if k in self._tasks:
                return True
            if len(self._tasks) >= self._max_concurrent:
                return False
            task = _WatchTask(k, str(course_name or ''), str(label or ''), max(5.0, float(max_duration)))
            self._tasks[k] = task

        th = threading.Thread(
            target=self._run,
            args=(task, hosts, sign_fn, on_done, on_still_watching,
                  float(soft_notify_after or 0.0), match_url, max_no_stream_retries),
            name=f'liveqr-{k[:24]}',
            daemon=True,
        )
        self._emit_state_change()
        th.start()
        return True

    def _run(
        self,
        task: _WatchTask,
        hosts: tuple,
        sign_fn: Callable[[str], dict],
        on_done: Callable[[dict], None] | None,
        on_still_watching: Callable[[dict], None] | None,
        soft_notify_after: float,
        match_url: Callable[[str], bool] | None,
        max_no_stream_retries: int | None = None,
    ) -> None:
        started_m = self._clock()
        deadline = started_m + task.max_duration
        last_text = ''
        no_stream_count = 0
        soft_notified = threading.Event()
        finished = threading.Event()
        outcome: dict[str, Any] = {
            'status': 'not_seen',
            'signed': False,
            'detail': '',
            'frames': 0,
            'hits': 0,
        }

        def _fire_soft_once() -> None:
            if on_still_watching is None or soft_notify_after <= 0.0:
                return
            if finished.is_set() or task.stop_event.is_set():
                return
            if soft_notified.is_set():
                return
            soft_notified.set()
            try:
                on_still_watching({
                    'key': task.key,
                    'course': task.course_name,
                    'frames': task.frames,
                    'hits': task.hits,
                    'elapsed': max(0.0, self._clock() - started_m),
                })
            except Exception:                                  # noqa: BLE001
                pass

        # 独立宽限期定时器：即使当前帧源处于拉流/重连中，也能在 soft_notify_after 准时温和提示一次
        soft_timer: threading.Timer | None = None
        if on_still_watching is not None and soft_notify_after > 0.0 and soft_notify_after < task.max_duration:
            soft_timer = threading.Timer(soft_notify_after, _fire_soft_once)
            soft_timer.daemon = True
            soft_timer.start()

        try:
            while not task.stop_event.is_set() and self._clock() < deadline:
                if self._campus_check is not None:
                    try:
                        if not self._campus_check():
                            outcome = {
                                'status': 'offline',
                                'signed': False,
                                'detail': '校外网络：截码需要校园网或 VPN',
                                'frames': task.frames,
                                'hits': task.hits,
                            }
                            return
                    except Exception:                          # noqa: BLE001
                        pass

                attempt_stop = threading.Event()
                last_activity = [self._clock()]

                def _stall_guard(ev: threading.Event, act: list[float]) -> None:
                    while not ev.is_set() and not task.stop_event.is_set():
                        now_g = self._clock()
                        if now_g >= deadline:
                            ev.set()
                            return
                        if (now_g - act[0]) >= self._stall_timeout:
                            task.last_error = task.last_error or '直播画面长时间无新帧'
                            ev.set()
                            return
                        if task.stop_event.wait(0.4):
                            ev.set()
                            return

                guard_th = threading.Thread(
                    target=_stall_guard,
                    args=(attempt_stop, last_activity),
                    name=f'liveqr-guard-{task.key[:16]}',
                    daemon=True,
                )
                guard_th.start()

                done_now = False
                permanent_abort = False
                saw_no_stream = False
                gen = None
                try:
                    gen = self._stream_factory(
                        task.course_name, hosts, task.label, attempt_stop, self._record_frame,
                    )
                    for item in gen:
                        last_activity[0] = self._clock()
                        if task.stop_event.is_set() or self._clock() >= deadline:
                            break
                        if soft_notify_after > 0.0 and (last_activity[0] - started_m) >= soft_notify_after:
                            _fire_soft_once()
                        if not isinstance(item, dict):
                            continue
                        if item.get('fatal'):
                            task.last_error = str(item.get('note') or task.last_error)
                            if item.get('permanent'):
                                outcome = {
                                    'status': str(item.get('status') or 'blocked'),
                                    'signed': False,
                                    'detail': task.last_error,
                                    'frames': task.frames,
                                    'hits': task.hits,
                                }
                                permanent_abort = True
                            elif item.get('no_stream'):
                                saw_no_stream = True
                            break
                        no_stream_count = 0
                        task.frames += 1
                        if item.get('note') and not item.get('ok'):
                            task.last_error = str(item.get('note') or '')
                        if not (item.get('ok') and item.get('urls')):
                            continue

                        urls = [str(u or '').strip() for u in (item.get('urls') or []) if str(u or '').strip()]
                        picked_url = ''
                        for cand in urls:
                            if match_url is not None:
                                try:
                                    if not match_url(cand):
                                        continue
                                except Exception:              # noqa: BLE001
                                    continue
                            picked_url = cand
                            break
                        if not picked_url:
                            continue
                        # 同一张未刷新的二维码只提交一次；画面一换新码立刻重试
                        if picked_url == last_text:
                            continue
                        last_text = picked_url
                        task.hits += 1
                        try:
                            res = sign_fn(picked_url) or {}
                        except Exception as exc:               # noqa: BLE001
                            task.last_error = str(exc)[:120]
                            continue
                        if res.get('done'):
                            outcome = {
                                'status': str(res.get('status') or ('signed' if res.get('signed') else 'failed')),
                                'signed': bool(res.get('signed')),
                                'detail': str(res.get('detail') or ''),
                                'frames': task.frames,
                                'hits': task.hits,
                                'raw': res.get('raw'),
                            }
                            done_now = True
                            break
                        err_msg = str(res.get('detail') or '')
                        if err_msg:
                            task.last_error = err_msg
                except Exception as exc:                       # noqa: BLE001
                    if not task.stop_event.is_set():
                        task.last_error = str(exc)[:120]
                finally:
                    attempt_stop.set()
                    if gen is not None and hasattr(gen, 'close'):
                        try:
                            gen.close()
                        except Exception:                      # noqa: BLE001
                            pass

                if done_now or permanent_abort:
                    return
                if task.stop_event.is_set() or self._clock() >= deadline:
                    break
                if saw_no_stream:
                    no_stream_count += 1
                    limit = (len(self.NO_STREAM_BACKOFF) if max_no_stream_retries is None
                             else max(1, int(max_no_stream_retries)))
                    if no_stream_count > limit:
                        break
                    idx = min(no_stream_count - 1, len(self.NO_STREAM_BACKOFF) - 1)
                    wait_delay = self.NO_STREAM_BACKOFF[idx]
                else:
                    wait_delay = self._restart_delay
                # 重连前短歇，可被 cancel 立刻打断
                rem = deadline - self._clock()
                if rem <= 0.0:
                    break
                if task.stop_event.wait(min(wait_delay, rem)):
                    break

            if task.stop_event.is_set():
                outcome = {
                    'status': 'cancelled',
                    'signed': False,
                    'detail': '已停止',
                    'frames': task.frames,
                    'hits': task.hits,
                }
            elif task.hits > 0:
                outcome = {
                    'status': 'failed',
                    'signed': False,
                    'detail': f'识别到签到二维码 {task.hits} 次但提交未成功'
                              + (f'：{task.last_error}' if task.last_error else ''),
                    'frames': task.frames,
                    'hits': task.hits,
                }
            else:
                outcome = {
                    'status': 'not_seen',
                    'signed': False,
                    'detail': f'直播画面中未出现{task.label}签到二维码'
                              + (f'（{task.last_error}）' if task.frames == 0 and task.last_error else ''),
                    'frames': task.frames,
                    'hits': 0,
                }
        finally:
            finished.set()
            if soft_timer is not None:
                soft_timer.cancel()
            with self._lock:
                if self._tasks.get(task.key) is task:
                    self._tasks.pop(task.key, None)
            self._emit_state_change()
            if on_done is not None and outcome.get('status') != 'cancelled':
                try:
                    on_done(outcome)
                except Exception:                              # noqa: BLE001
                    pass
