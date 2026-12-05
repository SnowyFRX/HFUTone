"""纯标准库离线测试 src/jwschedule.py：课表窗口、智能调频、考课提醒与跨平台课名匹配。"""
from __future__ import annotations

import datetime
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

import jwschedule  # noqa: E402


class JwScheduleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.monday = datetime.date(2026, 9, 7)  # 设这天为第 1 周周一
        self.jw_data = {
            'week1Monday': '2026-09-07',
            'layout': [
                {'index': 1, 'name': '第1节', 'startTime': '08:00', 'endTime': '08:50'},
                {'index': 2, 'name': '第2节', 'startTime': '09:00', 'endTime': '09:50'},
                {'index': 5, 'name': '第5节', 'startTime': '14:00', 'endTime': '14:50'},
                {'index': 6, 'name': '第6节', 'startTime': '15:00', 'endTime': '15:50'},
            ],
            'courses': [
                {
                    'name': '模拟电子技术(1)',
                    'room': '翡翠科教楼A302',
                    'teachers': '张老师',
                    'weekday': 1,
                    'startUnit': 1,
                    'endUnit': 2,
                    'startTime': '08:00',
                    'endTime': '09:50',
                    'weeks': [1, 2, 3],
                },
                {
                    'name': '信号与系统（实验）',
                    'room': '西教201',
                    'teachers': '李老师',
                    'weekday': 1,
                    'startUnit': 5,
                    'endUnit': 6,
                    'startTime': '14:00',
                    'endTime': '15:50',
                    'weeks': [1],
                },
                {
                    'name': '大学物理',
                    'room': '东教101',
                    'teachers': '王老师',
                    'weekday': 2,
                    'startUnit': 1,
                    'endUnit': 2,
                    'startTime': '08:00',
                    'endTime': '09:50',
                    'weeks': [2],
                },
            ],
            'exams': [
                {'name': '高数期中', 'dateTime': '2026-09-07 09:00', 'place': '西二102', 'seatNo': '18'},
                {'name': '大物考试', 'dateTime': '2026-09-08 14:00', 'place': '东教203', 'seatNo': '05'},
                {'name': '线代考试', 'dateTime': '2026-09-10 09:00', 'place': '西二101', 'seatNo': '11'},
            ],
        }

    def test_course_name_normalization_and_match(self):
        self.assertEqual(jwschedule.normalize_course_name('模拟电子技术(1)'), '模拟电子技术')
        self.assertEqual(jwschedule.normalize_course_name(' 信号与系统（实验） '), '信号与系统')
        self.assertTrue(jwschedule.course_names_match('模拟电子技术', '模拟电子技术（2026秋）'))
        self.assertTrue(jwschedule.course_names_match('信号与系统', '信号与系统-李老师'))
        self.assertFalse(jwschedule.course_names_match('高数', '大物'))

    def test_schedule_context_windows(self):
        # 07:50 课前 10 分钟 -> 处于上课高频窗口
        ctx_pre = jwschedule.schedule_context(self.jw_data, datetime.datetime(2026, 9, 7, 7, 50))
        self.assertTrue(ctx_pre['hasSchedule'])
        self.assertTrue(ctx_pre['inWindow'])
        self.assertEqual(ctx_pre['mode'], 'active')
        self.assertEqual(ctx_pre['activeNames'], ['模拟电子技术(1)'])

        # 11:30 课间空闲 -> 省电模式，且计算下一节窗口唤醒时间（13:45 = 135 分钟后）
        ctx_idle = jwschedule.schedule_context(self.jw_data, datetime.datetime(2026, 9, 7, 11, 30))
        self.assertFalse(ctx_idle['inWindow'])
        self.assertEqual(ctx_idle['mode'], 'idle')
        self.assertEqual(ctx_idle['next']['name'], '信号与系统（实验）')
        self.assertAlmostEqual(ctx_idle['nextWindowSec'], 135 * 60.0)
        self.assertIn('下节 14:00', ctx_idle['label'])

        # 周三（weekday=3）当天无课
        ctx_free = jwschedule.schedule_context(self.jw_data, datetime.datetime(2026, 9, 9, 10, 0))
        self.assertFalse(ctx_free['inWindow'])
        self.assertEqual(ctx_free['todayCount'], 0)
        self.assertIn('今日无课', ctx_free['label'])

        # 未同步课表 -> unknown
        ctx_empty = jwschedule.schedule_context({}, datetime.datetime(2026, 9, 7, 8, 30))
        self.assertFalse(ctx_empty['hasSchedule'])
        self.assertEqual(ctx_empty['mode'], 'unknown')

    def test_due_class_and_exam_reminders(self):
        # 07:52 距离 08:00 还有 8 分钟 -> 触发课前提醒；早于 07:00 时 exam 返回空
        r_early = jwschedule.due_exam_reminders(self.jw_data, datetime.datetime(2026, 9, 7, 6, 50))
        self.assertEqual(r_early, [])

        cls_due = jwschedule.due_class_reminders(self.jw_data, datetime.datetime(2026, 9, 7, 7, 52), lead_min=10)
        self.assertEqual(len(cls_due), 1)
        self.assertEqual(cls_due[0]['minutesUntil'], 8)
        self.assertEqual(cls_due[0]['room'], '翡翠科教楼A302')

        # 距离 08:00 还有 15 分钟（>10）不触发
        cls_far = jwschedule.due_class_reminders(self.jw_data, datetime.datetime(2026, 9, 7, 7, 45), lead_min=10)
        self.assertEqual(cls_far, [])

        # 07:30 检查考试：今天（高数期中）与明天（大物考试）进入提醒，3 天后（线代）不进入
        ex_due = jwschedule.due_exam_reminders(self.jw_data, datetime.datetime(2026, 9, 7, 7, 30), days_ahead=1, start_hour=7)
        self.assertEqual([e['name'] for e in ex_due], ['高数期中', '大物考试'])

    def test_non_hfut_empty_schedule_safe(self):
        # 外校 / 未登录教务时缓存为空：所有函数必须安全降级为空状态，不能抛错或误触发
        for empty in (None, {}, {'courses': [], 'exams': []}):
            ctx = jwschedule.schedule_context(empty, datetime.datetime(2026, 9, 7, 8, 10))
            self.assertFalse(ctx['hasSchedule'])
            self.assertFalse(ctx['inWindow'])
            self.assertEqual(ctx['mode'], 'unknown')
            self.assertEqual(ctx['activeNames'], [])
            self.assertEqual(ctx['label'], '')
            self.assertEqual(
                jwschedule.due_class_reminders(empty, datetime.datetime(2026, 9, 7, 7, 52)),
                [],
            )
            self.assertEqual(
                jwschedule.due_exam_reminders(empty, datetime.datetime(2026, 9, 7, 8, 0)),
                [],
            )


if __name__ == '__main__':
    unittest.main()
