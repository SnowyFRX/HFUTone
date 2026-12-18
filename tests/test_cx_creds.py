# -*- coding: utf-8 -*-
"""tests/test_cx_creds.py —— 学习通「记住密码、过期自动重登」

覆盖三件事：
1. CxStore 存取往返（密文形态、清空后仍保留 uniqueId）；
2. 没有 cookie 时才尝试自动重登，已有登录态绝不重复登录；
3. 60 秒节流：失败不会连点把服务端打出风控。
"""
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'web'))

import cxapi


class FakeApi:
    """替掉真实网络：只记调用次数，按需返回成功/失败。"""

    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def login_by_password(self, phone, password):
        self.calls.append((phone, password))
        return (self.ok, '' if self.ok else '账号或密码错误')


def make_store(tmp):
    return cxapi.CxStore(Path(tmp) / 'cx.json')


def test_store_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        store = make_store(tmp)
        assert store.get_creds() == ('', ''), '没存过时应该是两个空串'
        assert store.save_creds('13800000000', 'pw-123456')
        phone, pwd = store.get_creds()
        assert phone == '13800000000', phone
        assert pwd == 'pw-123456', pwd
        # uniqueId 属于设备指纹，清凭证时不能跟着丢
        uid = store.get_unique_id()
        assert store.clear_creds()
        assert store.get_creds() == ('', ''), '清空后不该还能读到密码'
        assert store.get_unique_id() == uid, 'uniqueId 被误删了'


def make_state(api):
    import server

    class Stub:
        pass

    st = Stub()
    st.logged_in = False
    st.lock = __import__('threading').RLock()
    st.error = ''
    st._auto_at = 0.0
    st.signer = Stub()
    st.signer.api = api
    # 直接把方法挂到桩对象上，逻辑与 server.CxState 共用同一份实现
    st.ensure_login = server.CxState.ensure_login.__get__(st, Stub)
    return st


def test_auto_login_once():
    import server

    with tempfile.TemporaryDirectory() as tmp:
        old = cxapi.CxStore
        try:
            cxapi.CxStore = lambda *a, **kw: old(Path(tmp) / 'cx.json')  # type: ignore
            api = FakeApi(ok=True)
            st = make_state(api)
            assert st.ensure_login() is False, '没存密码时应当直接放弃'
            assert len(api.calls) == 0, '没密码就不该向服务端发登录请求'

            cxapi.CxStore().save_creds('13800000000', 'pw')
            st._auto_at = 0.0
            assert st.ensure_login() is True
            assert api.calls[-1] == ('13800000000', 'pw'), api.calls

            # 已登录就不再登录
            st.logged_in = True
            before = len(api.calls)
            assert st.ensure_login() is True
            assert len(api.calls) == before, '已有登录态时不该重复登录'

            # 未登录 + 刚试过 -> 60 秒节流
            st.logged_in = False
            st._auto_at = time.time()
            assert st.ensure_login() is False
            assert len(api.calls) == before, '节流期内不该再打服务端'
        finally:
            cxapi.CxStore = old  # type: ignore


def test_auto_login_failure_keeps_quiet():
    with tempfile.TemporaryDirectory() as tmp:
        old = cxapi.CxStore
        try:
            cxapi.CxStore = lambda *a, **kw: old(Path(tmp) / 'cx.json')  # type: ignore
            cxapi.CxStore().save_creds('13800000000', 'wrong')
            api = FakeApi(ok=False)
            st = make_state(api)
            assert st.ensure_login() is False, '密码错时应该返回 False 而不是抛异常'
            assert st.error == '', '失败不该把错误写进前端状态栏'
        finally:
            cxapi.CxStore = old  # type: ignore


if __name__ == '__main__':
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            fn()
            print('[PASS]', name)
