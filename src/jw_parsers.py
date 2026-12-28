"""jw_parsers.py —— 双校教务课表、作息、考试、成绩与培养方案纯解析模块。"""
from __future__ import annotations

import base64
import datetime
import os
import re
from html.parser import HTMLParser

UNIAPP_RSA_PUB_B64 = (
    'MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCFY5N+9UX+0BF+xz1svFguI4CIDvmQTfINkOZ1HOO3lt'
    'BNHGQTUirUPQTyEph/+q/l8b16YYw3I2fyTH6y15s3tHf5jMei+R/20jFRGo5udwVJUwq/RozKQIRzCtPY'
    'kXG4YWBnHKhXalZ5K2fhd5i/QtB016nVugH/7eiBDWbKVwIDAQAB'
)

DEFAULT_LAYOUT = [
    {'index': 1, 'name': '第1节', 'startTime': '08:00', 'endTime': '08:45'},
    {'index': 2, 'name': '第2节', 'startTime': '08:55', 'endTime': '09:40'},
    {'index': 3, 'name': '第3节', 'startTime': '10:00', 'endTime': '10:45'},
    {'index': 4, 'name': '第4节', 'startTime': '10:55', 'endTime': '11:40'},
    {'index': 5, 'name': '第5节', 'startTime': '14:00', 'endTime': '14:45'},
    {'index': 6, 'name': '第6节', 'startTime': '14:55', 'endTime': '15:40'},
    {'index': 7, 'name': '第7节', 'startTime': '15:50', 'endTime': '16:35'},
    {'index': 8, 'name': '第8节', 'startTime': '16:45', 'endTime': '17:30'},
    {'index': 9, 'name': '第9节', 'startTime': '19:20', 'endTime': '20:05'},
    {'index': 10, 'name': '第10节', 'startTime': '20:15', 'endTime': '21:00'},
    {'index': 11, 'name': '第11节', 'startTime': '21:10', 'endTime': '21:55'},
]

_LEGACY_DEFAULT_SIG = (
    ('08:00', '08:50'),
    ('10:10', '11:00'),
    ('16:10', '17:00'),
)


def parse_semester(semester_id: int) -> str:
    """将 HFUT 教务 semesterId 转为可读学期名（如 234 -> 2023~2024年第1学期）。"""
    sid = int(semester_id)
    codes = (sid - 4) // 10
    term = 2 if (codes % 4 == 1) else 1
    year = 2017 + (codes - 3) // 4 + 1
    return f'{year}~{year + 1}年第{term}学期'


def semester_id_for(start_year: int, term: int) -> int:
    """由学年起始年份与学期（1/2）反算 semesterId。"""
    y = int(start_year)
    t = 2 if int(term) == 2 else 1
    base_codes = (y - 2018) * 4 + 3
    codes = base_codes + (2 if t == 2 else 0)
    return codes * 10 + 4


def guess_current_semester_id(now: datetime.date | None = None) -> int:
    """按当前日期推算默认学期代号（8 月起为新学年第一学期，2-7 月为第二学期）。"""
    d = now or datetime.date.today()
    if d.month >= 8:
        return semester_id_for(d.year, 1)
    if d.month >= 2:
        return semester_id_for(d.year - 1, 2)
    return semester_id_for(d.year - 1, 1)


def recent_semesters(center_id: int | None = None) -> list[dict]:
    """生成可供前端下拉选择的近期学期列表（前后共 6 个学期）。"""
    cur = int(center_id or guess_current_semester_id())
    ids = [cur - 60, cur - 40, cur - 20, cur, cur + 20]
    return [{'id': sid, 'name': parse_semester(sid)} for sid in ids if sid >= 114]


def _fmt_hhmm(val) -> str:
    """把 eams5 的时间表示（800 / '08:00' / 1400）规范为 'HH:MM'。"""
    if val is None:
        return ''
    s = str(val).strip()
    if ':' in s:
        parts = s.split(':')
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            return f'{int(parts[0]):02d}:{int(parts[1]):02d}'
        return s
    if s.isdigit():
        n = int(s)
        return f'{n // 100:02d}:{n % 100:02d}'
    return s


def _compress_weeks(weeks: list[int]) -> str:
    """把周次数组 [1,2,3,4,6,8] 压缩成 '1-4, 6, 8周'。"""
    ws = sorted({int(w) for w in weeks if isinstance(w, int) or str(w).isdigit()})
    if not ws:
        return ''
    parts = []
    start = prev = ws[0]
    for w in ws[1:]:
        if w == prev + 1:
            prev = w
        else:
            parts.append(f'{start}-{prev}' if start != prev else f'{start}')
            start = prev = w
    parts.append(f'{start}-{prev}' if start != prev else f'{start}')
    return ', '.join(parts) + '周'


def parse_layout_json(data: dict) -> list[dict]:
    """解析 ws/schedule-table/timetable-layout 返回的作息时段列表。"""
    if not isinstance(data, dict):
        return [dict(u) for u in DEFAULT_LAYOUT]
    res = data.get('result') if isinstance(data.get('result'), dict) else data
    raw = res.get('courseUnitList') if isinstance(res, dict) else None
    if not isinstance(raw, list) or not raw:
        return [dict(u) for u in DEFAULT_LAYOUT]
    out = []
    for idx, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            continue
        no = int(item.get('indexNo') or item.get('index') or idx)
        name = str(item.get('nameZh') or item.get('name') or f'第{no}节').strip()
        st = _fmt_hhmm(item.get('startTimeText') or item.get('startTime'))
        et = _fmt_hhmm(item.get('endTimeText') or item.get('endTime'))
        out.append({'index': no, 'name': name, 'startTime': st, 'endTime': et})
    return out or [dict(u) for u in DEFAULT_LAYOUT]


def parse_layout_name(data: dict) -> str:
    """提取 ws/schedule-table/timetable-layout 返回的校区作息名称（如「屯溪路校区作息」）。"""
    if not isinstance(data, dict):
        return ''
    res = data.get('result') if isinstance(data.get('result'), dict) else data
    raw = str((res.get('nameZh') or res.get('name') or '') if isinstance(res, dict) else '').strip()
    if not raw:
        return ''
    return raw.replace('课表布局', '作息')


def _min_to_hhmm(m: int) -> str:
    m = max(0, min(23 * 60 + 59, int(m)))
    return f'{m // 60:02d}:{m % 60:02d}'


def _is_legacy_default_layout(layout: list[dict]) -> bool:
    if not isinstance(layout, list) or len(layout) < 7:
        return False
    sig = (
        (str(layout[0].get('startTime') or ''), str(layout[0].get('endTime') or '')),
        (str(layout[2].get('startTime') or ''), str(layout[2].get('endTime') or '')),
        (str(layout[6].get('startTime') or ''), str(layout[6].get('endTime') or '')),
    )
    return sig == _LEGACY_DEFAULT_SIG


def infer_layout_from_courses(courses: list[dict], base_layout: list[dict] | None = None) -> list[dict]:
    """未拉到官方 timetable-layout 时，用已同步课表的真实上下课时间校准对应节次。"""
    slots: dict[int, dict] = {
        int(u['index']): dict(u) for u in (base_layout or DEFAULT_LAYOUT)
        if isinstance(u, dict) and u.get('index')
    }
    for c in courses or []:
        if not isinstance(c, dict):
            continue
        sm = _hhmm_to_minutes(str(c.get('startTime') or ''))
        em = _hhmm_to_minutes(str(c.get('endTime') or ''))
        if sm < 0 or em <= sm:
            continue
        su = int(c.get('startUnit') or 0)
        eu = int(c.get('endUnit') or 0)
        if su <= 0 or eu < su:
            su, eu = _infer_units_from_time(str(c.get('startTime') or ''), str(c.get('endTime') or ''))
        span = eu - su + 1
        if span == 1 and su in slots:
            slots[su]['startTime'] = _min_to_hhmm(sm)
            slots[su]['endTime'] = _min_to_hhmm(em)
        elif span == 2 and su in slots and eu in slots:
            # 两节连排（合工大标准 100 分钟 = 45 + 10 课间 + 45；若总时长不足 90 分钟则均分）
            total = em - sm
            unit_len = 45 if total >= 90 else max(30, total // 2)
            slots[su]['startTime'] = _min_to_hhmm(sm)
            slots[su]['endTime'] = _min_to_hhmm(sm + unit_len)
            slots[eu]['startTime'] = _min_to_hhmm(em - unit_len)
            slots[eu]['endTime'] = _min_to_hhmm(em)
    return [slots[k] for k in sorted(slots)]


def _extract_layout_id_from_obj(obj: dict) -> int:
    """从 get-data / datum 响应里提取 timeTableLayoutId。"""
    if not isinstance(obj, dict):
        return 0
    for cand in (obj, obj.get('result')):
        if not isinstance(cand, dict):
            continue
        v = cand.get('timeTableLayoutId') or cand.get('timetableLayoutId')
        if v is not None and str(v).isdigit() and int(v) > 0:
            return int(v)
        vms = cand.get('studentTableVms')
        if isinstance(vms, list):
            for vm in vms:
                if isinstance(vm, dict):
                    vv = vm.get('timeTableLayoutId') or vm.get('timetableLayoutId')
                    if vv is not None and str(vv).isdigit() and int(vv) > 0:
                        return int(vv)
    return 0


def _hhmm_to_minutes(hhmm: str) -> int:
    s = _fmt_hhmm(hhmm)
    if ':' in s:
        p = s.split(':')
        if len(p) == 2 and p[0].isdigit() and p[1].isdigit():
            return int(p[0]) * 60 + int(p[1])
    return -1


# 标准节次起始分钟（兼容屯溪路/翡翠湖/宣城校区作息）
_STD_UNIT_STARTS = [
    (1, 8 * 60),        # 08:00 / 08:10
    (2, 8 * 60 + 55),   # 08:55 / 09:05
    (3, 10 * 60),       # 10:00 / 10:10 / 10:20
    (4, 10 * 60 + 55),  # 10:55 / 11:05 / 11:15
    (5, 14 * 60),       # 14:00 / 14:30
    (6, 14 * 60 + 55),  # 14:55 / 15:25
    (7, 15 * 60 + 50),  # 15:50 / 16:00 / 16:30
    (8, 16 * 60 + 45),  # 16:45 / 16:55 / 17:25
    (9, 19 * 60 + 20),  # 19:00 / 19:20
    (10, 20 * 60 + 15), # 19:55 / 20:15
    (11, 21 * 60 + 10), # 20:50 / 21:10
]


def _infer_units_from_time(start_hhmm: str, end_hhmm: str) -> tuple[int, int]:
    """当 eams5 datum 未给出 startUnit/endUnit 时，由 startTime/endTime 精准映射节次。"""
    sm = _hhmm_to_minutes(start_hhmm)
    if sm < 0:
        return 1, 2
    # 找最接近的起始节次
    su = min(_STD_UNIT_STARTS, key=lambda x: abs(x[1] - sm))[0]
    em = _hhmm_to_minutes(end_hhmm)
    if em <= sm:
        return su, min(11, su + 1)
    span_min = em - sm
    # 约 50 分钟 1 节，100-110 分钟 2 节，150-170 分钟 3 节
    units = max(1, min(4, round(span_min / 55.0)))
    return su, min(11, su + units - 1)


def extract_week1_monday(data: dict) -> str:
    """从 datum.result.scheduleList 的 (date, weekIndex) 反推第 1 周周一的 ISO 日期。"""
    if not isinstance(data, dict):
        return ''
    res = data.get('result') if isinstance(data.get('result'), dict) else data
    if not isinstance(res, dict):
        return ''
    for sc in (res.get('scheduleList') or []):
        if not isinstance(sc, dict):
            continue
        date_s = str(sc.get('date') or '').strip()
        widx = sc.get('weekIndex')
        if len(date_s) >= 10 and widx is not None and str(widx).isdigit():
            try:
                d = datetime.date.fromisoformat(date_s[:10])
                w = int(widx)
                if 1 <= w <= 30:
                    mon_of_w = d - datetime.timedelta(days=d.weekday())
                    w1_mon = mon_of_w - datetime.timedelta(weeks=w - 1)
                    return w1_mon.isoformat()
            except ValueError:
                continue
    return ''


_AHU_WEEKDAY = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '日': 7, '天': 7}
# 安大课表页给的排课描述形如：2~11周 星期一 6~9节 磬苑校区 笃行北楼物理实验中心2 王敏
_AHU_SEG_RE = re.compile(
    r'([0-9,，~\-－—]+)\s*周?\s*(?:[（(]\s*([单双])\s*[)）]|([单双]))?\s*周?\s*'
    r'星期([一二三四五六日天])\s*'
    r'第?(\d+)\s*[~\-－—至]\s*(\d+)\s*节\s*'
    r'([^;；\n]*)'
)
_AHU_WEEKS_RE = re.compile(r'(\d+)\s*[~\-－—至]\s*(\d+)|(\d+)')


def _ahu_parse_weeks(text: str) -> list[int]:
    """解析 "1~3,5~18" 这类周次串，兼容单双周标注。"""
    odd_only = '单' in text
    even_only = '双' in text
    weeks: list[int] = []
    for a, b, single in _AHU_WEEKS_RE.findall(text):
        if a and b:
            lo, hi = int(a), int(b)
            if lo > hi:
                lo, hi = hi, lo
            weeks.extend(range(lo, min(hi, 30) + 1))
        elif single:
            weeks.append(int(single))
    if odd_only:
        weeks = [w for w in weeks if w % 2 == 1]
    if even_only:
        weeks = [w for w in weeks if w % 2 == 0]
    return [w for w in dict.fromkeys(weeks) if 1 <= w <= 30]


def parse_ahu_lessons(data: dict, layout: list[dict] | None = None) -> list[dict]:
    """解析安大 EAMS get-data 返回的 lessons 为统一课程块列表。

    安大不返回节次事件列表，而是给每条 lesson 一段排课文本
    （scheduleText.dateTimePlacePersonText），这里按文本还原成
    星期 / 起止节 / 周次 / 地点 的课程块。
    """
    if not isinstance(data, dict):
        return []
    lessons = data.get('lessons')
    if not isinstance(lessons, list):
        return []
    unit_time = {int(r.get('index') or 0): r for r in (layout or []) if isinstance(r, dict)}

    courses: list[dict] = []
    for ls in lessons:
        if not isinstance(ls, dict):
            continue
        course = ls.get('course') if isinstance(ls.get('course'), dict) else {}
        name = str(course.get('nameZh') or ls.get('nameZh') or '').strip()
        if not name:
            continue
        code = str(course.get('code') or ls.get('code') or '').strip()
        teachers = str(ls.get('teacherAssignmentString')
                       or ls.get('teacherAssignmentStr') or '').strip()
        teacher_names = [t.strip() for t in re.split(r'[,，、;；]', teachers) if t.strip()]
        sched = ls.get('scheduleText') if isinstance(ls.get('scheduleText'), dict) else {}
        text = ''
        for key in ('dateTimePlacePersonText', 'dateTimePlaceText', 'dateTimeText'):
            node = sched.get(key)
            if isinstance(node, dict) and node.get('textZh'):
                text = str(node['textZh'])
                break
            if isinstance(node, str) and node.strip():
                text = node
                break
        if not text:
            continue
        grouped: dict[tuple, dict] = {}
        for seg in re.split(r'[;；\n]+', text):
            m = _AHU_SEG_RE.search(seg)
            if not m:
                continue
            weeks_str, odd_cn, even_cn, wd_cn, su_s, eu_s, tail = m.groups()
            weekday = _AHU_WEEKDAY.get(wd_cn, 0)
            if not weekday:
                continue
            start_u, end_u = int(su_s), int(eu_s)
            if start_u > end_u:
                start_u, end_u = end_u, start_u
            place = tail.strip()
            for tn in sorted(teacher_names, key=len, reverse=True):
                if place.endswith(tn):
                    place = place[: -len(tn)].strip()
                    break
            weeks = _ahu_parse_weeks(weeks_str + (odd_cn or even_cn or ''))
            if not weeks:
                continue
            st = str((unit_time.get(start_u) or {}).get('startTime') or '')
            et = str((unit_time.get(end_u) or {}).get('endTime') or '')
            key = (weekday, start_u, end_u, place)
            entry = grouped.get(key)
            if entry is None:
                grouped[key] = {
                    'lessonId': str(ls.get('id') or ''),
                    'name': name,
                    'code': code,
                    'credit': '',
                    'teachers': teachers,
                    'room': place,
                    'weekday': weekday,
                    'startUnit': start_u,
                    'endUnit': end_u,
                    'startTime': st,
                    'endTime': et,
                    'weeks': list(weeks),
                }
            else:
                entry['weeks'].extend(weeks)
        for entry in grouped.values():
            ws = sorted({int(w) for w in entry['weeks']})
            entry['weeks'] = ws
            entry['weekText'] = _compress_weeks(ws)
            courses.append(entry)
    courses.sort(key=lambda c: (c['weekday'], c['startUnit'], c['name']))
    return courses


def parse_datum_json(data: dict) -> list[dict]:
    """解析 ws/schedule-table/datum 返回的课表 JSON 为统一课程块列表。"""
    if not isinstance(data, dict):
        return []
    res = data.get('result') if isinstance(data.get('result'), dict) else data
    if not isinstance(res, dict):
        return []

    lessons_by_id: dict[str, dict] = {}
    for item in (res.get('lessonList') or []):
        if isinstance(item, dict) and item.get('id') is not None:
            lessons_by_id[str(item['id'])] = item

    # 兼容直接按 scheduleList（节次事件）或按 lessonList 嵌套返回
    scheds = res.get('scheduleList') or []
    grouped: dict[tuple, dict] = {}

    for sc in scheds:
        if not isinstance(sc, dict):
            continue
        lid = str(sc.get('lessonId') or '')
        lesson = lessons_by_id.get(lid) or {}
        name = str(lesson.get('courseName') or sc.get('courseName') or '未命名课程').strip()
        code = str(lesson.get('courseCode') or lesson.get('code') or '').strip()
        credit = lesson.get('credits') or lesson.get('credit') or ''
        teachers_raw = sc.get('personName') or lesson.get('teacherAssignmentList') or lesson.get('teachers') or []
        if isinstance(teachers_raw, str):
            teachers = teachers_raw.strip()
        elif isinstance(teachers_raw, list):
            names = []
            for t in teachers_raw:
                if isinstance(t, str):
                    names.append(t)
                elif isinstance(t, dict):
                    p = t.get('person') if isinstance(t.get('person'), dict) else t
                    nm = str(p.get('nameZh') or p.get('name') or '').strip()
                    if nm:
                        names.append(nm)
            teachers = '、'.join(dict.fromkeys(names))
        else:
            teachers = ''

        room_obj = sc.get('room') if isinstance(sc.get('room'), dict) else {}
        room = str(
            room_obj.get('nameZh') or room_obj.get('name')
            or sc.get('roomName') or sc.get('place') or ''
        ).strip()
        weekday = int(sc.get('weekday') or sc.get('weekDay') or 0)
        if weekday < 1 or weekday > 7:
            date_s = str(sc.get('date') or '').strip()
            if len(date_s) >= 10:
                try:
                    weekday = datetime.date.fromisoformat(date_s[:10]).isoweekday()
                except ValueError:
                    weekday = 1
            else:
                weekday = 1
        st_str = _fmt_hhmm(sc.get('startTime'))
        et_str = _fmt_hhmm(sc.get('endTime'))
        # 优先按真实上下课时间推断节次（HFUT eams5 部分接口返回的 startUnit 恒为 1，直接信它会全挤到早八）
        if st_str:
            start_u, end_u = _infer_units_from_time(st_str, et_str)
        else:
            raw_su = sc.get('startUnit') or sc.get('startPeriod')
            raw_eu = sc.get('endUnit') or sc.get('endPeriod')
            start_u = int(raw_su or 1)
            end_u = int(raw_eu or start_u)
        week_idx = sc.get('weekIndex')
        weeks_raw = sc.get('weeks') if isinstance(sc.get('weeks'), list) else (
            [int(week_idx)] if week_idx is not None and str(week_idx).isdigit() else []
        )

        key = (lid or name, weekday, start_u, end_u, room, st_str)
        entry = grouped.get(key)
        if entry is None:
            grouped[key] = {
                'lessonId': lid,
                'name': name,
                'code': code,
                'credit': str(credit),
                'teachers': teachers,
                'room': room,
                'weekday': weekday,
                'startUnit': start_u,
                'endUnit': end_u,
                'startTime': st_str,
                'endTime': et_str,
                'weeks': list(weeks_raw),
            }
        else:
            entry['weeks'].extend(weeks_raw)
            if not entry['teachers'] and teachers:
                entry['teachers'] = teachers

    courses = []
    for entry in grouped.values():
        ws = sorted({int(w) for w in entry['weeks'] if isinstance(w, int) or str(w).isdigit()})
        entry['weeks'] = ws
        entry['weekText'] = _compress_weeks(ws)
        courses.append(entry)
    courses.sort(key=lambda c: (c['weekday'], c['startUnit'], c.get('startTime', ''), c['name']))
    return courses


class _SimpleTableParser(HTMLParser):
    """从教务 HTML 提取所有 <table> 的表头与行单元格纯文本。"""

    def __init__(self):
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._in_table = 0
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == 'table':
            self._in_table += 1
            if self._in_table == 1:
                self._rows = []
        elif self._in_table == 1 and t == 'tr':
            self._row = []
        elif self._in_table == 1 and t in ('td', 'th') and self._row is not None:
            self._cell = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == 'table' and self._in_table > 0:
            if self._in_table == 1 and self._rows:
                self.tables.append(self._rows)
            self._in_table -= 1
        elif self._in_table == 1 and t in ('td', 'th') and self._cell is not None:
            text = re.sub(r'\s+', ' ', ''.join(self._cell)).strip()
            if self._row is not None:
                self._row.append(text)
            self._cell = None
        elif self._in_table == 1 and t == 'tr' and self._row is not None:
            if any(c for c in self._row):
                self._rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)


class _ProfileHtmlParser(HTMLParser):
    """按 <dt>/<dd> 与 li.list-group-item 提取键值对，不依赖硬编码索引。"""

    def __init__(self):
        super().__init__()
        self.pairs: list[tuple[str, str]] = []
        self._cur_tag = ''
        self._buf: list[str] = []
        self._last_dt = ''
        self._in_li = False
        self._li_buf: list[str] = []
        self._li_span_buf: list[str] = []
        self._in_li_span = False

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        attr_map = dict(attrs)
        if t in ('dt', 'dd'):
            self._cur_tag = t
            self._buf = []
        elif t == 'li' and 'list-group-item' in (attr_map.get('class') or ''):
            self._in_li = True
            self._li_buf = []
            self._li_span_buf = []
        elif self._in_li and t == 'span':
            self._in_li_span = True

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == 'dt' and self._cur_tag == 'dt':
            self._last_dt = re.sub(r'\s+', ' ', ''.join(self._buf)).strip().rstrip(':：')
            self._cur_tag = ''
        elif t == 'dd' and self._cur_tag == 'dd':
            val = re.sub(r'\s+', ' ', ''.join(self._buf)).strip()
            if self._last_dt:
                self.pairs.append((self._last_dt, val))
                self._last_dt = ''
            self._cur_tag = ''
        elif self._in_li and t == 'span':
            self._in_li_span = False
        elif t == 'li' and self._in_li:
            span_val = re.sub(r'\s+', ' ', ''.join(self._li_span_buf)).strip()
            full_txt = re.sub(r'\s+', ' ', ''.join(self._li_buf)).strip()
            label = full_txt.replace(span_val, '').strip().rstrip(':：') if span_val else ''
            if label and span_val:
                self.pairs.append((label, span_val))
            self._in_li = False
            self._in_li_span = False

    def handle_data(self, data):
        if self._cur_tag in ('dt', 'dd'):
            self._buf.append(data)
        if self._in_li:
            self._li_buf.append(data)
            if self._in_li_span:
                self._li_span_buf.append(data)


def _mask_id_no(raw: str) -> str:
    s = (raw or '').strip()
    if len(s) >= 12:
        return s[:4] + '*' * (len(s) - 8) + s[-4:]
    return s


def parse_exams_html(html_text: str, today: datetime.date | None = None) -> list[dict]:
    """解析 for-std/exam-arrange/info/{id} 返回的考试安排 HTML。"""
    p = _SimpleTableParser()
    p.feed(html_text or '')
    ref_day = today or datetime.date.today()
    exams: list[dict] = []

    for rows in p.tables:
        if len(rows) < 2:
            continue
        header = rows[0]
        # 动态定位列索引，兼容不同学期/版本表头差异
        col_name = col_time = col_place = col_type = col_seat = col_status = -1
        for i, h in enumerate(header):
            if any(k in h for k in ('课程名称', '科目', '课程')):
                if col_name < 0:
                    col_name = i
            elif any(k in h for k in ('考试时间', '时间')):
                if col_time < 0:
                    col_time = i
            elif any(k in h for k in ('考场', '地点', '教室')):
                if col_place < 0:
                    col_place = i
            elif any(k in h for k in ('考试类型', '类型', '形式')):
                if col_type < 0:
                    col_type = i
            elif '座位' in h:
                col_seat = i
            elif '状态' in h:
                col_status = i
        if col_name < 0 and col_time < 0:
            # 兜底按标准 4 列：科目 / 时间 / 地点 / 类型
            if len(header) >= 4:
                col_name, col_time, col_place, col_type = 0, 1, 2, 3
            else:
                continue

        def _cell(row: list[str], idx: int) -> str:
            return row[idx].strip() if 0 <= idx < len(row) else ''

        for row in rows[1:]:
            name = _cell(row, col_name)
            dt = _cell(row, col_time)
            place = _cell(row, col_place)
            etype = _cell(row, col_type)
            seat = _cell(row, col_seat)
            status = _cell(row, col_status)
            if not name or name in ('暂无数据', '没有找到匹配的记录'):
                continue
            if seat and seat not in place:
                place = f'{place}（{seat}号）' if place else f'{seat}号'
            days_left = None
            m_date = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', dt)
            if m_date:
                try:
                    ex_date = datetime.date(int(m_date.group(1)), int(m_date.group(2)), int(m_date.group(3)))
                    days_left = (ex_date - ref_day).days
                except ValueError:
                    pass
            exams.append({
                'name': name,
                'dateTime': dt,
                'place': place,
                'type': etype,
                'status': status,
                'daysLeft': days_left,
            })

    # 未考的按倒计时升序排在最前面，已结束的放后面
    def _sort_key(e: dict):
        dl = e.get('daysLeft')
        if dl is None:
            return (2, 0, e.get('name', ''))
        if dl >= 0:
            return (0, dl, e.get('dateTime', ''))
        return (1, -dl, e.get('dateTime', ''))

    exams.sort(key=_sort_key)
    return exams


def _looks_like_login_page(text: str) -> bool:
    """教务会话失效时，接口常返回 200 的 CAS/统一认证登录页。"""
    low = (text or '')[:6000].lower()
    return ('cas/login' in low or '/eams5-student/login' in low
            or 'jw.ahu.edu.cn/student/login' in low
            or '>登入页面<' in low or '>登录页面<' in low
            or '统一身份认证' in low or '<title>登录' in low
            or 'id="login"' in low)


def refresh_exam_days(exams: list[dict]) -> list[dict]:
    """按当前日期重算 daysLeft：缓存里的值是拉取那天算的，隔夜会过期。"""
    today = datetime.date.today()
    out: list[dict] = []
    for e in exams or []:
        if not isinstance(e, dict):
            continue
        d = dict(e)
        m = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', str(d.get('dateTime') or ''))
        if m:
            try:
                ex = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                d['daysLeft'] = (ex - today).days
            except ValueError:
                pass
        out.append(d)

    def _sort_key(e: dict):
        dl = e.get('daysLeft')
        if dl is None:
            return (2, 0, e.get('name', ''))
        if dl >= 0:
            return (0, dl, e.get('dateTime', ''))
        return (1, -dl, e.get('dateTime', ''))

    out.sort(key=_sort_key)
    return out


_PROFILE_LABEL_MAP = {
    '学号': 'studentNo',
    '中文姓名': 'name',
    '姓名': 'name',
    '证件号': 'idNo',
    '身份证号': 'idNo',
    '学生类别': 'type',
    '培养层次': 'type',
    '院系': 'department',
    '学院': 'department',
    '管理部门': 'department',
    '专业院系': 'department',
    '专业': 'major',
    '专业方向': 'direction',
    '方向': 'direction',
    '班级': 'className',
    '行政班': 'className',
    '校区': 'campus',
    '学籍状态': 'status',
    '培养方案': 'programTitle',
    '学制': 'duration',
    '入学时间': 'enrollDate',
    '入学日期': 'enrollDate',
    '生源地': 'origin',
    '预计毕业': 'graduateDate',
    '预计毕业时间': 'graduateDate',
    '毕业时间': 'graduateDate',
}


def parse_profile_html(html_text: str) -> dict:
    """按中文标签名容错解析 for-std/student-info/info/{id}，不依赖固定索引。"""
    p = _ProfileHtmlParser()
    p.feed(html_text or '')
    profile: dict = {
        'studentNo': '', 'name': '', 'idNo': '', 'type': '',
        'department': '', 'major': '', 'direction': '', 'className': '',
        'campus': '', 'status': '', 'programTitle': '', 'duration': '',
        'enrollDate': '', 'origin': '', 'graduateDate': '',
    }
    extras: list[dict] = []
    seen_labels: set[str] = set()
    for raw_label, val in p.pairs:
        if not raw_label or not val:
            continue
        # 跳过「证件类型」避免误匹配到培养层次
        if '证件类型' in raw_label:
            continue
        # 清洗值前面可能黏连的标签前缀（如「中文姓名张三」->「张三」）
        clean_val = val
        for prefix in (raw_label, '中文姓名', '学号', '证件号', '身份证号'):
            if clean_val.startswith(prefix) and len(clean_val) > len(prefix):
                clean_val = clean_val[len(prefix):].lstrip(':： ')
        mapped = _PROFILE_LABEL_MAP.get(raw_label)
        if not mapped:
            for k, field in _PROFILE_LABEL_MAP.items():
                if k in raw_label:
                    mapped = field
                    break
        if mapped:
            if not profile[mapped]:
                profile[mapped] = _mask_id_no(clean_val) if mapped == 'idNo' else clean_val
        elif raw_label not in seen_labels and len(extras) < 12:
            seen_labels.add(raw_label)
            extras.append({'label': raw_label, 'value': clean_val})
    profile['extra'] = extras
    return profile


def parse_exams_html_ahu(html_text: str, today: datetime.date | None = None) -> list[dict]:
    """解析安大考试页：每行三格（时间+地点 / 课程+类型 / 状态），无表头。"""
    p = _SimpleTableParser()
    p.feed(html_text or '')
    ref_day = today or datetime.date.today()
    exams: list[dict] = []
    type_words = ('期中', '期末', '补考', '重修', '缓考', '其他')
    for rows in p.tables:
        for row in rows:
            if len(row) < 2:
                continue
            head = row[0] or ''
            body = row[1] or ''
            status = row[2] if len(row) > 2 else ''
            m_dt = re.search(r'\d{4}-\d{1,2}-\d{1,2}(?:\s+\d{1,2}:\d{2}\s*[~\-]\s*\d{1,2}:\d{2})?', head)
            if not m_dt or not body:
                continue
            dt = m_dt.group(0)
            place = re.sub(r'\s+', ' ', head[m_dt.end():]).strip()
            etype = next((w for w in type_words if w in body), '')
            name = re.sub(r'\s+', ' ', body).strip()
            if etype:
                name = name.replace(etype, '').strip()
            name = name.rstrip('->').strip()
            if not name or '暂无' in name:
                continue
            days_left = None
            try:
                ex_date = datetime.date(*[int(x) for x in dt[:10].split('-')])
                days_left = (ex_date - ref_day).days
            except (TypeError, ValueError):
                pass
            exams.append({
                'name': name,
                'dateTime': dt,
                'place': place,
                'type': etype,
                'status': status.strip(),
                'daysLeft': days_left,
            })

    def _sort_key(e: dict):
        dl = e.get('daysLeft')
        if dl is None:
            return (2, 0, e.get('name', ''))
        if dl >= 0:
            return (0, dl, e.get('dateTime', ''))
        return (1, -dl, e.get('dateTime', ''))

    exams.sort(key=_sort_key)
    return exams


def parse_profile_html_ahu(html_text: str) -> dict:
    """解析安大学籍页：页头 studentName + 标签 td/值 td 成对出现。"""
    profile: dict = {
        'studentNo': '', 'name': '', 'idNo': '', 'type': '',
        'department': '', 'major': '', 'direction': '', 'className': '',
        'campus': '', 'status': '', 'programTitle': '', 'duration': '',
        'enrollDate': '', 'origin': '', 'graduateDate': '',
    }
    html = html_text or ''
    m_name = re.search(r'class="studentName"[^>]*>([^<]*)<', html)
    if m_name:
        profile['name'] = re.sub(r'\s+', ' ', m_name.group(1)).strip()

    pairs: list[tuple[str, str]] = []
    for raw in re.findall(r'class="student-info-wrap"[^>]*>(.*?)</span>', html, re.S):
        text = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', raw)).strip()
        for sep in ('：', ':'):
            if sep in text:
                k, v = text.split(sep, 1)
                pairs.append((k.strip(), v.strip()))
                break

    p = _SimpleTableParser()
    p.feed(html)
    for rows in p.tables:
        for row in rows:
            if len(row) < 2:
                continue
            for i in range(0, len(row) - 1, 2):
                pairs.append((row[i].strip(), row[i + 1].strip()))

    extras: list[dict] = []
    seen: set[str] = set()
    for raw_label, val in pairs:
        label = raw_label.rstrip(':：').strip()
        val = (val or '').strip()
        if not label or not val or val in ('--', '-'):
            continue
        if '证件类型' in label:
            continue
        mapped = _PROFILE_LABEL_MAP.get(label)
        if not mapped:
            for k, field in _PROFILE_LABEL_MAP.items():
                if k in label and len(k) >= 2:
                    mapped = field
                    break
        if mapped:
            if not profile[mapped]:
                profile[mapped] = _mask_id_no(val) if mapped == 'idNo' else val
        elif label not in seen and len(extras) < 12:
            seen.add(label)
            extras.append({'label': label, 'value': val})
    profile['extra'] = extras
    return profile


def _asn1_read_tlv(buf: bytes, pos: int) -> tuple[int, bytes, int]:
    """极简纯标准库 ASN.1 DER 读取器，仅用于解 SubjectPublicKeyInfo RSA 公钥。"""
    if pos + 2 > len(buf):
        raise ValueError('ASN.1 EOF')
    tag = buf[pos]
    pos += 1
    first = buf[pos]
    pos += 1
    if first & 0x80:
        nlen = first & 0x7F
        if nlen == 0 or pos + nlen > len(buf):
            raise ValueError('ASN.1 invalid length')
        length = int.from_bytes(buf[pos:pos + nlen], 'big')
        pos += nlen
    else:
        length = first
    if pos + length > len(buf):
        raise ValueError('ASN.1 truncated')
    val = buf[pos:pos + length]
    return tag, val, pos + length


def _parse_spki_rsa_pub(b64_der: str) -> tuple[int, int]:
    """从 Base64 X.509 SubjectPublicKeyInfo 解析出 RSA (modulus n, exponent e)。"""
    der = base64.b64decode(b64_der)
    tag, seq, _ = _asn1_read_tlv(der, 0)
    if tag != 0x30:
        raise ValueError('Not a SEQUENCE')
    _, _, p = _asn1_read_tlv(seq, 0)
    tag2, bitstr, _ = _asn1_read_tlv(seq, p)
    if tag2 != 0x03 or not bitstr:
        raise ValueError('Missing BIT STRING')
    tag3, rsa_seq, _ = _asn1_read_tlv(bitstr, 1)
    if tag3 != 0x30:
        raise ValueError('Not RSAPublicKey SEQUENCE')
    tag_n, n_bytes, p2 = _asn1_read_tlv(rsa_seq, 0)
    tag_e, e_bytes, _ = _asn1_read_tlv(rsa_seq, p2)
    if tag_n != 0x02 or tag_e != 0x02:
        raise ValueError('Invalid RSA integers')
    return int.from_bytes(n_bytes, 'big'), int.from_bytes(e_bytes, 'big')


def rsa_pkcs1_encrypt_b64(plain_text: str, pub_b64: str = UNIAPP_RSA_PUB_B64) -> str:
    """纯标准库 RSA/ECB/PKCS1Padding 加密（RFC 8017 §7.2.1），零第三方依赖。"""
    n, e = _parse_spki_rsa_pub(pub_b64)
    k = (n.bit_length() + 7) // 8
    msg = (plain_text or '').encode('utf-8')
    if len(msg) > k - 11:
        raise ValueError('明文超出 RSA-PKCS#1 v1.5 块长度限制')
    ps_len = k - len(msg) - 3
    ps = bytearray()
    while len(ps) < ps_len:
        for b in os.urandom(ps_len - len(ps) + 8):
            if b != 0:
                ps.append(b)
                if len(ps) >= ps_len:
                    break
    em = b'\x00\x02' + bytes(ps) + b'\x00' + msg
    c = pow(int.from_bytes(em, 'big'), e, n)
    return base64.b64encode(c.to_bytes(k, 'big')).decode('ascii')


def _ml_zh(obj) -> str:
    if isinstance(obj, dict):
        return str(obj.get('nameZh') or obj.get('name') or '').strip()
    return str(obj or '').strip()


def parse_uniapp_courses(data: dict) -> tuple[list[dict], str]:
    """将 UniApp course-table JSON 转换为 HFUTone 统一课表格式及第 1 周周一日期。"""
    items = data.get('data') if isinstance(data, dict) else data
    if not isinstance(items, list):
        return [], ''
    grouped: dict[tuple, dict] = {}
    week1_monday = ''
    for item in items:
        if not isinstance(item, dict):
            continue
        lid = str(item.get('id') or '')
        code = str(item.get('code') or '').strip()
        cinfo = item.get('course') if isinstance(item.get('course'), dict) else {}
        name = str(cinfo.get('nameZh') or item.get('courseName') or '未命名课程').strip()
        credit = cinfo.get('credits') or ''
        tlist = item.get('teacherAssignmentList') or []
        base_teachers = '、'.join(str(x).strip() for x in tlist if str(x).strip()) if isinstance(tlist, list) else ''
        for sc in (item.get('schedules') or []):
            if not isinstance(sc, dict):
                continue
            date_s = str(sc.get('date') or '').strip()
            widx = sc.get('weekIndex')
            if not week1_monday and len(date_s) >= 10 and widx is not None and str(widx).isdigit():
                try:
                    d0 = datetime.date.fromisoformat(date_s[:10])
                    w0 = int(widx)
                    if 1 <= w0 <= 30:
                        mon = d0 - datetime.timedelta(days=d0.weekday())
                        week1_monday = (mon - datetime.timedelta(weeks=w0 - 1)).isoformat()
                except ValueError:
                    pass
            weekday = int(sc.get('weekday') or 0)
            if weekday < 1 or weekday > 7:
                if len(date_s) >= 10:
                    try:
                        weekday = datetime.date.fromisoformat(date_s[:10]).isoweekday()
                    except ValueError:
                        weekday = 1
                else:
                    weekday = 1
            st_str = _fmt_hhmm(sc.get('startTime'))
            et_str = _fmt_hhmm(sc.get('endTime'))
            if not st_str:
                continue
            start_u, end_u = _infer_units_from_time(st_str, et_str)
            room = _ml_zh(sc.get('room'))
            teachers = str(sc.get('teacherName') or '').strip() or base_teachers
            weeks_raw = [int(widx)] if (widx is not None and str(widx).isdigit()) else []
            key = (lid or name, weekday, start_u, end_u, room, st_str)
            entry = grouped.get(key)
            if entry is None:
                grouped[key] = {
                    'lessonId': lid, 'name': name, 'code': code, 'credit': str(credit),
                    'teachers': teachers, 'room': room, 'weekday': weekday,
                    'startUnit': start_u, 'endUnit': end_u,
                    'startTime': st_str, 'endTime': et_str, 'weeks': list(weeks_raw),
                }
            else:
                entry['weeks'].extend(weeks_raw)
                if not entry['teachers'] and teachers:
                    entry['teachers'] = teachers
    courses = []
    for entry in grouped.values():
        ws = sorted({int(w) for w in entry['weeks'] if isinstance(w, int) or str(w).isdigit()})
        entry['weeks'] = ws
        entry['weekText'] = _compress_weeks(ws)
        courses.append(entry)
    courses.sort(key=lambda c: (c['weekday'], c['startUnit'], c.get('startTime', ''), c['name']))
    return courses, week1_monday


def parse_uniapp_exams(data: dict, today: datetime.date | None = None) -> list[dict]:
    """将 UniApp exam JSON 转换为 HFUTone 统一考试安排列表。"""
    items = data.get('data') if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    ref_day = today or datetime.date.today()
    exams: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get('courseNameZh') or '').strip()
        if not name:
            continue
        edate = str(item.get('examDate') or '').strip()
        st = _fmt_hhmm(item.get('startTime'))
        et = _fmt_hhmm(item.get('endTime'))
        tspan = f'{st}~{et}' if (st and et) else st
        dt = f'{edate} {tspan}'.strip()
        days_left = None
        m = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', edate)
        if m:
            try:
                days_left = (datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) - ref_day).days
            except ValueError:
                pass
        exams.append({
            'name': name,
            'dateTime': dt,
            'place': str(item.get('place') or '').strip(),
            'type': _ml_zh(item.get('examType')),
            'status': '正常',
            'daysLeft': days_left,
        })
    return refresh_exam_days(exams)


def parse_uniapp_profile(data: dict) -> dict:
    """将 UniApp student/base-info JSON 转换为 HFUTone 统一学籍档案结构。"""
    items = data.get('data') if isinstance(data, dict) else data
    row = items[0] if isinstance(items, list) and items else (items if isinstance(items, dict) else None)
    if not isinstance(row, dict):
        return {}
    pinfo = row.get('personInfo') if isinstance(row.get('personInfo'), dict) else {}
    study_years = pinfo.get('studyYears')
    duration = f'{int(study_years)}年' if isinstance(study_years, (int, float)) and study_years > 0 else ''
    return {
        'studentNo': str(row.get('code') or '').strip(),
        'name': str(pinfo.get('nameZh') or '').strip(),
        'idNo': _mask_id_no(str(pinfo.get('idCardNumber') or '')),
        'type': _ml_zh(row.get('cultivateType')) or _ml_zh(row.get('stdType')),
        'department': _ml_zh(row.get('department')),
        'major': _ml_zh(row.get('major')),
        'direction': str(row.get('majorDirection') or '').strip(),
        'className': _ml_zh(row.get('adminclass') or row.get('classes')),
        'campus': _ml_zh(row.get('campus')),
        'status': _ml_zh(row.get('stdStatus')),
        'programTitle': _ml_zh(row.get('program')),
        'duration': duration,
        'enrollDate': str(pinfo.get('enterSchoolDate') or '').strip(),
        'origin': '',
        'graduateDate': '',
        'extra': [],
    }


def _num_float(v, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def parse_program_json(completion_data: dict | list | None,
                       root_data: dict | list | None = None) -> tuple[dict, dict[str, list[dict]]]:
    """将培养方案 / 完成度嵌套 JSON 压缩为轻量摘要 + 按模块分片课程表。

    原接口 root-module-json 可达 7-9MB，前端绝不整包下发，而是先给 summary，
    用户点开具体模块再按 moduleId 懒加载该模块的课程。
    """
    modules_summary: list[dict] = []
    modules_map: dict[str, list[dict]] = {}

    def _collect_courses(node: dict, out: list[dict]) -> None:
        raw_list = (
            node.get('planCourses')
            or node.get('courseList')
            or node.get('courses')
            or []
        )
        if isinstance(raw_list, list):
            for c in raw_list:
                if not isinstance(c, dict):
                    continue
                course_obj = c.get('course') if isinstance(c.get('course'), dict) else c
                name = str(course_obj.get('nameZh') or course_obj.get('name') or c.get('courseName') or '').strip()
                if not name:
                    continue
                code = str(course_obj.get('code') or c.get('courseCode') or '').strip()
                credits = _num_float(course_obj.get('credits') if course_obj.get('credits') is not None else c.get('credits'))
                comp = c.get('compulsory')
                if comp is None:
                    comp = str(c.get('courseType') or '').strip() in ('必修', '学位课')
                score = str(c.get('score') or c.get('grade') or c.get('gaGrade') or '').strip()
                ar = c.get('auditResult') if isinstance(c.get('auditResult'), dict) else {}
                passed = bool(
                    c.get('passed')
                    or c.get('isPassed')
                    or c.get('coursePassed')
                    or c.get('pass')
                    or c.get('completed')
                    or ar.get('passed')
                    or ar.get('isPassed')
                    or _num_float(c.get('passedCredits') or c.get('actualCredits') or ar.get('passedCredits')) > 0
                    or str(c.get('result') or ar.get('result') or '').upper() in ('PASSED', 'PASS', 'COMPLETED', 'TRUE')
                    or str(c.get('status') or c.get('passState') or '').lower() in ('passed', 'pass', 'completed', '已通过', '通过', '已修')
                    or (score and score not in ('0', '不及格', 'F', '未通过', '不通过', '缺考', '--', '-'))
                )
                term = str(c.get('terms') or c.get('suggestTerms') or c.get('term') or '').strip()
                out.append({
                    'code': code,
                    'name': name,
                    'credits': round(credits, 2),
                    'compulsory': bool(comp),
                    'passed': passed,
                    'score': score,
                    'term': term,
                })
        for child in (node.get('children') or node.get('childModules') or []):
            if isinstance(child, dict):
                _collect_courses(child, out)

    def _extract_top_nodes(blob) -> list[dict]:
        if isinstance(blob, list):
            return [x for x in blob if isinstance(x, dict)]
        if not isinstance(blob, dict):
            return []
        for key in ('children', 'childModules', 'modules', 'moduleList'):
            val = blob.get(key)
            if isinstance(val, list) and val:
                return [x for x in val if isinstance(x, dict)]
        if isinstance(blob.get('result'), (dict, list)):
            return _extract_top_nodes(blob['result'])
        if isinstance(blob.get('data'), (dict, list)):
            return _extract_top_nodes(blob['data'])
        return [blob] if blob.get('nameZh') or blob.get('name') or blob.get('planCourses') else []

    primary = completion_data if completion_data else root_data
    top_nodes = _extract_top_nodes(primary)

    # 若 completion_data 没有课程明细，用 root_data 按模块名补齐
    root_courses_by_name: dict[str, list[dict]] = {}
    if root_data and root_data is not primary:
        for rn in _extract_top_nodes(root_data):
            rname = str(rn.get('nameZh') or rn.get('name') or '').strip()
            if rname:
                rc: list[dict] = []
                _collect_courses(rn, rc)
                root_courses_by_name[rname] = rc

    total_req = 0.0
    total_done = 0.0
    for idx, node in enumerate(top_nodes, 1):
        mod_id = str(node.get('id') or node.get('code') or f'mod_{idx}')
        type_obj = node.get('type') if isinstance(node.get('type'), dict) else {}
        ct_obj = node.get('courseType') if isinstance(node.get('courseType'), dict) else {}
        mod_name = str(
            node.get('nameZh') or node.get('name') or node.get('moduleName')
            or type_obj.get('nameZh') or type_obj.get('name')
            or ct_obj.get('nameZh') or ct_obj.get('name')
            or node.get('courseTypeName')
            or f'模块 {idx}'
        ).strip()
        req_info = node.get('requireInfo') if isinstance(node.get('requireInfo'), dict) else {}
        stat_info = node.get('info') if isinstance(node.get('info'), dict) else {}
        req_cr = _num_float(
            node.get('requiredCredits') if node.get('requiredCredits') is not None
            else (
                req_info.get('requiredCredits') if req_info.get('requiredCredits') is not None
                else (stat_info.get('requiredCredits') if stat_info.get('requiredCredits') is not None else node.get('credits'))
            )
        )
        def _find_done_credits(obj: dict) -> float:
            if not isinstance(obj, dict):
                return 0.0
            for k, v in obj.items():
                kl = str(k).lower()
                if isinstance(v, (int, float, str)) and any(
                    tok in kl for tok in (
                        'passedcredit', 'completedcredit', 'actualcredit',
                        'earnedcredit', 'finishedcredit', 'passcredit',
                        'creditspassed', 'creditscompleted', 'creditactual',
                    )
                ):
                    fv = _num_float(v)
                    if fv > 0:
                        return fv
            for sub_k in ('auditResult', 'result', 'statistic', 'info', 'requireInfo', 'actual', 'completed', 'summary'):
                sub = obj.get(sub_k)
                if isinstance(sub, dict):
                    fv = _find_done_credits(sub)
                    if fv > 0:
                        return fv
            return 0.0

        done_cr = _find_done_credits(node)
        if done_cr <= 0:
            # 递归累加子模块里的已修学分
            def _sum_child_done(nd: dict) -> float:
                s = 0.0
                for ch in (nd.get('children') or nd.get('childModules') or []):
                    if not isinstance(ch, dict):
                        continue
                    v = _find_done_credits(ch)
                    s += v if v > 0 else _sum_child_done(ch)
                return s
            done_cr = _sum_child_done(node)
        courses: list[dict] = []
        _collect_courses(node, courses)
        if not courses and mod_name in root_courses_by_name:
            courses = root_courses_by_name[mod_name]
        passed_cnt = sum(1 for c in courses if c.get('passed'))
        if done_cr <= 0 and courses:
            done_cr = round(sum(c['credits'] for c in courses if c.get('passed')), 2)
        total_req += req_cr
        total_done += done_cr
        modules_summary.append({
            'id': mod_id,
            'name': mod_name,
            'required': round(req_cr, 2),
            'completed': round(done_cr, 2),
            'totalCourses': len(courses),
            'passedCourses': passed_cnt,
        })
        modules_map[mod_id] = courses

    # 顶部汇总字段若服务端已直接给出，优先采用
    if isinstance(primary, dict):
        top_req = _num_float(primary.get('requiredCredits') or primary.get('totalRequiredCredits'))
        top_done = _num_float(primary.get('completedCredits') or primary.get('totalCompletedCredits'))
        if top_req > 0:
            total_req = top_req
        if top_done > 0:
            total_done = top_done

    pct = round(min(100.0, (total_done / total_req) * 100.0), 1) if total_req > 0 else 0.0
    summary = {
        'totalRequired': round(total_req, 2),
        'totalCompleted': round(total_done, 2),
        'percent': pct,
        'modules': modules_summary,
    }
    return summary, modules_map
