"""直播与流媒体路由模块（/api/live/* 及 /api/state / /api/play / /api/streams 等）。"""
from __future__ import annotations

import base64
import os
import signal
import socket
import threading
import time
import urllib.error
import urllib.parse

import streamhub
import wsserve
import yktcore
import yktqr
from hfutlive import HfutLive, check_intranet, friendly_error


def _serve_live_flv(handler, sv) -> None:
    """低延迟 HTTP-FLV 无损转发（RTMP -> ffmpeg -c copy -f flv -> mpegts.js）。"""
    if (handler.headers.get('Sec-Fetch-Site') or '').lower() == 'cross-site':
        handler._json({'ok': False, 'error': 'forbidden'}, 403)
        return
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
    url = (qs.get('url') or [''])[0].strip()
    channel = (qs.get('channel') or ['ppt'])[0].strip() or 'ppt'
    want_audio = (qs.get('audio') or ['0'])[0].strip() in ('1', 'true', 'yes')
    if not streamhub.is_allowed_stream_url(url, extra_hosts=sv._allowed_stream_hosts()):
        yktcore.log(f'[直播FLV] 拒绝：非法流地址 {url[:70]}')
        handler._json({'ok': False, 'error': '非法的流地址'}, 403)
        return
    # 这三行是 2026-12-15 加的：之前 /api/live/flv 一句话都不记，
    # 前端降级到 HLS 时完全查不出是"没 RTMP"还是"FFmpeg 起不来"。
    _ff = sv.STREAM_HUB.has_ffmpeg()
    _can = sv.STREAM_HUB.can_flv(url)
    yktcore.log(f'[直播FLV] 请求 ch={channel} audio={want_audio} '
                f'ffmpeg={_ff} canFlv={_can} url={url[:70]}')
    if not _can:
        yktcore.log(f'[直播FLV] 拒绝：本机无 ffmpeg 且该地址不是 rtmp:// '
                    f'（安卓只能转发 RTMP 源）url={url[:70]}')
        handler._json({'ok': False, 'error': '当前地址不支持低延迟 FLV 转发，请改走 HLS 模式'}, 503)
        return
    if sv.PPT_RELAY.running and not sv.PPT_RELAY.manual:
        sv.PPT_RELAY.stop()
    try:
        sess = sv.STREAM_HUB.open_flv(channel, url, with_audio=want_audio)
    except Exception as e:                                       # noqa: BLE001
        yktcore.log(f'[直播FLV] open_flv 失败：{e}  url={url[:70]}')
        handler._json({'ok': False, 'error': f'启动流转发失败：{e}'}, 500)
        return
    yktcore.log(f'[直播FLV] 已开流 ch={channel} backend={getattr(sess, "backend", "ffmpeg")}')
    _sent = 0
    _t0 = time.time()
    handler.send_response(200)
    handler.send_header('Content-Type', 'video/x-flv')
    handler.send_header('Cache-Control', 'no-store')
    handler.send_header('Connection', 'close')
    handler.send_header('X-Accel-Buffering', 'no')
    handler.end_headers()
    handler.close_connection = True
    try:
        handler.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass
    try:
        for chunk in sess.iter_chunks(16384):
            handler.wfile.write(chunk)
            handler.wfile.flush()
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


def _serve_live_hls(handler, sv) -> None:
    """同源代理校内 HLS（.m3u8 重写相对分片路径 + .ts 透传），供 hls.js / 安卓播放。"""
    if (handler.headers.get('Sec-Fetch-Site') or '').lower() == 'cross-site':
        handler._json({'ok': False, 'error': 'forbidden'}, 403)
        return
    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
    url = (qs.get('url') or [''])[0].strip()
    if not streamhub.is_allowed_stream_url(url, extra_hosts=sv._allowed_stream_hosts()):
        handler._json({'ok': False, 'error': '非法的 HLS 地址'}, 403)
        return
    if not url.lower().startswith(('http://', 'https://')):
        handler._json({'ok': False, 'error': '仅支持 HTTP(S) HLS 地址'}, 400)
        return
    try:
        raw, ctype, final_url = sv._fetch_hls_bytes(url, timeout=8.0)
    except urllib.error.HTTPError as e:
        handler._json({'ok': False, 'error': f'上游 HLS HTTP {e.code}'}, e.code if 400 <= e.code < 600 else 502)
        return
    except Exception as e:                                       # noqa: BLE001
        handler._json({'ok': False, 'error': f'HLS 拉取失败：{e}'}, 502)
        return
    is_m3u8 = '.m3u8' in final_url.lower() or 'mpegurl' in ctype or raw.lstrip().startswith(b'#EXTM3U')
    if is_m3u8:
        rewritten = streamhub.rewrite_hls_playlist(raw.decode('utf-8', 'replace'), final_url).encode('utf-8')
        handler.send_response(200)
        handler.send_header('Content-Type', 'application/vnd.apple.mpegurl; charset=utf-8')
        handler.send_header('Content-Length', str(len(rewritten)))
        handler.send_header('Cache-Control', 'no-store')
        handler.end_headers()
        try:
            handler.wfile.write(rewritten)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        return
    handler.send_response(200)
    handler.send_header('Content-Type', ctype or 'video/mp2t')
    handler.send_header('Content-Length', str(len(raw)))
    handler.send_header('Cache-Control', 'no-store')
    handler.end_headers()
    try:
        handler.wfile.write(raw)
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
        pass


def _serve_ppt_ws(handler, sv) -> None:
    """把 PPT 帧按 WebSocket 推给页面。帧率靠 relay 的节流，这里只管转发。"""
    if not handler._origin_ok():
        handler._json({'ok': False, 'error': '拒绝跨站 WebSocket 连接'}, code=403)
        return
    key = handler.headers.get('Sec-WebSocket-Key') or ''
    if not key:
        handler._json({'ok': False, 'error': 'not a websocket handshake'}, 400)
        return
    handler.send_response(101, 'Switching Protocols')
    handler.send_header('Upgrade', 'websocket')
    handler.send_header('Connection', 'Upgrade')
    handler.send_header('Sec-WebSocket-Accept', wsserve.accept_key(key))
    handler.end_headers()
    handler.close_connection = True
    sock = handler.connection
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(8)        # 只防写死锁；读用 select，不吃超时
    except OSError:
        return
    seq = 0
    empty_rounds = 0
    try:
        while True:
            seq, frame, at = sv.PPT_RELAY.wait_frame(seq, timeout=2.0)
            if frame:
                sock.sendall(wsserve.frame(frame, stamp=at))
                empty_rounds = 0
            else:
                empty_rounds += 1
                # 断流超过 10 秒，或根本没在转码，就让页面自己重连
                if empty_rounds > 5 or not sv.PPT_RELAY.running:
                    break
            if not wsserve.peek_close(sock):
                break
    except OSError:
        pass


def handle_get(handler, path: str, *, sv) -> bool:
    """教室直播与流媒体 GET 路由。已处理返回 True，否则 False。"""
    if path == '/api/state':
        # 异步加载：立即返回当前状态（骨架屏 + 前端轮询），
        # 不让页面为了等一次网络探测而白屏
        if not sv.STATE.loaded and not sv.STATE.loading:
            threading.Thread(target=sv.STATE.load, daemon=True).start()
        handler._json(sv.state_payload())
        return True

    if path == '/api/live/campus':
        # 校园网可达性轻量探测（默认 8s 缓存；传 force=1 强制重测）：
        # 安卓直播折叠条展开前先问一次，校外环境直接提示，不发无意义的拉流请求。
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        force = '1' in (qs.get('force') or [])
        handler._json({'ok': True,
                       'reachable': sv._is_campus_live_reachable(force=force)})
        return True

    if path == '/api/live/state':
        with sv.STATE.lock:
            auto = dict(sv.STATE.auto)
            lives = [{'id': str(c.get('id') or ''), 'name': str(c.get('name') or ''),
                      'statusName': str(c.get('statusName') or '')}
                     for c in sv.live_courses(sv.STATE.courses)]
        handler._json({'ok': True, 'auto': auto, 'lives': lives,
                       'streams': list(auto.get('streams') or []),
                       'hub': sv.STREAM_HUB.snapshot(),
                       'ppt': sv.PPT_RELAY.snapshot(), 'settings': sv.read_settings()})
        return True

    if path == '/api/live/flv':
        _serve_live_flv(handler, sv)
        return True

    if path == '/api/live/hls':
        _serve_live_hls(handler, sv)
        return True

    if path == '/api/live/ppt/ws':
        _serve_ppt_ws(handler, sv)
        return True

    return False


def handle_post(handler, path: str, body: dict, *, sv) -> bool:
    """教室直播与播放器 POST 路由。已处理返回 True，否则 False。"""
    if path == '/api/live/ppt/stop':
        sv.PPT_RELAY.stop()
        sv.STREAM_HUB.stop_all()
        with sv.STATE.lock:
            sv.STATE.auto.update(phase='stopped', message='已停止拉取画面')
        handler._json({'ok': True, 'ppt': sv.PPT_RELAY.snapshot(), 'hub': sv.STREAM_HUB.snapshot()})
        return True

    if path == '/api/live/stop':
        ch = str(body.get('channel') or '').strip()
        if ch:
            sv.STREAM_HUB.stop_channel(ch)
        else:
            sv.STREAM_HUB.stop_all()
            sv.PPT_RELAY.stop()
        handler._json({'ok': True, 'hub': sv.STREAM_HUB.snapshot(), 'ppt': sv.PPT_RELAY.snapshot()})
        return True

    if path == '/api/live/qr_frame':
        img_b64 = str(body.get('image') or '').strip()
        plat = str(body.get('platform') or 'auto').strip().lower()
        if ',' in img_b64 and img_b64.startswith('data:'):
            img_b64 = img_b64.split(',', 1)[1]
        if not img_b64 or len(img_b64) > 6 * 1024 * 1024:
            handler._json({'ok': False, 'urls': [], 'note': '截帧数据为空或过大'}, 400)
            return True
        try:
            raw = base64.b64decode(img_b64)
        except Exception:                                        # noqa: BLE001
            handler._json({'ok': False, 'urls': [], 'note': '截帧 base64 格式无效'}, 400)
            return True
        if plat in ('cx', 'ykt'):
            hosts = yktqr.CX_HOSTS if plat == 'cx' else yktqr.YKT_HOSTS
            label = '学习通' if plat == 'cx' else '雨课堂'
            handler._json(yktqr.decode_frame(raw, hosts=hosts, label=label))
            return True
        if not yktqr.decoder_available():
            handler._json({'ok': False, 'platform': '', 'urls': [],
                           'note': '当前设备没有可用的二维码解码器'})
            return True
        codes = yktqr.decode_bytes(raw)
        ykt_urls = yktqr.pick_ykt(codes)
        if ykt_urls:
            handler._json({'ok': True, 'platform': 'ykt', 'url': ykt_urls[0],
                           'urls': ykt_urls, 'note': ''})
            return True
        cx_urls = yktqr.pick_cx(codes)
        if cx_urls:
            try:
                data, err = sv.CX.signer.parse_qr(cx_urls[0])
            except Exception as exc:                             # noqa: BLE001
                handler._json({'ok': False, 'platform': 'cx', 'url': cx_urls[0],
                               'urls': cx_urls, 'error': friendly_error(exc),
                               'note': friendly_error(exc)})
                return True
            handler._json({'ok': not err, 'platform': 'cx', 'url': cx_urls[0],
                           'urls': cx_urls, 'data': data, 'error': err,
                           'note': err or ''})
            return True
        if codes:
            handler._json({'ok': False, 'platform': '', 'urls': [], 'codes': codes[:3],
                           'note': '画面里识别到二维码，但不是学习通或雨课堂签到码'})
            return True
        handler._json({'ok': False, 'platform': '', 'urls': [],
                       'note': '当前画面暂未检测到学习通或雨课堂签到二维码'})
        return True

    if path == '/api/live/ppt/start':
        cfg = sv.read_settings()
        url = str(body.get('url') or '').strip()
        if url and not streamhub.is_allowed_stream_url(url, extra_hosts=sv._allowed_stream_hosts()):
            handler._json({'ok': False, 'error': '非法的流地址'}, 403)
            return True
        lid = str(body.get('id') or '')
        title = str(body.get('title') or '')
        mode = str(body.get('mode') or '').strip().lower()
        resolved_streams: list[dict] = []
        if not url or mode == 'native':
            if not sv._is_campus_live_reachable(force=True):
                handler._json({
                    'ok': False,
                    'error': '连不上校内直播服务（172.31.241.28）。请连接校园网 WiFi 或 EasyConnect VPN 后重试。',
                    'ppt': sv.PPT_RELAY.snapshot(), 'hub': sv.STREAM_HUB.snapshot(),
                })
                return True
            try:
                api = sv.STATE.ensure_api()
                if not lid:
                    lives = sv._fresh_live_courses(api, course_name=title, max_age=60.0)
                    if not lives:
                        handler._json({'ok': False, 'error': '现在没有正在直播的课程',
                                       'ppt': sv.PPT_RELAY.snapshot(), 'hub': sv.STREAM_HUB.snapshot()})
                        return True
                    picked_live = sv._pick_best_live_course(lives, course_name=title)
                    lid = str((picked_live or lives[0]).get('id') or '')
                    title = title or str((picked_live or lives[0]).get('name') or '')
                streams = sv.get_streams(api, lid)
                resolved_streams = sv._serialize_live_streams(streams)
                ppt = sv.ppt_stream(streams)
                if not ppt and not resolved_streams:
                    handler._json({'ok': False, 'error': '这堂课没有可用直播流',
                                   'ppt': sv.PPT_RELAY.snapshot(), 'hub': sv.STREAM_HUB.snapshot()})
                    return True
                if not url and ppt:
                    url = ppt.get('rtmp') or ppt.get('hls') or ''
            except Exception as e:                    # noqa: BLE001
                handler._json({'ok': False, 'error': friendly_error(e),
                               'ppt': sv.PPT_RELAY.snapshot(), 'hub': sv.STREAM_HUB.snapshot()})
                return True
        if mode == 'native':
            with sv.STATE.lock:
                sv.STATE.auto.update(phase='playing', lessonId=lid, title=title,
                                     streams=resolved_streams, message='', at=time.time())
            handler._json({'ok': True, 'mode': 'native', 'lessonId': lid, 'title': title,
                           'streams': resolved_streams, 'hub': sv.STREAM_HUB.snapshot(),
                           'ppt': sv.PPT_RELAY.snapshot()})
            return True
        res = sv.PPT_RELAY.start(url, title=title, manual=True,
                                 fps=cfg['ppt']['fps'], quality=cfg['ppt']['quality'])
        if res.get('ok'):
            with sv.STATE.lock:
                sv.STATE.auto.update(phase='playing', lessonId=lid, title=title,
                                     streams=resolved_streams or list(sv.STATE.auto.get('streams') or []),
                                     message='', at=time.time())
        handler._json({**res, 'streams': resolved_streams, 'hub': sv.STREAM_HUB.snapshot(),
                       'ppt': sv.PPT_RELAY.snapshot()})
        return True

    if path == '/api/diagnose':
        net = check_intranet()
        with sv.STATE.lock:
            sv.STATE.net = net
        handler._json({
            'ok': True, 'net': net,
            'hint': ('校内服务可达，正常使用。' if net.get('api')
                     else '校内服务不可达：请连接校园网 WiFi，或启动 EasyConnect VPN 后重试。'),
        })
        return True

    if path == '/api/refresh':
        # 只是重新拉一次列表：复用现有 token，避免频繁 CAS 登录被限流。
        # 真的过期时 _api() 会自动 force 重登一次。
        sv.STATE.load(force=False)
        handler._json(sv.state_payload())
        return True

    if path == '/api/relogin':
        sv.STATE.load(force=True)
        handler._json(sv.state_payload())
        return True

    if path == '/api/login':
        if getattr(sv.JW, 'school', 'hfut') != 'hfut':
            handler._json({'ok': False, 'error': '当前学校模式不启用合工大教室直播'})
            return True
        u = (body.get('username') or '').strip()
        p = body.get('password') or ''
        if not u or not p:
            handler._json({'ok': False, 'error': '学号和密码都要填。'})
            return True
        try:
            api = HfutLive(u, p, use_cache=False)
            api.login(force=True)                # 只登这一次
            where = sv.write_creds(u, p)
            with sv.STATE.lock:
                sv.STATE.api = api
                sv.STATE.username = u
                sv.STATE.no_account = False
                sv.STATE.loaded = False
                sv.STATE.error = ''
                sv.STATE.status = '正在获取最新课表…'
            courses = api.list_lives()           # 复用刚登录的会话
            with sv.STATE.lock:
                sv.STATE.courses = courses
                sv.STATE.courses_at = time.time()
                sv.STATE.no_account = False
                sv.STATE.loaded = True
                sv.STATE.status = f'就绪 · {len(courses)} 场直播'
            handler._json({'ok': True, 'saved': where})
        except Exception as e:                   # noqa: BLE001
            with sv.STATE.lock:
                sv.STATE.error = str(e)
                sv.STATE.status = '加载失败'
            handler._json({'ok': False, 'error': str(e)})
        return True

    if path == '/api/streams':
        if getattr(sv.JW, 'school', 'hfut') != 'hfut':
            handler._json({'ok': False, 'error': '当前学校模式不启用合工大教室直播', 'streams': []})
            return True
        try:
            api = sv.STATE.ensure_api()
            streams = sv.get_streams(api, body.get('id') or '')
            handler._json({'ok': True, 'streams': streams})
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': str(e), 'streams': []})
        return True

    if path == '/api/play':
        if getattr(sv.JW, 'school', 'hfut') != 'hfut':
            handler._json({'ok': False, 'message': '当前学校模式不启用合工大教室直播'})
            return True
        # 已知校内不可达时秒回，不让用户干等超时
        with sv.STATE.lock:
            net = dict(sv.STATE.net)
        if net.get('api') is False:
            handler._json({
                'ok': False,
                'message': '校内服务不可达：连上校园网 WiFi 或 EasyConnect VPN 后再播放',
            })
            return True
        try:
            api = sv.STATE.ensure_api()
            lid = str(body.get('id') or '')
            title = str(body.get('name') or '')
            streams = sv.get_streams(api, lid)
            if not streams:
                handler._json({'ok': False, 'message': '当前教室内无直播信号'})
                return True
            cfg = sv.read_settings()

            # PPT 先嵌进侧栏；勾了 streams.ppt 的话，open_players 会再开一个
            # 独立窗口，三路就和最初版本一致了
            ppt = sv.ppt_stream(streams)
            ppt_ok, ppt_msg = False, ''
            if ppt:
                if HfutLive.stream_alive(ppt.get('hls') or '') is False:
                    ppt_msg = 'PPT 流尚未开播'
                else:
                    res = sv.PPT_RELAY.start(ppt.get('rtmp') or ppt.get('hls') or '',
                                             title=title, fps=cfg['ppt']['fps'],
                                             quality=cfg['ppt']['quality'], manual=True)
                    ppt_ok = bool(res.get('ok'))
                    ppt_msg = '' if ppt_ok else str(res.get('error') or '')
                    if ppt_ok:
                        with sv.STATE.lock:
                            sv.STATE.auto.update(phase='playing', lessonId=lid,
                                                 title=title, message='', at=time.time())

            want_players = bool(cfg['streams'].get('teacher')
                                or cfg['streams'].get('student')
                                or cfg['streams'].get('ppt'))
            if want_players and not HfutLive.find_player():
                handler._json({
                    'ok': ppt_ok,
                    'message': ('PPT 已嵌进侧栏；' if ppt_ok else '')
                               + '没有找到播放器（装 mpv / VLC / PotPlayer 任一即可）',
                    'ppt': ppt_ok,
                })
                return True

            opened, note, not_yet, names = (sv.open_players(api, streams, cfg)
                                            if want_players else (0, '', [], []))
            if names:
                with sv.STATE.lock:
                    sv.STATE.auto.update(lessonId=lid, title=title,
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
            handler._json({'ok': ppt_ok or opened > 0, 'message': '；'.join(bits),
                           'ppt': ppt_ok, 'players': opened})
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'message': friendly_error(e)})
        return True

    if path == '/api/close_players':
        with sv.STATE.lock:
            pids, sv.STATE.player_pids = sv.STATE.player_pids, []
        killed = 0
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
                killed += 1
            except OSError:
                pass
        handler._json({'ok': True, 'killed': killed,
                       'message': f'已关闭 {killed} 个播放器' if killed else '没有正在运行的播放器'})
        return True

    return False
