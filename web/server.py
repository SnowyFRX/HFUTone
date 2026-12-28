"""HFUTone 本地服务 —— 给网页 UI 提供数据与动作。

纯标准库：http.server + 已逆向复刻的 hfutlive.HfutLive。
凭据默认 DPAPI 加密写入持久配置文件（仅兼容读取旧版明文与注册表回落）。
"""
from __future__ import annotations

import base64
import json
import os
import socket
import sys
import subprocess
import tempfile
import threading
import time
import traceback
import urllib.parse
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# 桌面版：把同级 src/ 加进导入路径。Android(Chaquopy) 里模块已由 apk 自带，
# 而且这里的 __file__ 是虚拟 assets 路径 —— resolve() 在那种路径上会抛
# FileNotFoundError，所以既不 resolve，也先确认目录真实存在。
_web_dir = Path(__file__).parent
_src_dir = _web_dir.parent / 'src'
for _d in (_web_dir, _src_dir):
    try:
        if _d.is_dir() and str(_d) not in sys.path:
            sys.path.insert(0, str(_d))
    except OSError:
        pass
from hfutlive import HfutLive, HfutLiveError, check_intranet, friendly_error  # noqa: E402
import hfutplay                                                     # noqa: E402
import wsserve                                                      # noqa: E402
import yktapi                                                       # noqa: E402
import yktcore                                                      # noqa: E402
import cxapi                                                        # noqa: E402
import cxsign                                                       # noqa: E402
import cxinteract                                                   # noqa: E402
import cxpool                                                       # noqa: E402
import cxchat                                                       # noqa: E402
import cxim                                                         # noqa: E402
import yktqr                                                        # noqa: E402
import autosign                                                     # noqa: E402
import updater                                                      # noqa: E402
import yktpool                                                      # noqa: E402
import diag                                                         # noqa: E402
import jwapi                                                        # noqa: E402
import jwschedule                                                   # noqa: E402
import ycard                                                        # noqa: E402
from routes import card as card_routes                            # noqa: E402
from routes import cx as cx_routes                                # noqa: E402
from routes import jw as jw_routes                                # noqa: E402
from routes import ykt as ykt_routes                              # noqa: E402
import aihelper                                                     # noqa: E402
import aicache                                                      # noqa: E402
import streamhub                                                    # noqa: E402
import liveqr                                                       # noqa: E402

aicache.configure(yktcore.CONFIG_DIR / 'ai-answers.json')

PPT_RELAY = hfutplay.RELAY                       # PPT 抽帧转发（旧版 QtWebEngine 兜底）
STREAM_HUB = streamhub.HUB                       # 低延迟 HTTP-FLV 无损转封装转发器
_LIVE_QR_GRAB_LOCK = threading.Lock()
_LIVE_QR_GRAB_CACHE: dict = {'src': '', 'frame': b'', 'at': 0.0, 'seq': 0}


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
    try:
        with STATE.lock:
            st_streams = list(STATE.auto.get('streams') or [])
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


_CAMPUS_NET_CACHE: tuple[float, bool] = (0.0, False)


def _is_campus_live_reachable(force: bool = False) -> bool:
    """快速探测校内直播网（172.31.241.28:8443）是否可达，带 8 秒短缓存防重复探针。

    完全独立于教务会话（绝不触发 JW.login），校外环境下 ≤1.2 秒快速失败，
    避免直播/自动截码卡顿或干扰教务登录态。
    """
    try:
        if getattr(JW, 'school', 'hfut') != 'hfut':
            return False
    except NameError:
        pass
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
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 HFUTone'})
    with opener.open(req, timeout=timeout) as r:
        raw = r.read(16 * 1024 * 1024)
        ctype = (r.headers.get('Content-Type') or '').lower()
        final_url = r.geturl() or url
        if not streamhub.is_allowed_stream_url(final_url, extra_hosts=_allowed_stream_hosts()):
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
    active_names: list[str] = []
    try:
        if getattr(JW, 'school', 'hfut') == 'hfut':
            ctx = jwschedule.schedule_context(JW.cached_payload(cached=True))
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
    ranked = _rank_live_courses(lives, course_name=course_name)
    return ranked[0] if ranked else None


def _fresh_live_courses(api, *, course_name: str = '', max_age: float = 60.0) -> list[dict]:
    """获取当前在播课程列表：缓存超过 max_age、为空或未命中目标课名时自动刷新，防跨节课抓旧死流。"""
    now = time.time()
    with STATE.lock:
        rows = list(STATE.courses or [])
        age = now - float(getattr(STATE, 'courses_at', 0.0) or 0.0)
    lives = live_courses(rows)
    need_refresh = (not lives) or (age > max_age)
    if not need_refresh and course_name:
        if not any(jwschedule.course_names_match(course_name, str(c.get('name') or '')) for c in lives):
            need_refresh = True
    if need_refresh:
        rows = api.list_lives()
        with STATE.lock:
            STATE.courses = rows
            STATE.courses_at = time.time()
            STATE.loaded = True
            STATE.no_account = False
            STATE.offline = False
            STATE.error = ''
            STATE.status = f'就绪 · {len(rows)} 场直播'
        lives = live_courses(rows)
    return lives


def _resolve_ppt_for_course(course_name: str = '', *, strict: bool = False) -> tuple[str, str]:
    """按课程名定位当前正在直播的教室 PPT 流（仅校园网/EasyConnect 直连），返回 (rtmp_url, hls_url)。"""
    if not _is_campus_live_reachable():
        return '', ''
    # 1) 若已有未过期的在播缓存流（90 秒内）且无特定课名要求（或与当前在播课名匹配），直接复用
    try:
        now = time.time()
        with STATE.lock:
            st_phase = str(STATE.auto.get('phase') or '')
            st_at = float(STATE.auto.get('at') or 0.0)
            st_title = str(STATE.auto.get('title') or '')
            st_streams = list(STATE.auto.get('streams') or [])
        if (st_phase == 'playing' and (now - st_at) < 90.0 and st_streams
                and (not course_name or jwschedule.course_names_match(course_name, st_title))):
            for s in st_streams:
                if s.get('key') == 'ppt' and (s.get('rtmp') or s.get('hls')):
                    return str(s.get('rtmp') or ''), str(s.get('hls') or '')
    except Exception:                                                # noqa: BLE001
        pass

    # 2) 按课名查实时直播课列表（带 60s TTL），按优先级遍历前 4 个候选教室，找第一个带有效 PPT 流的通道
    try:
        api = STATE.ensure_api()
        lives = _fresh_live_courses(api, course_name=course_name, max_age=60.0)
        candidates = _rank_live_courses(lives, course_name=course_name)
        if strict and course_name:
            candidates = [c for c in candidates
                          if jwschedule.course_names_match(course_name, str(c.get('name') or ''))]
        candidates = candidates[:4]
        for picked in candidates:
            lid = str(picked.get('id') or '')
            if not lid:
                continue
            try:
                streams = get_streams(api, lid)
                ppt = ppt_stream(streams)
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
    if not _is_campus_live_reachable():
        return {'ok': False, 'urls': [], 'all': [],
                'note': '校外网络：截码需要校园网或 VPN',
                'retryable': False, 'campus': False}
    # 1) 旧桌面 MJPEG 正在跑：直接复用
    if PPT_RELAY.running:
        seq = int(PPT_RELAY.snapshot().get('seq') or 0)
        last = ''
        for _ in range(max(1, tries)):
            seq, frame, _at = PPT_RELAY.wait_frame(seq, timeout=0.7)
            if not frame:
                continue
            got = yktqr.decode_frame(frame, hosts=hosts, label=label)
            if got.get('ok'):
                return got
            last = got.get('note') or last
        return {'ok': False, 'urls': [], 'retryable': True,
                'note': last or f'画面里没找到{label}二维码'}

    rtmp_url, hls_url = _resolve_ppt_for_course(course_name)
    if not rtmp_url and not hls_url:
        return {'ok': False, 'urls': [], 'retryable': False,
                'note': '当前没有找到正在直播的教室 PPT 流'}

    # 2) 桌面端有 ffmpeg：按需抓单帧（低延迟 RTMP 优先）
    if STREAM_HUB.has_ffmpeg():
        src = rtmp_url or hls_url
        last = ''
        for i in range(max(1, tries)):
            if i > 0:
                # 动态码实测约 5 秒一换（2026-12-14 确认）。帧间隔必须远小于窗口，
                # 否则一次 grab 就把整张码等过期了。
                time.sleep(0.35 if hosts == yktqr.YKT_HOSTS else 0.6)
            frame = STREAM_HUB.grab_frame(src, timeout=4.5)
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
                raw_m3u8, _, final_m3u8 = _fetch_hls_bytes(hls_url, timeout=6.0)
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
                seg_bytes, _, _ = _fetch_hls_bytes(seg_url, timeout=6.0)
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
    return grab_qr_from_ppt(course_name=course_name, tries=tries,
                            hosts=yktqr.CX_HOSTS, label='学习通')

def qr_from_relay(tries: int = 4, gap: float = 0.6,
                  hosts=None, label: str = '雨课堂',
                  course_name: str = '') -> dict:
    """从正在播的课件画面里读二维码。

    2026-12-12 起统一走 grab_qr_from_ppt：雨课堂的动态码窗口只有 10~30 秒，
    需要桌面 ffmpeg / 安卓 RTMP+HLS 两条通道都能截帧，并支持按课程名找对应教室流。
    """
    return grab_qr_from_ppt(course_name=course_name,
                            tries=max(1, min(int(tries or 1), 8)),
                            hosts=hosts or yktqr.YKT_HOSTS,
                            label=label)


def _is_campus_reachable_for_watch() -> bool:
    """后台盯流专用校园网复核：缓存为 True 直接放行；缓存为 False 时强制实时复探一次，防止锁屏 Wi-Fi 刚唤醒时被 8s 旧负缓存误杀。"""
    if _is_campus_live_reachable(force=False):
        return True
    return _is_campus_live_reachable(force=True)


_PRELIVE_HOSTS = tuple(yktqr.CX_HOSTS) + tuple(yktqr.YKT_HOSTS)


def _iter_live_qr_codes(
    course_name: str,
    hosts: tuple,
    label: str,
    stop_event: threading.Event,
    on_frame,
):
    """给 LiveQrWatcher 提供的统一长连接识码源（桌面单 ffmpeg 长连接 + 安卓 RTMP 持续关键帧 / HLS 兜底）。"""
    _prelive = tuple(hosts) == _PRELIVE_HOSTS      # 只有预盯流传合并 hosts
    _ykt_like = any(h in hosts for h in yktqr.YKT_HOSTS)
    if not _is_campus_reachable_for_watch():
        yield {
            'fatal': True, 'permanent': True, 'status': 'offline',
            'note': '校外网络：截码需要校园网或 VPN',
        }
        return

    # 1) 旧桌面 MJPEG 正在跑：零额外连接直接复用
    if PPT_RELAY.running:
        _reuse = True
        if _prelive and course_name:
            try:
                _reuse = jwschedule.course_names_match(
                    course_name, str(PPT_RELAY.snapshot().get('title') or ''))
            except Exception:                            # noqa: BLE001
                _reuse = True
        if _reuse:
            seq = int(PPT_RELAY.snapshot().get('seq') or 0)
            while not stop_event.is_set() and PPT_RELAY.running:
                seq, frame, _at = PPT_RELAY.wait_frame(seq, timeout=1.0)
                if not frame:
                    continue
                on_frame(frame)
                yield yktqr.decode_frame(frame, hosts=hosts, label=label)
            return

    # 尚未配置统一认证凭据且无现成缓存流时直接快速短路，避免后台白跑 5 分钟重试
    u_cred, p_cred = read_creds()
    if not u_cred or not p_cred:
        rtmp_cached, hls_cached = _resolve_ppt_for_course(course_name, strict=_prelive)
        if not rtmp_cached and not hls_cached:
            yield {
                'fatal': True, 'permanent': True, 'status': 'no_creds',
                'note': '未配置统一认证账号，请在「教务」页保存一次学号密码以启用后台直播截码',
            }
            return
        rtmp_url, hls_url = rtmp_cached, hls_cached
    else:
        rtmp_url, hls_url = _resolve_ppt_for_course(course_name, strict=_prelive)

    if not rtmp_url and not hls_url:
        yield {'fatal': True, 'no_stream': True, 'note': '当前没有找到正在直播的教室 PPT 流'}
        return

    # 2) 桌面端有 ffmpeg：单条 ffmpeg 长连接持续吐 JPEG 帧（按平台码刷新窗口自适应帧率省 CPU）
    if STREAM_HUB.has_ffmpeg():
        src = rtmp_url or hls_url
        fps = 1.2 if _ykt_like else 0.75
        for frame in STREAM_HUB.iter_frames(src, fps=fps, stop_event=stop_event):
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
                raw_m3u8, _, final_m3u8 = _fetch_hls_bytes(hls_url, timeout=6.0)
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
                seg_bytes, _, _ = _fetch_hls_bytes(seg_url, timeout=6.0)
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


_ANDROID_SVC_CLS = None
_ANDROID_SVC_PROBED = False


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
    try:
        if getattr(JW, 'school', 'hfut') != 'hfut':
            return {
                'credsConfigured': False,
                'campusKnown': True,
                'campusReachable': False,
                'schoolUnsupported': True,
            }
    except NameError:
        pass
    u, p = read_creds()
    ts, campus_ok = _CAMPUS_NET_CACHE
    has_campus_sample = (time.time() - ts) < 120.0
    return {
        'credsConfigured': bool(u and p),
        'campusKnown': has_campus_sample,
        'campusReachable': bool(campus_ok) if has_campus_sample else None,
    }


LIVE_QR_WATCHER = liveqr.LiveQrWatcher(
    _iter_live_qr_codes,
    campus_check=_is_campus_reachable_for_watch,
    on_state_change=_on_live_qr_watch_state,
    max_concurrent=3,          # 预盯流 + 正式学习通 + 正式雨课堂
)


if getattr(sys, 'frozen', False):                # PyInstaller 打包后
    HERE = Path(sys._MEIPASS) / 'web'
else:
    HERE = Path(__file__).resolve().parent
# Android 上网页资源打进了 apk 的 assets，启动时解到 filesDir/web，
# 这个变量把服务指向那份解出来的目录（assets 里的文件不能用 open() 直接读）。
_web_override = os.environ.get('HFUT_WEB_DIR')
if _web_override:
    HERE = Path(_web_override)
REG_PATH = r'Software\HFUTLiveTool'
try:
    from hfutlive import CONFIG_DIR as _CFG
except Exception:                                     # noqa: BLE001
    _CFG = Path(__file__).resolve().parent.parent / '.config'
CRED_DIR = yktcore.CONFIG_DIR
CRED_FILE = CRED_DIR / 'jw-creds.json'
AHU_CRED_FILE = CRED_DIR / 'jw-creds-ahu.json'
CARD_CRED_FILE = CRED_DIR / 'card-creds.json'
LEGACY_CRED_FILE = _CFG / 'creds.json'
COURSES_CACHE = CRED_DIR / 'courses.json'
CLIENT_LOG = CRED_DIR / 'client-errors.log'
CLIENT_LOG_LOCK = threading.Lock()
DEFAULT_PORT = 8765
SETTINGS_FILE = CRED_DIR / 'settings.json'

# PPT 默认只嵌进侧栏、不开窗口；勾上 streams.ppt 就退回原始行为，三路各开一个
# 播放器窗口。老师流默认开（要听声音），学生流默认关——学生流没有音频，实测还会
# 持续报错拖慢其他两路。
#
# ykt.signMode 决定雨课堂签到走哪条路：
#   app  只走伪装 Android App 头那条（能过动态码 50070，但没在真课上验证过）
#   scan 只走 /api/v3/app/scan，把二维码 URL 交给服务器解析
#   both 先 scan，不通再回退 app（默认，两条腿走路最稳）
#
# cx.location 是学习通位置签到的默认坐标。签到那一栏没有让人当场输坐标的地方，
# 因为 5 秒窗口里根本来不及打字——坐标得提前配好。
DEFAULT_SETTINGS = {
    'autoPlay': True,
    'streams': {'teacher': True, 'student': False, 'ppt': False},
    'ppt': {'fps': 20, 'quality': 4},
    # signMode 默认 app：实测（2026-11-23）App 登录拿到的凭据配 App 头，
    # on-lesson 直接 200，动态码考勤不再要求交码；而且同一套凭据连 web 头也能通。
    # 所以 App 身份就是主形态，"先扫码再 App 头对照"除了多一次失败请求没意义。
    'ykt': {'signMode': 'app', 'autoSign': False, 'aiAutoAnswer': False,
            # 动态码截到就自动 verify+checkin。默认开=保持旧行为（原来截到码就会试签）；
            # 关掉则只把二维码放大给人用官方 App 扫。
            'qrAutoSign': True,
            # 实验性：签到时优先尝试免扫码通道（source=91），失败自动回退原有流程。
            # 默认关；手动签到与自动签到都生效。
            'scanFreeFirst': False,
            # 不限时题目的提交策略：notice=仅提醒 / delay=发题后 N 分钟 / ai=AI 估时
            'unlimitedMode': 'notice', 'unlimitedDelayMin': 5},
    'cx': {'location': {'address': '', 'lat': 0.0, 'lng': 0.0},
            # 多地点：每条形如 {id, name, address, lat, lng}。location 是「当前默认」
            # 的镜像，保留它是为了旧版前端与 cxsign 只认一组坐标的读取路径不炸。
            'locations': [],
            'locationId': '',
            # 课程记忆：{courseId: {address, lat, lng, at}}。第一次签成功就记住，
            # 之后同一门课直接命中，不再问人。
            'locationMemory': {},
            # 三角定位的距离提示线（公里）：超过只提醒「可能跨校区」，不禁止探测
            'probeWarnKm': 5.0,
            # 腾讯地图 WebService key（用户自配）：地名搜索 + 坐标逆解析
            'mapKey': '',
            # 地名搜索必须带城市（腾讯 boundary 必填）
            'mapCity': '合肥',
            # 主 / 次两个主要地点（指向 locations 的 id）
            'primaryId': '',
            'secondaryId': '',
            # 定位点离主地点超过多少公里就切次地点
            'placeSwitchKm': 10.0,
            # 扫描时是否连未激活课程一起扫；关掉刷新更快，但可能漏签到
            'scanInactive': True,
            'extraCourses': [],
            # 自动刷新签到信息：程序开着时定时扫一遍（两端都支持）
            # 自动提交签到：由后端守护线程执行（桌面 + 安卓两端均支持，默认关）
            'autoSign': False,
            # 二维码签到自动从教室 PPT 直播截帧识码（仅校园网下生效）
            'autoLiveQr': True,
            # 随堂练习自带参考答案时后台自动填入并提交（默认关）
            'autoQuiz': False,
            # 随堂练习简答题（主观题）处理策略：skip_notify / ref_direct / ai_answer
            'autoQuizSubjective': 'skip_notify',
            # 主号/当前号签成功后，后台错峰串行帮签账号池中其他共有课副账号（默认关）
            'autoFanout': False},
    'autoSign': {
        'pollIntervalSec': autosign.DEFAULT_POLL_INTERVAL,
        'webhookUrl': '',
        'nightSleep': True,
        'scheduleSmartPoll': True,
        'classRemind': True,
        'examRemind': True,
        'preLiveQrWatch': True,     # 总闸；默认开启（仅在导入课表+校园网+开启自动截码时生效）
        'preLiveQrLeadSec': 60,     # 提前启动秒数 0~300，默认 60 => 07:59:00
        'preLiveQrHoldSec': 180,    # 开课后持续秒数 60~600，默认 180 => 08:03:00
        'breakQrWatch': True,       # 课间条件补盯：仅连堂课且有未签未截止二维码活动时，课间静默补盯
        'courseRules': {},
    },
    'jw': {
        'school': 'hfut',
        'webVpn': False,
    },
    'onboarding': {
        'done': False,
        'skipped': False,
        'version': 1,
    },
    'ai': {
        'provider': 'deepseek',
        'protocol': 'openai',
        'baseUrl': 'https://api.deepseek.com/v1',
        'model': 'deepseek-reasoner',
        'apiKey': '',
        # 思考强度：low / medium / high；默认 high（拒绝无深度思考的快速模式）
        'reasoningEffort': 'high',
    },
}

YKT_SIGN_MODES = ('app', 'scan', 'both')


_MAX_AI_IMAGE_BYTES = 4 * 1024 * 1024
_MAX_AI_IMAGE_EDGE = 1568


def _image_mime_from_magic(raw: bytes) -> str:
    """按文件头识别真实 mime，别信 URL 后缀。"""
    if raw[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'image/webp'
    if raw[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if raw[:2] == b'BM':
        return 'image/bmp'
    if raw[4:8] == b'ftyp' and raw[8:12] in (b'heic', b'heix', b'mif1', b'msf1'):
        return 'image/heic'
    return ''


def _prepare_ai_image(raw: bytes) -> tuple[bytes | None, str, str]:
    """识图入参预处理：魔数识别 mime，桌面端用 cv2 压到长边 1568，4MB 守卫。

    安卓端没有 cv2/numpy（见 src/yktqr.py 的说明），只做魔数与大小检查。
    """
    if not raw:
        return None, 'image/jpeg', ''
    mime = _image_mime_from_magic(raw) or 'image/jpeg'
    try:
        import cv2                                          # noqa: F401
        import numpy as np                                   # noqa: F401
        arr = np.frombuffer(raw, np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is not None:
            h, w = img.shape[:2]
            long_edge = max(h, w)
            if long_edge > _MAX_AI_IMAGE_EDGE:
                scale = _MAX_AI_IMAGE_EDGE / float(long_edge)
                img = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))),
                                 interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode('.jpg', img, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok and len(buf) < len(raw):
                raw = buf.tobytes()
                mime = 'image/jpeg'
    except Exception:                                # noqa: BLE001
        pass
    if len(raw) > _MAX_AI_IMAGE_BYTES:
        return None, mime, '图片过大（超过 4MB），请截取题目区域后再试'
    return raw, mime, ''


def _ai_request_params(body) -> tuple[dict, dict, str]:
    """把 /api/ai/explain* 的请求体归一成 (cfg, explain kwargs, error)。"""
    cfg_ai = dict((read_settings().get('ai') or {}))
    if not isinstance(body, dict):
        body = {}
    q_body = str(body.get('body') or '').strip()
    q_type = str(body.get('typeName') or '').strip()
    q_pid = str(body.get('problemId') or '').strip()
    q_opts = body.get('options') if isinstance(body.get('options'), list) else []
    q_ctx = str(body.get('context') or '').strip()
    img_data = str(body.get('imageData') or '').strip()
    img_url = str(body.get('imageUrl') or '').strip()
    # 默认启用识图：带公式/电路/图表的 PPT 题只看文字极易误判；
    # 若用户的模型不支持识图，aihelper.explain_question 会自动无缝降级纯文本重试。
    use_vis = body.get('useVision') is not False
    force = bool(body.get('force'))
    img_bytes = None
    img_mime = 'image/jpeg'
    err = ''
    # 共享缓存命中时不需要再下载课件图，省一次 12 秒的网络请求（强制重算时跳过缓存）
    cached = None
    if q_pid and not force:
        try:
            cached = aicache.get(q_pid, aicache.body_hash(q_body, q_opts))
        except Exception:                            # noqa: BLE001
            cached = None
    if cached and cached.get('suggested'):
        pass
    elif img_data:
        raw = None
        try:
            b64 = img_data.split(',', 1)[1] if img_data.startswith('data:') and ',' in img_data else img_data
            raw = base64.b64decode(''.join(b64.split()), validate=True)
        except Exception:                            # noqa: BLE001
            raw = None
        if raw:
            img_bytes, img_mime, err = _prepare_ai_image(raw)
    elif img_url and (use_vis or not q_body):
        try:
            if yktcore.is_safe_public_url(img_url, allowed_domains=yktcore.AI_IMAGE_DOMAINS):
                # 注意：yktcore.Resp 无 .raw 属性（__slots__ 仅含文本 body），
                # 下载二进制 PPT 课件图必须走 fetch_bytes，且附带雨课堂 Referer 防七牛 CDN 403。
                raw_img = yktcore.fetch_bytes(
                    img_url, referer=yktcore.SERVER + '/', timeout=12)
                if raw_img:
                    img_bytes, img_mime, err = _prepare_ai_image(raw_img)
        except Exception:                            # noqa: BLE001
            img_bytes = None
    kwargs = dict(type_name=q_type, body=q_body, options=q_opts, context_text=q_ctx,
                  image_bytes=img_bytes, image_mime=img_mime, problem_id=q_pid,
                  use_cache=not force)
    return cfg_ai, kwargs, err


def _clamp(v, lo: float, hi: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if f != f:                                    # NaN
        return 0.0
    return max(lo, min(hi, f))


def _clean_extra_courses(items) -> list:
    """手动加课：每条形如 {'courseId','classId','cpi','name'}。

    学习通的课程中心（backclazzdata）不收录"老师临时建、未开课"的课
    （如商益学），但它的签到活动照常在。这类课只能手动把三个 ID
    填进设置，扫描时合并进去。cpi 可留空——空的话扫描时现查
    clazzperson 补上（一次查询，结果缓存在 signer）。
    只留字段非空的合法条目，去重（按 courseId+classId）。
    """
    out, seen = [], set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        cid = str(it.get('courseId') or '').strip()
        lid = str(it.get('classId') or '').strip()
        if not cid or not lid:
            continue
        key = (cid, lid)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            'courseId': cid,
            'classId': lid,
            'cpi': str(it.get('cpi') or '').strip(),
            'name': str(it.get('name') or '').strip(),
        })
    return out


def _clean_locations(items) -> list:
    """地点档案：[{id, name, address, lat, lng}]，最多 20 条，id 去重。

    这是「校园地点库」：用户把常去的教学楼都录进来，签到失败时逐个试，
    比让程序盲猜坐标稳得多。
    """
    out, seen = [], set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        address = str(it.get('address') or '').strip()[:120]
        lat = _clamp(it.get('lat'), -90, 90)
        lng = _clamp(it.get('lng'), -180, 180)
        if not address and not lat and not lng:
            continue
        lid = str(it.get('id') or '').strip()[:40] or ('p%d' % (len(out) + 1))
        if lid in seen:
            continue
        seen.add(lid)
        out.append({
            'id': lid,
            'name': str(it.get('name') or '').strip()[:40] or '未命名地点',
            'address': address, 'lat': lat, 'lng': lng,
        })
        if len(out) >= 20:
            break
    return out


def _clean_course_rules(raw) -> dict:
    """按课程定制自动签到策略：{courseId: {mode, delaySec, courseName}}。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        cid = str(key or '').strip()[:48]
        if not cid:
            continue
        mode = str(val.get('mode') or 'instant').strip()
        if mode not in ('instant', 'delay', 'manual'):
            mode = 'instant'
        try:
            dsec = int(val.get('delaySec') or 0)
        except (TypeError, ValueError):
            dsec = 0
        dsec = max(0, min(1800, dsec))
        if mode == 'delay' and dsec < 10:
            dsec = 60
        out[cid] = {
            'mode': mode,
            'delaySec': dsec if mode == 'delay' else 0,
            'courseName': str(val.get('courseName') or '').strip()[:60],
        }
        if len(out) >= 100:
            break
    return out


def _clean_location_memory(raw) -> dict:
    """课程记忆：{courseId: {address, lat, lng, at}}，最多 200 条。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        k = str(key or '').strip()[:48]
        if not k:
            continue
        out[k] = {
            'address': str(val.get('address') or '').strip()[:120],
            'lat': _clamp(val.get('lat'), -90, 90),
            'lng': _clamp(val.get('lng'), -180, 180),
            'at': str(val.get('at') or '').strip()[:20],
            'courseName': str(val.get('courseName') or '').strip()[:60],
        }
        if len(out) >= 200:
            break
    return out


def _enrich_location_memory_names(cfg: dict) -> None:
    """为历史只存了 courseId 的 locationMemory 补全真实课程名，方便用户在设置页辨认。"""
    mem = (cfg.get('cx') or {}).get('locationMemory')
    if not isinstance(mem, dict) or not mem:
        return
    missing = [k for k, v in mem.items() if isinstance(v, dict) and not str(v.get('courseName') or '').strip()]
    if not missing:
        return
    names: dict[str, str] = {}
    try:
        signer = CX.signer
        for cid, c in (getattr(signer, '_cache', None) or {}).items():
            if isinstance(c, dict) and c.get('name'):
                names[str(cid)] = str(c['name']).strip()
        for c in (getattr(signer, 'extra_courses', None) or []):
            if isinstance(c, dict) and c.get('courseId') and c.get('name'):
                names.setdefault(str(c['courseId']), str(c['name']).strip())
        api_obj = getattr(signer, 'api', None)
        for c in (getattr(api_obj, '_courses_cache', None) or []):
            if isinstance(c, dict) and c.get('courseId') and c.get('name'):
                names.setdefault(str(c['courseId']), str(c['name']).strip())
        # 若仍有未命中的 courseId 且已登录，借 courses()（带 15 分钟缓存）补拉一次
        if any(k not in names for k in missing) and CX.logged_in and api_obj is not None:
            for c in api_obj.courses(include_rest=True) or []:
                if isinstance(c, dict) and c.get('courseId') and c.get('name'):
                    names.setdefault(str(c['courseId']), str(c['name']).strip())
    except Exception:                                  # noqa: BLE001
        pass
    patch = {}
    for k in missing:
        nm = names.get(str(k))
        if nm:
            mem[k]['courseName'] = nm[:60]
            patch[k] = dict(mem[k])
    if patch:
        try:
            write_settings({'cx': {'locationMemory': patch}})
        except Exception:                              # noqa: BLE001
            pass


def read_settings() -> dict:
    blob = json.loads(json.dumps(DEFAULT_SETTINGS))        # 深拷贝
    try:
        raw = json.loads(SETTINGS_FILE.read_text('utf-8'))
    except (OSError, ValueError):
        return blob
    if isinstance(raw, dict):
        if isinstance(raw.get('autoPlay'), bool):
            blob['autoPlay'] = raw['autoPlay']
        streams = raw.get('streams')
        if isinstance(streams, dict):
            for k in ('teacher', 'student', 'ppt'):
                if isinstance(streams.get(k), bool):
                    blob['streams'][k] = streams[k]
        ppt = raw.get('ppt')
        if isinstance(ppt, dict):
            try:
                blob['ppt']['fps'] = max(5, min(30, int(ppt.get('fps') or 20)))
                blob['ppt']['quality'] = max(1, min(10, int(ppt.get('quality') or 4)))
            except (TypeError, ValueError):
                pass
        ykt = raw.get('ykt')
        if isinstance(ykt, dict):
            mode = str(ykt.get('signMode') or '').strip().lower()
            if mode in YKT_SIGN_MODES:
                blob['ykt']['signMode'] = mode
            if isinstance(ykt.get('autoSign'), bool):
                blob['ykt']['autoSign'] = ykt['autoSign']
            if isinstance(ykt.get('qrAutoSign'), bool):
                blob['ykt']['qrAutoSign'] = ykt['qrAutoSign']
            if isinstance(ykt.get('scanFreeFirst'), bool):
                blob['ykt']['scanFreeFirst'] = ykt['scanFreeFirst']
            if isinstance(ykt.get('aiAutoAnswer'), bool):
                blob['ykt']['aiAutoAnswer'] = ykt['aiAutoAnswer']
            um = str(ykt.get('unlimitedMode') or '').strip().lower()
            if um in ('notice', 'delay', 'ai'):
                blob['ykt']['unlimitedMode'] = um
            if ykt.get('unlimitedDelayMin') is not None:
                try:
                    blob['ykt']['unlimitedDelayMin'] = max(1, min(180, int(ykt['unlimitedDelayMin'])))
                except (TypeError, ValueError):
                    pass
        auto_cfg = raw.get('autoSign')
        if isinstance(auto_cfg, dict):
            if auto_cfg.get('pollIntervalSec') is not None:
                try:
                    sec = int(auto_cfg['pollIntervalSec'])
                    blob['autoSign']['pollIntervalSec'] = max(
                        autosign.MIN_POLL_INTERVAL,
                        min(autosign.MAX_POLL_INTERVAL, sec),
                    )
                except (TypeError, ValueError):
                    pass
            if isinstance(auto_cfg.get('webhookUrl'), str):
                wh = auto_cfg['webhookUrl'].strip()
                if not wh or wh.startswith(('http://', 'https://')):
                    blob['autoSign']['webhookUrl'] = wh
            if isinstance(auto_cfg.get('nightSleep'), bool):
                blob['autoSign']['nightSleep'] = auto_cfg['nightSleep']
            for ak in ('scheduleSmartPoll', 'classRemind', 'examRemind'):
                if isinstance(auto_cfg.get(ak), bool):
                    blob['autoSign'][ak] = auto_cfg[ak]
            if isinstance(auto_cfg.get('preLiveQrWatch'), bool):
                blob['autoSign']['preLiveQrWatch'] = auto_cfg['preLiveQrWatch']
            if isinstance(auto_cfg.get('breakQrWatch'), bool):
                blob['autoSign']['breakQrWatch'] = auto_cfg['breakQrWatch']
            for _lk, _lo, _hi in (('preLiveQrLeadSec', 0, 300), ('preLiveQrHoldSec', 60, 600)):
                if auto_cfg.get(_lk) is not None:
                    try:
                        blob['autoSign'][_lk] = max(_lo, min(_hi, int(auto_cfg[_lk])))
                    except (TypeError, ValueError):
                        pass
            if isinstance(auto_cfg.get('courseRules'), dict):
                blob['autoSign']['courseRules'] = _clean_course_rules(auto_cfg['courseRules'])
        jw_cfg = raw.get('jw')
        if isinstance(jw_cfg, dict):
            if isinstance(jw_cfg.get('school'), str):
                blob['jw']['school'] = jwapi.normalize_school(jw_cfg['school'])
            if isinstance(jw_cfg.get('webVpn'), bool):
                blob['jw']['webVpn'] = jw_cfg['webVpn']
        ob_cfg = raw.get('onboarding')
        if isinstance(ob_cfg, dict):
            if isinstance(ob_cfg.get('done'), bool):
                blob['onboarding']['done'] = ob_cfg['done']
            if isinstance(ob_cfg.get('skipped'), bool):
                blob['onboarding']['skipped'] = ob_cfg['skipped']
            if ob_cfg.get('version') is not None:
                try:
                    blob['onboarding']['version'] = max(1, int(ob_cfg['version']))
                except (TypeError, ValueError):
                    pass
        ai_cfg = raw.get('ai')
        if isinstance(ai_cfg, dict):
            prov = str(ai_cfg.get('provider') or 'deepseek').strip().lower()
            if prov in aihelper.PRESETS:
                blob['ai']['provider'] = prov
            proto = str(ai_cfg.get('protocol') or '').strip().lower()
            if proto in aihelper.PROTOCOLS:
                blob['ai']['protocol'] = proto
            elif prov in aihelper.PRESETS:
                blob['ai']['protocol'] = aihelper.PRESETS[prov]['protocol']
            for k, lim in (('baseUrl', 240), ('model', 120), ('apiKey', 240)):
                if isinstance(ai_cfg.get(k), str):
                    blob['ai'][k] = ai_cfg[k].strip()[:lim]
            if str(ai_cfg.get('reasoningEffort') or '').strip().lower() in aihelper.EFFORT_LEVELS:
                blob['ai']['reasoningEffort'] = str(ai_cfg['reasoningEffort']).strip().lower()
        cx = raw.get('cx')
        if isinstance(cx, dict):
            loc = cx.get('location')
            if isinstance(loc, dict):
                blob['cx']['location'] = {
                    'address': str(loc.get('address') or '').strip(),
                    'lat': _clamp(loc.get('lat'), -90, 90),
                    'lng': _clamp(loc.get('lng'), -180, 180),
                }
            ec = cx.get('extraCourses')
            if isinstance(ec, list):
                blob['cx']['extraCourses'] = _clean_extra_courses(ec)
            # 这两个开关必须也读回来，否则保存进去的 false 在下次读取时
            # 被忽略、退回默认的 true —— 表现就是「取消勾选后又被自动勾上」。
            if isinstance(cx.get('autoSign'), bool):
                blob['cx']['autoSign'] = cx['autoSign']
            if isinstance(cx.get('autoLiveQr'), bool):
                blob['cx']['autoLiveQr'] = cx['autoLiveQr']
            if isinstance(cx.get('autoQuiz'), bool):
                blob['cx']['autoQuiz'] = cx['autoQuiz']
            if cx.get('autoQuizSubjective') in ('skip_notify', 'ref_direct', 'ai_answer'):
                blob['cx']['autoQuizSubjective'] = cx['autoQuizSubjective']
            if isinstance(cx.get('autoFanout'), bool):
                blob['cx']['autoFanout'] = cx['autoFanout']
            blob['cx']['locations'] = _clean_locations(cx.get('locations'))
            blob['cx']['locationMemory'] = _clean_location_memory(cx.get('locationMemory'))
            lid = str(cx.get('locationId') or '').strip()
            if lid:
                blob['cx']['locationId'] = lid
            if cx.get('probeWarnKm') is not None:
                blob['cx']['probeWarnKm'] = _clamp(cx.get('probeWarnKm'), 1, 100)
            for k in ('mapKey', 'mapCity', 'primaryId', 'secondaryId'):
                if isinstance(cx.get(k), str):
                    blob['cx'][k] = cx[k].strip()[:120]
            if isinstance(cx.get('scanInactive'), bool):
                blob['cx']['scanInactive'] = cx['scanInactive']
            if cx.get('placeSwitchKm') is not None:
                blob['cx']['placeSwitchKm'] = _clamp(cx.get('placeSwitchKm'), 1, 200)
    # 旧配置只有一组 location：迁移成一条地点档案，多地点从第一版起就有内容
    cx_blob = blob['cx']
    if not cx_blob['locations']:
        loc0 = cx_blob['location']
        if loc0.get('address') or loc0.get('lat') or loc0.get('lng'):
            cx_blob['locations'] = [{
                'id': 'default', 'name': '默认地点',
                'address': loc0.get('address') or '',
                'lat': loc0.get('lat') or 0.0,
                'lng': loc0.get('lng') or 0.0,
            }]
            cx_blob['locationId'] = 'default'
    ids = [x['id'] for x in cx_blob['locations']]
    if ids and cx_blob['locationId'] not in ids:
        cx_blob['locationId'] = ids[0]
    return blob


def im_session() -> dict:
    """给前端环信 Web SDK 用的连接参数（uid + access token）。

    环信域名必须是 VIP6 的 a1-vip6.easecdn.com —— 老域名下任何用户名都
    返回 user not found，容易误判成账号问题。
    """
    store = CX.signer.api.store
    user_obj = store.get_user() or {}
    im = user_obj.get('imAccount') or {}
    user = str(im.get('userName') or '')
    pwd = str(im.get('password') or '')

    # 老版本登录过的 store 里没有 imAccount 字段（那时候还没解析它）。
    # 光提示"重新登录"没用——用户重登后如果 refresh 失败，store 还是旧的。
    # 这里现场补一次：refresh_user 会重新拉用户信息、解析 accountInfo.imAccount 并写盘。
    if not user or not pwd:
        try:
            ok, why = CX.signer.api.refresh_user()
            yktcore.log(f'[群聊] 现场补 IM 账号：ok={ok} {why}')
        except Exception as e:                           # noqa: BLE001
            yktcore.log(f'[群聊] 现场补 IM 账号失败：{e}')
        user_obj = store.get_user() or {}
        im = user_obj.get('imAccount') or {}
        user = str(im.get('userName') or '')
        pwd = str(im.get('password') or '')

    if not user or not pwd:
        # 把诊断信息带回前端：有 cookie 但服务端没给 accountInfo，和根本没登录是两回事
        diag = {
            'hasCookie': bool(store.get_cookie()),
            'userKeys': sorted(user_obj.keys()),
            'imKeys': sorted(im.keys()) if isinstance(im, dict) else [],
        }
        yktcore.log(f'[群聊] 仍然没有 IM 账号：{diag}')
        return {'ok': False, 'error': '服务端没给 IM 账号（cookie '
                + ('在' if diag['hasCookie'] else '不在') + '，user 字段 '
                + ','.join(diag['userKeys']) + '）', 'diag': diag}
    try:
        tok, err = cxchat.login(user, pwd)
    except Exception as e:                               # noqa: BLE001
        return {'ok': False, 'error': friendly_error(e)}
    if err:
        return {'ok': False, 'error': err}
    groups: list[dict] = []
    try:
        groups = cxchat.joined_groups(tok, user)[:20]
    except Exception as e:                               # noqa: BLE001
        yktcore.log(f'[群聊] 取群列表失败：{e}')
    return {'ok': True, 'uid': user, 'token': tok, 'appKey': cxchat.APP_KEY,
            'groups': [{'groupId': g.get('groupId'), 'name': g.get('name')} for g in groups]}


def write_settings(patch: dict, force_ai: bool = False) -> dict:
    cfg = read_settings()
    if isinstance(patch.get('autoPlay'), bool):
        cfg['autoPlay'] = patch['autoPlay']
    streams = patch.get('streams') or {}
    if isinstance(streams, dict):
        for k in ('teacher', 'student', 'ppt'):
            if isinstance(streams.get(k), bool):
                cfg['streams'][k] = streams[k]
    ppt = patch.get('ppt') or {}
    if isinstance(ppt, dict):
        for k, lo, hi in (('fps', 5, 30), ('quality', 1, 10)):
            if ppt.get(k) is not None:
                try:
                    cfg['ppt'][k] = max(lo, min(hi, int(ppt[k])))
                except (TypeError, ValueError):
                    pass
    ykt = patch.get('ykt') or {}
    if isinstance(ykt, dict):
        mode = str(ykt.get('signMode') or '').strip().lower()
        if mode in YKT_SIGN_MODES:
            cfg['ykt']['signMode'] = mode
        if isinstance(ykt.get('autoSign'), bool):
            cfg['ykt']['autoSign'] = ykt['autoSign']
        if isinstance(ykt.get('qrAutoSign'), bool):
            cfg['ykt']['qrAutoSign'] = ykt['qrAutoSign']
        if isinstance(ykt.get('scanFreeFirst'), bool):
            cfg['ykt']['scanFreeFirst'] = ykt['scanFreeFirst']
        if isinstance(ykt.get('aiAutoAnswer'), bool):
            cfg['ykt']['aiAutoAnswer'] = ykt['aiAutoAnswer']
        um = str(ykt.get('unlimitedMode') or '').strip().lower()
        if um in ('notice', 'delay', 'ai'):
            cfg['ykt']['unlimitedMode'] = um
        if ykt.get('unlimitedDelayMin') is not None:
            try:
                cfg['ykt']['unlimitedDelayMin'] = max(1, min(180, int(ykt['unlimitedDelayMin'])))
            except (TypeError, ValueError):
                pass
    auto_cfg = patch.get('autoSign') or {}
    if isinstance(auto_cfg, dict):
        if auto_cfg.get('pollIntervalSec') is not None:
            try:
                sec = int(auto_cfg['pollIntervalSec'])
                cfg['autoSign']['pollIntervalSec'] = max(
                    autosign.MIN_POLL_INTERVAL,
                    min(autosign.MAX_POLL_INTERVAL, sec),
                )
            except (TypeError, ValueError):
                pass
        if isinstance(auto_cfg.get('webhookUrl'), str):
            wh = auto_cfg['webhookUrl'].strip()
            if not wh or wh.startswith(('http://', 'https://')):
                cfg['autoSign']['webhookUrl'] = wh
        if isinstance(auto_cfg.get('nightSleep'), bool):
            cfg['autoSign']['nightSleep'] = auto_cfg['nightSleep']
        for ak in ('scheduleSmartPoll', 'classRemind', 'examRemind'):
            if isinstance(auto_cfg.get(ak), bool):
                cfg['autoSign'][ak] = auto_cfg[ak]
        if isinstance(auto_cfg.get('preLiveQrWatch'), bool):
            cfg['autoSign']['preLiveQrWatch'] = auto_cfg['preLiveQrWatch']
        if isinstance(auto_cfg.get('breakQrWatch'), bool):
            cfg['autoSign']['breakQrWatch'] = auto_cfg['breakQrWatch']
        for _lk, _lo, _hi in (('preLiveQrLeadSec', 0, 300), ('preLiveQrHoldSec', 60, 600)):
            if auto_cfg.get(_lk) is not None:
                try:
                    cfg['autoSign'][_lk] = max(_lo, min(_hi, int(auto_cfg[_lk])))
                except (TypeError, ValueError):
                    pass
        if isinstance(auto_cfg.get('courseRules'), dict):
            cur_rules = cfg['autoSign'].setdefault('courseRules', {})
            cur_rules.update(_clean_course_rules(auto_cfg['courseRules']))
        rdel = auto_cfg.get('courseRulesDelete')
        if rdel == '__all__':
            cfg['autoSign']['courseRules'] = {}
        elif isinstance(rdel, list):
            cur_rules = cfg['autoSign'].setdefault('courseRules', {})
            for rk in rdel:
                cur_rules.pop(str(rk or '').strip(), None)
    jw_cfg = patch.get('jw') or {}
    if isinstance(jw_cfg, dict):
        if isinstance(jw_cfg.get('school'), str):
            sc = jwapi.normalize_school(jw_cfg['school'])
            cfg['jw']['school'] = sc
            try:
                JW.set_school(sc)
                if sc == 'hfut':
                    with STATE.lock:
                        if STATE.no_account and not STATE.courses:
                            STATE.loaded = False
                else:
                    LIVE_QR_WATCHER.cancel_all()
                    try:
                        if PPT_RELAY.running and not PPT_RELAY.manual:
                            PPT_RELAY.stop()
                    except NameError:
                        pass
                    with STATE.lock:
                        STATE.api = None
                        STATE.username = ''
                        STATE.courses = []
                        STATE.no_account = True
                        STATE.loaded = True
                        STATE.offline = False
                        STATE.error = ''
                        STATE.status = (
                            '安徽大学模式 · 可使用教务 / 校园卡 / 在线课堂'
                            if sc == 'ahu'
                            else '免教务模式 · 可直接使用雨课堂 / 学习通'
                        )
                        STATE.auto.update(phase='off', lessonId='', title='', streams=[],
                                          message='当前学校模式不启用教室直播',
                                          players=0, playerNames=[])
            except NameError:
                pass
        if isinstance(jw_cfg.get('webVpn'), bool):
            cfg['jw']['webVpn'] = jw_cfg['webVpn']
            try:
                JW.set_use_webvpn(jw_cfg['webVpn'])
            except NameError:
                pass
    ob_cfg = patch.get('onboarding') or {}
    if isinstance(ob_cfg, dict):
        if isinstance(ob_cfg.get('done'), bool):
            cfg['onboarding']['done'] = ob_cfg['done']
        if isinstance(ob_cfg.get('skipped'), bool):
            cfg['onboarding']['skipped'] = ob_cfg['skipped']
        if ob_cfg.get('version') is not None:
            try:
                cfg['onboarding']['version'] = max(1, int(ob_cfg['version']))
            except (TypeError, ValueError):
                pass
    ai_cfg = patch.get('ai') or {}
    if isinstance(ai_cfg, dict):
        prov = str(ai_cfg.get('provider') or '').strip().lower()
        if prov in aihelper.PRESETS:
            cfg['ai']['provider'] = prov
        proto = str(ai_cfg.get('protocol') or '').strip().lower()
        if proto in aihelper.PROTOCOLS:
            cfg['ai']['protocol'] = proto
        for k, lim in (('baseUrl', 240), ('model', 120), ('apiKey', 240)):
            if isinstance(ai_cfg.get(k), str):
                val = ai_cfg[k].strip()[:lim]
                if k == 'baseUrl' and val and not val.startswith(('http://', 'https://')):
                    continue
                cfg['ai'][k] = val
        effort = str(ai_cfg.get('reasoningEffort') or '').strip().lower()
        if effort in aihelper.EFFORT_LEVELS:
            cfg['ai']['reasoningEffort'] = effort
        # 保存时校验：模型必须支持深度思考（用户要求「拒绝快速模式」）。
        # 只在新配的模型非空且确实换了模型时校验，避免旧配置被误拦。
        touched_model = ('model' in ai_cfg) or ('reasoningEffort' in ai_cfg)
        new_model = str(cfg['ai'].get('model') or '').strip()
        if (touched_model and new_model and not force_ai
                and not aihelper.model_supports_thinking(new_model)):
            raise ValueError(
                f'当前模型 {new_model} 不支持深度思考，请换用支持思考的模型'
                f'（如 deepseek-reasoner / o3 / claude-sonnet-4 / gemini-2.5 等）')
    cx = patch.get('cx') or {}
    if isinstance(cx, dict):
        loc = cx.get('location')
        if isinstance(loc, dict):
            cur = cfg['cx']['location']
            if 'address' in loc:
                cur['address'] = str(loc.get('address') or '').strip()
            if loc.get('lat') is not None:
                cur['lat'] = _clamp(loc.get('lat'), -90, 90)
            if loc.get('lng') is not None:
                cur['lng'] = _clamp(loc.get('lng'), -180, 180)
        # 下面这几项与 location 无关，必须在外层判断里 —— 之前误缩进到
        # `if isinstance(loc, dict)` 内部，导致只有同时改坐标时才生效：
        # 单独关「自动刷新」、单独加课都会被静默丢掉。
        ec = cx.get('extraCourses')
        if isinstance(ec, list):
            cfg['cx']['extraCourses'] = _clean_extra_courses(ec)
        if isinstance(cx.get('autoSign'), bool):
            cfg['cx']['autoSign'] = cx['autoSign']
        if isinstance(cx.get('autoLiveQr'), bool):
            cfg['cx']['autoLiveQr'] = cx['autoLiveQr']
        if isinstance(cx.get('locations'), list):
            cfg['cx']['locations'] = _clean_locations(cx['locations'])
        lid = str(cx.get('locationId') or '').strip()
        if lid:
            ids = [x['id'] for x in cfg['cx']['locations']]
            if lid in ids:
                cfg['cx']['locationId'] = lid
        if cx.get('probeWarnKm') is not None:
            cfg['cx']['probeWarnKm'] = _clamp(cx.get('probeWarnKm'), 1, 100)
        for k in ('mapKey', 'mapCity', 'primaryId', 'secondaryId'):
            if isinstance(cx.get(k), str):
                cfg['cx'][k] = cx[k].strip()[:120]
        if isinstance(cx.get('scanInactive'), bool):
            cfg['cx']['scanInactive'] = cx['scanInactive']
        if isinstance(cx.get('autoQuiz'), bool):
            cfg['cx']['autoQuiz'] = cx['autoQuiz']
        if cx.get('autoQuizSubjective') in ('skip_notify', 'ref_direct', 'ai_answer'):
            cfg['cx']['autoQuizSubjective'] = cx['autoQuizSubjective']
        if isinstance(cx.get('autoFanout'), bool):
            cfg['cx']['autoFanout'] = cx['autoFanout']
        if cx.get('placeSwitchKm') is not None:
            cfg['cx']['placeSwitchKm'] = _clamp(cx.get('placeSwitchKm'), 1, 200)
        mem = cx.get('locationMemory')
        if isinstance(mem, dict):
            cur = cfg['cx']['locationMemory']
            cur.update(_clean_location_memory(mem))
            if len(cur) > 200:
                for k in list(cur.keys())[:-200]:
                    cur.pop(k, None)
        mem_del = cx.get('locationMemoryDelete')
        if mem_del == '__all__':
            cfg['cx']['locationMemory'] = {}
        elif isinstance(mem_del, list):
            cur = cfg['cx']['locationMemory']
            for k in mem_del:
                cur.pop(str(k or '').strip(), None)
        # 让 location 始终等于当前默认地点：旧 UI 改 location、新 UI 改
        # locations/locationId，两条路最后都落到同一个状态。
        if cfg['cx']['locations']:
            if isinstance(loc, dict):
                for it in cfg['cx']['locations']:
                    if it['id'] == cfg['cx']['locationId']:
                        it['address'] = cfg['cx']['location']['address']
                        it['lat'] = cfg['cx']['location']['lat']
                        it['lng'] = cfg['cx']['location']['lng']
                        break
            else:
                for it in cfg['cx']['locations']:
                    if it['id'] == cfg['cx']['locationId']:
                        cfg['cx']['location'] = {'address': it['address'],
                                                 'lat': it['lat'],
                                                 'lng': it['lng']}
                        break
    try:
        CRED_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), 'utf-8')
        os.replace(tmp, SETTINGS_FILE)
    except OSError:
        pass
    if not (cfg.get('cx') or {}).get('autoQuiz'):
        _cancel_all_auto_quiz()
    if 'AUTOSIGN' in globals():
        AUTOSIGN.notify_config_changed()
    return cfg


def export_settings(include_secrets: bool = False) -> dict:
    """导出当前设置供跨设备迁移；默认擦除 API Key / 地图 Key / Webhook。"""
    cfg = read_settings()
    try:
        _enrich_location_memory_names(cfg)
    except Exception:                                  # noqa: BLE001
        pass
    if not include_secrets:
        if isinstance(cfg.get('ai'), dict):
            cfg['ai']['apiKey'] = ''
        if isinstance(cfg.get('cx'), dict):
            cfg['cx']['mapKey'] = ''
        if isinstance(cfg.get('autoSign'), dict):
            cfg['autoSign']['webhookUrl'] = ''
    return {
        'hfutoneConfig': 1,
        'includeSecrets': bool(include_secrets),
        'exportedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'settings': cfg,
    }


def import_settings(payload: dict) -> tuple[bool, dict | str]:
    """导入另一台设备导出的设置；空敏感字段不会覆盖本机已填写的密钥。"""
    if not isinstance(payload, dict):
        return False, '配置格式必须是 JSON 对象'
    raw = payload.get('settings') if ('settings' in payload and isinstance(payload.get('settings'), dict)) else payload
    if not isinstance(raw, dict):
        return False, '缺少 settings 对象'
    if not any(k in raw for k in DEFAULT_SETTINGS):
        return False, '未识别到有效的 HFUTone 配置项'
    patch = json.loads(json.dumps(raw))
    # 若导出时选择脱敏（密钥为空字符串），导入时不抹掉本机已有密钥
    if isinstance(patch.get('ai'), dict) and not str(patch['ai'].get('apiKey') or '').strip():
        patch['ai'].pop('apiKey', None)
    if isinstance(patch.get('cx'), dict) and not str(patch['cx'].get('mapKey') or '').strip():
        patch['cx'].pop('mapKey', None)
    if isinstance(patch.get('autoSign'), dict) and not str(patch['autoSign'].get('webhookUrl') or '').strip():
        patch['autoSign'].pop('webhookUrl', None)
    try:
        return True, write_settings(patch)
    except ValueError as exc:
        return False, str(exc)


LIVE_WORDS = ('正在直播', '直播中', '直播', '进行中')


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


def open_players(api, streams: list, cfg: dict,
                 skip=()) -> tuple[int, str, list, list]:
    """按设置拉起播放器窗口。

    默认只拉老师/学生，PPT 走侧栏内嵌；勾上 streams.ppt 就把 PPT 也开成独立
    窗口，回到最初版本的三路全开（侧栏那路不动，页面布局靠它）。

    skip 是已经开过的流名——自动推流每 12 秒轮一次，靠它避免同一路开两遍。
    返回 (启动数, 提示, 未开播名单, 本次启动的名字)。
    """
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
                with STATE.lock:
                    STATE.player_pids.append(proc.pid)
            except Exception:            # noqa: BLE001
                pass
    return opened, '', [s['name'] for s in not_yet], names


# ------------------------------------------------------------- 自动推流
_AUTOPILOT_LOCK = threading.Lock()
_AUTOPILOT_STARTED = False
_AUTOPILOT_WAKE = threading.Event()
_AUTOPILOT_LAST_REFRESH = 0.0
_AUTOPILOT_REFRESH_WAIT_SEC = 30.0     # 待播时每 30 秒重拉课表感知开播
_AUTOPILOT_REFRESH_LIVE_SEC = 60.0     # 在播时每 60 秒重拉课表感知下播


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
    global _AUTOPILOT_LAST_REFRESH
    ts = time.time() if now is None else float(now)
    cfg = read_settings()
    if getattr(JW, 'school', 'hfut') != 'hfut':
        # 安大 / 免教务模式不启用合工大教室直播：停掉自动接画面，不拉直播列表
        if PPT_RELAY.running and not PPT_RELAY.manual:
            PPT_RELAY.stop()
        with STATE.lock:
            if PPT_RELAY.running and PPT_RELAY.manual:
                STATE.auto.update(phase='playing', message='',
                                  lessonId=str(STATE.auto.get('lessonId') or ''))
            else:
                STATE.auto.update(phase='off', lessonId='', title='', streams=[],
                                  message='当前学校模式不启用教室直播',
                                  players=0, playerNames=[])
        return
    if not cfg['autoPlay']:
        # 只收自动接的那一路。手动拉的画面（PPT_RELAY.manual）是用户自己点
        # 出来的，关开关不该顺手掐掉；状态也别覆盖成 off——否则用户刚手动
        # 接上的画面，侧栏却写着"自动推流已关闭"，看着像坏了。
        if PPT_RELAY.running and not PPT_RELAY.manual:
            PPT_RELAY.stop()
        with STATE.lock:
            if PPT_RELAY.running and PPT_RELAY.manual:
                # 手动画面还在跑：保持"在播"，且把 lessonId 一起写上——
                # 快速路径靠 lessonId 判"这一场已处理过"，缺了它会每 12 秒重跑一遍。
                STATE.auto.update(phase='playing', message='',
                                  lessonId=str(STATE.auto.get('lessonId') or ''))
            else:
                STATE.auto.update(phase='off', message='自动推流已关闭')
        return
    try:
        u, p = read_creds()
        if not u or not p:
            with STATE.lock:
                STATE.auto.update(phase='waiting', message='请先点右上角「账号」登录以启用自动接画面')
            return
        api = STATE.ensure_api()
        with STATE.lock:
            rows = list(STATE.courses or [])
            auto_phase = str(STATE.auto.get('phase') or '')
        refresh_gap = (_AUTOPILOT_REFRESH_LIVE_SEC
                       if auto_phase in ('playing', 'external')
                       else _AUTOPILOT_REFRESH_WAIT_SEC)
        if (not rows) or (ts - _AUTOPILOT_LAST_REFRESH >= refresh_gap):
            fresh_rows = api.list_lives()
            _AUTOPILOT_LAST_REFRESH = ts
            if fresh_rows is not None:
                rows = fresh_rows
                with STATE.lock:
                    STATE.courses = rows
                    STATE.courses_at = time.time()
                    STATE.loaded = True
                    STATE.no_account = False
                    STATE.offline = False
                    STATE.error = ''
                    STATE.status = f'就绪 · {len(rows)} 场直播'
        lives = live_courses(rows)
        if not lives:
            # 手动拉的画面不归自动推流管，别把用户刚接上的画面关掉
            if PPT_RELAY.running and not PPT_RELAY.manual:
                PPT_RELAY.stop()
            with STATE.lock:
                if PPT_RELAY.running and PPT_RELAY.manual:
                    # 手动接的画面还在跑，状态保持"在播"，别写成"等待开播"；
                    # lessonId 一并带上，避免快速路径每轮重跑
                    STATE.auto.update(phase='playing', message='',
                                      lessonId=str(STATE.auto.get('lessonId') or ''))
                else:
                    STATE.auto.update(phase='waiting', lessonId='', title='',
                                      streams=[], message='等待课程开播', players=0,
                                      playerNames=[])
            return
        cur = _pick_best_live_course(lives) or lives[0]
        lid = str(cur.get('id') or '')
        with STATE.lock:
            auto = dict(STATE.auto)
        # 这一场已经处理过就别重复开播放器。
        # 注意判据不能用 PPT_RELAY.running：勾了「PPT 独立窗口」时 relay 是停的
        # （PPT 交给 mpv），用 relay 判会每 12 秒重开一遍 mpv 窗口。
        # 改成看状态里的 lessonId 是否已对上。
        if auto.get('lessonId') == lid and auto.get('phase') in ('playing', 'external'):
            done = list(auto.get('playerNames') or [])
            opened, _, _, names = open_players(
                api, get_streams(api, lid), cfg, skip=done)
            if names:
                with STATE.lock:
                    STATE.auto.update(playerNames=done + names,
                                      players=len(done) + len(names))
            return                                        # 已经在推这一场
        streams = get_streams(api, lid)
        ppt = ppt_stream(streams)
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
            if PPT_RELAY.running and not PPT_RELAY.manual:
                PPT_RELAY.stop()
            res = {'ok': True, 'error': '', 'external': True}
        else:
            res = PPT_RELAY.start(ppt.get('rtmp') or ppt.get('hls') or '',
                                  title=str(cur.get('name') or ''),
                                  fps=cfg['ppt']['fps'], quality=cfg['ppt']['quality'])
        # 内嵌那路没就绪、且用户也没要独立 PPT 窗口 —— 这一场就整场不接，
        # 别让侧栏黑着还显示"直播中"。
        if not res.get('ok') and not want_ppt_window:
            with STATE.lock:
                STATE.auto.update(phase='no-ppt' if not ppt else 'starting',
                                  lessonId=lid, title=str(cur.get('name') or ''),
                                  message=res.get('error', ''))
            return
        # 这一场已经开过的播放器别再开一遍（PPT 反复重试时尤其要防）
        done = list(auto.get('playerNames') or []) if auto.get('lessonId') == lid else []
        opened, note, _, names = open_players(api, streams, cfg, skip=done)
        # PPT 交给独立窗口时，侧栏没有内嵌画面，状态要说清楚（别显示"直播中"）
        if res.get('external'):
            phase = 'external'
        elif res.get('ok'):
            phase = 'playing'
        else:
            phase = 'error'
        with STATE.lock:
            STATE.auto.update(phase=phase,
                              lessonId=lid, title=str(cur.get('name') or ''),
                              message=('' if res.get('ok') else res.get('error', '')),
                              streams=_serialize_live_streams(streams),
                              players=len(done) + opened,
                              playerNames=done + names, at=time.time())
    except Exception as e:                            # noqa: BLE001
        with STATE.lock:
            STATE.auto.update(phase='error', message=friendly_error(e))


# --------------------------------------------------------------------- 凭据
def _enc_secret(plain: str) -> str:
    if not plain:
        return ''
    enc = yktcore._dpapi(plain.encode('utf-8'), False)
    if enc:
        return 'enc:' + base64.b64encode(enc).decode('ascii')
    return plain


def _dec_secret(raw: str) -> str:
    if not raw:
        return ''
    if isinstance(raw, str) and raw.startswith('enc:'):
        try:
            plain = yktcore._dpapi(base64.b64decode(raw[4:]), True)
            return plain.decode('utf-8', 'replace') if plain else ''
        except (ValueError, OSError):
            return ''
    return str(raw)


def _migrate_legacy_creds() -> None:
    """旧凭据迁移：web 相邻 .config/creds.json → 持久配置目录 jw-creds.json。

    安卓每次升级解压 assets 时旧位置不可靠（凭据丢失 → 教务失活后被迫重输
    账号密码）；yktcore.CONFIG_DIR 与 ykt.json 同目录，跨版本持久。
    只迁移一次：新文件存在即跳过，不覆盖。
    """
    try:
        if CRED_FILE.exists() or not LEGACY_CRED_FILE.exists():
            return
        CRED_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(LEGACY_CRED_FILE, CRED_FILE)
        yktcore.log('[教务] 旧凭据已迁移到持久配置目录')
    except OSError:
        pass


def read_creds() -> tuple[str, str]:
    """读取凭据：先看自己的配置文件（兼容 enc: 密文与旧版明文），再回落到原程序的注册表项。

    首次调用时把旧位置（web 相邻 .config/creds.json，安卓升级解压不可靠）
    的凭据迁移到持久配置目录，之后教务失活就能用保存的凭据自动重登。
    """
    _migrate_legacy_creds()
    try:
        if CRED_FILE.exists():
            blob = json.loads(CRED_FILE.read_text('utf-8'))
            u = str(blob.get('username') or '')
            p = _dec_secret(blob.get('password') or '')
            if u and p:
                return u, p
    except (OSError, ValueError):
        pass
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH) as k:
            u = winreg.QueryValueEx(k, 'Username')[0]
            p = _dec_secret(winreg.QueryValueEx(k, 'Password')[0])
            return str(u), str(p)
    except Exception:
        return os.environ.get('HFUT_USER', ''), os.environ.get('HFUT_PASS', '')


def write_creds(username: str, password: str) -> str:
    """保存凭据：使用 DPAPI 加密密码写入配置文件，不再把明文同步进注册表。

    返回实际使用的存储位置，便于前端提示。
    """
    enc_pw = _enc_secret(password)
    try:
        CRED_DIR.mkdir(parents=True, exist_ok=True)
        CRED_FILE.write_text(json.dumps({
            'username': username, 'password': enc_pw,
        }, ensure_ascii=False), 'utf-8')
        return 'file'
    except OSError:
        pass
    # 配置文件不可写时才退回注册表（同样写密文）
    try:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_WRITE) as k:
            winreg.SetValueEx(k, 'Username', 0, winreg.REG_SZ, username)
            winreg.SetValueEx(k, 'Password', 0, winreg.REG_SZ, enc_pw)
        return 'registry'
    except Exception:
        return 'none'


def read_ahu_creds() -> tuple[str, str]:
    """读取安大教务独立凭据（.config/jw-creds-ahu.json），与合工大及校园卡完全隔离。"""
    try:
        if AHU_CRED_FILE.exists():
            blob = json.loads(AHU_CRED_FILE.read_text('utf-8'))
            u = str(blob.get('username') or '')
            p = _dec_secret(blob.get('password') or '')
            if u and p:
                return u, p
    except (OSError, ValueError):
        pass
    return '', ''


def _atomic_write_secret_json(path: Path, payload: dict) -> None:
    """原子写入凭据 JSON，并在 POSIX/Android 下收紧为 0600 权限。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False), 'utf-8')
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_ahu_creds(username: str, password: str) -> None:
    try:
        _atomic_write_secret_json(AHU_CRED_FILE, {
            'username': username, 'password': _enc_secret(password),
        })
    except OSError as exc:
        yktcore.log(f'[教务] 安大凭据保存失败：{exc}')


def clear_ahu_creds() -> None:
    """扫码切换到不同/未知安大账号时清除本机保存的旧教务密码，防会话过期后静默切回旧账号。"""
    try:
        if AHU_CRED_FILE.exists():
            AHU_CRED_FILE.unlink()
    except OSError as exc:
        yktcore.log(f'[教务] 安大凭据清理失败：{exc}')


def read_active_jw_creds() -> tuple[str, str]:
    """按当前生效学校返回对应教务凭据，杜绝跨校串用。"""
    try:
        sc = getattr(JW, 'school', 'hfut')
    except NameError:
        sc = jwapi.normalize_school((read_settings().get('jw') or {}).get('school'))
    if sc == 'ahu':
        return read_ahu_creds()
    if sc == 'none':
        return '', ''
    return read_creds()


def read_card_creds() -> tuple[str, str]:
    """安大校园卡凭据：密码为「智慧安大」CAS 密码，学号缺省仅沿用安大教务学号。"""
    user, pwd = '', ''
    try:
        if CARD_CRED_FILE.exists():
            blob = json.loads(CARD_CRED_FILE.read_text('utf-8'))
            user = str(blob.get('username') or '')
            pwd = _dec_secret(blob.get('password') or '')
    except (OSError, ValueError):
        pass
    if not user:
        user = read_ahu_creds()[0]
    return user, pwd


def write_card_creds(username: str, password: str) -> None:
    try:
        _atomic_write_secret_json(CARD_CRED_FILE, {
            'username': username, 'password': _enc_secret(password),
        })
    except OSError as exc:
        yktcore.log(f'[校园卡] 凭据保存失败：{exc}')


def clear_card_creds() -> None:
    """退出校园卡时清除本机保存的智慧安大密码，防止下次进入又静默自动重登。"""
    try:
        if CARD_CRED_FILE.exists():
            CARD_CRED_FILE.unlink()
    except OSError as exc:
        yktcore.log(f'[校园卡] 凭据清理失败：{exc}')


def _has_existing_user_data() -> bool:
    """检测是否已有真实账号或课表缓存（不看 settings.json，避免引导中途杀后台被误判老用户）。

    注意 ykt.json 在全新安装首次启动就会被写入 device_uuid（仅此一项不是用户数据），
    所以不能只看文件存在/大小，必须确认里面有登录态或已签记录，否则首次启动引导
    永远会被误判成老用户而跳过。
    """
    try:
        ykt_path = CRED_DIR / 'ykt.json'
        if ykt_path.exists():
            raw = json.loads(ykt_path.read_text('utf-8'))
            if isinstance(raw, dict):
                user = raw.get('user')
                checked = raw.get('checked')
                if (str(raw.get('cookie') or '').strip()
                        or str(raw.get('app_cookie') or '').strip()
                        or (isinstance(user, dict) and bool(user))
                        or (isinstance(checked, dict) and bool(checked))):
                    return True
    except (OSError, ValueError):
        pass
    for p in (CRED_DIR / 'jw-creds.json', CRED_DIR / 'jw-creds-ahu.json',
              CRED_DIR / 'card-creds.json', CRED_DIR / 'cx.json',
              CRED_DIR / 'cx-accounts.json', CRED_DIR / 'jw-cache.json',
              CRED_DIR / 'jw-cache-ahu.json'):
        try:
            if p.exists() and p.stat().st_size > 2:
                return True
        except OSError:
            pass
    return False


# --------------------------------------------------------------------- 状态
# 直接运行 `python web/server.py` 时模块名为 '__main__'，先注册 'server' 别名，
# 避免 server_state._sv() 在导入期查 sys.modules['server'] 抛 KeyError。
sys.modules.setdefault('server', sys.modules[__name__])
from server_state import (  # noqa: E402
    State,
    get_streams,
    _read_courses_cache,
    append_client_log,
    STATE,
    YktState,
    YKT,
    AppLoginState,
    APPLOGIN,
    QrLoginState,
    QRLOGIN,
    _commit_helper_store,
    _cx_priority_names,
    _apply_cx_signer_settings,
    _init_cx_signer,
    CxState,
    CX_POOL,
    CX,
    CX_INTERACT,
    _on_backend_im_activities,
    _AUTO_QUIZ_LOCK,
    _AUTO_QUIZ_EVENTS,
    _AUTO_QUIZ_PRE_NOTIFIED,
    _AUTO_QUIZ_PRE_NOTIFY_MIN_SEC,
    _cancel_auto_quiz,
    _cancel_all_auto_quiz,
    _maybe_schedule_auto_quiz,
    _on_backend_im_interaction,
    _QR_ADD,
    _QR_NORMAL,
    _cx_accounts_payload,
    _cx_promote_login_if_needed,
    _reset_cx_runtime_for_switch,
    _POWER_STATE,
    _probe_network,
    _cx_im_should_connect,
    _on_autosign_location_used,
    _set_power_state,
    _today_priority_courses,
    CX_IM,
    JW,
    CARD,
    CARD_LOCK,
    _sync_ahu_card,
    _sync_ahu_card_from_cas_cookie,
    _sync_ahu_card_from_ticket,
    _trigger_cx_fanout,
    _YKT_FANOUT_LOCK,
    _YKT_FANOUT_INFLIGHT,
    _trigger_ykt_qr_fanout,
    AUTOSIGN,
    _num,
    state_payload,
)

_MAX_POST_BODY_BYTES = 24 * 1024 * 1024


class _BodyTooLargeError(Exception):
    """POST 请求体超过单次允许上限，避免超大 Content-Length 导致 OOM。"""


# --------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = 'HFUTone/1.0'

    # 静默日志，只在出错时打
    def log_message(self, fmt, *args):               # noqa: A003
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        # _send 已经统一带了 Cache-Control: no-store，这里不用再加
        self._send(code, json.dumps(obj, ensure_ascii=False).encode('utf-8'),
                   'application/json; charset=utf-8')

    def _body(self) -> dict:
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > _MAX_POST_BODY_BYTES:
            raise _BodyTooLargeError(n)
        raw = self.rfile.read(n)
        try:
            return json.loads(raw.decode('utf-8'))
        except (UnicodeDecodeError, ValueError):
            return {}

    # ------------------------------------------------------------- 安大校园卡
    def _card_guard(self, fn):
        """统一把 CardError 翻成 {ok:false, error, kind}。"""
        try:
            payload = fn()
            if isinstance(payload, dict):
                payload.setdefault('ok', True)
            self._json(payload)
        except ycard.CardError as exc:
            self._json({'ok': False, 'error': str(exc), 'kind': exc.kind})
        except Exception as exc:                              # noqa: BLE001
            yktcore.log(f'[校园卡] {exc.__class__.__name__}: {exc}')
            self._json({'ok': False, 'error': f'校园卡服务异常：{exc}', 'kind': 'error'})

    @staticmethod
    def _card_login_with_saved(force: bool = False):
        user, pwd = read_card_creds()
        if not CARD.logged_in or force:
            if not pwd:
                raise ycard.CardError('还没有填「智慧安大」密码（和教务密码不是同一个）', 'credentials')
            CARD.login(user, pwd, force=force)
        return user

    def _card_with_retry(self, fn):
        """统一封装校园卡请求：token 过期时自动用本地凭据重登并重试一次。"""
        with CARD_LOCK:
            self._card_login_with_saved()
            try:
                return fn()
            except ycard.CardError as exc:
                if exc.kind != 'expired':
                    raise
                self._card_login_with_saved(force=True)
                return fn()

    def _card_get(self, path: str):
        card_routes.handle_get(
            self, path,
            card=CARD, jw=JW, read_card_creds=read_card_creds,
            card_guard=self._card_guard, card_with_retry=self._card_with_retry,
        )

    def _card_post(self, path: str):
        card_routes.handle_post(
            self, path,
            card=CARD, card_lock=CARD_LOCK, jw=JW,
            read_card_creds=read_card_creds, write_card_creds=write_card_creds,
            clear_card_creds=clear_card_creds,
            card_guard=self._card_guard, card_with_retry=self._card_with_retry,
        )

    def _jw_get(self, path: str):
        """双校教务系统 GET 路由（状态/缓存/通知公告）。"""
        jw_routes.handle_get(
            self, path,
            jw=JW, read_active_jw_creds=read_active_jw_creds,
        )

    def _jw_post(self, path: str):
        """双校教务系统 POST 路由（切校/登录/课表刷新/WebVPN 链接转换）。"""
        jw_routes.handle_post(
            self, path,
            jw=JW, write_settings=write_settings,
            read_active_jw_creds=read_active_jw_creds,
            write_creds=write_creds, write_ahu_creds=write_ahu_creds,
        )

    def _cx_get(self, path: str):
        """学习通 GET 路由。签到是写操作，全在 POST 那边。"""
        cx_routes.handle_get(self, path, sys.modules[__name__])

    def _cx_post(self, path: str):
        cx_routes.handle_post(self, path, sys.modules[__name__])

    # ------------------------------------------------------ 雨课堂 GET 路由
    def _ykt_get(self, path: str):
        ykt_routes.handle_get(self, path, sys.modules[__name__])

    # ----------------------------------------------------- 雨课堂 POST 路由
    def _ykt_post(self, path: str):
        ykt_routes.handle_post(self, path, sys.modules[__name__])

    # ------------------------------------------------------------ 静态
    def _static(self, path: str):
        rel = path.lstrip('/') or 'index.html'
        if rel in ('', '/'):
            rel = 'index.html'
        # Android 上 /data/user/0 是指向 /data/data 的符号链接：resolve() 会把
        # 目标规范化成 /data/data/...，而 HERE 还是 /data/user/0/...，用 startswith
        # 比较就会把所有静态资源判成"越界"（整站 404）。两边都比 resolve 后的路径。
        try:
            base = HERE.resolve()
            target = (base / rel).resolve()
            inside = target.is_relative_to(base)
        except (OSError, ValueError):
            inside = False
            target = HERE / rel
        if not inside or not target.is_file():
            self._send(404, b'not found', 'text/plain; charset=utf-8')
            return
        ext = target.suffix.lower()
        ctype = {
            '.html': 'text/html; charset=utf-8',
            '.css': 'text/css; charset=utf-8',
            '.js': 'application/javascript; charset=utf-8',
            '.svg': 'image/svg+xml',
            '.png': 'image/png',
            '.ico': 'image/x-icon',
            '.json': 'application/json; charset=utf-8',
        }.get(ext, 'application/octet-stream')
        self._send(200, target.read_bytes(), ctype)

    # ------------------------------------------------------------ 路由
    def do_GET(self):                                # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        if path == '/api/state':
            # 异步加载：立即返回当前状态（骨架屏 + 前端轮询），
            # 不让页面为了等一次网络探测而白屏
            if not STATE.loaded and not STATE.loading:
                threading.Thread(target=STATE.load, daemon=True).start()
            self._json(state_payload())
            return
        if path.startswith('/api/ykt/'):
            self._ykt_get(path)
            return
        if path.startswith('/api/cx/'):
            self._cx_get(path)
            return
        if path.startswith('/api/jw/'):
            self._jw_get(path)
            return
        if path.startswith('/api/card/'):
            self._card_get(path)
            return
        if path == '/api/settings':
            cfg = read_settings()
            _enrich_location_memory_names(cfg)
            self._json({
                'ok': True,
                'settings': cfg,
                'capabilities': JW.capabilities(),
                'hasExistingData': _has_existing_user_data(),
            })
            return
        if path == '/api/settings/export':
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            inc = '1' in (qs.get('secrets') or []) or 'true' in (qs.get('secrets') or [])
            self._json({'ok': True, **export_settings(include_secrets=inc)})
            return

        if path == '/api/update/check':
            # force=1 是用户手动点「检查更新」，否则走 30 分钟缓存
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            self._json(updater.check(HERE, force='1' in (qs.get('force') or [])))
            return
        if path == '/api/update/status':
            self._json({'ok': True, **updater.download_status()})
            return
        if path == '/api/diag/text':
            # 不落盘，直接把报告给页面：安卓上 Android/data 不好找，
            # 显示出来让用户复制更实际。
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            raw_sec = (qs.get('sections') or [''])[0]
            sections = [x for x in raw_sec.split(',') if x] if raw_sec else None
            try:
                text = diag.build_report(HERE, sections=sections)
                self._json({'ok': True, 'text': text,
                            'bytes': len(text.encode('utf-8'))})
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
            return

        if path == '/api/diag/export':
            # 诊断包：版本、平台、守护状态、最近日志落成一个文本文件，内容已
            # 脱敏。出问题时让用户自己导出、自己发，不用再靠复述「点一下就崩了」。
            try:
                out = diag.export(HERE)
                size = 0
                try:
                    size = out.stat().st_size
                except OSError:
                    pass
                self._json({'ok': True, 'path': str(out), 'bytes': size})
            except Exception as exc:                 # noqa: BLE001
                self._json({'ok': False, 'error': str(exc)[:200] or '导出失败'})
            return
        if path == '/api/autosign/state':
            self._json(AUTOSIGN.status_payload())
            return

        if path == '/api/autosign/report':
            self._json(AUTOSIGN.report_payload())
            return
        if path == '/api/live/campus':
            # 校园网可达性轻量探测（默认 8s 缓存；传 force=1 强制重测）：
            # 安卓直播折叠条展开前先问一次，校外环境直接提示，不发无意义的拉流请求。
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            force = '1' in (qs.get('force') or [])
            self._json({'ok': True,
                        'reachable': _is_campus_live_reachable(force=force)})
            return

        if path == '/api/live/state':
            with STATE.lock:
                auto = dict(STATE.auto)
                lives = [{'id': str(c.get('id') or ''), 'name': str(c.get('name') or ''),
                          'statusName': str(c.get('statusName') or '')}
                         for c in live_courses(STATE.courses)]
            self._json({'ok': True, 'auto': auto, 'lives': lives,
                        'streams': list(auto.get('streams') or []),
                        'hub': STREAM_HUB.snapshot(),
                        'ppt': PPT_RELAY.snapshot(), 'settings': read_settings()})
            return
        if path == '/api/live/flv':
            self._serve_live_flv()
            return
        if path == '/api/live/hls':
            self._serve_live_hls()
            return
        if path == '/api/live/ppt/ws':
            self._serve_ppt_ws()
            return
        if path.startswith('/api/'):
            self._json({'error': 'unknown endpoint'}, 404)
            return
        self._static(path)

    def _serve_live_flv(self):
        """低延迟 HTTP-FLV 无损转发（RTMP -> ffmpeg -c copy -f flv -> mpegts.js）。"""
        if (self.headers.get('Sec-Fetch-Site') or '').lower() == 'cross-site':
            self._json({'ok': False, 'error': 'forbidden'}, 403)
            return
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        url = (qs.get('url') or [''])[0].strip()
        channel = (qs.get('channel') or ['ppt'])[0].strip() or 'ppt'
        want_audio = (qs.get('audio') or ['0'])[0].strip() in ('1', 'true', 'yes')
        if not streamhub.is_allowed_stream_url(url, extra_hosts=_allowed_stream_hosts()):
            yktcore.log(f'[直播FLV] 拒绝：非法流地址 {url[:70]}')
            self._json({'ok': False, 'error': '非法的流地址'}, 403)
            return
        # 这三行是 2026-12-15 加的：之前 /api/live/flv 一句话都不记，
        # 前端降级到 HLS 时完全查不出是"没 RTMP"还是"FFmpeg 起不来"。
        _ff = STREAM_HUB.has_ffmpeg()
        _can = STREAM_HUB.can_flv(url)
        yktcore.log(f'[直播FLV] 请求 ch={channel} audio={want_audio} '
                    f'ffmpeg={_ff} canFlv={_can} url={url[:70]}')
        if not _can:
            yktcore.log(f'[直播FLV] 拒绝：本机无 ffmpeg 且该地址不是 rtmp:// '
                        f'（安卓只能转发 RTMP 源）url={url[:70]}')
            self._json({'ok': False, 'error': '当前地址不支持低延迟 FLV 转发，请改走 HLS 模式'}, 503)
            return
        if PPT_RELAY.running and not PPT_RELAY.manual:
            PPT_RELAY.stop()
        try:
            sess = STREAM_HUB.open_flv(channel, url, with_audio=want_audio)
        except Exception as e:                                       # noqa: BLE001
            yktcore.log(f'[直播FLV] open_flv 失败：{e}  url={url[:70]}')
            self._json({'ok': False, 'error': f'启动流转发失败：{e}'}, 500)
            return
        yktcore.log(f'[直播FLV] 已开流 ch={channel} backend={getattr(sess, "backend", "ffmpeg")}')
        _sent = 0
        _t0 = time.time()
        self.send_response(200)
        self.send_header('Content-Type', 'video/x-flv')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.send_header('X-Accel-Buffering', 'no')
        self.end_headers()
        self.close_connection = True
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        try:
            for chunk in sess.iter_chunks(16384):
                self.wfile.write(chunk)
                self.wfile.flush()
                _sent += len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            sess.close()
            # 关键指标：0 字节说明"开流成功但拿不到数据"，
            # 前端 10 秒看门狗就会判 FLV 不可用并回落 HLS。
            # 有了这行才能区分"RTMP 连不上"和"拿到数据但前端解不了"。
            _el = max(0.001, time.time() - _t0)
            yktcore.log(f'[直播FLV] 结束 ch={channel} 推送 {_sent} B / {_el:.1f}s '
                        f'({_sent / _el / 1024:.0f} KB/s)')

    def _serve_live_hls(self):
        """同源代理校内 HLS（.m3u8 重写相对分片路径 + .ts 透传），供 hls.js / 安卓播放。"""
        if (self.headers.get('Sec-Fetch-Site') or '').lower() == 'cross-site':
            self._json({'ok': False, 'error': 'forbidden'}, 403)
            return
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        url = (qs.get('url') or [''])[0].strip()
        if not streamhub.is_allowed_stream_url(url, extra_hosts=_allowed_stream_hosts()):
            self._json({'ok': False, 'error': '非法的 HLS 地址'}, 403)
            return
        if not url.lower().startswith(('http://', 'https://')):
            self._json({'ok': False, 'error': '仅支持 HTTP(S) HLS 地址'}, 400)
            return
        try:
            raw, ctype, final_url = _fetch_hls_bytes(url, timeout=8.0)
        except urllib.error.HTTPError as e:
            self._json({'ok': False, 'error': f'上游 HLS HTTP {e.code}'}, e.code if 400 <= e.code < 600 else 502)
            return
        except Exception as e:                                       # noqa: BLE001
            self._json({'ok': False, 'error': f'HLS 拉取失败：{e}'}, 502)
            return
        is_m3u8 = '.m3u8' in final_url.lower() or 'mpegurl' in ctype or raw.lstrip().startswith(b'#EXTM3U')
        if is_m3u8:
            rewritten = streamhub.rewrite_hls_playlist(raw.decode('utf-8', 'replace'), final_url).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/vnd.apple.mpegurl; charset=utf-8')
            self.send_header('Content-Length', str(len(rewritten)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            try:
                self.wfile.write(rewritten)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            return
        self.send_response(200)
        self.send_header('Content-Type', ctype or 'video/mp2t')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass

    def _serve_ppt_ws(self):
        """把 PPT 帧按 WebSocket 推给页面。帧率靠 relay 的节流，这里只管转发。"""
        if not self._origin_ok():
            self._json({'ok': False, 'error': '拒绝跨站 WebSocket 连接'}, code=403)
            return
        key = self.headers.get('Sec-WebSocket-Key') or ''
        if not key:
            self._json({'ok': False, 'error': 'not a websocket handshake'}, 400)
            return
        self.send_response(101, 'Switching Protocols')
        self.send_header('Upgrade', 'websocket')
        self.send_header('Connection', 'Upgrade')
        self.send_header('Sec-WebSocket-Accept', wsserve.accept_key(key))
        self.end_headers()
        self.close_connection = True
        sock = self.connection
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(8)        # 只防写死锁；读用 select，不吃超时
        except OSError:
            return
        seq = 0
        empty_rounds = 0
        try:
            while True:
                seq, frame, at = PPT_RELAY.wait_frame(seq, timeout=2.0)
                if frame:
                    sock.sendall(wsserve.frame(frame, stamp=at))
                    empty_rounds = 0
                else:
                    empty_rounds += 1
                    # 断流超过 10 秒，或根本没在转码，就让页面自己重连
                    if empty_rounds > 5 or not PPT_RELAY.running:
                        break
                if not wsserve.peek_close(sock):
                    break
        except OSError:
            pass

    def do_HEAD(self):                               # noqa: N802
        self.do_GET()

    def _origin_ok(self) -> bool:
        """拦截来自第三方网页的跨站请求（防本地服务 CSRF / CSWSH）。无 Origin 的本机原生调用放行。"""
        sec_site = (self.headers.get('Sec-Fetch-Site') or '').strip().lower()
        if sec_site == 'cross-site':
            return False
        origin = (self.headers.get('Origin') or '').strip()
        if not origin:
            return True
        if origin.lower() == 'null':
            return False
        parsed = urllib.parse.urlsplit(origin)
        return (parsed.scheme in ('http', 'https')
                and (parsed.hostname or '').lower() in ('127.0.0.1', 'localhost'))

    def do_POST(self):                               # noqa: N802
        if not self._origin_ok():
            # 排空小请求体后再返回 403，避免 Windows 回环因未读完 body 发送 TCP RST 导致客户端收不到 403 响应。
            # 仅接受纯十进制 Content-Length 并临时设短读超时，防挂起连接阻塞线程。
            _cl_raw = (self.headers.get('Content-Length') or '').strip()
            _n = int(_cl_raw) if (_cl_raw.isascii() and _cl_raw.isdigit()) else 0
            if 0 < _n <= 65536:
                _prev_to = None
                try:
                    _prev_to = self.connection.gettimeout()
                    self.connection.settimeout(0.5)
                    _got = self.rfile.read(_n)
                    if len(_got) < _n:
                        self.close_connection = True
                except OSError:
                    self.close_connection = True
                finally:
                    try:
                        self.connection.settimeout(_prev_to)
                    except OSError:
                        pass
            else:
                self.close_connection = True
            try:
                self._json({'ok': False, 'error': '拒绝跨站请求'}, code=403)
            except OSError:
                self.close_connection = True
            return
        try:
            clen = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            clen = 0
        if clen > _MAX_POST_BODY_BYTES:
            self.close_connection = True
            self._json({'ok': False, 'error': '请求体过大'}, code=413)
            return
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith('/api/ykt/'):
            self._ykt_post(path)
            return
        if path.startswith('/api/cx/'):
            self._cx_post(path)
            return
        if path.startswith('/api/jw/'):
            self._jw_post(path)
            return
        if path.startswith('/api/card/'):
            self._card_post(path)
            return
        body = self._body()
        if not isinstance(body, dict):
            body = {}

        if path == '/api/settings':
            force_ai = bool((body or {}).get('forceThinking'))
            try:
                cfg = write_settings(body or {}, force_ai=force_ai)
            except ValueError as exc:
                # needConfirm：前端弹一次确认，用户认可后带 forceThinking=true 重发
                self._json({'ok': False, 'error': str(exc), 'needConfirm': True}, code=400)
                return
            if isinstance(body, dict) and ('autoPlay' in body or 'streams' in body):
                wake_autopilot()
            try:
                CX_IM.notify_policy_changed()
            except Exception:                        # noqa: BLE001
                pass
            self._json({'ok': True, 'settings': cfg})
            return

        if path == '/api/settings/import':
            ok, out = import_settings(body or {})
            if not ok:
                self._json({'ok': False, 'error': str(out)}, code=400)
                return
            wake_autopilot()
            try:
                CX_IM.notify_policy_changed()
            except Exception:                        # noqa: BLE001
                pass
            self._json({'ok': True, 'settings': out})
            return

        if path == '/api/app/lifecycle':
            fg = body.get('foreground') if isinstance(body, dict) else None
            on = body.get('online') if isinstance(body, dict) else None
            net_chg = bool(body.get('networkChanged')) if isinstance(body, dict) else False
            wake = bool(body.get('wake')) if isinstance(body, dict) else False
            st = _set_power_state(
                foreground=fg if isinstance(fg, bool) else None,
                online=on if isinstance(on, bool) else None,
                network_changed=net_chg,
                wake=wake,
            )
            self._json({'ok': True, **st})
            return

        if path == '/api/ai/cache':
            items = body.get('items') if isinstance(body, dict) else None
            if isinstance(items, list) and items:
                out = {}
                for it in items[:200]:
                    if not isinstance(it, dict):
                        continue
                    pid = str(it.get('problemId') or '')
                    if not pid:
                        continue
                    h = aicache.body_hash(str(it.get('body') or ''),
                                          it.get('options') or [])
                    hit = aicache.get(pid, h)
                    if hit:
                        out[pid] = hit
                self._json({'ok': True, 'answers': out})
                return
            pids = body.get('problemIds') if isinstance(body, dict) else []
            if not isinstance(pids, list):
                pids = []
            self._json({'ok': True, 'answers': aicache.lookup_many(
                [str(p) for p in pids][:200])})
            return

        if path == '/api/ai/models':
            cfg_ai = dict((read_settings().get('ai') or {}))
            if isinstance(body, dict):
                for k in ('protocol', 'baseUrl', 'apiKey'):
                    if isinstance(body.get(k), str) and body.get(k).strip():
                        cfg_ai[k] = body[k].strip()
            self._json(aihelper.list_models(cfg_ai))
            return

        if path == '/api/ai/test':
            cfg_ai = dict((read_settings().get('ai') or {}))
            if isinstance(body, dict):
                for k in ('protocol', 'baseUrl', 'model', 'apiKey', 'reasoningEffort'):
                    if isinstance(body.get(k), str) and body.get(k).strip():
                        cfg_ai[k] = body[k].strip()
            self._json(aihelper.test_connection(cfg_ai))
            return

        if path == '/api/ai/explain':
            cfg_ai, kwargs, img_err = _ai_request_params(body)
            if img_err:
                self._json({'ok': False, 'error': img_err, 'kind': 'bad_request',
                            'hint': '图片过大时请截取题目区域后再试', 'retryable': False})
                return
            self._json(aihelper.explain_question(cfg_ai, **kwargs))
            return

        if path == '/api/ai/explain_stream':
            cfg_ai, kwargs, img_err = _ai_request_params(body)
            if img_err:
                self._json({'ok': False, 'error': img_err, 'kind': 'bad_request',
                            'hint': '图片过大时请截取题目区域后再试', 'retryable': False})
                return
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            self.end_headers()

            def _emit(piece: str):
                self.wfile.write(
                    ('data: ' + json.dumps({'delta': piece}, ensure_ascii=False) + '\n\n')
                    .encode('utf-8'))
                self.wfile.flush()

            try:
                res = aihelper.explain_question_stream(cfg_ai, emit=_emit, **kwargs)
            except Exception as e:                    # noqa: BLE001
                res = {'ok': False, 'error': f'解析异常：{e}', 'kind': 'server',
                       'hint': '服务端异常，可稍后重试', 'retryable': True}
            try:
                self.wfile.write(
                    ('data: ' + json.dumps({'done': True, **res}, ensure_ascii=False) + '\n\n')
                    .encode('utf-8'))
                self.wfile.flush()
            except Exception:                        # noqa: BLE001
                pass
            return

        if path == '/api/update/download':
            ver = str(body.get('version') or '').strip()
            force_dl = bool(body.get('force'))
            mirror = str(body.get('mirror') or '').strip()
            self._json(updater.start_download(ver, force=force_dl, mirror=mirror))
            return

        if path == '/api/update/cancel':
            self._json(updater.cancel_download())
            return

        if path == '/api/update/reset':
            delete_file = bool(body.get('deleteFile', True))
            self._json(updater.reset_download(delete_file=delete_file))
            return

        if path == '/api/update/open':
            self._json(updater.open_downloaded())
            return

        if path == '/api/autosign/backfill':
            # 战报打开前调用：把今天已签但漏记事件的活动补进战报
            try:
                with YKT.lock:
                    rows = [dict(r) for r in (YKT.lessons or [])]
                seen = {str(r.get('lessonId') or '') for r in rows}
                try:
                    hist = YKT.ykt.store.load_checked()
                except Exception:                    # noqa: BLE001
                    hist = {}
                prefix = time.strftime('%m-%d')
                names = {}
                try:
                    names = YKT.ykt.lesson_names()
                except Exception:                    # noqa: BLE001
                    names = {}
                for lid, when in (hist or {}).items():
                    lid = str(lid or '')
                    when = str(when or '')
                    if not lid or lid in seen or not when.startswith(prefix):
                        continue
                    nm = str(names.get(lid) or '')
                    if not nm:
                        continue      # 没有课程名就不补，别把一串 id 写进战报
                    rows.append({'lessonId': lid, 'checkedAt': when, 'name': nm})
                added = AUTOSIGN.backfill_ykt_today(rows)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': str(e)[:160]})
                return
            self._json({'ok': True, 'added': added,
                        'state': AUTOSIGN.status_payload()})
            return

        if path == '/api/autosign/trigger':
            platform = str(body.get('platform') or 'all')
            res = AUTOSIGN.trigger_now(platform=platform)
            self._json({**res, 'state': AUTOSIGN.status_payload()})
            return

        if path == '/api/autosign/test_webhook':
            url = str(body.get('url') or '')
            ok, msg = AUTOSIGN.test_webhook(url=url)
            self._json({'ok': ok, 'detail': msg})
            return

        if path == '/api/autosign/test_notify':
            mode = str(body.get('mode') or 'all')
            ev = AUTOSIGN.emit_test_notice(mode=mode)
            self._json({'ok': True, 'event': ev, 'state': AUTOSIGN.status_payload()})
            return

        if path == '/api/autosign/clear':
            AUTOSIGN.clear_events()
            self._json({'ok': True, 'state': AUTOSIGN.status_payload()})
            return

        if path == '/api/autosign/report/save':
            raw = str(body.get('image') or '').strip()
            if ',' in raw and raw.startswith('data:image/'):
                raw = raw.split(',', 1)[1]
            try:
                blob = base64.b64decode(raw)
            except Exception:                          # noqa: BLE001
                self._json({'ok': False, 'error': '图片数据无效'})
                return
            if len(blob) < 500 or len(blob) > 10 * 1024 * 1024:
                self._json({'ok': False, 'error': '图片大小异常'})
                return
            fname = f'HFUTone-report-{time.strftime("%Y%m%d-%H%M%S")}.png'
            is_android = (updater.current_platform() == 'android')
            if is_android:
                # 安卓 10+ 禁止直接写公共 Pictures 目录：先落到私有 config/reports，
                # 再返回 hfutone://save-image 让 MainActivity 通过 MediaStore 写入系统相册。
                rep_dir = yktcore.CONFIG_DIR / 'reports'
                try:
                    rep_dir.mkdir(parents=True, exist_ok=True)
                    p = rep_dir / fname
                    p.write_bytes(blob)
                except OSError as exc:
                    self._json({'ok': False, 'error': f'保存失败：{exc}'})
                    return
                self._json({'ok': True, 'path': str(p), 'name': fname,
                            'platform': 'android',
                            'scheme': f'hfutone://save-image?file={fname}'})
                return
            cands = [Path.home() / 'Desktop', Path.home() / 'Downloads',
                     yktcore.CONFIG_DIR / 'reports']
            saved_path = None
            for d in cands:
                try:
                    d.mkdir(parents=True, exist_ok=True)
                    p = d / fname
                    p.write_bytes(blob)
                    saved_path = p
                    break
                except OSError:
                    continue
            if not saved_path:
                self._json({'ok': False, 'error': '没有可写目录保存图片'})
                return
            if sys.platform == 'win32':
                try:
                    subprocess.Popen(['explorer', '/select,', str(saved_path)])
                except Exception:                      # noqa: BLE001
                    pass
            self._json({'ok': True, 'path': str(saved_path), 'name': fname,
                        'platform': 'windows'})
            return

        if path == '/api/live/ppt/stop':
            PPT_RELAY.stop()
            STREAM_HUB.stop_all()
            with STATE.lock:
                STATE.auto.update(phase='stopped', message='已停止拉取画面')
            self._json({'ok': True, 'ppt': PPT_RELAY.snapshot(), 'hub': STREAM_HUB.snapshot()})
            return

        if path == '/api/live/stop':
            ch = str(body.get('channel') or '').strip()
            if ch:
                STREAM_HUB.stop_channel(ch)
            else:
                STREAM_HUB.stop_all()
                PPT_RELAY.stop()
            self._json({'ok': True, 'hub': STREAM_HUB.snapshot(), 'ppt': PPT_RELAY.snapshot()})
            return

        if path == '/api/live/qr_frame':
            img_b64 = str(body.get('image') or '').strip()
            plat = str(body.get('platform') or 'auto').strip().lower()
            if ',' in img_b64 and img_b64.startswith('data:'):
                img_b64 = img_b64.split(',', 1)[1]
            if not img_b64 or len(img_b64) > 6 * 1024 * 1024:
                self._json({'ok': False, 'urls': [], 'note': '截帧数据为空或过大'}, 400)
                return
            try:
                raw = base64.b64decode(img_b64)
            except Exception:                                        # noqa: BLE001
                self._json({'ok': False, 'urls': [], 'note': '截帧 base64 格式无效'}, 400)
                return
            if plat in ('cx', 'ykt'):
                hosts = yktqr.CX_HOSTS if plat == 'cx' else yktqr.YKT_HOSTS
                label = '学习通' if plat == 'cx' else '雨课堂'
                self._json(yktqr.decode_frame(raw, hosts=hosts, label=label))
                return
            if not yktqr.decoder_available():
                self._json({'ok': False, 'platform': '', 'urls': [],
                            'note': '当前设备没有可用的二维码解码器'})
                return
            codes = yktqr.decode_bytes(raw)
            ykt_urls = yktqr.pick_ykt(codes)
            if ykt_urls:
                self._json({'ok': True, 'platform': 'ykt', 'url': ykt_urls[0],
                            'urls': ykt_urls, 'note': ''})
                return
            cx_urls = yktqr.pick_cx(codes)
            if cx_urls:
                try:
                    data, err = CX.signer.parse_qr(cx_urls[0])
                except Exception as exc:                             # noqa: BLE001
                    self._json({'ok': False, 'platform': 'cx', 'url': cx_urls[0],
                                'urls': cx_urls, 'error': friendly_error(exc),
                                'note': friendly_error(exc)})
                    return
                self._json({'ok': not err, 'platform': 'cx', 'url': cx_urls[0],
                            'urls': cx_urls, 'data': data, 'error': err,
                            'note': err or ''})
                return
            if codes:
                self._json({'ok': False, 'platform': '', 'urls': [], 'codes': codes[:3],
                            'note': '画面里识别到二维码，但不是学习通或雨课堂签到码'})
                return
            self._json({'ok': False, 'platform': '', 'urls': [],
                        'note': '当前画面暂未检测到学习通或雨课堂签到二维码'})
            return

        if path == '/api/live/ppt/start':
            cfg = read_settings()
            url = str(body.get('url') or '')
            lid = str(body.get('id') or '')
            title = str(body.get('title') or '')
            mode = str(body.get('mode') or '').strip().lower()
            resolved_streams: list[dict] = []
            if not url or mode == 'native':
                if not _is_campus_live_reachable(force=True):
                    self._json({
                        'ok': False,
                        'error': '连不上校内直播服务（172.31.241.28）。请连接校园网 WiFi 或 EasyConnect VPN 后重试。',
                        'ppt': PPT_RELAY.snapshot(), 'hub': STREAM_HUB.snapshot(),
                    })
                    return
                try:
                    api = STATE.ensure_api()
                    if not lid:
                        lives = _fresh_live_courses(api, course_name=title, max_age=60.0)
                        if not lives:
                            self._json({'ok': False, 'error': '现在没有正在直播的课程',
                                        'ppt': PPT_RELAY.snapshot(), 'hub': STREAM_HUB.snapshot()})
                            return
                        picked_live = _pick_best_live_course(lives, course_name=title)
                        lid = str((picked_live or lives[0]).get('id') or '')
                        title = title or str((picked_live or lives[0]).get('name') or '')
                    streams = get_streams(api, lid)
                    resolved_streams = _serialize_live_streams(streams)
                    ppt = ppt_stream(streams)
                    if not ppt and not resolved_streams:
                        self._json({'ok': False, 'error': '这堂课没有可用直播流',
                                    'ppt': PPT_RELAY.snapshot(), 'hub': STREAM_HUB.snapshot()})
                        return
                    if not url and ppt:
                        url = ppt.get('rtmp') or ppt.get('hls') or ''
                except Exception as e:                    # noqa: BLE001
                    self._json({'ok': False, 'error': friendly_error(e),
                                'ppt': PPT_RELAY.snapshot(), 'hub': STREAM_HUB.snapshot()})
                    return
            if mode == 'native':
                with STATE.lock:
                    STATE.auto.update(phase='playing', lessonId=lid, title=title,
                                      streams=resolved_streams, message='', at=time.time())
                self._json({'ok': True, 'mode': 'native', 'lessonId': lid, 'title': title,
                            'streams': resolved_streams, 'hub': STREAM_HUB.snapshot(),
                            'ppt': PPT_RELAY.snapshot()})
                return
            res = PPT_RELAY.start(url, title=title, manual=True,
                                  fps=cfg['ppt']['fps'], quality=cfg['ppt']['quality'])
            if res.get('ok'):
                with STATE.lock:
                    STATE.auto.update(phase='playing', lessonId=lid, title=title,
                                      streams=resolved_streams or list(STATE.auto.get('streams') or []),
                                      message='', at=time.time())
            self._json({**res, 'streams': resolved_streams, 'hub': STREAM_HUB.snapshot(),
                        'ppt': PPT_RELAY.snapshot()})
            return

        if path == '/api/client_log':
            try:
                append_client_log(body)
                self._json({'ok': True})
            except OSError:
                self._json({'ok': False}, 500)
            return

        if path == '/api/diagnose':
            net = check_intranet()
            with STATE.lock:
                STATE.net = net
            self._json({
                'ok': True, 'net': net,
                'hint': ('校内服务可达，正常使用。' if net.get('api')
                         else '校内服务不可达：请连接校园网 WiFi，或启动 EasyConnect VPN 后重试。'),
            })
            return

        if path == '/api/refresh':
            # 只是重新拉一次列表：复用现有 token，避免频繁 CAS 登录被限流。
            # 真的过期时 _api() 会自动 force 重登一次。
            STATE.load(force=False)
            self._json(state_payload())
            return

        if path == '/api/relogin':
            STATE.load(force=True)
            self._json(state_payload())
            return

        if path == '/api/login':
            if getattr(JW, 'school', 'hfut') != 'hfut':
                self._json({'ok': False, 'error': '当前学校模式不启用合工大教室直播'})
                return
            u = (body.get('username') or '').strip()
            p = body.get('password') or ''
            if not u or not p:
                self._json({'ok': False, 'error': '学号和密码都要填。'})
                return
            try:
                api = HfutLive(u, p, use_cache=False)
                api.login(force=True)                # 只登这一次
                where = write_creds(u, p)
                with STATE.lock:
                    STATE.api = api
                    STATE.username = u
                    STATE.no_account = False
                    STATE.loaded = False
                    STATE.error = ''
                    STATE.status = '正在获取最新课表…'
                courses = api.list_lives()           # 复用刚登录的会话
                with STATE.lock:
                    STATE.courses = courses
                    STATE.courses_at = time.time()
                    STATE.no_account = False
                    STATE.loaded = True
                    STATE.status = f'就绪 · {len(courses)} 场直播'
                self._json({'ok': True, 'saved': where})
            except Exception as e:                   # noqa: BLE001
                with STATE.lock:
                    STATE.error = str(e)
                    STATE.status = '加载失败'
                self._json({'ok': False, 'error': str(e)})
            return

        if path == '/api/streams':
            if getattr(JW, 'school', 'hfut') != 'hfut':
                self._json({'ok': False, 'error': '当前学校模式不启用合工大教室直播', 'streams': []})
                return
            try:
                api = STATE.ensure_api()
                streams = get_streams(api, body.get('id') or '')
                self._json({'ok': True, 'streams': streams})
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': str(e), 'streams': []})
            return

        if path == '/api/play':
            if getattr(JW, 'school', 'hfut') != 'hfut':
                self._json({'ok': False, 'message': '当前学校模式不启用合工大教室直播'})
                return
            # 已知校内不可达时秒回，不让用户干等超时
            with STATE.lock:
                net = dict(STATE.net)
            if net.get('api') is False:
                self._json({
                    'ok': False,
                    'message': '校内服务不可达：连上校园网 WiFi 或 EasyConnect VPN 后再播放',
                })
                return
            try:
                api = STATE.ensure_api()
                lid = str(body.get('id') or '')
                title = str(body.get('name') or '')
                streams = get_streams(api, lid)
                if not streams:
                    self._json({'ok': False, 'message': '当前教室内无直播信号'})
                    return
                cfg = read_settings()

                # PPT 先嵌进侧栏；勾了 streams.ppt 的话，open_players 会再开一个
                # 独立窗口，三路就和最初版本一致了
                ppt = ppt_stream(streams)
                ppt_ok, ppt_msg = False, ''
                if ppt:
                    if HfutLive.stream_alive(ppt.get('hls') or '') is False:
                        ppt_msg = 'PPT 流尚未开播'
                    else:
                        res = PPT_RELAY.start(ppt.get('rtmp') or ppt.get('hls') or '',
                                              title=title, fps=cfg['ppt']['fps'],
                                              quality=cfg['ppt']['quality'], manual=True)
                        ppt_ok = bool(res.get('ok'))
                        ppt_msg = '' if ppt_ok else str(res.get('error') or '')
                        if ppt_ok:
                            with STATE.lock:
                                STATE.auto.update(phase='playing', lessonId=lid,
                                                  title=title, message='', at=time.time())

                want_players = bool(cfg['streams'].get('teacher')
                                    or cfg['streams'].get('student')
                                    or cfg['streams'].get('ppt'))
                if want_players and not HfutLive.find_player():
                    self._json({
                        'ok': ppt_ok,
                        'message': ('PPT 已嵌进侧栏；' if ppt_ok else '')
                                   + '没有找到播放器（装 mpv / VLC / PotPlayer 任一即可）',
                        'ppt': ppt_ok,
                    })
                    return

                opened, note, not_yet, names = (open_players(api, streams, cfg)
                                               if want_players else (0, '', [], []))
                if names:
                    with STATE.lock:
                        STATE.auto.update(lessonId=lid, title=title,
                                          playerNames=names)
                bits = []
                if ppt_ok:
                    bits.append('PPT 已嵌入侧栏'
                                + ('（另开了独立窗口）' if cfg['streams'].get('ppt') else ''))
                elif ppt_msg:
                    bits.append(f'PPT：{ppt_msg}')
                if opened:
                    bits.append(f'{opened} 路播放器已启动')
                if not_yet:
                    bits.append(f'{len(not_yet)} 路未开播（{"、".join(not_yet)}）')
                if not bits:
                    bits.append('设置里没有勾选任何附加流')
                self._json({'ok': ppt_ok or opened > 0, 'message': '；'.join(bits),
                            'ppt': ppt_ok, 'players': opened})
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'message': friendly_error(e)})
            return

        if path == '/api/close_players':
            import os as _os
            import signal as _signal
            with STATE.lock:
                pids, STATE.player_pids = STATE.player_pids, []
            killed = 0
            for pid in pids:
                try:
                    _os.kill(pid, _signal.SIGTERM)
                    killed += 1
                except OSError:
                    pass
            self._json({'ok': True, 'killed': killed,
                        'message': f'已关闭 {killed} 个播放器' if killed else '没有正在运行的播放器'})
            return

        self._json({'error': 'unknown endpoint'}, 404)


def _install_crash_hooks() -> None:
    """未捕获异常落进日志。

    安卓上进程被系统杀掉什么都留不下，桌面窗口版又没有控制台；没有这段，一次
    崩溃在日志里就是零记录（CrashHandler 只管 Java 那一半）。
    """
    if getattr(_install_crash_hooks, 'done', False):
        return
    _install_crash_hooks.done = True

    def _write(tag: str, exc_type, exc, tb) -> None:
        try:
            text = ''.join(traceback.format_exception(exc_type, exc, tb)).rstrip()
            yktcore.log('[崩溃] %s\n%s' % (tag, text))
        except Exception:                            # noqa: BLE001
            pass

    def _hook(exc_type, exc, tb):
        _write('未捕获异常（主线程）pid=%d' % os.getpid(), exc_type, exc, tb)

    def _thread_hook(args):
        name = getattr(getattr(args, 'thread', None), 'name', '?')
        _write('未捕获异常（线程 %s）pid=%d' % (name, os.getpid()),
               args.exc_type, args.exc_value, args.exc_traceback)

    try:
        sys.excepthook = _hook
    except Exception:                                # noqa: BLE001
        pass
    try:
        threading.excepthook = _thread_hook
    except Exception:                                # noqa: BLE001
        pass


def startup_housekeeping() -> None:
    """真正进入服务进程时跑一次：装崩溃钩子 + 清过期日志。

    这段以前挂在模块加载处，于是 `import server` 也会删日志 —— 测试里那几次
    import 把 .config/logs 下 7 天前的真实文件清掉了。钩子自身没有副作用，
    留在模块级；清理由三个入口各自调：桌面 main()、app_qt.pyw、安卓 boot()。
    """
    if getattr(startup_housekeeping, 'done', False):
        return
    startup_housekeeping.done = True
    _install_crash_hooks()
    try:
        yktcore.prune_logs()
    except Exception:                                # noqa: BLE001
        pass


class LocalServer(ThreadingHTTPServer):
    """本地服务：端口必须独占。

    Windows 的 SO_REUSEADDR 允许两个进程同时监听同一个端口（上一个没退干净时），
    于是新窗口的请求会被旧进程接走，页面拿到旧版的 css/js，
    表现就是"改了样式却没变化"。这里改成独占绑定，端口被占就换下一个。
    """

    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True


def pick_port(preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
    raise SystemExit('没有可用端口')


def main():
    startup_housekeeping()
    port = int(os.environ.get('HFUT_PORT') or 0) or pick_port(DEFAULT_PORT)
    srv = LocalServer(('127.0.0.1', port), Handler)
    YKT.start_monitor()
    CX_IM.start()
    AUTOSIGN.start()
    start_autopilot()
    srv.daemon_threads = True
    url = f'http://127.0.0.1:{port}/'
    print(json.dumps({'port': port, 'url': url}), flush=True)

    # 预热：后台先把课表拉下来，页面一打开就有内容
    threading.Thread(target=STATE.load, daemon=True).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STREAM_HUB.stop_all()
        PPT_RELAY.stop()
        srv.server_close()


_install_crash_hooks()


if __name__ == '__main__':
    main()
