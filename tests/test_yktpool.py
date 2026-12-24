"""test_yktpool.py —— 多账号池与 identity 隔离的自检。

核心断言：两个账号的 uid / uuid / cookie 绝不互相污染。
这是 2026-12-14 多账号改造的第一验收项——串号会把签到写到别人名下。
"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / 'src'))

import yktcore                                                   # noqa: E402
import yktapi                                                    # noqa: E402

# 隔离配置目录，别碰真实登录态
def _mktmp(prefix: str) -> Path:
    """建临时目录，落在仓库外。

    本机 tempfile.gettempdir() 会回退到仓库根（TEMP 不可写时），
    那样测试产物会混进 git 工作区，所以显式用 home 下的专用目录。
    """
    base = Path(os.environ.get('HFUT_TEST_TMP')
                or (Path(__file__).resolve().parent.parent.parent / '.hfutone-test-tmp'))
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(base)))


_TMP = _mktmp('hfutone-pool-')
yktcore.CONFIG_DIR = _TMP
yktcore.CONFIG_FILE = _TMP / 'config.json'

import yktpool                                                   # noqa: E402


class PoolBasics(unittest.TestCase):
    def setUp(self):
        self.dir = _mktmp('hfutone-poolcase-')
        self.pool = yktpool.YktPool(root=self.dir)

    def test_no_accounts_falls_back_to_legacy(self):
        """没配多账号时必须退回旧单例，不能凭空造账号。"""
        self.assertFalse(self.pool.has_accounts())
        y = self.pool.active()
        self.assertEqual(y.account_id, '', '没配多账号时应走旧单例（account_id 为空）')

    def test_add_and_list(self):
        aid = self.pool.add('张三', copy_from_active=False)
        self.assertTrue(aid.startswith('acc_'))
        listed = self.pool.list()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['id'], aid)
        self.assertEqual(listed[0]['name'], '张三')
        self.assertTrue(listed[0]['active'])

    def test_max_accounts(self):
        for i in range(yktpool.MAX_ACCOUNTS):
            self.pool.add(f'a{i}', copy_from_active=False)
        with self.assertRaises(ValueError):
            self.pool.add('overflow', copy_from_active=False)

    def test_remove_active_falls_back(self):
        a = self.pool.add('A', copy_from_active=False)
        b = self.pool.add('B', copy_from_active=False)
        self.assertTrue(self.pool.set_active(a))
        self.assertTrue(self.pool.remove(a))
        self.assertNotEqual(self.pool.active_id(), a)
        self.assertEqual(self.pool.active().account_id, b)

    def test_store_files_are_separate(self):
        a = self.pool.add('A', copy_from_active=False)
        b = self.pool.add('B', copy_from_active=False)
        self.assertNotEqual(self.pool.store_path(a), self.pool.store_path(b))


class IdentityIsolation(unittest.TestCase):
    """两个账号的 identity 必须互相独立——这是防串号的核心。"""

    def setUp(self):
        self.dir = _mktmp('hfutone-ident-')
        self.pool = yktpool.YktPool(root=self.dir)
        self.a = self.pool.add('A', copy_from_active=False)
        self.b = self.pool.add('B', copy_from_active=False)

    def _prep(self, aid, uid, uuid, cookie):
        y = self.pool.get(aid)
        y.store.save_cookie(cookie)
        y.store.save_user({'userId': str(uid), 'name': aid})
        raw = y.store.read_raw()
        raw['device_uuid'] = uuid
        y.store.write_raw(raw)
        return y

    def test_identity_differs(self):
        ya = self._prep(self.a, 11111111, 'a' * 32, 'sessionid=aaa')
        yb = self._prep(self.b, 22222222, 'b' * 32, 'sessionid=bbb')
        ia = ya.identity
        ib = yb.identity
        self.assertEqual(ia[1], '11111111')
        self.assertEqual(ib[1], '22222222')
        self.assertEqual(ia[2], 'a' * 32)
        self.assertEqual(ib[2], 'b' * 32)
        self.assertNotEqual(ia, ib)
        self.assertNotEqual(ya.cookie, yb.cookie)

    def test_no_global_pollution(self):
        """创建第二个实例不能改掉第一个实例读到的 uid。"""
        ya = self._prep(self.a, 11111111, 'a' * 32, 'sessionid=aaa')
        first = ya.identity
        self._prep(self.b, 22222222, 'b' * 32, 'sessionid=bbb')
        second = ya.identity
        self.assertEqual(first, second, 'B 的创建污染了 A 的身份')

    def test_request_uses_explicit_identity(self):
        """request(identity=...) 必须优先于全局值。"""
        ya = self._prep(self.a, 33333333, 'c' * 32, 'sessionid=ccc')
        captured = {}

        def fake_request(method, url, **kw):
            captured.update(kw)
            return yktcore.Resp(200, '{"code":0}', '')

        old = yktcore.request
        try:
            yktcore.request = fake_request
            ya._req('GET', 'https://www.yuketang.cn/api/v3/classroom/on-lesson',
                    cookie=ya.cookie)
        finally:
            yktcore.request = old

        ident = captured.get('identity')
        self.assertIsNotNone(ident, 'identity 必须被显式传入')
        self.assertEqual(ident[1], '33333333')
        self.assertEqual(ident[2], 'c' * 32)


class LegacyCompat(unittest.TestCase):
    """旧调用 `YKT.ykt` 必须还能用（40+ 处调用依赖它）。"""

    def test_property_returns_instance(self):
        d = _mktmp('hfutone-legacy-')
        pool = yktpool.YktPool(root=d)
        y = pool.active()
        self.assertTrue(hasattr(y, 'signin_full'))
        self.assertTrue(hasattr(y, 'cookie'))


class RegressionIsolation(unittest.TestCase):
    """覆盖 2026-12-14 review 修复的关键隔离与中断回归测试。"""

    def test_curl_path_uses_explicit_identity(self):
        """桌面端 curl 分支必须使用显式 identity，而非模块级全局。"""
        captured_args = []

        class _FakeProc:
            stdout = '{"code":0}' + yktcore.CODE_MARK + '200'
            stderr = ''
            returncode = 0

        old_run = yktcore.subprocess.run
        old_use_curl = yktcore._use_curl
        old_uid = yktcore._app_uid
        old_uuid = yktcore._app_uuid
        old_app = yktcore.APP_IDENTITY
        try:
            yktcore._use_curl = lambda: True
            yktcore.APP_IDENTITY = False
            yktcore._app_uid = '10000001'
            yktcore._app_uuid = '1' * 32

            def fake_run(args, **kw):
                captured_args.append(list(args))
                return _FakeProc()

            yktcore.subprocess.run = fake_run
            yktcore.request(
                'GET',
                'https://changjiang.yuketang.cn/api/v3/classroom/on-lesson',
                cookie='sessionid=sub',
                identity=(True, '99999999', '9' * 32),
            )
        finally:
            yktcore.subprocess.run = old_run
            yktcore._use_curl = old_use_curl
            yktcore._app_uid = old_uid
            yktcore._app_uuid = old_uuid
            yktcore.APP_IDENTITY = old_app

        self.assertEqual(len(captured_args), 1)
        flat = ' '.join(captured_args[0])
        self.assertIn('x-uid: 99999999', flat)
        self.assertIn('uuid: ' + '9' * 32, flat)
        self.assertNotIn('10000001', flat)

    def test_sub_account_store_never_touches_global_cookie_file(self):
        """子账号 Store 不得回退读全局 cookie.txt，也不得覆盖/删除它。"""
        d = _mktmp('hfutone-ckfile-')
        old_cfg = yktcore.CONFIG_FILE
        old_ck = yktcore.COOKIE_FILE
        try:
            yktcore.CONFIG_FILE = d / 'config.json'
            yktcore.COOKIE_FILE = d / 'cookie.txt'
            yktcore.COOKIE_FILE.write_text('sessionid=MAIN_ONLY', 'utf-8')

            sub = yktcore.Store(d / 'ykt-acc-sub1.json')
            self.assertEqual(sub.get_cookie(), '', '空白子账号不得串读主账号 cookie.txt')

            sub.save_cookie('sessionid=SUB_COOKIE')
            self.assertEqual(yktcore.COOKIE_FILE.read_text('utf-8'), 'sessionid=MAIN_ONLY')

            sub.clear_cookie()
            self.assertTrue(yktcore.COOKIE_FILE.exists(), '清空子账号不得删全局 cookie.txt')
        finally:
            yktcore.CONFIG_FILE = old_cfg
            yktcore.COOKIE_FILE = old_ck

    def test_first_add_migrates_legacy_main_and_creates_blank_sub(self):
        """首次从单账号添加新账号时，自动保留原主账号并新建空白子账号。"""
        d = _mktmp('hfutone-mig-')
        old_cfg = yktcore.CONFIG_FILE
        old_ck = yktcore.COOKIE_FILE
        try:
            yktcore.CONFIG_FILE = d / 'config.json'
            yktcore.COOKIE_FILE = d / 'cookie.txt'
            legacy = yktcore.Store(yktcore.CONFIG_FILE)
            legacy.save_app_cookie('sessionid=MAIN_APP')
            legacy.save_app_identity(True)
            legacy.save_user({'userId': '8888', 'name': '本人'})

            pool = yktpool.YktPool(root=d)
            new_id = pool.add('室友A')
            listed = pool.list()
            self.assertEqual(len(listed), 2, '应自动保留主账号 + 新增空白室友账号')
            names = {a['name']: a for a in listed}
            self.assertIn('本人', names)
            self.assertIn('室友A', names)
            self.assertTrue(names['本人']['hasApp'])
            self.assertFalse(names['室友A']['hasApp'])
            self.assertFalse(names['室友A']['hasWeb'])
            self.assertEqual(pool.active_id(), new_id)
        finally:
            yktcore.CONFIG_FILE = old_cfg
            yktcore.COOKIE_FILE = old_ck

    def test_exclude_primary_user_id_and_create_helper(self):
        """list(exclude_user_id=...) 自动过滤与主账号重复的旧迁移条目；create_helper 不切主账号。"""
        d = _mktmp('hfutone-helper-')
        pool = yktpool.YktPool(root=d)
        a1 = pool.create_helper('自己旧迁移', user_id='10086')
        a2 = pool.create_helper('室友B', user_id='20086')
        pool.get(a1).store.save_app_cookie('sessionid=SELF')
        pool.get(a2).store.save_app_cookie('sessionid=ROOMMATE')
        filtered = pool.list(exclude_user_id='10086')
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]['id'], a2)
        self.assertEqual(pool.find_by_user_id('20086'), a2)

    def test_clear_cookie_wipes_both_credentials_and_memory_user(self):
        """退出登录必须同时清掉 App/Web 两套凭据与内存 self.user，避免设置页仍显示旧主账号。"""
        d = _mktmp('hfutone-logout-')
        st = yktcore.Store(d / 'config.json')
        st.save_cookie('sessionid=WEB')
        st.save_app_cookie('sessionid=APP')
        st.save_app_identity(False)
        st.save_user({'userId': '999', 'name': '测试本人'})
        y = yktapi.Ykt(store=st, account_id='acc_logout')
        self.assertEqual(y.user.get('name'), '测试本人')
        y.clear_cookie()
        self.assertEqual(y.user, {})
        self.assertEqual(st.get_cookie(), '')
        self.assertEqual(st.get_app_cookie(), '')
        self.assertEqual(st.get_user(), {})

    def test_account_id_validation_blocks_path_traversal(self):
        """非法 accountId（含路径穿越）必须被 store_path / has_account 拒绝。"""
        d = _mktmp('hfutone-sec-')
        pool = yktpool.YktPool(root=d)
        aid = pool.create_helper('正常室友')
        self.assertTrue(pool.has_account(aid))
        self.assertFalse(pool.has_account('nonexistent'))
        for bad in ('../escape', '..\\escape', 'a/b', 'acc.json', '', 'x' * 50):
            self.assertFalse(yktpool.is_valid_account_id(bad), f'应拒绝非法 ID: {bad!r}')
            self.assertFalse(pool.has_account(bad))
            with self.assertRaises(ValueError):
                pool.store_path(bad)

        # 损坏配置里含非法 id 时 _load 应忽略，且即使内存被注入非法 key，remove() 也能安全移除并落盘
        (d / yktpool.META_NAME).write_text(
            '{"version": 1, "activeId": "", "accounts": [{"id": "../bad", "name": "坏"}, {"id": "' + aid + '", "name": "好"}]}',
            encoding='utf-8',
        )
        pool2 = yktpool.YktPool(root=d)
        self.assertFalse(pool2.has_account('../bad'))
        self.assertTrue(pool2.has_account(aid))
        pool2._accounts['../bad'] = yktpool.Account('../bad', '坏')
        self.assertTrue(pool2.remove('../bad'))
        self.assertFalse('../bad' in pool2._accounts)


if __name__ == '__main__':
    unittest.main(verbosity=2)
