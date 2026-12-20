"""HFUTone 本地服务 —— 给网页 UI 提供数据与动作。

纯标准库：http.server + 已逆向复刻的 hfutlive.HfutLive。
凭据沿用原程序的注册表位置 HKCU\\Software\\HFUTLiveTool（明文，与原版一致）。
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import sys
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import time
import traceback
import urllib.parse
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# 桌面版：把同级 src/ 加进导入路径。Android(Chaquopy) 里模块已由 apk 自带，
# 而且这里的 __file__ 是虚拟 assets 路径 —— resolve() 在那种路径上会抛
# FileNotFoundError，所以既不 resolve，也先确认目录真实存在。
_src_dir = Path(__file__).parent.parent / 'src'
try:
    if _src_dir.is_dir():
        sys.path.insert(0, str(_src_dir))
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
import yktapplogin                                                  # noqa: E402
import yktpool                                                      # noqa: E402
import yktqr                                                        # noqa: E402
import autosign                                                     # noqa: E402
import updater                                                      # noqa: E402
import cloud                                                        # noqa: E402
import yktpool                                                      # noqa: E402
import diag                                                         # noqa: E402
import webvpn                                                       # noqa: E402
import jwapi                                                        # noqa: E402
import ycard                                                        # noqa: E402
import jwnews                                                       # noqa: E402
import jwschedule                                                   # noqa: E402
import qrencode                                                     # noqa: E402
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



# 这些返回码的意思是"这一帧的码不对/过期"，换一帧重来才有意义；
# 其它失败（课堂结束、权限不足）再抓十帧也一样，别浪费窗口时间。
_QR_RETRY_CODES = (50033, 40001, 50070)


def _best_qr(urls) -> str:
    """同一帧里可能贴着好几张码（公告、课件链接），挑最像签到码的那张。

    动态码的 URL 里带 signin / sign / scan / checkin 这类路径段；都不带时取
    最短的一条——误检的课程/公告链接通常更长，签到短链更短。
    """
    items = [str(u or '').strip() for u in (urls or []) if str(u or '').strip()]
    if not items:
        return ''
    for u in items:
        low = u.lower()
        if any(k in low for k in ('signin', 'sign-in', 'checkin', 'check-in', 'scan')):
            return u
    return min(items, key=len)


def auto_scan_sign(lid: str, classroom_id: str = '', name: str = '',
                   signin_status: int | bool = 0,
                   rounds: int = 3, tries: int = 2) -> tuple[dict, str]:
    """动态码课堂：从画面连取几帧码，逐帧提交，过期码自动换帧。

    1.3.7 之后二维码刷新明显变快（拆包看到码有 mini/large 两档尺寸 + 老师端
    可按学生请求放大），一帧抓晚了就是 50033。所以"取一帧 → 交了失败 →
    再取下一帧"这个循环必须在服务端做，不能指望一次成功。

    返回 (签到结果, 提示)。结果是 signin_full 的字典，可能为 None（一帧都没取到）。
    """
    res = None
    note = ''
    for _ in range(max(1, rounds)):
        grab = qr_from_relay(tries=tries)
        if not grab.get('ok'):
            note = grab.get('note') or '画面里没找到二维码'
            break
        qr = _best_qr(grab.get('urls'))
        if not qr:
            note = '画面里有码，但不是雨课堂的'
            continue
        r = YKT.ykt.signin_full(lid, classroom_id, name, allow_wait=False,
                                signin_status=signin_status,
                                sign_mode='scan', qr_url=qr)
        r['autoQr'] = True
        r['qrUsed'] = qr              # 给「室友帮签」复用同一张码
        res = r
        if r.get('status') in ('checked', 'already', 'joined', 'need_location'):
            return res, ''
        if r.get('code') not in _QR_RETRY_CODES:
            return res, ''
        yktcore.log(f'[取码] 这一帧的码已失效(code={r.get("code")})，换帧重试')
    return res, note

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
        'school': 'ahu',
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
            if img_url.startswith(('http://', 'https://')):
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
class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.api: HfutLive | None = None
        self.courses: list[dict] = []
        self.courses_at: float = 0.0
        self.loaded = False
        self.loading = False
        self.no_account = False
        self.error = ''
        self.status = '正在初始化…'
        self.username = ''
        self._done = threading.Event()
        self._done.set()
        self.offline = False
        self.cached_at = ''
        self.net = {}
        self.stream_cache: dict[str, tuple[float, list]] = {}
        self.player_pids: list[int] = []          # 我们拉起的播放器，供一键关闭
        self.stream_ttl = 45          # 流地址短时间内不变，缓存 45 秒
        self.auto = {'phase': 'waiting', 'lessonId': '', 'title': '',
                     'message': '等待课程开播', 'players': 0,
                     'playerNames': [], 'at': 0}

    def ensure_api(self, fresh: bool = False) -> HfutLive:
        if getattr(JW, 'school', 'hfut') != 'hfut':
            raise HfutLiveError('当前学校模式不启用合工大教室直播')
        if fresh:
            self.api = None
        if self.api is None:
            u, p = read_active_jw_creds()
            self.username = u
            if not u or not p:
                raise HfutLiveError(
                    '还没有保存统一认证学号和密码，请先在「安大教务」登录（桌面端也可点右上角「账号」）。')
            self.api = HfutLive(u, p)
        return self.api

    def load(self, force: bool = False) -> None:
        with self.lock:
            if self.loading:
                pending = self._done
            else:
                pending = None
                self.loading = True
                self._done = threading.Event()
                self.error = ''
                self.status = '正在获取最新课表…'
        if pending is not None:
            pending.wait(timeout=30)          # 已经有一轮在跑，等它结束再返回
            return

        # 统一用外层 try/finally 兜底：无论哪个分支提前返回或抛异常，
        # self.loading / self._done 都绝不能泄漏，否则后续 load() 永久卡死。
        try:
            # 非合工大模式（安徽大学 / 免教务）不具备工大教室直播能力：
            # 直接返回空列表，不探工大内网、不读残留 creds.json/courses-cache.json。
            sc = getattr(JW, 'school', 'hfut')
            if sc != 'hfut':
                with self.lock:
                    self.username = ''
                    self.courses = []
                    self.no_account = True
                    self.loaded = True
                    self.offline = False
                    self.error = ''
                    self.status = (
                        '安徽大学模式 · 可使用教务 / 校园卡 / 在线课堂'
                        if sc == 'ahu'
                        else '免教务模式 · 可直接使用雨课堂 / 学习通'
                    )
                return
            # 未登录合工大账号（外校同学或暂不用工大直播）时，若有本地缓存可离线读，
            # 否则直接进入「免工大账号模式」，不花 4 秒探校内网、不报错也不轮询 30 次。
            u, p = read_creds()
            cached_early = _read_courses_cache() if (not u or not p) else None
            if (not u or not p) and not cached_early:
                with self.lock:
                    self.username = u or ''
                    self.courses = []
                    self.no_account = True
                    self.loaded = True
                    self.offline = False
                    self.error = ''
                    self.status = '免登录模式 · 可直接使用雨课堂 / 学习通'
                return

            # 先花 ~4 秒探测校内可达性。校外宽带下 CAS 能过、内网必超时，
            # 直接走离线缓存，省掉 30 秒的登录等待。
            net = check_intranet()
            with self.lock:
                self.net = net
            if not net.get('api'):
                cached = _read_courses_cache()
                if cached:
                    try:
                        with self.lock:
                            self.courses = cached['courses']
                            _ts = str(cached.get('ts') or '未知时间')
                            self.cached_at = _ts
                            self.no_account = not bool(u and p)
                            self.offline = True
                            self.loaded = True
                            self.error = ''
                            self.status = f'离线数据 · {_ts} 缓存'
                        return
                    except Exception as exc:                 # noqa: BLE001
                        yktcore.log(f'[直播] 离线缓存不可用，改走在线加载：{exc}')
                        try:
                            COURSES_CACHE.unlink()           # 删掉坏缓存，别下次再踩
                        except OSError:
                            pass
                if not u or not p:
                    with self.lock:
                        self.username = u or ''
                        self.courses = []
                        self.no_account = True
                        self.loaded = True
                        self.offline = False
                        self.error = ''
                        self.status = '免登录模式 · 可直接使用雨课堂 / 学习通'
                    return

            try:
                api = self.ensure_api(fresh=force)
                if force:
                    api.login(force=True)
                else:
                    api.login()
                courses = api.list_lives()
                with self.lock:
                    self.courses = courses
                    self.courses_at = time.time()
                    self.loaded = True
                    self.no_account = False
                    self.offline = False
                    self.status = f'就绪 · {len(courses)} 场直播'
                try:
                    COURSES_CACHE.write_text(json.dumps({
                        'ts': time.strftime('%m-%d %H:%M'), 'courses': courses,
                    }, ensure_ascii=False), 'utf-8')
                except OSError:
                    pass
            except Exception as e:                       # noqa: BLE001
                net = check_intranet()
                cached = _read_courses_cache()
                with self.lock:
                    self.net = net
                    self.no_account = not bool(u and p)
                    self.loaded = True
                    self.error = friendly_error(e)
                    if cached and not self.courses:
                        self.courses = cached['courses']
                        _ts2 = str(cached.get('ts') or '未知时间')
                        self.cached_at = _ts2
                        self.offline = True
                        self.status = f'离线数据 · {_ts2} 缓存'
                    else:
                        self.status = '加载失败'
        finally:
            with self.lock:
                self.loading = False
                self._done.set()


def get_streams(api, live_id: str) -> list:
    """带缓存的取流：点播放时省掉一次网络往返（约 200–500ms）。"""
    now = time.time()
    with STATE.lock:
        hit = STATE.stream_cache.get(live_id)
        if hit and now - hit[0] < STATE.stream_ttl:
            return hit[1]
    streams = api.streams(live_id)
    with STATE.lock:
        STATE.stream_cache[live_id] = (now, streams)
        if len(STATE.stream_cache) > 200:
            oldest = min(STATE.stream_cache.items(), key=lambda kv: kv[1][0])[0]
            STATE.stream_cache.pop(oldest, None)
    return streams


def _read_courses_cache() -> dict | None:
    try:
        blob = json.loads(COURSES_CACHE.read_text('utf-8'))
        if isinstance(blob, dict) and isinstance(blob.get('courses'), list) and blob['courses']:
            return blob
    except (OSError, ValueError, TypeError):
        pass
    return None


def append_client_log(body: dict) -> None:
    """只接收白名单诊断字段；不记录表单正文、凭据或完整请求头。"""
    entry = {
        'at': str(body.get('at') or time.strftime('%Y-%m-%dT%H:%M:%S'))[:40],
        'version': str(body.get('version') or '')[:40],
        'kind': str(body.get('kind') or 'error')[:30],
        'message': str(body.get('message') or '')[:1000],
        'stack': str(body.get('stack') or '')[:4000],
        'source': str(body.get('source') or '')[:500],
        'line': body.get('line') if isinstance(body.get('line'), int) else 0,
        'href': str(body.get('href') or '')[:500],
    }
    line = json.dumps(entry, ensure_ascii=False) + '\n'
    with CLIENT_LOG_LOCK:
        CLIENT_LOG.parent.mkdir(parents=True, exist_ok=True)
        # 单文件最多约 512 KB，异常刷屏也不会无限占盘。
        if CLIENT_LOG.exists() and CLIENT_LOG.stat().st_size > 512 * 1024:
            CLIENT_LOG.write_text('', encoding='utf-8')
        with CLIENT_LOG.open('a', encoding='utf-8') as f:
            f.write(line)


STATE = State()


# --------------------------------------------------------------- 雨课堂会话
class YktState:
    """雨课堂那一栏的会话状态。

    cookie 落在 yktcore.Store（DPAPI 加密），这里只放内存态：课程列表、
    二维码 token、忙碌标记。协议细节全在 src/yktapi.py。
    """

    def __init__(self):
        self.lock = threading.RLock()
        # 主账号始终保持为用户本人（.config/config.json），绝不因多账号操作切走；
        # self.pool 仅作为「帮签副账号池」（室友池）独立存放。
        self._primary = yktapi.Ykt()
        self.pool = yktpool.YktPool()
        self.lessons: list[dict] = []
        self.loaded = False
        self.loading = False
        self.no_account = False
        self.error = ''
        self.busy = False

    @property
    def ykt(self):
        """始终返回主账号（自己）的 Ykt 实例。"""
        return self._primary

    def primary_summary(self) -> dict:
        logged = self.logged_in
        u = dict(self._primary.user) if (logged and self._primary.user) else {}
        uid = str(u.get('userId') or '').strip() if logged else ''
        if logged and not uid:
            try:
                uid = str(yktapi.user_id_from_cookie(self._primary.cookie) or '').strip()
            except Exception:                        # noqa: BLE001
                uid = ''
        return {
            'name': (str(u.get('name') or '').strip() or '主账号') if logged else '未登录',
            'userId': uid,
            'hasApp': bool(logged and self._primary.store.get_app_cookie()),
            'hasWeb': bool(logged and self._primary.store.get_cookie()),
            'loggedIn': logged,
        }

    @property
    def logged_in(self) -> bool:
        return bool(self.ykt.cookie)

    def refresh(self, force: bool = False) -> None:
        """拉一次进行中的课堂。cookie 失效就把状态标成过期。"""
        with self.lock:
            if self.loading:
                return
            self.loading = True
            self.error = ''
        try:
            if not self.logged_in:
                with self.lock:
                    self.lessons = []
                    self.loaded = True
                    self.status_text = '未登录'
                return
            self.ykt.ensure_user()
            rows = self.ykt.on_lesson()
            with self.lock:
                self.lessons = rows
                self.loaded = True
                self.last_refresh_at = time.time()
                self.status_text = f'就绪 · {len(rows)} 节在播'
        except yktapi.AuthExpired as e:
            self.ykt.clear_cookie()              # 凭据死透了，清掉，让用户重扫
            with self.lock:
                self.lessons = []
                self.loaded = True
                self.error = str(e)
                self.status_text = '登录已过期'
        except Exception as e:                   # noqa: BLE001
            with self.lock:
                self.error = str(e)
                self.status_text = '加载失败'
                self.loaded = True
        finally:
            with self.lock:
                self.loading = False

    def start_monitor(self, interval: float = 25.0) -> None:
        """后台盯盘：定时拉一次"进行中的课堂"，让前端那 15 秒一次的 pull
        能拿到最新状态（红点、未签到提示都靠它）。

        签到只有开课那几分钟有效，界面停在直播那栏也该被叫起来。
        """
        if getattr(self, '_monitor_on', False):
            return
        self._monitor_on = True

        def loop():
            while True:
                time.sleep(interval)
                try:
                    if not self.logged_in or self.busy:
                        continue
                    if not _POWER_STATE.get('online', True):
                        continue
                    if 'AUTOSIGN' in globals() and AUTOSIGN.is_sleeping():
                        continue
                    # 后台态完全交给具备教务课表感知的 AUTOSIGN._poll_loop 统一调度：
                    # 既砍掉全天每 50s 的无差别射频唤醒，又彻底消除与 AUTOSIGN 抢 YKT.busy 导致跳过签到的隐患。
                    if not _POWER_STATE.get('foreground', True):
                        continue
                    if time.time() - float(getattr(self, 'last_refresh_at', 0.0) or 0.0) < 12.0:
                        continue
                    self.refresh()
                except Exception:            # noqa: BLE001  后台线程不能因为一次失败就死
                    pass

        threading.Thread(target=loop, name='ykt-monitor', daemon=True).start()

    def payload(self) -> dict:
        with self.lock:
            return {
                'loggedIn': self.logged_in,
                'status': getattr(self, 'status_text', '未登录'),
                'error': self.error,
                'loaded': self.loaded,
                'busy': self.busy,
                'lessons': self.lessons,
                'user': dict(self.ykt.user) if self.ykt.user else {},
                'identity': 'app' if self.ykt.app_identity else 'web',
            }

    def primary_summary(self) -> dict:
        """主账号摘要。帮签池按它的 userId 过滤重复条目、按 hasApp 判登录态。"""
        logged = self.logged_in
        u = dict(self.ykt.user) if (logged and self.ykt.user) else {}
        uid = str(u.get('userId') or '').strip() if logged else ''
        if logged and not uid:
            try:
                uid = str(yktapi.user_id_from_cookie(self.ykt.cookie) or '').strip()
            except Exception:                        # noqa: BLE001
                uid = ''
        return {
            'name': (str(u.get('name') or '').strip() or '主账号') if logged else '未登录',
            'userId': uid,
            'hasApp': bool(logged and self.ykt.store.get_app_cookie()),
            'hasWeb': bool(logged and self.ykt.store.get_cookie()),
            'loggedIn': logged,
        }


YKT = YktState()



# 身份恢复必须放在模块导入这一层：打包入口是 app_qt.pyw，Qt 自己起服务，
# 根本不走 main()。放 main() 里等于永不执行，App 登录重启后就白做（identity
# 退回 web，界面上看着"什么也没变"）。
try:
    yktcore.restore_identity(YKT.ykt.store)
    if yktcore.APP_IDENTITY:
        yktcore.set_app_uid(str((YKT.ykt.user or {}).get('userId') or ''))
except Exception:                                    # noqa: BLE001
    pass


class AppLoginState:
    """雨课堂 App 登录的临时状态（方案 A）。

    支持三种登录方式（kind）：1=手机号+密码  2=邮箱+密码  3=手机号+短信验证码。
    短信那条是两步，每步都要一次人机验证：
        1) stage='send'   —— 发码，POST /api/v3/user/code/send
        2) stage='login'  —— 核码 + 登录，POST /code/verify 再 POST /login/app
    `stage` 就是告诉 callback 这次滑完的人机验证该拿去哪一步用。

    账号密码/验证码只在内存里放几分钟，用完立刻清掉，不落盘。
    """

    def __init__(self):
        self.lock = threading.RLock()
        self.account = ''
        self.password = ''
        self.kind = 1
        self.stage = ''              # ''/send/login —— 这次人机验证给哪一步用
        self.state = 'idle'          # idle/waiting/sent/verifying/ok/fail
        self.message = ''
        self.user = {}
        self.verify = {}             # verify_identity() 的结果
        self.target_account_id = ''  # 非空 = 给指定帮签副账号重登
        self.create_helper = False   # True = 登录成功后新建帮签副账号，不碰主账号
        self.target_remark = ''      # 新增帮签副账号的备注名
        self.at = 0.0
        # 帮签副账号登录：target_account_id 非空 = 给指定室友槽位重登；
        # create_helper=True = 登录成功后新建一个室友槽位，全程不碰主账号。
        self.target_account_id = ''
        self.create_helper = False
        self.target_remark = ''

    def begin(self, account: str, password: str, kind: int = 1,
              stage: str = 'login', target_account_id: str = '',
              create_helper: bool = False, target_remark: str = '') -> None:
        with self.lock:
            self.account = account
            self.password = password
            self.kind = kind
            self.stage = stage
            self.state = 'waiting'
            self.message = '等待人机验证'
            self.user = {}
            self.verify = {}
            self.target_account_id = str(target_account_id or '').strip()
            self.create_helper = bool(create_helper)
            self.target_remark = str(target_remark or '').strip()[:24]
            self.at = time.time()
            self.target_account_id = str(target_account_id or '')
            self.create_helper = bool(create_helper)
            self.target_remark = str(target_remark or '')

    def mark_sent(self) -> None:
        with self.lock:
            self.state = 'sent'
            self.password = ''
            self.stage = ''
            self.message = '验证码已发送'

    def mark_sending(self, message: str = '正在发送验证码…') -> None:
        with self.lock:
            self.state = 'sending'
            self.message = message

    def clear(self) -> None:
        with self.lock:
            self.account = ''
            self.password = ''
            self.stage = ''
            self.state = 'idle'
            self.message = ''
            self.target_account_id = ''
            self.create_helper = False
            self.target_remark = ''

    def payload(self) -> dict:
        with self.lock:
            return {'ok': True, 'state': self.state, 'message': self.message,
                    'account': self.account, 'stage': self.stage,
                    'kind': self.kind, 'user': dict(self.user),
                    'verify': dict(self.verify),
                    'targetAccountId': self.target_account_id,
                    'isHelper': bool(self.create_helper or self.target_account_id),
                    'at': self.at}


APPLOGIN = AppLoginState()


class QrLoginState:
    """雨课堂微信扫码登录会话状态（同时支持主账号与帮签副账号）。"""

    def __init__(self):
        self.lock = threading.RLock()
        self.token = ''
        self.target_account_id = ''
        self.create_helper = False
        self.target_remark = ''
        self.at = 0.0

    def begin(self, token: str, target_account_id: str = '',
              create_helper: bool = False, target_remark: str = '') -> None:
        with self.lock:
            self.token = str(token or '').strip()
            self.target_account_id = str(target_account_id or '').strip()
            self.create_helper = bool(create_helper)
            self.target_remark = str(target_remark or '').strip()[:24]
            self.at = time.time()

    def clear(self) -> None:
        with self.lock:
            self.token = ''
            self.target_account_id = ''
            self.create_helper = False
            self.target_remark = ''


QRLOGIN = QrLoginState()


def _commit_helper_store(tmp_store: yktcore.Store, user: dict,
                         target_aid: str = '', remark: str = '') -> tuple[str, str]:
    """把临时登录凭据落盘为帮签副账号（自动去重主账号与已有室友槽位）。

    返回 (account_id, note)。若登录的是主账号本人或账号池已满，返回 ('', 提示文案)。
    若目标室友槽位已存在，合并写入新凭据而不覆盖原有另一套凭据与 device_uuid。
    """
    uid = str((user or {}).get('userId') or '').strip()
    primary_uid = YKT.primary_summary().get('userId') or ''
    if not target_aid and uid and primary_uid and uid == primary_uid:
        try:
            tmp_store.path.unlink(missing_ok=True)
        except OSError:
            pass
        return '', '该账号已是当前主账号，无需重复加入帮签池'

    aid = target_aid or (YKT.pool.find_by_user_id(uid) if uid else '')
    if not aid:
        try:
            aid = YKT.pool.create_helper(
                name=remark or str((user or {}).get('name') or ''),
                user_id=uid,
            )
        except ValueError as exc:
            try:
                tmp_store.path.unlink(missing_ok=True)
            except OSError:
                pass
            return '', str(exc)
    dst = YKT.pool.store_path(aid)
    try:
        same_file = (tmp_store.path.resolve() == dst.resolve())
    except OSError:
        same_file = False
    if not same_file:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            # 目标室友已有独立配置文件：合并新凭据，保留原 device_uuid / checked 与另一套凭据
            dst_store = yktcore.Store(dst)
            raw_new = tmp_store.read_raw()
            if raw_new.get('app_cookie'):
                dst_store.save_app_cookie(str(raw_new['app_cookie']))
            if raw_new.get('cookie'):
                dst_store.save_cookie(str(raw_new['cookie']))
            if 'app_identity' in raw_new:
                dst_store.save_app_identity(bool(raw_new['app_identity']))
            if isinstance(raw_new.get('user'), dict) and raw_new['user']:
                dst_store.save_user(raw_new['user'])
            try:
                tmp_store.path.unlink(missing_ok=True)
            except OSError:
                pass
        else:
            try:
                tmp_store.path.replace(dst)
            except OSError:
                try:
                    dst.write_bytes(tmp_store.path.read_bytes())
                    tmp_store.path.unlink(missing_ok=True)
                except OSError:
                    pass
    with YKT.pool._lock:
        YKT.pool._instances.pop(aid, None)
    YKT.pool.update_user_meta(aid, user or {}, remark=remark)
    return aid, ''


# ------------------------------------------------------------- 学习通签到
def _cx_priority_names() -> list[str]:
    """当前时段正在上的课程名，扫描时置顶。JW 是后初始化的，取值时才引用。"""
    try:
        return jwschedule.schedule_context(
            JW.cached_payload(cached=True)).get('activeNames') or []
    except Exception:                                    # noqa: BLE001
        return []


def _apply_cx_signer_settings(signer) -> None:
    """把设置灌进任意一个 signer（每个账号 slot 与无账号 fallback 都走这里）。"""
    cx_cfg = read_settings()['cx']
    signer.default_location = dict(cx_cfg['location'] or {})
    signer.probe_warn_km = float(cx_cfg.get('probeWarnKm') or 5.0)
    signer.map_key = str(cx_cfg.get('mapKey') or '')
    signer.place_switch_km = float(cx_cfg.get('placeSwitchKm') or 10.0)
    signer.scan_inactive = bool(cx_cfg.get('scanInactive', True))
    by_id = {x['id']: x for x in (cx_cfg.get('locations') or [])}
    signer.primary_location = dict(by_id.get(cx_cfg.get('primaryId')) or {})
    signer.secondary_location = dict(by_id.get(cx_cfg.get('secondaryId')) or {})
    signer.extra_courses = list(cx_cfg.get('extraCourses') or [])
    signer.priority_names_fn = _cx_priority_names


def _init_cx_signer(signer) -> None:
    """CxPool 创建新账号 slot 时注入设置，避免切号后设置丢失。"""
    _apply_cx_signer_settings(signer)


class CxState:
    """学习通签到状态。协议在 src/cxapi.py + cxsign.py，这里只管并发和缓存。

    多账号下 signer 是动态属性：永远指向 CxPool 当前账号的 slot。
    没有账号时返回纯内存 fallback，绝不重建 cx.json。
    """

    def __init__(self, pool=None):
        self.lock = threading.RLock()
        self.pool = pool
        self._fallback_signer = None
        self.qr_uuid = ''
        self.qr_enc = ''
        self.qr_state = 'idle'
        self.qr_msg = ''
        self.qr_born = 0.0
        self.last_scan = 0.0
        self.error = ''
        self._auto_at = 0.0          # 上次尝试"用存的密码自动重登"的时间

    @property
    def signer(self):
        slot = self.pool.active() if self.pool is not None else None
        if slot is not None:
            return slot.signer
        if self._fallback_signer is None:
            uid = getattr(self.pool, 'unique_id', '') if self.pool is not None else ''
            store = cxapi.CxStore(path=None, unique_id=uid, persist=False)
            api = cxapi.Cx(store=store)
            self._fallback_signer = cxsign.CxSigner(api=api, signed_path=None)
            _apply_cx_signer_settings(self._fallback_signer)
        return self._fallback_signer

    @property
    def logged_in(self) -> bool:
        return self.signer.ready

    def payload(self) -> dict:
        """给前端的一份完整快照。不触发网络请求，扫不扫由 /api/cx/scan 决定。"""
        with self.lock:
            try:
                prof = self.signer.profile()
            except Exception:                        # noqa: BLE001
                prof = {'ok': False}
            snap = self.signer._snapshot()
            return {
                'ok': True,
                'loggedIn': self.logged_in,
                'profile': prof,
                'courses': snap.get('courses') or [],
                'signs': snap.get('signs') or [],
                'lastScan': self.last_scan,
                'error': self.error,
                'qr': {'state': self.qr_state, 'msg': self.qr_msg,
                       'uuid': self.qr_uuid},
            }

    def sync_location(self) -> None:
        """把设置灌给当前账号的签到器；每次扫描/签到前调一次。"""
        _apply_cx_signer_settings(self.signer)

    def sync_extra_courses(self) -> None:
        """与 sync_location 同源：手动加课也在 _apply_cx_signer_settings 里同步。"""
        _apply_cx_signer_settings(self.signer)

    def ensure_login(self) -> bool:
        """cookie 没了但存过手机号+密码时，静默重登一次。

        为什么要这一步：安卓上覆盖安装（同包名同签名）不会清私有目录，登录态
        本来是留得住的；但学习通的 cookie 本身有寿命，到期后前端只会显示
        "未登录"，用户就得重新输手机号密码。存过密码之后这里自动补上，
        60 秒内最多试一次，失败不刷屏。
        """
        if self.logged_in:
            return True
        now = time.time()
        if now - self._auto_at < 60:
            return False
        self._auto_at = now
        try:
            phone, pwd = cxapi.CxStore().get_creds()
        except Exception:                            # noqa: BLE001
            return False
        if not phone or not pwd:
            return False
        try:
            ok, msg = self.signer.api.login_by_password(phone, pwd)
        except Exception as exc:                     # noqa: BLE001
            yktcore.log(f'[学习通] 自动重登异常：{exc}')
            return False
        if ok:
            with self.lock:
                self.error = ''
            yktcore.log('[学习通] 已用本机保存的账号密码自动重登')
            try:
                CX_IM.notify_login_changed()
            except Exception:                        # noqa: BLE001
                pass
        else:
            yktcore.log(f'[学习通] 自动重登失败：{msg}')
        return ok

    def scan(self, force: bool = True, fast: bool = False) -> dict:
        with self.lock:
            self.ensure_login()
            try:
                self.sync_location()
                self.sync_extra_courses()
                data = self.signer.scan(force=force, fast=fast)
                self.last_scan = time.time()
                self.error = '' if data.get('ok') else str(data.get('error') or '')
                if data.get('ok') and 'AUTOSIGN' in globals():
                    AUTOSIGN.sync_cx_signs(data.get('signs') or [])
                return data
            except Exception as exc:                 # noqa: BLE001
                self.error = friendly_error(exc)
                return {'ok': False, 'courses': [], 'signs': [], 'error': self.error}


CX_POOL = cxpool.CxPool(yktcore.CONFIG_DIR, init_signer_fn=_init_cx_signer)
CX = CxState(pool=CX_POOL)
CX_INTERACT = cxinteract.CxInteractService()


def _on_backend_im_activities(items: list[dict], realtime: bool,
                              account_uid: str = '') -> None:
    """后端环信长连接收到群聊签到后，直接并入列表并触发秒签（不依赖 WebView）。"""
    added = cxsign.set_chat_signs(items, account_uid=account_uid)
    if realtime and items:
        with CX.lock:
            signer = CX.signer
            cur_uid = str(getattr(signer.api, 'uid', '') or '')
        if (not account_uid or account_uid == cur_uid) and hasattr(signer, 'upsert_im_sign'):
            for raw in items:
                signer.upsert_im_sign(raw)
    queued = AUTOSIGN.on_im_events(items, realtime=realtime, account_uid=account_uid)
    if added or queued:
        tag = '实时推送' if realtime else '漫游补录'
        yktcore.log(f'[后端IM] {tag}：新增 {added} 条，入秒签队 {queued} 条')


_AUTO_QUIZ_LOCK = threading.Lock()
_AUTO_QUIZ_EVENTS: dict[tuple[str, str], threading.Event] = {}


def _cancel_auto_quiz(uid: str, active_id: str) -> None:
    """毫秒级唤醒并取消指定随堂练习的定时自动交题等待线程。"""
    key = (str(uid or ''), str(active_id or '').strip())
    with _AUTO_QUIZ_LOCK:
        ev = _AUTO_QUIZ_EVENTS.get(key)
    if ev is not None:
        ev.set()


def _cancel_all_auto_quiz(uid: str | None = None) -> None:
    """关闭开关或账号登出/移除时，一次性唤醒并取消待提交线程（支持按 uid 过滤）。"""
    target = str(uid or '').strip() if uid is not None else ''
    with _AUTO_QUIZ_LOCK:
        if target:
            evs = [ev for (u, _aid), ev in _AUTO_QUIZ_EVENTS.items() if u == target]
        else:
            evs = list(_AUTO_QUIZ_EVENTS.values())
    for ev in evs:
        ev.set()


def _maybe_schedule_auto_quiz(api, items: list[dict]) -> None:
    """当用户开启「自动交随堂练习」时，按雨课堂同款限时尾声策略自动填入并定时提交（零 AI 依赖）。"""
    try:
        cfg = read_settings()
        if not (cfg.get('cx') or {}).get('autoQuiz'):
            return
    except Exception:                                    # noqa: BLE001
        return
    uid = str(getattr(api, 'uid', '') or '')
    if not uid:
        return
    for raw in (items or []):
        if cxapi._int(raw.get('type'), 0) != 42:
            continue
        if raw.get('answered') or raw.get('expired'):
            continue
        if cxapi._int(raw.get('status'), 1) != 1:
            continue
        aid = str(raw.get('activeId') or '').strip()
        if not aid or not CX_INTERACT.should_auto_attempt(uid, aid):
            continue
        snap = dict(raw)
        found_ts = time.time()
        cancel_ev = threading.Event()
        with _AUTO_QUIZ_LOCK:
            old_ev = _AUTO_QUIZ_EVENTS.get((uid, aid))
            if old_ev is not None:
                old_ev.set()
            _AUTO_QUIZ_EVENTS[(uid, aid)] = cancel_ev

        def _worker(target_api=api, target_item=snap, target_aid=aid, target_uid=uid,
                    t0=found_ts, ev=cancel_ev):
            import random
            key = (target_uid, target_aid)
            try:
                cur_cfg = read_settings()
                subj_mode = str((cur_cfg.get('cx') or {}).get('autoQuizSubjective') or 'skip_notify')
                ai_cfg = cur_cfg.get('ai') or {}
                jitter = random.uniform(-0.04, 0.04)
                prep = CX_INTERACT.prepare_auto_quiz(
                    target_api, target_item, found_at=t0, jitter=jitter,
                    subjective_mode=subj_mode, ai_cfg=ai_cfg,
                )
                course_lbl = str(target_item.get('courseName') or '').strip()
                quiz_lbl = str(target_item.get('name') or '随堂练习').strip()
                ev_name = (f'{course_lbl} · {quiz_lbl}'
                           if (course_lbl and course_lbl not in quiz_lbl) else quiz_lbl)
                if not prep.get('ready'):
                    if prep.get('retryable'):
                        CX_INTERACT.reset_auto_attempt(target_uid, target_aid)
                    yktcore.log(
                        f'[学习通][自动交题] activeId={target_aid} 跳过：{prep.get("msg")}')
                    if prep.get('needNotify'):
                        try:
                            AUTOSIGN._record(
                                'cx', 'notice', ev_name,
                                str(prep.get('notifyReason') or prep.get('msg') or '含简答题，请手动处理'),
                                trigger='随堂练习提醒',
                                notify=True,
                                ref_id=target_aid,
                            )
                        except Exception as nexc:        # noqa: BLE001
                            yktcore.log(f'[学习通][自动交题] 推送主观题提醒失败：{nexc}')
                    return
                submit_at = float(prep.get('submitAt') or time.time())
                eta_str = time.strftime('%H:%M:%S', time.localtime(submit_at))
                yktcore.log(
                    f'[学习通][自动交题] activeId={target_aid} 已就绪（{prep.get("reason")}），'
                    f'预计 {eta_str} 提交 {prep.get("filled")} 题')
                # 单次精准睡眠：零轮询 CPU 唤醒，手动提交或关开关时由 ev.set() 毫秒级打断
                rem = submit_at - time.time()
                if rem > 0 and not CX_INTERACT.is_submitted(target_uid, target_aid):
                    ev.wait(timeout=rem)
                if CX_INTERACT.is_submitted(target_uid, target_aid):
                    CX_INTERACT.clear_auto_schedule(target_uid, target_aid)
                    return
                try:
                    latest_cx = (read_settings().get('cx') or {})
                    if not latest_cx.get('autoQuiz'):
                        CX_INTERACT.reset_auto_attempt(target_uid, target_aid)
                        yktcore.log(f'[学习通][自动交题] activeId={target_aid} 已取消（开关已关闭）')
                        return
                    if prep.get('hasSubjective'):
                        latest_subj = str(latest_cx.get('autoQuizSubjective') or 'skip_notify')
                        if latest_subj != subj_mode:
                            CX_INTERACT.reset_auto_attempt(target_uid, target_aid)
                            yktcore.log(
                                f'[学习通][自动交题] activeId={target_aid} 已取消（简答题策略已变更为 {latest_subj}）')
                            return
                except Exception as cexc:                # noqa: BLE001
                    yktcore.log(f'[学习通][自动交题] 复检开关状态异常：{cexc}')
                if ev.is_set():
                    CX_INTERACT.clear_auto_schedule(target_uid, target_aid)
                    return
                res = CX_INTERACT.quiz_submit(
                    target_api, prep['courseId'], prep['classId'], target_aid, prep['answers'])
                CX_INTERACT.clear_auto_schedule(target_uid, target_aid)
                yktcore.log(
                    f'[学习通][自动交题] activeId={target_aid} '
                    f'ok={res.get("ok")} msg={res.get("msg")}')
                try:
                    if res.get('ok'):
                        used_ai = bool(prep.get('usedAi'))
                        AUTOSIGN._record(
                            'cx', 'answered', ev_name,
                            f'已自动提交（共 {prep.get("filled") or 0} 题' + ('，含 AI 简答）' if used_ai else '）'),
                            trigger='AI 随堂练习作答' if used_ai else '随堂练习自动交题',
                            notify=True,
                            ref_id=target_aid,
                        )
                    else:
                        AUTOSIGN._record(
                            'cx', 'failed', ev_name,
                            f'自动交题失败：{res.get("msg") or "未知错误"}',
                            trigger='随堂练习自动交题',
                            notify=True,
                            ref_id=target_aid,
                        )
                except Exception:                        # noqa: BLE001
                    pass
            except Exception as exc:                     # noqa: BLE001
                CX_INTERACT.reset_auto_attempt(target_uid, target_aid)
                yktcore.log(f'[学习通][自动交题] activeId={target_aid} 异常：{exc}')
            finally:
                with _AUTO_QUIZ_LOCK:
                    if _AUTO_QUIZ_EVENTS.get(key) is ev:
                        _AUTO_QUIZ_EVENTS.pop(key, None)

        threading.Thread(target=_worker, name=f'cx-autoquiz-{aid}', daemon=True).start()


def _on_backend_im_interaction(item: dict, account_uid: str = '') -> None:
    """后端环信收到课堂互动（非签到）通知：写缓存，并在开启自动交题时异步触发。"""
    try:
        uid = str(account_uid or '')
        api = None
        if uid:
            slot = CX_POOL.get(uid)
            if slot and getattr(slot, 'signer', None):
                api = slot.signer.api
        if api is None:
            try:
                api = CX.signer.api
                if not uid:
                    uid = str(api.uid or '')
            except Exception:                            # noqa: BLE001
                api = None
        CX_INTERACT.record_activity(uid, item, source='im')
        yktcore.log(
            f'[后端IM] 收到课堂互动 type={item.get("type")} '
            f'name={item.get("name")}')
        if api is not None and cxapi._int(item.get('type'), 0) == 42:
            _maybe_schedule_auto_quiz(api, [item])
    except Exception as exc:                             # noqa: BLE001
        yktcore.log(f'[后端IM] 记录互动事件异常：{exc}')


# 扫码新增副账号用的临时会话：绝不写 .config/cx.json，确认成功后才转正。
_QR_ADD = {'store': None, 'api': None, 'uuid': '', 'enc': '', 'remark': ''}
# P0-1（2026-12-17 第三轮审查）：普通扫码登录同样走临时 store，
# 这里必须有自己的会话槽。上一轮只写了用法没写定义，/api/cx/qr 每次都 NameError。
_QR_NORMAL = {'store': None, 'api': None}


def _cx_accounts_payload() -> dict:
    meta = CX_POOL.list_accounts()
    rows = []
    for a in meta.get('accounts') or []:
        uid = str(a.get('uid') or '')
        slot = CX_POOL.get(uid)
        rows.append({
            'uid': uid,
            'name': str(a.get('name') or ''),
            'remark': str(a.get('label') or ''),
            'school': str(a.get('school') or ''),
            'loggedIn': bool(slot is not None and slot.api.ready),
            'hasFace': bool(cxapi.has_local_face(uid)),
            'status': str(a.get('status') or 'ok'),
        })
    return {
        'ok': True,
        'primaryUid': str(meta.get('primary_uid') or ''),
        'activeUid': str(meta.get('active_uid') or ''),
        'epoch': int(meta.get('epoch') or CX_POOL.epoch),
        'accounts': rows,
    }


def _cx_promote_login_if_needed(api) -> bool:
    """把临时 store 的登录态落到 cx-acc-<uid>.json，并重建该账号的 slot。

    返回 True 表示活跃账号从旧 uid 换成了另一个 uid（调用方要跑切号重置）。

    P0-2（2026-12-17 第三轮审查）：上一版在 `active_uid == uid` 时直接 return ''，
    前提是「cookie 已经写回它自己的文件」—— 那个前提在改成临时 store 登录之后
    已经不成立：临时 store 是纯内存（persist=False），不落盘就等于凭据被 GC 丢弃。
    症状是同号登出/过期后重登，接口回 ok=True 但 loggedIn 仍 False。

    现在「落盘」与「是否换号」拆开：
      · 无论同号还是换号，一律 add_from_temp_store 落盘 + 驱逐旧 slot；
      · 只有 old_active 与 uid 不同，才返回 True 触发切号重置。
    """
    uid = str(getattr(api, 'uid', '') or '').strip()
    if not uid:
        return False
    old_active = str(CX_POOL.active_uid() or '').strip()
    user_info = {'uid': uid, 'name': getattr(api, 'name', ''),
                 'school': getattr(api, 'school', '')}
    CX_POOL.add_from_temp_store(api.store, user_info, make_active=True)
    # 临时登录用的是 cx-block-add.json，落盘后顺手清掉目标账号与临时登录的旧封禁
    for _bp in (yktcore.CONFIG_DIR / f'cx-block-{uid}.json',
                yktcore.CONFIG_DIR / 'cx-block-add.json'):
        try:
            cxapi.clear_block(_bp)
        except Exception:                            # noqa: BLE001
            pass
    return bool(old_active and old_active != uid)


def _reset_cx_runtime_for_switch() -> None:
    """切号/删当前号后统一重置：自动签到、互动缓存、IM 长连接、前端快照。"""
    if 'AUTOSIGN' in globals():
        AUTOSIGN.reset_cx_state()
    CX.last_scan = 0.0
    CX.error = ''
    CX_INTERACT.clear_cache()
    # P1-4：切号必须清空群聊签到池，否则旧号的消息会串进新号的列表
    try:
        _cleared = cxsign.clear_chat_signs()
        if _cleared:
            yktcore.log(f'[学习通] 切号清空群聊签到池 {_cleared} 条')
    except Exception:                                # noqa: BLE001
        pass
    if 'CX_IM' in globals():
        CX_IM.reset_for_account_switch()
        CX_IM.notify_login_changed()
    if 'AUTOSIGN' in globals():
        AUTOSIGN.resume()


_POWER_STATE = {'foreground': True, 'online': True}


_LAST_NET_PROBE = 0.0


def _probe_network() -> bool:
    """轻量探测业务域名与外网；只用于纠正前端漏报的联网状态。"""
    for host in ('mobilelearn.chaoxing.com', 'im-api-v2.easemob.com', 'www.baidu.com'):
        try:
            with socket.create_connection((host, 443), timeout=1.5):
                return True
        except OSError:
            continue
    return False


def _cx_im_should_connect() -> tuple[bool, str]:
    """根据网络、深夜休眠、前后台与自动签到开关决定是否维持环信长连接。"""
    global _LAST_NET_PROBE
    # 学习通账号被风控限制期间连 IM 也是白撞墙，直接停到解除时间
    try:
        until = cxapi.blocked_until(getattr(CX.signer.api, 'block_path', None))
    except Exception:                                # noqa: BLE001
        until = 0.0
    if until:
        return False, ('学习通账号受限，' +
                       time.strftime('%m-%d %H:%M', time.localtime(until)) + ' 解除')
    if not _POWER_STATE.get('online', True):
        # 安卓 WebView 切网时 online 事件可能不触发，前端会一直报 offline。
        # 每 30 秒自己探一次外网，通了就恢复，不把长连接永久卡在 paused。
        now = time.time()
        if now - _LAST_NET_PROBE >= 30.0:
            _LAST_NET_PROBE = now
            if _probe_network():
                _POWER_STATE['online'] = True
                yktcore.log('[后端IM] 前端漏报网络恢复，主动探测成功，恢复连接')
            else:
                return False, '等待网络恢复'
        else:
            return False, '等待网络恢复'
    cfg = read_settings()
    if 'AUTOSIGN' in globals() and AUTOSIGN.is_sleeping(cfg):
        return False, '夜间休眠（07:00 恢复）'
    if not _POWER_STATE.get('foreground', True):
        if not bool((cfg.get('cx') or {}).get('autoSign')):
            return False, '后台省电暂停'
    return True, ''


def _on_autosign_location_used(item: dict, used_loc: dict) -> None:
    """后台自动位置签到成功后，把所用坐标同步写入课程位置记忆。"""
    cid = str(item.get('courseId') or '').strip()
    if not cid or used_loc.get('lat') is None or used_loc.get('lng') is None:
        return
    stamp = time.strftime('%m-%d %H:%M', time.localtime())
    entry = {
        'address': str(used_loc.get('address') or '').strip()[:120],
        'lat': float(used_loc['lat']),
        'lng': float(used_loc['lng']),
        'at': stamp,
        'courseName': str(item.get('courseName') or '').strip()[:60],
    }
    write_settings({'cx': {'locationMemory': {cid: entry}}})


def _set_power_state(foreground=None, online=None) -> dict:
    global _LAST_NET_PROBE
    prev_fg = bool(_POWER_STATE['foreground'])
    if isinstance(foreground, bool):
        _POWER_STATE['foreground'] = foreground
    if isinstance(online, bool):
        _POWER_STATE['online'] = online
        if not online:
            # 刚报断网时先给 30 秒宽限，别被主动探测立刻改回在线
            _LAST_NET_PROBE = time.time()
    try:
        CX_IM.notify_policy_changed()
    except Exception:                                  # noqa: BLE001
        pass
    try:
        AUTOSIGN.notify_settings_changed()
    except Exception:                                  # noqa: BLE001
        pass
    # 切回前台瞬间：若雨课堂已登录且有网，顺手后台补刷一次，零体感延迟
    if (not prev_fg) and _POWER_STATE['foreground'] and _POWER_STATE['online']:
        if YKT.logged_in and not YKT.busy:
            threading.Thread(target=YKT.refresh, daemon=True).start()
    return dict(_POWER_STATE)


def _today_priority_courses() -> list[str]:
    """返回今日教务课表（优先正在上/即将上的课）课程名列表，供 IM 漫游置顶排序。"""
    try:
        jw_data = JW.cached_payload(cached=True)
        out: list[str] = []
        seen: set[str] = set()
        for nm in (jwschedule.schedule_context(jw_data).get('activeNames') or []):
            s = str(nm or '').strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        for row in (jwschedule.today_courses(jw_data) or []):
            s = str((row or {}).get('name') or '').strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out
    except Exception:                                  # noqa: BLE001
        return []


CX_IM = cxim.BackendIMClient(
    get_cx_state=lambda: CX,
    on_activities=_on_backend_im_activities,
    should_connect=_cx_im_should_connect,
    priority_courses_fn=_today_priority_courses,
    on_interaction=_on_backend_im_interaction,
)

try:
    _init_jw_cfg = (read_settings().get('jw') or {})
except Exception:                                            # noqa: BLE001
    _init_jw_cfg = {}
JW = jwapi.JwClient(
    get_credentials=read_active_jw_creds,
    school=jwapi.normalize_school(_init_jw_cfg.get('school')),
)
try:
    if JW.school == 'hfut':
        JW.use_webvpn = bool(_init_jw_cfg.get('webVpn'))
except Exception:                                            # noqa: BLE001
    pass

# 安大校园卡客户端：token 缓存在 .config/ycard.json，密码单独存 card-creds.json（DPAPI）
CARD = ycard.YcardClient(cache_path=CRED_DIR / 'ycard.json', log=yktcore.log)
CARD_LOCK = threading.RLock()


def _sync_ahu_card_from_cas_cookie(cas_cookie: str) -> dict:
    with CARD_LOCK:
        saved_u, saved_p = read_card_creds()
        try:
            res = CARD.login_via_cas_cookie(cas_cookie, force=True)
        except Exception as exc:                  # noqa: BLE001
            if saved_u and saved_p:
                yktcore.log(f'[校园卡] 智慧安大扫码同步未成功（{exc}），改用已保存的账号密码登录')
                res = CARD.login(saved_u, saved_p, force=True)
            else:
                raise
        if res.get('loggedIn'):
            new_sno = str((res.get('profile') or {}).get('sno') or '').strip()
            if (saved_u or saved_p) and (not new_sno or str(saved_u).strip() != new_sno):
                clear_card_creds()
        return res


JW.set_ahu_cas_hook(_sync_ahu_card_from_cas_cookie)
JW.set_ahu_creds_clear_hook(clear_ahu_creds)

def _trigger_cx_fanout(source_uid: str, item: dict, sign_ctx: dict | None = None,
                       res: dict | None = None,
                       target_uids: list[str] | None = None,
                       force: bool = False) -> None:
    """主号/当前号动态二维码签成功后，按需在后台 0.8~1.4s 错峰串行帮签共有课副账号。"""
    if CX_POOL is None or not isinstance(item, dict):
        return
    aid = str(item.get('activeId') or '').strip()
    ctx_chk = sign_ctx or {}
    is_qr = (str(item.get('signType') or '').lower() == 'qrcode' or bool(str(ctx_chk.get('enc') or '').strip()))
    if not aid or not is_qr:
        return
    try:
        if not force and not (read_settings().get('cx') or {}).get('autoFanout'):
            return
        accs = CX_POOL.list_accounts().get('accounts') or []
        if len(accs) < 2:
            return
    except Exception:                                        # noqa: BLE001
        return

    src_uid = str(source_uid or CX_POOL.active_uid() or '').strip()
    ctx = dict(sign_ctx or {})
    used_loc = (res or {}).get('usedLocation') if isinstance(res, dict) else None
    if isinstance(used_loc, dict) and used_loc.get('lat') is not None and used_loc.get('lng') is not None:
        lat = used_loc.get('lat')
        lng = used_loc.get('lng')
        address = str(used_loc.get('address') or ctx.get('address') or '')
    else:
        lat = ctx.get('lat')
        lng = ctx.get('lng')
        address = str(ctx.get('address') or '')
    item_snap = dict(item)
    label = str(item_snap.get('courseName') or item_snap.get('name') or '学习通签到')

    def _worker():
        try:
            out = CX_POOL.fanout_sign(
                src_uid,
                item_snap,
                pattern=str(ctx.get('pattern') or ''),
                code=str(ctx.get('code') or ''),
                enc=str(ctx.get('enc') or ''),
                enc2=str(ctx.get('enc2') or ''),
                address=address,
                lat=lat,
                lng=lng,
                target_uids=target_uids,
            )
        except Exception as exc:                             # noqa: BLE001
            core.log(f'[学习通] 多账号帮签异常：{exc}')
            return
        if out.get('dedup') or not out.get('total'):
            return
        signed = out.get('signed') or []
        already = out.get('already') or []
        skipped = out.get('skipped') or []
        failed = out.get('failed') or []
        aborted = bool(out.get('aborted'))
        parts = []
        if signed:
            parts.append('已帮签：' + '、'.join(x.get('name') or x.get('uid') or '' for x in signed))
        if already:
            parts.append(f'已签过 {len(already)}')
        if skipped:
            parts.append(f'跳过 {len(skipped)}')
        if failed:
            f_txt = '、'.join(f"{x.get('name') or x.get('uid')}({x.get('reason') or '失败'})" for x in failed[:2])
            parts.append(f'失败：{f_txt}')
        if aborted and out.get('abortReason'):
            parts.append(str(out['abortReason']))
        summary = ' · '.join(parts) if parts else '无共有课副账号需要帮签'
        core.log(f'[学习通] 多账号帮签完成 {label}：{summary}')
        # 仅在真正帮签成功、失败或触发风控熔断时推守护通知；全是非共有课/已签过则静默不打扰
        if signed or failed or aborted:
            st = 'signed' if (signed and not failed and not aborted) else 'need_action'
            try:
                AUTOSIGN._record('cx', st, label, summary,
                                 trigger='多账号帮签', notify=True,
                                 ref_id=f'fanout:{aid}')
            except Exception:                                # noqa: BLE001
                pass

    threading.Thread(target=_worker, name=f'cx-fanout-{aid}', daemon=True).start()


_YKT_FANOUT_LOCK = threading.Lock()
_YKT_FANOUT_INFLIGHT: set[str] = set()


def _trigger_ykt_qr_fanout(lid: str, cid: str, cname: str, qr_url: str,
                           account_ids: list[str] | None = None) -> None:
    """雨课堂主号动态二维码签成功后，后台 0.2~0.4s 错峰串行帮签帮签池中的共有课室友号。"""
    lid = str(lid or '').strip()
    qr_url = str(qr_url or '').strip()
    if not lid or not qr_url:
        return
    try:
        pri = YKT.primary_summary()
        helpers = [a for a in YKT.pool.list(exclude_user_id=pri.get('userId') or '')
                   if a.get('hasApp') or a.get('hasWeb')]
        if isinstance(account_ids, list):
            wanted = {str(x).strip() for x in account_ids if str(x).strip()}
            helpers = [a for a in helpers if str(a.get('id') or '') in wanted]
    except Exception:                                        # noqa: BLE001
        return
    if not helpers:
        return
    with _YKT_FANOUT_LOCK:
        if lid in _YKT_FANOUT_INFLIGHT:
            return
        _YKT_FANOUT_INFLIGHT.add(lid)

    def _is_not_in_class(res_obj: dict) -> bool:
        c = res_obj.get('code')
        txt = f'{res_obj.get("msg") or ""} {res_obj.get("detail") or ""}'
        return (c in (50004, 50014, 50015, 50019)
                or any(k in txt for k in ('不在班', '未加入', '不是该班', '无权限', 'NOT_IN_CLASS')))

    def _worker():
        import random
        signed, already, skipped, failed = [], [], [], []
        try:
            for info in helpers:
                aid = info['id']
                acc_name = info.get('name') or aid
                time.sleep(random.uniform(0.2, 0.4))
                try:
                    inst = YKT.pool.get(aid)
                    if not inst.cookie:
                        skipped.append(acc_name)
                        continue
                    r = inst.signin_full(
                        lid, cid, cname, allow_wait=False,
                        sign_mode='scan', qr_url=qr_url,
                        scan_free_first=False,
                        allow_lid_fetch=False,
                    )
                    st_r = str(r.get('status') or '')
                    if st_r in ('checked', 'already'):
                        real_lid = str(r.get('lessonId') or lid).strip() or lid
                        try:
                            inst.store.mark_checked(real_lid)
                        except Exception:                    # noqa: BLE001
                            pass
                        (already if st_r == 'already' else signed).append(acc_name)
                    elif _is_not_in_class(r):
                        skipped.append(acc_name)
                    else:
                        failed.append(f"{acc_name}({str(r.get('detail') or st_r or '失败')[:30]})")
                except Exception as exc:                     # noqa: BLE001
                    failed.append(f'{acc_name}({str(exc)[:30]})')
        finally:
            with _YKT_FANOUT_LOCK:
                _YKT_FANOUT_INFLIGHT.discard(lid)
        parts = []
        if signed:
            parts.append('已帮签：' + '、'.join(signed))
        if already:
            parts.append(f'已签过 {len(already)}')
        if skipped:
            parts.append(f'跳过 {len(skipped)}')
        if failed:
            parts.append('失败：' + '、'.join(failed[:2]))
        summary = ' · '.join(parts) if parts else '无共有课室友需要帮签'
        yktcore.log(f'[雨课堂] 动态码多账号帮签完成 {cname or lid}：{summary}')
        if signed or failed:
            st = 'signed' if (signed and not failed) else 'need_action'
            try:
                AUTOSIGN._record('ykt', st, cname or '雨课堂签到', summary,
                                 trigger='多账号帮签', notify=True,
                                 ref_id=f'fanout:{lid}')
            except Exception:                                # noqa: BLE001
                pass

    threading.Thread(target=_worker, name=f'ykt-fanout-{lid}', daemon=True).start()


AUTOSIGN = autosign.AutoSignEngine(
    get_settings=read_settings,
    get_cx=lambda: CX,
    get_ykt=lambda: YKT,
    qr_grabber=qr_from_relay,
    live_qr_watcher=LIVE_QR_WATCHER,
    im_status_fn=CX_IM.status_payload,
    on_location_used=_on_autosign_location_used,
    is_foreground=lambda: bool(_POWER_STATE['foreground']),
    is_online=lambda: bool(_POWER_STATE['online']),
    get_jw=lambda: JW.cached_payload(cached=True),
    get_jw_raw=lambda: JW,
    campus_reachable=lambda: _is_campus_live_reachable(),
    on_event=lambda _ev: (_notify_android_poll(), _poke_telemetry_sync()),
    live_qr_ready_fn=_live_qr_ready_payload,
    cx_identity_fn=lambda: (CX_POOL.active_uid() if CX_POOL else '', CX_POOL.epoch if CX_POOL else 0),
)


def _num(v):
    """把前端传来的坐标转成 float；空串/None 一律当「没给」。"""
    if v is None or v == '':
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def state_payload() -> dict:
    sc = getattr(JW, 'school', 'hfut')
    if sc != 'hfut':
        return {
            'status': (
                '安徽大学模式 · 可使用教务 / 校园卡 / 在线课堂'
                if sc == 'ahu'
                else '免教务模式 · 可直接使用雨课堂 / 学习通'
            ),
            'error': '',
            'username': '',
            'loaded': True,
            'noAccount': True,
            'offline': False,
            'cachedAt': '',
            'net': {},
            'courses': [],
        }
    with STATE.lock:
        return {
            'status': STATE.status,
            'error': STATE.error,
            'username': STATE.username,
            'loaded': STATE.loaded,
            'noAccount': STATE.no_account,
            'offline': STATE.offline,
            'cachedAt': STATE.cached_at,
            'net': STATE.net,
            'courses': [
                {
                    'id': c.get('id'),
                    'courseId': c.get('courseId'),
                    'userId': c.get('userId'),
                    'name': c.get('name'),
                    'statusName': c.get('statusName'),
                    'startTime': c.get('startTime'),
                    'endTime': c.get('endTime'),
                    'classroomName': c.get('classroomName'),
                    'organizationName': c.get('organizationName'),
                    'moocWebPath': c.get('moocWebPath'),
                }
                for c in STATE.courses
            ],
        }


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
        if not n:
            return {}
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

    def _card_overview(self, month: str = '', kind: str = ''):
        def run():
            now = time.localtime()
            year, mon = now.tm_year, now.tm_mon
            if month and len(month) >= 7:
                try:
                    y0, m0 = int(month[:4]), int(month[5:7])
                    if 2000 <= y0 <= 2100 and 1 <= m0 <= 12:
                        year, mon = y0, m0
                except ValueError:
                    pass
            time_from, time_to = ycard.month_range(year, mon)
            kind_filter = kind if kind in ('1', '2') else None

            def fetch_all():
                info = CARD.card_info()
                summary = CARD.turnover_count(time_from, time_to)
                page = CARD.turnover(page=1, size=20, time_from=time_from, time_to=time_to,
                                     kind=kind_filter)
                return {'ok': True, 'month': '%04d-%02d' % (year, mon),
                        'card': info, 'summary': summary,
                        'records': page['records'], 'total': page['total'],
                        'pages': page['pages']}
            return self._card_with_retry(fetch_all)
        return run

    def _card_get(self, path: str):
        if path == '/api/card/state':
            user, pwd = read_card_creds()
            self._json({'ok': True, 'loggedIn': CARD.logged_in,
                        'hasPassword': bool(pwd), 'username': user,
                        'profile': dict(CARD.profile), 'expireAt': int(CARD.expire_at),
                        'school': JW.school, 'supported': JW.school == 'ahu'})
            return
        if JW.school != 'ahu':
            self._json({'ok': False, 'error': '仅安徽大学模式支持校园卡查询', 'kind': 'unsupported'})
            return
        if path == '/api/card/overview':
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            month = (qs.get('month') or [''])[0]
            kind = (qs.get('type') or [''])[0]
            self._card_guard(self._card_overview(month=month, kind=kind))
            return
        if path == '/api/card/records':
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            month = (qs.get('month') or [''])[0]
            now = time.localtime()
            year, mon = now.tm_year, now.tm_mon
            if month and len(month) >= 7:
                try:
                    y0, m0 = int(month[:4]), int(month[5:7])
                    if 2000 <= y0 <= 2100 and 1 <= m0 <= 12:
                        year, mon = y0, m0
                except ValueError:
                    pass
            time_from, time_to = ycard.month_range(year, mon)
            try:
                page_no = max(1, int((qs.get('page') or ['1'])[0]))
            except ValueError:
                page_no = 1
            kind = (qs.get('type') or [''])[0]

            def run():
                return self._card_with_retry(
                    lambda: CARD.turnover(page=page_no, size=20, time_from=time_from,
                                          time_to=time_to, kind=kind if kind in ('1', '2') else None)
                )
            self._card_guard(run)
            return
        if path == '/api/card/paycode':
            def run():
                out = self._card_with_retry(lambda: CARD.pay_code())
                images = []
                for code in (out.get('codes') or [])[:10]:
                    try:
                        images.append(qrencode.encode_data_uri(str(code), scale=7, border=4))
                    except Exception as exc:                  # noqa: BLE001
                        yktcore.log(f'[校园卡] 付款码二维码生成失败：{exc}')
                        images.append('')
                out['qrImage'] = images[0] if images else ''
                out['qrImages'] = images
                if not out['qrImage']:
                    raise ycard.CardError('付款码二维码生成失败', 'error')
                return out
            self._card_guard(run)
            return
        self._json({'ok': False, 'error': 'unknown card endpoint'}, 404)

    def _card_post(self, path: str):
        if path == '/api/card/logout':
            with CARD_LOCK:
                CARD.clear()
                clear_card_creds()
            self._json({'ok': True})
            return
        if JW.school != 'ahu':
            self._json({'ok': False, 'error': '仅安徽大学模式支持校园卡登录', 'kind': 'unsupported'})
            return
        if path == '/api/card/login':
            body = self._body()

            def run():
                user = str(body.get('username') or '').strip()
                pwd = str(body.get('password') or '')
                saved_user, saved_pwd = read_card_creds()
                if not user:
                    user = saved_user
                    if not pwd:
                        pwd = saved_pwd
                elif not pwd and user == saved_user:
                    pwd = saved_pwd
                if not user or not pwd:
                    raise ycard.CardError('要先填学号和智慧安大密码', 'credentials')
                with CARD_LOCK:
                    CARD.login(user, pwd, force=True)
                    write_card_creds(user, pwd)
                    return self._card_overview()()
            self._card_guard(run)
            return
        self._json({'ok': False, 'error': 'unknown card endpoint'}, 404)

    def _jw_get(self, path: str):
        """双校教务系统 GET 路由（状态/缓存/通知公告）。"""
        if path == '/api/jw/state':
            payload = JW.cached_payload(cached=True)
            try:
                cu, cp = read_active_jw_creds()
            except Exception:                            # noqa: BLE001
                cu, cp = '', ''
            payload['savedUsername'] = cu or str(JW.username or '')
            payload['hasSavedPassword'] = bool(cp)
            self._json(payload)
            return
        if path == '/api/jw/ahu_qr/poll':
            self._json(JW.ahu_qr_poll())
            return
        if path == '/api/jw/news':
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            src = (q.get('source') or ['jwc'])[0]
            cat = (q.get('category') or [''])[0]
            kw = (q.get('keyword') or [''])[0]
            try:
                pg = int((q.get('page') or ['1'])[0])
            except ValueError:
                pg = 1
            self._json(jwnews.fetch_news(source=src, category=cat, page=pg, keyword=kw))
            return
        self._json({'ok': False, 'error': 'unknown jw endpoint'}, 404)

    def _jw_post(self, path: str):
        """双校教务系统 POST 路由（切校/登录/课表刷新/WebVPN 链接转换）。"""
        body = self._body()
        if path == '/api/jw/school':
            sc = jwapi.normalize_school(body.get('school'))
            # write_settings 内部已同步 JW.set_school / STATE / 直播守护的切换副作用
            write_settings({'jw': {'school': sc}})
            payload = JW.cached_payload(cached=True)
            try:
                cu, cp = read_active_jw_creds()
            except Exception:                            # noqa: BLE001
                cu, cp = '', ''
            payload['savedUsername'] = cu or str(JW.username or '')
            payload['hasSavedPassword'] = bool(cp)
            self._json({'ok': True, 'school': sc, 'capabilities': JW.capabilities(), 'state': payload})
            return
        if path == '/api/jw/ahu_qr/start':
            mode = str(body.get('mode') or 'cas').strip().lower()
            self._json(JW.ahu_qr_start(mode=mode))
            return
        if path == '/api/jw/ahu_qr/cancel':
            self._json(JW.ahu_qr_cancel())
            return
        if path == '/api/jw/login':
            use_vpn = body.get('useWebvpn')
            if JW.school == 'hfut' and isinstance(use_vpn, bool):
                write_settings({'jw': {'webVpn': use_vpn}})
            u = str(body.get('username') or '').strip()
            p = str(body.get('password') or '')
            res = JW.login(
                username=u,
                password=p,
                captcha=str(body.get('captcha') or '').strip(),
                use_webvpn=(use_vpn if (JW.school == 'hfut' and isinstance(use_vpn, bool)) else None),
                force=bool(body.get('force')),
            )
            # 按当前学校写入各自独立的凭据文件，严禁跨校覆盖；
            # 安大无人工图形验证码二次提交流程，仅登录成功时落盘，避免滑块失败覆盖旧凭据
            if u and p:
                if JW.school == 'ahu' and res.get('ok'):
                    write_ahu_creds(u, p)
                elif JW.school == 'hfut' and (res.get('ok') or res.get('needCaptcha')):
                    write_creds(u, p)
            self._json(res)
            return
        if path == '/api/jw/timetable':
            use_vpn = body.get('useWebvpn')
            if JW.school == 'hfut' and isinstance(use_vpn, bool):
                write_settings({'jw': {'webVpn': use_vpn}})
                JW.set_use_webvpn(use_vpn)
            sem_raw = body.get('semesterId')
            try:
                sem_id = int(sem_raw) if sem_raw not in (None, '') else None
            except (TypeError, ValueError):
                sem_id = None
            res = JW.fetch_timetable(semester_id=sem_id, force=bool(body.get('force')))
            self._json(res)
            return
        if path == '/api/jw/exams':
            use_vpn = body.get('useWebvpn')
            if JW.school == 'hfut' and isinstance(use_vpn, bool):
                write_settings({'jw': {'webVpn': use_vpn}})
                JW.set_use_webvpn(use_vpn)
            self._json(JW.fetch_exams(force=bool(body.get('force'))))
            return
        if path == '/api/jw/profile':
            use_vpn = body.get('useWebvpn')
            if JW.school == 'hfut' and isinstance(use_vpn, bool):
                write_settings({'jw': {'webVpn': use_vpn}})
                JW.set_use_webvpn(use_vpn)
            self._json(JW.fetch_profile(force=bool(body.get('force'))))
            return
        if path == '/api/jw/program':
            use_vpn = body.get('useWebvpn')
            if JW.school == 'hfut' and isinstance(use_vpn, bool):
                write_settings({'jw': {'webVpn': use_vpn}})
                JW.set_use_webvpn(use_vpn)
            self._json(JW.fetch_program_summary(force=bool(body.get('force'))))
            return
        if path == '/api/jw/program/module':
            mid = str(body.get('moduleId') or '').strip()
            self._json(JW.get_program_module(mid))
            return
        if path == '/api/jw/webvpn':
            url = str(body.get('url') or '').strip()
            action = str(body.get('action') or 'auto').strip().lower()
            if not url:
                self._json({'ok': False, 'error': '请输入需要转换的链接'})
                return
            if action == 'decode' or (action == 'auto' and webvpn.is_webvpn_url(url)):
                result = webvpn.from_webvpn(url)
                mode = 'decoded'
            else:
                result = webvpn.to_webvpn(url)
                mode = 'encoded'
            self._json({'ok': True, 'mode': mode, 'input': url, 'output': result})
            return
        self._json({'ok': False, 'error': 'unknown jw endpoint'}, 404)

    def _cx_get(self, path: str):
        """学习通 GET 路由。签到是写操作，全在 POST 那边。"""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

        def one(name: str, default: str = '') -> str:
            return (q.get(name) or [default])[0]

        if path == '/api/cx/interactions':
            api = CX.signer.api
            items = CX_INTERACT.list_interactions(
                api, CX.signer.cached_raw_interactions(), allowed_types=(42, 43, 14, 11, 5))
            _maybe_schedule_auto_quiz(api, items)
            self._json({'ok': True, 'items': items})
            return

        if path == '/api/cx/pick':
            active_id = one('activeId').strip()
            if not active_id:
                self._json({'ok': False, 'state': 'error',
                            'picked': False, 'chosen': [], 'error': '缺少 activeId'})
                return
            self._json(CX_INTERACT.pick_attend(CX.signer.api, active_id))
            return

        if path == '/api/cx/interaction/detail':
            typ = cxapi._int(one('type', '0'), 0)
            active_id = one('activeId').strip()
            if not active_id:
                self._json({'ok': False, 'error': '缺少 activeId'})
                return
            api = CX.signer.api
            if typ == 42:
                self._json(CX_INTERACT.quiz_detail(api, active_id))
                return
            if typ == 43:
                self._json(CX_INTERACT.vote_detail(api, active_id))
                return
            if typ == 14:
                self._json(CX_INTERACT.questionnaire_detail(api, active_id))
                return
            if typ == 5:
                self._json(CX_INTERACT.topic_detail(api, active_id))
                return
            self._json({'ok': False, 'error': '该互动类型将在后续步骤支持'})
            return

        if path == '/api/cx/captcha/start':
            # 取一张滑块验证码：返回背景/拼图地址 + token/iv/ts，前端拖完再回来换 validate
            ref = one('referer') or 'https://mobilelearn.chaoxing.com/'
            try:
                data = cxapi.CxCaptcha().fetch(ref)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            if not data.get('ok'):
                self._json(data)
                return
            def _proxy(u: str) -> str:
                return '/api/cx/captcha/img?u=' + urllib.parse.quote(u, safe='') if u else ''
            data['bg'] = _proxy(data.get('bg') or '')
            data['slice'] = _proxy(data.get('slice') or '')
            self._json(data)
            return

        if path == '/api/cx/captcha/img':
            # 验证码图在 captcha-b.chaoxing.com，带 Referer 才给，走本地代理也避开前端跨域
            u = one('u')
            if not cxinteract._is_allowed_url(u, ('chaoxing.com', 'cldisk.com')):
                self._send(400, b'bad url', 'text/plain; charset=utf-8')
                return
            try:
                raw = yktcore.fetch_bytes(u, referer='https://captcha.chaoxing.com/',
                                          timeout=20)
            except Exception:                        # noqa: BLE001
                raw = None
            if not raw:
                self._send(502, b'no image', 'text/plain; charset=utf-8')
                return
            self._send(200, raw, 'image/png')
            return

        if path == '/api/cx/im/session':
            self._json(im_session())
            return

        if path == '/api/cx/im/status':
            self._json(CX_IM.status_payload())
            return

        if path == '/api/cx/state':
            out = CX.payload()
            # 账号被封期间前端要显示横幅并置灰按钮
            try:
                until = cxapi.blocked_until(getattr(CX.signer.api, 'block_path', None))
            except Exception:                        # noqa: BLE001
                until = 0.0
            out['blockedUntil'] = int(until * 1000) if until else 0
            out['blockedText'] = (
                '学习通账号受限，' + time.strftime('%m-%d %H:%M', time.localtime(until)) + ' 解除'
                if until else '')
            self._json(out)
            return

        if path == '/api/cx/accounts':
            self._json(_cx_accounts_payload())
            return

        if path == '/api/cx/qr/new':
            mode = one('mode') or 'normal'
            if mode == 'add':
                try:
                    store = cxapi.CxStore(
                        path=None, unique_id=CX_POOL.unique_id, persist=False)
                    api = cxapi.Cx(store=store,
                                   block_path=yktcore.CONFIG_DIR / 'cx-block-add.json')
                    data = api.login_qr_new()
                    with CX.lock:
                        _QR_ADD.update({'store': store, 'api': api,
                                        'uuid': data['uuid'], 'enc': data['enc'],
                                        'remark': one('remark')})
                    img = ''
                    if data.get('uuid'):
                        url = (cxapi.PASSPORT + '/createqr?'
                               + urllib.parse.urlencode({'uuid': data['uuid'],
                                                         'fid': '-1', 'type': '3'}))
                        try:
                            raw = yktcore.fetch_bytes(
                                url, referer=cxapi.PASSPORT + '/login',
                                cookie=api.cookie, timeout=20)
                            if raw:
                                img = ('data:image/png;base64,'
                                       + base64.b64encode(raw).decode('ascii'))
                        except Exception:                # noqa: BLE001
                            pass
                    self._json({'ok': bool(data.get('uuid')), 'uuid': data.get('uuid'),
                                'enc': data.get('enc'), 'img': img, 'mode': 'add'})
                except Exception as e:                  # noqa: BLE001
                    self._json({'ok': False, 'error': friendly_error(e)})
                return
            self._json({'ok': False, 'error': '仅支持 mode=add，普通扫码请使用 /api/cx/qr'})
            return

        if path == '/api/cx/qr':
            # 取一个二维码登录用的 uuid/enc。图由前端用 uuid 画，不依赖外链。
            try:
                # P1-2R：同样用临时 store，避免扫码登录把新账号写进旧账号文件
                _store_n = cxapi.CxStore(
                    path=None, unique_id=CX_POOL.unique_id, persist=False)
                _api_n = cxapi.Cx(
                    store=_store_n,
                    block_path=yktcore.CONFIG_DIR / 'cx-block-add.json')
                data = _api_n.login_qr_new()
                with CX.lock:
                    CX.qr_uuid = data['uuid']
                    CX.qr_enc = data['enc']
                    CX.qr_state = 'waiting'
                    CX.qr_msg = '等待扫码…'
                    CX.qr_born = time.time()
                    _QR_NORMAL.update({'store': _store_n, 'api': _api_n})
                if not data['uuid']:
                    self._json({'ok': False, 'error': '取二维码失败'})
                    return
                # 只回 uuid：图片让前端单独请求。合成一次返回看着省往返，
                # 实际是把 refreshQRCode(1.9s) 和 createqr(0.4s) 串起来等，
                # 用户感知反而更慢。
                self._json({'ok': True, 'uuid': data['uuid'], 'enc': data['enc']})
            except Exception as e:                   # noqa: BLE001
                with CX.lock:
                    CX.qr_state = 'error'
                    CX.qr_msg = friendly_error(e)
                self._json({'ok': False, 'error': friendly_error(e)})
            return

        if path == '/api/cx/qr/img':
            # createqr 直接给图片（270x270 PNG），前端拿 <img> 显示就行，
            # 不需要在浏览器里画二维码。带 Referer 才给，所以走本地代理。
            u = one('uuid')
            if not u:
                self._send(400, b'need uuid', 'text/plain; charset=utf-8')
                return
            url = (cxapi.PASSPORT + '/createqr?' +
                   urllib.parse.urlencode({'uuid': u, 'fid': '-1', 'type': '3'}))
            # 必须带上取码时的会话 cookie：createqr 用匿名会话会被服务端当成
            # 另一个会话，轮询那边立刻回「会话已失效」。
            # P1-1（2026-12-17 第三轮审查）：取码走的是 _QR_NORMAL 的临时 store，
            # 这里若还传 CX.signer.api.cookie，就是拿旧账号/空的会话去要图。
            with CX.lock:
                _qr_api = _QR_NORMAL.get('api')
            _qr_cookie = _qr_api.cookie if _qr_api is not None else CX.signer.api.cookie
            try:
                raw = yktcore.fetch_bytes(url, referer=cxapi.PASSPORT + '/login',
                                          cookie=_qr_cookie, timeout=20)
            except Exception:                        # noqa: BLE001
                raw = None
            if not raw:
                self._send(502, b'no image', 'text/plain; charset=utf-8')
                return
            self._send(200, raw, 'image/png')
            return

        if path == '/api/cx/qr/poll':
            # 前端每 2 秒问一次。扫码成功后就拉用户信息（拿 sc/cid）。
            mode = one('mode') or 'normal'
            if mode == 'add':
                with CX.lock:
                    api_add = _QR_ADD.get('api')
                    uid_add = str(_QR_ADD.get('uuid') or '')
                    enc_add = str(_QR_ADD.get('enc') or '')
                    remark_add = str(_QR_ADD.get('remark') or '')
                if api_add is None or not uid_add:
                    self._json({'ok': False, 'state': 'idle', 'message': '没有二维码'})
                    return
                try:
                    state, msg = api_add.login_qr_poll(uid_add, enc_add)
                except Exception as e:                  # noqa: BLE001
                    self._json({'ok': False, 'state': 'error',
                                'message': friendly_error(e)})
                    return
                if state == 'ok':
                    ok, msg = api_add.refresh_user()
                    if not ok:
                        self._json({'ok': False, 'state': 'fail', 'message': msg})
                        return
                    user_info = {'uid': api_add.uid, 'name': api_add.name,
                                 'school': api_add.school}
                    new_uid = CX_POOL.add_from_temp_store(
                        api_add.store, user_info, make_active=False)
                    if remark_add:
                        CX_POOL.rename(new_uid, remark_add)
                    try:
                        cxapi.clear_block(yktcore.CONFIG_DIR / 'cx-block-add.json')
                    except Exception:                # noqa: BLE001
                        pass
                    with CX.lock:
                        _QR_ADD.update({'store': None, 'api': None,
                                        'uuid': '', 'enc': '', 'remark': ''})
                    self._json({'ok': True, 'state': 'ok', 'uid': new_uid,
                                'message': '副账号已添加'})
                else:
                    self._json({'ok': False, 'state': state, 'message': msg})
                return
            with CX.lock:
                uid, enc = CX.qr_uuid, CX.qr_enc
            if not uid:
                self._json({'ok': False, 'state': 'idle', 'message': '没有二维码'})
                return
            try:
                # P1-2R：normal 模式从临时会话取 api，不要碰 CX.signer.api
                with CX.lock:
                    api_qr = _QR_NORMAL.get('api') or CX.signer.api
                state, msg = api_qr.login_qr_poll(uid, enc)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'state': 'error',
                            'message': friendly_error(e)})
                return
            with CX.lock:
                CX.qr_state = state
                CX.qr_msg = msg
                if state in ('ok', 'fail', 'expired'):
                    CX.qr_uuid = ''
            if state == 'ok':
                _switched = _cx_promote_login_if_needed(api_qr)
                with CX.lock:
                    _QR_NORMAL.clear()
                if _switched:
                    _reset_cx_runtime_for_switch()
                else:
                    CX_INTERACT.clear_cache()
                    CX_IM.notify_login_changed()
            self._json({'ok': state == 'ok', 'state': state, 'message': msg,
                        'loggedIn': CX.logged_in,
                        'profile': CX.signer.profile() if CX.logged_in else {}})
            return

        if path == '/api/cx/courses':
            # 返回已登录学习通的课程清单，供「按课程定制签到策略」下拉选择。
            # 未激活的班不一定在 backclazzdata 里，所以再合并班级群签到出现过的课程。
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            force = '1' in (qs.get('force') or [])
            rows = []
            seen_ids = set()
            if CX.logged_in:
                try:
                    for c in (CX.signer.api.courses(include_rest=True, force=force) or []):
                        cid = str(c.get('courseId') or '').strip()
                        if cid and cid not in seen_ids:
                            seen_ids.add(cid)
                            rows.append({
                                'courseId': cid,
                                'name': str(c.get('name') or cid).strip(),
                                'teacher': str(c.get('teacher') or '').strip(),
                                'inactive': bool(c.get('inactive')),
                            })
                except Exception:                    # noqa: BLE001
                    pass
                for c in (getattr(CX.signer, 'extra_courses', None) or []):
                    cid = str(c.get('courseId') or '').strip()
                    if cid and cid not in seen_ids:
                        seen_ids.add(cid)
                        rows.append({
                            'courseId': cid,
                            'name': str(c.get('name') or cid).strip(),
                            'teacher': '',
                            'inactive': False,
                        })
                # 班级群签到里出现过的课程（课程中心/未激活列表都不一定有）
                try:
                    for it in list(cxsign._CHAT_SIGNS):
                        cid = str(it.get('courseId') or '').strip()
                        nm = str(it.get('courseName') or '').strip()
                        if cid and nm and cid not in seen_ids:
                            seen_ids.add(cid)
                            rows.append({
                                'courseId': cid,
                                'name': nm,
                                'teacher': '',
                                'inactive': False,
                                'from': 'chat',
                            })
                except Exception:                    # noqa: BLE001
                    pass
            # 雨课堂课堂也纳入策略下拉（按雨课堂 courseId 匹配，标「雨课堂」）。
            # 放在 CX.logged_in 外层：只登录雨课堂、没登学习通时也要能选；
            # 同时合并历史缓存（ykt-courses.json），下课后也能提前配置策略。
            try:
                with YKT.lock:
                    ykt_courses = [dict(r) for r in (YKT.lessons or [])]
                for r in ykt_courses:
                    cid = str(r.get('courseId') or '').strip()
                    nm = str(r.get('courseName') or r.get('name') or '').strip()
                    if cid and nm and cid not in seen_ids:
                        seen_ids.add(cid)
                        rows.append({'courseId': cid, 'name': nm, 'teacher': '',
                                     'inactive': False, 'from': 'ykt'})
                for cid, nm in (YKT.ykt.known_courses() or {}).items():
                    cid = str(cid or '').strip()
                    nm = str(nm or '').strip()
                    if cid and nm and cid not in seen_ids:
                        seen_ids.add(cid)
                        rows.append({'courseId': cid, 'name': nm, 'teacher': '',
                                     'inactive': False, 'from': 'ykt'})
            except Exception:                        # noqa: BLE001
                pass
            # 教务课表里的课程也纳入策略下拉（哪怕还没在学习通/雨课堂开课，也能提前按课名设延迟或仅提醒）
            try:
                existing_names = {jwschedule.normalize_course_name(r.get('name') or '')
                                  for r in rows if r.get('name')}
                jw_data = JW.cached_payload(cached=True)
                for c in (jw_data.get('courses') or []):
                    nm = str(c.get('name') or '').strip()
                    norm = jwschedule.normalize_course_name(nm)
                    if not nm or not norm or norm in existing_names:
                        continue
                    cid = f'jw:{norm}'
                    if cid in seen_ids:
                        continue
                    seen_ids.add(cid)
                    existing_names.add(norm)
                    rows.append({
                        'courseId': cid,
                        'name': nm,
                        'teacher': str(c.get('teachers') or '').strip(),
                        'inactive': False,
                        'from': 'jw',
                    })
            except Exception:                        # noqa: BLE001
                pass
            self._json({'ok': True, 'courses': rows})
            return

        if path == '/api/cx/face':
            uid = str(CX.signer.api.uid or '')
            fp = Path(cxapi.local_face_path(uid))
            saved = cxapi.has_local_face(uid)
            if one('img') == '1':
                if not saved:
                    self._send(404, b'no local face', 'text/plain; charset=utf-8')
                    return
                try:
                    self._send(200, fp.read_bytes(), 'image/jpeg')
                except OSError:
                    self._send(500, b'read error', 'text/plain; charset=utf-8')
                return
            size = 0
            updated = ''
            if saved:
                try:
                    st = fp.stat()
                    size = int(st.st_size)
                    updated = time.strftime('%m-%d %H:%M', time.localtime(st.st_mtime))
                except OSError:
                    pass
            self._json({'ok': True, 'saved': saved, 'size': size, 'updatedAt': updated})
            return

        if path == '/api/cx/place/search':
            # 设置页「输入地名找坐标」：腾讯 WebService 搜索，key 用用户自己配的
            kw = one('kw').strip()
            if not kw:
                self._json({'ok': False, 'error': '要关键词'})
                return
            cx_cfg = read_settings()['cx']
            key = str(cx_cfg.get('mapKey') or '')
            city = one('city') or str(cx_cfg.get('mapCity') or '')
            try:
                import cxgeo
                items, err = cxgeo.search(kw, key, region=city)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            self._json({'ok': False, 'error': err} if err
                       else {'ok': True, 'places': items})
            return

        if path == '/api/cx/place/suggest':
            # 设置页输入框的联想：边打字边给候选，走腾讯 suggestion 接口
            kw = one('kw').strip()
            cx_cfg = read_settings()['cx']
            key = str(cx_cfg.get('mapKey') or '')
            city = one('city') or str(cx_cfg.get('mapCity') or '')
            if not kw:
                self._json({'ok': True, 'places': []})
                return
            try:
                import cxgeo
                items, err = cxgeo.suggest(kw, key, region=city, limit=6)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e), 'places': []})
                return
            self._json({'ok': False, 'error': err, 'places': []} if err
                       else {'ok': True, 'places': items})
            return

        if path == '/api/cx/scan':
            # 只读地扫一遍课程活动。放 GET 是因为它不改服务端状态。
            # fast=1：先返回已激活课程的结果，未激活的放后台补扫。
            self._json(CX.scan(force=(one('force') != '0'),
                               fast=(one('fast') == '1')))
            return

        self._json({'error': 'unknown endpoint'}, 404)

    def _cx_post(self, path: str):
        body = self._body()

        if path == '/api/cx/interaction/submit':
            typ = cxapi._int(body.get('type'), 0)
            active_id = str(body.get('activeId') or '').strip()
            course_id = str(body.get('courseId') or '').strip()
            class_id = str(body.get('classId') or '').strip()
            answers = body.get('answers')
            if not active_id or not isinstance(answers, dict):
                self._json({'ok': False, 'msg': '参数不完整'})
                return
            api = CX.signer.api
            if typ == 42:
                res = CX_INTERACT.quiz_submit(
                    api, course_id, class_id, active_id, answers)
                if res.get('ok'):
                    _cancel_auto_quiz(getattr(api, 'uid', ''), active_id)
                self._json(res)
                return
            if typ == 43:
                if not answers:
                    self._json({'ok': False, 'msg': '请选择投票选项'})
                    return
                qid = next(iter(answers))
                opt = answers.get(qid)
                if isinstance(opt, list):
                    opt = opt[0] if opt else ''
                self._json(CX_INTERACT.vote_submit(
                    api, course_id, class_id, active_id,
                    str(qid), str(opt or '')))
                return
            if typ == 14:
                self._json(CX_INTERACT.questionnaire_submit(
                    api, course_id, class_id, active_id, answers))
                return
            if typ == 5:
                reply_txt = str(answers.get('reply') or '').strip()
                self._json(CX_INTERACT.topic_reply(
                    api, course_id, class_id, active_id, reply_txt))
                return
            self._json({'ok': False, 'msg': '该互动类型将在后续步骤支持'})
            return

        if path == '/api/cx/accounts':
            action = str(body.get('action') or '').strip()
            if action == 'switch':
                uid = str(body.get('uid') or '').strip()
                if not any(str(a.get('uid') or '') == uid
                           for a in (CX_POOL.list_accounts().get('accounts') or [])):
                    self._json({'ok': False, 'error': '账号不存在'})
                    return
                if CX_POOL.active_uid() == uid:
                    self._json({'ok': True})
                    return
                # P1-1（2026-12-17 审查）：顺序必须先是 set_active 再 reset。
                # _reset_cx_runtime_for_switch 里会 CX_IM.notify_login_changed()，
                # 那一刻 im 线程读 CX.signer 拿到的必须是**新账号**；反过来写的话
                # IM 按旧号重连、旧号群消息又因 account_uid != active_uid 被丢弃，
                # 新号秒签静默失效。
                CX_POOL.set_active(uid)
                _reset_cx_runtime_for_switch()
                self._json({'ok': True})
                return
            if action == 'rename':
                uid = str(body.get('uid') or '').strip()
                remark = str(body.get('remark') or '').strip()
                if not CX_POOL.rename(uid, remark):
                    self._json({'ok': False, 'error': '账号不存在'})
                    return
                self._json({'ok': True})
                return
            if action == 'remove':
                uid = str(body.get('uid') or '').strip()
                old_active = CX_POOL.active_uid()
                if not CX_POOL.remove(uid):
                    self._json({'ok': False, 'error': '账号不存在'})
                    return
                _cancel_all_auto_quiz(uid)
                CX_INTERACT.clear_cache(uid)
                if old_active == uid:
                    _reset_cx_runtime_for_switch()
                self._json({'ok': True})
                return
            if action == 'add':
                phone = str(body.get('phone') or '').strip()
                pwd = str(body.get('password') or '')
                remark = str(body.get('remark') or '').strip()
                if not phone or not pwd:
                    self._json({'ok': False, 'error': '要手机号和密码'})
                    return
                try:
                    store = cxapi.CxStore(
                        path=None, unique_id=CX_POOL.unique_id, persist=False)
                    api_add = cxapi.Cx(
                        store=store,
                        block_path=yktcore.CONFIG_DIR / 'cx-block-add.json')
                    ok, msg = api_add.login_by_password(phone, pwd)
                    if not ok:
                        self._json({'ok': False, 'error': msg})
                        return
                    ok, msg = api_add.refresh_user()
                    if not ok:
                        self._json({'ok': False, 'error': msg})
                        return
                    user_info = {'uid': api_add.uid, 'name': api_add.name,
                                 'school': api_add.school}
                    new_uid = CX_POOL.add_from_temp_store(
                        store, user_info, make_active=False)
                    if remark:
                        CX_POOL.rename(new_uid, remark)
                    try:
                        cxapi.clear_block(yktcore.CONFIG_DIR / 'cx-block-add.json')
                    except Exception:                # noqa: BLE001
                        pass
                except Exception as e:                  # noqa: BLE001
                    self._json({'ok': False, 'error': friendly_error(e)})
                    return
                self._json({'ok': True, 'uid': new_uid})
                return
            self._json({'ok': False, 'error': '未知操作'})
            return

        if path == '/api/cx/accounts/refresh':
            for a in (CX_POOL.list_accounts().get('accounts') or []):
                uid = str(a.get('uid') or '')
                slot = CX_POOL.get(uid)
                if slot is None:
                    CX_POOL.set_status(uid, 'expired')
                    continue
                try:
                    ok, _msg = slot.api.refresh_user()
                except Exception:                       # noqa: BLE001
                    ok = False
                CX_POOL.set_status(uid, 'ok' if ok else 'expired')
            self._json(_cx_accounts_payload())
            return

        if path == '/api/cx/login':
            phone = str(body.get('phone') or '').strip()
            pwd = str(body.get('password') or '')
            if not phone or not pwd:
                self._json({'ok': False, 'error': '要手机号和密码'})
                return
            # P1-2R（2026-12-17 第二轮审查）：**一律**用临时 store 登录。
            # login_by_password 内部的 _absorb_cookies() / refresh_user() 会在
            # promote 之前就把 cookie 和 user 写进 self.store —— 若用 CX.signer.api，
            # 那是当前活跃账号的文件，新账号凭据会直接覆写旧账号（并污染内存槽位）。
            # 只有临时 store（persist=False）能保证「登录期间不碰任何账号文件」。
            try:
                store = cxapi.CxStore(
                    path=None, unique_id=CX_POOL.unique_id, persist=False)
                api_login = cxapi.Cx(
                    store=store,
                    block_path=yktcore.CONFIG_DIR / 'cx-block-add.json')
                ok, msg = api_login.login_by_password(phone, pwd)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            with CX.lock:
                CX.error = '' if ok else msg
            if ok:
                # 记住手机号+密码：以后 cookie 过期（包括覆盖安装后）自动重登，
                # 不用再手输。存法与教务、校园卡一致（Windows DPAPI / 安卓原样）。
                try:
                    cxapi.CxStore().save_creds(phone, pwd)
                except Exception:                # noqa: BLE001
                    pass
                CX_IM.notify_login_changed()
                if _cx_promote_login_if_needed(api_login):
                    # 换了账号：旧号的 AUTOSIGN 追踪、群聊池、IM 去重游标都要清。
                    # 该函数内部已经调过 CX_INTERACT.clear_cache() 与
                    # CX_IM.notify_login_changed()，这里不再重复触发。
                    _reset_cx_runtime_for_switch()
                else:
                    CX_INTERACT.clear_cache()
                    CX_IM.notify_login_changed()
            self._json({'ok': ok, 'error': '' if ok else msg,
                        'profile': CX.signer.profile() if ok else {}})
            return

        if path == '/api/cx/logout':
            try:
                CX.signer.api.logout()
            except Exception:                        # noqa: BLE001
                pass
            # 主动退出 = 明确不想再自动登录，顺手把记住的密码删掉
            try:
                cxapi.CxStore().clear_creds()
            except Exception:                        # noqa: BLE001
                pass
            with CX.lock:
                CX.qr_uuid = CX.qr_enc = ''
                CX.qr_state = 'idle'
                # 登出时把临时扫码会话一并丢掉，避免残留旧 store
                _QR_NORMAL.clear()
            _cancel_all_auto_quiz()
            CX_INTERACT.clear_cache()
            CX_IM.notify_login_changed()
            self._json({'ok': True})
            return

        if path == '/api/cx/im/reconnect':
            CX_IM.notify_login_changed()
            self._json(CX_IM.status_payload())
            return

        if path == '/api/cx/scan':
            out = CX.scan(force=bool(body.get('force', True)),
                          fast=bool(body.get('fast', False)))
            try:
                until = cxapi.blocked_until(getattr(CX.signer.api, 'block_path', None))
            except Exception:                        # noqa: BLE001
                until = 0.0
            out['blockedUntil'] = int(until * 1000) if until else 0
            if until:
                out['blockedText'] = ('学习通账号受限，'
                                      + time.strftime('%m-%d %H:%M', time.localtime(until))
                                      + ' 解除')
            self._json(out)
            return

        if path == '/api/cx/sign':
            item = body.get('item') or {}
            if not isinstance(item, dict) or not item.get('activeId'):
                self._json({'ok': False, 'error': '缺少签到项'})
                return
            enc_arg = str(body.get('enc') or '')
            code_arg = str(body.get('code') or '')
            qr_note = ''
            # 群聊里拿到的活动只给了 activeId：签到类型（普通/二维码/手势/位置/
            # 签到码）得问一次活动详情。cxsign 内部对"课程中心扫出来的"项会自己
            # 补，但这条路进来的项没有 signType，先在这儿补齐再走同一套分支。
            if not str(item.get('signType') or ''):
                try:
                    info = CX.signer.api.active_info(str(item.get('activeId') or ''))
                    other = info.get('otherId')
                    if other is not None:
                        st = cxapi.SIGN_TYPES.get(cxapi._int(other), 'normal')
                        item = dict(item, signType=st)
                        if not item.get('url'):
                            item['url'] = str(info.get('url') or '')
                        if not item.get('courseId'):
                            item['courseId'] = str(info.get('courseId') or '')
                        if not item.get('name'):
                            item['name'] = str(info.get('name') or '')
                        yktcore.log(f'[学习通] 群聊活动 {item.get("activeId")} 判定为 {st}')
                except Exception as e:               # noqa: BLE001
                    yktcore.log(f'[学习通] 群聊活动补类型失败：{e}')
            # 手动点签到：快速截码 2 轮（~2.5s 响应），抓不到迅速弹选码框不卡手；
            # 后台自动签到守护走 tries=3 + 延迟复试，覆盖 HLS 10s+ 延迟窗口。
            if str(item.get('signType') or '') == 'qrcode' and not enc_arg:
                grab = grab_cx_qr_from_ppt(
                    course_name=str(item.get('courseName') or ''), tries=2)
                if grab.get('ok'):
                    try:
                        qr_data, qr_err = CX.signer.parse_qr(grab['urls'][0])
                    except Exception as e:           # noqa: BLE001
                        qr_data, qr_err = {}, friendly_error(e)
                    if qr_err:
                        qr_note = '画面里的码解析失败：' + qr_err
                    else:
                        # 纯本地字符串比对二维码 URL 里的 id 与当前活动 activeId（零网络请求，绝不触发 enc 轮换）
                        aid_in_qr = str(qr_data.get('activeId') or '')
                        if aid_in_qr and aid_in_qr != str(item.get('activeId') or ''):
                            qr_note = f'画面里的码属于另一场签到（{aid_in_qr}），未提交'
                        else:
                            enc_arg = str(qr_data.get('enc') or '')
                            code_arg = code_arg or str(qr_data.get('code') or '')
                            qr_note = 'ok'
                else:
                    qr_note = grab.get('note') or '画面里没找到二维码'
            # 第一层：这门课签过的坐标直接用（前端不必每次传）
            mem = {}
            try:
                mem = (read_settings()['cx'].get('locationMemory') or {}).get(
                    str(item.get('courseId') or '')) or {}
            except Exception:                        # noqa: BLE001
                mem = {}
            body_lat = _num(body.get('lat'))
            body_lng = _num(body.get('lng'))
            # 现场捕获的人脸图（dataURL / base64）：落临时文件交给 signer，签完删掉；
            # 若用户勾选了 saveFace，同时存为 .config/cx-face.jpg 供后续复用。
            face_tmp = ''
            face_b64 = str(body.get('faceImage') or '').strip()
            if face_b64:
                try:
                    raw_b64 = face_b64.split(',', 1)[1] if ',' in face_b64 else face_b64
                    face_raw = base64.b64decode(raw_b64)
                    if not face_raw:
                        raise ValueError('空的图片数据')
                    fd, face_tmp = tempfile.mkstemp(prefix='cx-face-', suffix='.jpg')
                    os.close(fd)
                    with open(face_tmp, 'wb') as ff:
                        ff.write(face_raw)
                    if body.get('saveFace'):
                        cxapi.save_local_face(face_raw, str(CX.signer.api.uid or ''))
                except Exception as e:               # noqa: BLE001
                    if face_tmp:
                        try:
                            os.remove(face_tmp)
                        except OSError:
                            pass
                    self._json({'ok': False, 'error': f'人脸图片解析失败：{friendly_error(e)}'})
                    return
            # 现场拍摄/选择的普通照片（photoImage base64）
            photo_tmp = ''
            photo_b64 = str(body.get('photoImage') or '').strip()
            if photo_b64:
                try:
                    raw_pb64 = photo_b64.split(',', 1)[1] if ',' in photo_b64 else photo_b64
                    photo_raw = base64.b64decode(raw_pb64)
                    if not photo_raw:
                        raise ValueError('空的照片数据')
                    fd, photo_tmp = tempfile.mkstemp(prefix='cx-photo-', suffix='.jpg')
                    os.close(fd)
                    with open(photo_tmp, 'wb') as pf:
                        pf.write(photo_raw)
                except Exception as e:               # noqa: BLE001
                    if photo_tmp:
                        try:
                            os.remove(photo_tmp)
                        except OSError:
                            pass
                    self._json({'ok': False, 'error': f'照片解析失败：{friendly_error(e)}'})
                    return
            try:
                CX.sync_location()
                res = CX.signer.sign(
                    item,
                    pattern=str(body.get('pattern') or ''),
                    code=code_arg,
                    enc=enc_arg,
                    enc2=str(body.get('enc2') or ''),
                    address=str(body.get('address') or mem.get('address') or ''),
                    lat=body_lat if body_lat is not None else mem.get('lat'),
                    lng=body_lng if body_lng is not None else mem.get('lng'),
                    validate=str(body.get('validate') or ''),
                    photo_path=photo_tmp or str(body.get('photo') or ''),
                    face_path=face_tmp,
                    with_face=bool(body.get('face') or face_tmp),
                    # 默认自动探测；只有弹层里手填坐标那次显式传 probe=false
                    probe=body.get('probe') is not False,
                    # 用户手动点的签到：永远允许探测，不受自动路径的冷却限制
                    trigger='manual',
                )
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            finally:
                for tmp_f in (face_tmp, photo_tmp):
                    if tmp_f:
                        try:
                            os.remove(tmp_f)
                        except OSError:
                            pass
            # 签成功就把这次用的坐标记到课程名下，下次第一层直接命中
            if res.get('ok') and res.get('usedLocation'):
                key = str(item.get('courseId') or '')
                if key:
                    try:
                        write_settings({'cx': {'locationMemory': {
                            key: dict(res['usedLocation'])}}})
                    except Exception:                # noqa: BLE001
                        pass
            if qr_note:
                res['qrNote'] = qr_note
                res['autoQr'] = (qr_note == 'ok')
                if qr_note != 'ok' and not res.get('ok'):
                    res['detail'] = ((res.get('detail') or '')
                                     + ' · ' + qr_note).strip(' ·')
            if res.get('ok'):
                AUTOSIGN.mark_resolved(
                    'cx', str(item.get('activeId') or ''),
                    detail=res.get('detail') or '手动签到成功',
                    count_signed=False,
                )
                try:
                    AUTOSIGN.record_manual_signin(
                        'cx', str(item.get('activeId') or ''),
                        str(item.get('courseName') or item.get('name') or ''),
                        str(res.get('detail') or '手动签到成功'),
                    )
                except Exception:                    # noqa: BLE001
                    pass
                fanout_flag = body.get('fanout')
                if fanout_flag is not False:
                    f_uids = body.get('fanoutUids')
                    _trigger_cx_fanout(
                        str(CX.signer.api.uid or ''),
                        item,
                        {
                            'pattern': str(body.get('pattern') or ''),
                            'code': code_arg,
                            'enc': enc_arg,
                            'enc2': str(body.get('enc2') or ''),
                            'address': str(body.get('address') or mem.get('address') or ''),
                            'lat': body_lat if body_lat is not None else mem.get('lat'),
                            'lng': body_lng if body_lng is not None else mem.get('lng'),
                        },
                        res,
                        target_uids=f_uids if isinstance(f_uids, list) else None,
                        force=(fanout_flag is True),
                    )
            self._json(res)
            return

        if path == '/api/cx/face':
            action = str(body.get('action') or '').strip()
            uid = str(CX.signer.api.uid or '')
            if action == 'clear':
                removed = cxapi.clear_local_face(uid)
                self._json({'ok': True, 'saved': False, 'removed': removed})
                return
            b64 = str(body.get('image') or '').strip()
            if not b64:
                self._json({'ok': False, 'error': '缺少图片数据'})
                return
            try:
                raw_b64 = b64.split(',', 1)[1] if ',' in b64 else b64
                raw = base64.b64decode(raw_b64)
                if not raw:
                    raise ValueError('空的图片数据')
                cxapi.save_local_face(raw, uid)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            self._json({'ok': True, 'saved': True})
            return

        if path == '/api/cx/sign_all':
            try:
                CX.sync_location()
                res = CX.signer.sign_all_auto(
                    address=str(body.get('address') or ''),
                    lat=_num(body.get('lat')), lng=_num(body.get('lng')))
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            for row in (res.get('done') or []):
                try:
                    AUTOSIGN.record_manual_signin(
                        'cx', str(row.get('activeId') or ''),
                        str(row.get('courseName') or row.get('name') or ''),
                        str(row.get('detail') or '签到成功'),
                        trigger='一键签到',
                    )
                except Exception:                    # noqa: BLE001
                    pass
            self._json({'ok': True, **res})
            return

        if path == '/api/cx/im/events':
            # 前端环信 Web SDK 收到的群消息，把里头的签到活动交过来。
            # 群消息只能由客户端 SDK 拿（REST 没有历史消息接口），所以这条路
            # 是「群聊签到」唯一的数据来源。同时触发后端 IM 秒签队列。
            items = body.get('items')
            if not isinstance(items, list):
                self._json({'ok': False, 'error': 'items 要数组'})
                return
            realtime = bool(body.get('realtime', True))
            # P1-4：前端推来的消息属于「当前活跃账号」，显式标记归属
            _cur_uid = str(getattr(CX.signer.api, 'uid', '') or '')
            added = cxsign.set_chat_signs(items, account_uid=_cur_uid)
            queued = AUTOSIGN.on_im_events(items, realtime=realtime)
            if added:
                yktcore.log(f'[群聊] 收到 {added} 条新活动（共 {len(cxsign._CHAT_SIGNS)} 条，入秒签队 {queued} 条）')
            self._json({'ok': True, 'added': added, 'queued': queued,
                        'total': len(cxsign._CHAT_SIGNS)})
            return

        if path == '/api/cx/captcha/verify':
            x = body.get('x')
            token = str(body.get('token') or '')
            iv = str(body.get('iv') or '')
            ts = int(body.get('ts') or 0)
            ref = str(body.get('referer') or 'https://mobilelearn.chaoxing.com/')
            if x is None or not token:
                self._json({'ok': False, 'error': '缺少 x 或 token'})
                return
            try:
                val, err = cxapi.CxCaptcha().submit(float(x), token, ref, iv=iv, ts=ts)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            self._json({'ok': bool(val), 'validate': val, 'error': err})
            return

        if path == '/api/cx/chat/scan':
            # 群聊里的签到通知（环信 IM）。课程中心不收录的班只有这条路能看到。
            # 只做"刷新一次最近消息"，不是常驻监听。
            im = (CX.signer.api.store.get_user() or {}).get('imAccount') or {}
            user = str(im.get('userName') or '')
            pwd = str(im.get('password') or '')
            if not user or not pwd:
                self._json({'ok': False, 'error': '没有 IM 账号：在学习通里重新登录一次即可'})
                return
            try:
                tok, err = cxchat.login(user, pwd)
                if err:
                    self._json({'ok': False, 'error': err})
                    return
                groups = cxchat.joined_groups(tok, user)
                limit = int(body.get('limit') or 20)
                acts: list = []
                for g in groups[:int(body.get('groups') or 30)]:
                    try:
                        msgs = cxchat.group_messages(tok, g['groupId'], limit=limit)
                    except Exception:                # noqa: BLE001
                        continue
                    for a in cxchat.activities_from_messages(msgs):
                        a['groupName'] = g.get('name') or ''
                        acts.append(a)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            self._json({'ok': True, 'groups': len(groups), 'items': acts,
                        'at': int(time.time())})
            return

        if path == '/api/cx/qr_image':
            # 从一张图里读学习通签到码。桌面版可以直接截屏/存图，安卓可以截屏后
            # 分享/粘贴进来 —— 没有直播流的学校靠这条也能免手抄。
            b64 = str(body.get('image') or '')
            local = str(body.get('path') or '')
            raw = b''
            try:
                if b64:
                    if ',' in b64:
                        b64 = b64.split(',', 1)[1]
                    raw = base64.b64decode(b64)
                elif local:
                    raw = Path(local).read_bytes()
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            if not raw:
                self._json({'ok': False, 'error': '没有图片'})
                return
            if not yktqr.decoder_available():
                self._json({'ok': False,
                            'error': '这台设备上没有可用的二维码解码器'
                                     '（桌面需要 opencv-python-headless，安卓随包自带）'})
                return
            codes = yktqr.decode_bytes(raw)
            cx_codes = yktqr.pick_cx(codes)
            if not cx_codes:
                self._json({'ok': False, 'error': '图里没找到学习通签到码',
                            'codes': codes[:3]})
                return
            try:
                data, err = CX.signer.parse_qr(cx_codes[0])
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            self._json({'ok': not err, 'data': data, 'error': err,
                        'code': cx_codes[0]})
            return

        if path == '/api/cx/qr_parse':
            text = str(body.get('text') or '')
            if not text:
                self._json({'ok': False, 'error': '没有二维码内容'})
                return
            try:
                data, err = CX.signer.parse_qr(text)
            except Exception as e:                   # noqa: BLE001
                self._json({'ok': False, 'error': friendly_error(e)})
                return
            self._json({'ok': not err, 'data': data, 'error': err})
            return

        self._json({'error': 'unknown endpoint'}, 404)

    # ------------------------------------------------------ 雨课堂 GET 路由
    def _ykt_get(self, path: str):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)

        def one(name: str, default: str = '') -> str:
            return (q.get(name) or [default])[0]

        if path == '/api/ykt/accounts':
            pri = YKT.primary_summary()
            self._json({'ok': True,
                        'primary': pri,
                        'accounts': YKT.pool.list(exclude_user_id=pri.get('userId') or ''),
                        'max': yktpool.MAX_ACCOUNTS})
            return

        if path == '/api/ykt/applogin/page':
            # 人机验证页：内嵌 TCaptcha，滑完 POST 回 /applogin/callback
            html = yktapplogin.captcha_html('/api/ykt/applogin/callback')
            self._send(200, html.encode('utf-8'), 'text/html; charset=utf-8')
            return

        # 人机验证流程的进度查询。只读，走 GET。
        # 之前只注册在 _ykt_post 里，而前端 appPoll() 用 api() 不带 body 调用 → 发的是
        # GET → 落到这里 404（api() 拿到 !r.ok 直接 throw，而那处 .then 没有 .catch），
        # 于是「验证完不回填页面」：state 从来没被读到过一次，iframe 里的验证页只能干等。
        # 端点同时保留 POST 分支做兼容，但真正的修复是这里必须有。
        if path == '/api/ykt/applogin/state':
            self._json(APPLOGIN.payload())
            return

        if path == '/api/ykt/state':
            self._json(YKT.payload())
            return

        # 扫码登录已删除：实测扫码只能拿 web 凭据，而 App 登录一次就能同时
        # 走 App 与网页两套接口（on-lesson 两种头都 200）。同一个账号
        # 只保留一套登录态，留着扫码只会把 App 身份顶掉。

        if path == '/api/ykt/qrframe':
            # 手动/调试用：从正在播的画面里读一次码
            self._json(qr_from_relay(tries=4))
            return

        if path == '/api/ykt/live_qr':
            # 路线 ② 辅助：从正在播的 PPT 画面里截取并放大二维码区域，
            # 供用户用手机官方 App 对屏直扫（绝不向雨课堂提交 qr-code/verify）。
            course_name = one('course')
            force = one('force') in ('1', 'true', 'yes')
            try:
                since = int(one('since') or 0)
            except ValueError:
                since = 0
            frame = b''
            seq = 0
            active_flv = STREAM_HUB.active_channel_url('ppt')
            live_active = bool(PPT_RELAY.running or active_flv or LIVE_QR_WATCHER.snapshot().get('activeCount'))
            if PPT_RELAY.running:
                cur_seq = int(PPT_RELAY.snapshot().get('seq') or 0)
                if since > 0 and cur_seq == since and not force:
                    self._json({'ok': True, 'unchanged': True, 'seq': cur_seq})
                    return
                seq, frame, _at = PPT_RELAY.wait_frame(0, timeout=1.0)
                frame = frame or b''
            if not frame:
                w_seq, w_frame, _w_at = LIVE_QR_WATCHER.latest_frame(max_age=2.5)
                if w_frame:
                    if since > 0 and w_seq == since and not force:
                        self._json({'ok': True, 'unchanged': True, 'seq': w_seq})
                        return
                    seq, frame = w_seq, w_frame
            if not frame and (force or active_flv) and _is_campus_live_reachable():
                src = active_flv
                if not src:
                    rtmp_url, hls_url = _resolve_ppt_for_course(course_name)
                    src = rtmp_url or hls_url
                if src and STREAM_HUB.has_ffmpeg():
                    now_g = time.time()
                    with _LIVE_QR_GRAB_LOCK:
                        cached_ok = (
                            not force
                            and _LIVE_QR_GRAB_CACHE['src'] == src
                            and _LIVE_QR_GRAB_CACHE['frame']
                            and (now_g - float(_LIVE_QR_GRAB_CACHE['at'] or 0.0)) < 1.2
                        )
                        if cached_ok:
                            seq = int(_LIVE_QR_GRAB_CACHE['seq'])
                            frame = _LIVE_QR_GRAB_CACHE['frame']
                    if not frame:
                        grabbed = STREAM_HUB.grab_frame(src, timeout=4.5) or b''
                        if grabbed:
                            with _LIVE_QR_GRAB_LOCK:
                                _LIVE_QR_GRAB_CACHE['seq'] = int(_LIVE_QR_GRAB_CACHE['seq']) + 1
                                _LIVE_QR_GRAB_CACHE['src'] = src
                                _LIVE_QR_GRAB_CACHE['frame'] = grabbed
                                _LIVE_QR_GRAB_CACHE['at'] = time.time()
                                seq = int(_LIVE_QR_GRAB_CACHE['seq'])
                            frame = grabbed
                    elif since > 0 and seq == since and not force:
                        self._json({'ok': True, 'unchanged': True, 'seq': seq})
                        return
            if not frame:
                self._json({
                    'ok': True, 'found': False, 'cropped': False,
                    'relayStopped': not live_active,
                    'dataUrl': '', 'seq': seq,
                    'at': time.strftime('%H:%M:%S'),
                    'note': 'PPT 直播画面暂未出帧，请稍后重试' if live_active else 'PPT 直播画面未开启，请先点击开始播放 PPT 画面',
                })
                return
            got = yktqr.crop_qr_from_frame(frame, hosts=yktqr.YKT_HOSTS, label='雨课堂')
            img_raw = got.get('image') or b''
            mime = got.get('mime') or 'image/jpeg'
            data_url = (f'data:{mime};base64,' + base64.b64encode(img_raw).decode('ascii')) if img_raw else ''
            self._json({
                'ok': True,
                'found': bool(got.get('found')),
                'cropped': bool(got.get('cropped')),
                'dataUrl': data_url,
                'seq': seq,
                'at': time.strftime('%H:%M:%S'),
                'note': str(got.get('note') or ''),
            })
            return

        if path == '/api/ykt/img':
            # 课件页/二维码图片是七牛上的外链，走本地代理避开前端跨域/防盗链
            url = one('u')
            if not url:
                self._send(400, b'no url', 'text/plain; charset=utf-8')
                return
            data = YKT.ykt.download(url, referer=yktcore.SERVER + '/')
            if not data:
                yktcore.log(f'[课件] 下载失败 {url[:120]}')
                self._send(404, b'download failed', 'text/plain; charset=utf-8')
                return
            # 按魔数给类型：七牛上课件页基本是 jpeg，早先写死 image/png
            # 虽然浏览器多半能认出，但严格模式/懒加载下会当成坏图。
            if data[:3] == b'\xff\xd8\xff':
                ctype = 'image/jpeg'
            elif data[:8] == b'\x89PNG\r\n\x1a\n':
                ctype = 'image/png'
            elif data[:4] == b'RIFF':
                ctype = 'image/webp'
            else:
                ctype = 'application/octet-stream'
            self._send(200, data, ctype)
            return

        if path == '/api/ykt/profile':
            try:
                user = YKT.ykt.profile() if YKT.logged_in else {}
            except Exception as e:               # noqa: BLE001
                self._json({'ok': False, 'error': str(e), 'user': {}})
                return
            self._json({'ok': bool(user.get('name')), 'user': user})
            return

        if path == '/api/ykt/lessons':
            if not YKT.logged_in:
                self._json({'ok': False, 'error': '未登录'}, 401)
                return
            YKT.refresh()
            self._json({'ok': not YKT.error, 'error': YKT.error,
                        'lessons': YKT.lessons})
            return

        if path == '/api/ykt/pres':
            lid = one('lesson')
            pid = one('pres')
            try:
                items = YKT.ykt.lesson_info(lid)
                if not items:
                    self._json({'ok': False, 'error': '这堂课还没有推送过课件'})
                    return
                # 指定了 pres 就挑那一份，否则取最新的一份
                pick = items[0]
                if pid:
                    for it in items:
                        if it.get('id') == pid:
                            pick = it
                            break
                self._json({'ok': True, 'lessonId': lid, 'presId': pick.get('id'),
                            'title': pick.get('title') or '课堂课件',
                            'slides': pick.get('slides') or [],
                            'currentIndex': pick.get('currentIndex', -1),
                            'total': len(items)})
            except Exception as e:               # noqa: BLE001
                self._json({'ok': False, 'error': str(e)})
            return

        if path == '/api/ykt/preslist':
            lid = one('lesson')
            try:
                items = YKT.ykt.lesson_info(lid)
                self._json({'ok': True, 'items': items})
            except Exception as e:               # noqa: BLE001
                self._json({'ok': False, 'error': str(e), 'items': []})
            return

        if path == '/api/ykt/questions':
            lid = one('lesson')
            if not lid:
                self._json({'ok': False, 'error': '缺少 lesson', 'items': []})
                return
            try:
                wait = float(one('wait', '12') or 12)
            except ValueError:
                wait = 12.0
            cur_si = 0
            try:
                items, err, cur_si = YKT.ykt.questions(lid, wait)
            except Exception as e:               # noqa: BLE001
                items, err = [], str(e)
            # 注意：**不要**把课件里的预埋未发布题并进 items。
            # 前端 renderQuestions() 会自己从 PRES_CACHE 的 slides 取未发布题，
            # 渲染成「未发布」卡片（带 AI 解析、不给提交按钮）。
            # 若在这里合并，会有两个后果：
            #   · 前端的 pending 去重会把它当成「已发布」，未发布卡片消失；
            #   · autosign 的 AI 自动提交会尝试交这些题（服务端无记录，必失败）。
            self._json({'ok': not err, 'error': err, 'lessonId': lid,
                        'items': items, 'at': int(time.time()),
                        # 老师当前放映页（0-based，-1 = 没拿到）
                        'currentIndex': (cur_si - 1) if cur_si and cur_si > 0 else -1})
            return

        self._json({'error': 'unknown ykt endpoint'}, 404)

    # ----------------------------------------------------- 雨课堂 POST 路由
    def _ykt_post(self, path: str):
        body = self._body()

        # ---- 方案 A：App 登录（支持主账号与帮签副账号直登，不切换主账号）----
        if path == '/api/ykt/applogin/start':
            acc = str(body.get('account') or '').strip()
            pwd = str(body.get('password') or '')
            kind = int(body.get('kind') or 1)
            target_aid = str(body.get('accountId') or '').strip()
            create_helper = bool(body.get('createHelper'))
            remark = str(body.get('remark') or '').strip()
            if not acc or not pwd:
                self._json({'ok': False,
                            'error': '手机号/账号和验证码（或密码）都要填'})
                return
            APPLOGIN.begin(acc, pwd, kind, stage='login',
                           target_account_id=target_aid,
                           create_helper=create_helper,
                           target_remark=remark)
            self._json({'ok': True, 'state': 'waiting',
                        'page': '/api/ykt/applogin/page'})
            return

        if path == '/api/ykt/applogin/sendsms':
            phone = str(body.get('phone') or body.get('account') or '').strip()
            target_aid = str(body.get('accountId') or '').strip()
            create_helper = bool(body.get('createHelper'))
            remark = str(body.get('remark') or '').strip()
            if not phone:
                self._json({'ok': False, 'error': '先填手机号'})
                return
            APPLOGIN.begin(phone, '', 3, stage='send',
                           target_account_id=target_aid,
                           create_helper=create_helper,
                           target_remark=remark)
            self._json({'ok': True, 'state': 'waiting',
                        'page': '/api/ykt/applogin/page'})
            return

        if path == '/api/ykt/applogin/callback':
            ticket = str(body.get('ticket') or '')
            rand = str(body.get('rand') or '')
            with APPLOGIN.lock:
                acc, pwd, kind = APPLOGIN.account, APPLOGIN.password, APPLOGIN.kind
                stage = APPLOGIN.stage
                target_aid = APPLOGIN.target_account_id
                create_helper = APPLOGIN.create_helper
                remark = APPLOGIN.target_remark
                if stage != 'send':
                    APPLOGIN.state = 'verifying'
                    APPLOGIN.message = '正在登录…'
            if stage == 'send':
                if not acc:
                    with APPLOGIN.lock:
                        APPLOGIN.state = 'fail'
                        APPLOGIN.message = '发码会话已失效，请重新填手机号'
                    self._json({'ok': False, 'error': APPLOGIN.message})
                    return
                APPLOGIN.mark_sending()
                try:
                    sent, why = yktapplogin.send_sms(acc, ticket, rand)
                except Exception as e:               # noqa: BLE001
                    sent, why = False, friendly_error(e)
                if sent:
                    APPLOGIN.mark_sent()
                    self._json({'ok': True, 'sent': True,
                                'message': '验证码已发送'})
                else:
                    with APPLOGIN.lock:
                        APPLOGIN.state = 'fail'
                        APPLOGIN.message = why or '验证码发送失败'
                    self._json({'ok': False, 'error': APPLOGIN.message})
                return
            if not acc or not pwd:
                with APPLOGIN.lock:
                    APPLOGIN.state = 'fail'
                    APPLOGIN.message = '登录会话已失效，请重新填写账号密码'
                self._json({'ok': False, 'error': APPLOGIN.message})
                return

            is_helper = bool(create_helper or target_aid)
            tmp_path: Path | None = None
            if is_helper:
                if target_aid:
                    target_store = YKT.pool.get(target_aid).store
                else:
                    tmp_path = YKT.pool.root / f'.tmp-ykt-{secrets.token_hex(4)}.json'
                    target_store = yktcore.Store(tmp_path)
            else:
                target_store = YKT.ykt.store

            try:
                ok, err, user = yktapplogin.login(
                    acc, pwd, ticket, rand, kind, store=target_store)
            except Exception as e:                   # noqa: BLE001
                ok, err, user = False, friendly_error(e), {}
            if ok:
                try:
                    ver = yktapplogin.verify_identity(store=target_store)
                except Exception as e:               # noqa: BLE001
                    ver = {'ok': False, 'note': friendly_error(e)}
                usable = bool(ver.get('ok'))
                saved_aid = target_aid
                dup_note = ''
                if is_helper:
                    target_store.save_app_identity(usable)
                    saved_aid, dup_note = _commit_helper_store(
                        target_store, user, target_aid=target_aid, remark=remark)
                    if dup_note:
                        usable = False
                else:
                    yktcore.set_identity(usable, YKT.ykt.store)
                    yktcore.set_app_uid((user.get('userId') or '') if usable else '')
                    YKT.ykt._clear_runtime_caches()
                    if isinstance(user, dict) and user.get('name'):
                        with YKT.ykt._lock:
                            YKT.ykt.user = dict(user)
                    try:
                        YKT.refresh(force=True)
                    except Exception:                # noqa: BLE001
                        pass

                with APPLOGIN.lock:
                    APPLOGIN.state = 'ok' if (usable and not dup_note) else 'fail'
                    APPLOGIN.user = user
                    APPLOGIN.verify = ver
                    APPLOGIN.target_account_id = saved_aid
                    APPLOGIN.message = (
                        dup_note or
                        ('帮签账号已就绪' if (is_helper and usable)
                         else ('App 身份可用' if usable
                               else ('App 登录成功，但 ' + (ver.get('note') or '身份不可用'))))
                    )
                    APPLOGIN.password = ''
                self._json({'ok': not bool(dup_note), 'name': user.get('name') or '',
                            'school': user.get('school') or '',
                            'accountId': saved_aid,
                            'isHelper': is_helper,
                            'identity': 'app' if usable else 'web',
                            'error': dup_note,
                            'verify': ver})
            else:
                if tmp_path is not None:
                    try:
                        tmp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
                with APPLOGIN.lock:
                    APPLOGIN.state = 'fail'
                    APPLOGIN.message = err or '登录失败'
                self._json({'ok': False, 'error': err or '登录失败'})
            return

        # ---- 微信扫码登录（同时支持主账号与帮签副账号）----
        if path == '/api/ykt/qrlogin/start':
            target_aid = str(body.get('accountId') or '').strip()
            create_helper = bool(body.get('createHelper'))
            remark = str(body.get('remark') or '').strip()
            res = yktapplogin.qr_pre_info()
            if not res.get('ok'):
                self._json(res)
                return
            QRLOGIN.begin(res['token'], target_account_id=target_aid,
                          create_helper=create_helper, target_remark=remark)
            self._json({'ok': True, 'token': res['token'],
                        'qrImage': res.get('qrImage') or '',
                        'qrContent': res.get('qrContent') or ''})
            return

        if path == '/api/ykt/qrlogin/poll':
            with QRLOGIN.lock:
                tok = str(body.get('token') or QRLOGIN.token or '').strip()
                target_aid = QRLOGIN.target_account_id
                create_helper = QRLOGIN.create_helper
                remark = str(body.get('remark') or '').strip()[:24] or QRLOGIN.target_remark
            if not tok:
                self._json({'ok': False, 'status': 'expired', 'message': '二维码已失效'})
                return
            is_helper = bool(create_helper or target_aid)
            tmp_path = None
            if is_helper:
                if target_aid:
                    target_store = YKT.pool.get(target_aid).store
                else:
                    tmp_path = YKT.pool.root / f'.tmp-ykt-qr-{secrets.token_hex(4)}.json'
                    target_store = yktcore.Store(tmp_path)
            else:
                target_store = YKT.ykt.store
            res = yktapplogin.qr_poll(tok, store=target_store)
            st = res.get('status')
            if st == 'confirmed':
                user = res.get('user') or {}
                saved_aid = target_aid
                dup_note = ''
                if is_helper:
                    saved_aid, dup_note = _commit_helper_store(
                        target_store, user, target_aid=target_aid, remark=remark)
                else:
                    YKT.ykt._clear_runtime_caches()
                    if isinstance(user, dict) and user.get('name'):
                        with YKT.ykt._lock:
                            YKT.ykt.user = dict(user)
                    try:
                        YKT.refresh(force=True)
                    except Exception:                # noqa: BLE001
                        pass
                QRLOGIN.clear()
                if dup_note:
                    self._json({'ok': False, 'status': 'fail', 'message': dup_note})
                    return
                self._json({'ok': True, 'status': 'confirmed', 'user': user,
                            'accountId': saved_aid, 'isHelper': is_helper,
                            'message': '扫码登录成功'})
                return
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            if st in ('expired', 'fail'):
                QRLOGIN.clear()
            self._json(res)
            return

        if path == '/api/ykt/qrlogin/cancel':
            QRLOGIN.clear()
            self._json({'ok': True})
            return

        if path == '/api/ykt/applogin/state':
            self._json(APPLOGIN.payload())
            return

        if path == '/api/ykt/applogin/cancel':
            APPLOGIN.clear()
            self._json({'ok': True})
            return

        # 粘贴 web cookie 的入口已删除：App 登录一次就同时覆盖 App 与网页
        # 两套接口，手工粘 cookie 只会带来第二套会互相踢掉的登录态。

        if path == '/api/ykt/logout':
            old_uid = str((YKT.primary_summary() or {}).get('userId') or '').strip()
            YKT.ykt.clear_cookie()
            # 若旧版曾把主账号本人迁移进过帮签池，退出登录时顺手清掉自身残留副本，
            # 避免主号未登录后本人又冒回室友列表。
            if old_uid:
                dup_id = YKT.pool.find_by_user_id(old_uid)
                if dup_id:
                    YKT.pool.remove(dup_id)
            with YKT.lock:
                YKT.lessons = []
                YKT.loaded = False
                YKT.status_text = '未登录'
            self._json({'ok': True, 'primary': YKT.primary_summary()})
            return

        if path == '/api/ykt/refresh':
            YKT.refresh(force=True)
            self._json(YKT.payload())
            return

        if path == '/api/ykt/checkin':
            lid = str(body.get('lessonId') or '')
            if not lid:
                self._json({'ok': False, 'error': '缺少 lessonId'})
                return
            with YKT.lock:
                known = next((r for r in YKT.lessons if r['lessonId'] == lid), {})
            try:
                cfg = read_settings()
                res = YKT.ykt.signin_full(
                    lid, str(body.get('classroomId') or ''),
                    str(body.get('name') or ''),
                    allow_wait=bool(body.get('wait')),
                    signin_status=known.get('signinStatus') or 0,
                    sign_mode=cfg['ykt']['signMode'],
                    scan_free_first=bool(cfg['ykt'].get('scanFreeFirst')),
                    qr_url=str(body.get('qr') or ''))
            except Exception as e:               # noqa: BLE001
                self._json({'ok': False, 'error': str(e)})
                return
            # 需要动态码：不把球踢回给用户，直接从正在播的画面里读一次码再签。
            # 课程名必须传下去——一个教室可能同时有多路 PPT 流，按课名才能找对。
            if res.get('status') == 'need_scan' and not str(body.get('qr') or ''):
                grab = qr_from_relay(
                    course_name=str(known.get('name') or body.get('name') or ''))
                if grab.get('ok'):
                    try:
                        res2 = YKT.ykt.signin_full(
                            lid, str(body.get('classroomId') or ''),
                            str(body.get('name') or ''),
                            allow_wait=False,
                            signin_status=known.get('signinStatus') or 0,
                            sign_mode='scan', qr_url=grab['urls'][0])
                        res2['autoQr'] = True
                        res2['qrUsed'] = grab['urls'][0]
                        res = res2
                    except Exception as e:       # noqa: BLE001
                        res['detail'] = (res.get('detail') or '') + \
                            f' · 拿到画面里的码但签到失败：{e}'
                else:
                    res['detail'] = ((res.get('detail') or '')
                                     + ' · ' + (grab.get('note') or ''))
            # 只有服务器确认签到（checked/already）才回填"已签到"；
            # joined 是"进班成功、签到还没落"，不能提前把红点关掉。
            if res.get('status') in ('checked', 'already'):
                with YKT.lock:
                    for row in YKT.lessons:
                        if row['lessonId'] == lid:
                            row['checkedAt'] = YKT.ykt.store.load_checked().get(lid, '')
                            row['signinStatus'] = 1
                AUTOSIGN.mark_resolved(
                    'ykt', lid,
                    detail=res.get('detail') or '手动签到成功',
                    count_signed=False,
                )
                try:
                    AUTOSIGN.record_manual_ykt(
                        lid,
                        str(known.get('name') or body.get('name') or ''),
                        str(res.get('detail') or '手动签到成功'),
                    )
                except Exception:                    # noqa: BLE001
                    pass
            elif res.get('status') == 'need_scan':
                try:
                    AUTOSIGN.mark_ykt_awaiting_scan(
                        lid, verify_blocked=bool(res.get('needUpgrade')))
                except Exception:                    # noqa: BLE001
                    pass
            self._json(res)
            return

        if path == '/api/ykt/checkin_all':
            ids = body.get('items') or []
            if not isinstance(ids, list) or not ids:
                self._json({'ok': False, 'error': '没有要签到的课堂'})
                return
            if YKT.busy:
                self._json({'ok': False, 'error': '上一轮签到还没跑完'})
                return
            with YKT.lock:
                YKT.busy = True
            results = []
            try:
                for item in ids:
                    lid = str((item or {}).get('lessonId') or '')
                    if not lid:
                        continue
                    try:
                        _ykt_cfg = read_settings()['ykt']
                        res = YKT.ykt.signin_full(
                            lid, str(item.get('classroomId') or ''),
                            str(item.get('name') or ''),
                            allow_wait=bool(body.get('wait')),
                            signin_status=item.get('signinStatus') or 0,
                            sign_mode=_ykt_cfg['signMode'],
                            scan_free_first=bool(_ykt_cfg.get('scanFreeFirst')),
                            qr_url=str((item or {}).get('qr') or ''))
                    except Exception as e:       # noqa: BLE001
                        res = {'ok': False, 'status': 'failed', 'lessonId': lid,
                               'name': item.get('name') or '', 'detail': str(e)}
                    # 批量签到同样自动取码：动态码课堂不会因为"没给码"整批失败
                    if res.get('status') == 'need_scan' and not str((item or {}).get('qr') or ''):
                        grab = qr_from_relay(
                            tries=3,
                            course_name=str(item.get('name') or item.get('courseName') or ''))
                        if grab.get('ok'):
                            try:
                                res2 = YKT.ykt.signin_full(
                                    lid, str(item.get('classroomId') or ''),
                                    str(item.get('name') or ''),
                                    allow_wait=False,
                                    signin_status=item.get('signinStatus') or 0,
                                    sign_mode='scan', qr_url=grab['urls'][0])
                                res2['autoQr'] = True
                                res2['qrUsed'] = grab['urls'][0]
                                res = res2
                            except Exception as e:       # noqa: BLE001
                                res['detail'] = (res.get('detail') or '') + \
                                    f' · 拿到画面里的码但签到失败：{e}'
                        else:
                            res['detail'] = ((res.get('detail') or '')
                                             + ' · ' + (grab.get('note') or ''))
                    if str(res.get('status') or '') in ('checked', 'already'):
                        try:
                            AUTOSIGN.record_manual_ykt(
                                lid,
                                str(item.get('name') or f'课堂 {lid}'),
                                str(res.get('detail') or '签到成功'),
                                trigger='批量签到',
                            )
                        except Exception:            # noqa: BLE001
                            pass
                    elif str(res.get('status') or '') == 'need_scan':
                        try:
                            AUTOSIGN.mark_ykt_awaiting_scan(
                                lid, verify_blocked=bool(res.get('needUpgrade')))
                        except Exception:            # noqa: BLE001
                            pass
                    results.append(res)
            finally:
                with YKT.lock:
                    YKT.busy = False
            YKT.refresh()
            self._json({'ok': True, 'results': results, 'lessons': YKT.lessons})
            return

        if path == '/api/ykt/accounts':
            # 帮签副账号池：建空白槽位（不切换、不碰主账号）
            name = str(body.get('name') or '').strip()
            try:
                aid = YKT.pool.create_helper(name)
            except ValueError as exc:
                self._json({'ok': False, 'error': str(exc)})
                return
            pri = YKT.primary_summary()
            self._json({'ok': True, 'id': aid, 'primary': pri,
                        'accounts': YKT.pool.list(exclude_user_id=pri.get('userId') or '')})
            return

        if path == '/api/ykt/accounts/rename':
            aid = str(body.get('id') or '').strip()
            name = str(body.get('name') or '').strip()
            if not aid or not name:
                self._json({'ok': False, 'error': '缺少 id 或 name'})
                return
            ok = YKT.pool.rename(aid, name)
            pri = YKT.primary_summary()
            self._json({'ok': bool(ok), 'primary': pri,
                        'accounts': YKT.pool.list(exclude_user_id=pri.get('userId') or '')})
            return

        if path == '/api/ykt/accounts/remove':
            aid = str(body.get('id') or '').strip()
            if not aid:
                self._json({'ok': False, 'error': '缺少 id'})
                return
            ok = YKT.pool.remove(aid)
            pri = YKT.primary_summary()
            self._json({'ok': bool(ok), 'primary': pri,
                        'accounts': YKT.pool.list(exclude_user_id=pri.get('userId') or '')})
            return

        if path == '/api/ykt/fanout':
            # 多账号共有课签到：主账号始终在第一位立即提交（0ms），帮签池里已勾选的
            # 室友按 0.2~0.4s（200~400ms）随机错峰并发提交；全部复用主账号当前 lessonId，绝不浪费额
            # 外网络请求去逐个拉课表或换课号。
            qr = str(body.get('qrContent') or '').strip()
            lid = str(body.get('lessonId') or '').strip()
            cid = str(body.get('classroomId') or '').strip()
            cname = str(body.get('name') or '').strip()
            import random
            include_primary = body.get('includePrimary')
            include_primary = True if include_primary is None else bool(include_primary)
            ids = body.get('accountIds')
            # 雨课堂动态码窗口较短（约 5 秒），扫码批量帮签默认按 0.2~0.4 秒随机错峰
            if body.get('staggerMinMs') is not None or body.get('staggerMaxMs') is not None:
                s_min = max(0, min(int(body.get('staggerMinMs') or 200), 5000))
                s_max = max(s_min, min(int(body.get('staggerMaxMs') or 400), 5000))
            elif body.get('staggerMs') is not None:
                s_val = max(0, min(int(body.get('staggerMs') or 0), 5000))
                s_min = s_max = s_val
            else:
                s_min, s_max = 200, 400
            if not lid:
                self._json({'ok': False, 'error': '主账号当前没有进行中的共有课，请先刷新课程'})
                return

            pri = YKT.primary_summary()
            helpers = YKT.pool.list(exclude_user_id=pri.get('userId') or '')
            helper_map = {a['id']: a for a in helpers}

            # 组装执行列表：[('__primary__', 主账号名, YKT.ykt), (aid, 室友名, pool.get(aid)), ...]
            plan: list[tuple[str, str, yktapi.Ykt]] = []
            if include_primary:
                plan.append(('__primary__', pri.get('name') or '主账号', YKT.ykt))
            if isinstance(ids, list):
                wanted = [str(x) for x in ids if str(x) in helper_map]
            else:
                wanted = [a['id'] for a in helpers if a.get('hasApp') or a.get('hasWeb')]
            for aid in wanted:
                info = helper_map[aid]
                plan.append((aid, info.get('name') or aid, YKT.pool.get(aid)))

            if not plan:
                self._json({'ok': False, 'error': '没有可用账号'})
                return

            # 预先生成递增随机延迟表：第 0 个（主号）立即签，后续每个顺延 0.2~0.4s 错峰
            delays_sec: list[float] = [0.0]
            acc_delay = 0.0
            for _ in range(1, len(plan)):
                gap_ms = random.uniform(s_min, s_max) if s_max > s_min else float(s_min)
                acc_delay += gap_ms / 1000.0
                delays_sec.append(acc_delay)

            results = []
            lock = threading.Lock()

            def _is_not_in_class(res_obj: dict) -> bool:
                c = res_obj.get('code')
                txt = f'{res_obj.get("msg") or ""} {res_obj.get("detail") or ""}'
                return (c in (50004, 50014, 50015, 50019)
                        or any(k in txt for k in ('不在班', '未加入', '不是该班', '无权限', 'NOT_IN_CLASS')))

            fanout_scan_free = bool((read_settings().get('ykt') or {}).get('scanFreeFirst'))
            # 有动态码走扫码通道；没有码（App 身份签到后的室友补签）按设置里的签到方式提交
            fanout_smode = 'scan' if qr else str((read_settings().get('ykt') or {}).get('signMode') or 'both')

            def _one(idx: int, aid: str, acc_name: str, inst: yktapi.Ykt) -> None:
                if idx and delays_sec[idx] > 0:
                    time.sleep(delays_sec[idx])
                try:
                    if not inst.cookie:
                        with lock:
                            results.append({'accountId': aid, 'name': acc_name,
                                            'ok': False, 'stage': 'not_logged_in',
                                            'retryable': False, 'detail': '未登录'})
                        return
                    # 严格使用主账号共有课 lessonId，窗口内不发额外 app/scan；副号仅走动态二维码，不尝试免扫码
                    r = inst.signin_full(lid, cid, cname, allow_wait=False,
                                         sign_mode=fanout_smode, qr_url=qr,
                                         scan_free_first=(fanout_scan_free and aid == '__primary__'),
                                         allow_lid_fetch=not bool(qr))
                    ok_one = r.get('status') in ('checked', 'already')
                    not_shared = (not ok_one) and _is_not_in_class(r)
                    if ok_one:
                        real_lid = str(r.get('lessonId') or lid).strip() or lid
                        try:
                            inst.store.mark_checked(real_lid)
                        except Exception:            # noqa: BLE001
                            pass
                        if aid == '__primary__':
                            with YKT.lock:
                                for row in YKT.lessons:
                                    if str(row.get('lessonId') or '') == real_lid:
                                        try:
                                            row['checkedAt'] = inst.store.load_checked().get(real_lid, '')
                                        except Exception:  # noqa: BLE001
                                            pass
                                        row['signinStatus'] = 1
                            try:
                                if 'AUTOSIGN' in globals() and AUTOSIGN is not None:
                                    AUTOSIGN.mark_resolved('ykt', real_lid, detail='扫码批量签到',
                                                           count_signed=False)
                                    AUTOSIGN.wake_ykt_questions()
                            except Exception:        # noqa: BLE001
                                pass
                    with lock:
                        results.append({
                            'accountId': aid, 'name': acc_name,
                            'ok': ok_one,
                            'stage': 'not_in_class' if not_shared else r.get('status'),
                            'code': r.get('code'),
                            'retryable': (not ok_one) and (not not_shared) and not bool(r.get('needUpgrade')),
                            'detail': ('非共有课，已跳过' if not_shared
                                       else str(r.get('detail') or '')[:80]),
                        })
                except Exception as exc:             # noqa: BLE001
                    with lock:
                        results.append({'accountId': aid, 'name': acc_name,
                                        'ok': False, 'stage': 'error',
                                        'retryable': True, 'detail': str(exc)[:80]})

            started = time.time()
            with ThreadPoolExecutor(max_workers=min(8, len(plan))) as ex:
                futs = [ex.submit(_one, i, aid, nm, inst)
                        for i, (aid, nm, inst) in enumerate(plan)]
                for f in futs:
                    f.result()
            order = {aid: i for i, (aid, _, _) in enumerate(plan)}
            results.sort(key=lambda x: order.get(x.get('accountId'), 99))
            ok_cnt = sum(1 for x in results if x['ok'])
            skip_cnt = sum(1 for x in results if x.get('stage') == 'not_in_class')
            self._json({'ok': ok_cnt == len(plan) - skip_cnt and ok_cnt > 0,
                        'signed': ok_cnt, 'skipped': skip_cnt,
                        'total': len(plan), 'results': results,
                        'durationMs': int((time.time() - started) * 1000)})
            return

        if path == '/api/ykt/scan_signin':
            # 摄像头扫到老师的码后，直接对当前账号 verify + checkin。
            # 安卓帮签的单账号版本；批量版见 /api/ykt/fanout。
            qr = str(body.get('qrContent') or '').strip()
            lid = str(body.get('lessonId') or '').strip()
            cid = str(body.get('classroomId') or '').strip()
            cname = str(body.get('name') or '').strip()
            if not qr:
                self._json({'ok': False, 'error': '缺少二维码内容'})
                return
            if not YKT.logged_in:
                self._json({'ok': False, 'error': '雨课堂未登录'})
                return
            try:
                res = YKT.ykt.signin_full(lid, cid, cname, allow_wait=False,
                                          sign_mode='scan', qr_url=qr,
                                          scan_free_first=bool(
                                              read_settings()['ykt'].get('scanFreeFirst')),
                                          # 有 lessonId 就别在 5 秒窗口里再换一次
                                          allow_lid_fetch=not bool(lid))
            except Exception as exc:                 # noqa: BLE001
                self._json({'ok': False, 'error': str(exc)[:120]})
                return
            ok = res.get('status') in ('checked', 'already')
            real_lid = str(res.get('lessonId') or lid).strip() or lid
            if ok:
                try:
                    YKT.ykt.store.mark_checked(real_lid)
                except Exception:                    # noqa: BLE001
                    pass
                with YKT.lock:
                    for row in YKT.lessons:
                        if str(row.get('lessonId') or '') == real_lid:
                            try:
                                row['checkedAt'] = YKT.ykt.store.load_checked().get(real_lid, '')
                            except Exception:        # noqa: BLE001
                                pass
                            row['signinStatus'] = 1
                try:
                    if 'AUTOSIGN' in globals() and AUTOSIGN is not None:
                        AUTOSIGN.mark_resolved('ykt', real_lid, detail='扫码签到',
                                               count_signed=False)
                        AUTOSIGN.wake_ykt_questions()
                except Exception as exc:             # noqa: BLE001
                    yktcore.log(f'[扫码签到] 同步自动签到引擎失败：{exc}')
                if body.get('fanout') is True:
                    f_ids = body.get('accountIds')
                    _trigger_ykt_qr_fanout(
                        real_lid, cid, cname, qr,
                        account_ids=f_ids if isinstance(f_ids, list) else None,
                    )
            self._json({'ok': ok, 'status': res.get('status'),
                        'detail': res.get('detail'), 'code': res.get('code'),
                        'msg': res.get('msg'),
                        'qrExpired': bool(res.get('qrExpired'))})
            return

        if path == '/api/ykt/mark':
            lid = str(body.get('lessonId') or '')
            if not lid:
                self._json({'ok': False, 'error': '缺少 lessonId'})
                return
            on = bool(body.get('on', True))
            if on:
                YKT.ykt.store.mark_checked(lid)
            else:
                YKT.ykt.store.unmark_checked(lid)
            with YKT.lock:
                for row in YKT.lessons:
                    if row['lessonId'] == lid:
                        row['checkedAt'] = YKT.ykt.store.load_checked().get(lid, '')
                        row['signinStatus'] = 1 if on else 0
            # 同步到自动签到引擎：否则「已签」只改了本地标记，
            # 后台还挂在 need_action 上，红点不消、课件与随堂题也不会开始拉。
            try:
                if 'AUTOSIGN' in globals() and AUTOSIGN is not None:
                    if on:
                        AUTOSIGN.mark_resolved('ykt', lid, detail='已手动标记签到',
                                               count_signed=False)
                        # 立刻唤醒，别等下一拍 120 秒
                        AUTOSIGN.wake_ykt_questions()
                    else:
                        AUTOSIGN.unmark_ykt(lid)
            except Exception as exc:                     # noqa: BLE001
                yktcore.log(f'[标记] 同步自动签到引擎失败：{exc}')
            self._json({'ok': True})
            return

        if path == '/api/ykt/probe_now':
            # 路线 ② 极速接管：手机官方 App 扫完动态码后，一键立即探一次进班态，
            # 不用干等 15s/45s/120s 下一拍；确认已签后立刻唤醒课件与 AI 随堂题。
            lid = str(body.get('lessonId') or '').strip()
            cid = str(body.get('classroomId') or '').strip()
            cname = str(body.get('name') or '').strip()
            if not lid:
                self._json({'ok': False, 'error': '缺少 lessonId'})
                return
            if not YKT.logged_in:
                self._json({'ok': False, 'error': '雨课堂未登录'})
                return
            if not cid or not cname:
                with YKT.lock:
                    for row in YKT.lessons:
                        if str(row.get('lessonId') or '') == lid:
                            cid = cid or str(row.get('classroomId') or '')
                            cname = cname or str(row.get('name') or row.get('courseName') or '')
                            break
            pr = YKT.ykt.probe_joined(lid, cid)
            pst = str(pr.get('status') or 'failed')
            if pst == 'checked':
                checked_at = ''
                try:
                    checked_at = YKT.ykt.store.load_checked().get(lid, '')
                except Exception:                        # noqa: BLE001
                    checked_at = time.strftime('%H:%M')
                with YKT.lock:
                    for row in YKT.lessons:
                        if str(row.get('lessonId') or '') == lid:
                            row['checkedAt'] = checked_at or time.strftime('%H:%M')
                            row['signinStatus'] = 1
                try:
                    if 'AUTOSIGN' in globals() and AUTOSIGN is not None:
                        AUTOSIGN.mark_resolved('ykt', lid, detail='官方 App 扫码签到已同步',
                                               count_signed=False)
                        AUTOSIGN.wake_ykt_questions()
                except Exception:                        # noqa: BLE001
                    pass
                self._json({'ok': True, 'status': 'checked',
                            'detail': '已确认签到，正在接管课件与 AI 随堂题'})
                return
            if pst == 'need_scan':
                try:
                    if 'AUTOSIGN' in globals() and AUTOSIGN is not None:
                        AUTOSIGN.reset_ykt_probe(lid)
                except Exception:                        # noqa: BLE001
                    pass
                self._json({'ok': True, 'status': 'need_scan',
                            'detail': '服务端尚未同步扫码结果，已切回 15s 快速探测'})
                return
            if pst == 'joined':
                self._json({'ok': True, 'status': 'joined',
                            'detail': '已进班（老师暂未开启考勤活动）'})
                return
            if pst == 'ended':
                self._json({'ok': True, 'status': 'ended',
                            'detail': '该课堂已结束'})
                return
            self._json({'ok': False, 'status': pst,
                        'detail': str(pr.get('msg') or '探测未成功，请稍后再试')})
            return

        if path == '/api/ykt/answer':
            lid = str(body.get('lessonId') or '')
            pid = str(body.get('problemId') or '')
            try:
                ptype = int(body.get('type') or 1)
            except (TypeError, ValueError):
                ptype = 1
            text = str(body.get('text') or '')
            result = yktapi.normalize_result(ptype, text)
            # dt 一律取**提交时刻的毫秒时间戳**（2026-12-10 官方 HAR 实测）：
            # 前端传来的题目 dt 是发布时刻且可能是秒，用它必被 400 拒。
            dt = yktapi.now_dt_ms()
            bearer = ''
            try:
                cred = YKT.ykt.creds_for(lid)
                bearer = cred.bearer
            except Exception:                    # noqa: BLE001
                pass
            out = YKT.ykt.submit_auto(pid, ptype, result, dt, bearer=bearer,
                                      lesson_id=lid)
            self._json(out)
            return

        self._json({'error': 'unknown ykt endpoint'}, 404)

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
            '.webmanifest': 'application/manifest+json; charset=utf-8',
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
        if path == '/api/cloud/notices':
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            force = '1' in (qs.get('force') or []) or 'true' in (qs.get('force') or [])
            self._cloud_notices(force=force)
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

        if path == '/api/logs':
            # 页面上的「查看日志」：挑日期、按关键字筛、自己定条数。
            # 安卓的日志在应用私有目录，用户翻不到，只能从这里看。
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            try:
                out = diag.read_log(
                    date=(qs.get('date') or [''])[0],
                    keyword=(qs.get('q') or [''])[0],
                    limit=int((qs.get('limit') or ['500'])[0] or 500))
                self._json({'ok': True, **out})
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

    def _cloud_notices(self, force: bool = False) -> None:
        """公告查询：合并网络拉取结果与本机已读，同时返回未读列表与全部有效公告。"""
        ver = ''
        try:
            ver = str(json.loads((HERE / 'version.json').read_text('utf-8-sig'))
                      .get('version') or '')
        except (OSError, ValueError):
            ver = ''
        plat = 'android' if cloud.is_android() else 'windows'
        try:
            school = jwapi.normalize_school(getattr(JW, 'school', 'hfut'))
        except Exception:                                  # noqa: BLE001
            school = 'hfut'
        cfg_dir = yktcore.CONFIG_FILE.parent
        got = cloud.fetch_notices(cfg_dir, yktcore.request, force=bool(force))
        rids = cloud.read_ids(cfg_dir)
        all_active = cloud.active_notices(got.get('notices') or [], plat, ver, rids, school=school)
        shown = [n for n in all_active if not n.get('read')]
        self._json({'ok': True, 'notices': shown,
                    'allNotices': all_active,
                    'unreadCount': len(shown),
                    'pollIntervalSec': int(got.get('poll_interval_sec') or 300),
                    'cached': bool(got.get('cached')),
                    'error': str(got.get('error') or '')})

    def _origin_ok(self) -> bool:
        """拦截来自第三方网页的跨站 POST（防本地服务 CSRF）。无 Origin 的本机调用放行。"""
        origin = (self.headers.get('Origin') or '').strip()
        if not origin or origin == 'null':
            return True
        parsed = urllib.parse.urlsplit(origin)
        host = (self.headers.get('Host') or '').rsplit(':', 1)[0].lower()
        if host and (parsed.hostname or '').lower() == host:
            # 同源放行：手机通过内网地址（http://192.168.x.x:端口）访问时，
            # Origin 是那个内网地址，不能再只认 127.0.0.1
            return True
        return (parsed.scheme in ('http', 'https')
                and (parsed.hostname or '').lower() in ('127.0.0.1', 'localhost'))

    def do_POST(self):                               # noqa: N802
        if not self._origin_ok():
            self._json({'ok': False, 'error': '拒绝跨站请求'}, status=403)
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

        if path == '/api/cloud/notices':
            self._cloud_notices(force=bool(body.get('force')))
            return

        if path == '/api/cloud/read':
            raw_ids = body.get('ids')
            if isinstance(raw_ids, list) and raw_ids:
                ids = [str(x or '').strip() for x in raw_ids if str(x or '').strip()]
            else:
                nid = str(body.get('id') or '').strip()
                ids = [nid] if nid else []
            if not ids:
                self._json({'ok': False, 'error': '缺少 id'})
                return
            cloud.mark_read_many(yktcore.CONFIG_FILE.parent, ids)
            self._json({'ok': True})
            return

        if path == '/api/cloud/telemetry':
            # 统计：按需触发一次（前端在冷启动/登录态变化时调）
            counts = body.get('counts') if isinstance(body.get('counts'), dict) else None
            out = _run_telemetry_ping(counts=counts, force=bool(body.get('force')))
            self._json(out)
            return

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
                self._json({'ok': False, 'error': str(out)}, status=400)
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
            st = _set_power_state(
                foreground=fg if isinstance(fg, bool) else None,
                online=on if isinstance(on, bool) else None,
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
            self._json(updater.start_download(ver))
            return

        if path == '/api/update/cancel':
            self._json(updater.cancel_download())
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


def pick_port(preferred: int, host: str = '127.0.0.1') -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise SystemExit('没有可用端口')


def lan_ip() -> str:
    """本机在局域网里的地址；拿不到就返回空串。

    只做一次 UDP connect（不会真的发包），用来让 Windows 选出默认出口网卡，
    比遍历网卡更稳，也不会因为多个虚拟网卡（WSL / VMware）认错。
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(('223.5.5.5', 80))
            return s.getsockname()[0]
    except OSError:
        return ''
def _run_telemetry_ping(counts: dict | None = None, force: bool = False) -> dict:
    """汇总当前版本、登录态与今日签到/AI 次数，交由 cloud.send_ping 按需去重上报。"""
    ver = ''
    try:
        ver = str(json.loads((HERE / 'version.json').read_text('utf-8-sig'))
                  .get('version') or '')
    except (OSError, ValueError):
        ver = ''
    ykt_uid = cx_uid = ''
    try:
        ykt_uid = str((YKT.ykt.user or {}).get('userId') or '')
    except Exception:                                      # noqa: BLE001
        ykt_uid = ''
    try:
        cx_uid = CX_POOL.primary_uid() if CX_POOL else ''
    except Exception:                                      # noqa: BLE001
        cx_uid = ''
    jw_on = False
    try:
        jw_on = bool(read_active_jw_creds()[0])
    except Exception:                                      # noqa: BLE001
        jw_on = False
    try:
        jw_school = jwapi.normalize_school(getattr(JW, 'school', 'hfut'))
    except Exception:                                      # noqa: BLE001
        jw_school = 'hfut'
    use_counts = counts if isinstance(counts, dict) and counts else None
    if not use_counts:
        try:
            use_counts = AUTOSIGN.today_counts()
        except Exception:                                  # noqa: BLE001
            use_counts = {}
    return cloud.send_ping(yktcore.CONFIG_FILE.parent, yktcore.request, ver,
                           ykt_uid=ykt_uid, cx_uid=cx_uid,
                           jw_logged_in=jw_on, counts=use_counts,
                           force=force, jw_school=jw_school)


_TELEMETRY_WAKE = threading.Event()


def _poke_telemetry_sync() -> None:
    """签到/AI 等事件落盘时异步唤醒遥测线程，避免高频固定轮询。"""
    _TELEMETRY_WAKE.set()


def _start_telemetry_sync() -> None:
    """事件驱动 + 30 分钟超低频兜底：夜间休眠与断网期间零磁盘 I/O 与零网络请求。"""
    def _loop():
        _TELEMETRY_WAKE.wait(timeout=25.0)
        while True:
            woke = _TELEMETRY_WAKE.is_set()
            _TELEMETRY_WAKE.clear()
            if woke:
                # 合并短时间内的连续事件（如帮签多账号/连发多题），5 秒后再统一上报
                time.sleep(5.0)
                _TELEMETRY_WAKE.clear()
            try:
                online = _POWER_STATE.get('online', True)
                sleeping = ('AUTOSIGN' in globals() and AUTOSIGN.is_sleeping())
                if online and not sleeping:
                    _run_telemetry_ping(force=False)
            except Exception:                              # noqa: BLE001
                pass
            _TELEMETRY_WAKE.wait(timeout=1800.0)
    threading.Thread(target=_loop, name='telemetry-sync', daemon=True).start()


def main():
    startup_housekeeping()
    host = (os.environ.get('HFUT_HOST') or '').strip() or '127.0.0.1'
    if host.lower() in ('*', 'lan', 'any'):
        host = '0.0.0.0'
    port = int(os.environ.get('HFUT_PORT') or 0) or pick_port(DEFAULT_PORT, host)
    srv = LocalServer((host, port), Handler)
    YKT.start_monitor()
    CX_IM.start()
    AUTOSIGN.start()
    start_autopilot()
    # 开机就试着用存下来的账号密码恢复学习通登录态（覆盖安装 / 重启后都适用）
    threading.Thread(target=CX.ensure_login, daemon=True).start()
    _start_telemetry_sync()
    srv.daemon_threads = True
    url = f'http://127.0.0.1:{port}/'
    # 监听 0.0.0.0 时顺便把内网地址报出来：iPhone 用 Safari 打开这个地址
    # 就能「添加到主屏幕」，当成 App 用（见 README 的 iOS 一节）
    lan = f'http://{lan_ip()}:{port}/' if host == '0.0.0.0' and lan_ip() else ''
    print(json.dumps({'port': port, 'url': url, 'lan': lan}, flush=True))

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
