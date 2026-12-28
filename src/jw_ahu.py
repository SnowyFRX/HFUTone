"""jw_ahu.py —— 安徽大学教务登录、智慧安大扫码双登与本地滑块识别 Mixin。"""
from __future__ import annotations

import base64
import hashlib
import http.cookiejar
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
import uuid

import jwcaptcha
import qrencode
import yktcore as core
from jw_parsers import _looks_like_login_page

AHU_JW_BASE = 'https://jw.ahu.edu.cn/student'
AHU_YCARD_BASE = 'https://ycard.ahu.edu.cn'
AHU_YCARD_TARGET_URL = AHU_YCARD_BASE + '/plat/?name=loginTransit'


def _is_ahu_ycard_ticket_url(url: str) -> bool:
    return '/cas/login/' not in url and '/cas/redirect/' not in url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _JwAhuMixin:
    """安徽大学教务本站账密登录、微信/智慧安大扫码登录与滑块识别方法集合。"""

    # ------------------------------------------------------------ 安大本站账号登录

    def _login_ahu(self, username: str = '', password: str = '',
                   captcha: str = '', force: bool = False) -> dict:
        """安徽大学教务（jw.ahu.edu.cn）登录。

        与网页端 /student/login 的 main.js 完全一致：
          1. GET  /student/login       建会话（__pstsid__）
          2. GET  /student/login-salt  取本次登录的一次性盐
          3. 密码摘要 = SHA1(f'{salt}-{password}') 的小写十六进制
          4. POST /student/login       JSON {username, password, captchaToken}
          5. GET  /student/home        确认会话真的生效
        """
        if not force and not captcha and self._session_valid():
            return {'ok': True, 'cached': True, 'studentId': self.student_id,
                    'useWebvpn': False}
        if (not username or not password) and self._get_credentials:
            u, p = self._get_credentials()
            username = username or u
            password = password or p
        if not username or not password:
            return {'ok': False, 'needCreds': True, 'error': '请先填写安大学号与教务密码'}

        base = AHU_JW_BASE
        opener, jar = self._make_opener(follow_redirects=False)
        try:
            self._http(opener, 'GET', f'{base}/login')
            code_s, _, body_s, _ = self._http(opener, 'GET', f'{base}/login-salt')
        except Exception as e:                      # noqa: BLE001
            return {'ok': False, 'error': f'无法连接教务 jw.ahu.edu.cn：{e}'}
        salt = body_s.decode('utf-8', 'replace').strip()
        if code_s != 200 or not salt:
            return {'ok': False, 'error': f'未取到登录盐值（HTTP {code_s}）'}

        digest = hashlib.sha1(f'{salt}-{password}'.encode('utf-8')).hexdigest()
        captcha_token = captcha or ''
        res: dict = {}
        for round_i in range(3):
            payload = json.dumps({
                'username': username,
                'password': digest,
                'captchaToken': captcha_token,
            }).encode('utf-8')
            try:
                code_l, _, body_l, _ = self._http(
                    opener, 'POST', f'{base}/login', data=payload,
                    headers={
                        'Content-Type': 'application/json;charset=UTF-8',
                        'X-Requested-With': 'XMLHttpRequest',
                        'Referer': f'{base}/login',
                        'Origin': 'https://jw.ahu.edu.cn',
                    },
                )
            except Exception as e:                  # noqa: BLE001
                return {'ok': False, 'error': f'登录请求失败：{e}'}
            text = body_l.decode('utf-8', 'replace')
            try:
                res = json.loads(text)
            except ValueError:
                return {'ok': False, 'error': f'教务返回了非 JSON 响应（HTTP {code_l}）'}
            if res.get('result'):
                break
            # 风控要滑块：本地识别一次再重试，识别不可信就不硬提交
            if res.get('needCaptcha') and not captcha_token and round_i < 2:
                captcha_token = self._ahu_captcha_token(opener)
                if captcha_token:
                    continue
            break

        if not res.get('result'):
            msg = str(res.get('message') or '')
            if msg == 'login_first':
                return {'ok': False, 'error': '首次登录需先在教务网页端修改初始密码'}
            if msg == 'weak_password':
                return {'ok': False, 'error': '教务判定当前密码过弱，需先在网页端改密码'}
            if res.get('needCaptcha'):
                return {'ok': False, 'needCaptcha': True, 'captchaImage': '',
                        'error': '教务要求滑块人机识别，自动识别未通过：请在浏览器登录一次后重试'}
            if msg == '验证码错误':
                return {'ok': False, 'error': '教务验证码已失效，请重试'}
            return {'ok': False, 'error': msg or '学号或密码错误'}

        cookie_str = self._cookie_str_from_jar(jar, 'jw.ahu.edu.cn')
        sess = self._extract_cookie_from_jar(jar, 'SESSION')
        if sess and 'SESSION=' not in cookie_str:
            cookie_str = (cookie_str + '; ' if cookie_str else '') + f'SESSION={sess}'
        if not cookie_str:
            return {'ok': False, 'error': '未获取到教务会话凭据'}

        # 用跟随跳转的干净 opener 复核一次会话（/home 失效时会 302 回 /login）
        follow_opener, _follow_jar = self._make_opener(follow_redirects=True)
        try:
            code_h, _, body_h, final_h = self._http(
                follow_opener, 'GET', f'{base}/home', headers={'Cookie': cookie_str})
        except Exception as exc:                    # noqa: BLE001
            return {'ok': False, 'error': f'教务会话复核失败（网络异常：{exc}），请稍后重试'}
        if code_h == 0 or code_h >= 400:
            return {'ok': False, 'error': f'教务会话复核失败（HTTP {code_h}），请稍后重试'}
        if '/login' in (final_h or '') or _looks_like_login_page(
                body_h.decode('utf-8', 'replace')):
            return {'ok': False, 'error': '教务返回登录成功，但会话未生效，请稍后重试'}

        prev_sid = self._prev_student_id or self.student_id
        if self.username and username and self.username != username:
            core.log('[教务] 检测到切换学号，已清理旧账号缓存')
            self._reset_user_data()
            self._prev_student_id = ''
            self._pending_account_check = False
            self._qr_set_username = ''
        elif not self.username and prev_sid:
            # 上一会话无 username（如微信直扫）：强制下次读元数据比对 student_id 防串号，并保留新学号
            self._prev_student_id = prev_sid
            self._pending_account_check = True
            self._qr_set_username = username
            self.student_id = ''
            self.person_id = ''
            self.biz_type_id = ''
        elif self._pending_account_check:
            # 此前扫码留有待校验标记，改走账密登录时同步保留新学号避免被空值抹空
            self._qr_set_username = username
        self.username = username
        self.session_cookie = cookie_str
        self.webvpn_cookie = ''
        self.use_webvpn = False
        now = self._clock()
        self.session_at = now
        self._last_probe_ok = True
        self._last_probe_at = now
        self._save_cache()
        self.ahu_qr_cancel()
        core.log('[教务] 安大教务登录成功')
        return {'ok': True, 'studentId': self.student_id, 'useWebvpn': False}

    # ------------------------------------------------------------ 安大教务扫码登录
    # 通道 A（mode='cas'，默认主力）：智慧安大统一身份认证扫码（微信/钉钉）
    #   GET jw.ahu.edu.cn/student/sso/login -> one.ahu.edu.cn/cas/login
    #   -> 展示 adwmh.ahu.edu.cn/static/platelogin.html?uuid=...&service=...
    #   -> 后台轮询 one.ahu.edu.cn/cas/checkQrCodeScan?uuid=...
    #   -> 拿到 token 后 GET one.ahu.edu.cn/cas/qRCodeAction?service=...&token=...
    #   -> 自动拿教务 SESSION，并顺手用同 jar 的 CASTGC 同步登录安大校园卡（一码双登）。
    # 通道 B（mode='wechat'，备选）：教务系统自带微信开放平台扫码
    #   GET jw.ahu.edu.cn/student/login -> 扣 wechatAppId / wechatRedirectRri / wechatState
    #   -> 拉 open.weixin.qq.com/connect/qrconnect 二维码图
    #   -> 后台长轮询 lp.open.weixin.qq.com/connect/l/qrconnect
    #   -> 确认后回调 third-oauth/callback/wechat_open 拿教务 SESSION。

    def set_ahu_cas_hook(self, callback) -> None:
        """注册智慧安大 CAS 扫码成功回调，供 server 层顺手免密登录安大校园卡。"""
        self._on_ahu_cas_cookie = callback

    def set_ahu_card_ticket_hook(self, callback) -> None:
        """注册校园卡直连扫码回调：用 neusoftCas 签发的一次性 ticket 直接换取校园卡 token。"""
        self._on_ahu_card_ticket = callback

    def set_ahu_creds_clear_hook(self, callback) -> None:
        """注册安大保存账密清理回调：扫码切换到不同/未知学号时清理旧 jw-creds-ahu.json，防过期后静默切回旧号。"""
        self._on_clear_ahu_creds = callback

    def _clear_saved_ahu_creds_if_mismatch(self, new_username: str = '') -> None:
        """当扫码会话无法证明与本机保存的安大账密为同一学号时，清理旧账密避免过期重登串号。"""
        if self.school != 'ahu' or not callable(self._on_clear_ahu_creds):
            return
        saved_u, saved_p = '', ''
        if callable(self._get_credentials):
            try:
                saved_u, saved_p = self._get_credentials()
            except Exception:                     # noqa: BLE001
                saved_u, saved_p = '', ''
        saved_u = str(saved_u or '').strip()
        nu = str(new_username or '').strip()
        if (saved_u or saved_p) and (not nu or saved_u != nu):
            try:
                self._on_clear_ahu_creds()
            except Exception as exc:              # noqa: BLE001
                core.log(f'[教务] 清理旧安大凭据失败：{exc}')

    def ahu_qr_cancel(self) -> dict:
        """取消当前安大扫码会话并立即停止后台轮询线程。"""
        with self._qr_lock:
            self._qr_seq += 1
            ev = self._qr_cancel
            self._qr_cancel = None
            self._qr_state = {'status': 'idle'}
        if ev is not None:
            ev.set()
        return {'ok': True, 'status': 'idle'}

    def ahu_qr_poll(self) -> dict:
        """非阻塞读取当前安大扫码状态（< 1ms 返回）。"""
        with self._qr_lock:
            st = dict(self._qr_state)
            expires = float(st.get('expiresAt') or 0.0)
            if st.get('status') in ('waiting', 'scanned') and expires and self._clock() >= expires:
                st['status'] = 'expired'
                st['message'] = '二维码已过期，请点击刷新'
                self._qr_state = dict(st)
        st['ok'] = True
        return st

    def _set_qr_state(self, seq: int, **patch) -> bool:
        with self._qr_lock:
            if seq != self._qr_seq:
                return False
            self._qr_state.update(patch)
            return True

    def _qr_still_active(self, seq: int | None, cancel_ev: threading.Event | None) -> bool:
        if cancel_ev is not None and cancel_ev.is_set():
            return False
        with self._qr_lock:
            if seq is not None and seq != self._qr_seq:
                return False
        return self.school == 'ahu'

    def _commit_ahu_qr_session(self, cookie_str: str, cas_cookie: str = '',
                               seq: int | None = None,
                               cancel_ev: threading.Event | None = None,
                               known_username: str = '') -> dict:
        """复核扫码拿到的教务 SESSION 并写入本机缓存；若带 CASTGC 则顺手触发校园卡同步。"""
        if not self._qr_still_active(seq, cancel_ev):
            return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}
        base = AHU_JW_BASE
        follow_opener, _ = self._make_opener(follow_redirects=True)
        try:
            code_h, _, body_h, final_h = self._http(
                follow_opener, 'GET', f'{base}/home', headers={'Cookie': cookie_str})
        except Exception as exc:                  # noqa: BLE001
            return {'ok': False, 'error': f'教务会话复核失败（网络异常：{exc}）'}
        if code_h == 0 or code_h >= 400:
            return {'ok': False, 'error': f'教务会话复核失败（HTTP {code_h}）'}
        if '/login' in (final_h or '') or _looks_like_login_page(
                body_h.decode('utf-8', 'replace')):
            return {'ok': False, 'error': '扫码已完成但教务会话未生效，请重试'}

        # 触发校园卡同步之前必须再次确认会话未被取消且仍处于安大模式，避免污染 ycard.json
        if not self._qr_still_active(seq, cancel_ev):
            return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}

        card_synced = False
        card_sno = str(known_username or '').strip()
        card_name = ''
        if cas_cookie and callable(self._on_ahu_cas_cookie):
            try:
                cres = self._on_ahu_cas_cookie(cas_cookie) or {}
                if cres.get('loggedIn'):
                    card_synced = True
                    prof = cres.get('profile') or {}
                    card_sno = str(prof.get('sno') or '').strip()
                    card_name = str(prof.get('name') or '').strip()
            except Exception as exc:              # noqa: BLE001
                core.log(f'[教务] 智慧安大扫码后自动同步校园卡未成功（不影响教务）：{exc}')

        with self.lock:
            if not self._qr_still_active(seq, cancel_ev):
                return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}
            self._clear_saved_ahu_creds_if_mismatch(card_sno)
            prev_sid = self._prev_student_id or self.student_id
            if card_sno and self.username and self.username != card_sno:
                core.log('[教务] 扫码检测到切换学号，已清理旧账号缓存')
                self._reset_user_data()
                self._prev_student_id = ''
                self._pending_account_check = False
                self._qr_set_username = ''
            elif not (card_sno and self.username and self.username == card_sno):
                # 无法确认是否同账号（如旧会话无 username、或微信直扫拿不到 sno）：
                # 保留首个非空 prev_sid 并清掉元数据 ID，强制下次读课表页时比对 student_id 防串号
                if prev_sid:
                    self._prev_student_id = prev_sid
                self._pending_account_check = True
                self._qr_set_username = card_sno
                self.student_id = ''
                self.person_id = ''
                self.biz_type_id = ''
            if card_sno:
                self.username = card_sno
            self.session_cookie = cookie_str
            self.webvpn_cookie = ''
            self.use_webvpn = False
            now = self._clock()
            self.session_at = now
            self._last_probe_ok = True
            self._last_probe_at = now
            self._save_cache()

        core.log('[教务] 安大教务扫码登录成功' + ('（已一并同步校园卡）' if card_synced else ''))
        return {
            'ok': True,
            'cardSynced': card_synced,
            'username': card_sno,
            'name': card_name,
        }

    def ahu_qr_start(self, mode: str = 'cas', target: str = 'jw') -> dict:
        """发起安大教务/校园卡扫码会话。

        mode='cas'：智慧安大统一认证扫码（target='jw' 默认直登教务并顺带校园卡；
                   target='card' 直连校园卡 neusoftCas 保证拿卡票并顺带同步教务）。
        mode='wechat'：教务自带微信开放平台扫码。
        """
        if self.school != 'ahu':
            return {'ok': False, 'error': '仅安徽大学模式支持教务扫码登录'}
        m = 'wechat' if str(mode or '').strip().lower() == 'wechat' else 'cas'
        tgt = 'card' if (m == 'cas' and str(target or '').strip().lower() == 'card') else 'jw'
        with self._qr_lock:
            self._qr_seq += 1
            start_seq = self._qr_seq
            prev_ev = self._qr_cancel
            self._qr_cancel = None
            self._qr_state = {'status': 'starting', 'mode': m, 'target': tgt}
        if prev_ev is not None:
            prev_ev.set()
        if m == 'wechat':
            return self._ahu_qr_start_wechat(start_seq)
        return self._ahu_qr_start_cas(start_seq, target=tgt)

    def _ahu_qr_start_cas(self, start_seq: int, target: str = 'jw') -> dict:
        """通道 A：智慧安大 CAS 扫码（微信/钉钉均可，支持单机复制链接，一码双登）。"""
        opener, jar = self._make_opener(follow_redirects=False)
        if target == 'card':
            # 从校园卡页发起：直接走 ycard 的 neusoftCas 获取目标 service，确保不依赖 CASTGC 也能拿到校园卡票据
            target_q = urllib.parse.quote(AHU_YCARD_TARGET_URL, safe='')
            ycard_redirect = (
                AHU_YCARD_BASE + '/berserker-auth/cas/redirect/neusoftCas?targetUrl=' + target_q
            )
            service_url = (
                AHU_YCARD_BASE + '/berserker-auth/cas/login/neusoftCas?redirectUrl=' + target_q
            )
            cas_login_url = (
                'https://one.ahu.edu.cn/cas/login?service='
                + urllib.parse.quote(service_url, safe='')
            )
            try:
                cur = ycard_redirect
                for _ in range(6):
                    code, hdrs, _body, final = self._http(opener, 'GET', cur, timeout=12)
                    loc = hdrs.get('Location') or hdrs.get('location') or ''
                    if not loc or code // 100 != 3:
                        break
                    nxt = urllib.parse.urljoin(final, loc)
                    if 'one.ahu.edu.cn/cas/login' in nxt:
                        cas_login_url = nxt
                        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(nxt).query)
                        if qs.get('service') and qs['service'][0]:
                            service_url = qs['service'][0]
                        break
                    cur = nxt
                self._http(opener, 'GET', cas_login_url, timeout=12)
            except Exception as exc:              # noqa: BLE001
                return {'ok': False, 'error': f'无法连接智慧安大校园卡认证服务：{exc}'}
        else:
            service_url = f'{AHU_JW_BASE}/sso/login'
            cas_login_url = (
                'https://one.ahu.edu.cn/cas/login?service='
                + urllib.parse.quote(service_url, safe='')
            )
            try:
                code, hdrs, _body, _final = self._http(opener, 'GET', service_url, timeout=12)
                loc = hdrs.get('Location') or hdrs.get('location') or ''
                if code in (301, 302, 303, 307, 308) and 'one.ahu.edu.cn/cas/login' in loc:
                    cas_login_url = loc
                    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)
                    if qs.get('service') and qs['service'][0]:
                        service_url = qs['service'][0]
                # 预热 CAS 会话 Cookie
                self._http(opener, 'GET', cas_login_url, timeout=12)
            except Exception as exc:              # noqa: BLE001
                return {'ok': False, 'error': f'无法连接智慧安大认证服务：{exc}'}

        qr_uuid = str(uuid.uuid4())
        qr_url = (
            'https://adwmh.ahu.edu.cn/static/platelogin.html?uuid='
            + urllib.parse.quote(qr_uuid, safe='')
            + '&service='
            + urllib.parse.quote(service_url, safe='')
        )
        try:
            qr_image = qrencode.encode_data_uri(qr_url, scale=6, border=4)
        except Exception as exc:                  # noqa: BLE001
            return {'ok': False, 'error': f'生成二维码失败：{exc}'}

        cancel_ev = threading.Event()
        now = self._clock()
        ttl = 180.0
        hint_msg = (
            '请使用微信或钉钉扫码（成功后自动登录校园卡与教务）'
            if target == 'card'
            else '请使用微信或钉钉扫码（成功后自动同步教务与校园卡）'
        )
        with self._qr_lock:
            if start_seq != self._qr_seq or self.school != 'ahu':
                return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}
            if self._qr_cancel is not None:
                self._qr_cancel.set()
            self._qr_cancel = cancel_ev
            self._qr_state = {
                'mode': 'cas',
                'target': target,
                'status': 'waiting',
                'qrImage': qr_image,
                'qrUrl': qr_url,
                'message': hint_msg,
                'cardSynced': False,
                'expiresAt': now + ttl,
            }

        th = threading.Thread(
            target=self._ahu_qr_worker_cas,
            args=(start_seq, cancel_ev, jar, qr_uuid, service_url, now + ttl, target),
            name=f'ahu-qr-cas-{start_seq}',
            daemon=True,
        )
        th.start()
        return {
            'ok': True,
            'mode': 'cas',
            'target': target,
            'status': 'waiting',
            'qrImage': qr_image,
            'qrUrl': qr_url,
            'message': hint_msg,
            'ttl': int(ttl),
        }

    def _ahu_qr_worker_cas(self, seq: int, cancel_ev: threading.Event,
                           jar: http.cookiejar.CookieJar, qr_uuid: str,
                           service_url: str, deadline: float,
                           target: str = 'jw') -> None:
        poll_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        check_url = (
            'https://one.ahu.edu.cn/cas/checkQrCodeScan?uuid='
            + urllib.parse.quote(qr_uuid, safe='')
            + '&jsonpcallback=cb'
        )
        token = ''
        while not cancel_ev.is_set():
            if self._clock() >= deadline:
                self._set_qr_state(seq, status='expired', message='二维码已过期，请点击刷新')
                return
            try:
                code, _h, body, _u = self._http(poll_opener, 'GET', check_url, timeout=10)
                if code == 200:
                    raw = body.decode('utf-8', 'replace').strip()
                    m = re.match(r'^cb\((.*)\)\s*;?$', raw, re.S)
                    val = (m.group(1) if m else raw).strip().strip('"\'')
                    if val and val != '-1' and val.lower() != 'null':
                        token = val
                        break
            except Exception:                     # noqa: BLE001
                pass
            cancel_ev.wait(2.0)

        if cancel_ev.is_set() or not token:
            return
        confirm_msg = '扫码已确认，正在登录安大校园卡…' if target == 'card' else '扫码已确认，正在登录安大教务…'
        if not self._set_qr_state(seq, status='confirming', message=confirm_msg):
            return

        action_url = (
            'https://one.ahu.edu.cn/cas/qRCodeAction?service='
            + urllib.parse.quote(service_url, safe='')
            + '&token='
            + urllib.parse.quote(token, safe='')
        )
        if target == 'card':
            # 直连校园卡：逐跳跟踪 qRCodeAction -> ycard/cas/login/neusoftCas?ticket=ST-* -> ycard/plat/?ticket=<SYN>
            nr_opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(jar),
                _NoRedirect(),
            )
            syn_ticket = ''
            cur = action_url
            try:
                for _ in range(14):
                    if not self._qr_still_active(seq, cancel_ev):
                        return
                    code, hdrs, _body, final = self._http(nr_opener, 'GET', cur, timeout=20)
                    m_cur = re.search(r'[?&]ticket=([^&#]+)', final)
                    if m_cur and _is_ahu_ycard_ticket_url(final):
                        syn_ticket = urllib.parse.unquote(m_cur.group(1))
                        break
                    loc = hdrs.get('Location') or hdrs.get('location') or ''
                    if not loc or code // 100 != 3:
                        break
                    nxt = urllib.parse.urljoin(final, loc)
                    m_nxt = re.search(r'[?&]ticket=([^&#]+)', nxt)
                    if m_nxt and _is_ahu_ycard_ticket_url(nxt):
                        syn_ticket = urllib.parse.unquote(m_nxt.group(1))
                        break
                    cur = nxt
            except Exception as exc:              # noqa: BLE001
                self._set_qr_state(seq, status='error', message=f'换取校园卡登录态失败：{exc}')
                return

            if not self._qr_still_active(seq, cancel_ev):
                return

            card_synced = False
            card_sno = ''
            if syn_ticket and callable(self._on_ahu_card_ticket):
                try:
                    yc_cookie = self._cookie_str_for_host(jar, 'ycard.ahu.edu.cn')
                    cres = self._on_ahu_card_ticket(syn_ticket, yc_cookie) or {}
                    if cres.get('loggedIn'):
                        card_synced = True
                        prof = cres.get('profile') or {}
                        card_sno = str(prof.get('sno') or '').strip()
                except Exception as exc:          # noqa: BLE001
                    core.log(f'[校园卡] 扫码票据换取令牌失败：{exc}')
            if not card_synced:
                # 兜底：若未直接抓到非 ST 票据但 jar 里已有 CASTGC，再走一次 cas_cookie 链路
                cas_cookie = self._cookie_str_for_host(jar, 'one.ahu.edu.cn')
                if cas_cookie and callable(self._on_ahu_cas_cookie):
                    try:
                        cres = self._on_ahu_cas_cookie(cas_cookie) or {}
                        if cres.get('loggedIn'):
                            card_synced = True
                            prof = cres.get('profile') or {}
                            card_sno = str(prof.get('sno') or '').strip()
                    except Exception as exc:      # noqa: BLE001
                        core.log(f'[校园卡] 扫码 CASTGC 兜底登录失败：{exc}')

            if not self._qr_still_active(seq, cancel_ev):
                return
            if not card_synced:
                self._set_qr_state(seq, status='error', message='未拿到校园卡登录票据，请点击刷新重试或改用账密登录')
                return

            # 校园卡已成功，顺手用同一 jar 的 CAS 会话尝试同步安大教务（失败不影响校园卡）
            jw_synced = False
            try:
                self._http(poll_opener, 'GET', f'{AHU_JW_BASE}/sso/login', timeout=15)
                jw_cookie = self._cookie_str_for_host(jar, 'jw.ahu.edu.cn')
                if jw_cookie:
                    jres = self._commit_ahu_qr_session(
                        jw_cookie, cas_cookie='', seq=seq, cancel_ev=cancel_ev,
                        known_username=card_sno,
                    )
                    if jres.get('ok'):
                        jw_synced = True
            except Exception as exc:              # noqa: BLE001
                core.log(f'[校园卡] 扫码顺手同步教务未成功（不影响校园卡）：{exc}')

            self._set_qr_state(
                seq,
                status='ok',
                cardSynced=True,
                jwSynced=jw_synced,
                username=card_sno,
                message='登录成功！校园卡与教务已同步就绪' if jw_synced else '安大校园卡登录成功',
            )
            return

        try:
            self._http(poll_opener, 'GET', action_url, timeout=20)
        except Exception as exc:                  # noqa: BLE001
            self._set_qr_state(seq, status='error', message=f'换取教务登录态失败：{exc}')
            return

        if not self._qr_still_active(seq, cancel_ev):
            return

        cookie_str = self._cookie_str_for_host(jar, 'jw.ahu.edu.cn')
        sess = self._extract_cookie_from_jar(jar, 'SESSION')
        if sess and 'SESSION=' not in cookie_str:
            cookie_str = (cookie_str + '; ' if cookie_str else '') + f'SESSION={sess}'
        cas_cookie = self._cookie_str_for_host(jar, 'one.ahu.edu.cn')
        if not cookie_str:
            self._set_qr_state(seq, status='error', message='智慧安大已完成认证，但未拿到教务会话，请重试')
            return

        res = self._commit_ahu_qr_session(cookie_str, cas_cookie=cas_cookie, seq=seq, cancel_ev=cancel_ev)
        if res.get('cancelled'):
            return
        if not res.get('ok'):
            self._set_qr_state(seq, status='error', message=res.get('error') or '登录复核失败')
            return
        synced = bool(res.get('cardSynced'))
        self._set_qr_state(
            seq,
            status='ok',
            cardSynced=synced,
            jwSynced=True,
            username=res.get('username') or '',
            message='登录成功！教务与校园卡已同步就绪' if synced else '安大教务登录成功',
        )

    def _ahu_qr_start_wechat(self, start_seq: int) -> dict:
        """通道 B：教务系统自带微信开放平台扫码（支持实时「已扫码」提示）。"""
        opener, jar = self._make_opener(follow_redirects=True)
        try:
            code, _h, body, _u = self._http(opener, 'GET', f'{AHU_JW_BASE}/login', timeout=15)
        except Exception as exc:                  # noqa: BLE001
            return {'ok': False, 'error': f'无法连接安大教务登录页：{exc}'}
        if code != 200:
            return {'ok': False, 'error': f'读取安大教务登录页失败（HTTP {code}）'}
        html = body.decode('utf-8', 'replace')
        m_app = re.search(r"wechatAppId\s*=\s*['\"]([^'\"]+)['\"]", html)
        m_red = re.search(r"wechatRedirectRri\s*=\s*['\"]([^'\"]+)['\"]", html)
        m_st = re.search(r"wechatState\s*=\s*['\"]([^'\"]+)['\"]", html)
        if not (m_app and m_red and m_st):
            return {'ok': False, 'error': '教务登录页未开放微信扫码入口，请改用「智慧安大扫码」'}
        app_id, redir_uri, wx_state = m_app.group(1), m_red.group(1), m_st.group(1)

        qr_page = (
            'https://open.weixin.qq.com/connect/qrconnect?appid='
            + urllib.parse.quote(app_id, safe='')
            + '&scope=snsapi_login&redirect_uri='
            + urllib.parse.quote(redir_uri, safe='')
            + '&state='
            + urllib.parse.quote(wx_state, safe='')
            + '&login_type=jssdk&self_redirect=default'
        )
        wx_opener, _ = self._make_opener(follow_redirects=True)
        try:
            c2, _h2, b2, _u2 = self._http(wx_opener, 'GET', qr_page, timeout=15)
            html2 = b2.decode('utf-8', 'replace')
            m_uuid = re.search(r'/connect/qrcode/([A-Za-z0-9_-]+)', html2)
            if c2 != 200 or not m_uuid:
                return {'ok': False, 'error': '获取微信登录二维码失败，请改用「智慧安大扫码」'}
            wx_uuid = m_uuid.group(1)
            c3, h3, img_bytes, _u3 = self._http(
                wx_opener, 'GET', f'https://open.weixin.qq.com/connect/qrcode/{wx_uuid}',
                headers={'Referer': qr_page}, timeout=15)
            if c3 != 200 or not img_bytes:
                return {'ok': False, 'error': f'下载微信二维码图片失败（HTTP {c3}）'}
        except Exception as exc:                  # noqa: BLE001
            return {'ok': False, 'error': f'连接微信开放平台失败：{exc}'}

        ctype = (h3.get('Content-Type') or h3.get('content-type') or 'image/jpeg').split(';', 1)[0].strip()
        if not ctype.startswith('image/'):
            ctype = 'image/jpeg'
        qr_image = f'data:{ctype};base64,' + base64.b64encode(img_bytes).decode('ascii')

        cancel_ev = threading.Event()
        now = self._clock()
        ttl = 240.0
        with self._qr_lock:
            if start_seq != self._qr_seq or self.school != 'ahu':
                return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}
            if self._qr_cancel is not None:
                self._qr_cancel.set()
            self._qr_cancel = cancel_ev
            self._qr_state = {
                'mode': 'wechat',
                'status': 'waiting',
                'qrImage': qr_image,
                'qrUrl': '',
                'message': '请使用已绑定安大教务的微信扫一扫',
                'cardSynced': False,
                'expiresAt': now + ttl,
            }

        th = threading.Thread(
            target=self._ahu_qr_worker_wechat,
            args=(start_seq, cancel_ev, jar, wx_uuid, redir_uri, wx_state, now + ttl),
            name=f'ahu-qr-wx-{start_seq}',
            daemon=True,
        )
        th.start()
        return {
            'ok': True,
            'mode': 'wechat',
            'status': 'waiting',
            'qrImage': qr_image,
            'qrUrl': '',
            'message': '请使用已绑定安大教务的微信扫一扫',
            'ttl': int(ttl),
        }

    def _ahu_qr_worker_wechat(self, seq: int, cancel_ev: threading.Event,
                              jar: http.cookiejar.CookieJar, wx_uuid: str,
                              redir_uri: str, wx_state: str, deadline: float) -> None:
        wx_opener, _ = self._make_opener(follow_redirects=True)
        last_code = ''
        wx_code = ''
        consec_err = 0
        while not cancel_ev.is_set():
            if self._clock() >= deadline:
                self._set_qr_state(seq, status='expired', message='微信二维码已过期，请点击刷新')
                return
            lp_url = (
                'https://lp.open.weixin.qq.com/connect/l/qrconnect?uuid='
                + urllib.parse.quote(wx_uuid, safe='')
                + (f'&last={last_code}' if last_code else '')
                + f'&_={int(self._clock() * 1000)}'
            )
            try:
                c, _h, body, _u = self._http(wx_opener, 'GET', lp_url, timeout=28)
                if cancel_ev.is_set():
                    return
                if c == 200:
                    text = body.decode('utf-8', 'replace')
                    m_err = re.search(r'wx_errcode\s*=\s*(\d+)', text)
                    m_cd = re.search(r"wx_code\s*=\s*['\"]([^'\"]*)['\"]", text)
                    err = m_err.group(1) if m_err else ''
                    if err == '404':
                        consec_err = 0
                        last_code = '404'
                        self._set_qr_state(seq, status='scanned', message='已扫码，请在微信中点击「确认登录」')
                        continue
                    if err == '405' and m_cd and m_cd.group(1):
                        wx_code = m_cd.group(1)
                        break
                    if err == '403':
                        self._set_qr_state(seq, status='cancelled', message='已在微信取消本次登录')
                        return
                    if err == '402':
                        self._set_qr_state(seq, status='expired', message='微信二维码已过期，请点击刷新')
                        return
                    if err == '408':
                        consec_err = 0
                        continue
                # 非 200（如 429/502/503）或异常响应体：强制退避，禁止零延迟空转
                consec_err += 1
                if consec_err >= 8:
                    self._set_qr_state(seq, status='error', message='微信扫码服务响应异常，请点击刷新重试')
                    return
                cancel_ev.wait(2.0)
            except Exception:                     # noqa: BLE001
                consec_err += 1
                if consec_err >= 8:
                    self._set_qr_state(seq, status='error', message='微信扫码连接中断，请点击刷新重试')
                    return
                cancel_ev.wait(2.0)

        if cancel_ev.is_set() or not wx_code:
            return
        if not self._set_qr_state(seq, status='confirming', message='微信已确认，正在进入安大教务…'):
            return

        cb_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        sep = '&' if '?' in redir_uri else '?'
        cb_url = (
            f'{redir_uri}{sep}code={urllib.parse.quote(wx_code, safe="")}'
            f'&state={urllib.parse.quote(wx_state, safe="")}'
        )
        try:
            _c, _h, cb_body, cb_final = self._http(cb_opener, 'GET', cb_url, timeout=20)
            cb_text = cb_body.decode('utf-8', 'replace')
        except Exception as exc:                  # noqa: BLE001
            self._set_qr_state(seq, status='error', message=f'微信登录回调失败：{exc}')
            return

        if not self._qr_still_active(seq, cancel_ev):
            return

        if ('bind' in (cb_final or '').lower()) or ('绑定' in cb_text and '/home' not in (cb_final or '')):
            self._set_qr_state(
                seq, status='error',
                message='该微信尚未绑定安大教务账号，请改用「智慧安大扫码」或先在教务网页端绑定微信',
            )
            return

        cookie_str = self._cookie_str_from_jar(jar, 'jw.ahu.edu.cn')
        sess = self._extract_cookie_from_jar(jar, 'SESSION')
        if sess and 'SESSION=' not in cookie_str:
            cookie_str = (cookie_str + '; ' if cookie_str else '') + f'SESSION={sess}'
        if not cookie_str:
            self._set_qr_state(seq, status='error', message='未获取到安大教务登录态，请重试或改用「智慧安大扫码」')
            return

        res = self._commit_ahu_qr_session(cookie_str, seq=seq, cancel_ev=cancel_ev)
        if res.get('cancelled'):
            return
        if not res.get('ok'):
            self._set_qr_state(seq, status='error', message=res.get('error') or '登录复核失败')
            return
        self._set_qr_state(seq, status='ok', cardSynced=False, message='安大教务登录成功')

    # ------------------------------------------------------------ 安大滑块识别

    def _ahu_captcha_token(self, opener, tries: int = 5) -> str:
        """安大教务风控滑块：取图 -> 本地拟合缺口 -> 回传校验 -> 拿 captchaToken。

        识别不可信（形状太小、残差过大、次优分不开、与描边互不印证）就直接换一张，
        绝不硬提交。全部失败返回空串，由上层提示人工处理。
        """
        for _ in range(max(1, tries)):
            client_id = str(uuid.uuid4())
            data = json.dumps({
                'ts': int(self._clock() * 1000),
                'clientId': client_id,
            }).encode('utf-8')
            try:
                code, _, body, _ = self._http(
                    opener, 'POST', f'{AHU_JW_BASE}/login-captcha', data=data,
                    headers={
                        'Content-Type': 'application/json;charset=UTF-8',
                        'X-Requested-With': 'XMLHttpRequest',
                        'Referer': f'{AHU_JW_BASE}/login',
                        'Origin': 'https://jw.ahu.edu.cn',
                    },
                )
            except Exception as e:                  # noqa: BLE001
                core.log(f'[教务] 取滑块失败：{e}')
                return ''
            if code != 200:
                continue
            try:
                cap = json.loads(body.decode('utf-8', 'replace'))
            except ValueError:
                continue
            if str(cap.get('code')) != '0000':
                core.log(f"[教务] 滑块接口返回 {cap.get('code')} {cap.get('message')}")
                continue
            sol = jwcaptcha.solve_b64(cap.get('originalImageBase64') or '',
                                      cap.get('jigsawImageBase64') or '')
            if not sol:
                core.log('[教务] 滑块识别不可信，换一张')
                continue
            check_payload = json.dumps({
                'point': {'x': int(sol['x']), 'y': 5},
                'token': cap.get('token') or '',
                'ts': int(self._clock() * 1000),
                'clientId': client_id,
            }).encode('utf-8')
            try:
                code2, _, body2, _ = self._http(
                    opener, 'POST', f'{AHU_JW_BASE}/login-captcha-check',
                    data=check_payload,
                    headers={
                        'Content-Type': 'application/json;charset=UTF-8',
                        'X-Requested-With': 'XMLHttpRequest',
                        'Referer': f'{AHU_JW_BASE}/login',
                        'Origin': 'https://jw.ahu.edu.cn',
                    },
                )
            except Exception as e:                  # noqa: BLE001
                core.log(f'[教务] 滑块校验请求失败：{e}')
                continue
            try:
                chk = json.loads(body2.decode('utf-8', 'replace'))
            except ValueError:
                continue
            if str(chk.get('code')) == '0000':
                core.log(f"[教务] 滑块识别通过（依据 {sol.get('by')}，x={sol['x']}，"
                         f"残差 {sol.get('residual')}）")
                return str(cap.get('token') or '')
            core.log(f"[教务] 滑块校验未通过：{chk.get('code')} {chk.get('message')}")
        return ''
