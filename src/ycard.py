# -*- coding: utf-8 -*-
"""安大校园卡（一卡通）客户端：ycard.ahu.edu.cn。

链路（全部为本机实测，2026-12）：

    智慧安大 CAS（one.ahu.edu.cn/cas）登录
      -> ycard 的 neusoftCas 回调发出一次性 ticket（非 ST-*）
      -> POST /berserker-auth/oauth/token 换 access_token
      -> 之后所有业务接口带 ``Synjones-Auth: bearer <token>``

要点：
1. CAS 表单提交的 ``rsa`` 字段不是真 RSA，而是金智那套 ``strEnc``：
   把 ``学号+密码+lt`` 按每 4 个字符一段做 3 轮 DES（key 依次为 "1"/"2"/"3"）。
   本模块的 ``str_enc`` 与参考实现（安大通 DES.java）逐字节一致，见 tests/test_ycard.py。
2. ``/cas/device`` 必须先打一次（``method=login``），否则登录被判为未知设备。
   ``info`` 为 ``unbind`` 时补一次 ``saveDevice=0&method=bind2``。
3. 金额一律是「分」，展示层再除 100。
4. 只用标准库：安卓端 Chaquopy 不装第三方包，urllib 足够。
"""
from __future__ import annotations

import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = 'https://ycard.ahu.edu.cn'
CAS = 'https://one.ahu.edu.cn'
TARGET_URL = 'https://ycard.ahu.edu.cn/plat/?name=loginTransit'
OAUTH_BASIC = 'bW9iaWxlX3NlcnZpY2VfcGxhdGZvcm06bW9iaWxlX3NlcnZpY2VfcGxhdGZvcm1fc2VjcmV0'
UA = ('Mozilla/5.0 (Linux; Android 14; PKM110) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/120.0.0.0 Mobile Safari/537.36')
TIMEOUT = 15


class CardError(Exception):
    """带可读原因的失败：前端直接展示 ``str(e)``。"""

    def __init__(self, message, kind='error'):
        super().__init__(message)
        self.kind = kind


# --------------------------------------------------------------------------- DES
_S = (
    ((14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7), (0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8),
     (4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0), (15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13)),
    ((15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10), (3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5),
     (0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15), (13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9)),
    ((10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8), (13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1),
     (13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7), (1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12)),
    ((7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15), (13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9),
     (10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4), (3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14)),
    ((2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9), (14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6),
     (4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14), (11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3)),
    ((12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11), (10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8),
     (9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6), (4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13)),
    ((4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1), (13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6),
     (1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2), (6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12)),
    ((13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7), (1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2),
     (7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8), (2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11)),
)
_P_IDX = (15, 6, 19, 20, 28, 11, 27, 16, 0, 14, 22, 25, 4, 17, 30, 9,
          1, 7, 23, 13, 31, 26, 2, 8, 18, 12, 29, 5, 21, 10, 3, 24)
_FP_IDX = (39, 7, 47, 15, 55, 23, 63, 31, 38, 6, 46, 14, 54, 22, 62, 30,
           37, 5, 45, 13, 53, 21, 61, 29, 36, 4, 44, 12, 52, 20, 60, 28,
           35, 3, 43, 11, 51, 19, 59, 27, 34, 2, 42, 10, 50, 18, 58, 26,
           33, 1, 41, 9, 49, 17, 57, 25, 32, 0, 40, 8, 48, 16, 56, 24)
_KEY_IDX = (13, 16, 10, 23, 0, 4, 2, 27, 14, 5, 20, 9, 22, 18, 11, 3,
            25, 7, 15, 6, 26, 19, 12, 1, 40, 51, 30, 36, 46, 54, 29, 39,
            50, 44, 32, 47, 43, 48, 38, 55, 33, 52, 45, 41, 49, 35, 28, 31)
_LOOP = (1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1)


def _str_to_bt(text):
    """最多 4 个 UTF-16 码元 -> 64 bit（每字符 16 bit，高位在前）。"""
    bt = [0] * 64
    for i, ch in enumerate(text[:4]):
        code = ord(ch)
        for j in range(16):
            bt[16 * i + j] = (code >> (15 - j)) & 1
    return bt


def _key_bytes(key):
    out = []
    for i in range(0, len(key), 4):
        out.append(_str_to_bt(key[i:i + 4]))
    return [b for b in out if any(b)]


def _init_permute(data):
    ip = [0] * 64
    m, n = 1, 0
    for i in range(4):
        j, k = 7, 0
        while j >= 0:
            ip[i * 8 + k] = data[j * 8 + m]
            ip[i * 8 + k + 32] = data[j * 8 + n]
            j -= 1
            k += 1
        m += 2
        n += 2
    return ip


def _expand_permute(right):
    ep = [0] * 48
    for i in range(8):
        ep[i * 6 + 0] = right[31] if i == 0 else right[i * 4 - 1]
        ep[i * 6 + 1] = right[i * 4 + 0]
        ep[i * 6 + 2] = right[i * 4 + 1]
        ep[i * 6 + 3] = right[i * 4 + 2]
        ep[i * 6 + 4] = right[i * 4 + 3]
        ep[i * 6 + 5] = right[0] if i == 7 else right[i * 4 + 4]
    return ep


def _sbox_permute(expanded):
    out = [0] * 32
    for m in range(8):
        row = expanded[m * 6 + 0] * 2 + expanded[m * 6 + 5]
        col = expanded[m * 6 + 1] * 8 + expanded[m * 6 + 2] * 4 + expanded[m * 6 + 3] * 2 + expanded[m * 6 + 4]
        val = _S[m][row][col]
        for b in range(4):
            out[m * 4 + b] = (val >> (3 - b)) & 1
    return out


def _gen_keys(key_bt):
    key = [0] * 56
    for i in range(7):
        for j in range(8):
            key[i * 8 + j] = key_bt[8 * (7 - j) + i]
    keys = []
    for i in range(16):
        for _ in range(_LOOP[i]):
            left, right = key[0], key[28]
            for k in range(27):
                key[k] = key[k + 1]
                key[28 + k] = key[29 + k]
            key[27] = left
            key[55] = right
        keys.append([key[x] for x in _KEY_IDX])
    return keys


def _des_block(block, key_bt):
    keys = _gen_keys(key_bt)
    ip = _init_permute(block)
    left, right = ip[:32], ip[32:]
    for i in range(16):
        prev_left = left
        left = right
        f = [a ^ b for a, b in zip(_expand_permute(right), keys[i])]
        f = _sbox_permute(f)
        f = [f[idx] for idx in _P_IDX]
        right = [a ^ b for a, b in zip(f, prev_left)]
    final = right + left
    return [final[idx] for idx in _FP_IDX]


def _bt64_to_hex(bt):
    hexchars = '0123456789ABCDEF'
    return ''.join(hexchars[(bt[i * 4] << 3) | (bt[i * 4 + 1] << 2) | (bt[i * 4 + 2] << 1) | bt[i * 4 + 3]]
                   for i in range(16))


def str_enc(data, first='1', second='2', third='3'):
    """金智 CAS 的 ``strEnc``：每 4 字符一段，依次用三把 key 做 DES，输出大写 hex。"""
    if not data:
        return ''
    keychain = []
    for key in (first, second, third):
        if key:
            keychain.extend(_key_bytes(key))
    out = []
    for i in range(0, len(data), 4):
        block = _str_to_bt(data[i:i + 4])
        for kb in keychain:
            block = _des_block(block, kb)
        out.append(_bt64_to_hex(block))
    return ''.join(out)


# --------------------------------------------------------------------------- HTTP
class _Jar:
    """按 (domain, name) 隔离收录 cookie 的小罐子：避免 one.ahu.edu.cn / ycard.ahu.edu.cn 互相串写。"""

    def __init__(self):
        # key: (domain, name) -> (value, host_only)
        self.items = {}

    def absorb(self, response, request_url=''):
        try:
            raw = response.headers.get_all('Set-Cookie') or []
        except AttributeError:
            raw = []
        req_host = (urllib.parse.urlsplit(request_url).hostname or '').lower()
        for line in raw:
            first, _, attrs = line.partition(';')
            name, _, value = first.partition('=')
            name = name.strip()
            if not name:
                continue
            domain = ''
            for attr in attrs.split(';'):
                key, _, val = attr.strip().partition('=')
                if key.lower() == 'domain':
                    domain = val.strip().lstrip('.').lower()
            host_only = not bool(domain)
            effective_domain = domain or req_host
            self.items[(effective_domain, name)] = (value.strip(), host_only)

    def header_for(self, url):
        host = (urllib.parse.urlsplit(url).hostname or '').lower()
        picked = []
        for (domain, name), (value, host_only) in self.items.items():
            if not domain:
                picked.append('%s=%s' % (name, value))
            elif host_only:
                if host == domain:
                    picked.append('%s=%s' % (name, value))
            elif host == domain or host.endswith('.' + domain):
                picked.append('%s=%s' % (name, value))
        return '; '.join(picked)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):   # noqa: D102
        return None


_SSL_CTX = ssl.create_default_context()
_OPENER = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_SSL_CTX))


def _fetch(jar, url, data=None, headers=None, method=None, follow=False):
    """发一个请求，返回 (状态码, 最终 URL, 头, 正文文本)。默认不跟随跳转。"""
    body = None
    hdrs = {'User-Agent': UA, 'Accept': '*/*'}
    if jar is not None:
        cookie = jar.header_for(url)
        if cookie:
            hdrs['Cookie'] = cookie
    if data is not None:
        body = urllib.parse.urlencode(data).encode('utf-8')
        hdrs['Content-Type'] = 'application/x-www-form-urlencoded'
    hdrs.update(headers or {})
    current = url
    for _ in range(12):
        req = urllib.request.Request(current, data=body, headers=hdrs, method=method or ('POST' if body else 'GET'))
        try:
            resp = _OPENER.open(req, timeout=TIMEOUT)
            code, final, raw_headers = resp.getcode(), resp.geturl(), resp.headers
            text = resp.read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as exc:
            code, final, raw_headers = exc.code, exc.geturl(), exc.headers
            text = exc.read().decode('utf-8', 'replace')
        except (urllib.error.URLError, OSError) as exc:
            raise CardError('连不上校园卡服务：%s' % getattr(exc, 'reason', exc), 'network')
        if jar is not None:
            jar.absorb(type('R', (), {'headers': raw_headers})(), current)
        location = raw_headers.get('Location') if raw_headers else None
        if not (follow and location and code // 100 == 3):
            return code, final, raw_headers, text
        current = urllib.parse.urljoin(final, location)
        body = None
        hdrs.pop('Content-Type', None)
        hdrs.pop('Cookie', None)
        if jar is not None:
            cookie = jar.header_for(current)
            if cookie:
                hdrs['Cookie'] = cookie
    return code, current, raw_headers, text


# --------------------------------------------------------------------------- CAS
def _cas_ticket(username, password, log=None):
    """走「智慧安大」CAS，返回 ycard 那枚一次性 ticket。"""
    jar = _Jar()
    url = BASE + '/berserker-auth/cas/redirect/neusoftCas?targetUrl=' + urllib.parse.quote(TARGET_URL, safe='')
    cas_login = ''
    for _ in range(12):
        code, final, headers, _text = _fetch(jar, url)
        match = re.search(r'[?&]ticket=([^&#]+)', final)
        if match:
            return urllib.parse.unquote(match.group(1)), jar
        location = headers.get('Location') if headers else None
        if not location:
            break
        url = urllib.parse.urljoin(final, location)
        if 'one.ahu.edu.cn/cas/login' in url:
            cas_login = url
            break
    if not cas_login:
        raise CardError('校园卡单点登录没有跳到智慧安大登录页，学校可能改版了', 'protocol')

    _code, page_url, _h, html = _fetch(jar, cas_login)
    lt_match = re.search(r'name="lt"\s+value="([^"]+)"', html) or re.search(r'name="lt"[^>]*value="([^"]*)"', html)
    action_match = re.search(r'id="loginForm"[^>]*action="([^"]+)"', html) or re.search(r'<form[^>]*action="([^"]+)"', html)
    exec_match = re.search(r'name="execution"\s+value="([^"]+)"', html)
    if not lt_match or not action_match:
        raise CardError('智慧安大登录页结构变了，拿不到表单字段', 'protocol')
    lt = lt_match.group(1)
    action = urllib.parse.urljoin(page_url, action_match.group(1))
    execution = exec_match.group(1) if exec_match else 'e1s1'

    cipher = str_enc(username + password + lt)
    _code, _u, _h, dev_text = _fetch(jar, CAS + '/cas/device',
                                     data={'ul': str(len(username)), 'pl': str(len(password)),
                                           'rsa': cipher, 'method': 'login'})
    status = ''
    try:
        status = str((json.loads(dev_text) or {}).get('info') or '')
    except ValueError:
        status = ''
    if status == 'unbind':
        _fetch(jar, CAS + '/cas/device', data={'saveDevice': '0', 'method': 'bind2'})
    elif status != 'ok' and log:
        log('device handshake: %s %s' % (status, dev_text[:120]))

    code, final, headers, text = _fetch(jar, action,
                                        data={'rsa': cipher, 'ul': str(len(username)), 'pl': str(len(password)),
                                              'lt': lt, 'execution': execution, '_eventId': 'submit'},
                                        headers={'Referer': cas_login})
    if '用户名或密码错误' in text or '密码错误' in text:
        raise CardError('智慧安大密码不对（这个密码和教务的不是同一个）', 'auth')
    if '验证码' in text and '获取验证码' in text:
        raise CardError('智慧安大要求短信/设备验证，请先在浏览器登录一次该设备', 'device')

    location = headers.get('Location') if headers else None
    if not location and code == 200:
        err_m = re.search(r'id="(?:errormsg|msg)"[^>]*>([^<]+)<', text) or re.search(r'class="[^"]*auth_error[^"]*"[^>]*>([^<]+)<', text)
        hint = (err_m.group(1).strip() if err_m else '')
        if log:
            log('CAS POST 200 without redirect: %s' % (hint or text[:120]))
        if hint:
            raise CardError('智慧安大登录被拒：%s' % hint, 'auth')
    for _ in range(12):
        if not location:
            break
        nxt = urllib.parse.urljoin(final, location)
        match = re.search(r'[?&]ticket=([^&#]+)', nxt)
        if match:
            return urllib.parse.unquote(match.group(1)), jar
        _code, final, headers, _text = _fetch(jar, nxt)
        location = headers.get('Location') if headers else None
    raise CardError('登录未拿到校园卡凭证（HTTP %s）' % code, 'protocol')


# --------------------------------------------------------------------------- 业务
class YcardClient:
    def __init__(self, cache_path=None, log=None):
        self.cache_path = cache_path
        self.log = log or (lambda _m: None)
        self.token = ''
        self.expire_at = 0.0
        self.profile = {}
        self._load()

    # -- 本地缓存 -----------------------------------------------------------
    def _load(self):
        if not self.cache_path:
            return
        try:
            with open(self.cache_path, 'r', encoding='utf-8') as fp:
                blob = json.load(fp)
        except (OSError, ValueError):
            return
        if isinstance(blob, dict):
            self.token = str(blob.get('token') or '')
            self.expire_at = float(blob.get('expireAt') or 0)
            self.profile = dict(blob.get('profile') or {})

    def _save(self):
        if not self.cache_path:
            return
        try:
            parent = os.path.dirname(os.fspath(self.cache_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = os.fspath(self.cache_path) + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as fp:
                json.dump({'token': self.token, 'expireAt': self.expire_at, 'profile': self.profile},
                          fp, ensure_ascii=False)
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.cache_path)
            try:
                os.chmod(self.cache_path, 0o600)
            except OSError:
                pass
        except OSError as exc:
            self.log('校园卡凭据保存失败：%s' % exc)

    def clear(self):
        self.token, self.expire_at, self.profile = '', 0.0, {}
        self._save()

    @property
    def logged_in(self):
        return bool(self.token)

    # -- 登录 ---------------------------------------------------------------
    def _exchange_ticket(self, ticket, jar, fallback_sno=''):
        """用一次性 CAS ticket 向 ycard 换取 bearer access_token 并保存。"""
        _code, _u, _h, text = _fetch(
            jar, BASE + '/berserker-auth/oauth/token',
            data={'username': ticket, 'password': ticket, 'grant_type': 'password',
                  'scope': 'all', 'loginFrom': 'h5', 'logintype': 'sso',
                  'device_token': 'h5', 'synAccessSource': 'h5'},
            headers={'Authorization': 'Basic ' + OAUTH_BASIC})
        try:
            payload = json.loads(text)
        except ValueError:
            raise CardError('校园卡换取令牌失败（返回不是 JSON）', 'protocol')
        token = str(payload.get('access_token') or '')
        if not token:
            raise CardError('校园卡换取令牌失败：%s' % (payload.get('error_description') or payload.get('msg') or text[:120]),
                            'auth')
        self.token = token
        self.profile = {'sno': str(payload.get('sno') or fallback_sno), 'name': str(payload.get('name') or '')}
        try:
            ttl = int(payload.get('expires_in') or 0)
        except (TypeError, ValueError):
            ttl = 0
        self.expire_at = time.time() + (ttl if ttl > 0 else 3600)
        self._save()
        return self.state()

    def login(self, username, password, force=False):
        username = (username or '').strip()
        if not username or not password:
            raise CardError('要先填学号和智慧安大密码', 'credentials')
        if self.token and not force and time.time() < self.expire_at - 60:
            return self.state()
        ticket, jar = _cas_ticket(username, password, self.log)
        return self._exchange_ticket(ticket, jar, fallback_sno=username)

    def login_via_cas_cookie(self, cas_cookie, force=True):
        """复用智慧安大（one.ahu.edu.cn）已登录的 CAS Cookie（如扫码产出的 CASTGC）直接换取校园卡 token。"""
        raw = str(cas_cookie or '').strip()
        if not raw:
            raise CardError('缺少智慧安大 CAS 登录态', 'auth')
        if self.token and not force and time.time() < self.expire_at - 60:
            return self.state()
        jar = _Jar()
        for part in raw.split(';'):
            if '=' not in part:
                continue
            k, v = part.strip().split('=', 1)
            k = k.strip()
            v = v.strip()
            if k and v:
                jar.items[('one.ahu.edu.cn', k)] = (v, False)
        if 'CASTGC=' not in raw and self.log:
            self.log('[校园卡] 扫码登录态里未发现 CASTGC Cookie，尝试直接换取票据')
        url = BASE + '/berserker-auth/cas/redirect/neusoftCas?targetUrl=' + urllib.parse.quote(TARGET_URL, safe='')
        cas_st_ticket = ''
        final_ticket = ''
        last_code = 0
        last_url = url
        for _ in range(14):
            code, final, headers, text = _fetch(jar, url)
            last_code = code
            last_url = final or url
            here = re.search(r'[?&]ticket=([^&#]+)', last_url)
            if here:
                ticket_here = urllib.parse.unquote(here.group(1))
                if '/berserker-auth/cas/' in urllib.parse.urlsplit(last_url).path:
                    cas_st_ticket = cas_st_ticket or ticket_here
                else:
                    final_ticket = ticket_here
                    break
            location = headers.get('Location') if headers else None
            if not location:
                break
            nxt = urllib.parse.urljoin(last_url, location)
            nxt_parts = urllib.parse.urlsplit(nxt)
            nxt_host = (nxt_parts.hostname or '').lower()
            nxt_path = nxt_parts.path or ''
            match = re.search(r'[?&]ticket=([^&#]+)', nxt)
            if match:
                ticket = urllib.parse.unquote(match.group(1))
                # CAS 回调 neusoftCas 还会再跳一次，把 CAS ST 票据换成校园卡自己的票据
                if nxt_host.endswith('ycard.ahu.edu.cn') and '/berserker-auth/cas/' not in nxt_path:
                    final_ticket = ticket
                    break
                cas_st_ticket = cas_st_ticket or ticket
                url = nxt
                continue
            url = nxt
        if not final_ticket and not cas_st_ticket:
            if self.log:
                self.log('[校园卡] 扫码 Cookie 未换到票据（HTTP %s，停在 %s）' % (last_code, last_url.split('?')[0]))
            raise CardError('智慧安大扫码会话未下发校园卡票据', 'expired')
        candidates = []
        if final_ticket:
            candidates.append(final_ticket)
        if cas_st_ticket and cas_st_ticket not in candidates:
            candidates.append(cas_st_ticket)
        last_exc = None
        for ticket in candidates:
            try:
                return self._exchange_ticket(ticket, jar)
            except CardError as exc:
                last_exc = exc
                if self.log:
                    self.log('[校园卡] 扫码票据兑换失败：%s' % exc)
        raise last_exc or CardError('校园卡换取令牌失败', 'auth')

    # -- 底层请求 -----------------------------------------------------------
    def _api(self, path, query=None, method='GET'):
        if not self.token:
            raise CardError('还没登录校园卡', 'auth')
        url = BASE + path
        if query:
            url += ('&' if '?' in url else '?') + urllib.parse.urlencode(query)
        code, _u, _h, text = _fetch(None, url, method=method,
                                    headers={'Synjones-Auth': 'bearer ' + self.token})
        if code == 401 or code == 403:
            self.clear()
            raise CardError('校园卡登录态过期了，重新登录一次', 'expired')
        try:
            return json.loads(text)
        except ValueError:
            raise CardError('校园卡接口返回了非 JSON（HTTP %s）' % code, 'protocol')

    def _check_ok(self, payload, action):
        if not isinstance(payload, dict):
            raise CardError('%s失败：返回格式异常' % action, 'protocol')
        if not payload.get('success', True):
            code = str(payload.get('code') or '')
            msg = str(payload.get('msg') or payload.get('message') or '未知原因')
            if code in ('401', '403') or '登录' in msg or '过期' in msg or '失效' in msg:
                self.clear()
                raise CardError('校园卡登录态过期了，重新登录一次', 'expired')
            raise CardError('%s失败：%s' % (action, msg), 'server')

    # -- 卡信息 -------------------------------------------------------------
    def card_info(self):
        payload = self._api('/berserker-app/ykt/tsm/queryCard',
                            {'scene': 'cardRecharge', 'synAccessSource': 'h5'})
        self._check_ok(payload, '查余额')
        return parse_card_info(payload, self.profile)

    # -- 流水 / 汇总 --------------------------------------------------------
    def turnover(self, page=1, size=20, time_from=None, time_to=None, kind=None):
        query = {'size': int(size), 'current': int(page), 'synAccessSource': 'h5'}
        if time_from:
            query['timeFrom'] = time_from
        if time_to:
            query['timeTo'] = time_to
        if kind in ('1', '2'):
            query['type'] = kind
        payload = self._api('/berserker-search/search/personal/turnover', query)
        self._check_ok(payload, '查消费流水')
        return parse_turnover(payload)

    def turnover_count(self, time_from, time_to):
        payload = self._api('/berserker-search/statistics/turnover/count',
                            {'timeFrom': time_from, 'timeTo': time_to, 'synAccessSource': 'h5'})
        self._check_ok(payload, '查月度汇总')
        return parse_turnover_count(payload)

    # -- 付款码 -------------------------------------------------------------
    def pay_info(self):
        payload = self._api('/berserker-app/ykt/tsm/codebarPayinfo',
                            {'synAccessSource': 'h5'})
        self._check_ok(payload, '查付款码账户')
        return parse_pay_info(payload)

    def pay_code(self, account=None, payacc=None, paytype=None):
        """获取校园卡付款码（与官方 H5 的 codebarPayinfo + batchGetBarCodeGet 一致）。"""
        chosen = {}
        if not account:
            info = self.pay_info()
            usable = [a for a in (info.get('accounts') or []) if a.get('usable')]
            if not usable:
                raise CardError('当前账户暂未开通校园卡付款码', 'server')
            chosen = next((a for a in usable if a.get('code') == 'CARD'), usable[0])
            account = chosen.get('account')
            payacc = chosen.get('payacc')
            paytype = chosen.get('paytype')
        if not account:
            raise CardError('付款码账户信息缺少卡号', 'protocol')
        query = {'account': str(account), 'payacc': str(payacc or '###'),
                 'paytype': str(paytype or '1'), 'synAccessSource': 'h5'}
        payload = self._api('/berserker-app/ykt/tsm/batchGetBarCodeGet', query)
        out = parse_pay_code(payload)
        out.update({'account': str(account), 'payacc': str(payacc or '###'),
                    'paytype': str(paytype or '1'),
                    'name': str(chosen.get('name') or self.profile.get('name') or '')})
        return out

    def state(self):
        return {'loggedIn': self.logged_in,
                'expireAt': int(self.expire_at),
                'profile': dict(self.profile)}


# --------------------------------------------------------------------------- 解析
def _cents(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return default


def parse_card_info(payload, profile=None):
    """把 queryCard 的返回整理成前端要的形状（金额：分）。"""
    data = (payload or {}).get('data') or {}
    cards = data.get('card') or []
    card = cards[0] if cards else {}
    accounts = card.get('accinfo') or []
    primary = accounts[0] if accounts else {}
    balance = _cents(primary.get('balance'))
    lost = _cents(card.get('lostflag'))
    frozen = _cents(card.get('freezeflag'))
    status = '正常'
    if lost:
        status = '已挂失'
    elif frozen:
        status = '已冻结'
    return {
        'ok': True,
        'balance': balance,
        'balanceText': '%.2f' % (balance / 100.0),
        'name': str(card.get('name') or (profile or {}).get('name') or ''),
        'sno': str(card.get('sno') or (profile or {}).get('sno') or ''),
        'cardNo': str(card.get('account') or card.get('cardname') or ''),
        'cardType': str(card.get('cardtype') or ''),
        'department': str(card.get('department_name') or ''),
        'status': status,
        'expire': str(card.get('expdate') or ''),
        'accounts': [{'name': str(a.get('name') or ''), 'type': str(a.get('type') or ''),
                      'balance': _cents(a.get('balance'))} for a in accounts],
    }


def parse_turnover(payload):
    data = (payload or {}).get('data') or {}
    records = []
    for item in (data.get('records') or []):
        amount = _cents(item.get('tranamt'))
        income = str(item.get('typeFrom') or '') == '1'
        records.append({
            'id': str(item.get('orderId') or ''),
            'amount': amount,
            'amountText': ('+' if income else '-') + '%.2f' % (abs(amount) / 100.0),
            'income': income,
            'balance': _cents(item.get('cardBalance')),
            'kind': str(item.get('turnoverType') or ''),
            'detail': str(item.get('consumeTypeName') or ''),
            'place': str(item.get('resume') or item.get('toMerchant') or ''),
            'terminal': str(item.get('locationName') or ''),
            'time': str(item.get('effectdateStr') or item.get('jndatetimeStr') or ''),
            'refund': str(item.get('isRefund') or '') in ('1', 'true', 'True'),
        })
    return {'ok': True, 'records': records,
            'total': data.get('total'), 'pages': data.get('pages')}


def parse_turnover_count(payload):
    data = (payload or {}).get('data') or {}
    expense = _cents(data.get('expenses'))
    income = _cents(data.get('income'))
    return {'ok': True, 'expense': expense, 'income': income,
            'expenseText': '%.2f' % (expense / 100.0), 'incomeText': '%.2f' % (income / 100.0)}


def _status_on(value):
    if isinstance(value, str):
        return value.strip().lower() not in ('', '0', 'false', 'null', 'none')
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def parse_pay_info(payload):
    """整理 codebarPayinfo 返回的可用付款账户列表。"""
    data = (payload or {}).get('data') or []
    if isinstance(data, dict):
        data = data.get('records') or data.get('list') or []
    accounts = []
    for item in data:
        if not isinstance(item, dict):
            continue
        code = str(item.get('code') or '')
        balance = None
        if code == 'CARD':
            balance = _cents(item.get('db_balance')) + _cents(item.get('unsettle_amount'))
        elif code == 'ACCOUNT':
            balance = _cents(item.get('accinfo_balance'))
        accounts.append({
            'id': str(item.get('id') or ''),
            'code': code,
            'name': str(item.get('name') or item.get('_acc_name') or ''),
            'account': str(item.get('account') or ''),
            'payacc': str(item.get('payacc') or '###'),
            'paytype': str(item.get('paytype') or '1'),
            'status': item.get('status'),
            'usable': _status_on(item.get('status')),
            'balance': balance,
        })
    return {'ok': True, 'accounts': accounts}


def parse_pay_code(payload):
    """解析 batchGetBarCodeGet：返回一组可依次轮换的付款码和单码有效秒数。"""
    payload = payload if isinstance(payload, dict) else {}
    code = payload.get('code')
    ok_code = payload.get('success') is True or code in (None, 0, '0', 200, '200')
    data = payload.get('data') if isinstance(payload.get('data'), dict) else {}
    raw = data.get('barcode') or []
    if isinstance(raw, str):
        raw = [raw]
    codes = [str(x).strip() for x in raw if str(x).strip()]
    if not ok_code or not codes:
        msg = (data.get('errmsg') or data.get('msg') or payload.get('msg')
               or payload.get('message') or '未返回付款码')
        raise CardError('付款码生成失败：%s' % msg, 'server')
    try:
        expires = int(data.get('expires') or 60)
    except (TypeError, ValueError):
        expires = 60
    expires = max(1, min(expires, 300))
    return {'ok': True, 'codes': codes[:10], 'expires': expires}


def month_range(year, month):
    """返回 (timeFrom, timeTo) 字符串，格式与 H5 一致：2026-12-01 00:00:00。"""
    year, month = int(year), int(month)
    if month < 1 or month > 12:
        raise ValueError('month out of range')
    first = '%04d-%02d-01 00:00:00' % (year, month)
    if month == 12:
        nxt = '%04d-01-01 00:00:00' % (year + 1)
    else:
        nxt = '%04d-%02d-01 00:00:00' % (year, month + 1)
    return first, nxt
