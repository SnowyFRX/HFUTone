"""webvpn.py —— 合肥工业大学 WebVPN 链接本地加解密转换器。

纯标准库 + cxcrypto AES-128-CFB（NoPadding），零第三方依赖：
- 算法：AES/CFB/NoPadding，key = iv = 'wrdvpnisthebest!'（16 字节）
- 加密格式：https://webvpn.hfut.edu.cn/{proto}/{keyHex}{cipherHex}{path}
  其中 proto 为 http / https（非默认端口时为 http-8080 / https-8443）
- 还原：剥去 32 位 keyHex 前缀后 AES-CFB 解密出原域名并拼回路径。
"""
from __future__ import annotations

import urllib.parse

import cxcrypto as cc

WEBVPN_HOST = 'webvpn.hfut.edu.cn'
WEBVPN_ORIGIN = f'https://{WEBVPN_HOST}'
WEBVPN_KEY = 'wrdvpnisthebest!'
WEBVPN_KEY_HEX = WEBVPN_KEY.encode('utf-8').hex()  # 32 位小写 hex


def is_webvpn_url(url: str) -> bool:
    s = (url or '').strip()
    if not s:
        return False
    try:
        p = urllib.parse.urlsplit(s)
    except ValueError:
        return False
    return (p.hostname or '').lower() == WEBVPN_HOST


def to_webvpn(url: str) -> str:
    """将校内明文 URL 转换为 HFUT WebVPN 加密链接。"""
    s = (url or '').strip()
    if not s:
        return ''
    if '://' not in s:
        s = 'http://' + s
    p = urllib.parse.urlsplit(s)
    host = (p.hostname or '').strip()
    if not host:
        return s
    if host.lower() == WEBVPN_HOST:
        return s
    scheme = (p.scheme or 'http').lower()
    if scheme not in ('http', 'https'):
        return s
    port = p.port
    if port and not ((scheme == 'http' and port == 80) or (scheme == 'https' and port == 443)):
        proto = f'{scheme}-{port}'
    else:
        proto = scheme
    cipher_hex = cc.aes_cfb_encrypt_hex(host, WEBVPN_KEY, WEBVPN_KEY)
    path = p.path or '/'
    if not path.startswith('/'):
        path = '/' + path
    tail = path
    if p.query:
        tail += '?' + p.query
    if p.fragment:
        tail += '#' + p.fragment
    return f'{WEBVPN_ORIGIN}/{proto}/{WEBVPN_KEY_HEX}{cipher_hex}{tail}'


def from_webvpn(url: str) -> str:
    """将 HFUT WebVPN 加密链接还原为原始明文 URL。"""
    s = (url or '').strip()
    if not s:
        return ''
    p = urllib.parse.urlsplit(s)
    if (p.hostname or '').lower() != WEBVPN_HOST:
        return s
    parts = [seg for seg in (p.path or '').split('/') if seg]
    if len(parts) < 2:
        return s
    proto_raw = parts[0].lower()
    enc_host = parts[1]
    if len(enc_host) <= 32:
        return s
    if '-' in proto_raw:
        scheme, port_str = proto_raw.split('-', 1)
    else:
        scheme, port_str = proto_raw, ''
    if scheme not in ('http', 'https'):
        return s
    try:
        iv_bytes = bytes.fromhex(enc_host[:32])
        iv_str = iv_bytes.decode('latin-1')
        # 当 iv 与默认 key 一致时直接复用标准接口；兼容非默认 16 字节 IV
        if enc_host[:32].lower() == WEBVPN_KEY_HEX:
            host = cc.aes_cfb_decrypt_hex(enc_host[32:], WEBVPN_KEY, WEBVPN_KEY)
        else:
            host = cc.aes_cfb_decrypt_hex(enc_host[32:], WEBVPN_KEY, iv_str)
    except ValueError:
        return s
    netloc = f'{host}:{port_str}' if port_str.isdigit() else host
    rest = '/' + '/'.join(parts[2:]) if len(parts) > 2 else '/'
    if (p.path or '').endswith('/') and not rest.endswith('/'):
        rest += '/'
    tail = rest
    if p.query:
        tail += '?' + p.query
    if p.fragment:
        tail += '#' + p.fragment
    return f'{scheme}://{netloc}{tail}'
