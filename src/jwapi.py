"""jwapi.py —— 合肥工业大学教务系统（eams5）纯标准库客户端。

阶段 1 覆盖：
1. CAS 统一认证登录（checkInitParams 取 LOGIN_FLAVORING -> AES-ECB 加密密码 ->
   可选图形验证码回传前端手输 -> 302 ticket 换教务 SESSION，3 小时有效自动续期）
2. 校外 WebVPN 双通道（复用 webvpn.to_webvpn）
3. 课程表四步链路（course-table -> info/{studentId} -> get-data -> datum）
4. 分校区作息时间（ws/schedule-table/timetable-layout）
5. 本地缓存（.config/jw-cache.json），离线/断网仍可查阅上次拉取的课表与作息。
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import http.cookiejar
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from html.parser import HTMLParser
from pathlib import Path

import cxcrypto as cc
import jwcaptcha
import qrencode
import webvpn
import yktcore as core

CAS_ORIGIN = 'https://cas.hfut.edu.cn'
JXGLSTU_BASE = 'http://jxglstu.hfut.edu.cn/eams5-student'
WEBVPN_CAS_SERVICE = 'https://webvpn.hfut.edu.cn/login?cas_login=true'
UNIAPP_BASE = 'https://jwglapp.hfut.edu.cn'
# 合工大教务移动端（UniApp）公开登录 RSA 公钥（X.509 SubjectPublicKeyInfo）
UNIAPP_RSA_PUB_B64 = (
    'MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCFY5N+9UX+0BF+xz1svFguI4CIDvmQTfINkOZ1HOO3lt'
    'BNHGQTUirUPQTyEph/+q/l8b16YYw3I2fyTH6y15s3tHf5jMei+R/20jFRGo5udwVJUwq/RozKQIRzCtPY'
    'kXG4YWBnHKhXalZ5K2fhd5i/QtB016nVugH/7eiBDWbKVwIDAQAB'
)
UNIAPP_JWT_TTL_SEC = 12 * 3600.0

# ---------------------------------------------------------------- 学校档案
# 双校运行时切换：hfut（合肥工业大学） / ahu（安徽大学） / none（免教务纯课堂）
VALID_SCHOOLS = ('hfut', 'ahu', 'none')
SCHOOL = 'hfut'


def normalize_school(school: str | None) -> str:
    """归一化学校标识，非法值安全回退到 hfut。"""
    sc = str(school or '').strip().lower()
    return sc if sc in VALID_SCHOOLS else 'hfut'


def school_capabilities(school: str | None) -> dict:
    """返回指定学校模式下的完整功能能力开关，确保前后端字段严格对齐。"""
    sc = normalize_school(school)
    if sc == 'ahu':
        return {
            'hasJw': True,
            'hasLive': False,
            'hasCard': True,
            'hasNews': False,
            'hasWebvpn': False,
            'hasUniapp': False,
        }
    if sc == 'none':
        return {
            'hasJw': False,
            'hasLive': False,
            'hasCard': False,
            'hasNews': False,
            'hasWebvpn': False,
            'hasUniapp': False,
        }
    return {
        'hasJw': True,
        'hasLive': True,
        'hasCard': False,
        'hasNews': True,
        'hasWebvpn': True,
        'hasUniapp': True,
    }
AHU_JW_BASE = 'https://jw.ahu.edu.cn/student'
# 与 src/ycard.py 的 BASE / TARGET_URL 保持一致：安大校园卡 neusoftCas 回调地址
AHU_YCARD_BASE = 'https://ycard.ahu.edu.cn'
AHU_YCARD_TARGET_URL = AHU_YCARD_BASE + '/plat/?name=loginTransit'


def _is_ahu_ycard_ticket_url(url: str) -> bool:
    """排除 CAS/neusoftCas 登录跳转上的临时 ST-* 票据，只认校园卡最终签发的一次性 ticket。"""
    return '/cas/login/' not in url and '/cas/redirect/' not in url

PC_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/126.0.0.0 Safari/537.36'
)

# 教务 SESSION 的服务端有效期由请求侧实测决定（被踢回 CAS 才失效）。
# 这里只做"信任窗口"上限：窗口内重启程序不再要求重新认证，窗口外才主动重登。
# 每次成功请求都会滑动续期，所以只要在用它就不会走到这里。
SESSION_TTL_SEC = 7 * 86400.0

# 合工大默认 11 节作息兜底（每节 45 分钟，未拿到校区 timetable-layout 时使用）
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

# 历史旧版错误的 50 分钟兜底特征，读旧缓存时自动识别并自愈校准
_LEGACY_DEFAULT_SIG = (
    ('08:00', '08:50'),
    ('10:10', '11:00'),
    ('16:10', '17:00'),
)


class JwError(RuntimeError):
    """教务接口业务错误。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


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


class JwClient:
    """双校教务系统客户端（HFUT / AHU / none 运行时切换，线程安全，缓存严格隔离）。"""

    def __init__(self, cache_path: Path | None = None,
                 get_credentials=None,
                 clock=time.time,
                 school: str = 'hfut'):
        self.lock = threading.RLock()
        self._custom_cache_path = cache_path
        self._get_credentials = get_credentials
        self._clock = clock
        self.school = normalize_school(school)
        self._cache_path, self._program_path = self._paths_for_school(self.school)
        self._init_empty_state()
        if self.school != 'none':
            self._load_cache()
            self._load_program_cache()

    def _paths_for_school(self, school: str) -> tuple[Path, Path]:
        sc = normalize_school(school)
        if self._custom_cache_path is not None:
            base = Path(self._custom_cache_path)
            if sc == 'hfut':
                return base, base.with_name('jw-program.json')
            return (base.with_name(f'{base.stem}-{sc}{base.suffix}'),
                    base.with_name(f'jw-program-{sc}.json'))
        if sc == 'ahu':
            return core.CONFIG_DIR / 'jw-cache-ahu.json', core.CONFIG_DIR / 'jw-program-ahu.json'
        if sc == 'none':
            return core.CONFIG_DIR / 'jw-cache-none.json', core.CONFIG_DIR / 'jw-program-none.json'
        return core.CONFIG_DIR / 'jw-cache.json', core.CONFIG_DIR / 'jw-program.json'

    def _init_empty_state(self) -> None:
        self.use_webvpn = False
        self._channel_checked_at = 0.0
        self.session_cookie = ''
        self.webvpn_cookie = ''
        self.cas_tgc = ''
        self.uniapp_jwt = ''
        self.uniapp_jwt_at = 0.0
        self.username = ''
        self.session_at = 0.0
        self._last_save_at = 0.0
        self.student_id = ''
        self.person_id = ''
        self.biz_type_id = ''
        self.layout_id = 0
        self.layout_name = ''
        self.semester_id = guess_current_semester_id() if self.school == 'hfut' else 0
        self.semester_name = ''
        self.week1_monday = ''
        self.semesters: list[dict] = (recent_semesters(self.semester_id)
                                      if self.school == 'hfut' else [])
        self.layout: list[dict] = [dict(u) for u in DEFAULT_LAYOUT]
        self.courses: list[dict] = []
        self.exams: list[dict] = []
        self.profile: dict = {}
        self.program_summary: dict = {}
        self._program_modules: dict[str, list[dict]] = {}
        self.updated_at = 0.0
        self.exams_updated_at = 0.0
        self.profile_updated_at = 0.0
        self.program_updated_at = 0.0
        self._pending_cas: dict | None = None
        self._last_probe_ok: bool | None = None
        self._last_probe_at: float = 0.0
        self._pending_account_check = False
        self._prev_student_id = ''
        self._qr_set_username = ''
        if not hasattr(self, '_qr_lock'):
            self._qr_lock = threading.Lock()
            self._qr_state: dict = {'status': 'idle'}
            self._qr_cancel: threading.Event | None = None
            self._qr_seq = 0
            self._on_ahu_cas_cookie = None
            self._on_ahu_card_ticket = None
            self._on_clear_ahu_creds = None

    def capabilities(self) -> dict:
        """返回当前学校模式下的能力开关。"""
        return school_capabilities(self.school)

    def set_school(self, school: str) -> dict:
        """线程安全地切换学校模式并重载对应隔离缓存，严禁跨校串用数据。"""
        sc = normalize_school(school)
        self.ahu_qr_cancel()
        with self.lock:
            if sc != self.school:
                self.school = sc
                self._cache_path, self._program_path = self._paths_for_school(sc)
                self._init_empty_state()
                if sc != 'none':
                    self._load_cache()
                    self._load_program_cache()
            return self.cached_payload(cached=True)

    # ------------------------------------------------------------ 缓存持久化

    def _load_cache(self) -> None:
        if self.school == 'none' or not self._cache_path.is_file():
            return
        try:
            d = json.loads(self._cache_path.read_text('utf-8'))
        except (OSError, ValueError):
            return
        if not isinstance(d, dict):
            return
        self.student_id = str(d.get('studentId') or '')
        self.person_id = str(d.get('personId') or '')
        self.biz_type_id = str(d.get('bizTypeId') or '')
        self.layout_id = int(d.get('layoutId') or 0)
        self.layout_name = str(d.get('layoutName') or '')
        if d.get('semesterId'):
            self.semester_id = int(d['semesterId'])
        self.semester_name = str(d.get('semesterName') or '')
        self.week1_monday = str(d.get('week1Monday') or '')
        if isinstance(d.get('semesters'), list) and d['semesters']:
            self.semesters = d['semesters']
        if isinstance(d.get('layout'), list) and d['layout']:
            self.layout = d['layout']
        if isinstance(d.get('courses'), list):
            self.courses = d['courses']
        if isinstance(d.get('exams'), list):
            self.exams = d['exams']
        if isinstance(d.get('profile'), dict):
            self.profile = d['profile']
        # 自愈：旧版缓存里没拿到官方 layoutId 且保存着错误 50 分钟兜底表时，按真实课表时间校准
        if self.layout_id <= 0 and _is_legacy_default_layout(self.layout):
            self.layout = infer_layout_from_courses(self.courses, DEFAULT_LAYOUT)
        self.updated_at = float(d.get('updatedAt') or 0.0)
        self.exams_updated_at = float(d.get('examsUpdatedAt') or 0.0)
        self.profile_updated_at = float(d.get('profileUpdatedAt') or 0.0)
        self.session_cookie = str(d.get('sessionCookie') or '')
        self.webvpn_cookie = str(d.get('webvpnCookie') or '')
        self.cas_tgc = str(d.get('casTgc') or '')
        self.uniapp_jwt = str(d.get('uniappJwt') or '')
        self.uniapp_jwt_at = float(d.get('uniappJwtAt') or 0.0)
        self.username = str(d.get('username') or '')
        self.session_at = float(d.get('sessionAt') or 0.0)
        self._pending_account_check = bool(d.get('pendingAccountCheck'))
        self._prev_student_id = str(d.get('prevStudentId') or '')
        self._qr_set_username = str(d.get('qrSetUsername') or '')

    def _atomic_write_text(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_text(text, 'utf-8')
        os.replace(tmp, path)

    def _save_cache(self) -> None:
        if self.school == 'none':
            return
        try:
            self._atomic_write_text(self._cache_path, json.dumps({
                'studentId': self.student_id,
                'personId': self.person_id,
                'bizTypeId': self.biz_type_id,
                'layoutId': self.layout_id,
                'layoutName': self.layout_name,
                'semesterId': self.semester_id,
                'semesterName': self.semester_name,
                'week1Monday': self.week1_monday,
                'semesters': self.semesters,
                'layout': self.layout,
                'courses': self.courses,
                'exams': self.exams,
                'profile': self.profile,
                'updatedAt': self.updated_at,
                'examsUpdatedAt': self.exams_updated_at,
                'profileUpdatedAt': self.profile_updated_at,
                'sessionCookie': self.session_cookie,
                'webvpnCookie': self.webvpn_cookie,
                'casTgc': self.cas_tgc,
                'uniappJwt': self.uniapp_jwt,
                'uniappJwtAt': self.uniapp_jwt_at,
                'username': self.username,
                'sessionAt': self.session_at,
                'pendingAccountCheck': bool(self._pending_account_check),
                'prevStudentId': self._prev_student_id,
                'qrSetUsername': self._qr_set_username,
            }, ensure_ascii=False, indent=2))
        except OSError:
            pass

    def _reset_user_data(self) -> None:
        """切换学号后清空旧账号的全部教务业务缓存，防止串号。"""
        self.username = ''
        self.student_id = ''
        self.person_id = ''
        self.biz_type_id = ''
        self.semester_name = ''
        self.layout_id = 0
        self.layout_name = ''
        self.layout = [dict(u) for u in DEFAULT_LAYOUT]
        self.week1_monday = ''
        self.courses = []
        self.exams = []
        self.profile = {}
        self.program_summary = {}
        self._program_modules = {}
        self.updated_at = 0.0
        self.exams_updated_at = 0.0
        self.profile_updated_at = 0.0
        self.program_updated_at = 0.0
        self.cas_tgc = ''
        self.uniapp_jwt = ''
        self.uniapp_jwt_at = 0.0
        try:
            if self._program_path.is_file():
                self._program_path.unlink()
        except OSError:
            pass

    def set_use_webvpn(self, flag: bool) -> None:
        """线程安全地切换校内直连 / 校外 WebVPN 通道。非合工大模式恒为直连。"""
        if self.school != 'hfut':
            return
        want = bool(flag)
        with self.lock:
            self._channel_checked_at = self._clock()
            if want != self.use_webvpn:
                self.use_webvpn = want
                self._pending_cas = None
                if (want and not self.webvpn_cookie) or ((not want) and not self.session_cookie):
                    self.session_at = 0.0
                    self._last_probe_ok = None
                    self._last_probe_at = 0.0

    def detect_channel(self, force: bool = False) -> bool:
        """智能探测当前网络：仅合工大模式区分校内直连与校外 WebVPN。"""
        if self.school != 'hfut':
            return False
        now = self._clock()
        if not force and (now - self._channel_checked_at) < 180.0:
            return self.use_webvpn
        direct_ok = False
        try:
            with socket.create_connection(('jxglstu.hfut.edu.cn', 80), timeout=1.8):
                direct_ok = True
        except OSError:
            direct_ok = False
        want_vpn = not direct_ok
        with self.lock:
            self._channel_checked_at = now
            if want_vpn != self.use_webvpn:
                core.log(f'[教务] 自动网络探测：{"校外 WebVPN" if want_vpn else "校园网直连"}')
                self.use_webvpn = want_vpn
                self._pending_cas = None
                # 切换通道后若目标通道没有有效凭据，清掉旧会话时间以触发重新认证
                if (want_vpn and not self.webvpn_cookie) or ((not want_vpn) and not self.session_cookie):
                    self.session_at = 0.0
                    self._last_probe_ok = None
                    self._last_probe_at = 0.0
            return self.use_webvpn

    def _base_url(self, use_webvpn: bool | None = None) -> str:
        if self.school == 'ahu':
            return AHU_JW_BASE
        flag = self.use_webvpn if use_webvpn is None else bool(use_webvpn)
        return webvpn.to_webvpn(JXGLSTU_BASE) if flag else JXGLSTU_BASE

    def _make_opener(self, follow_redirects: bool = True):
        jar = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(jar)]
        if not follow_redirects:
            handlers.append(_NoRedirect())
        return urllib.request.build_opener(*handlers), jar

    def _collect_headers(self, hdrs_obj) -> dict:
        out = dict(hdrs_obj.items())
        if hasattr(hdrs_obj, 'get_all'):
            sc_list = hdrs_obj.get_all('Set-Cookie') or []
            if len(sc_list) > 1:
                out['Set-Cookie'] = '\n'.join(sc_list)
        return out

    def _http(self, opener, method: str, url: str,
              data: bytes | None = None,
              headers: dict | None = None,
              timeout: int = 20) -> tuple[int, dict, bytes, str]:
        hdrs = {'User-Agent': PC_UA, **(headers or {})}
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            resp = opener.open(req, timeout=timeout)
            return resp.status, self._collect_headers(resp.headers), resp.read(), resp.geturl()
        except urllib.error.HTTPError as e:
            body = b''
            try:
                body = e.read()
            except Exception:
                pass
            return e.code, self._collect_headers(e.headers), body, e.geturl()

    def _cookie_header(self, use_webvpn: bool | None = None) -> str:
        flag = self.use_webvpn if use_webvpn is None else bool(use_webvpn)
        seen: dict[str, str] = {}
        if flag and self.webvpn_cookie:
            for part in self.webvpn_cookie.split(';'):
                if '=' in part:
                    k, v = part.strip().split('=', 1)
                    if k:
                        seen[k.strip()] = v.strip()
        if self.session_cookie:
            # 兼容整串 Cookie（含 SESSION + SRVID 粘性会话）以及旧版单值 SESSION
            if '=' in self.session_cookie:
                for part in self.session_cookie.split(';'):
                    if '=' in part:
                        k, v = part.strip().split('=', 1)
                        if k:
                            seen[k.strip()] = v.strip()
            else:
                seen['SESSION'] = self.session_cookie
        return '; '.join(f'{k}={v}' for k, v in seen.items() if v)

    def _invalidate_session(self) -> None:
        """会话确认失效：清掉时间并标记探活失败，让前端提示重新认证。"""
        with self.lock:
            self.session_at = 0.0
            self._last_probe_ok = False
            self._last_probe_at = self._clock()
            self._save_cache()

    def probe_alive(self, timeout: int = 8) -> bool | None:
        """真实探活：轻量请求教务，验证 SESSION 是否仍被服务端接受。

        返回三态：
          - True：服务端确认会话有效
          - False：服务端确认会话失效（或缺少凭据），同时清掉 session_at
          - None：网络异常/超时，无法判定，不清会话也不误报断连
        """
        res = self._probe_alive_inner(timeout)
        if res is None:
            return None
        with self.lock:
            self._last_probe_ok = res
            self._last_probe_at = self._clock()
        return res

    def _probe_alive_inner(self, timeout: int) -> bool | None:
        cookie_hdr = self._cookie_header()
        if not cookie_hdr:
            self._invalidate_session()
            return False
        if self.school == 'ahu':
            # 安大 EAMS 课表页不跳 info 页，统一探 /for-std/course-table
            path = '/for-std/course-table'
        else:
            path = (f'/for-std/course-table/info/{self.student_id}'
                    if self.student_id else '/for-std/course-table')
        opener, jar = self._make_opener(follow_redirects=False)
        try:
            code, resp, body, final_url = self._http(
                opener, 'GET', f'{self._base_url()}{path}',
                headers={'Cookie': cookie_hdr}, timeout=timeout)
        except Exception:                                # noqa: BLE001
            return None
        text = body.decode('utf-8', 'replace') if body else ''
        loc = (resp.get('Location') or resp.get('location') or '').lower()
        final_low = (final_url or '').lower()
        login_marks = ('cas.hfut.edu.cn', '/cas/login', '/eams5-student/login',
                       '/student/login', 'auth.ahu.edu.cn',
                       '/users/sign_in', '/login?')
        is_login_redir = any(k in loc for k in login_marks)
        is_login_final = any(k in final_low for k in login_marks)
        if code == 200:
            ok = not is_login_final and not is_login_redir and not _looks_like_login_page(text)
        elif code in (301, 302, 303, 307, 308):
            # EAMS5 的 /for-std/course-table 在已登录状态下会 302 到 /course-table/info/<studentId>
            ok = ('/course-table/info/' in loc) and not is_login_redir
        else:
            ok = False
        if ok:
            # 吸收服务端顺手续期的 SESSION / WebVPN Cookie 并滑动续期 session_at
            with self.lock:
                changed = False
                new_sess = self._extract_cookie_from_jar(jar, 'SESSION')
                if not new_sess:
                    sc_hdr = str(resp.get('Set-Cookie') or resp.get('set-cookie') or '')
                    m_s = re.search(r'(?:^|[,;\s])SESSION=([^;,\s]+)', sc_hdr)
                    if m_s:
                        new_sess = m_s.group(1)
                if new_sess:
                    self._merge_session_cookie(new_sess)
                    changed = True
                if self.use_webvpn:
                    new_vpn = self._cookie_str_from_jar(jar, 'webvpn.hfut.edu.cn')
                    if new_vpn:
                        self.webvpn_cookie = new_vpn
                        changed = True
                now = self._clock()
                self.session_at = now
                if changed or (now - self._last_save_at) > 300:
                    self._last_save_at = now
                    self._save_cache()
        else:
            self._invalidate_session()
        return ok

    def _session_valid(self) -> bool:
        if self.session_at <= 0 or (self._clock() - self.session_at) >= SESSION_TTL_SEC:
            return False
        if self.use_webvpn:
            return bool(self.webvpn_cookie)
        return bool(self.session_cookie)

    def _merge_session_cookie(self, new_sess: str) -> None:
        """更新 SESSION 值但保留 SRVID 等同域粘性负载 Cookie。"""
        if not new_sess:
            return
        seen: dict[str, str] = {}
        if self.session_cookie:
            if '=' in self.session_cookie:
                for part in self.session_cookie.split(';'):
                    if '=' in part:
                        k, v = part.strip().split('=', 1)
                        if k:
                            seen[k.strip()] = v.strip()
            else:
                seen['SESSION'] = self.session_cookie
        seen['SESSION'] = new_sess
        self.session_cookie = '; '.join(f'{k}={v}' for k, v in seen.items() if v)

    # ------------------------------------------------------------ CAS 登录

    def _extract_cookie_from_jar(self, jar, name: str) -> str:
        for c in jar:
            if c.name == name and c.value:
                return c.value
        return ''

    def _cookie_str_from_jar(self, jar, host_contains: str = '') -> str:
        pairs = []
        for c in jar:
            if host_contains and host_contains not in (c.domain or ''):
                continue
            pairs.append(f'{c.name}={c.value}')
        return '; '.join(pairs)

    def _cookie_str_for_host(self, jar, host: str) -> str:
        """按 RFC 域名后缀匹配（兼容 Domain=.ahu.edu.cn 与主机级 one.ahu.edu.cn），同名 Cookie 主机级优先。"""
        h = str(host or '').strip().lower()
        seen: dict[str, str] = {}
        host_only: dict[str, str] = {}
        for c in jar:
            raw = str(c.domain or '').strip().lower()
            dom = raw.lstrip('.')
            if dom and not (h == dom or h.endswith('.' + dom)):
                continue
            if raw.startswith('.'):
                seen.setdefault(c.name, c.value)
            else:
                host_only[c.name] = c.value
        seen.update(host_only)
        return '; '.join(f'{k}={v}' for k, v in seen.items() if v)

    def _extract_tgc(self, jar, headers: dict | None = None) -> str:
        tgc = self._extract_cookie_from_jar(jar, 'TGC')
        if tgc:
            return tgc
        if headers:
            sc = str(headers.get('Set-Cookie') or headers.get('set-cookie') or '')
            m = re.search(r'(?:^|[,;\s])TGC=([^;,\s]+)', sc)
            if m:
                return m.group(1)
        return ''

    def _exchange_ticket_for_session(self, loc: str, jar, username: str = '',
                                     new_tgc: str = '') -> dict:
        """用 CAS 下发的 ticket 换取教务 SESSION（直连与 WebVPN 共用）。"""
        follow_opener, follow_jar = self._make_opener(follow_redirects=True)
        if self.use_webvpn and jar is not None:
            for c in jar:
                follow_jar.set_cookie(c)
        try:
            self._http(follow_opener, 'GET', loc)
        except Exception as e:
            hint = '；如在校外请先打开「校外 WebVPN」开关' if not self.use_webvpn else ''
            return {'ok': False, 'error': f'教务系统连接失败：{e}{hint}'}

        if self.use_webvpn:
            vpn_ck = self._cookie_str_from_jar(follow_jar, 'webvpn.hfut.edu.cn')
            if vpn_ck:
                self.webvpn_cookie = vpn_ck
            sso_via_vpn = f'{self._base_url(True)}/neusoft-sso/login'
            try:
                self._http(follow_opener, 'GET', sso_via_vpn)
            except Exception as e:
                return {'ok': False, 'error': f'通过 WebVPN 进入教务失败：{e}'}
            refreshed_vpn = self._cookie_str_from_jar(follow_jar, 'webvpn.hfut.edu.cn')
            if refreshed_vpn:
                self.webvpn_cookie = refreshed_vpn

        jw_cookies = self._cookie_str_from_jar(follow_jar, 'jxglstu.hfut.edu.cn')
        sess = self._extract_cookie_from_jar(follow_jar, 'SESSION')
        if not jw_cookies and not sess and not (self.use_webvpn and self.webvpn_cookie):
            hint = '（如在校外请开启「校外 WebVPN」开关）' if not self.use_webvpn else ''
            return {'ok': False, 'error': f'未获取到教务会话凭据{hint}'}

        if self.username and username and self.username != username:
            core.log('[教务] 检测到切换学号，已清理旧账号缓存')
            self._reset_user_data()
        if jw_cookies:
            self.session_cookie = jw_cookies
        elif sess:
            self._merge_session_cookie(sess)
        if new_tgc:
            self.cas_tgc = new_tgc
        if username:
            self.username = username
        now = self._clock()
        self.session_at = now
        self._last_probe_ok = True
        self._last_probe_at = now
        self._last_save_at = now
        self._save_cache()
        return {'ok': True, 'studentId': self.student_id, 'useWebvpn': self.use_webvpn}

    def refresh_via_tgc(self, use_webvpn: bool | None = None) -> dict:
        """参考 HFUT-Schedule：携带持久化 CAS TGC 免密码、免图形验证码无感续签教务 SESSION。"""
        with self.lock:
            if use_webvpn is not None:
                self.set_use_webvpn(bool(use_webvpn))
            tgc = str(self.cas_tgc or '').strip()
            if not tgc:
                return {'ok': False, 'error': '缺少 CAS TGC'}
            service_url = WEBVPN_CAS_SERVICE if self.use_webvpn else f'{JXGLSTU_BASE}/neusoft-sso/login'
            # cas.hfut.edu.cn 校内外均直连可达，优先直连 CAS 换票（实现校内↔校外同一 TGC 通吃）；
            # WebVPN 模式下若直连未命中，再试一次 WebVPN 代理下的 CAS。
            candidates = [CAS_ORIGIN]
            if self.use_webvpn:
                candidates.append(webvpn.to_webvpn('http://cas.hfut.edu.cn').rstrip('/'))

            saw_200 = False
            last_err = ''
            for cas_base in candidates:
                via_vpn_proxy = (cas_base != CAS_ORIGIN)
                opener, jar = self._make_opener(follow_redirects=False)
                cookie_parts = [f'TGC={tgc}']
                if via_vpn_proxy:
                    if not self.webvpn_cookie:
                        try:
                            self._http(opener, 'GET', f'{webvpn.WEBVPN_ORIGIN}/login', timeout=10)
                        except Exception:                    # noqa: BLE001
                            pass
                        seed_vpn = self._cookie_str_from_jar(jar, 'webvpn.hfut.edu.cn')
                        if seed_vpn:
                            cookie_parts.append(seed_vpn)
                    else:
                        cookie_parts.append(self.webvpn_cookie)
                cas_url = f'{cas_base}/cas/login?service=' + urllib.parse.quote(service_url, safe='')
                try:
                    code, hdrs, _body, _ = self._http(
                        opener, 'GET', cas_url,
                        headers={'Cookie': '; '.join(p for p in cookie_parts if p)},
                        timeout=12,
                    )
                except Exception as e:                       # noqa: BLE001
                    last_err = f'TGC 续签网络异常：{e}'
                    continue

                loc = hdrs.get('Location') or hdrs.get('location') or ''
                if loc.startswith('/'):
                    loc = f'{webvpn.WEBVPN_ORIGIN}{loc}' if via_vpn_proxy else f'{CAS_ORIGIN}{loc}'
                if code in (301, 302, 303) and 'ticket=' in loc:
                    new_tgc = self._extract_tgc(jar, hdrs)
                    res = self._exchange_ticket_for_session(loc, jar, new_tgc=new_tgc)
                    if res.get('ok'):
                        res['via'] = 'tgc'
                        core.log(f'[教务] 已通过 CAS TGC 免验证码续签会话（webvpn={self.use_webvpn}）')
                    return res
                if code == 200:
                    saw_200 = True
                    last_err = 'CAS TGC 已过期'
                else:
                    last_err = f'CAS TGC 未返回票据（HTTP {code}）'

            if saw_200:
                # 服务端明确返回登录页，说明 TGC 本身已失效，清空以免反复空试
                self.cas_tgc = ''
                self._save_cache()
                return {'ok': False, 'tgcExpired': True, 'error': 'CAS TGC 已过期'}
            return {'ok': False, 'networkError': '网络异常' in last_err, 'error': last_err or 'CAS TGC 续签失败'}

    def login(self, username: str = '', password: str = '',
              captcha: str = '', use_webvpn: bool | None = None,
              force: bool = False) -> dict:
        """登录教务并换取教务 SESSION Cookie。

        安大（SCHOOL == 'ahu'）：本站账号登录，见 _login_ahu。
        合工大：优先尝试持久化 CAS TGC 免密免验证码续签；TGC 缺失或过期时走标准 AES+CAS 登录，密码用 AES-128-ECB + LOGIN_FLAVORING 加密，
        若 CAS 要求图形验证码且未提供 captcha，返回
        {'ok': False, 'needCaptcha': True, 'captchaImage': 'data:image/jpeg;base64,...'}。
        """
        with self.lock:
            if self.school == 'none':
                return {'ok': False, 'disabled': True, 'error': '当前为免教务模式，未启用校内教务登录'}
            if self.school == 'ahu':
                return self._login_ahu(username=username, password=password,
                                       captcha=captcha, force=force)
            if use_webvpn is not None:
                self.set_use_webvpn(bool(use_webvpn))
            elif not captcha:
                # 未显式指定通道时，自动探测校园网直连 vs 校外 WebVPN
                self.detect_channel()
            if not force and not captcha and self._session_valid():
                return {'ok': True, 'cached': True, 'studentId': self.student_id, 'useWebvpn': self.use_webvpn}

            # 同一账号且非手填验证码时，先用保存的 CAS TGC 尝试零验证码续签
            same_user = (not username) or (not self.username) or (username == self.username)
            if not captcha and same_user and self.cas_tgc:
                tgc_res = self.refresh_via_tgc()
                if tgc_res.get('ok'):
                    return tgc_res

            if (not username or not password) and self._get_credentials:
                u, p = self._get_credentials()
                username = username or u
                password = password or p
            if not username or not password:
                return {'ok': False, 'needCreds': True, 'error': '请先填写工大学号与统一认证密码'}

            service_url = WEBVPN_CAS_SERVICE if self.use_webvpn else f'{JXGLSTU_BASE}/neusoft-sso/login'
            # 校外 WebVPN 必须走 WebVPN 代理后的 CAS 地址，才能把 TGC 与 wengine_vpn_ticket 种在同一会话里
            cas_base = (
                webvpn.to_webvpn('http://cas.hfut.edu.cn').rstrip('/')
                if self.use_webvpn else CAS_ORIGIN
            )

            # 如果用户正在提交上一步返回的图形验证码，复用同一 CAS 会话与 LOGIN_FLAVORING
            if captcha and self._pending_cas and self._pending_cas.get('service') == service_url:
                opener = self._pending_cas['opener']
                jar = self._pending_cas['jar']
                flavoring = self._pending_cas['flavoring']
                execution = self._pending_cas['execution']
                cas_base = self._pending_cas.get('cas_base') or cas_base
                self._pending_cas = None
            else:
                opener, jar = self._make_opener(follow_redirects=False)
                if self.use_webvpn:
                    # 先访问 WebVPN 登录页拿初始 wengine_vpn_ticketwebvpn_hfut_edu_cn
                    self._http(opener, 'GET', f'{webvpn.WEBVPN_ORIGIN}/login')
                # 1. checkInitParams -> LOGIN_FLAVORING + vercode 开关
                code1, _, body1, _ = self._http(
                    opener, 'GET', f'{cas_base}/cas/checkInitParams',
                    headers={'Accept': 'application/json, */*'},
                )
                if code1 == 0:
                    return {'ok': False, 'error': '无法连接统一身份认证 cas.hfut.edu.cn'}
                flavoring = self._extract_cookie_from_jar(jar, 'LOGIN_FLAVORING')
                need_vercode = False
                try:
                    init_obj = json.loads(body1.decode('utf-8', 'replace'))
                    need_vercode = bool(init_obj.get('vercode'))
                except ValueError:
                    pass

                # 2. GET /cas/login?service=... -> execution + JSESSIONID
                cas_login_url = f'{cas_base}/cas/login?service=' + urllib.parse.quote(service_url, safe='')
                code2, _, body2, _ = self._http(opener, 'GET', cas_login_url)
                html2 = body2.decode('utf-8', 'replace')
                m_exec = (
                    re.search(r'name=["\']execution["\']\s+value=["\']([^"\']+)["\']', html2)
                    or re.search(r'value=["\']([^"\']+)["\']\s+name=["\']execution["\']', html2)
                )
                execution = m_exec.group(1) if m_exec else 'e1s1'

                if need_vercode and not captcha:
                    _, hdr_v, img_bytes, _ = self._http(
                        opener, 'GET', f'{cas_base}/cas/vercode?t={int(self._clock() * 1000)}',
                        headers={
                            'Referer': cas_login_url,
                            'Accept': 'image/avif,image/webp,image/apng,image/*,*/*;q=0.8',
                        },
                    )
                    ct_raw = ''
                    for hk, hv in hdr_v.items():
                        if hk.lower() == 'content-type':
                            ct_raw = hv
                            break
                    ct = (ct_raw.split(';')[0].strip() if ct_raw else '') or 'image/jpeg'
                    if not ct.startswith('image/'):
                        ct = 'image/jpeg'
                    b64 = base64.b64encode(img_bytes).decode('ascii') if img_bytes else ''
                    self._pending_cas = {
                        'opener': opener,
                        'jar': jar,
                        'flavoring': flavoring,
                        'execution': execution,
                        'service': service_url,
                        'cas_base': cas_base,
                    }
                    return {
                        'ok': False,
                        'needCaptcha': True,
                        'captchaImage': f'data:{ct};base64,{b64}' if b64 else '',
                        'error': '统一认证要求输入图形验证码' if b64 else '未能获取到图形验证码图片，请点击刷新重试',
                    }

            # 3. POST /cas/login（密码用 AES-128-ECB + LOGIN_FLAVORING 加密）
            enc_pwd = cc.aes_ecb_encrypt(password, flavoring) if len(flavoring) == 16 else password
            form = urllib.parse.urlencode({
                'username': username,
                'password': enc_pwd,
                'execution': execution,
                '_eventId': 'submit',
                'capcha': captcha or '',
            }).encode('utf-8')
            cas_post_url = f'{cas_base}/cas/login?service=' + urllib.parse.quote(service_url, safe='')
            code3, hdr3, body3, _ = self._http(
                opener, 'POST', cas_post_url,
                data=form,
                headers={'Content-Type': 'application/x-www-form-urlencoded'},
            )
            loc = hdr3.get('Location') or hdr3.get('location') or ''
            if loc.startswith('/'):
                loc = f'{webvpn.WEBVPN_ORIGIN}{loc}' if self.use_webvpn else f'{CAS_ORIGIN}{loc}'
            if code3 not in (301, 302, 303) or 'ticket=' not in loc:
                html3 = body3.decode('utf-8', 'replace')
                if '验证码' in html3:
                    return {'ok': False, 'error': '图形验证码错误，请重试'}
                if '密码' in html3 or '用户名' in html3:
                    return {'ok': False, 'error': '学号或统一认证密码错误'}
                return {'ok': False, 'error': f'统一认证未返回登录票据（HTTP {code3}）'}

            # 保存 CAS TGC（传给 _exchange_ticket_for_session，确保切换学号清旧数据后再写入新 TGC）
            tgc = self._extract_tgc(jar, hdr3)
            res = self._exchange_ticket_for_session(loc, jar, username=username, new_tgc=tgc)
            if res.get('ok'):
                core.log(f'[教务] CAS 登录成功（webvpn={self.use_webvpn}, has_tgc={bool(self.cas_tgc)}）')
            return res

    # ------------------------------------------------------------ UniApp 移动端 JWT 兜底通道

    def uniapp_login(self, username: str = '', password: str = '', force: bool = False) -> dict:
        """登录合工大教务移动端（jwglapp.hfut.edu.cn），免图形验证码获取长效 JWT。"""
        with self.lock:
            now = self._clock()
            if (not force and self.uniapp_jwt
                    and (now - self.uniapp_jwt_at) < UNIAPP_JWT_TTL_SEC):
                return {'ok': True, 'cached': True}
            if (not username or not password) and self._get_credentials:
                u, p = self._get_credentials()
                username = username or u
                password = password or p
            if not username or not password:
                return {'ok': False, 'error': '未保存学号密码'}
            try:
                enc_pwd = rsa_pkcs1_encrypt_b64(password)
            except Exception as e:                           # noqa: BLE001
                return {'ok': False, 'error': f'UniApp RSA 加密失败：{e}'}
            qs = urllib.parse.urlencode({
                'username': username,
                'password': enc_pwd,
                'appId': 'APP_ID',
                'deviceId': 'DEVICE_ID',
            })
            opener, _ = self._make_opener(follow_redirects=True)
            try:
                code, _, body, _ = self._http(
                    opener, 'POST', f'{UNIAPP_BASE}/token/password/passwordLogin?{qs}',
                    data=b'', timeout=18,
                )
            except Exception as e:                           # noqa: BLE001
                return {'ok': False, 'error': f'UniApp 连接失败：{e}'}
            text = body.decode('utf-8', 'replace') if body else ''
            try:
                obj = json.loads(text)
            except ValueError:
                return {'ok': False, 'error': f'UniApp 返回异常（HTTP {code}）'}
            jwt = str(((obj.get('data') or {}) if isinstance(obj, dict) else {}).get('idToken') or '').strip()
            if code == 200 and jwt:
                self.uniapp_jwt = jwt
                self.uniapp_jwt_at = now
                if not self.username and username:
                    self.username = username
                self._save_cache()
                core.log('[教务] UniApp 移动端 JWT 登录成功（免验证码兜底通道就绪）')
                return {'ok': True, 'cached': False}
            msg = str((obj.get('message') if isinstance(obj, dict) else '') or f'HTTP {code}')
            return {'ok': False, 'error': f'UniApp 登录失败：{msg}'}

    def _uniapp_get(self, path: str, _retry: bool = True) -> dict | None:
        """带自动续签 JWT 的 UniApp GET 请求；失败返回 None（绝不影响主链路报错语义）。"""
        if not self.uniapp_jwt or (self._clock() - self.uniapp_jwt_at) >= UNIAPP_JWT_TTL_SEC:
            lr = self.uniapp_login()
            if not lr.get('ok'):
                return None
        opener, _ = self._make_opener(follow_redirects=True)
        try:
            code, _, body, _ = self._http(
                opener, 'GET', f'{UNIAPP_BASE}{path}',
                headers={'Authorization': self.uniapp_jwt, 'Accept': 'application/json'},
                timeout=22,
            )
        except Exception:                                    # noqa: BLE001
            return None
        if code in (401, 403) and _retry:
            self.uniapp_jwt = ''
            self.uniapp_jwt_at = 0.0
            if self.uniapp_login(force=True).get('ok'):
                return self._uniapp_get(path, _retry=False)
            return None
        if code != 200 or not body:
            return None
        try:
            obj = json.loads(body.decode('utf-8', 'replace'))
            return obj if isinstance(obj, dict) else None
        except ValueError:
            return None

    def _fallback_timetable_uniapp(self, target_sem: int) -> dict | None:
        if self.school != 'hfut':
            return None
        obj = self._uniapp_get(f'/eams-micro-server/api/v1/lesson/student/course-table/{target_sem}')
        if not obj:
            return None
        courses, w1 = parse_uniapp_courses(obj)
        if not courses:
            return None
        is_browsing_other = (
            bool(self.courses)
            and target_sem != self.semester_id
            and target_sem != guess_current_semester_id()
        )
        if is_browsing_other:
            out = self.cached_payload(cached=False)
            out.update({
                'semesterId': target_sem,
                'semesterName': parse_semester(target_sem),
                'week1Monday': w1,
                'courses': courses,
                'browsingOtherSemester': True,
                'homeSemesterId': self.semester_id,
                'homeWeek1Monday': self.week1_monday,
                'homeCourses': list(self.courses),
                'via': 'uniapp',
            })
            core.log(f'[教务] UniApp 浏览非当前学期课表（sem={target_sem}, {len(courses)} 门，不覆盖当前学期缓存）')
            return out
        if w1:
            self.week1_monday = w1
        self.semester_id = target_sem
        if not any(int(s.get('id') or 0) == target_sem for s in self.semesters):
            self.semesters = recent_semesters(target_sem)
        self.courses = courses
        if self.layout_id <= 0:
            self.layout = infer_layout_from_courses(courses, DEFAULT_LAYOUT)
        self.updated_at = self._clock()
        self._save_cache()
        core.log(f'[教务] 已通过 UniApp 免验证码兜底同步课表（{len(courses)} 门）')
        out = self.cached_payload(cached=False)
        out['via'] = 'uniapp'
        return out

    def _fallback_exams_uniapp(self) -> dict | None:
        if self.school != 'hfut':
            return None
        obj = self._uniapp_get('/eams-micro-server/api/v1/exam/student/exam')
        if not obj or not isinstance(obj.get('data'), list):
            return None
        parsed = parse_uniapp_exams(obj)
        if not parsed and self.exams:
            return None
        self.exams = parsed
        self.exams_updated_at = self._clock()
        self._save_cache()
        core.log(f'[教务] 已通过 UniApp 免验证码兜底同步考试（{len(parsed)} 场）')
        return {'ok': True, 'cached': False, 'via': 'uniapp',
                'exams': refresh_exam_days(self.exams),
                'updatedAt': self.exams_updated_at}

    def _fallback_profile_uniapp(self) -> dict | None:
        if self.school != 'hfut':
            return None
        obj = self._uniapp_get('/eams-micro-server/api/v1/student/base-info')
        if not obj:
            return None
        parsed = parse_uniapp_profile(obj)
        if not parsed or not (parsed.get('name') or parsed.get('studentNo')):
            return None
        self.profile = parsed
        self.profile_updated_at = self._clock()
        self._save_cache()
        core.log('[教务] 已通过 UniApp 免验证码兜底同步学籍档案')
        return {'ok': True, 'cached': False, 'via': 'uniapp',
                'profile': dict(self.profile), 'updatedAt': self.profile_updated_at}

    # ------------------------------------------------------------ 安大本站账号登录

    def _login_ahu(self, username: str = '', password: str = '',
                   captcha: str = '', force: bool = False) -> dict:
        """安徽大学教务（jw.ahu.edu.cn）登录。

        与网页端 /student/login 的 main.js 完全一致：
          1. GET  /student/login       建会话（__pstsid__）
          2. GET  /student/login-salt  取本次登录的一次性盐
          3. 密码摘要 = SHA1(f'{salt}-{password}') 的小写十六进制
          4. POST /student/login       JSON {username, password, captchaToken}
          5. GET  /student/home        确认会话真的生效
        """
        if not force and not captcha and self._session_valid():
            return {'ok': True, 'cached': True, 'studentId': self.student_id,
                    'useWebvpn': False}
        if (not username or not password) and self._get_credentials:
            u, p = self._get_credentials()
            username = username or u
            password = password or p
        if not username or not password:
            return {'ok': False, 'needCreds': True, 'error': '请先填写安大学号与教务密码'}

        base = AHU_JW_BASE
        opener, jar = self._make_opener(follow_redirects=False)
        try:
            self._http(opener, 'GET', f'{base}/login')
            code_s, _, body_s, _ = self._http(opener, 'GET', f'{base}/login-salt')
        except Exception as e:                      # noqa: BLE001
            return {'ok': False, 'error': f'无法连接教务 jw.ahu.edu.cn：{e}'}
        salt = body_s.decode('utf-8', 'replace').strip()
        if code_s != 200 or not salt:
            return {'ok': False, 'error': f'未取到登录盐值（HTTP {code_s}）'}

        digest = hashlib.sha1(f'{salt}-{password}'.encode('utf-8')).hexdigest()
        captcha_token = captcha or ''
        res: dict = {}
        for round_i in range(3):
            payload = json.dumps({
                'username': username,
                'password': digest,
                'captchaToken': captcha_token,
            }).encode('utf-8')
            try:
                code_l, _, body_l, _ = self._http(
                    opener, 'POST', f'{base}/login', data=payload,
                    headers={
                        'Content-Type': 'application/json;charset=UTF-8',
                        'X-Requested-With': 'XMLHttpRequest',
                        'Referer': f'{base}/login',
                        'Origin': 'https://jw.ahu.edu.cn',
                    },
                )
            except Exception as e:                  # noqa: BLE001
                return {'ok': False, 'error': f'登录请求失败：{e}'}
            text = body_l.decode('utf-8', 'replace')
            try:
                res = json.loads(text)
            except ValueError:
                return {'ok': False, 'error': f'教务返回了非 JSON 响应（HTTP {code_l}）'}
            if res.get('result'):
                break
            # 风控要滑块：本地识别一次再重试，识别不可信就不硬提交
            if res.get('needCaptcha') and not captcha_token and round_i < 2:
                captcha_token = self._ahu_captcha_token(opener)
                if captcha_token:
                    continue
            break

        if not res.get('result'):
            msg = str(res.get('message') or '')
            if msg == 'login_first':
                return {'ok': False, 'error': '首次登录需先在教务网页端修改初始密码'}
            if msg == 'weak_password':
                return {'ok': False, 'error': '教务判定当前密码过弱，需先在网页端改密码'}
            if res.get('needCaptcha'):
                return {'ok': False, 'needCaptcha': True, 'captchaImage': '',
                        'error': '教务要求滑块人机识别，自动识别未通过：请在浏览器登录一次后重试'}
            if msg == '验证码错误':
                return {'ok': False, 'error': '教务验证码已失效，请重试'}
            return {'ok': False, 'error': msg or '学号或密码错误'}

        cookie_str = self._cookie_str_from_jar(jar, 'jw.ahu.edu.cn')
        sess = self._extract_cookie_from_jar(jar, 'SESSION')
        if sess and 'SESSION=' not in cookie_str:
            cookie_str = (cookie_str + '; ' if cookie_str else '') + f'SESSION={sess}'
        if not cookie_str:
            return {'ok': False, 'error': '未获取到教务会话凭据'}

        # 用跟随跳转的干净 opener 复核一次会话（/home 失效时会 302 回 /login）
        follow_opener, _follow_jar = self._make_opener(follow_redirects=True)
        try:
            code_h, _, body_h, final_h = self._http(
                follow_opener, 'GET', f'{base}/home', headers={'Cookie': cookie_str})
        except Exception as exc:                    # noqa: BLE001
            return {'ok': False, 'error': f'教务会话复核失败（网络异常：{exc}），请稍后重试'}
        if code_h == 0 or code_h >= 400:
            return {'ok': False, 'error': f'教务会话复核失败（HTTP {code_h}），请稍后重试'}
        if '/login' in (final_h or '') or _looks_like_login_page(
                body_h.decode('utf-8', 'replace')):
            return {'ok': False, 'error': '教务返回登录成功，但会话未生效，请稍后重试'}

        prev_sid = self._prev_student_id or self.student_id
        if self.username and username and self.username != username:
            core.log('[教务] 检测到切换学号，已清理旧账号缓存')
            self._reset_user_data()
            self._prev_student_id = ''
            self._pending_account_check = False
            self._qr_set_username = ''
        elif not self.username and prev_sid:
            # 上一会话无 username（如微信直扫）：强制下次读元数据比对 student_id 防串号，并保留新学号
            self._prev_student_id = prev_sid
            self._pending_account_check = True
            self._qr_set_username = username
            self.student_id = ''
            self.person_id = ''
            self.biz_type_id = ''
        elif self._pending_account_check:
            # 此前扫码留有待校验标记，改走账密登录时同步保留新学号避免被空值抹空
            self._qr_set_username = username
        self.username = username
        self.session_cookie = cookie_str
        self.webvpn_cookie = ''
        self.use_webvpn = False
        now = self._clock()
        self.session_at = now
        self._last_probe_ok = True
        self._last_probe_at = now
        self._save_cache()
        self.ahu_qr_cancel()
        core.log('[教务] 安大教务登录成功')
        return {'ok': True, 'studentId': self.student_id, 'useWebvpn': False}

    # ------------------------------------------------------------ 安大教务扫码登录
    # 通道 A（mode='cas'，默认主力）：智慧安大统一身份认证扫码（微信/钉钉）
    #   GET jw.ahu.edu.cn/student/sso/login -> one.ahu.edu.cn/cas/login
    #   -> 展示 adwmh.ahu.edu.cn/static/platelogin.html?uuid=...&service=...
    #   -> 后台轮询 one.ahu.edu.cn/cas/checkQrCodeScan?uuid=...
    #   -> 拿到 token 后 GET one.ahu.edu.cn/cas/qRCodeAction?service=...&token=...
    #   -> 自动拿教务 SESSION，并顺手用同 jar 的 CASTGC 同步登录安大校园卡（一码双登）。
    # 通道 B（mode='wechat'，备选）：教务系统自带微信开放平台扫码
    #   GET jw.ahu.edu.cn/student/login -> 扣 wechatAppId / wechatRedirectRri / wechatState
    #   -> 拉 open.weixin.qq.com/connect/qrconnect 二维码图
    #   -> 后台长轮询 lp.open.weixin.qq.com/connect/l/qrconnect
    #   -> 确认后回调 third-oauth/callback/wechat_open 拿教务 SESSION。

    def set_ahu_cas_hook(self, callback) -> None:
        """注册智慧安大 CAS 扫码成功回调，供 server 层顺手免密登录安大校园卡。"""
        self._on_ahu_cas_cookie = callback

    def set_ahu_card_ticket_hook(self, callback) -> None:
        """注册校园卡直连扫码回调：用 neusoftCas 签发的一次性 ticket 直接换取校园卡 token。"""
        self._on_ahu_card_ticket = callback

    def set_ahu_creds_clear_hook(self, callback) -> None:
        """注册安大保存账密清理回调：扫码切换到不同/未知学号时清理旧 jw-creds-ahu.json，防过期后静默切回旧号。"""
        self._on_clear_ahu_creds = callback

    def _clear_saved_ahu_creds_if_mismatch(self, new_username: str = '') -> None:
        """当扫码会话无法证明与本机保存的安大账密为同一学号时，清理旧账密避免过期重登串号。"""
        if self.school != 'ahu' or not callable(self._on_clear_ahu_creds):
            return
        saved_u, saved_p = '', ''
        if callable(self._get_credentials):
            try:
                saved_u, saved_p = self._get_credentials()
            except Exception:                     # noqa: BLE001
                saved_u, saved_p = '', ''
        saved_u = str(saved_u or '').strip()
        nu = str(new_username or '').strip()
        if (saved_u or saved_p) and (not nu or saved_u != nu):
            try:
                self._on_clear_ahu_creds()
            except Exception as exc:              # noqa: BLE001
                core.log(f'[教务] 清理旧安大凭据失败：{exc}')

    def ahu_qr_cancel(self) -> dict:
        """取消当前安大扫码会话并立即停止后台轮询线程。"""
        with self._qr_lock:
            self._qr_seq += 1
            ev = self._qr_cancel
            self._qr_cancel = None
            self._qr_state = {'status': 'idle'}
        if ev is not None:
            ev.set()
        return {'ok': True, 'status': 'idle'}

    def ahu_qr_poll(self) -> dict:
        """非阻塞读取当前安大扫码状态（< 1ms 返回）。"""
        with self._qr_lock:
            st = dict(self._qr_state)
            expires = float(st.get('expiresAt') or 0.0)
            if st.get('status') in ('waiting', 'scanned') and expires and self._clock() >= expires:
                st['status'] = 'expired'
                st['message'] = '二维码已过期，请点击刷新'
                self._qr_state = dict(st)
        st['ok'] = True
        return st

    def _set_qr_state(self, seq: int, **patch) -> bool:
        with self._qr_lock:
            if seq != self._qr_seq:
                return False
            self._qr_state.update(patch)
            return True

    def _qr_still_active(self, seq: int | None, cancel_ev: threading.Event | None) -> bool:
        if cancel_ev is not None and cancel_ev.is_set():
            return False
        with self._qr_lock:
            if seq is not None and seq != self._qr_seq:
                return False
        return self.school == 'ahu'

    def _commit_ahu_qr_session(self, cookie_str: str, cas_cookie: str = '',
                               seq: int | None = None,
                               cancel_ev: threading.Event | None = None,
                               known_username: str = '') -> dict:
        """复核扫码拿到的教务 SESSION 并写入本机缓存；若带 CASTGC 则顺手触发校园卡同步。"""
        if not self._qr_still_active(seq, cancel_ev):
            return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}
        base = AHU_JW_BASE
        follow_opener, _ = self._make_opener(follow_redirects=True)
        try:
            code_h, _, body_h, final_h = self._http(
                follow_opener, 'GET', f'{base}/home', headers={'Cookie': cookie_str})
        except Exception as exc:                  # noqa: BLE001
            return {'ok': False, 'error': f'教务会话复核失败（网络异常：{exc}）'}
        if code_h == 0 or code_h >= 400:
            return {'ok': False, 'error': f'教务会话复核失败（HTTP {code_h}）'}
        if '/login' in (final_h or '') or _looks_like_login_page(
                body_h.decode('utf-8', 'replace')):
            return {'ok': False, 'error': '扫码已完成但教务会话未生效，请重试'}

        # 触发校园卡同步之前必须再次确认会话未被取消且仍处于安大模式，避免污染 ycard.json
        if not self._qr_still_active(seq, cancel_ev):
            return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}

        card_synced = False
        card_sno = str(known_username or '').strip()
        card_name = ''
        if cas_cookie and callable(self._on_ahu_cas_cookie):
            try:
                cres = self._on_ahu_cas_cookie(cas_cookie) or {}
                if cres.get('loggedIn'):
                    card_synced = True
                    prof = cres.get('profile') or {}
                    card_sno = str(prof.get('sno') or '').strip()
                    card_name = str(prof.get('name') or '').strip()
            except Exception as exc:              # noqa: BLE001
                core.log(f'[教务] 智慧安大扫码后自动同步校园卡未成功（不影响教务）：{exc}')

        with self.lock:
            if not self._qr_still_active(seq, cancel_ev):
                return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}
            self._clear_saved_ahu_creds_if_mismatch(card_sno)
            prev_sid = self._prev_student_id or self.student_id
            if card_sno and self.username and self.username != card_sno:
                core.log('[教务] 扫码检测到切换学号，已清理旧账号缓存')
                self._reset_user_data()
                self._prev_student_id = ''
                self._pending_account_check = False
                self._qr_set_username = ''
            elif not (card_sno and self.username and self.username == card_sno):
                # 无法确认是否同账号（如旧会话无 username、或微信直扫拿不到 sno）：
                # 保留首个非空 prev_sid 并清掉元数据 ID，强制下次读课表页时比对 student_id 防串号
                if prev_sid:
                    self._prev_student_id = prev_sid
                self._pending_account_check = True
                self._qr_set_username = card_sno
                self.student_id = ''
                self.person_id = ''
                self.biz_type_id = ''
            if card_sno:
                self.username = card_sno
            self.session_cookie = cookie_str
            self.webvpn_cookie = ''
            self.use_webvpn = False
            now = self._clock()
            self.session_at = now
            self._last_probe_ok = True
            self._last_probe_at = now
            self._save_cache()

        core.log('[教务] 安大教务扫码登录成功' + ('（已一并同步校园卡）' if card_synced else ''))
        return {
            'ok': True,
            'cardSynced': card_synced,
            'username': card_sno,
            'name': card_name,
        }

    def ahu_qr_start(self, mode: str = 'cas', target: str = 'jw') -> dict:
        """发起安大教务/校园卡扫码会话。

        mode='cas'：智慧安大统一认证扫码（target='jw' 默认直登教务并顺带校园卡；
                   target='card' 直连校园卡 neusoftCas 保证拿卡票并顺带同步教务）。
        mode='wechat'：教务自带微信开放平台扫码。
        """
        if self.school != 'ahu':
            return {'ok': False, 'error': '仅安徽大学模式支持教务扫码登录'}
        m = 'wechat' if str(mode or '').strip().lower() == 'wechat' else 'cas'
        tgt = 'card' if (m == 'cas' and str(target or '').strip().lower() == 'card') else 'jw'
        with self._qr_lock:
            self._qr_seq += 1
            start_seq = self._qr_seq
            prev_ev = self._qr_cancel
            self._qr_cancel = None
            self._qr_state = {'status': 'starting', 'mode': m, 'target': tgt}
        if prev_ev is not None:
            prev_ev.set()
        if m == 'wechat':
            return self._ahu_qr_start_wechat(start_seq)
        return self._ahu_qr_start_cas(start_seq, target=tgt)

    def _ahu_qr_start_cas(self, start_seq: int, target: str = 'jw') -> dict:
        """通道 A：智慧安大 CAS 扫码（微信/钉钉均可，支持单机复制链接，一码双登）。"""
        opener, jar = self._make_opener(follow_redirects=False)
        if target == 'card':
            # 从校园卡页发起：直接走 ycard 的 neusoftCas 获取目标 service，确保不依赖 CASTGC 也能拿到校园卡票据
            target_q = urllib.parse.quote(AHU_YCARD_TARGET_URL, safe='')
            ycard_redirect = (
                AHU_YCARD_BASE + '/berserker-auth/cas/redirect/neusoftCas?targetUrl=' + target_q
            )
            service_url = (
                AHU_YCARD_BASE + '/berserker-auth/cas/login/neusoftCas?redirectUrl=' + target_q
            )
            cas_login_url = (
                'https://one.ahu.edu.cn/cas/login?service='
                + urllib.parse.quote(service_url, safe='')
            )
            try:
                cur = ycard_redirect
                for _ in range(6):
                    code, hdrs, _body, final = self._http(opener, 'GET', cur, timeout=12)
                    loc = hdrs.get('Location') or hdrs.get('location') or ''
                    if not loc or code // 100 != 3:
                        break
                    nxt = urllib.parse.urljoin(final, loc)
                    if 'one.ahu.edu.cn/cas/login' in nxt:
                        cas_login_url = nxt
                        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(nxt).query)
                        if qs.get('service') and qs['service'][0]:
                            service_url = qs['service'][0]
                        break
                    cur = nxt
                self._http(opener, 'GET', cas_login_url, timeout=12)
            except Exception as exc:              # noqa: BLE001
                return {'ok': False, 'error': f'无法连接智慧安大校园卡认证服务：{exc}'}
        else:
            service_url = f'{AHU_JW_BASE}/sso/login'
            cas_login_url = (
                'https://one.ahu.edu.cn/cas/login?service='
                + urllib.parse.quote(service_url, safe='')
            )
            try:
                code, hdrs, _body, _final = self._http(opener, 'GET', service_url, timeout=12)
                loc = hdrs.get('Location') or hdrs.get('location') or ''
                if code in (301, 302, 303, 307, 308) and 'one.ahu.edu.cn/cas/login' in loc:
                    cas_login_url = loc
                    qs = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)
                    if qs.get('service') and qs['service'][0]:
                        service_url = qs['service'][0]
                # 预热 CAS 会话 Cookie
                self._http(opener, 'GET', cas_login_url, timeout=12)
            except Exception as exc:              # noqa: BLE001
                return {'ok': False, 'error': f'无法连接智慧安大认证服务：{exc}'}

        qr_uuid = str(uuid.uuid4())
        qr_url = (
            'https://adwmh.ahu.edu.cn/static/platelogin.html?uuid='
            + urllib.parse.quote(qr_uuid, safe='')
            + '&service='
            + urllib.parse.quote(service_url, safe='')
        )
        try:
            qr_image = qrencode.encode_data_uri(qr_url, scale=6, border=4)
        except Exception as exc:                  # noqa: BLE001
            return {'ok': False, 'error': f'生成二维码失败：{exc}'}

        cancel_ev = threading.Event()
        now = self._clock()
        ttl = 180.0
        hint_msg = (
            '请使用微信或钉钉扫码（成功后自动登录校园卡与教务）'
            if target == 'card'
            else '请使用微信或钉钉扫码（成功后自动同步教务与校园卡）'
        )
        with self._qr_lock:
            if start_seq != self._qr_seq or self.school != 'ahu':
                return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}
            if self._qr_cancel is not None:
                self._qr_cancel.set()
            self._qr_cancel = cancel_ev
            self._qr_state = {
                'mode': 'cas',
                'target': target,
                'status': 'waiting',
                'qrImage': qr_image,
                'qrUrl': qr_url,
                'message': hint_msg,
                'cardSynced': False,
                'expiresAt': now + ttl,
            }

        th = threading.Thread(
            target=self._ahu_qr_worker_cas,
            args=(start_seq, cancel_ev, jar, qr_uuid, service_url, now + ttl, target),
            name=f'ahu-qr-cas-{start_seq}',
            daemon=True,
        )
        th.start()
        return {
            'ok': True,
            'mode': 'cas',
            'target': target,
            'status': 'waiting',
            'qrImage': qr_image,
            'qrUrl': qr_url,
            'message': hint_msg,
            'ttl': int(ttl),
        }

    def _ahu_qr_worker_cas(self, seq: int, cancel_ev: threading.Event,
                           jar: http.cookiejar.CookieJar, qr_uuid: str,
                           service_url: str, deadline: float,
                           target: str = 'jw') -> None:
        poll_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        check_url = (
            'https://one.ahu.edu.cn/cas/checkQrCodeScan?uuid='
            + urllib.parse.quote(qr_uuid, safe='')
            + '&jsonpcallback=cb'
        )
        token = ''
        while not cancel_ev.is_set():
            if self._clock() >= deadline:
                self._set_qr_state(seq, status='expired', message='二维码已过期，请点击刷新')
                return
            try:
                code, _h, body, _u = self._http(poll_opener, 'GET', check_url, timeout=10)
                if code == 200:
                    raw = body.decode('utf-8', 'replace').strip()
                    m = re.match(r'^cb\((.*)\)\s*;?$', raw, re.S)
                    val = (m.group(1) if m else raw).strip().strip('"\'')
                    if val and val != '-1' and val.lower() != 'null':
                        token = val
                        break
            except Exception:                     # noqa: BLE001
                pass
            cancel_ev.wait(2.0)

        if cancel_ev.is_set() or not token:
            return
        confirm_msg = '扫码已确认，正在登录安大校园卡…' if target == 'card' else '扫码已确认，正在登录安大教务…'
        if not self._set_qr_state(seq, status='confirming', message=confirm_msg):
            return

        action_url = (
            'https://one.ahu.edu.cn/cas/qRCodeAction?service='
            + urllib.parse.quote(service_url, safe='')
            + '&token='
            + urllib.parse.quote(token, safe='')
        )
        if target == 'card':
            # 直连校园卡：逐跳跟踪 qRCodeAction -> ycard/cas/login/neusoftCas?ticket=ST-* -> ycard/plat/?ticket=<SYN>
            nr_opener = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(jar),
                _NoRedirect(),
            )
            syn_ticket = ''
            cur = action_url
            try:
                for _ in range(14):
                    if not self._qr_still_active(seq, cancel_ev):
                        return
                    code, hdrs, _body, final = self._http(nr_opener, 'GET', cur, timeout=20)
                    m_cur = re.search(r'[?&]ticket=([^&#]+)', final)
                    if m_cur and _is_ahu_ycard_ticket_url(final):
                        syn_ticket = urllib.parse.unquote(m_cur.group(1))
                        break
                    loc = hdrs.get('Location') or hdrs.get('location') or ''
                    if not loc or code // 100 != 3:
                        break
                    nxt = urllib.parse.urljoin(final, loc)
                    m_nxt = re.search(r'[?&]ticket=([^&#]+)', nxt)
                    if m_nxt and _is_ahu_ycard_ticket_url(nxt):
                        syn_ticket = urllib.parse.unquote(m_nxt.group(1))
                        break
                    cur = nxt
            except Exception as exc:              # noqa: BLE001
                self._set_qr_state(seq, status='error', message=f'换取校园卡登录态失败：{exc}')
                return

            if not self._qr_still_active(seq, cancel_ev):
                return

            card_synced = False
            card_sno = ''
            if syn_ticket and callable(self._on_ahu_card_ticket):
                try:
                    yc_cookie = self._cookie_str_for_host(jar, 'ycard.ahu.edu.cn')
                    cres = self._on_ahu_card_ticket(syn_ticket, yc_cookie) or {}
                    if cres.get('loggedIn'):
                        card_synced = True
                        prof = cres.get('profile') or {}
                        card_sno = str(prof.get('sno') or '').strip()
                except Exception as exc:          # noqa: BLE001
                    core.log(f'[校园卡] 扫码票据换取令牌失败：{exc}')
            if not card_synced:
                # 兜底：若未直接抓到非 ST 票据但 jar 里已有 CASTGC，再走一次 cas_cookie 链路
                cas_cookie = self._cookie_str_for_host(jar, 'one.ahu.edu.cn')
                if cas_cookie and callable(self._on_ahu_cas_cookie):
                    try:
                        cres = self._on_ahu_cas_cookie(cas_cookie) or {}
                        if cres.get('loggedIn'):
                            card_synced = True
                            prof = cres.get('profile') or {}
                            card_sno = str(prof.get('sno') or '').strip()
                    except Exception as exc:      # noqa: BLE001
                        core.log(f'[校园卡] 扫码 CASTGC 兜底登录失败：{exc}')

            if not self._qr_still_active(seq, cancel_ev):
                return
            if not card_synced:
                self._set_qr_state(seq, status='error', message='未拿到校园卡登录票据，请点击刷新重试或改用账密登录')
                return

            # 校园卡已成功，顺手用同一 jar 的 CAS 会话尝试同步安大教务（失败不影响校园卡）
            jw_synced = False
            try:
                self._http(poll_opener, 'GET', f'{AHU_JW_BASE}/sso/login', timeout=15)
                jw_cookie = self._cookie_str_for_host(jar, 'jw.ahu.edu.cn')
                if jw_cookie:
                    jres = self._commit_ahu_qr_session(
                        jw_cookie, cas_cookie='', seq=seq, cancel_ev=cancel_ev,
                        known_username=card_sno,
                    )
                    if jres.get('ok'):
                        jw_synced = True
            except Exception as exc:              # noqa: BLE001
                core.log(f'[校园卡] 扫码顺手同步教务未成功（不影响校园卡）：{exc}')

            self._set_qr_state(
                seq,
                status='ok',
                cardSynced=True,
                jwSynced=jw_synced,
                username=card_sno,
                message='登录成功！校园卡与教务已同步就绪' if jw_synced else '安大校园卡登录成功',
            )
            return

        try:
            self._http(poll_opener, 'GET', action_url, timeout=20)
        except Exception as exc:                  # noqa: BLE001
            self._set_qr_state(seq, status='error', message=f'换取教务登录态失败：{exc}')
            return

        if not self._qr_still_active(seq, cancel_ev):
            return

        cookie_str = self._cookie_str_for_host(jar, 'jw.ahu.edu.cn')
        sess = self._extract_cookie_from_jar(jar, 'SESSION')
        if sess and 'SESSION=' not in cookie_str:
            cookie_str = (cookie_str + '; ' if cookie_str else '') + f'SESSION={sess}'
        cas_cookie = self._cookie_str_for_host(jar, 'one.ahu.edu.cn')
        if not cookie_str:
            self._set_qr_state(seq, status='error', message='智慧安大已完成认证，但未拿到教务会话，请重试')
            return

        res = self._commit_ahu_qr_session(cookie_str, cas_cookie=cas_cookie, seq=seq, cancel_ev=cancel_ev)
        if res.get('cancelled'):
            return
        if not res.get('ok'):
            self._set_qr_state(seq, status='error', message=res.get('error') or '登录复核失败')
            return
        synced = bool(res.get('cardSynced'))
        self._set_qr_state(
            seq,
            status='ok',
            cardSynced=synced,
            jwSynced=True,
            username=res.get('username') or '',
            message='登录成功！教务与校园卡已同步就绪' if synced else '安大教务登录成功',
        )

    def _ahu_qr_start_wechat(self, start_seq: int) -> dict:
        """通道 B：教务系统自带微信开放平台扫码（支持实时「已扫码」提示）。"""
        opener, jar = self._make_opener(follow_redirects=True)
        try:
            code, _h, body, _u = self._http(opener, 'GET', f'{AHU_JW_BASE}/login', timeout=15)
        except Exception as exc:                  # noqa: BLE001
            return {'ok': False, 'error': f'无法连接安大教务登录页：{exc}'}
        if code != 200:
            return {'ok': False, 'error': f'读取安大教务登录页失败（HTTP {code}）'}
        html = body.decode('utf-8', 'replace')
        m_app = re.search(r"wechatAppId\s*=\s*['\"]([^'\"]+)['\"]", html)
        m_red = re.search(r"wechatRedirectRri\s*=\s*['\"]([^'\"]+)['\"]", html)
        m_st = re.search(r"wechatState\s*=\s*['\"]([^'\"]+)['\"]", html)
        if not (m_app and m_red and m_st):
            return {'ok': False, 'error': '教务登录页未开放微信扫码入口，请改用「智慧安大扫码」'}
        app_id, redir_uri, wx_state = m_app.group(1), m_red.group(1), m_st.group(1)

        qr_page = (
            'https://open.weixin.qq.com/connect/qrconnect?appid='
            + urllib.parse.quote(app_id, safe='')
            + '&scope=snsapi_login&redirect_uri='
            + urllib.parse.quote(redir_uri, safe='')
            + '&state='
            + urllib.parse.quote(wx_state, safe='')
            + '&login_type=jssdk&self_redirect=default'
        )
        wx_opener, _ = self._make_opener(follow_redirects=True)
        try:
            c2, _h2, b2, _u2 = self._http(wx_opener, 'GET', qr_page, timeout=15)
            html2 = b2.decode('utf-8', 'replace')
            m_uuid = re.search(r'/connect/qrcode/([A-Za-z0-9_-]+)', html2)
            if c2 != 200 or not m_uuid:
                return {'ok': False, 'error': '获取微信登录二维码失败，请改用「智慧安大扫码」'}
            wx_uuid = m_uuid.group(1)
            c3, h3, img_bytes, _u3 = self._http(
                wx_opener, 'GET', f'https://open.weixin.qq.com/connect/qrcode/{wx_uuid}',
                headers={'Referer': qr_page}, timeout=15)
            if c3 != 200 or not img_bytes:
                return {'ok': False, 'error': f'下载微信二维码图片失败（HTTP {c3}）'}
        except Exception as exc:                  # noqa: BLE001
            return {'ok': False, 'error': f'连接微信开放平台失败：{exc}'}

        ctype = (h3.get('Content-Type') or h3.get('content-type') or 'image/jpeg').split(';', 1)[0].strip()
        if not ctype.startswith('image/'):
            ctype = 'image/jpeg'
        qr_image = f'data:{ctype};base64,' + base64.b64encode(img_bytes).decode('ascii')

        cancel_ev = threading.Event()
        now = self._clock()
        ttl = 240.0
        with self._qr_lock:
            if start_seq != self._qr_seq or self.school != 'ahu':
                return {'ok': False, 'cancelled': True, 'error': '扫码会话已取消'}
            if self._qr_cancel is not None:
                self._qr_cancel.set()
            self._qr_cancel = cancel_ev
            self._qr_state = {
                'mode': 'wechat',
                'status': 'waiting',
                'qrImage': qr_image,
                'qrUrl': '',
                'message': '请使用已绑定安大教务的微信扫一扫',
                'cardSynced': False,
                'expiresAt': now + ttl,
            }

        th = threading.Thread(
            target=self._ahu_qr_worker_wechat,
            args=(start_seq, cancel_ev, jar, wx_uuid, redir_uri, wx_state, now + ttl),
            name=f'ahu-qr-wx-{start_seq}',
            daemon=True,
        )
        th.start()
        return {
            'ok': True,
            'mode': 'wechat',
            'status': 'waiting',
            'qrImage': qr_image,
            'qrUrl': '',
            'message': '请使用已绑定安大教务的微信扫一扫',
            'ttl': int(ttl),
        }

    def _ahu_qr_worker_wechat(self, seq: int, cancel_ev: threading.Event,
                              jar: http.cookiejar.CookieJar, wx_uuid: str,
                              redir_uri: str, wx_state: str, deadline: float) -> None:
        wx_opener, _ = self._make_opener(follow_redirects=True)
        last_code = ''
        wx_code = ''
        consec_err = 0
        while not cancel_ev.is_set():
            if self._clock() >= deadline:
                self._set_qr_state(seq, status='expired', message='微信二维码已过期，请点击刷新')
                return
            lp_url = (
                'https://lp.open.weixin.qq.com/connect/l/qrconnect?uuid='
                + urllib.parse.quote(wx_uuid, safe='')
                + (f'&last={last_code}' if last_code else '')
                + f'&_={int(self._clock() * 1000)}'
            )
            try:
                c, _h, body, _u = self._http(wx_opener, 'GET', lp_url, timeout=28)
                if cancel_ev.is_set():
                    return
                if c == 200:
                    text = body.decode('utf-8', 'replace')
                    m_err = re.search(r'wx_errcode\s*=\s*(\d+)', text)
                    m_cd = re.search(r"wx_code\s*=\s*['\"]([^'\"]*)['\"]", text)
                    err = m_err.group(1) if m_err else ''
                    if err == '404':
                        consec_err = 0
                        last_code = '404'
                        self._set_qr_state(seq, status='scanned', message='已扫码，请在微信中点击「确认登录」')
                        continue
                    if err == '405' and m_cd and m_cd.group(1):
                        wx_code = m_cd.group(1)
                        break
                    if err == '403':
                        self._set_qr_state(seq, status='cancelled', message='已在微信取消本次登录')
                        return
                    if err == '402':
                        self._set_qr_state(seq, status='expired', message='微信二维码已过期，请点击刷新')
                        return
                    if err == '408':
                        consec_err = 0
                        continue
                # 非 200（如 429/502/503）或异常响应体：强制退避，禁止零延迟空转
                consec_err += 1
                if consec_err >= 8:
                    self._set_qr_state(seq, status='error', message='微信扫码服务响应异常，请点击刷新重试')
                    return
                cancel_ev.wait(2.0)
            except Exception:                     # noqa: BLE001
                consec_err += 1
                if consec_err >= 8:
                    self._set_qr_state(seq, status='error', message='微信扫码连接中断，请点击刷新重试')
                    return
                cancel_ev.wait(2.0)

        if cancel_ev.is_set() or not wx_code:
            return
        if not self._set_qr_state(seq, status='confirming', message='微信已确认，正在进入安大教务…'):
            return

        cb_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        sep = '&' if '?' in redir_uri else '?'
        cb_url = (
            f'{redir_uri}{sep}code={urllib.parse.quote(wx_code, safe="")}'
            f'&state={urllib.parse.quote(wx_state, safe="")}'
        )
        try:
            _c, _h, cb_body, cb_final = self._http(cb_opener, 'GET', cb_url, timeout=20)
            cb_text = cb_body.decode('utf-8', 'replace')
        except Exception as exc:                  # noqa: BLE001
            self._set_qr_state(seq, status='error', message=f'微信登录回调失败：{exc}')
            return

        if not self._qr_still_active(seq, cancel_ev):
            return

        if ('bind' in (cb_final or '').lower()) or ('绑定' in cb_text and '/home' not in (cb_final or '')):
            self._set_qr_state(
                seq, status='error',
                message='该微信尚未绑定安大教务账号，请改用「智慧安大扫码」或先在教务网页端绑定微信',
            )
            return

        cookie_str = self._cookie_str_from_jar(jar, 'jw.ahu.edu.cn')
        sess = self._extract_cookie_from_jar(jar, 'SESSION')
        if sess and 'SESSION=' not in cookie_str:
            cookie_str = (cookie_str + '; ' if cookie_str else '') + f'SESSION={sess}'
        if not cookie_str:
            self._set_qr_state(seq, status='error', message='未获取到安大教务登录态，请重试或改用「智慧安大扫码」')
            return

        res = self._commit_ahu_qr_session(cookie_str, seq=seq, cancel_ev=cancel_ev)
        if res.get('cancelled'):
            return
        if not res.get('ok'):
            self._set_qr_state(seq, status='error', message=res.get('error') or '登录复核失败')
            return
        self._set_qr_state(seq, status='ok', cardSynced=False, message='安大教务登录成功')

    # ------------------------------------------------------------ 安大滑块识别

    def _ahu_captcha_token(self, opener, tries: int = 5) -> str:
        """安大教务风控滑块：取图 -> 本地拟合缺口 -> 回传校验 -> 拿 captchaToken。

        识别不可信（形状太小、残差过大、次优分不开、与描边互不印证）就直接换一张，
        绝不硬提交。全部失败返回空串，由上层提示人工处理。
        """
        for _ in range(max(1, tries)):
            client_id = str(uuid.uuid4())
            data = json.dumps({
                'ts': int(self._clock() * 1000),
                'clientId': client_id,
            }).encode('utf-8')
            try:
                code, _, body, _ = self._http(
                    opener, 'POST', f'{AHU_JW_BASE}/login-captcha', data=data,
                    headers={
                        'Content-Type': 'application/json;charset=UTF-8',
                        'X-Requested-With': 'XMLHttpRequest',
                        'Referer': f'{AHU_JW_BASE}/login',
                        'Origin': 'https://jw.ahu.edu.cn',
                    },
                )
            except Exception as e:                  # noqa: BLE001
                core.log(f'[教务] 取滑块失败：{e}')
                return ''
            if code != 200:
                continue
            try:
                cap = json.loads(body.decode('utf-8', 'replace'))
            except ValueError:
                continue
            if str(cap.get('code')) != '0000':
                core.log(f"[教务] 滑块接口返回 {cap.get('code')} {cap.get('message')}")
                continue
            sol = jwcaptcha.solve_b64(cap.get('originalImageBase64') or '',
                                      cap.get('jigsawImageBase64') or '')
            if not sol:
                core.log('[教务] 滑块识别不可信，换一张')
                continue
            check_payload = json.dumps({
                'point': {'x': int(sol['x']), 'y': 5},
                'token': cap.get('token') or '',
                'ts': int(self._clock() * 1000),
                'clientId': client_id,
            }).encode('utf-8')
            try:
                code2, _, body2, _ = self._http(
                    opener, 'POST', f'{AHU_JW_BASE}/login-captcha-check',
                    data=check_payload,
                    headers={
                        'Content-Type': 'application/json;charset=UTF-8',
                        'X-Requested-With': 'XMLHttpRequest',
                        'Referer': f'{AHU_JW_BASE}/login',
                        'Origin': 'https://jw.ahu.edu.cn',
                    },
                )
            except Exception as e:                  # noqa: BLE001
                core.log(f'[教务] 滑块校验请求失败：{e}')
                continue
            try:
                chk = json.loads(body2.decode('utf-8', 'replace'))
            except ValueError:
                continue
            if str(chk.get('code')) == '0000':
                core.log(f"[教务] 滑块识别通过（依据 {sol.get('by')}，x={sol['x']}，"
                         f"残差 {sol.get('residual')}）")
                return str(cap.get('token') or '')
            core.log(f"[教务] 滑块校验未通过：{chk.get('code')} {chk.get('message')}")
        return ''

    # ------------------------------------------------------------ 课表四步链路

    def _jw_request(self, method: str, path: str,
                    data: bytes | None = None,
                    headers: dict | None = None,
                    follow_redirects: bool = True,
                    _retry: bool = True) -> tuple[int, dict, bytes, str]:
        if not self._session_valid():
            res = self.login()
            if not res.get('ok'):
                raise JwError(res.get('error') or '教务登录失败')
        opener, _ = self._make_opener(follow_redirects=follow_redirects)
        url = f'{self._base_url()}{path}'
        hdrs = {'Cookie': self._cookie_header(), **(headers or {})}
        code, resp_hdrs, body, final_url = self._http(opener, method, url, data=data, headers=hdrs)
        # 成功请求即滑动续期：只要还在用，就别因为时间到了把人踢回登录页
        if code == 200 and 'cas.hfut.edu.cn' not in (final_url or '') \
                and '/student/login' not in (final_url or ''):
            now = self._clock()
            self.session_at = now
            self._last_probe_ok = True
            self._last_probe_at = now
            if (now - self._last_save_at) > 300:
                self._last_save_at = now
                with self.lock:
                    self._save_cache()
        # 检测到被踢回 CAS / 教务登录页且允许重试 -> 刷新 SESSION 后重来一次
        loc = resp_hdrs.get('Location') or resp_hdrs.get('location') or ''
        if _retry and ('cas.hfut.edu.cn' in loc or 'cas.hfut.edu.cn' in final_url
                       or '/student/login' in loc or '/student/login' in final_url
                       or code in (401, 403)):
            res = self.login(force=True)
            if res.get('ok'):
                return self._jw_request(method, path, data=data, headers=headers,
                                        follow_redirects=follow_redirects, _retry=False)
            # 自动重登失败（没有保存账号密码）：清掉失效会话，让前端提示重新认证
            self._invalidate_session()
        return code, resp_hdrs, body, final_url

    def _ensure_student_meta(self) -> tuple[str, str]:
        """步① 跟随中间跳转并在 302 Location 剥 studentId；步② 解析 info 页拿 bizTypeId / timeTableLayoutId / 学期。"""
        if self.school == 'ahu':
            return self._ensure_student_meta_ahu()
        if not self.student_id:
            cur_path = '/for-std/course-table'
            cur_url = f'{self._base_url()}{cur_path}'
            last_code = 0
            last_loc = ''
            opener, jar = self._make_opener(follow_redirects=False)
            for hop in range(8):
                hdrs = {'Cookie': self._cookie_header()}
                code, resp_hdrs, body, final_url = self._http(opener, 'GET', cur_url, headers=hdrs)
                last_code = code
                # 吸收这一跳新种下的 SESSION / webvpn cookie（保留 SRVID 粘性节点）
                new_sess = self._extract_cookie_from_jar(jar, 'SESSION')
                if new_sess:
                    self._merge_session_cookie(new_sess)
                if self.use_webvpn:
                    new_vpn = self._cookie_str_from_jar(jar, 'webvpn.hfut.edu.cn')
                    if new_vpn:
                        self.webvpn_cookie = new_vpn

                loc = resp_hdrs.get('Location') or resp_hdrs.get('location') or ''
                last_loc = loc or final_url or cur_url
                for cand in (loc, final_url, body.decode('utf-8', 'replace')):
                    m = re.search(r'/course-table/info/(\d+)', cand or '')
                    if m:
                        self.student_id = m.group(1)
                        break
                if self.student_id:
                    break
                if code in (301, 302, 303, 307, 308) and loc:
                    cur_url = urllib.parse.urljoin(cur_url, loc)
                    continue
                break

            if not self.student_id:
                if '/eams5-student/login' in last_loc or '/cas/login' in last_loc \
                        or '/student/login' in last_loc:
                    # 旧会话已失效，清掉缓存以便下次直接走重新登录
                    self.session_cookie = ''
                    self._invalidate_session()
                    raise JwError('教务会话已过期或未生效，请再点一次「同步课表」重新认证')
                safe_loc = re.sub(r'ticket=[^&\s]+', 'ticket=***', last_loc)[:90]
                raise JwError(f'未能解析教务 studentId（HTTP {last_code} -> {safe_loc}）')

        if not self.biz_type_id or not self.layout_id:
            code2, _, body2, _ = self._jw_request(
                'GET', f'/for-std/course-table/info/{self.student_id}',
            )
            html = body2.decode('utf-8', 'replace')
            m_biz = re.search(r'bizTypeId\s*[:=]\s*["\']?(\d+)', html)
            if m_biz:
                self.biz_type_id = m_biz.group(1)
            elif not self.biz_type_id:
                self.biz_type_id = '2'
            m_lay = re.search(r'timeTableLayoutId\s*[:=]\s*["\']?(\d+)', html)
            if m_lay:
                self.layout_id = int(m_lay.group(1))
            # 顺手尝试抠页面里的学期选项（合工大学期代号为 3~4 位且以 4 结尾）
            found_sems = re.findall(
                r'<option[^>]*value=["\'](\d{3,4})["\'][^>]*>([^<]+)</option>', html)
            if found_sems:
                parsed = []
                for sid_s, label in found_sems:
                    name = label.strip()
                    if sid_s.isdigit() and sid_s.endswith('4') and name:
                        parsed.append({'id': int(sid_s), 'name': name})
                if parsed:
                    self.semesters = parsed
                    # 页面默认选中的那个就是当前学期；没有 selected 时取列表首项
                    m_sel = (
                        re.search(r'<option[^>]*selected[^>]*value=["\'](\d{3,4})["\']', html)
                        or re.search(r'<option[^>]*value=["\'](\d{3,4})["\'][^>]*selected', html)
                    )
                    cur = m_sel.group(1) if m_sel else str(parsed[0]['id'])
                    hit = next((s for s in parsed if str(s['id']) == cur), parsed[0])
                    if not self.courses or int(hit['id']) == self.semester_id:
                        self.semester_id = int(hit['id'])
                        self.semester_name = hit['name']
            if code2 >= 400 and not self.biz_type_id:
                raise JwError(f'读取课表信息页失败（HTTP {code2}）')
        return self.student_id, self.biz_type_id

    def _ensure_student_meta_ahu(self, refresh_semesters: bool = False) -> tuple[str, str]:
        """安大 EAMS：课表页不跳 info 页，直接读页面内嵌变量拿 studentId/personId/学期/作息。"""
        has_meta = bool(self.student_id and self.person_id and self.biz_type_id and self.semesters)
        if has_meta and not refresh_semesters:
            return self.student_id, self.biz_type_id
        try:
            code, _, body, _ = self._jw_request('GET', '/for-std/course-table')
        except Exception:                         # noqa: BLE001
            if has_meta:
                return self.student_id, self.biz_type_id
            raise
        html = body.decode('utf-8', 'replace')
        if _looks_like_login_page(html):
            self._invalidate_session()
            raise JwError('教务会话已过期或未生效，请再点一次「同步课表」重新认证')

        m_ids = re.search(r'var\s+studentIds\s*=\s*\[([^\]]*)\]', html)
        ids = re.findall(r'\d+', m_ids.group(1)) if m_ids else []
        m_pid = re.search(r'var\s+personId\s*=\s*(\d+)', html)
        new_pid = m_pid.group(1) if m_pid else ''
        new_sid = ids[0] if ids else new_pid
        consumed_pending = False
        if self._pending_account_check:
            consumed_pending = True
            prev_sid = self._prev_student_id
            keep_username = self._qr_set_username
            self._pending_account_check = False
            self._prev_student_id = ''
            self._qr_set_username = ''
            if prev_sid and new_sid and prev_sid != new_sid:
                core.log('[教务] 扫码检测到切换安大账号，已清理旧账号缓存')
                self._reset_user_data()
                self._clear_saved_ahu_creds_if_mismatch(keep_username)
                if keep_username:
                    self.username = keep_username
        if new_pid:
            self.person_id = new_pid
        if new_sid:
            self.student_id = new_sid
        if not self.student_id:
            if code >= 400:
                raise JwError(f'读取课表页失败（HTTP {code}）')
            raise JwError('未能解析安大教务 studentId（课表页结构可能已改版）')

        m_biz = re.search(r'bizTypeId\s*[:=]\s*["\']?(\d+)', html)
        if m_biz:
            self.biz_type_id = m_biz.group(1)
        elif not self.biz_type_id:
            self.biz_type_id = '2'
        m_lay = re.search(r'timeTableLayoutId\s*[:=]\s*["\']?(\d+)', html)
        if m_lay:
            self.layout_id = int(m_lay.group(1))
        self._parse_semesters_ahu(html)
        if consumed_pending:
            self._save_cache()
        return self.student_id, self.biz_type_id

    def _parse_semesters_ahu(self, html: str) -> None:
        """从安大课表页解出学期列表（名/代号/开学日）与当前学期。"""
        m = re.search(
            r'var\s+semesters\s*=\s*JSON\.parse\(\s*([\'"])(.+?)\1\s*\)',
            html, re.S)
        parsed: list[dict] = []
        if m:
            raw = m.group(2)
            try:
                # 页面把 JSON 又转义了一层（\" → "），先还原再交给 json
                if '\\"' in raw:
                    raw = raw.replace('\\\\', '\x00').replace('\\"', '"').replace('\\\'', "'")
                    raw = raw.replace('\x00', '\\')
                arr = json.loads(raw)
            except ValueError:
                arr = []
            for s in (arr if isinstance(arr, list) else []):
                if not isinstance(s, dict) or s.get('id') is None:
                    continue
                name = str(s.get('nameZh') or s.get('name') or '').strip()
                item = {'id': int(s['id']), 'name': name or str(s['id'])}
                if s.get('code'):
                    item['code'] = str(s['code'])
                start = str(s.get('startDate') or '')
                if len(start) >= 10:
                    item['startDate'] = start[:10]
                parsed.append(item)
        if parsed:
            self.semesters = parsed

        # 当前学期：currentSemester 是 Joda 序列化大对象，用 code/name 去学期表里对
        idx = html.find('currentSemester = {')
        if idx >= 0:
            seg = html[idx: idx + 8000]
            m_code = re.search(r'["\']code["\']\s*:\s*["\']([^"\']*)["\']', seg)
            m_name = re.search(r'["\']name["\']\s*:\s*["\']([^"\']*)["\']', seg)
            code_s = m_code.group(1) if m_code else ''
            name_s = m_name.group(1) if m_name else ''
            hit = next((s for s in (self.semesters or [])
                        if (code_s and str(s.get('code') or '') == code_s)
                        or (name_s and s.get('name') == name_s)), None)
            if hit:
                for s_item in (self.semesters or []):
                    s_item.pop('current', None)
                hit['current'] = True
                if not self.courses or int(hit['id']) == self.semester_id:
                    self.semester_id = int(hit['id'])
                    self.semester_name = str(hit.get('name') or '')
                    if hit.get('startDate'):
                        self.week1_monday = str(hit['startDate'])

    def fetch_layout(self, layout_id: int | None = None) -> list[dict]:
        """拉取分校区作息时间（ws/schedule-table/timetable-layout）。"""
        lid = int(layout_id or self.layout_id or 0)
        if lid <= 0:
            return list(self.layout or DEFAULT_LAYOUT)
        payload = json.dumps({'timeTableLayoutId': lid}).encode('utf-8')
        try:
            code, _, body, _ = self._jw_request(
                'POST', '/ws/schedule-table/timetable-layout',
                data=payload,
                headers={'Content-Type': 'application/json'},
            )
            if code == 200:
                data = json.loads(body.decode('utf-8', 'replace'))
                self.layout = parse_layout_json(data)
                nm = parse_layout_name(data)
                if nm:
                    self.layout_name = nm
        except Exception as e:
            core.log(f'[教务] 拉取作息时间失败，使用默认作息：{e}')
        return list(self.layout)

    def fetch_timetable(self, semester_id: int | None = None,
                        force: bool = False) -> dict:
        """执行完整四步链路拉取课表与作息时间，并写入本地缓存。"""
        with self.lock:
            if self.school == 'none':
                return {'ok': False, 'disabled': True, 'error': '当前为免教务模式，未启用课表同步'}
            # 安大学期代号由教务自增分配，不能用合工大的年份反推，未知时留 0 交给页面解析
            if self.school == 'ahu':
                target_sem = int(semester_id or self.semester_id or 0)
            else:
                target_sem = int(semester_id or self.semester_id or guess_current_semester_id())
            target_sem_name = ''
            if semester_id:
                hit_sem = next((s for s in (self.semesters or []) if int(s.get('id') or 0) == int(semester_id)), None)
                target_sem_name = str((hit_sem or {}).get('name') or '')
            if (not force and not self._pending_account_check
                    and self.courses and target_sem == self.semester_id
                    and (self._clock() - self.updated_at) < 3600):
                return self.cached_payload(cached=True)

            try:
                if self.school == 'ahu':
                    return self._fetch_timetable_ahu(target_sem, force=force)
                sid, biz = self._ensure_student_meta()
                # 步③ get-data 拿 lessonIds
                qs = urllib.parse.urlencode({
                    'bizTypeId': biz,
                    'semesterId': target_sem,
                    'dataId': sid,
                })
                code3, _, body3, _ = self._jw_request('GET', f'/for-std/course-table/get-data?{qs}')
                if code3 != 200:
                    raise JwError(f'获取课程列表失败（HTTP {code3}）')
                text3 = body3.decode('utf-8', 'replace')
                if _looks_like_login_page(text3):
                    self._invalidate_session()
                    raise JwError('教务会话已失效，请重新登录统一身份认证')
                d3 = json.loads(text3)
                lesson_ids = d3.get('lessonIds') if isinstance(d3, dict) else None
                if not isinstance(lesson_ids, list):
                    raise JwError('课表 get-data 未返回 lessonIds')
                lid_from_data = _extract_layout_id_from_obj(d3)
                if lid_from_data > 0:
                    self.layout_id = lid_from_data

                # 步④ datum 拿完整课表（eams5 接收 {"lessonIds": [...], "studentId": ..., "weekIndex": ""}）
                w1 = ''
                if lesson_ids:
                    datum_payload = {
                        'lessonIds': lesson_ids,
                        'studentId': int(sid) if str(sid).isdigit() else sid,
                        'weekIndex': '',
                    }
                    code4, _, body4, _ = self._jw_request(
                        'POST', '/ws/schedule-table/datum',
                        data=json.dumps(datum_payload).encode('utf-8'),
                        headers={'Content-Type': 'application/json'},
                    )
                    if code4 != 200:
                        # 兼容极少数版本直接收裸数组
                        code4, _, body4, _ = self._jw_request(
                            'POST', '/ws/schedule-table/datum',
                            data=json.dumps(lesson_ids).encode('utf-8'),
                            headers={'Content-Type': 'application/json'},
                        )
                    if code4 != 200:
                        raise JwError(f'拉取课表详情失败（HTTP {code4}）')
                    text4 = body4.decode('utf-8', 'replace')
                    if _looks_like_login_page(text4):
                        self._invalidate_session()
                        raise JwError('教务会话已失效，请重新登录统一身份认证')
                    d4 = json.loads(text4)
                    lid_from_datum = _extract_layout_id_from_obj(d4)
                    if lid_from_datum > 0 and self.layout_id <= 0:
                        self.layout_id = lid_from_datum
                    courses = parse_datum_json(d4)
                    w1 = extract_week1_monday(d4)
                else:
                    courses = []

                if not courses and self.courses and target_sem == self.semester_id:
                    return {**self.cached_payload(cached=True), 'ok': False,
                            'error': '这次没解析到课表，已保留上次结果'}
                if self.layout_id:
                    self.fetch_layout(self.layout_id)
                if courses and (not self.layout_id or _is_legacy_default_layout(self.layout)):
                    self.layout = infer_layout_from_courses(courses, DEFAULT_LAYOUT)

                # 浏览非当前学期（已有本学期课表缓存时）：不覆盖当前学期的 semester_id /
                # courses / week1_monday，避免首页「今日课程 / 当前周次」与课表智能轮询算错。
                is_browsing_other = (
                    bool(self.courses)
                    and target_sem != self.semester_id
                    and target_sem != guess_current_semester_id()
                )
                if is_browsing_other:
                    out = self.cached_payload(cached=False)
                    out.update({
                        'semesterId': target_sem,
                        'semesterName': target_sem_name or parse_semester(target_sem),
                        'week1Monday': w1,
                        'courses': courses,
                        'browsingOtherSemester': True,
                        'homeSemesterId': self.semester_id,
                        'homeWeek1Monday': self.week1_monday,
                        'homeCourses': list(self.courses),
                    })
                    return out

                if w1:
                    self.week1_monday = w1
                elif target_sem != self.semester_id or not courses:
                    # 切换到新学期且尚无课表时清空旧学期的 week1Monday，避免拿上学期开学日算周次
                    self.week1_monday = ''
                prev_sem = self.semester_id
                self.semester_id = target_sem
                if target_sem_name:
                    self.semester_name = target_sem_name
                elif target_sem != prev_sem or not self.semester_name:
                    self.semester_name = parse_semester(target_sem)
                if not any(int(s.get('id') or 0) == target_sem for s in (self.semesters or [])):
                    self.semesters = list(self.semesters or []) + [{
                        'id': target_sem,
                        'name': self.semester_name or parse_semester(target_sem),
                    }]
                self.courses = courses
                self.updated_at = self._clock()
                self._save_cache()
                return self.cached_payload(cached=False)
            except JwError as e:
                fb = self._fallback_timetable_uniapp(target_sem)
                if fb is not None:
                    return fb
                return {**self.cached_payload(cached=True), 'ok': False, 'error': str(e)}
            except Exception as e:
                fb = self._fallback_timetable_uniapp(target_sem)
                if fb is not None:
                    return fb
                hint = '（如在校外请打开「校外 WebVPN」开关）' if (self.school == 'hfut' and not self.use_webvpn) else ''
                return {**self.cached_payload(cached=True), 'ok': False, 'error': f'{e}{hint}'}

    def _fetch_timetable_ahu(self, target_sem: int, force: bool = False) -> dict:
        """安大链路：get-data 直接返回带排课文本的 lessons，无需再走 datum。"""
        has_current = any(s.get('current') for s in (self.semesters or []))
        need_refresh_sem = (
            (not has_current)
            or (force and int(target_sem or 0) != int(self.semester_id or 0))
            or (force and (self._clock() - self.updated_at) >= 12 * 3600)
        )
        sid, biz = self._ensure_student_meta_ahu(refresh_semesters=need_refresh_sem)
        if not target_sem:
            target_sem = int(self.semester_id or 0)
        if not target_sem:
            raise JwError('未能确定当前学期，请稍后重试或手动选择学期')
        data_id = self.person_id or sid
        qs = urllib.parse.urlencode({
            'bizTypeId': biz,
            'semesterId': target_sem,
            'dataId': data_id,
        })
        code, _, body, _ = self._jw_request('GET', f'/for-std/course-table/get-data?{qs}')
        if code != 200:
            raise JwError(f'获取课程列表失败（HTTP {code}）')
        text = body.decode('utf-8', 'replace')
        if _looks_like_login_page(text):
            self._invalidate_session()
            raise JwError('教务会话已失效，请重新登录安大教务')
        try:
            data = json.loads(text)
        except ValueError:
            raise JwError('课表接口返回的不是 JSON，可能需要重新登录')

        lay_id = int(data.get('timeTableLayoutId') or 0) if isinstance(data, dict) else 0
        if lay_id:
            self.layout_id = lay_id
        layout = self.fetch_layout(self.layout_id) if self.layout_id else list(DEFAULT_LAYOUT)
        courses = parse_ahu_lessons(data, layout)

        if not courses and self.courses and target_sem == self.semester_id:
            return {**self.cached_payload(cached=True), 'ok': False,
                    'error': '这次没解析到课表，已保留上次结果'}

        hit = next((s for s in (self.semesters or [])
                    if int(s.get('id') or 0) == int(target_sem)), None)
        sem_name = str((hit or {}).get('name') or '') or (
            self.semester_name if int(target_sem) == int(self.semester_id or 0) else str(target_sem)
        )
        w1 = str((hit or {}).get('startDate') or '')
        if not w1 and int(target_sem) == int(self.semester_id or 0):
            w1 = self.week1_monday
        if not w1:
            # 学期开学日缺失时，用 currentWeek 反推第 1 周周一
            try:
                cw = int(data.get('currentWeek') or 0)
                if cw > 0:
                    today = datetime.date.today()
                    mon = today - datetime.timedelta(days=today.weekday() + 7 * (cw - 1))
                    w1 = mon.isoformat()
            except (TypeError, ValueError):
                pass

        cur_ahu_sem = next(
            (int(s.get('id') or 0) for s in (self.semesters or []) if s.get('current')),
            0,
        )
        if cur_ahu_sem > 0:
            is_browsing_other = (
                bool(self.courses)
                and int(target_sem) != int(self.semester_id or 0)
                and int(target_sem) != cur_ahu_sem
            )
        else:
            # 旧缓存/未返回 currentSemester 时：浏览更早历史学期保持隔离，选更新学期允许推进主课表
            is_browsing_other = (
                bool(self.courses)
                and int(target_sem) != int(self.semester_id or 0)
                and int(target_sem) < int(self.semester_id or 0)
            )
        if is_browsing_other:
            out = self.cached_payload(cached=False)
            out.update({
                'semesterId': int(target_sem),
                'semesterName': sem_name,
                'week1Monday': w1,
                'courses': courses,
                'browsingOtherSemester': True,
                'homeSemesterId': self.semester_id,
                'homeWeek1Monday': self.week1_monday,
                'homeCourses': list(self.courses),
            })
            return out

        self.semester_id = int(target_sem)
        self.semester_name = sem_name
        self.week1_monday = w1
        self.courses = courses
        self.updated_at = self._clock()
        self._save_cache()
        return self.cached_payload(cached=False)

    def fetch_exams(self, force: bool = False) -> dict:
        """拉取考试安排（for-std/exam-arrange/info/{studentId}）并落盘缓存。"""
        with self.lock:
            if self.school == 'none':
                return {'ok': False, 'disabled': True, 'exams': [], 'error': '当前为免教务模式，未启用考试查询'}
            if not force and not self._pending_account_check and self.exams and (self._clock() - self.exams_updated_at) < 1800:
                return {'ok': True, 'cached': True,
                        'exams': refresh_exam_days(self.exams),
                        'updatedAt': self.exams_updated_at}
            try:
                sid, _ = self._ensure_student_meta()
                code, _, body, _ = self._jw_request('GET', f'/for-std/exam-arrange/info/{sid}')
                if code != 200:
                    raise JwError(f'拉取考试安排失败（HTTP {code}）')
                text = body.decode('utf-8', 'replace')
                if _looks_like_login_page(text):
                    self._invalidate_session()
                    raise JwError('教务会话已失效，请重新登录教务账号')
                parsed = (parse_exams_html_ahu(text) if self.school == 'ahu'
                          else parse_exams_html(text))
                if not parsed and self.exams:
                    return {'ok': False, 'cached': True,
                            'exams': refresh_exam_days(self.exams),
                            'error': '这次没解析到考试安排，已保留上次结果'}
                self.exams = parsed
                self.exams_updated_at = self._clock()
                self._save_cache()
                return {'ok': True, 'cached': False,
                        'exams': refresh_exam_days(self.exams),
                        'updatedAt': self.exams_updated_at}
            except JwError as e:
                fb = self._fallback_exams_uniapp()
                if fb is not None:
                    return fb
                return {'ok': False, 'cached': True,
                        'exams': refresh_exam_days(self.exams), 'error': str(e)}
            except Exception as e:
                fb = self._fallback_exams_uniapp()
                if fb is not None:
                    return fb
                hint = '（如在校外请打开「校外 WebVPN」开关）' if (self.school == 'hfut' and not self.use_webvpn) else ''
                return {'ok': False, 'cached': True,
                        'exams': refresh_exam_days(self.exams), 'error': f'{e}{hint}'}

    def fetch_profile(self, force: bool = False) -> dict:
        """拉取个人学籍档案（for-std/student-info/info/{studentId}）并落盘缓存。"""
        with self.lock:
            if self.school == 'none':
                return {'ok': False, 'disabled': True, 'profile': {}, 'error': '当前为免教务模式，未启用学籍档案'}
            if not force and not self._pending_account_check and self.profile and (self._clock() - self.profile_updated_at) < 86400:
                return {'ok': True, 'cached': True, 'profile': dict(self.profile), 'updatedAt': self.profile_updated_at}
            try:
                sid, _ = self._ensure_student_meta()
                code, _, body, _ = self._jw_request('GET', f'/for-std/student-info/info/{sid}')
                if code != 200:
                    raise JwError(f'拉取个人信息失败（HTTP {code}）')
                text = body.decode('utf-8', 'replace')
                if _looks_like_login_page(text):
                    self._invalidate_session()
                    raise JwError('教务会话已失效，请重新登录教务账号')
                parsed = (parse_profile_html_ahu(text) if self.school == 'ahu'
                          else parse_profile_html(text))
                if not parsed and self.profile:
                    return {'ok': False, 'cached': True, 'profile': dict(self.profile),
                            'error': '这次没解析到学籍信息，已保留上次结果'}
                self.profile = parsed
                self.profile_updated_at = self._clock()
                self._save_cache()
                return {'ok': True, 'cached': False, 'profile': dict(self.profile), 'updatedAt': self.profile_updated_at}
            except JwError as e:
                fb = self._fallback_profile_uniapp()
                if fb is not None:
                    return fb
                return {'ok': False, 'cached': True, 'profile': dict(self.profile), 'error': str(e)}
            except Exception as e:
                fb = self._fallback_profile_uniapp()
                if fb is not None:
                    return fb
                hint = '（如在校外请打开「校外 WebVPN」开关）' if (self.school == 'hfut' and not self.use_webvpn) else ''
                return {'ok': False, 'cached': True, 'profile': dict(self.profile), 'error': f'{e}{hint}'}

    def _load_program_cache(self) -> None:
        if not self._program_path.is_file():
            return
        try:
            d = json.loads(self._program_path.read_text('utf-8'))
        except (OSError, ValueError):
            return
        if not isinstance(d, dict):
            return
        if isinstance(d.get('summary'), dict):
            self.program_summary = d['summary']
        if isinstance(d.get('modulesMap'), dict):
            self._program_modules = d['modulesMap']
        self.program_updated_at = float(d.get('updatedAt') or 0.0)

    def _save_program_cache(self) -> None:
        try:
            self._atomic_write_text(self._program_path, json.dumps({
                'summary': self.program_summary,
                'modulesMap': self._program_modules,
                'updatedAt': self.program_updated_at,
            }, ensure_ascii=False))
        except OSError:
            pass

    def fetch_program_summary(self, force: bool = False) -> dict:
        """拉取培养方案完成度与大 JSON，拆分为轻量摘要落盘到独立文件 jw-program.json。"""
        with self.lock:
            if self.school == 'none':
                return {'ok': False, 'disabled': True, 'program': {}, 'error': '当前为免教务模式，未启用培养方案'}
            if not force and not self._pending_account_check and self.program_summary and (self._clock() - self.program_updated_at) < 86400:
                return {'ok': True, 'cached': True, 'program': dict(self.program_summary),
                        'updatedAt': self.program_updated_at}
            try:
                sid, _ = self._ensure_student_meta()
                comp_data = None
                for ep in (
                    f'/for-std/program-completion-preview/json/{sid}',
                    '/ws/student/home-page/programCompletionPreview',
                ):
                    c1, _, b1, _ = self._jw_request('GET', ep)
                    if c1 == 200 and b1:
                        try:
                            comp_data = json.loads(b1.decode('utf-8', 'replace'))
                            break
                        except ValueError:
                            continue
                root_data = None
                c2, _, b2, _ = self._jw_request('GET', f'/for-std/program/root-module-json/{sid}')
                if c2 == 200 and b2:
                    try:
                        root_data = json.loads(b2.decode('utf-8', 'replace'))
                    except ValueError:
                        pass
                if comp_data is None and root_data is None:
                    raise JwError('未能获取培养方案数据（请确认当前教务会话有效，可先同步课表或重登账号）')
                if isinstance(comp_data, dict):
                    core.log(f'[教务] program-completion top keys: {list(comp_data.keys())[:15]}')
                summary, mods = parse_program_json(comp_data, root_data)
                self.program_summary = summary
                self._program_modules = mods
                self.program_updated_at = self._clock()
                self._save_program_cache()
                return {'ok': True, 'cached': False, 'program': dict(self.program_summary),
                        'updatedAt': self.program_updated_at}
            except JwError as e:
                return {'ok': False, 'cached': True, 'program': dict(self.program_summary), 'error': str(e)}
            except Exception as e:
                hint = '（如在校外请打开「校外 WebVPN」开关）' if (self.school == 'hfut' and not self.use_webvpn) else ''
                return {'ok': False, 'cached': True, 'program': dict(self.program_summary), 'error': f'{e}{hint}'}

    def get_program_module(self, module_id: str) -> dict:
        """按模块 ID 懒加载单个培养方案模块下的课程列表。"""
        with self.lock:
            if self.school == 'none':
                return {'ok': True, 'moduleId': str(module_id or '').strip(), 'courses': []}
            mid = str(module_id or '').strip()
            if not self._program_modules:
                self._load_program_cache()
            courses = list(self._program_modules.get(mid) or [])
            return {'ok': True, 'moduleId': mid, 'courses': courses}

    def cached_payload(self, cached: bool = True) -> dict:
        with self.lock:
            is_hfut = (self.school == 'hfut')
            sem_name = self.semester_name or (parse_semester(self.semester_id) if (is_hfut and self.semester_id) else '')
            sems = list(self.semesters) if self.semesters else (recent_semesters(self.semester_id) if (is_hfut and self.semester_id) else [])
            return {
                'ok': True,
                'cached': cached,
                'school': self.school,
                'capabilities': self.capabilities(),
                'loggedIn': self._session_valid() if self.school != 'none' else False,
                'sessionAlive': self._last_probe_ok,
                'lastProbeAt': int(self._last_probe_at),
                'hasTgc': bool(self.cas_tgc) if is_hfut else False,
                'uniappReady': bool(self.uniapp_jwt) if is_hfut else False,
                'useWebvpn': self.use_webvpn if is_hfut else False,
                'studentId': self.student_id,
                'bizTypeId': self.biz_type_id,
                'semesterId': self.semester_id,
                'week1Monday': self.week1_monday,
                'semesterName': sem_name,
                'semesters': sems,
                'layout': list(self.layout or DEFAULT_LAYOUT),
                'layoutId': self.layout_id,
                'layoutName': self.layout_name or (
                    f'{self.profile["campus"]}作息' if self.profile.get('campus') else ''
                ),
                'courses': list(self.courses),
                'exams': refresh_exam_days(self.exams),
                'profile': dict(self.profile),
                'program': dict(self.program_summary),
                'updatedAt': self.updated_at,
                'examsUpdatedAt': self.exams_updated_at,
                'profileUpdatedAt': self.profile_updated_at,
                'programUpdatedAt': self.program_updated_at,
            }
