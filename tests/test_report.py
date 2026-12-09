"""战报计数准确性单测：活动级去重、30 天窗口、补录幂等、先失败后成功不重复算失败。"""
from __future__ import annotations

import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

try:
    import yktcore  # noqa: F401
except ImportError:
    stub = types.ModuleType('yktcore')
    stub.CONFIG_DIR = Path(tempfile.gettempdir()) / 'hfutone-test-report'
    stub.log = lambda *_a, **_kw: None
    stub.Resp = object
    stub.request = lambda *_a, **_kw: None
    stub.is_android = lambda: False
    sys.modules['yktcore'] = stub
    for _mod in ('yktapi', 'cxapi'):
        if _mod not in sys.modules:
            sys.modules[_mod] = types.ModuleType(_mod)

import autosign  # noqa: E402


class ReportCountingTest(unittest.TestCase):
    def _make_engine(self, tmpdir: Path, now_ts: float = 1_800_000_000.0):
        eng = autosign.AutoSignEngine(
            get_settings=lambda: {},
            get_cx=lambda: None,
            get_ykt=lambda: None,
            clock=lambda: now_ts,
        )
        eng._events_path = tmpdir / 'autosign-events.jsonl'
        return eng

    def test_dedup_30d_window_and_retry_recovery(self):
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as td:
            eng = self._make_engine(Path(td), now_ts=now)
            rows = [
                # 同一场学习通签到（refId=1001）先失败一次、再 IM 秒签成功、再被扫到 already：应只算 1 次成功、0 次失败、IM=1、早八=1
                {'ts': now - 300, 'time': '08:05:10', 'platform': 'cx', 'status': 'failed',
                 'name': '数据结构 · 二维码签到', 'detail': '重试中', 'trigger': '定时轮询', 'refId': '1001'},
                {'ts': now - 280, 'time': '08:05:30', 'platform': 'cx', 'status': 'signed',
                 'name': '数据结构 · 二维码签到', 'detail': '成功', 'trigger': 'IM实时', 'refId': '1001'},
                {'ts': now - 200, 'time': '08:06:50', 'platform': 'cx', 'status': 'already',
                 'name': '数据结构 · 二维码签到', 'detail': '已签', 'trigger': '定时轮询', 'refId': '1001'},
                # 同一雨课堂活动（refId=2002）被重复补录 3 次：应只算 1 次
                {'ts': now - 100, 'time': '10:15:00', 'platform': 'ykt', 'status': 'signed',
                 'name': '操作系统', 'detail': '补录今日已签', 'trigger': '战报补录', 'refId': '2002'},
                {'ts': now - 90, 'time': '10:16:00', 'platform': 'ykt', 'status': 'signed',
                 'name': '操作系统', 'detail': '补录今日已签', 'trigger': '战报补录', 'refId': '2002'},
                {'ts': now - 80, 'time': '10:17:00', 'platform': 'ykt', 'status': 'signed',
                 'name': '课堂 2002', 'detail': '补录今日已签', 'trigger': '战报补录', 'refId': '2002'},
                # 31 天前的过期记录：不计入近 30 天战报
                {'ts': now - 31 * 86400, 'time': '08:00:00', 'platform': 'cx', 'status': 'signed',
                 'name': '过期课程', 'detail': '旧记录', 'trigger': 'IM实时', 'refId': 'old-1'},
                # 系统事件 / 通知测试事件：不计入签到统计
                {'ts': now - 50, 'time': '09:00:00', 'platform': 'system', 'status': 'signed',
                 'name': '系统测试', 'detail': '', 'trigger': '通知测试', 'refId': 'sys-1'},
                # 真正失败的活动（未恢复）：算 1 次失败
                {'ts': now - 40, 'time': '14:00:00', 'platform': 'cx', 'status': 'failed',
                 'name': '编译原理 · 拍照签到', 'detail': '超时', 'trigger': '定时轮询', 'refId': '3003'},
            ]
            eng._events_path.write_text('\n'.join(json.dumps(r, ensure_ascii=False) for r in rows) + '\n', 'utf-8')
            rep = eng.report_payload()
            self.assertTrue(rep['ok'])
            self.assertEqual(rep['totalSigned'], 2)
            self.assertEqual(rep['totalFailed'], 1)
            self.assertEqual(rep['successRate'], 67)
            self.assertEqual(rep['imSigned'], 1)
            self.assertEqual(rep['earlyEight'], 1)
            self.assertEqual(rep['earliestTime'], '08:05')
            names = [c['name'] for c in rep['topCourses']]
            self.assertIn('数据结构', names)
            self.assertIn('操作系统', names)

    def test_backfill_ykt_today_is_idempotent_across_restart(self):
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            eng1 = self._make_engine(p, now_ts=now)
            lessons = [{'lessonId': '9901', 'signinStatus': True, 'name': '高等数学', 'checkedAt': '01-15 08:10'}]
            added1 = eng1.backfill_ykt_today(lessons)
            self.assertEqual(added1, 1)

            # 模拟重启：新建空内存引擎，指向同一个 events.jsonl，再补录不能重复加
            eng2 = self._make_engine(p, now_ts=now + 60)
            added2 = eng2.backfill_ykt_today(lessons)
            self.assertEqual(added2, 0)
            rep = eng2.report_payload()
            self.assertEqual(rep['totalSigned'], 1)

    def test_mark_resolved_persists_signed_event(self):
        now = 1_800_000_000.0
        with tempfile.TemporaryDirectory() as td:
            eng = self._make_engine(Path(td), now_ts=now)
            eng._record('cx', 'need_action', '大学物理 · 位置签到', '需要验证码',
                        trigger='IM实时', notify=False, ref_id='A_CAP')
            n = eng.mark_resolved('cx', 'A_CAP', detail='手动签到成功')
            self.assertEqual(n, 1)
            rep = eng.report_payload()
            self.assertEqual(rep['totalSigned'], 1)
            self.assertEqual(rep['totalFailed'], 0)


if __name__ == '__main__':
    unittest.main()
