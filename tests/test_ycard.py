# -*- coding: utf-8 -*-
"""安大校园卡模块的离线自检。

DES 向量是用 JDK 跑参考实现（安大通 DES.java）算出来的：这些十六进制一旦对不上，
说明 CAS 登录的 rsa 字段会算错，登录必然被判「用户名或密码错误」——所以这里死锁住。
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'src'))

import ycard  # noqa: E402


# 参考实现：java Main "E125304010Ldk20070227LT-1234-abcdefgh"
JAVA_VECTOR_IN = 'E125304010Ldk20070227LT-1234-abcdefgh'
JAVA_VECTOR_OUT = ('CDE7C4E58234A238378D063CC94BDEA0D8671DE3A75CBE32F2271AAC7D67A413'
                   'AB945761E7BBC0845C738A303E0C1AE0C1BB5938DF9F21907DBBAFFA02992D4348'
                   'E117B5EFF25051769E5B5867347C02')


class DesTest(unittest.TestCase):
    def test_str_enc_matches_reference(self):
        self.assertEqual(ycard.str_enc(JAVA_VECTOR_IN), JAVA_VECTOR_OUT)

    def test_length_rule(self):
        # 每 4 个字符一段、每段 16 个 hex：n 个字符 -> ceil(n/4)*16 个 hex
        for text in ('a', 'abc', 'abcd', 'abcde', '测试123'):
            self.assertEqual(len(ycard.str_enc(text)), ((len(text) + 3) // 4) * 16, text)

    def test_empty(self):
        self.assertEqual(ycard.str_enc(''), '')


class ParseTest(unittest.TestCase):
    def test_card_info(self):
        payload = {'code': 0, 'success': True, 'msg': 'ok', 'data': {'card': [{
            'name': '测试同学', 'sno': 'E125304010', 'account': '6200123456', 'cardtype': '学生卡',
            'lostflag': 0, 'freezeflag': 0, 'acc_status': 1, 'expdate': '2029-09-01',
            'accinfo': [{'name': '主账户', 'type': '1', 'balance': 1731},
                        {'name': '热水', 'type': '2', 'balance': 0}],
        }]}}
        info = ycard.parse_card_info(payload)
        self.assertEqual(info['balance'], 1731)
        self.assertEqual(info['balanceText'], '17.31')
        self.assertEqual(info['name'], '测试同学')
        self.assertEqual(info['status'], '正常')
        self.assertEqual(len(info['accounts']), 2)

    def test_card_info_lost(self):
        payload = {'data': {'card': [{'name': 'x', 'lostflag': 1, 'accinfo': [{'balance': 0}]}]}}
        self.assertEqual(ycard.parse_card_info(payload)['status'], '已挂失')

    def test_card_info_zero_balance_is_normal(self):
        # acc_status=1 是正常状态；余额为 0 不能被误判成「未激活」
        payload = {'data': {'card': [{'name': 'x', 'acc_status': 1, 'lostflag': 0,
                                      'freezeflag': 0, 'accinfo': [{'balance': 0}]}]}}
        self.assertEqual(ycard.parse_card_info(payload)['status'], '正常')


class _FakeHdrs:
    def __init__(self, lines):
        self._lines = list(lines)

    def get_all(self, name):
        return list(self._lines) if name.lower() == 'set-cookie' else []


class _FakeResp:
    def __init__(self, lines):
        self.headers = _FakeHdrs(lines)


class JarTest(unittest.TestCase):
    def test_domain_and_host_only_isolation(self):
        jar = ycard._Jar()
        jar.absorb(_FakeResp(['SESSION=one; Path=/', 'SHARED=2; Domain=.ahu.edu.cn; Path=/']),
                   'https://one.ahu.edu.cn/cas/login')
        jar.absorb(_FakeResp(['SESSION=two; Path=/']),
                   'https://ycard.ahu.edu.cn/plat/')
        one = jar.header_for('https://one.ahu.edu.cn/x')
        card = jar.header_for('https://ycard.ahu.edu.cn/x')
        self.assertIn('SESSION=one', one)
        self.assertNotIn('SESSION=two', one)
        self.assertIn('SESSION=two', card)
        self.assertNotIn('SESSION=one', card)
        self.assertIn('SHARED=2', one)
        self.assertIn('SHARED=2', card)
        sub = jar.header_for('https://sub.ahu.edu.cn/x')
        self.assertIn('SHARED=2', sub)
        self.assertNotIn('SESSION=', sub)
        evil = jar.header_for('https://ahu.edu.cn.evil.com/x')
        self.assertNotIn('SHARED=2', evil)
        self.assertNotIn('SESSION=', evil)

    def test_turnover(self):
        payload = {'code': 0, 'success': True, 'data': {'total': 2, 'pages': 1, 'records': [
            {'orderId': 'A1', 'tranamt': 1250, 'cardBalance': 1731, 'typeFrom': '2',
             'turnoverType': '二维码支付', 'consumeTypeName': '联机扫码支付(被扫)',
             'resume': '桔园食堂一楼', 'effectdateStr': '2026-12-05 12:03:11', 'locationName': '7-12'},
            {'orderId': 'A2', 'tranamt': 20000, 'cardBalance': 1981, 'typeFrom': '1',
             'turnoverType': '充值', 'resume': '支付宝充值', 'effectdateStr': '2026-12-01 09:00:00'},
        ]}}
        out = ycard.parse_turnover(payload)
        self.assertEqual(out['total'], 2)
        first = out['records'][0]
        self.assertEqual(first['amountText'], '-12.50')
        self.assertFalse(first['income'])
        self.assertEqual(first['place'], '桔园食堂一楼')
        second = out['records'][1]
        self.assertEqual(second['amountText'], '+200.00')
        self.assertTrue(second['income'])

    def test_turnover_empty(self):
        out = ycard.parse_turnover({'code': 0, 'data': {'records': None, 'total': None}})
        self.assertEqual(out['records'], [])
        self.assertIsNone(out['total'])

    def test_turnover_count(self):
        out = ycard.parse_turnover_count({'code': 0, 'data': {'expenses': 3456, 'income': 20000}})
        self.assertEqual(out['expenseText'], '34.56')
        self.assertEqual(out['incomeText'], '200.00')

    def test_month_range(self):
        self.assertEqual(ycard.month_range(2026, 12)[0], '2026-12-01 00:00:00')
        self.assertEqual(ycard.month_range(2026, 12)[1], '2027-01-01 00:00:00')
        self.assertEqual(ycard.month_range(2026, 2)[1], '2026-03-01 00:00:00')


class PayCodeTest(unittest.TestCase):
    def test_parse_pay_info(self):
        payload = {'code': 200, 'data': [
            {'id': 1, 'code': 'CARD', 'account': '6200123456', 'payacc': '###',
             'paytype': '1', 'status': 1, 'db_balance': 1000, 'unsettle_amount': 31},
            {'id': 2, 'code': 'BANKCARD', 'account': 'B1', 'payacc': 'B1',
             'paytype': '1', 'status': 0},
        ]}
        out = ycard.parse_pay_info(payload)
        self.assertEqual(len(out['accounts']), 2)
        first = out['accounts'][0]
        self.assertTrue(first['usable'])
        self.assertEqual(first['balance'], 1031)
        self.assertEqual(first['account'], '6200123456')
        self.assertFalse(out['accounts'][1]['usable'])

    def test_parse_pay_code(self):
        out = ycard.parse_pay_code({
            'code': 200,
            'data': {'barcode': ['281234567890123456', '281234567890123457'], 'expires': 30},
        })
        self.assertEqual(out['codes'][0], '281234567890123456')
        self.assertEqual(len(out['codes']), 2)
        self.assertEqual(out['expires'], 30)

    def test_parse_pay_code_empty(self):
        with self.assertRaises(ycard.CardError):
            ycard.parse_pay_code({'code': 200, 'data': {'barcode': [], 'errmsg': '未开通'}})

    def test_parse_pay_code_rejects_explicit_failure(self):
        with self.assertRaises(ycard.CardError):
            ycard.parse_pay_code({'success': False, 'code': 200,
                                  'data': {'barcode': ['281234567890123456']}})

    def test_pay_code_prefers_card_account(self):
        client = ycard.YcardClient()
        calls = []

        def fake_api(path, query=None, method='GET'):
            calls.append((path, query))
            if 'codebarPayinfo' in path:
                return {'code': 200, 'data': [
                    {'id': 1, 'code': 'ACCOUNT', 'account': 'A1', 'payacc': 'A1',
                     'paytype': '1', 'status': 1},
                    {'id': 2, 'code': 'CARD', 'account': '6200123456', 'payacc': '###',
                     'paytype': '1', 'status': 1, 'db_balance': 500},
                ]}
            return {'code': 200, 'data': {'barcode': ['281234567890123456'], 'expires': 60}}

        client._api = fake_api
        out = client.pay_code()
        self.assertEqual(out['account'], '6200123456')
        self.assertEqual(out['codes'], ['281234567890123456'])
        self.assertEqual(calls[1][0], '/berserker-app/ykt/tsm/batchGetBarCodeGet')
        self.assertEqual(calls[1][1]['account'], '6200123456')
        self.assertEqual(calls[1][1]['payacc'], '###')


class LiveTest(unittest.TestCase):
    """真机联调：CARD_USER / CARD_PASS 存在时才跑（CI 上自动跳过）。"""

    @unittest.skipUnless(os.environ.get('CARD_USER') and os.environ.get('CARD_PASS'), '未配置真实账号')
    def test_live_flow(self):
        client = ycard.YcardClient()
        client.login(os.environ['CARD_USER'], os.environ['CARD_PASS'])
        info = client.card_info()
        self.assertTrue(info['ok'])
        self.assertGreaterEqual(info['balance'], 0)
        page = client.turnover(page=1, size=5)
        self.assertTrue(page['ok'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
