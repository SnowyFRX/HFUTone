"""安大校园卡路由模块（/api/card/*）。"""
from __future__ import annotations

import time
import urllib.parse

import qrencode
import ycard
import yktcore


def _parse_month(month: str) -> tuple[int, int]:
    now = time.localtime()
    year, mon = now.tm_year, now.tm_mon
    if month and len(month) >= 7:
        try:
            y0, m0 = int(month[:4]), int(month[5:7])
            if 2000 <= y0 <= 2100 and 1 <= m0 <= 12:
                year, mon = y0, m0
        except ValueError:
            pass
    return year, mon


def make_overview_runner(month: str = '', kind: str = '', *, card, card_with_retry):
    def run():
        year, mon = _parse_month(month)
        time_from, time_to = ycard.month_range(year, mon)
        kind_filter = kind if kind in ('1', '2') else None

        def fetch_all():
            info = card.card_info()
            summary = card.turnover_count(time_from, time_to)
            page = card.turnover(page=1, size=20, time_from=time_from, time_to=time_to,
                                 kind=kind_filter)
            return {'ok': True, 'month': '%04d-%02d' % (year, mon),
                    'card': info, 'summary': summary,
                    'records': page['records'], 'total': page['total'],
                    'pages': page['pages']}
        return card_with_retry(fetch_all)
    return run


def handle_get(handler, path: str, *, card, jw, read_card_creds, card_guard, card_with_retry):
    if path == '/api/card/state':
        user, pwd = read_card_creds()
        handler._json({'ok': True, 'loggedIn': card.logged_in,
                       'hasPassword': bool(pwd), 'username': user,
                       'profile': dict(card.profile), 'expireAt': int(card.expire_at),
                       'school': jw.school, 'supported': jw.school == 'ahu'})
        return
    if jw.school != 'ahu':
        handler._json({'ok': False, 'error': '仅安徽大学模式支持校园卡查询', 'kind': 'unsupported'})
        return
    if path == '/api/card/overview':
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        month = (qs.get('month') or [''])[0]
        kind = (qs.get('type') or [''])[0]
        card_guard(make_overview_runner(month=month, kind=kind, card=card, card_with_retry=card_with_retry))
        return
    if path == '/api/card/records':
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        month = (qs.get('month') or [''])[0]
        year, mon = _parse_month(month)
        time_from, time_to = ycard.month_range(year, mon)
        try:
            page_no = max(1, int((qs.get('page') or ['1'])[0]))
        except ValueError:
            page_no = 1
        kind = (qs.get('type') or [''])[0]

        def run():
            return card_with_retry(
                lambda: card.turnover(page=page_no, size=20, time_from=time_from,
                                      time_to=time_to, kind=kind if kind in ('1', '2') else None)
            )
        card_guard(run)
        return
    if path == '/api/card/paycode':
        def run():
            out = card_with_retry(lambda: card.pay_code())
            images = []
            for code in (out.get('codes') or [])[:10]:
                try:
                    images.append(qrencode.encode_data_uri(str(code), scale=7, border=4))
                except Exception as exc:                  # noqa: BLE001
                    yktcore.log(f'[校园卡] 付款码二维码生成失败：{exc}')
            valid = [img for img in images if img]
            if not valid:
                raise ycard.CardError('付款码二维码生成失败', 'error')
            out.pop('codes', None)
            out['qrImage'] = valid[0]
            out['qrImages'] = valid
            return out
        card_guard(run)
        return
    handler._json({'ok': False, 'error': 'unknown card endpoint'}, 404)


def handle_post(handler, path: str, *, card, card_lock, jw,
                read_card_creds, write_card_creds, clear_card_creds,
                card_guard, card_with_retry):
    if path == '/api/card/logout':
        with card_lock:
            card.clear()
            clear_card_creds()
        handler._json({'ok': True})
        return
    if jw.school != 'ahu':
        handler._json({'ok': False, 'error': '仅安徽大学模式支持校园卡登录', 'kind': 'unsupported'})
        return
    if path == '/api/card/login':
        body = handler._body()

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
            with card_lock:
                card.login(user, pwd, force=True)
                write_card_creds(user, pwd)
                return make_overview_runner(card=card, card_with_retry=card_with_retry)()
        card_guard(run)
        return
    handler._json({'ok': False, 'error': 'unknown card endpoint'}, 404)
