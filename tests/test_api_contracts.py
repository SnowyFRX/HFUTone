"""tests/test_api_contracts.py —— 外部上游接口结构契约快照测试（接口变更预警）。

为关键外部系统的上游响应样本与解析器输出建立结构契约（字段路径 + 类型校验）：
  1. HFUT eams5 教务（timeTableLayout / datum 课表 / 培养方案）与 UniApp 兜底接口 + 教务处通知 HTML；
  2. AHU 安徽大学教务（lessons 课表 / 考试 / 学籍）与校园卡（queryCard / turnover / payInfo / payCode）；
  3. 雨课堂（fixtures/*.json 回放夹具 + WS hello timeline / unlockedproblem 题目契约）；
  4. 学习通（课程列表 / 活动列表 / 随堂练习内嵌 JS JSON / 结构化错误码契约）。

当上游接口字段改名、缺失或类型变化时，契约引擎会给出精确的字段路径差异提示。
"""
from __future__ import annotations

import atexit
import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

_BOOT_CFG = Path(tempfile.mkdtemp(prefix='hfutone-contracts-'))
atexit.register(shutil.rmtree, _BOOT_CFG, True)
os.environ['YKT_CONFIG_DIR'] = str(_BOOT_CFG)
os.environ['HFUTLIVE_HOME'] = str(_BOOT_CFG)

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / 'fixtures'
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'web'))

import cxinteract_parsers as cxi_p                     # noqa: E402
import jw_parsers                                      # noqa: E402
import jwnews                                          # noqa: E402
import ycard                                           # noqa: E402
import ykt_timeline                                    # noqa: E402


# ------------------------------------------------------------------ 契约校验引擎

class OptionalKey:
    """标记契约中的可选字段（存在时仍严格校验类型）。"""

    def __init__(self, spec: Any):
        self.spec = spec


class ListOf:
    """标记非空/允许为空的数组元素契约。"""

    def __init__(self, item_spec: Any, min_len: int = 1):
        self.item_spec = item_spec
        self.min_len = min_len


def validate_contract(data: Any, spec: Any, path: str = '$') -> list[str]:
    """递归比对数据与契约规格，返回人类可读的字段路径差异列表。"""
    diffs: list[str] = []
    if isinstance(spec, type):
        if spec is int and isinstance(data, bool):
            diffs.append(f'{path}: 期望 int，实际 bool ({data!r})')
        elif not isinstance(data, spec):
            diffs.append(f'{path}: 期望 {spec.__name__}，实际 {type(data).__name__}')
        return diffs
    if isinstance(spec, tuple):
        if isinstance(data, bool) and bool not in spec:
            diffs.append(f'{path}: 期望 {"/".join(t.__name__ for t in spec)}，实际 bool')
        elif not isinstance(data, spec):
            names = '/'.join(t.__name__ for t in spec)
            diffs.append(f'{path}: 期望 {names}，实际 {type(data).__name__}')
        return diffs
    if isinstance(spec, ListOf):
        if not isinstance(data, list):
            diffs.append(f'{path}: 期望 list，实际 {type(data).__name__}')
            return diffs
        if len(data) < spec.min_len:
            diffs.append(f'{path}: 数组长度不足（期望 >= {spec.min_len}，实际 {len(data)}）')
            return diffs
        for idx, item in enumerate(data):
            diffs.extend(validate_contract(item, spec.item_spec, f'{path}[{idx}]'))
        return diffs
    if isinstance(spec, dict):
        if not isinstance(data, dict):
            diffs.append(f'{path}: 期望 dict，实际 {type(data).__name__}')
            return diffs
        for k, sub_spec in spec.items():
            sub_path = f'{path}.{k}'
            if isinstance(sub_spec, OptionalKey):
                if k in data and data[k] is not None:
                    diffs.extend(validate_contract(data[k], sub_spec.spec, sub_path))
            else:
                if k not in data:
                    diffs.append(f'{sub_path}: 缺失必填字段')
                else:
                    diffs.extend(validate_contract(data[k], sub_spec, sub_path))
        return diffs
    return diffs


# ------------------------------------------------------------------ 统一输出契约

UNIFIED_COURSE_SCHEMA = {
    'lessonId': str,
    'name': str,
    'code': str,
    'teachers': str,
    'room': str,
    'weekday': int,
    'startUnit': int,
    'endUnit': int,
    'startTime': str,
    'endTime': str,
    'weeks': ListOf(int, min_len=1),
    'weekText': str,
}


class TestContractEngine(unittest.TestCase):
    def test_detects_missing_field_and_type_drift(self):
        schema = {
            'data': {
                'lessons': ListOf({'id': int, 'name': str, 'opt': OptionalKey(int)}),
            },
        }
        good = {'data': {'lessons': [{'id': 1, 'name': '高数'}]}}
        self.assertEqual(validate_contract(good, schema), [])

        drifted = {'data': {'lessons': [{'id': '1'}]}}
        diffs = validate_contract(drifted, schema)
        self.assertTrue(any('$.data.lessons[0].id' in d and '期望 int' in d for d in diffs), diffs)
        self.assertTrue(any('$.data.lessons[0].name' in d and '缺失必填字段' in d for d in diffs), diffs)


class TestHfutContracts(unittest.TestCase):
    def test_eams5_datum_and_layout_contract(self):
        layout_sample = {
            'result': {
                'courseUnitList': [
                    {'indexNo': 1, 'nameZh': '第1节', 'startTime': 800, 'endTime': 850},
                    {'indexNo': 2, 'nameZh': '第2节', 'startTime': 900, 'endTime': 950},
                    {'indexNo': 3, 'nameZh': '第3节', 'startTime': 1010, 'endTime': 1100},
                    {'indexNo': 4, 'nameZh': '第4节', 'startTime': 1110, 'endTime': 1200},
                ],
                'nameZh': '翡翠湖校区课表布局',
            },
        }
        layout_schema = {
            'result': {
                'nameZh': str,
                'courseUnitList': ListOf({
                    'indexNo': int,
                    'startTime': (int, str),
                    'endTime': (int, str),
                }),
            },
        }
        self.assertEqual(validate_contract(layout_sample, layout_schema), [])
        parsed_layout = jw_parsers.parse_layout_json(layout_sample)
        self.assertEqual(len(parsed_layout), 4)
        self.assertEqual(jw_parsers.parse_layout_name(layout_sample), '翡翠湖校区作息')

        # eams5 datum：实测 startUnit 常恒为 1，必须以真实 startTime/endTime 定位节次
        datum_sample = {
            'result': {
                'lessonList': [
                    {
                        'id': 501234,
                        'courseName': '高等数学',
                        'courseCode': 'MATH101',
                        'credits': 5.0,
                        'teacherAssignmentList': [{'person': {'nameZh': '张老师'}}],
                    },
                ],
                'scheduleList': [
                    {
                        'lessonId': 501234,
                        'weekday': 2,
                        'startUnit': 1,       # 故意设为 1 验证以 startTime/endTime 为准
                        'startTime': 1010,
                        'endTime': 1200,
                        'weekIndex': 3,
                        'room': {'nameZh': '科教楼B座301'},
                    },
                ],
            },
        }
        datum_schema = {
            'result': {
                'lessonList': ListOf({'id': (int, str), 'courseName': str}),
                'scheduleList': ListOf({
                    'lessonId': (int, str),
                    'weekday': int,
                    'startTime': (int, str),
                    'endTime': (int, str),
                    'weekIndex': int,
                }),
            },
        }
        self.assertEqual(validate_contract(datum_sample, datum_schema), [])
        courses = jw_parsers.parse_datum_json(datum_sample)
        self.assertEqual(validate_contract(courses, ListOf(UNIFIED_COURSE_SCHEMA)), [])
        self.assertEqual(courses[0]['startUnit'], 3)
        self.assertEqual(courses[0]['endUnit'], 4)

    def test_uniapp_courses_exams_profile_contract(self):
        uni_courses = {
            'data': [
                {
                    'id': 9001,
                    'code': 'CS201',
                    'course': {'nameZh': '数据结构', 'credits': 4},
                    'teacherAssignmentList': ['李老师'],
                    'schedules': [
                        {
                            'date': '2026-09-14',
                            'weekIndex': 2,
                            'weekday': 1,
                            'startTime': '08:00',
                            'endTime': '09:50',
                            'room': {'nameZh': '西二302'},
                        },
                    ],
                },
            ],
        }
        uni_schema = {
            'data': ListOf({
                'id': (int, str),
                'course': {'nameZh': str},
                'schedules': ListOf({
                    'date': str,
                    'weekIndex': int,
                    'startTime': (str, int),
                    'endTime': (str, int),
                }),
            }),
        }
        self.assertEqual(validate_contract(uni_courses, uni_schema), [])
        courses, week1 = jw_parsers.parse_uniapp_courses(uni_courses)
        self.assertEqual(validate_contract(courses, ListOf(UNIFIED_COURSE_SCHEMA)), [])
        self.assertEqual(week1, '2026-09-07')

        uni_exams = {
            'data': [
                {
                    'courseNameZh': '数据结构',
                    'examDate': '2026-12-30',
                    'startTime': '09:00',
                    'endTime': '11:00',
                    'place': '西二302',
                    'examType': {'nameZh': '期末考试'},
                },
            ],
        }
        exams = jw_parsers.parse_uniapp_exams(uni_exams, today=datetime.date(2026, 12, 29))
        self.assertEqual(validate_contract(exams, ListOf({
            'name': str, 'dateTime': str, 'place': str, 'type': str,
        })), [])

        uni_profile = {
            'data': [
                {
                    'code': '2024210001',
                    'personInfo': {'nameZh': '测试同学', 'studyYears': 4},
                },
            ],
        }
        prof = jw_parsers.parse_uniapp_profile(uni_profile)
        self.assertEqual(prof['studentNo'], '2024210001')
        self.assertEqual(prof['name'], '测试同学')

    def test_jwc_news_html_contract(self):
        sample_html = (
            '<div class="list">'
            '<a href="/info/1001/9999.htm" class="l3-news--item">'
            '<div class="l3-news--month">2026-12</div>'
            '<div class="l3-news--day">28</div>'
            '<div class="l3-news--title">关于期末考试安排的通知</div>'
            '</a></div>'
        )
        res = jwnews.parse_news_html(sample_html, 'https://jwc.hfut.edu.cn/tzgg.htm')
        self.assertEqual(validate_contract(res, {
            'news': ListOf({'title': str, 'date': str, 'link': str, 'vpnLink': str}),
        }), [])
        self.assertEqual(res['news'][0]['date'], '2026-12-28')


class TestAhuAndYcardContracts(unittest.TestCase):
    def test_ahu_lessons_contract(self):
        ahu_sample = {
            'lessons': [
                {
                    'id': 7788,
                    'course': {'nameZh': '线性代数', 'code': 'AHU102'},
                    'teacherAssignmentString': '王老师',
                    'scheduleText': {
                        'dateTimePlacePersonText': {
                            'textZh': '1~16周 星期三 1~2节 磬苑校区 博学北楼A201 王老师',
                        },
                    },
                },
            ],
        }
        ahu_schema = {
            'lessons': ListOf({
                'id': (int, str),
                'course': {'nameZh': str},
                'scheduleText': {'dateTimePlacePersonText': {'textZh': str}},
            }),
        }
        self.assertEqual(validate_contract(ahu_sample, ahu_schema), [])
        courses = jw_parsers.parse_ahu_lessons(ahu_sample, layout=jw_parsers.DEFAULT_LAYOUT)
        self.assertEqual(validate_contract(courses, ListOf(UNIFIED_COURSE_SCHEMA)), [])
        self.assertEqual(courses[0]['weekday'], 3)
        self.assertEqual(courses[0]['startUnit'], 1)
        self.assertEqual(courses[0]['endUnit'], 2)

    def test_ycard_contracts(self):
        card_payload = {
            'data': {
                'card': [
                    {
                        'name': '示例学生',
                        'sno': 'E22400001',
                        'account': '1008899',
                        'cardtype': '本科生卡',
                        'department_name': '计算机学院',
                        'lostflag': '0',
                        'freezeflag': '0',
                        'expdate': '2028-07-01',
                        'accinfo': [{'name': '校园卡主账户', 'type': 'CARD', 'balance': 12345}],
                    },
                ],
            },
        }
        card_out = ycard.parse_card_info(card_payload)
        self.assertEqual(validate_contract(card_out, {
            'ok': bool, 'balance': int, 'balanceText': str, 'cardNo': str,
            'status': str, 'accounts': ListOf({'name': str, 'type': str, 'balance': int}),
        }), [])
        self.assertEqual(card_out['balanceText'], '123.45')

        turnover_payload = {
            'data': {
                'total': 1,
                'pages': 1,
                'records': [
                    {
                        'orderId': 'ORD-1',
                        'tranamt': 1550,
                        'typeFrom': '0',
                        'cardBalance': 10795,
                        'turnoverType': '消费',
                        'consumeTypeName': '餐饮',
                        'resume': '一食堂二楼',
                        'locationName': 'POS-08',
                        'effectdateStr': '2026-12-28 12:05:00',
                        'isRefund': '0',
                    },
                ],
            },
        }
        turn_out = ycard.parse_turnover(turnover_payload)
        self.assertEqual(validate_contract(turn_out, {
            'ok': bool,
            'records': ListOf({'id': str, 'amount': int, 'amountText': str, 'balance': int, 'time': str}),
        }), [])

        payinfo_payload = {
            'data': [
                {
                    'id': 'acc-1',
                    'code': 'CARD',
                    'name': '校园卡',
                    'account': '1008899',
                    'payacc': '###',
                    'paytype': '1',
                    'status': '1',
                    'db_balance': 10000,
                    'unsettle_amount': 500,
                },
            ],
        }
        payinfo_out = ycard.parse_pay_info(payinfo_payload)
        self.assertEqual(validate_contract(payinfo_out, {
            'ok': bool,
            'accounts': ListOf({'id': str, 'code': str, 'usable': bool, 'balance': int}),
        }), [])
        self.assertEqual(payinfo_out['accounts'][0]['balance'], 10500)

        paycode_payload = {
            'success': True,
            'code': 0,
            'data': {'barcode': ['280011223344556677', '280011223344556678'], 'expires': 60},
        }
        paycode_out = ycard.parse_pay_code(paycode_payload)
        self.assertEqual(validate_contract(paycode_out, {
            'ok': bool, 'codes': ListOf(str, min_len=2), 'expires': int,
        }), [])


class TestYktContracts(unittest.TestCase):
    def test_fixtures_json_contracts(self):
        on_one = json.loads((FIXTURES / 'on-lesson-one.json').read_text('utf-8'))
        self.assertEqual(validate_contract(on_one, {
            'code': int,
            'data': {
                'onLessonClassrooms': ListOf({
                    'lessonId': (int, str),
                    'courseName': str,
                    'classroomName': str,
                }),
            },
        }), [])

        ck = json.loads((FIXTURES / 'checkin.json').read_text('utf-8'))
        self.assertEqual(validate_contract(ck, {
            'code': int,
            'data': {'lessonToken': str},
        }), [])

        pres = json.loads((FIXTURES / 'presentation.json').read_text('utf-8'))
        self.assertEqual(validate_contract(pres, {
            'code': int,
            'data': {'title': str, 'slides': ListOf({'cover': str, 'title': str})},
        }), [])

    def test_ws_timeline_contract(self):
        timeline_sample = [
            {'type': 'slide', 'si': 5},
            {'type': 'problem', 'prob': 'prob-3001', 'problemType': 2, 'dt': 1796883795000, 'si': 5, 'limit': 60},
            {'op': 'extendtime', 'prob': '3001', 'extend': 30, 'limit': 90},
            {'op': 'unlockproblem', 'problemId': '3002', 'type': 4, 'dt': 1796883850, 'si': 6, 'limit': -1},
            {'op': 'problemfinished', 'prob': '3001'},
        ]
        qs = ykt_timeline.parse_timeline(timeline_sample)
        self.assertEqual(validate_contract(qs, ListOf({
            'problemId': str,
            'problemType': int,
            'typeName': str,
            'dt': int,
            'index': int,
            'closed': bool,
            'answered': bool,
            'unlimited': bool,
            'extendSec': int,
            'limitSec': int,
        }, min_len=2)), [])
        self.assertTrue(qs[0]['closed'])
        self.assertEqual(qs[0]['extendSec'], 30)
        self.assertTrue(qs[1]['unlimited'])


class TestChaoxingContracts(unittest.TestCase):
    def test_quiz_html_js_and_error_code_contract(self):
        quiz_html = (
            '<html><body><script>'
            'var questionList = JSON.parse("[{\\"id\\":101,\\"type\\":0,\\"content\\":\\"<p>1+1=?</p>\\",'
            '\\"optionList\\":[{\\"name\\":\\"A\\",\\"content\\":\\"2\\"}]}]");'
            '</script></body></html>'
        )
        qs = cxi_p.extract_js_json(quiz_html, ('questionList',))
        self.assertEqual(validate_contract(qs, ListOf({
            'id': int,
            'type': int,
            'content': str,
            'optionList': ListOf({'name': str, 'content': str}),
        })), [])

        # 错误码契约：每类上游文案必须落到稳定机器码
        cases = [
            ('活动已结束，请勿重复提交', cxi_p.ERR_ENDED),
            ('网络超时，连接已关闭', cxi_p.ERR_NETWORK),
            ('操作过于频繁，请勿重复操作', cxi_p.ERR_UPSTREAM),
            ('您已提交过答案', cxi_p.ERR_MAYBE_SUBMITTED),
            ('活动尚未开始，未开始答题', cxi_p.ERR_NOT_STARTED),
        ]
        for msg, expected_code in cases:
            out = cxi_p._fail(msg)
            self.assertEqual(validate_contract(out, {'ok': bool, 'msg': str, 'code': str}), [])
            self.assertEqual(out['code'], expected_code, f'{msg} -> {out["code"]}')


class TestAiProgressContracts(unittest.TestCase):
    def test_ai_prepare_status_and_cache_progress(self):
        import types
        from collections import deque
        import threading
        import aicache
        from autosign_ai import _AutoSignAiMixin
        from routes import ai as ai_routes

        class DummyEngine(_AutoSignAiMixin):
            def __init__(self):
                self.lock = threading.Lock()
                self._q_preparing_pid = 'P_CUR'
                self._q_prepare_q = deque([('P_Q1', {}), ('P_CUR', {}), ('P_DONE', {})])

        eng = DummyEngine()
        st = eng.ai_prepare_status(['P_CUR', 'P_Q1', 'P_NONE'])
        self.assertEqual(st, {'P_CUR': 'preparing', 'P_Q1': 'queued'})
        self.assertEqual(eng.ai_prepare_status(), {'P_CUR': 'preparing', 'P_Q1': 'queued', 'P_DONE': 'queued'})

        # /api/ai/cache 返回 progress，且已命中缓存的题目不重复出现在 progress 中
        body_hash = aicache.body_hash('题干', ['A'])
        aicache.put('P_DONE', suggested='A', explanation='ok', model='m', h=body_hash)
        sent = {}

        class FakeHandler:
            def _body(self):
                return {'items': [
                    {'problemId': 'P_CUR', 'body': 't1', 'options': []},
                    {'problemId': 'P_Q1', 'body': 't2', 'options': []},
                    {'problemId': 'P_DONE', 'body': '题干', 'options': ['A']},
                ]}

            def _json(self, obj):
                sent.update(obj)

        sv = types.SimpleNamespace(AUTOSIGN=eng)
        ai_routes.handle_post(FakeHandler(), '/api/ai/cache', sv=sv)
        self.assertTrue(sent.get('ok'))
        self.assertIn('P_DONE', sent.get('answers', {}))
        self.assertEqual(sent.get('progress'), {'P_CUR': 'preparing', 'P_Q1': 'queued'})

    def test_prepare_loop_dequeues_under_lock_and_reports_preparing(self):
        """_prepare_loop 出队与登记 preparing 在同一把锁内，ai_prepare_status 能看到正在处理的题。"""
        import threading
        from collections import deque
        from autosign_ai import _AutoSignAiMixin

        class DummyEngine(_AutoSignAiMixin):
            def __init__(self):
                self.lock = threading.Lock()
                self._stop = threading.Event()
                self.entered = threading.Event()
                self.release = threading.Event()
                self._q_prepare_q = deque([('P1', {'body': 'q'})])
                self._q_prepare_set = {'P1'}
                self._q_preparing_pid = ''
                self._prepare_fail = {}

            def _clock(self):
                return 0.0

            def _prepare_one(self, pid, prob):
                self.entered.set()
                self.release.wait(5.0)
                return True

        eng = DummyEngine()
        t = threading.Thread(target=eng._prepare_loop, daemon=True)
        t.start()
        try:
            self.assertTrue(eng.entered.wait(3.0))
            self.assertEqual(eng.ai_prepare_status(['P1']), {'P1': 'preparing'})
            self.assertEqual(eng.ai_prepare_status(), {'P1': 'preparing'})
            self.assertEqual(list(eng._q_prepare_q), [])
        finally:
            eng.release.set()
            eng._stop.set()
            t.join(3.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(eng.ai_prepare_status(), {})


if __name__ == '__main__':
    unittest.main()
