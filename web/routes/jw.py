"""双校教务系统路由模块（/api/jw/*）。"""
from __future__ import annotations

import urllib.parse

import jwapi
import jwnews
import webvpn


def _safe_active_jw_creds(read_active_jw_creds, jw) -> tuple[str, bool]:
    try:
        cu, cp = read_active_jw_creds()
    except Exception:                            # noqa: BLE001
        cu, cp = '', ''
    return cu or str(jw.username or ''), bool(cp)


def _apply_hfut_webvpn(body: dict, jw, write_settings, *, sync_jw: bool = False):
    use_vpn = body.get('useWebvpn')
    if jw.school == 'hfut' and isinstance(use_vpn, bool):
        write_settings({'jw': {'webVpn': use_vpn}})
        if sync_jw:
            jw.set_use_webvpn(use_vpn)
    return use_vpn


def handle_get(handler, path: str, *, jw, read_active_jw_creds):
    """双校教务系统 GET 路由（状态/缓存/通知公告）。"""
    if path == '/api/jw/state':
        payload = jw.cached_payload(cached=True)
        saved_user, has_pwd = _safe_active_jw_creds(read_active_jw_creds, jw)
        payload['savedUsername'] = saved_user
        payload['hasSavedPassword'] = has_pwd
        handler._json(payload)
        return
    if path == '/api/jw/ahu_qr/poll':
        handler._json(jw.ahu_qr_poll())
        return
    if path == '/api/jw/news':
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        src = (q.get('source') or ['jwc'])[0]
        cat = (q.get('category') or [''])[0]
        kw = (q.get('keyword') or [''])[0]
        try:
            pg = int((q.get('page') or ['1'])[0])
        except ValueError:
            pg = 1
        handler._json(jwnews.fetch_news(source=src, category=cat, page=pg, keyword=kw))
        return
    handler._json({'ok': False, 'error': 'unknown jw endpoint'}, 404)


def handle_post(handler, path: str, *, jw, write_settings, read_active_jw_creds,
                write_creds, write_ahu_creds):
    """双校教务系统 POST 路由（切校/登录/课表刷新/WebVPN 链接转换）。"""
    body = handler._body()
    if path == '/api/jw/school':
        sc = jwapi.normalize_school(body.get('school'))
        # write_settings 内部已同步 JW.set_school / STATE / 直播守护的切换副作用
        write_settings({'jw': {'school': sc}})
        payload = jw.cached_payload(cached=True)
        saved_user, has_pwd = _safe_active_jw_creds(read_active_jw_creds, jw)
        payload['savedUsername'] = saved_user
        payload['hasSavedPassword'] = has_pwd
        handler._json({'ok': True, 'school': sc, 'capabilities': jw.capabilities(), 'state': payload})
        return
    if path == '/api/jw/ahu_qr/start':
        mode = str(body.get('mode') or 'cas').strip().lower()
        target = str(body.get('target') or 'jw').strip().lower()
        handler._json(jw.ahu_qr_start(mode=mode, target=target))
        return
    if path == '/api/jw/ahu_qr/cancel':
        handler._json(jw.ahu_qr_cancel())
        return
    if path == '/api/jw/login':
        use_vpn = _apply_hfut_webvpn(body, jw, write_settings, sync_jw=False)
        u = str(body.get('username') or '').strip()
        p = str(body.get('password') or '')
        res = jw.login(
            username=u,
            password=p,
            captcha=str(body.get('captcha') or '').strip(),
            use_webvpn=(use_vpn if (jw.school == 'hfut' and isinstance(use_vpn, bool)) else None),
            force=bool(body.get('force')),
        )
        # 按当前学校写入各自独立的凭据文件，严禁跨校覆盖；
        # 安大无人工图形验证码二次提交流程，仅登录成功时落盘，避免滑块失败覆盖旧凭据
        if u and p:
            if jw.school == 'ahu' and res.get('ok'):
                write_ahu_creds(u, p)
            elif jw.school == 'hfut' and (res.get('ok') or res.get('needCaptcha')):
                write_creds(u, p)
        handler._json(res)
        return
    if path == '/api/jw/timetable':
        _apply_hfut_webvpn(body, jw, write_settings, sync_jw=True)
        sem_raw = body.get('semesterId')
        try:
            sem_id = int(sem_raw) if sem_raw not in (None, '') else None
        except (TypeError, ValueError):
            sem_id = None
        res = jw.fetch_timetable(semester_id=sem_id, force=bool(body.get('force')))
        handler._json(res)
        return
    if path == '/api/jw/exams':
        _apply_hfut_webvpn(body, jw, write_settings, sync_jw=True)
        handler._json(jw.fetch_exams(force=bool(body.get('force'))))
        return
    if path == '/api/jw/profile':
        _apply_hfut_webvpn(body, jw, write_settings, sync_jw=True)
        handler._json(jw.fetch_profile(force=bool(body.get('force'))))
        return
    if path == '/api/jw/program':
        _apply_hfut_webvpn(body, jw, write_settings, sync_jw=True)
        handler._json(jw.fetch_program_summary(force=bool(body.get('force'))))
        return
    if path == '/api/jw/program/module':
        mid = str(body.get('moduleId') or '').strip()
        handler._json(jw.get_program_module(mid))
        return
    if path == '/api/jw/webvpn':
        url = str(body.get('url') or '').strip()
        action = str(body.get('action') or 'auto').strip().lower()
        if not url:
            handler._json({'ok': False, 'error': '请输入需要转换的链接'})
            return
        if action == 'decode' or (action == 'auto' and webvpn.is_webvpn_url(url)):
            result = webvpn.from_webvpn(url)
            mode = 'decoded'
        else:
            result = webvpn.to_webvpn(url)
            mode = 'encoded'
        handler._json({'ok': True, 'mode': mode, 'input': url, 'output': result})
        return
    handler._json({'ok': False, 'error': 'unknown jw endpoint'}, 404)
