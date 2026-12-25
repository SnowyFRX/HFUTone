"""学习通路由模块（/api/cx/*）。"""
from __future__ import annotations

import base64
import os
import tempfile
import time
import urllib.parse
from pathlib import Path

import cxapi
import cxchat
import cxinteract
import cxsign
import jwschedule
import yktcore
import yktqr


def handle_get(handler, path: str, srv):
    """学习通 GET 路由。签到是写操作，全在 POST 那边。"""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)

    def one(name: str, default: str = '') -> str:
        return (q.get(name) or [default])[0]

    if path == '/api/cx/interactions':
        api = srv.CX.signer.api
        items = srv.CX_INTERACT.list_interactions(
            api, srv.CX.signer.cached_raw_interactions(), allowed_types=(42, 43, 14, 11, 5))
        srv._maybe_schedule_auto_quiz(api, items)
        handler._json({'ok': True, 'items': items})
        return

    if path == '/api/cx/pick':
        active_id = one('activeId').strip()
        if not active_id:
            handler._json({'ok': False, 'state': 'error',
                           'picked': False, 'chosen': [], 'error': '缺少 activeId'})
            return
        handler._json(srv.CX_INTERACT.pick_attend(srv.CX.signer.api, active_id))
        return

    if path == '/api/cx/interaction/detail':
        typ = cxapi._int(one('type', '0'), 0)
        active_id = one('activeId').strip()
        if not active_id:
            handler._json({'ok': False, 'error': '缺少 activeId'})
            return
        api = srv.CX.signer.api
        if typ == 42:
            handler._json(srv.CX_INTERACT.quiz_detail(api, active_id))
            return
        if typ == 43:
            handler._json(srv.CX_INTERACT.vote_detail(api, active_id))
            return
        if typ == 14:
            handler._json(srv.CX_INTERACT.questionnaire_detail(api, active_id))
            return
        if typ == 5:
            handler._json(srv.CX_INTERACT.topic_detail(api, active_id))
            return
        handler._json({'ok': False, 'error': '该互动类型将在后续步骤支持'})
        return

    if path == '/api/cx/captcha/start':
        # 取一张滑块验证码：返回背景/拼图地址 + token/iv/ts，前端拖完再回来换 validate
        ref = one('referer') or 'https://mobilelearn.chaoxing.com/'
        try:
            data = cxapi.CxCaptcha().fetch(ref)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        if not data.get('ok'):
            handler._json(data)
            return

        def _proxy(u: str) -> str:
            return '/api/cx/captcha/img?u=' + urllib.parse.quote(u, safe='') if u else ''
        data['bg'] = _proxy(data.get('bg') or '')
        data['slice'] = _proxy(data.get('slice') or '')
        handler._json(data)
        return

    if path == '/api/cx/captcha/img':
        # 验证码图在 captcha-b.chaoxing.com，带 Referer 才给，走本地代理也避开前端跨域
        u = one('u')
        if not cxinteract._is_allowed_url(u, ('chaoxing.com', 'cldisk.com')):
            handler._send(400, b'bad url', 'text/plain; charset=utf-8')
            return
        try:
            raw = yktcore.fetch_bytes(u, referer='https://captcha.chaoxing.com/',
                                      timeout=20)
        except Exception:                        # noqa: BLE001
            raw = None
        if not raw:
            handler._send(502, b'no image', 'text/plain; charset=utf-8')
            return
        handler._send(200, raw, 'image/png')
        return

    if path == '/api/cx/im/session':
        handler._json(srv.im_session())
        return

    if path == '/api/cx/im/status':
        handler._json(srv.CX_IM.status_payload())
        return

    if path == '/api/cx/state':
        out = srv.CX.payload()
        # 账号被封期间前端要显示横幅并置灰按钮
        try:
            until = cxapi.blocked_until(getattr(srv.CX.signer.api, 'block_path', None))
        except Exception:                        # noqa: BLE001
            until = 0.0
        out['blockedUntil'] = int(until * 1000) if until else 0
        out['blockedText'] = (
            '学习通账号受限，' + time.strftime('%m-%d %H:%M', time.localtime(until)) + ' 解除'
            if until else '')
        handler._json(out)
        return

    if path == '/api/cx/accounts':
        handler._json(srv._cx_accounts_payload())
        return

    if path == '/api/cx/qr/new':
        mode = one('mode') or 'normal'
        if mode == 'add':
            try:
                store = cxapi.CxStore(
                    path=None, unique_id=srv.CX_POOL.unique_id, persist=False)
                api = cxapi.Cx(store=store,
                               block_path=yktcore.CONFIG_DIR / 'cx-block-add.json')
                data = api.login_qr_new()
                with srv.CX.lock:
                    srv._QR_ADD.update({'store': store, 'api': api,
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
                handler._json({'ok': bool(data.get('uuid')), 'uuid': data.get('uuid'),
                               'enc': data.get('enc'), 'img': img, 'mode': 'add'})
            except Exception as e:                  # noqa: BLE001
                handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        handler._json({'ok': False, 'error': '仅支持 mode=add，普通扫码请使用 /api/cx/qr'})
        return

    if path == '/api/cx/qr':
        # 取一个二维码登录用的 uuid/enc。图由前端用 uuid 画，不依赖外链。
        try:
            # P1-2R：同样用临时 store，避免扫码登录把新账号写进旧账号文件
            _store_n = cxapi.CxStore(
                path=None, unique_id=srv.CX_POOL.unique_id, persist=False)
            _api_n = cxapi.Cx(
                store=_store_n,
                block_path=yktcore.CONFIG_DIR / 'cx-block-add.json')
            data = _api_n.login_qr_new()
            with srv.CX.lock:
                srv.CX.qr_uuid = data['uuid']
                srv.CX.qr_enc = data['enc']
                srv.CX.qr_state = 'waiting'
                srv.CX.qr_msg = '等待扫码…'
                srv.CX.qr_born = time.time()
                srv._QR_NORMAL.update({'store': _store_n, 'api': _api_n})
            if not data['uuid']:
                handler._json({'ok': False, 'error': '取二维码失败'})
                return
            # 只回 uuid：图片让前端单独请求。合成一次返回看着省往返，
            # 实际是把 refreshQRCode(1.9s) 和 createqr(0.4s) 串起来等，
            # 用户感知反而更慢。
            handler._json({'ok': True, 'uuid': data['uuid'], 'enc': data['enc']})
        except Exception as e:                   # noqa: BLE001
            with srv.CX.lock:
                srv.CX.qr_state = 'error'
                srv.CX.qr_msg = srv.friendly_error(e)
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
        return

    if path == '/api/cx/qr/img':
        # createqr 直接给图片（270x270 PNG），前端拿 <img> 显示就行，
        # 不需要在浏览器里画二维码。带 Referer 才给，所以走本地代理。
        u = one('uuid')
        if not u:
            handler._send(400, b'need uuid', 'text/plain; charset=utf-8')
            return
        url = (cxapi.PASSPORT + '/createqr?' +
               urllib.parse.urlencode({'uuid': u, 'fid': '-1', 'type': '3'}))
        # 必须带上取码时的会话 cookie：createqr 用匿名会话会被服务端当成
        # 另一个会话，轮询那边立刻回「会话已失效」。
        # P1-1（2026-12-17 第三轮审查）：取码走的是 _QR_NORMAL 的临时 store，
        # 这里若还传 CX.signer.api.cookie，就是拿旧账号/空的会话去要图。
        with srv.CX.lock:
            _qr_api = srv._QR_NORMAL.get('api')
        _qr_cookie = _qr_api.cookie if _qr_api is not None else srv.CX.signer.api.cookie
        try:
            raw = yktcore.fetch_bytes(url, referer=cxapi.PASSPORT + '/login',
                                      cookie=_qr_cookie, timeout=20)
        except Exception:                        # noqa: BLE001
            raw = None
        if not raw:
            handler._send(502, b'no image', 'text/plain; charset=utf-8')
            return
        handler._send(200, raw, 'image/png')
        return

    if path == '/api/cx/qr/poll':
        # 前端每 2 秒问一次。扫码成功后就拉用户信息（拿 sc/cid）。
        mode = one('mode') or 'normal'
        if mode == 'add':
            with srv.CX.lock:
                api_add = srv._QR_ADD.get('api')
                uid_add = str(srv._QR_ADD.get('uuid') or '')
                enc_add = str(srv._QR_ADD.get('enc') or '')
                remark_add = str(srv._QR_ADD.get('remark') or '')
            if api_add is None or not uid_add:
                handler._json({'ok': False, 'state': 'idle', 'message': '没有二维码'})
                return
            try:
                state, msg = api_add.login_qr_poll(uid_add, enc_add)
            except Exception as e:                  # noqa: BLE001
                handler._json({'ok': False, 'state': 'error',
                               'message': srv.friendly_error(e)})
                return
            if state == 'ok':
                ok, msg = api_add.refresh_user()
                if not ok:
                    handler._json({'ok': False, 'state': 'fail', 'message': msg})
                    return
                user_info = {'uid': api_add.uid, 'name': api_add.name,
                             'school': api_add.school}
                new_uid = srv.CX_POOL.add_from_temp_store(
                    api_add.store, user_info, make_active=False)
                if remark_add:
                    srv.CX_POOL.rename(new_uid, remark_add)
                try:
                    cxapi.clear_block(yktcore.CONFIG_DIR / 'cx-block-add.json')
                except Exception:                # noqa: BLE001
                    pass
                with srv.CX.lock:
                    srv._QR_ADD.update({'store': None, 'api': None,
                                        'uuid': '', 'enc': '', 'remark': ''})
                handler._json({'ok': True, 'state': 'ok', 'uid': new_uid,
                               'message': '副账号已添加'})
            else:
                handler._json({'ok': False, 'state': state, 'message': msg})
            return
        with srv.CX.lock:
            uid, enc = srv.CX.qr_uuid, srv.CX.qr_enc
        if not uid:
            handler._json({'ok': False, 'state': 'idle', 'message': '没有二维码'})
            return
        try:
            # P1-2R：normal 模式从临时会话取 api，不要碰 CX.signer.api
            with srv.CX.lock:
                api_qr = srv._QR_NORMAL.get('api') or srv.CX.signer.api
            state, msg = api_qr.login_qr_poll(uid, enc)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'state': 'error',
                           'message': srv.friendly_error(e)})
            return
        with srv.CX.lock:
            srv.CX.qr_state = state
            srv.CX.qr_msg = msg
            if state in ('ok', 'fail', 'expired'):
                srv.CX.qr_uuid = ''
        if state == 'ok':
            _switched = srv._cx_promote_login_if_needed(api_qr)
            with srv.CX.lock:
                srv._QR_NORMAL.clear()
            if _switched:
                srv._reset_cx_runtime_for_switch()
            else:
                srv.CX_INTERACT.clear_cache()
                srv.CX_IM.notify_login_changed()
        handler._json({'ok': state == 'ok', 'state': state, 'message': msg,
                       'loggedIn': srv.CX.logged_in,
                       'profile': srv.CX.signer.profile() if srv.CX.logged_in else {}})
        return

    if path == '/api/cx/courses':
        # 返回已登录学习通的课程清单，供「按课程定制签到策略」下拉选择。
        # 未激活的班不一定在 backclazzdata 里，所以再合并班级群签到出现过的课程。
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        force = '1' in (qs.get('force') or [])
        rows = []
        seen_ids = set()
        if srv.CX.logged_in:
            try:
                for c in (srv.CX.signer.api.courses(include_rest=True, force=force) or []):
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
            for c in (getattr(srv.CX.signer, 'extra_courses', None) or []):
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
            with srv.YKT.lock:
                ykt_courses = [dict(r) for r in (srv.YKT.lessons or [])]
            for r in ykt_courses:
                cid = str(r.get('courseId') or '').strip()
                nm = str(r.get('courseName') or r.get('name') or '').strip()
                if cid and nm and cid not in seen_ids:
                    seen_ids.add(cid)
                    rows.append({'courseId': cid, 'name': nm, 'teacher': '',
                                 'inactive': False, 'from': 'ykt'})
            for cid, nm in (srv.YKT.ykt.known_courses() or {}).items():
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
            jw_data = srv.JW.cached_payload(cached=True)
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
        handler._json({'ok': True, 'courses': rows})
        return

    if path == '/api/cx/face':
        uid = str(srv.CX.signer.api.uid or '')
        fp = Path(cxapi.local_face_path(uid))
        saved = cxapi.has_local_face(uid)
        if one('img') == '1':
            if not saved:
                handler._send(404, b'no local face', 'text/plain; charset=utf-8')
                return
            try:
                handler._send(200, fp.read_bytes(), 'image/jpeg')
            except OSError:
                handler._send(500, b'read error', 'text/plain; charset=utf-8')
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
        handler._json({'ok': True, 'saved': saved, 'size': size, 'updatedAt': updated})
        return

    if path == '/api/cx/place/search':
        # 设置页「输入地名找坐标」：腾讯 WebService 搜索，key 用用户自己配的
        kw = one('kw').strip()
        if not kw:
            handler._json({'ok': False, 'error': '要关键词'})
            return
        cx_cfg = srv.read_settings()['cx']
        key = str(cx_cfg.get('mapKey') or '')
        city = one('city') or str(cx_cfg.get('mapCity') or '')
        try:
            import cxgeo
            items, err = cxgeo.search(kw, key, region=city)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        handler._json({'ok': False, 'error': err} if err
                      else {'ok': True, 'places': items})
        return

    if path == '/api/cx/place/suggest':
        # 设置页输入框的联想：边打字边给候选，走腾讯 suggestion 接口
        kw = one('kw').strip()
        cx_cfg = srv.read_settings()['cx']
        key = str(cx_cfg.get('mapKey') or '')
        city = one('city') or str(cx_cfg.get('mapCity') or '')
        if not kw:
            handler._json({'ok': True, 'places': []})
            return
        try:
            import cxgeo
            items, err = cxgeo.suggest(kw, key, region=city, limit=6)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e), 'places': []})
            return
        handler._json({'ok': False, 'error': err, 'places': []} if err
                      else {'ok': True, 'places': items})
        return

    if path == '/api/cx/scan':
        # 只读地扫一遍课程活动。放 GET 是因为它不改服务端状态。
        # fast=1：先返回已激活课程的结果，未激活的放后台补扫。
        handler._json(srv.CX.scan(force=(one('force') != '0'),
                                  fast=(one('fast') == '1')))
        return

    handler._json({'error': 'unknown endpoint'}, 404)


def handle_post(handler, path: str, srv):
    body = handler._body()

    if path == '/api/cx/interaction/submit':
        typ = cxapi._int(body.get('type'), 0)
        active_id = str(body.get('activeId') or '').strip()
        course_id = str(body.get('courseId') or '').strip()
        class_id = str(body.get('classId') or '').strip()
        answers = body.get('answers')
        if not active_id or not isinstance(answers, dict):
            handler._json({'ok': False, 'msg': '参数不完整', 'code': 'invalid_param'})
            return
        api = srv.CX.signer.api
        if typ == 42:
            res = srv.CX_INTERACT.quiz_submit(
                api, course_id, class_id, active_id, answers)
            if res.get('ok') or res.get('code') in ('already_submitted', 'ended'):
                srv._cancel_auto_quiz(getattr(api, 'uid', ''), active_id)
            handler._json(res)
            return
        if typ == 43:
            if not answers:
                handler._json({'ok': False, 'msg': '请选择投票选项', 'code': 'invalid_param'})
                return
            qid = next(iter(answers))
            opt = answers.get(qid)
            if isinstance(opt, list):
                opt = opt[0] if opt else ''
            handler._json(srv.CX_INTERACT.vote_submit(
                api, course_id, class_id, active_id,
                str(qid), str(opt or '')))
            return
        if typ == 14:
            handler._json(srv.CX_INTERACT.questionnaire_submit(
                api, course_id, class_id, active_id, answers))
            return
        if typ == 5:
            reply_txt = str(answers.get('reply') or '').strip()
            handler._json(srv.CX_INTERACT.topic_reply(
                api, course_id, class_id, active_id, reply_txt))
            return
        handler._json({'ok': False, 'msg': '该互动类型将在后续步骤支持', 'code': 'unsupported'})
        return

    if path == '/api/cx/accounts':
        action = str(body.get('action') or '').strip()
        if action == 'switch':
            uid = str(body.get('uid') or '').strip()
            if not any(str(a.get('uid') or '') == uid
                       for a in (srv.CX_POOL.list_accounts().get('accounts') or [])):
                handler._json({'ok': False, 'error': '账号不存在'})
                return
            if srv.CX_POOL.active_uid() == uid:
                handler._json({'ok': True})
                return
            # P1-1（2026-12-17 审查）：顺序必须先是 set_active 再 reset。
            # _reset_cx_runtime_for_switch 里会 CX_IM.notify_login_changed()，
            # 那一刻 im 线程读 CX.signer 拿到的必须是**新账号**；反过来写的话
            # IM 按旧号重连、旧号群消息又因 account_uid != active_uid 被丢弃，
            # 新号秒签静默失效。
            srv.CX_POOL.set_active(uid)
            srv._reset_cx_runtime_for_switch()
            handler._json({'ok': True})
            return
        if action == 'rename':
            uid = str(body.get('uid') or '').strip()
            remark = str(body.get('remark') or '').strip()
            if not srv.CX_POOL.rename(uid, remark):
                handler._json({'ok': False, 'error': '账号不存在'})
                return
            handler._json({'ok': True})
            return
        if action == 'remove':
            uid = str(body.get('uid') or '').strip()
            old_active = srv.CX_POOL.active_uid()
            if not srv.CX_POOL.remove(uid):
                handler._json({'ok': False, 'error': '账号不存在'})
                return
            srv._cancel_all_auto_quiz(uid)
            srv.CX_INTERACT.clear_cache(uid)
            if old_active == uid:
                srv._reset_cx_runtime_for_switch()
            handler._json({'ok': True})
            return
        if action == 'add':
            phone = str(body.get('phone') or '').strip()
            pwd = str(body.get('password') or '')
            remark = str(body.get('remark') or '').strip()
            if not phone or not pwd:
                handler._json({'ok': False, 'error': '要手机号和密码'})
                return
            try:
                store = cxapi.CxStore(
                    path=None, unique_id=srv.CX_POOL.unique_id, persist=False)
                api_add = cxapi.Cx(
                    store=store,
                    block_path=yktcore.CONFIG_DIR / 'cx-block-add.json')
                ok, msg = api_add.login_by_password(phone, pwd)
                if not ok:
                    handler._json({'ok': False, 'error': msg})
                    return
                ok, msg = api_add.refresh_user()
                if not ok:
                    handler._json({'ok': False, 'error': msg})
                    return
                user_info = {'uid': api_add.uid, 'name': api_add.name,
                             'school': api_add.school}
                new_uid = srv.CX_POOL.add_from_temp_store(
                    store, user_info, make_active=False)
                if remark:
                    srv.CX_POOL.rename(new_uid, remark)
                try:
                    cxapi.clear_block(yktcore.CONFIG_DIR / 'cx-block-add.json')
                except Exception:                # noqa: BLE001
                    pass
            except Exception as e:                  # noqa: BLE001
                handler._json({'ok': False, 'error': srv.friendly_error(e)})
                return
            handler._json({'ok': True, 'uid': new_uid})
            return
        handler._json({'ok': False, 'error': '未知操作'})
        return

    if path == '/api/cx/accounts/refresh':
        for a in (srv.CX_POOL.list_accounts().get('accounts') or []):
            uid = str(a.get('uid') or '')
            slot = srv.CX_POOL.get(uid)
            if slot is None:
                srv.CX_POOL.set_status(uid, 'expired')
                continue
            try:
                ok, _msg = slot.api.refresh_user()
            except Exception:                       # noqa: BLE001
                ok = False
            srv.CX_POOL.set_status(uid, 'ok' if ok else 'expired')
        handler._json(srv._cx_accounts_payload())
        return

    if path == '/api/cx/login':
        phone = str(body.get('phone') or '').strip()
        pwd = str(body.get('password') or '')
        if not phone or not pwd:
            handler._json({'ok': False, 'error': '要手机号和密码'})
            return
        # P1-2R（2026-12-17 第二轮审查）：**一律**用临时 store 登录。
        # login_by_password 内部的 _absorb_cookies() / refresh_user() 会在
        # promote 之前就把 cookie 和 user 写进 self.store —— 若用 CX.signer.api，
        # 那是当前活跃账号的文件，新账号凭据会直接覆写旧账号（并污染内存槽位）。
        # 只有临时 store（persist=False）能保证「登录期间不碰任何账号文件」。
        try:
            store = cxapi.CxStore(
                path=None, unique_id=srv.CX_POOL.unique_id, persist=False)
            api_login = cxapi.Cx(
                store=store,
                block_path=yktcore.CONFIG_DIR / 'cx-block-add.json')
            ok, msg = api_login.login_by_password(phone, pwd)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        with srv.CX.lock:
            srv.CX.error = '' if ok else msg
        if ok:
            if srv._cx_promote_login_if_needed(api_login):
                # 换了账号：旧号的 AUTOSIGN 追踪、群聊池、IM 去重游标都要清。
                # 该函数内部已经调过 CX_INTERACT.clear_cache() 与
                # CX_IM.notify_login_changed()，这里不再重复触发。
                srv._reset_cx_runtime_for_switch()
            else:
                srv.CX_INTERACT.clear_cache()
                srv.CX_IM.notify_login_changed()
        handler._json({'ok': ok, 'error': '' if ok else msg,
                       'profile': srv.CX.signer.profile() if ok else {}})
        return

    if path == '/api/cx/logout':
        try:
            srv.CX.signer.api.logout()
        except Exception:                        # noqa: BLE001
            pass
        try:
            if hasattr(srv.CX.signer, 'clear_runtime_cache'):
                srv.CX.signer.clear_runtime_cache()
        except Exception:                        # noqa: BLE001
            pass
        with srv.CX.lock:
            srv.CX.qr_uuid = srv.CX.qr_enc = ''
            srv.CX.qr_state = 'idle'
            # 登出时把临时扫码会话一并丢掉，避免残留旧 store
            srv._QR_NORMAL.clear()
        srv._cancel_all_auto_quiz()
        srv._reset_cx_runtime_for_switch()
        handler._json({'ok': True})
        return

    if path == '/api/cx/im/reconnect':
        srv.CX_IM.notify_login_changed()
        handler._json(srv.CX_IM.status_payload())
        return

    if path == '/api/cx/scan':
        out = srv.CX.scan(force=bool(body.get('force', True)),
                          fast=bool(body.get('fast', False)))
        try:
            until = cxapi.blocked_until(getattr(srv.CX.signer.api, 'block_path', None))
        except Exception:                        # noqa: BLE001
            until = 0.0
        out['blockedUntil'] = int(until * 1000) if until else 0
        if until:
            out['blockedText'] = ('学习通账号受限，'
                                  + time.strftime('%m-%d %H:%M', time.localtime(until))
                                  + ' 解除')
        handler._json(out)
        return

    if path == '/api/cx/sign':
        item = body.get('item') or {}
        if not isinstance(item, dict) or not item.get('activeId'):
            handler._json({'ok': False, 'error': '缺少签到项'})
            return
        enc_arg = str(body.get('enc') or '')
        code_arg = str(body.get('code') or '')
        qr_note = ''
        # 群聊里拿到的活动只给了 activeId：签到类型（普通/二维码/手势/位置/
        # 签到码）得问一次活动详情。cxsign 内部对"课程中心扫出来的"项会自己
        # 补，但这条路进来的项没有 signType，先在这儿补齐再走同一套分支。
        if not str(item.get('signType') or ''):
            try:
                info = srv.CX.signer.api.active_info(str(item.get('activeId') or ''))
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
            grab = srv.grab_cx_qr_from_ppt(
                course_name=str(item.get('courseName') or ''), tries=2)
            if grab.get('ok'):
                try:
                    qr_data, qr_err = srv.CX.signer.parse_qr(grab['urls'][0])
                except Exception as e:           # noqa: BLE001
                    qr_data, qr_err = {}, srv.friendly_error(e)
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
            mem = (srv.read_settings()['cx'].get('locationMemory') or {}).get(
                str(item.get('courseId') or '')) or {}
        except Exception:                        # noqa: BLE001
            mem = {}
        body_lat = srv._num(body.get('lat'))
        body_lng = srv._num(body.get('lng'))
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
                    cxapi.save_local_face(face_raw, str(srv.CX.signer.api.uid or ''))
            except Exception as e:               # noqa: BLE001
                if face_tmp:
                    try:
                        os.remove(face_tmp)
                    except OSError:
                        pass
                handler._json({'ok': False, 'error': f'人脸图片解析失败：{srv.friendly_error(e)}'})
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
                handler._json({'ok': False, 'error': f'照片解析失败：{srv.friendly_error(e)}'})
                return
        try:
            srv.CX.sync_location()
            res = srv.CX.signer.sign(
                item,
                pattern=str(body.get('pattern') or ''),
                code=code_arg,
                enc=enc_arg,
                enc2=str(body.get('enc2') or ''),
                address=str(body.get('address') or mem.get('address') or ''),
                lat=body_lat if body_lat is not None else mem.get('lat'),
                lng=body_lng if body_lng is not None else mem.get('lng'),
                validate=str(body.get('validate') or ''),
                photo_path=photo_tmp,
                face_path=face_tmp,
                with_face=bool(body.get('face') or face_tmp),
                # 默认自动探测；只有弹层里手填坐标那次显式传 probe=false
                probe=body.get('probe') is not False,
                # 用户手动点的签到：永远允许探测，不受自动路径的冷却限制
                trigger='manual',
            )
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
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
                    srv.write_settings({'cx': {'locationMemory': {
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
            srv.AUTOSIGN.mark_resolved(
                'cx', str(item.get('activeId') or ''),
                detail=res.get('detail') or '手动签到成功',
                count_signed=False,
            )
            try:
                srv.AUTOSIGN.record_manual_signin(
                    'cx', str(item.get('activeId') or ''),
                    str(item.get('courseName') or item.get('name') or ''),
                    str(res.get('detail') or '手动签到成功'),
                )
            except Exception:                    # noqa: BLE001
                pass
            fanout_flag = body.get('fanout')
            if fanout_flag is not False:
                f_uids = body.get('fanoutUids')
                srv._trigger_cx_fanout(
                    str(srv.CX.signer.api.uid or ''),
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
        handler._json(res)
        return

    if path == '/api/cx/face':
        action = str(body.get('action') or '').strip()
        uid = str(srv.CX.signer.api.uid or '')
        if action == 'clear':
            removed = cxapi.clear_local_face(uid)
            handler._json({'ok': True, 'saved': False, 'removed': removed})
            return
        b64 = str(body.get('image') or '').strip()
        if not b64:
            handler._json({'ok': False, 'error': '缺少图片数据'})
            return
        try:
            raw_b64 = b64.split(',', 1)[1] if ',' in b64 else b64
            raw = base64.b64decode(raw_b64)
            if not raw:
                raise ValueError('空的图片数据')
            cxapi.save_local_face(raw, uid)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        handler._json({'ok': True, 'saved': True})
        return

    if path == '/api/cx/sign_all':
        try:
            srv.CX.sync_location()
            res = srv.CX.signer.sign_all_auto(
                address=str(body.get('address') or ''),
                lat=srv._num(body.get('lat')), lng=srv._num(body.get('lng')))
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        for row in (res.get('done') or []):
            try:
                srv.AUTOSIGN.record_manual_signin(
                    'cx', str(row.get('activeId') or ''),
                    str(row.get('courseName') or row.get('name') or ''),
                    str(row.get('detail') or '签到成功'),
                    trigger='一键签到',
                )
            except Exception:                    # noqa: BLE001
                pass
        handler._json({'ok': True, **res})
        return

    if path == '/api/cx/im/events':
        # 前端环信 Web SDK 收到的群消息，把里头的签到活动交过来。
        # 群消息只能由客户端 SDK 拿（REST 没有历史消息接口），所以这条路
        # 是「群聊签到」唯一的数据来源。同时触发后端 IM 秒签队列。
        items = body.get('items')
        if not isinstance(items, list):
            handler._json({'ok': False, 'error': 'items 要数组'})
            return
        realtime = bool(body.get('realtime', True))
        # P1-4：前端推来的消息属于「当前活跃账号」，显式标记归属
        _cur_uid = str(getattr(srv.CX.signer.api, 'uid', '') or '')
        added = cxsign.set_chat_signs(items, account_uid=_cur_uid)
        queued = srv.AUTOSIGN.on_im_events(items, realtime=realtime)
        if added:
            yktcore.log(f'[群聊] 收到 {added} 条新活动（共 {len(cxsign._CHAT_SIGNS)} 条，入秒签队 {queued} 条）')
        handler._json({'ok': True, 'added': added, 'queued': queued,
                       'total': len(cxsign._CHAT_SIGNS)})
        return

    if path == '/api/cx/captcha/verify':
        x = body.get('x')
        token = str(body.get('token') or '')
        iv = str(body.get('iv') or '')
        ts = int(body.get('ts') or 0)
        ref = str(body.get('referer') or 'https://mobilelearn.chaoxing.com/')
        if x is None or not token:
            handler._json({'ok': False, 'error': '缺少 x 或 token'})
            return
        try:
            val, err = cxapi.CxCaptcha().submit(float(x), token, ref, iv=iv, ts=ts)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        handler._json({'ok': bool(val), 'validate': val, 'error': err})
        return

    if path == '/api/cx/chat/scan':
        # 群聊里的签到通知（环信 IM）。课程中心不收录的班只有这条路能看到。
        # 只做"刷新一次最近消息"，不是常驻监听。
        im = (srv.CX.signer.api.store.get_user() or {}).get('imAccount') or {}
        user = str(im.get('userName') or '')
        pwd = str(im.get('password') or '')
        if not user or not pwd:
            handler._json({'ok': False, 'error': '没有 IM 账号：在学习通里重新登录一次即可'})
            return
        try:
            tok, err = cxchat.login(user, pwd)
            if err:
                handler._json({'ok': False, 'error': err})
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
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        handler._json({'ok': True, 'groups': len(groups), 'items': acts,
                       'at': int(time.time())})
        return

    if path == '/api/cx/qr_image':
        # 从一张图里读学习通签到码。桌面版可以直接截屏/存图，安卓可以截屏后
        # 分享/粘贴进来 —— 没有直播流的学校靠这条也能免手抄。
        # 仅接受 base64 图片数据，拒绝从请求体读取任意本机路径。
        b64 = str(body.get('image') or '').strip()
        raw = b''
        try:
            if b64:
                if ',' in b64:
                    b64 = b64.split(',', 1)[1]
                if len(b64) > 12 * 1024 * 1024:
                    handler._json({'ok': False, 'error': '图片数据过大'}, code=400)
                    return
                raw = base64.b64decode(b64)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        if not raw:
            handler._json({'ok': False, 'error': '没有图片'})
            return
        if not yktqr.decoder_available():
            handler._json({'ok': False,
                           'error': '这台设备上没有可用的二维码解码器'
                                    '（桌面需要 opencv-python-headless，安卓随包自带）'})
            return
        codes = yktqr.decode_bytes(raw)
        cx_codes = yktqr.pick_cx(codes)
        if not cx_codes:
            handler._json({'ok': False, 'error': '图里没找到学习通签到码',
                           'codes': codes[:3]})
            return
        try:
            data, err = srv.CX.signer.parse_qr(cx_codes[0])
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        handler._json({'ok': not err, 'data': data, 'error': err,
                       'code': cx_codes[0]})
        return

    if path == '/api/cx/qr_parse':
        text = str(body.get('text') or '')
        if not text:
            handler._json({'ok': False, 'error': '没有二维码内容'})
            return
        try:
            data, err = srv.CX.signer.parse_qr(text)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': srv.friendly_error(e)})
            return
        handler._json({'ok': not err, 'data': data, 'error': err})
        return

    handler._json({'error': 'unknown endpoint'}, 404)
