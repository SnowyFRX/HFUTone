"""雨课堂路由模块（/api/ykt/*）。"""
from __future__ import annotations

import base64
import secrets
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yktapi
import yktapplogin
import yktcore
import yktpool
import yktqr


_YKT_IMG_DOMAINS = yktcore.YKT_IMAGE_DOMAINS


def handle_get(handler, path: str, srv):
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)

    def one(name: str, default: str = '') -> str:
        return (q.get(name) or [default])[0]

    if path == '/api/ykt/accounts':
        pri = srv.YKT.primary_summary()
        handler._json({'ok': True,
                       'primary': pri,
                       'accounts': srv.YKT.pool.list(exclude_user_id=pri.get('userId') or ''),
                       'max': yktpool.MAX_ACCOUNTS})
        return

    if path == '/api/ykt/applogin/page':
        # 人机验证页：内嵌 TCaptcha，滑完 POST 回 /applogin/callback
        html = yktapplogin.captcha_html('/api/ykt/applogin/callback')
        handler._send(200, html.encode('utf-8'), 'text/html; charset=utf-8')
        return

    # 人机验证流程的进度查询。只读，走 GET。
    # 之前只注册在 _ykt_post 里，而前端 appPoll() 用 api() 不带 body 调用 → 发的是
    # GET → 落到这里 404（api() 拿到 !r.ok 直接 throw，而那处 .then 没有 .catch），
    # 于是「验证完不回填页面」：state 从来没被读到过一次，iframe 里的验证页只能干等。
    # 端点同时保留 POST 分支做兼容，但真正的修复是这里必须有。
    if path == '/api/ykt/applogin/state':
        handler._json(srv.APPLOGIN.payload())
        return

    if path == '/api/ykt/state':
        handler._json(srv.YKT.payload())
        return

    # 扫码登录已删除：实测扫码只能拿 web 凭据，而 App 登录一次就能同时
    # 走 App 与网页两套接口（on-lesson 两种头都 200）。同一个账号
    # 只保留一套登录态，留着扫码只会把 App 身份顶掉。

    if path == '/api/ykt/qrframe':
        # 手动/调试用：从正在播的画面里读一次码
        handler._json(srv.qr_from_relay(tries=4))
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
        active_flv = srv.STREAM_HUB.active_channel_url('ppt')
        live_active = bool(srv.PPT_RELAY.running or active_flv or srv.LIVE_QR_WATCHER.snapshot().get('activeCount'))
        if srv.PPT_RELAY.running:
            cur_seq = int(srv.PPT_RELAY.snapshot().get('seq') or 0)
            if since > 0 and cur_seq == since and not force:
                handler._json({'ok': True, 'unchanged': True, 'seq': cur_seq})
                return
            seq, frame, _at = srv.PPT_RELAY.wait_frame(0, timeout=1.0)
            frame = frame or b''
        if not frame:
            w_seq, w_frame, _w_at = srv.LIVE_QR_WATCHER.latest_frame(max_age=2.5)
            if w_frame:
                if since > 0 and w_seq == since and not force:
                    handler._json({'ok': True, 'unchanged': True, 'seq': w_seq})
                    return
                seq, frame = w_seq, w_frame
        if not frame and (force or active_flv) and srv._is_campus_live_reachable():
            src = active_flv
            if not src:
                rtmp_url, hls_url = srv._resolve_ppt_for_course(course_name)
                src = rtmp_url or hls_url
            if src and srv.STREAM_HUB.has_ffmpeg():
                now_g = time.time()
                with srv._LIVE_QR_GRAB_LOCK:
                    cached_ok = (
                        not force
                        and srv._LIVE_QR_GRAB_CACHE['src'] == src
                        and srv._LIVE_QR_GRAB_CACHE['frame']
                        and (now_g - float(srv._LIVE_QR_GRAB_CACHE['at'] or 0.0)) < 1.2
                    )
                    if cached_ok:
                        seq = int(srv._LIVE_QR_GRAB_CACHE['seq'])
                        frame = srv._LIVE_QR_GRAB_CACHE['frame']
                if not frame:
                    grabbed = srv.STREAM_HUB.grab_frame(src, timeout=4.5) or b''
                    if grabbed:
                        with srv._LIVE_QR_GRAB_LOCK:
                            srv._LIVE_QR_GRAB_CACHE['seq'] = int(srv._LIVE_QR_GRAB_CACHE['seq']) + 1
                            srv._LIVE_QR_GRAB_CACHE['src'] = src
                            srv._LIVE_QR_GRAB_CACHE['frame'] = grabbed
                            srv._LIVE_QR_GRAB_CACHE['at'] = time.time()
                            seq = int(srv._LIVE_QR_GRAB_CACHE['seq'])
                        frame = grabbed
                elif since > 0 and seq == since and not force:
                    handler._json({'ok': True, 'unchanged': True, 'seq': seq})
                    return
        if not frame:
            handler._json({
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
        handler._json({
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
        if (handler.headers.get('Sec-Fetch-Site') or '').strip().lower() == 'cross-site':
            handler._send(403, b'forbidden', 'text/plain; charset=utf-8')
            return
        url = one('u').strip()
        if not url or not yktcore.is_safe_public_url(url, allowed_domains=_YKT_IMG_DOMAINS):
            handler._send(400, b'bad url', 'text/plain; charset=utf-8')
            return
        data = srv.YKT.ykt.download(url, referer=yktcore.SERVER + '/')
        if not data:
            yktcore.log(f'[课件] 下载失败 {url[:120]}')
            handler._send(404, b'download failed', 'text/plain; charset=utf-8')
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
        handler._send(200, data, ctype)
        return

    if path == '/api/ykt/profile':
        try:
            user = srv.YKT.ykt.profile() if srv.YKT.logged_in else {}
        except Exception as e:               # noqa: BLE001
            handler._json({'ok': False, 'error': str(e), 'user': {}})
            return
        handler._json({'ok': bool(user.get('name')), 'user': user})
        return

    if path == '/api/ykt/lessons':
        if not srv.YKT.logged_in:
            handler._json({'ok': False, 'error': '未登录'}, 401)
            return
        srv.YKT.refresh()
        handler._json({'ok': not srv.YKT.error, 'error': srv.YKT.error,
                       'lessons': srv.YKT.lessons})
        return

    if path == '/api/ykt/pres':
        lid = one('lesson')
        pid = one('pres')
        try:
            items = srv.YKT.ykt.lesson_info(lid)
            if not items:
                handler._json({'ok': False, 'error': '这堂课还没有推送过课件'})
                return
            # 指定了 pres 就挑那一份，否则取最新的一份
            pick = items[0]
            if pid:
                for it in items:
                    if it.get('id') == pid:
                        pick = it
                        break
            handler._json({'ok': True, 'lessonId': lid, 'presId': pick.get('id'),
                           'title': pick.get('title') or '课堂课件',
                           'slides': pick.get('slides') or [],
                           'currentIndex': pick.get('currentIndex', -1),
                           'total': len(items)})
        except Exception as e:               # noqa: BLE001
            handler._json({'ok': False, 'error': str(e)})
        return

    if path == '/api/ykt/preslist':
        lid = one('lesson')
        try:
            items = srv.YKT.ykt.lesson_info(lid)
            handler._json({'ok': True, 'items': items})
        except Exception as e:               # noqa: BLE001
            handler._json({'ok': False, 'error': str(e), 'items': []})
        return

    if path == '/api/ykt/questions':
        lid = one('lesson')
        if not lid:
            handler._json({'ok': False, 'error': '缺少 lesson', 'items': []})
            return
        try:
            wait = float(one('wait', '12') or 12)
        except ValueError:
            wait = 12.0
        cur_si = 0
        try:
            items, err, cur_si = srv.YKT.ykt.questions(lid, wait)
        except Exception as e:               # noqa: BLE001
            items, err = [], str(e)
        # 注意：**不要**把课件里的预埋未发布题并进 items。
        # 前端 renderQuestions() 会自己从 PRES_CACHE 的 slides 取未发布题，
        # 渲染成「未发布」卡片（带 AI 解析、不给提交按钮）。
        # 若在这里合并，会有两个后果：
        #   · 前端的 pending 去重会把它当成「已发布」，未发布卡片消失；
        #   · autosign 的 AI 自动提交会尝试交这些题（服务端无记录，必失败）。
        handler._json({'ok': not err, 'error': err, 'lessonId': lid,
                       'items': items, 'at': int(time.time()),
                       # 老师当前放映页（0-based，-1 = 没拿到）
                       'currentIndex': (cur_si - 1) if cur_si and cur_si > 0 else -1})
        return

    handler._json({'error': 'unknown ykt endpoint'}, 404)


def handle_post(handler, path: str, srv):
    body = handler._body()

    # ---- 方案 A：App 登录（支持主账号与帮签副账号直登，不切换主账号）----
    if path == '/api/ykt/applogin/start':
        acc = str(body.get('account') or '').strip()
        pwd = str(body.get('password') or '')
        kind = int(body.get('kind') or 1)
        target_aid = str(body.get('accountId') or '').strip()
        create_helper = bool(body.get('createHelper'))
        remark = str(body.get('remark') or '').strip()
        if not acc or not pwd:
            handler._json({'ok': False,
                           'error': '手机号/账号和验证码（或密码）都要填'})
            return
        if target_aid and not srv.YKT.pool.has_account(target_aid):
            handler._json({'ok': False, 'error': '帮签账号不存在或已删除'})
            return
        srv.APPLOGIN.begin(acc, pwd, kind, stage='login',
                           target_account_id=target_aid,
                           create_helper=create_helper,
                           target_remark=remark)
        handler._json({'ok': True, 'state': 'waiting',
                       'page': '/api/ykt/applogin/page'})
        return

    if path == '/api/ykt/applogin/sendsms':
        phone = str(body.get('phone') or body.get('account') or '').strip()
        target_aid = str(body.get('accountId') or '').strip()
        create_helper = bool(body.get('createHelper'))
        remark = str(body.get('remark') or '').strip()
        if not phone:
            handler._json({'ok': False, 'error': '先填手机号'})
            return
        if target_aid and not srv.YKT.pool.has_account(target_aid):
            handler._json({'ok': False, 'error': '帮签账号不存在或已删除'})
            return
        srv.APPLOGIN.begin(phone, '', 3, stage='send',
                           target_account_id=target_aid,
                           create_helper=create_helper,
                           target_remark=remark)
        handler._json({'ok': True, 'state': 'waiting',
                       'page': '/api/ykt/applogin/page'})
        return

    if path == '/api/ykt/applogin/callback':
        ticket = str(body.get('ticket') or '')
        rand = str(body.get('rand') or '')
        with srv.APPLOGIN.lock:
            acc, pwd, kind = srv.APPLOGIN.account, srv.APPLOGIN.password, srv.APPLOGIN.kind
            stage = srv.APPLOGIN.stage
            target_aid = srv.APPLOGIN.target_account_id
            create_helper = srv.APPLOGIN.create_helper
            remark = srv.APPLOGIN.target_remark
            if stage != 'send':
                srv.APPLOGIN.state = 'verifying'
                srv.APPLOGIN.message = '正在登录…'
        if stage == 'send':
            if not acc:
                with srv.APPLOGIN.lock:
                    srv.APPLOGIN.state = 'fail'
                    srv.APPLOGIN.message = '发码会话已失效，请重新填手机号'
                handler._json({'ok': False, 'error': srv.APPLOGIN.message})
                return
            srv.APPLOGIN.mark_sending()
            try:
                sent, why = yktapplogin.send_sms(acc, ticket, rand)
            except Exception as e:               # noqa: BLE001
                sent, why = False, srv.friendly_error(e)
            if sent:
                srv.APPLOGIN.mark_sent()
                handler._json({'ok': True, 'sent': True,
                               'message': '验证码已发送'})
            else:
                with srv.APPLOGIN.lock:
                    srv.APPLOGIN.state = 'fail'
                    srv.APPLOGIN.message = why or '验证码发送失败'
                handler._json({'ok': False, 'error': srv.APPLOGIN.message})
            return
        if not acc or not pwd:
            with srv.APPLOGIN.lock:
                srv.APPLOGIN.state = 'fail'
                srv.APPLOGIN.message = '登录会话已失效，请重新填写账号密码'
            handler._json({'ok': False, 'error': srv.APPLOGIN.message})
            return

        is_helper = bool(create_helper or target_aid)
        tmp_path: Path | None = None
        if is_helper:
            if target_aid:
                if not srv.YKT.pool.has_account(target_aid):
                    with srv.APPLOGIN.lock:
                        srv.APPLOGIN.state = 'fail'
                        srv.APPLOGIN.message = '目标帮签账号不存在或已删除'
                    handler._json({'ok': False, 'error': '目标帮签账号不存在或已删除'})
                    return
                target_store = srv.YKT.pool.get(target_aid).store
            else:
                tmp_path = srv.YKT.pool.root / f'.tmp-ykt-{secrets.token_hex(4)}.json'
                target_store = yktcore.Store(tmp_path)
        else:
            target_store = srv.YKT.ykt.store

        try:
            ok, err, user = yktapplogin.login(
                acc, pwd, ticket, rand, kind, store=target_store)
        except Exception as e:                   # noqa: BLE001
            ok, err, user = False, srv.friendly_error(e), {}
        if ok:
            try:
                ver = yktapplogin.verify_identity(store=target_store)
            except Exception as e:               # noqa: BLE001
                ver = {'ok': False, 'note': srv.friendly_error(e)}
            usable = bool(ver.get('ok'))
            saved_aid = target_aid
            dup_note = ''
            if is_helper:
                target_store.save_app_identity(usable)
                saved_aid, dup_note = srv._commit_helper_store(
                    target_store, user, target_aid=target_aid, remark=remark)
                if dup_note:
                    usable = False
            else:
                yktcore.set_identity(usable, srv.YKT.ykt.store)
                yktcore.set_app_uid((user.get('userId') or '') if usable else '')
                srv.YKT.ykt._clear_runtime_caches()
                if isinstance(user, dict) and user.get('name'):
                    with srv.YKT.ykt._lock:
                        srv.YKT.ykt.user = dict(user)
                try:
                    srv.YKT.refresh(force=True)
                except Exception:                # noqa: BLE001
                    pass

            with srv.APPLOGIN.lock:
                srv.APPLOGIN.state = 'ok' if (usable and not dup_note) else 'fail'
                srv.APPLOGIN.user = user
                srv.APPLOGIN.verify = ver
                srv.APPLOGIN.target_account_id = saved_aid
                srv.APPLOGIN.message = (
                    dup_note or
                    ('帮签账号已就绪' if (is_helper and usable)
                     else ('App 身份可用' if usable
                           else ('App 登录成功，但 ' + (ver.get('note') or '身份不可用'))))
                )
                srv.APPLOGIN.password = ''
            handler._json({'ok': not bool(dup_note), 'name': user.get('name') or '',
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
            with srv.APPLOGIN.lock:
                srv.APPLOGIN.state = 'fail'
                srv.APPLOGIN.message = err or '登录失败'
            handler._json({'ok': False, 'error': err or '登录失败'})
        return

    # ---- 微信扫码登录（同时支持主账号与帮签副账号）----
    if path == '/api/ykt/qrlogin/start':
        target_aid = str(body.get('accountId') or '').strip()
        create_helper = bool(body.get('createHelper'))
        remark = str(body.get('remark') or '').strip()
        if target_aid and not srv.YKT.pool.has_account(target_aid):
            handler._json({'ok': False, 'error': '帮签账号不存在或已删除'})
            return
        res = yktapplogin.qr_pre_info()
        if not res.get('ok'):
            handler._json(res)
            return
        srv.QRLOGIN.begin(res['token'], target_account_id=target_aid,
                          create_helper=create_helper, target_remark=remark)
        handler._json({'ok': True, 'token': res['token'],
                       'qrImage': res.get('qrImage') or '',
                       'qrContent': res.get('qrContent') or ''})
        return

    if path == '/api/ykt/qrlogin/poll':
        with srv.QRLOGIN.lock:
            tok = str(body.get('token') or srv.QRLOGIN.token or '').strip()
            target_aid = srv.QRLOGIN.target_account_id
            create_helper = srv.QRLOGIN.create_helper
            remark = str(body.get('remark') or '').strip()[:24] or srv.QRLOGIN.target_remark
        if not tok:
            handler._json({'ok': False, 'status': 'expired', 'message': '二维码已失效'})
            return
        is_helper = bool(create_helper or target_aid)
        tmp_path = None
        if is_helper:
            if target_aid:
                if not srv.YKT.pool.has_account(target_aid):
                    srv.QRLOGIN.clear()
                    handler._json({'ok': False, 'status': 'fail', 'message': '目标帮签账号不存在或已删除'})
                    return
                target_store = srv.YKT.pool.get(target_aid).store
            else:
                tmp_path = srv.YKT.pool.root / f'.tmp-ykt-qr-{secrets.token_hex(4)}.json'
                target_store = yktcore.Store(tmp_path)
        else:
            target_store = srv.YKT.ykt.store
        res = yktapplogin.qr_poll(tok, store=target_store)
        st = res.get('status')
        if st == 'confirmed':
            user = res.get('user') or {}
            saved_aid = target_aid
            dup_note = ''
            if is_helper:
                saved_aid, dup_note = srv._commit_helper_store(
                    target_store, user, target_aid=target_aid, remark=remark)
            else:
                srv.YKT.ykt._clear_runtime_caches()
                if isinstance(user, dict) and user.get('name'):
                    with srv.YKT.ykt._lock:
                        srv.YKT.ykt.user = dict(user)
                try:
                    srv.YKT.refresh(force=True)
                except Exception:                # noqa: BLE001
                    pass
            srv.QRLOGIN.clear()
            if dup_note:
                handler._json({'ok': False, 'status': 'fail', 'message': dup_note})
                return
            handler._json({'ok': True, 'status': 'confirmed', 'user': user,
                           'accountId': saved_aid, 'isHelper': is_helper,
                           'message': '扫码登录成功'})
            return
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        if st in ('expired', 'fail'):
            srv.QRLOGIN.clear()
        handler._json(res)
        return

    if path == '/api/ykt/qrlogin/cancel':
        srv.QRLOGIN.clear()
        handler._json({'ok': True})
        return

    if path == '/api/ykt/applogin/state':
        handler._json(srv.APPLOGIN.payload())
        return

    if path == '/api/ykt/applogin/cancel':
        srv.APPLOGIN.clear()
        handler._json({'ok': True})
        return

    # 粘贴 web cookie 的入口已删除：App 登录一次就同时覆盖 App 与网页
    # 两套接口，手工粘 cookie 只会带来第二套会互相踢掉的登录态。

    if path == '/api/ykt/logout':
        old_uid = str((srv.YKT.primary_summary() or {}).get('userId') or '').strip()
        srv.YKT.ykt.clear_cookie()
        # 若旧版曾把主账号本人迁移进过帮签池，退出登录时顺手清掉自身残留副本，
        # 避免主号未登录后本人又冒回室友列表。
        if old_uid:
            dup_id = srv.YKT.pool.find_by_user_id(old_uid)
            if dup_id:
                srv.YKT.pool.remove(dup_id)
        with srv.YKT.lock:
            srv.YKT.lessons = []
            srv.YKT.loaded = False
            srv.YKT.status_text = '未登录'
        handler._json({'ok': True, 'primary': srv.YKT.primary_summary()})
        return

    if path == '/api/ykt/refresh':
        srv.YKT.refresh(force=True)
        handler._json(srv.YKT.payload())
        return

    if path == '/api/ykt/checkin':
        lid = str(body.get('lessonId') or '')
        if not lid:
            handler._json({'ok': False, 'error': '缺少 lessonId'})
            return
        with srv.YKT.lock:
            known = next((r for r in srv.YKT.lessons if r['lessonId'] == lid), {})
        try:
            cfg = srv.read_settings()
            res = srv.YKT.ykt.signin_full(
                lid, str(body.get('classroomId') or ''),
                str(body.get('name') or ''),
                allow_wait=bool(body.get('wait')),
                signin_status=known.get('signinStatus') or 0,
                sign_mode=cfg['ykt']['signMode'],
                scan_free_first=bool(cfg['ykt'].get('scanFreeFirst')),
                qr_url=str(body.get('qr') or ''))
        except Exception as e:               # noqa: BLE001
            handler._json({'ok': False, 'error': str(e)})
            return
        # 需要动态码：不把球踢回给用户，直接从正在播的画面里读一次码再签。
        # 课程名必须传下去——一个教室可能同时有多路 PPT 流，按课名才能找对。
        if res.get('status') == 'need_scan' and not str(body.get('qr') or ''):
            grab = srv.qr_from_relay(
                course_name=str(known.get('name') or body.get('name') or ''))
            if grab.get('ok'):
                try:
                    res2 = srv.YKT.ykt.signin_full(
                        lid, str(body.get('classroomId') or ''),
                        str(body.get('name') or ''),
                        allow_wait=False,
                        signin_status=known.get('signinStatus') or 0,
                        sign_mode='scan', qr_url=grab['urls'][0])
                    res2['autoQr'] = True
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
            with srv.YKT.lock:
                for row in srv.YKT.lessons:
                    if row['lessonId'] == lid:
                        row['checkedAt'] = srv.YKT.ykt.store.load_checked().get(lid, '')
                        row['signinStatus'] = 1
            srv.AUTOSIGN.mark_resolved(
                'ykt', lid,
                detail=res.get('detail') or '手动签到成功',
                count_signed=False,
            )
            try:
                srv.AUTOSIGN.record_manual_ykt(
                    lid,
                    str(known.get('name') or body.get('name') or ''),
                    str(res.get('detail') or '手动签到成功'),
                )
            except Exception:                    # noqa: BLE001
                pass
        elif res.get('status') == 'need_scan':
            try:
                srv.AUTOSIGN.mark_ykt_awaiting_scan(
                    lid, verify_blocked=bool(res.get('needUpgrade')))
            except Exception:                    # noqa: BLE001
                pass
        handler._json(res)
        return

    if path == '/api/ykt/checkin_all':
        ids = body.get('items') or []
        if not isinstance(ids, list) or not ids:
            handler._json({'ok': False, 'error': '没有要签到的课堂'})
            return
        if srv.YKT.busy:
            handler._json({'ok': False, 'error': '上一轮签到还没跑完'})
            return
        with srv.YKT.lock:
            srv.YKT.busy = True
        results = []
        try:
            for item in ids:
                lid = str((item or {}).get('lessonId') or '')
                if not lid:
                    continue
                try:
                    _ykt_cfg = srv.read_settings()['ykt']
                    res = srv.YKT.ykt.signin_full(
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
                    grab = srv.qr_from_relay(
                        tries=3,
                        course_name=str(item.get('name') or item.get('courseName') or ''))
                    if grab.get('ok'):
                        try:
                            res2 = srv.YKT.ykt.signin_full(
                                lid, str(item.get('classroomId') or ''),
                                str(item.get('name') or ''),
                                allow_wait=False,
                                signin_status=item.get('signinStatus') or 0,
                                sign_mode='scan', qr_url=grab['urls'][0])
                            res2['autoQr'] = True
                            res = res2
                        except Exception as e:       # noqa: BLE001
                            res['detail'] = (res.get('detail') or '') + \
                                f' · 拿到画面里的码但签到失败：{e}'
                    else:
                        res['detail'] = ((res.get('detail') or '')
                                         + ' · ' + (grab.get('note') or ''))
                if str(res.get('status') or '') in ('checked', 'already'):
                    try:
                        srv.AUTOSIGN.record_manual_ykt(
                            lid,
                            str(item.get('name') or f'课堂 {lid}'),
                            str(res.get('detail') or '签到成功'),
                            trigger='批量签到',
                        )
                    except Exception:            # noqa: BLE001
                        pass
                elif str(res.get('status') or '') == 'need_scan':
                    try:
                        srv.AUTOSIGN.mark_ykt_awaiting_scan(
                            lid, verify_blocked=bool(res.get('needUpgrade')))
                    except Exception:            # noqa: BLE001
                        pass
                results.append(res)
        finally:
            with srv.YKT.lock:
                srv.YKT.busy = False
        srv.YKT.refresh()
        handler._json({'ok': True, 'results': results, 'lessons': srv.YKT.lessons})
        return

    if path == '/api/ykt/accounts':
        # 帮签副账号池：建空白槽位（不切换、不碰主账号）
        name = str(body.get('name') or '').strip()
        try:
            aid = srv.YKT.pool.create_helper(name)
        except ValueError as exc:
            handler._json({'ok': False, 'error': str(exc)})
            return
        pri = srv.YKT.primary_summary()
        handler._json({'ok': True, 'id': aid, 'primary': pri,
                       'accounts': srv.YKT.pool.list(exclude_user_id=pri.get('userId') or '')})
        return

    if path == '/api/ykt/accounts/rename':
        aid = str(body.get('id') or '').strip()
        name = str(body.get('name') or '').strip()
        if not aid or not name:
            handler._json({'ok': False, 'error': '缺少 id 或 name'})
            return
        ok = srv.YKT.pool.rename(aid, name)
        pri = srv.YKT.primary_summary()
        handler._json({'ok': bool(ok), 'primary': pri,
                       'accounts': srv.YKT.pool.list(exclude_user_id=pri.get('userId') or '')})
        return

    if path == '/api/ykt/accounts/remove':
        aid = str(body.get('id') or '').strip()
        if not aid:
            handler._json({'ok': False, 'error': '缺少 id'})
            return
        ok = srv.YKT.pool.remove(aid)
        pri = srv.YKT.primary_summary()
        handler._json({'ok': bool(ok), 'primary': pri,
                       'accounts': srv.YKT.pool.list(exclude_user_id=pri.get('userId') or '')})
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
        if not qr:
            handler._json({'ok': False, 'error': '缺少二维码内容'})
            return
        if not lid:
            handler._json({'ok': False, 'error': '主账号当前没有进行中的共有课，请先刷新课程'})
            return

        pri = srv.YKT.primary_summary()
        helpers = srv.YKT.pool.list(exclude_user_id=pri.get('userId') or '')
        helper_map = {a['id']: a for a in helpers}

        # 组装执行列表：[('__primary__', 主账号名, YKT.ykt), (aid, 室友名, pool.get(aid)), ...]
        plan: list[tuple[str, str, yktapi.Ykt]] = []
        if include_primary:
            plan.append(('__primary__', pri.get('name') or '主账号', srv.YKT.ykt))
        if isinstance(ids, list):
            wanted = [str(x) for x in ids if str(x) in helper_map]
        else:
            wanted = [a['id'] for a in helpers if a.get('hasApp') or a.get('hasWeb')]
        for aid in wanted:
            info = helper_map[aid]
            plan.append((aid, info.get('name') or aid, srv.YKT.pool.get(aid)))

        if not plan:
            handler._json({'ok': False, 'error': '没有可用账号'})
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

        fanout_scan_free = bool((srv.read_settings().get('ykt') or {}).get('scanFreeFirst'))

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
                                     sign_mode='scan', qr_url=qr,
                                     scan_free_first=(fanout_scan_free and aid == '__primary__'),
                                     allow_lid_fetch=False)
                ok_one = r.get('status') in ('checked', 'already')
                not_shared = (not ok_one) and _is_not_in_class(r)
                if ok_one:
                    real_lid = str(r.get('lessonId') or lid).strip() or lid
                    try:
                        inst.store.mark_checked(real_lid)
                    except Exception:            # noqa: BLE001
                        pass
                    if aid == '__primary__':
                        with srv.YKT.lock:
                            for row in srv.YKT.lessons:
                                if str(row.get('lessonId') or '') == real_lid:
                                    try:
                                        row['checkedAt'] = inst.store.load_checked().get(real_lid, '')
                                    except Exception:  # noqa: BLE001
                                        pass
                                    row['signinStatus'] = 1
                        try:
                            autosign = getattr(srv, 'AUTOSIGN', None)
                            if autosign is not None:
                                autosign.mark_resolved('ykt', real_lid, detail='扫码批量签到',
                                                       count_signed=False)
                                autosign.wake_ykt_questions()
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
        handler._json({'ok': ok_cnt == len(plan) - skip_cnt and ok_cnt > 0,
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
            handler._json({'ok': False, 'error': '缺少二维码内容'})
            return
        if not srv.YKT.logged_in:
            handler._json({'ok': False, 'error': '雨课堂未登录'})
            return
        try:
            res = srv.YKT.ykt.signin_full(lid, cid, cname, allow_wait=False,
                                          sign_mode='scan', qr_url=qr,
                                          scan_free_first=bool(
                                              srv.read_settings()['ykt'].get('scanFreeFirst')),
                                          # 有 lessonId 就别在 5 秒窗口里再换一次
                                          allow_lid_fetch=not bool(lid))
        except Exception as exc:                 # noqa: BLE001
            handler._json({'ok': False, 'error': str(exc)[:120]})
            return
        ok = res.get('status') in ('checked', 'already')
        real_lid = str(res.get('lessonId') or lid).strip() or lid
        if ok:
            try:
                srv.YKT.ykt.store.mark_checked(real_lid)
            except Exception:                    # noqa: BLE001
                pass
            with srv.YKT.lock:
                for row in srv.YKT.lessons:
                    if str(row.get('lessonId') or '') == real_lid:
                        try:
                            row['checkedAt'] = srv.YKT.ykt.store.load_checked().get(real_lid, '')
                        except Exception:        # noqa: BLE001
                            pass
                        row['signinStatus'] = 1
            try:
                autosign = getattr(srv, 'AUTOSIGN', None)
                if autosign is not None:
                    autosign.mark_resolved('ykt', real_lid, detail='扫码签到',
                                           count_signed=False)
                    autosign.wake_ykt_questions()
            except Exception as exc:             # noqa: BLE001
                yktcore.log(f'[扫码签到] 同步自动签到引擎失败：{exc}')
            if body.get('fanout') is True:
                f_ids = body.get('accountIds')
                srv._trigger_ykt_qr_fanout(
                    real_lid, cid, cname, qr,
                    account_ids=f_ids if isinstance(f_ids, list) else None,
                )
        handler._json({'ok': ok, 'status': res.get('status'),
                       'detail': res.get('detail'), 'code': res.get('code'),
                       'msg': res.get('msg'),
                       'qrExpired': bool(res.get('qrExpired'))})
        return

    if path == '/api/ykt/mark':
        lid = str(body.get('lessonId') or '')
        if not lid:
            handler._json({'ok': False, 'error': '缺少 lessonId'})
            return
        on = bool(body.get('on', True))
        if on:
            srv.YKT.ykt.store.mark_checked(lid)
        else:
            srv.YKT.ykt.store.unmark_checked(lid)
        with srv.YKT.lock:
            for row in srv.YKT.lessons:
                if row['lessonId'] == lid:
                    row['checkedAt'] = srv.YKT.ykt.store.load_checked().get(lid, '')
                    row['signinStatus'] = 1 if on else 0
        # 同步到自动签到引擎：否则「已签」只改了本地标记，
        # 后台还挂在 need_action 上，红点不消、课件与随堂题也不会开始拉。
        try:
            autosign = getattr(srv, 'AUTOSIGN', None)
            if autosign is not None:
                if on:
                    autosign.mark_resolved('ykt', lid, detail='已手动标记签到',
                                           count_signed=False)
                    # 立刻唤醒，别等下一拍 120 秒
                    autosign.wake_ykt_questions()
                else:
                    autosign.unmark_ykt(lid)
        except Exception as exc:                     # noqa: BLE001
            yktcore.log(f'[标记] 同步自动签到引擎失败：{exc}')
        handler._json({'ok': True})
        return

    if path == '/api/ykt/probe_now':
        # 路线 ② 极速接管：手机官方 App 扫完动态码后，一键立即探一次进班态，
        # 不用干等 15s/45s/120s 下一拍；确认已签后立刻唤醒课件与 AI 随堂题。
        lid = str(body.get('lessonId') or '').strip()
        cid = str(body.get('classroomId') or '').strip()
        cname = str(body.get('name') or '').strip()
        if not lid:
            handler._json({'ok': False, 'error': '缺少 lessonId'})
            return
        if not srv.YKT.logged_in:
            handler._json({'ok': False, 'error': '雨课堂未登录'})
            return
        if not cid or not cname:
            with srv.YKT.lock:
                for row in srv.YKT.lessons:
                    if str(row.get('lessonId') or '') == lid:
                        cid = cid or str(row.get('classroomId') or '')
                        cname = cname or str(row.get('name') or row.get('courseName') or '')
                        break
        pr = srv.YKT.ykt.probe_joined(lid, cid)
        pst = str(pr.get('status') or 'failed')
        if pst == 'checked':
            checked_at = ''
            try:
                checked_at = srv.YKT.ykt.store.load_checked().get(lid, '')
            except Exception:                        # noqa: BLE001
                checked_at = time.strftime('%H:%M')
            with srv.YKT.lock:
                for row in srv.YKT.lessons:
                    if str(row.get('lessonId') or '') == lid:
                        row['checkedAt'] = checked_at or time.strftime('%H:%M')
                        row['signinStatus'] = 1
            try:
                autosign = getattr(srv, 'AUTOSIGN', None)
                if autosign is not None:
                    autosign.mark_resolved('ykt', lid, detail='官方 App 扫码签到已同步',
                                           count_signed=False)
                    autosign.wake_ykt_questions()
            except Exception:                        # noqa: BLE001
                pass
            handler._json({'ok': True, 'status': 'checked',
                           'detail': '已确认签到，正在接管课件与 AI 随堂题'})
            return
        if pst == 'need_scan':
            try:
                autosign = getattr(srv, 'AUTOSIGN', None)
                if autosign is not None:
                    autosign.reset_ykt_probe(lid)
            except Exception:                        # noqa: BLE001
                pass
            handler._json({'ok': True, 'status': 'need_scan',
                           'detail': '服务端尚未同步扫码结果，已切回 15s 快速探测'})
            return
        if pst == 'joined':
            handler._json({'ok': True, 'status': 'joined',
                           'detail': '已进班（老师暂未开启考勤活动）'})
            return
        if pst == 'ended':
            handler._json({'ok': True, 'status': 'ended',
                           'detail': '该课堂已结束'})
            return
        handler._json({'ok': False, 'status': pst,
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
            cred = srv.YKT.ykt.creds_for(lid)
            bearer = cred.bearer
        except Exception:                    # noqa: BLE001
            pass
        out = srv.YKT.ykt.submit_auto(pid, ptype, result, dt, bearer=bearer,
                                      lesson_id=lid)
        handler._json(out)
        return

    handler._json({'error': 'unknown ykt endpoint'}, 404)
