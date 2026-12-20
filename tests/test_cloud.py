"""cloud.py 联网公告与平台匹配 / 紧急度排序 / 批量已读测试。"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

import cloud  # noqa: E402


class CloudNoticesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='hfutone-cloud-'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_is_android_detects_android_root(self):
        with mock.patch.dict(os.environ, {'ANDROID_ROOT': '/system'}, clear=True):
            self.assertTrue(cloud.is_android())
            self.assertEqual(cloud.platform_name(), 'android')

    def test_platform_matches_windows_aliases(self):
        self.assertTrue(cloud._platform_matches(['windows_webview'], 'windows'))
        self.assertTrue(cloud._platform_matches(['windows'], 'windows_webview'))
        self.assertTrue(cloud._platform_matches(['desktop'], 'windows'))
        self.assertFalse(cloud._platform_matches(['android'], 'windows'))
        self.assertTrue(cloud._platform_matches(['android'], 'android'))
        self.assertTrue(cloud._platform_matches([], 'android'))

    def test_active_notices_keeps_read_and_orders_unread_urgent_first(self):
        notices = [
            {'id': '2026-12-10-01', 'title': '普通旧公告', 'level': 'info', 'content': 'a'},
            {'id': '2026-12-11-01', 'title': '普通新公告', 'level': 'info', 'content': 'b'},
            {'id': '2026-12-12-01', 'title': '紧急公告', 'level': 'urgent', 'content': 'c'},
            {'id': '2026-12-12-02', 'title': '高危公告', 'level': 'critical', 'content': 'd'},
            {'id': '2026-12-13-01', 'title': '安卓专属', 'level': 'info', 'platforms': ['android'], 'content': 'e'},
            {'id': '2026-12-13-02', 'title': '已过期', 'level': 'urgent', 'expire_at': '2020-01-01T00:00:00+08:00'},
        ]
        all_win = cloud.active_notices(notices, 'windows', '3.1.1',
                                       read_ids=['2026-12-10-01'], now=1800000000.0)
        ids = [n['id'] for n in all_win]
        self.assertEqual(ids, ['2026-12-12-02', '2026-12-12-01', '2026-12-11-01', '2026-12-10-01'])
        self.assertFalse(all_win[0]['read'])
        self.assertTrue(all_win[-1]['read'])

        # visible_notices 仍仅返回未读（向后兼容）
        unread = cloud.visible_notices(notices, 'windows', '3.1.1',
                                       read_ids=['2026-12-10-01'], now=1800000000.0)
        self.assertEqual([n['id'] for n in unread],
                         ['2026-12-12-02', '2026-12-12-01', '2026-12-11-01'])

        # android 平台能收到 android 专属公告
        all_and = cloud.active_notices(notices, 'android', '3.1.1', read_ids=[], now=1800000000.0)
        self.assertIn('2026-12-13-01', [n['id'] for n in all_and])

    def test_active_notices_filters_by_school(self):
        notices = [
            {'id': 'n-all', 'title': '全学校', 'level': 'info', 'content': 'a'},
            {'id': 'n-hfut', 'title': '合工大专属', 'level': 'info', 'content': 'b', 'schools': ['hfut']},
            {'id': 'n-ahu', 'title': '安大专属', 'level': 'urgent', 'content': 'c', 'schools': ['ahu']},
            {'id': 'n-none', 'title': '免教务', 'level': 'info', 'content': 'd', 'schools': ['none']},
        ]
        now = 1800000000.0
        hfut_ids = [n['id'] for n in cloud.active_notices(
            notices, 'android', '3.2.7', read_ids=[], now=now, school='hfut')]
        self.assertEqual(sorted(hfut_ids), ['n-all', 'n-hfut'])
        ahu_ids = [n['id'] for n in cloud.active_notices(
            notices, 'android', '3.2.7', read_ids=[], now=now, school='ahu')]
        self.assertEqual(sorted(ahu_ids), ['n-ahu', 'n-all'])
        none_ids = [n['id'] for n in cloud.active_notices(
            notices, 'android', '3.2.7', read_ids=[], now=now, school='none')]
        self.assertEqual(sorted(none_ids), ['n-all', 'n-none'])
        # 旧调用方不传 school：按 hfut 处理，安大专属公告不应下发
        legacy_ids = [n['id'] for n in cloud.visible_notices(
            notices, 'android', '3.2.7', read_ids=[], now=now)]
        self.assertEqual(sorted(legacy_ids), ['n-all', 'n-hfut'])

    def test_mark_read_many_persists_deduped(self):
        cloud.mark_read_many(self.tmp, ['n1', 'n2', 'n1', ''])
        self.assertEqual(cloud.read_ids(self.tmp), ['n1', 'n2'])
        cloud.mark_read(self.tmp, 'n3')
        self.assertEqual(cloud.read_ids(self.tmp), ['n1', 'n2', 'n3'])

    def test_fetch_notices_uses_with_headers_and_preserves_cache_on_offline(self):
        calls = []

        class _R:
            def __init__(self, status, body, headers=''):
                self.status = status
                self.body = body
                self.headers = headers

        def fake_req(method, url, **kw):
            calls.append(kw)
            if len(calls) == 1:
                # 模拟网络请求期间并发写已读，确认不会被旧缓存快照覆盖
                cloud.mark_read(self.tmp, 'already-read-1')
                return _R(200, '{"poll_interval_sec":120,"notices":[{"id":"n1","title":"t","content":"c"}]}',
                          'HTTP/1.1 200 OK\r\nETag: "abc-1"\r\n')
            if len(calls) == 2:
                return _R(304, '', '')
            return _R(0, '', '')  # 离线/超时

        r1 = cloud.fetch_notices(self.tmp, fake_req, force=True)
        self.assertTrue(r1['ok'])
        self.assertTrue(calls[0].get('with_headers'), '必须带 with_headers=True 才能拿到 ETag')
        self.assertEqual(len(r1['notices']), 1)
        self.assertIn('already-read-1', cloud.read_ids(self.tmp), '并发写入的已读记录不能被覆盖')

        r2 = cloud.fetch_notices(self.tmp, fake_req, force=True)
        self.assertEqual((calls[1].get('extra_headers') or {}).get('If-None-Match'), '"abc-1"')
        self.assertTrue(r2['cached'])
        self.assertEqual(len(r2['notices']), 1)

        r3 = cloud.fetch_notices(self.tmp, fake_req, force=True)
        self.assertTrue(r3['cached'], '断网时必须回退保留本地缓存，绝不能清空')
        self.assertEqual(len(r3['notices']), 1)
        self.assertTrue(r3['error'])

    def test_send_ping_repings_when_daily_counts_increase(self):
        sent = []

        class _R:
            status = 200

        def fake_req(method, url, **kw):
            sent.append(kw.get('data'))
            return _R()

        res1 = cloud.send_ping(self.tmp, fake_req, '3.1.1', ykt_uid='100',
                               counts={'ykt_sign': 0, 'cx_sign': 0, 'ai_ask': 0})
        self.assertTrue(res1['ok'])
        self.assertEqual(len(sent), 1)

        # 计数没涨：跳过
        res2 = cloud.send_ping(self.tmp, fake_req, '3.1.1', ykt_uid='100',
                               counts={'ykt_sign': 0, 'cx_sign': 0, 'ai_ask': 0})
        self.assertEqual(res2.get('skipped'), 'already_pinged')
        self.assertEqual(len(sent), 1)

        # 签到次数增加：补报一次
        res3 = cloud.send_ping(self.tmp, fake_req, '3.1.1', ykt_uid='100',
                               counts={'ykt_sign': 2, 'cx_sign': 1, 'ai_ask': 0})
        self.assertTrue(res3['ok'])
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[1]['daily_counts']['ykt_sign'], 2)

    def test_send_ping_reports_jw_school_and_repings_when_school_changes(self):
        sent = []

        class _R:
            status = 200

        def fake_req(method, url, **kw):
            sent.append(kw.get('data'))
            return _R()

        # 首次上报带学校模式
        res1 = cloud.send_ping(self.tmp, fake_req, '3.2.7', ykt_uid='100',
                               jw_logged_in=True, jw_school='hfut',
                               counts={'ykt_sign': 0, 'cx_sign': 0, 'ai_ask': 0})
        self.assertTrue(res1['ok'])
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]['jw_school'], 'hfut')
        self.assertTrue(sent[0]['jw_logged_in'])

        # 同一天同登录态同学校同计数：跳过
        res2 = cloud.send_ping(self.tmp, fake_req, '3.2.7', ykt_uid='100',
                               jw_logged_in=True, jw_school='hfut',
                               counts={'ykt_sign': 0, 'cx_sign': 0, 'ai_ask': 0})
        self.assertEqual(res2.get('skipped'), 'already_pinged')
        self.assertEqual(len(sent), 1)

        # 当天切换学校（合工大 → 安大）：login_sig 变化必须补报
        res3 = cloud.send_ping(self.tmp, fake_req, '3.2.7', ykt_uid='100',
                               jw_logged_in=True, jw_school='ahu',
                               counts={'ykt_sign': 0, 'cx_sign': 0, 'ai_ask': 0})
        self.assertTrue(res3['ok'])
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[1]['jw_school'], 'ahu')

        # 非法学校值安全降级为 None
        res4 = cloud.send_ping(self.tmp, fake_req, '3.2.7', ykt_uid='100',
                               jw_logged_in=False, jw_school='bogus',
                               counts={'ykt_sign': 0, 'cx_sign': 0, 'ai_ask': 0}, force=True)
        self.assertTrue(res4['ok'])
        self.assertIsNone(sent[-1]['jw_school'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
