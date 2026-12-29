"""server_live.py —— 教室直播选流、PPT 截码源、安卓保活桥接与桌面端自动推流守护。

通过 `_sv()` 延迟读取 `server` 模块中的状态与可 monkeypatch 依赖（如 `STATE`、
`JW`、`PPT_RELAY`、`STREAM_HUB`、`read_creds`、`open_players` 等），保证既有单测
对 `server.*` 的替换完全生效。
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request

import jwschedule
import streamhub
import yktqr
from hfutlive import HfutLive, check_intranet, friendly_error


def _sv():
    mod = sys.modules.get('server')
    return mod if mod is not None else sys.modules['__main__']


LIVE_WORDS = ('正在直播', '直播中', '直播', '进行中')
_PRELIVE_HOSTS = tuple(yktqr.CX_HOSTS) + tuple(yktqr.YKT_HOSTS)

_CAMPUS_NET_CACHE: tuple[float, bool] = (0.0, False)
_ANDROID_SVC_CLS = None
_ANDROID_SVC_PROBED = False

_AUTOPILOT_LOCK = threading.Lock()
_AUTOPILOT_STARTED = False
_AUTOPILOT_WAKE = threading.Event()
_AUTOPILOT_REFRESH_WAIT_SEC = 30.0     # 待播时每 30 秒重拉课表感知开播
_AUTOPILOT_REFRESH_LIVE_SEC = 60.0     # 在播时每 60 秒重拉课表感知下播


def _serialize_live_streams(streams: list[dict] | None) -> list[dict]:
    """把 live_detail.itemList 整理成前端 <video> 播放器可直接消费的通道列表。"""
    out: list[dict] = []
    seen_keys: set[str] = set()
    for idx, s in enumerate(streams or []):
        name = str(s.get('name') or '').strip()
        low = name.lower()
        if 'ppt' in low or '课件' in name or '板书' in name or 'pgm' in low:
            key = 'ppt'
        elif '老师' in name:
            key = 'teacher'
        elif '学生' in name:
            key = 'student'
        else:
            key = f'ch{idx}'
        if key in seen_keys:
            key = f'{key}_{idx}'
        seen_keys.add(key)
        out.append({
            'key': key,
            'name': name or key.upper(),
            'rtmp': str(s.get('rtmp') or ''),
            'hls': str(s.get('hls') or ''),
            'withAudio': bool(HfutLive.wants_audio(name)),
        })
    return out


def _allowed_stream_hosts() -> set[str]:
    hosts: set[str] = set()
    sv = _sv()
    try:
        with sv.STATE.lock:
            st_streams = list(sv.STATE.auto.get('streams') or [])
        for s in st_streams:
            for field in ('rtmp', 'hls'):
                u = str(s.get(field) or '')
                if u:
                    h = (urllib.parse.urlsplit(u).hostname or '').lower()
                    if h:
                        hosts.add(h)
    except Exception:                                                # noqa: BLE001
        pass
    return hosts


def _is_campus_live_reachable(force: bool = False) -> bool:
    """快速探测校内直播网（172.31.241.28:8443）是否可达，带 8 秒短缓存防重复探针。

    完全独立于教务会话（绝不触发 JW.login），校外环境下 ≤1.2 秒快速失败，
    避免直播/自动截码卡顿或干扰教务登录态。
    """
    sv = _sv()
    jw_obj = getattr(sv, 'JW', None)
    if jw_obj is not None and getattr(jw_obj, 'school', 'hfut') != 'hfut':
        return False
    global _CAMPUS_NET_CACHE
    now = time.time()
    ts, ok = _CAMPUS_NET_CACHE
    if not force and (now - ts) < 8.0:
        return ok
    reachable = bool(check_intranet(timeout=1.2).get('api'))
    _CAMPUS_NET_CACHE = (now, reachable)
    return reachable


def _fetch_hls_bytes(url: str, timeout: float = 6.0) -> tuple[bytes, str, str]:
    """直连校园网拉取上游 HLS（.m3u8 或 .ts），不经过系统代理也不触碰教务会话。"""
    sv = _sv()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 HFUTone'})
    with opener.open(req, timeout=timeout) as r:
        raw = r.read(16 * 1024 * 1024)
        ctype = (r.headers.get('Content-Type') or '').lower()
        final_url = r.geturl() or url
        if not streamhub.is_allowed_stream_url(final_url, extra_hosts=sv._allowed_stream_hosts()):
            raise ValueError('上游重定向到非白名单地址')
        return raw, ctype, final_url


def _course_name_prefix_score(a: str, b: str) -> int:
    sa = str(a or '').strip()
    sb = str(b or '').strip()
    if not sa or not sb:
        return 0
    n = 0
    for ca, cb in zip(sa, sb):
        if ca == cb:
            n += 1
        else:
            break
    if sa == sb:
        n += 10
    elif sa in sb or sb in sa:
        n += 4
    return n


def _rank_live_courses(lives: list[dict], course_name: str = '') -> list[dict]:
    """按「指定课名精准匹配 > 教务当前正在上的课 > 其余在播课」排序，供候选教室依次遍历。"""
    if not lives:
        return []
    sv = _sv()
    active_names: list[str] = []
    try:
        jw_obj = getattr(sv, 'JW', None)
        if jw_obj is not None and getattr(jw_obj, 'school', 'hfut') == 'hfut':
            ctx = jwschedule.schedule_context(jw_obj.cached_payload(cached=True))
            active_names = [str(x or '').strip() for x in (ctx.get('activeNames') or []) if str(x or '').strip()]
    except Exception:                                                # noqa: BLE001
        active_names = []

    scored: list[tuple[int, int, int, dict]] = []
    for idx, c in enumerate(lives):
        cname = str(c.get('name') or '')
        tier = 0
        sim = 0
        if course_name and jwschedule.course_names_match(course_name, cname):
            tier = 3
            sim = _course_name_prefix_score(course_name, cname)
        elif active_names and any(jwschedule.course_names_match(an, cname) for an in active_names):
            tier = 2
            sim = max((_course_name_prefix_score(an, cname) for an in active_names), default=0)
        else:
            tier = 1
            sim = _course_name_prefix_score(course_name, cname) if course_name else 0
        scored.append((tier, sim, -idx, c))
    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    return [x[3] for x in scored]


def _pick_best_live_course(lives: list[dict], course_name: str = '') -> dict | None:
    """按指定课程名或当前教务课表正在上的课，优先匹配最精准的在播教室。"""
    ranked = _sv()._rank_live_courses(lives, course_name=course_name)
    return ranked[0] if ranked else None


def live_courses(rows: list) -> list:
    """只要真在直播的场次（列表里也含未开始/已结束的）。"""
    out = []
    for c in rows or []:
        try:
            if str(c.get('statusName') or '').strip() in LIVE_WORDS:
                out.append(c)
        except AttributeError:
            continue
    return out


def ppt_stream(streams: list) -> dict | None:
    for s in streams or []:
        if str(s.get('name') or '').strip().upper() == 'PPT':
            return s
    return None


def _fresh_live_courses(api, *, course_name: str = '', max_age: float = 60.0) -> list[dict]:
    """获取当前在播课程列表：缓存超过 max_age、为空或未命中目标课名时自动刷新，防跨节课抓旧死流。"""
    sv = _sv()
    now = time.time()
    with sv.STATE.lock:
        rows = list(sv.STATE.courses or [])
        age = now - float(getattr(sv.STATE, 'courses_at', 0.0) or 0.0)
    lives = sv.live_courses(rows)
    need_refresh = (not lives) or (age > max_age)
    if not need_refresh and course_name:
        if not any(jwschedule.course_names_match(course_name, str(c.get('name') or '')) for c in lives):
            need_refresh = True
    if need_refresh:
        rows = api.list_lives()
        with sv.STATE.lock:
            sv.STATE.courses = rows
            sv.STATE.courses_at = time.time()
            sv.STATE.loaded = True
            sv.STATE.no_account = False
            sv.STATE.offline = False
            sv.STATE.error = ''
            sv.STATE.status = f'就绪 · {len(rows)} 场直播'
        lives = sv.live_courses(rows)
    return lives


def _resolve_ppt_for_course(course_name: str = '', *, strict: bool = False) -> tuple[str, str]:
    """按课程名定位当前正在直播的教室 PPT 流（仅校园网/EasyConnect 直连），返回 (rtmp_url, hls_url)。"""
    sv = _sv()
    if not sv._is_campus_live_reachable():
        return '', ''
    # 1) 若已有未过期的在播缓存流（90 秒内）且无特定课名要求（或与当前在播课名匹配），直接复用
    try:
        now = time.time()
        with sv.STATE.lock:
            st_phase = str(sv.STATE.auto.get('phase') or '')
            st_at = float(sv.STATE.auto.get('at') or 0.0)
            st_title = str(sv.STATE.auto.get('title') or '')
            st_streams = list(sv.STATE.auto.get('streams') or [])
        if (st_phase == 'playing' and (now - st_at) < 90.0 and st_streams
                and (not course_name or jwschedule.course_names_match(course_name, st_title))):
            for s in st_streams:
                if s.get('key') == 'ppt' and (s.get('rtmp') or s.get('hls')):
                    return str(s.get('rtmp') or ''), str(s.get('hls') or '')
    except Exception:                                                # noqa: BLE001
        pass

    # 2) 按课名查实时直播课列表（带 60s TTL），按优先级遍历前 4 个候选教室，找第一个带有效 PPT 流的通道
    try:
        api = sv.STATE.ensure_api()
        lives = sv._fresh_live_courses(api, course_name=course_name, max_age=60.0)
        candidates = sv._rank_live_courses(lives, course_name=course_name)
        if strict and course_name:
            candidates = [c for c in candidates
                          if jwschedule.course_names_match(course_name, str(c.get('name') or ''))]
        candidates = candidates[:4]
        for picked in candidates:
            lid = str(picked.get('id') or '')
            if not lid:
                continue
            try:
                streams = sv.get_streams(api, lid)
                ppt = sv.ppt_stream(streams)
                if ppt and (ppt.get('rtmp') or ppt.get('hls')):
                    return str(ppt.get('rtmp') or ''), str(ppt.get('hls') or '')
            except Exception:                                        # noqa: BLE001
                continue
    except Exception:                                                # noqa: BLE001
        pass
    return '', ''


def grab_qr_from_ppt(course_name: str = '', tries: int = 3,
                    hosts: tuple = yktqr.CX_HOSTS, label: str = '学习通') -> dict:
    """全自动 PPT 直播截码（雨课堂/学习通共用通道）（安卓走 .ts 原生硬解，桌面走 ffmpeg/relay）。

    校园网门控：校内直播网不可达（校外/断网）时直接短路返回，
    不发起任何无意义的拉流与截帧。
    """
    sv = _sv()
    if not sv._is_campus_live_reachable():
        return {'ok': False, 'urls': [], 'all': [],
                'note': '校外网络：截码需要校园网或 VPN',
                'retryable': False, 'campus': False}
    # 1) 旧桌面 MJPEG 正在跑：直接复用
    if sv.PPT_RELAY.running:
        seq = int(sv.PPT_RELAY.snapshot().get('seq') or 0)
        last = ''
        for _ in range(max(1, tries)):
            seq, frame, _at = sv.PPT_RELAY.wait_frame(seq, timeout=0.7)
            if not frame:
                continue
            got = yktqr.decode_frame(frame, hosts=hosts, label=label)
            if got.get('ok'):
                return got
            last = got.get('note') or last
        return {'ok': False, 'urls': [], 'retryable': True,
                'note': last or f'画面里没找到{label}二维码'}

    rtmp_url, hls_url = sv._resolve_ppt_for_course(course_name)
    if not rtmp_url and not hls_url:
        return {'ok': False, 'urls': [], 'retryable': False,
                'note': '当前没有找到正在直播的教室 PPT 流'}

    # 2) 桌面端有 ffmpeg：按需抓单帧（低延迟 RTMP 优先）
    if sv.STREAM_HUB.has_ffmpeg():
        src = rtmp_url or hls_url
        last = ''
        for i in range(max(1, tries)):
            if i > 0:
                # 动态码实测约 5 秒一换（2026-12-14 确认）。帧间隔必须远小于窗口，
                # 否则一次 grab 就把整张码等过期了。
                time.sleep(0.35 if hosts == yktqr.YKT_HOSTS else 0.6)
            frame = sv.STREAM_HUB.grab_frame(src, timeout=4.5)
            if not frame:
                continue
            got = yktqr.decode_frame(frame, hosts=hosts, label=label)
            if got.get('ok'):
                return got
            last = got.get('note') or last
        return {'ok': False, 'urls': [], 'retryable': True,
                'note': last or f'画面里没找到{label}二维码'}

    # 3) 安卓端（无 ffmpeg）优先走低延迟 RTMP 实时关键帧 → 原生 MediaCodec 硬解 + Java ZXing
    if rtmp_url and yktqr._java_decoder() is not None:
        try:
            import rtmp2flv
            rtmp_last = ''
            rtmp_worked = False
            for i in range(max(1, tries)):
                if i > 0:
                    time.sleep(0.35 if hosts == yktqr.YKT_HOSTS else 0.6)
                kf = rtmp2flv.grab_h264_keyframe(rtmp_url, timeout=3.8)
                if not kf:
                    break
                got = yktqr.decode_h264_keyframe(
                    kf['sps'], kf['pps'], kf['idr'],
                    width=int(kf.get('width') or 0),
                    height=int(kf.get('height') or 0),
                    hosts=hosts, label=label,
                )
                if got.get('ok'):
                    return got
                if got.get('codecError'):
                    break
                rtmp_worked = True
                rtmp_last = got.get('note') or rtmp_last
            if rtmp_worked:
                return {'ok': False, 'urls': [], 'retryable': True,
                        'note': rtmp_last or f'画面里没找到{label}二维码'}
        except Exception:                                            # noqa: BLE001
            pass

    # 4) 安卓端兜底：拉取 PPT HLS 最新 .ts 分片 -> 系统原生 MediaMetadataRetriever + Java ZXing
    if hls_url and yktqr._java_decoder() is not None:
        seen_segs: set[str] = set()
        last = ''
        decoded = 0
        skips = 0
        max_tries = max(1, tries)
        max_skips = 2 if max_tries <= 2 else 3
        wait_sec = (1.5 if hosts == yktqr.YKT_HOSTS
                    else (2.5 if max_tries <= 2 else 3.5))
        while decoded < max_tries and skips < max_skips:
            if decoded > 0 or skips > 0:
                time.sleep(wait_sec)
            try:
                raw_m3u8, _, final_m3u8 = sv._fetch_hls_bytes(hls_url, timeout=6.0)
            except Exception as e:                                   # noqa: BLE001
                last = f'拉取 PPT 直播流失败：{e}'
                decoded += 1
                continue
            segs = [
                ln.strip() for ln in raw_m3u8.decode('utf-8', 'replace').splitlines()
                if ln.strip() and not ln.strip().startswith('#')
            ]
            if not segs:
                last = 'PPT 直播流暂无分片'
                decoded += 1
                continue
            seg_url = urllib.parse.urljoin(final_m3u8, segs[-1])
            if seg_url in seen_segs:
                skips += 1
                continue
            seen_segs.add(seg_url)
            decoded += 1
            tmp_path = ''
            try:
                seg_bytes, _, _ = sv._fetch_hls_bytes(seg_url, timeout=6.0)
                if not seg_bytes:
                    continue
                fd, tmp_path = tempfile.mkstemp(prefix='cx-hls-', suffix='.ts')
                os.close(fd)
                with open(tmp_path, 'wb') as tf:
                    tf.write(seg_bytes)
                got = yktqr.decode_video_file(tmp_path, hosts=hosts, label=label)
                if got.get('ok'):
                    return got
                last = got.get('note') or last
            except Exception as e:                                   # noqa: BLE001
                last = f'解析 PPT 分片失败：{e}'
            finally:
                if tmp_path:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
        return {'ok': False, 'urls': [], 'retryable': True,
                'note': last or f'PPT 直播画面里暂未识别到{label}二维码'}

    return {'ok': False, 'urls': [], 'retryable': False,
            'note': '课件画面没在播，先打开课件再看二维码'}


def grab_cx_qr_from_ppt(course_name: str = '', tries: int = 3) -> dict:
    """学习通专用薄封装，保留给旧调用点与测试。"""
    return _sv().grab_qr_from_ppt(course_name=course_name, tries=tries,
                                  hosts=yktqr.CX_HOSTS, label='学习通')


def qr_from_relay(tries: int = 4, gap: float = 0.6,
                  hosts=None, label: str = '雨课堂',
                  course_name: str = '') -> dict:
    """从正在播的课件画面里读二维码。

    2026-12-12 起统一走 grab_qr_from_ppt：雨课堂的动态码窗口只有 10~30 秒，
    需要桌面 ffmpeg / 安卓 RTMP+HLS 两条通道都能截帧，并支持按课程名找对应教室流。
    """
    return _sv().grab_qr_from_ppt(course_name=course_name,
                                  tries=max(1, min(int(tries or 1), 8)),
                                  hosts=hosts or yktqr.YKT_HOSTS,
                                  label=label)


def _is_campus_reachable_for_watch() -> bool:
    """后台盯流专用校园网复核：缓存为 True 直接放行；缓存为 False 时强制实时复探一次，防止锁屏 Wi-Fi 刚唤醒时被 8s 旧负缓存误杀。"""
    sv = _sv()
    if sv._is_campus_live_reachable(force=False):
        return True
    return sv._is_campus_live_reachable(force=True)


def _iter_live_qr_codes(
    course_name: str,
    hosts: tuple,
    label: str,
    stop_event: threading.Event,
    on_frame,
):
    """给 LiveQrWatcher 提供的统一长连接识码源（桌面单 ffmpeg 长连接 + 安卓 RTMP 持续关键帧 / HLS 兜底）。"""
    sv = _sv()
    _prelive = tuple(hosts) == _PRELIVE_HOSTS      # 只有预盯流传合并 hosts
    _ykt_like = any(h in hosts for h in yktqr.YKT_HOSTS)
    if not sv._is_campus_reachable_for_watch():
        yield {
            'fatal': True, 'permanent': True, 'status': 'offline',
            'note': '校外网络：截码需要校园网或 VPN',
        }
        return

    # 1) 旧桌面 MJPEG 正在跑：零额外连接直接复用
    if sv.PPT_RELAY.running:
        _reuse = True
        if _prelive and course_name:
            try:
                _reuse = jwschedule.course_names_match(
                    course_name, str(sv.PPT_RELAY.snapshot().get('title') or ''))
            except Exception:                            # noqa: BLE001
                _reuse = True
        if _reuse:
            seq = int(sv.PPT_RELAY.snapshot().get('seq') or 0)
            while not stop_event.is_set() and sv.PPT_RELAY.running:
                seq, frame, _at = sv.PPT_RELAY.wait_frame(seq, timeout=1.0)
                if not frame:
                    continue
                on_frame(frame)
                yield yktqr.decode_frame(frame, hosts=hosts, label=label)
            return

    # 尚未配置统一认证凭据且无现成缓存流时直接快速短路，避免后台白跑 5 分钟重试
    u_cred, p_cred = sv.read_creds()
    if not u_cred or not p_cred:
        rtmp_cached, hls_cached = sv._resolve_ppt_for_course(course_name, strict=_prelive)
        if not rtmp_cached and not hls_cached:
            yield {
                'fatal': True, 'permanent': True, 'status': 'no_creds',
                'note': '未配置统一认证账号，请在「教务」页保存一次学号密码以启用后台直播截码',
            }
            return
        rtmp_url, hls_url = rtmp_cached, hls_cached
    else:
        rtmp_url, hls_url = sv._resolve_ppt_for_course(course_name, strict=_prelive)

    if not rtmp_url and not hls_url:
        yield {'fatal': True, 'no_stream': True, 'note': '当前没有找到正在直播的教室 PPT 流'}
        return

    # 2) 桌面端有 ffmpeg：单条 ffmpeg 长连接持续吐 JPEG 帧（按平台码刷新窗口自适应帧率省 CPU）
    if sv.STREAM_HUB.has_ffmpeg():
        src = rtmp_url or hls_url
        fps = 1.2 if _ykt_like else 0.75
        for frame in sv.STREAM_HUB.iter_frames(src, fps=fps, stop_event=stop_event):
            if stop_event.is_set():
                return
            on_frame(frame)
            yield yktqr.decode_frame(frame, hosts=hosts, label=label)
        return

    # 3) 安卓端（无 ffmpeg）优先单条 RTMP 长连接持续取 H.264 IDR 关键帧 → 原生热复用 MediaCodec 硬解
    if rtmp_url and yktqr._java_decoder() is not None:
        try:
            import rtmp2flv
            codec_failed = False
            got_any_kf = False
            interval = 0.9 if _ykt_like else 2.0
            for kf in rtmp2flv.iter_h264_keyframes(
                rtmp_url, stop_event=stop_event, min_interval=interval,
            ):
                if stop_event.is_set():
                    return
                got_any_kf = True
                got = yktqr.decode_h264_keyframe(
                    kf['sps'], kf['pps'], kf['idr'],
                    width=int(kf.get('width') or 0),
                    height=int(kf.get('height') or 0),
                    hosts=hosts, label=label,
                )
                if got.get('codecError'):
                    codec_failed = True
                    break
                yield got
            if got_any_kf and not codec_failed:
                return
        except Exception:                                            # noqa: BLE001
            pass

    # 4) 安卓端兜底：持续轮询 HLS 最新 .ts 分片（seen_segs 去重 + 长分片中点抽帧）
    if hls_url and yktqr._java_decoder() is not None:
        seen_segs: set[str] = set()
        wait_sec = 1.2 if _ykt_like else 2.0
        while not stop_event.is_set():
            try:
                raw_m3u8, _, final_m3u8 = sv._fetch_hls_bytes(hls_url, timeout=6.0)
            except Exception as e:                                   # noqa: BLE001
                yield {'ok': False, 'urls': [], 'note': f'拉取 PPT 直播流失败：{e}'}
                if stop_event.wait(wait_sec):
                    return
                continue
            segs = [
                ln.strip() for ln in raw_m3u8.decode('utf-8', 'replace').splitlines()
                if ln.strip() and not ln.strip().startswith('#')
            ]
            if not segs:
                if stop_event.wait(wait_sec):
                    return
                continue
            seg_url = urllib.parse.urljoin(final_m3u8, segs[-1])
            if seg_url in seen_segs:
                if stop_event.wait(wait_sec):
                    return
                continue
            seen_segs.add(seg_url)
            if len(seen_segs) > 64:
                seen_segs.clear()
                seen_segs.add(seg_url)
            tmp_path = ''
            try:
                seg_bytes, _, _ = sv._fetch_hls_bytes(seg_url, timeout=6.0)
                if not seg_bytes:
                    continue
                fd, tmp_path = tempfile.mkstemp(prefix='liveqr-hls-', suffix='.ts')
                os.close(fd)
                with open(tmp_path, 'wb') as tf:
                    tf.write(seg_bytes)
                yield yktqr.decode_video_file(tmp_path, hosts=hosts, label=label)
            except Exception as e:                                   # noqa: BLE001
                yield {'ok': False, 'urls': [], 'note': f'解析 PPT 分片失败：{e}'}
            finally:
                if tmp_path:
                    try:
                        os.unlink(tmp_path)
                    except OSError:
                        pass
            if stop_event.wait(wait_sec):
                return
        return

    yield {'fatal': True, 'permanent': True, 'note': '当前环境缺少可用的直播截帧解码器'}


def _android_service_cls():
    """安卓端懒加载 KeepAliveService Java 类；桌面端 0 开销直接返回 None。"""
    global _ANDROID_SVC_CLS, _ANDROID_SVC_PROBED
    if _ANDROID_SVC_PROBED:
        return _ANDROID_SVC_CLS
    _ANDROID_SVC_PROBED = True
    if not yktqr._looks_android():
        return None
    try:
        from java import jclass
        _ANDROID_SVC_CLS = jclass('com.hfutone.app.KeepAliveService')
    except Exception:                                            # noqa: BLE001
        _ANDROID_SVC_CLS = None
    return _ANDROID_SVC_CLS


def _notify_android_poll() -> None:
    """事件驱动唤醒安卓通知栏胶囊与锁屏横幅，省去平时高频轮询耗电。"""
    cls = _android_service_cls()
    if cls is not None:
        try:
            cls.pollNow()
        except Exception:                                        # noqa: BLE001
            pass


def _on_live_qr_watch_state(active: bool, max_duration_sec: float) -> None:
    """盯流状态切换回调：
    - active=True：申请按需突发 WakeLock + 低延迟 WifiLock（带超时上限），保证息屏锁屏不掉流；
    - active=False：签完或结束瞬间立即释放硬解 MediaCodec 与全部唤醒锁，退回 0 功耗待机。
    """
    if not active:
        yktqr.release_android_h264_session()
    cls = _android_service_cls()
    if cls is not None:
        try:
            cls.setBurstWork(bool(active), int(max(10.0, float(max_duration_sec or 0.0)) * 1000))
        except Exception:                                        # noqa: BLE001
            pass


def _on_im_connecting(active: bool) -> None:
    """IM 建连/重连短暂保活回调：仅在握手建连的几秒内申请短暂 WakeLock+WifiLock，连上瞬间释放。"""
    cls = _android_service_cls()
    if cls is not None:
        try:
            cls.setConnectWakeLock(bool(active), 25000)
        except Exception:                                        # noqa: BLE001
            pass


def _live_qr_ready_payload() -> dict:
    sv = _sv()
    jw_obj = getattr(sv, 'JW', None)
    if jw_obj is not None and getattr(jw_obj, 'school', 'hfut') != 'hfut':
        return {
            'credsConfigured': False,
            'campusKnown': True,
            'campusReachable': False,
            'schoolUnsupported': True,
        }
    u, p = sv.read_creds()
    ts, campus_ok = _CAMPUS_NET_CACHE
    has_campus_sample = (time.time() - ts) < 120.0
    return {
        'credsConfigured': bool(u and p),
        'campusKnown': has_campus_sample,
        'campusReachable': bool(campus_ok) if has_campus_sample else None,
    }


def open_players(api, streams: list, cfg: dict,
                 skip=()) -> tuple[int, str, list, list]:
    """按设置拉起播放器窗口。

    默认只拉老师/学生，PPT 走侧栏内嵌；勾上 streams.ppt 就把 PPT 也开成独立
    窗口，回到最初版本的三路全开（侧栏那路不动，页面布局靠它）。

    skip 是已经开过的流名——自动推流每 12 秒轮一次，靠它避免同一路开两遍。
    返回 (启动数, 提示, 未开播名单, 本次启动的名字)。
    """
    sv = _sv()
    skip = {str(x) for x in (skip or ())}
    want = []
    for s in streams or []:
        name = str(s.get('name') or '')
        if name in skip:
            continue
        if name.upper() == 'PPT':
            if not cfg['streams'].get('ppt', False):
                continue                                # 默认固定走内嵌
        elif name == '老师' and not cfg['streams'].get('teacher', True):
            continue
        elif name == '学生' and not cfg['streams'].get('student', False):
            continue
        want.append(s)
    if not want:
        return 0, '', [], []
    alive, not_yet = [], []
    for s in want:
        if HfutLive.stream_alive(s.get('hls') or '') is False:
            not_yet.append(s)
        else:
            alive.append(s)
    if not alive:
        return (0, '、'.join(s['name'] for s in not_yet[:3]) + ' 尚未开播',
                [s['name'] for s in not_yet], [])
    opened, names = 0, []
    for idx, s in enumerate(alive):
        if idx:
            time.sleep(1.2)              # 错开启动，别让三路同时抢 GPU 上下文
        proc = api.play_proc(s['rtmp'], title=f'HFUTone-{s["name"]}',
                             low_latency=True, no_audio=not HfutLive.wants_audio(s['name']))
        if proc:
            opened += 1
            names.append(s['name'])
            try:
                with sv.STATE.lock:
                    sv.STATE.player_pids.append(proc.pid)
            except Exception:            # noqa: BLE001
                pass
    return opened, '', [s['name'] for s in not_yet], names


def start_autopilot(seconds: float = 12.0) -> None:
    """幂等启动桌面端自动推流守护线程（app_qt.pyw 与 server.py 共用）。"""
    global _AUTOPILOT_STARTED
    with _AUTOPILOT_LOCK:
        if _AUTOPILOT_STARTED:
            return
        _AUTOPILOT_STARTED = True
    threading.Thread(target=autopilot_loop, args=(seconds,),
                     name='hfut-autopilot', daemon=True).start()


def wake_autopilot() -> None:
    """设置改动（如打开 autoPlay / 勾选流）时立刻唤醒一轮检查，不必干等 12 秒。"""
    _AUTOPILOT_WAKE.set()


def autopilot_loop(seconds: float = 12.0) -> None:
    """课程一开播就把 PPT 流接上来。

    设置里的「课程开播时自动接画面」控制这里：默认开着，每 12 秒看一眼
    有没有新开播的课；待播期每 30 秒自动刷新课表状态，确保课前打开软件
    到了开播时间也能自动接上 PPT 内嵌流与老师/学生播放器。课结束自动收掉。
    """
    # 启动后稍等 2.5 秒等 STATE.load 跑完再做首轮检查
    _AUTOPILOT_WAKE.wait(timeout=2.5)
    while True:
        _AUTOPILOT_WAKE.clear()
        autopilot_tick()
        _AUTOPILOT_WAKE.wait(timeout=seconds)


def autopilot_tick(now: float | None = None) -> None:
    """自动推流跑一轮。抽成函数是为了能单独跑一次做验证。"""
    sv = _sv()
    ts = time.time() if now is None else float(now)
    cfg = sv.read_settings()
    if getattr(sv.JW, 'school', 'hfut') != 'hfut':
        # 安大 / 免教务模式不启用合工大教室直播：停掉自动接画面，不拉直播列表
        if sv.PPT_RELAY.running and not sv.PPT_RELAY.manual:
            sv.PPT_RELAY.stop()
        with sv.STATE.lock:
            if sv.PPT_RELAY.running and sv.PPT_RELAY.manual:
                sv.STATE.auto.update(phase='playing', message='',
                                     lessonId=str(sv.STATE.auto.get('lessonId') or ''))
            else:
                sv.STATE.auto.update(phase='off', lessonId='', title='', streams=[],
                                     message='当前学校模式不启用教室直播',
                                     players=0, playerNames=[])
        return
    if not cfg['autoPlay']:
        # 只收自动接的那一路。手动拉的画面（PPT_RELAY.manual）是用户自己点
        # 出来的，关开关不该顺手掐掉；状态也别覆盖成 off——否则用户刚手动
        # 接上的画面，侧栏却写着"自动推流已关闭"，看着像坏了。
        if sv.PPT_RELAY.running and not sv.PPT_RELAY.manual:
            sv.PPT_RELAY.stop()
        with sv.STATE.lock:
            if sv.PPT_RELAY.running and sv.PPT_RELAY.manual:
                # 手动画面还在跑：保持"在播"，且把 lessonId 一起写上——
                # 快速路径靠 lessonId 判"这一场已处理过"，缺了它会每 12 秒重跑一遍。
                sv.STATE.auto.update(phase='playing', message='',
                                     lessonId=str(sv.STATE.auto.get('lessonId') or ''))
            else:
                sv.STATE.auto.update(phase='off', message='自动推流已关闭')
        return
    try:
        u, p = sv.read_creds()
        if not u or not p:
            with sv.STATE.lock:
                sv.STATE.auto.update(phase='waiting', message='请先点右上角「账号」登录以启用自动接画面')
            return
        api = sv.STATE.ensure_api()
        with sv.STATE.lock:
            rows = list(sv.STATE.courses or [])
            auto_phase = str(sv.STATE.auto.get('phase') or '')
        refresh_gap = (_AUTOPILOT_REFRESH_LIVE_SEC
                       if auto_phase in ('playing', 'external')
                       else _AUTOPILOT_REFRESH_WAIT_SEC)
        last_refresh = float(getattr(sv, '_AUTOPILOT_LAST_REFRESH', 0.0) or 0.0)
        if (not rows) or (ts - last_refresh >= refresh_gap):
            fresh_rows = api.list_lives()
            sv._AUTOPILOT_LAST_REFRESH = ts
            if fresh_rows is not None:
                rows = fresh_rows
                with sv.STATE.lock:
                    sv.STATE.courses = rows
                    sv.STATE.courses_at = time.time()
                    sv.STATE.loaded = True
                    sv.STATE.no_account = False
                    sv.STATE.offline = False
                    sv.STATE.error = ''
                    sv.STATE.status = f'就绪 · {len(rows)} 场直播'
        lives = sv.live_courses(rows)
        if not lives:
            # 手动拉的画面不归自动推流管，别把用户刚接上的画面关掉
            if sv.PPT_RELAY.running and not sv.PPT_RELAY.manual:
                sv.PPT_RELAY.stop()
            with sv.STATE.lock:
                if sv.PPT_RELAY.running and sv.PPT_RELAY.manual:
                    # 手动接的画面还在跑，状态保持"在播"，别写成"等待开播"；
                    # lessonId 一并带上，避免快速路径每轮重跑
                    sv.STATE.auto.update(phase='playing', message='',
                                         lessonId=str(sv.STATE.auto.get('lessonId') or ''))
                else:
                    sv.STATE.auto.update(phase='waiting', lessonId='', title='',
                                         streams=[], message='等待课程开播', players=0,
                                         playerNames=[])
            return
        cur = sv._pick_best_live_course(lives) or lives[0]
        lid = str(cur.get('id') or '')
        with sv.STATE.lock:
            auto = dict(sv.STATE.auto)
        # 这一场已经处理过就别重复开播放器。
        # 注意判据不能用 PPT_RELAY.running：勾了「PPT 独立窗口」时 relay 是停的
        # （PPT 交给 mpv），用 relay 判会每 12 秒重开一遍 mpv 窗口。
        # 改成看状态里的 lessonId 是否已对上。
        if auto.get('lessonId') == lid and auto.get('phase') in ('playing', 'external'):
            done = list(auto.get('playerNames') or [])
            opened, _, _, names = sv.open_players(
                api, sv.get_streams(api, lid), cfg, skip=done)
            if names:
                with sv.STATE.lock:
                    sv.STATE.auto.update(playerNames=done + names,
                                         players=len(done) + len(names))
            return                                        # 已经在推这一场
        streams = sv.get_streams(api, lid)
        ppt = sv.ppt_stream(streams)
        res = {'ok': False, 'error': ''}
        want_ppt_window = bool(cfg['streams'].get('ppt'))
        if not ppt:
            res['error'] = '这堂课没有 PPT 流'
        elif HfutLive.stream_alive(ppt.get('hls') or '') is False:
            res['error'] = '画面还没推上来，继续等'
        elif want_ppt_window:
            # 勾了「PPT 独立窗口」：PPT 交给 mpv 播，侧栏那路就不再开 ffmpeg。
            # 早先这里无条件 PPT_RELAY.start()，等于同一路流被 ffmpeg 和 mpv
            # 各解一遍，CPU 白烧一倍；而且内嵌失败还会被下面的判断静默放过，
            # 用户只看到侧栏一片黑。
            if sv.PPT_RELAY.running and not sv.PPT_RELAY.manual:
                sv.PPT_RELAY.stop()
            res = {'ok': True, 'error': '', 'external': True}
        else:
            res = sv.PPT_RELAY.start(ppt.get('rtmp') or ppt.get('hls') or '',
                                     title=str(cur.get('name') or ''),
                                     fps=cfg['ppt']['fps'], quality=cfg['ppt']['quality'])
        # 内嵌那路没就绪、且用户也没要独立 PPT 窗口 —— 这一场就整场不接，
        # 别让侧栏黑着还显示"直播中"。
        if not res.get('ok') and not want_ppt_window:
            with sv.STATE.lock:
                sv.STATE.auto.update(phase='no-ppt' if not ppt else 'starting',
                                     lessonId=lid, title=str(cur.get('name') or ''),
                                     message=res.get('error', ''))
            return
        # 这一场已经开过的播放器别再开一遍（PPT 反复重试时尤其要防）
        done = list(auto.get('playerNames') or []) if auto.get('lessonId') == lid else []
        opened, note, _, names = sv.open_players(api, streams, cfg, skip=done)
        # PPT 交给独立窗口时，侧栏没有内嵌画面，状态要说清楚（别显示"直播中"）
        if res.get('external'):
            phase = 'external'
        elif res.get('ok'):
            phase = 'playing'
        else:
            phase = 'error'
        with sv.STATE.lock:
            sv.STATE.auto.update(phase=phase,
                                 lessonId=lid, title=str(cur.get('name') or ''),
                                 message=('' if res.get('ok') else res.get('error', '')),
                                 streams=sv._serialize_live_streams(streams),
                                 players=len(done) + opened,
                                 playerNames=done + names, at=time.time())
    except Exception as e:                            # noqa: BLE001
        with sv.STATE.lock:
            sv.STATE.auto.update(phase='error', message=friendly_error(e))
