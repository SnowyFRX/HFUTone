"""jwschedule.py —— 纯标准库教务课表联动工具（零第三方/本地缓存依赖）。

从 JwClient 已缓存的课程表 / 作息表 / 考试列表提炼实时上下文：
1. 课表窗口判定（当前是否有课、下节课倒计时）-> 驱动雨课堂高频/省电轮询；
2. 当前时段课程名称 -> 学习通扫描置顶优先并发；
3. 课前 10 分钟教室提醒与考前 1 天/当天提醒；
4. 跨平台课程名归一化匹配（用于教务/学习通/雨课堂策略互通）。
"""
from __future__ import annotations

import datetime
import re

DEFAULT_START_TIMES = {
    1: '08:00', 2: '08:55', 3: '10:00', 4: '10:55',
    5: '14:00', 6: '14:55', 7: '15:50', 8: '16:45',
    9: '19:20', 10: '20:15', 11: '21:10',
}
DEFAULT_END_TIMES = {
    1: '08:45', 2: '09:40', 3: '10:45', 4: '11:40',
    5: '14:45', 6: '15:40', 7: '16:35', 8: '17:30',
    9: '20:05', 10: '21:00', 11: '21:55',
}


def normalize_course_name(name: str) -> str:
    """去掉空白、中英文括号后缀及标点并转小写，便于跨平台同名课程匹配。"""
    s = str(name or '').strip().lower()
    if not s:
        return ''
    s = re.sub(r'[（(][^（）()]{0,16}[）)]', '', s)
    s = re.sub(r'[\[【][^\]】]{0,16}[\]】]', '', s)
    s = re.sub(r'[\s·•\-—_:：,，.。/\\]+', '', s)
    return s


def course_names_match(a: str, b: str) -> bool:
    na = normalize_course_name(a)
    nb = normalize_course_name(b)
    if len(na) < 2 or len(nb) < 2:
        return False
    return na == nb or (na in nb) or (nb in na)


def _hhmm_to_min(s: str) -> int | None:
    m = re.match(r'^(\d{1,2}):(\d{2})$', str(s or '').strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mi <= 59:
        return h * 60 + mi
    return None


def compute_week_index(week1_monday: str, today: datetime.date) -> int:
    """计算 today 处于第几教学周（1~22）。"""
    iso = str(week1_monday or '').strip()
    start: datetime.date | None = None
    if len(iso) >= 10:
        m = re.match(r'^(\d{4})-(\d{1,2})-(\d{1,2})', iso)
        if m:
            try:
                start = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                start = None
    if start is None:
        # 兜底推算：9 月第 1 个周一 / 2 月第 4 周一
        if today.month >= 8 or today.month == 1:
            sy = (today.year - 1) if today.month == 1 else today.year
            anchor = datetime.date(sy, 9, 1)
            d0 = anchor.weekday()
            start = anchor + datetime.timedelta(days=(0 if d0 == 0 else (7 - d0)))
        else:
            anchor = datetime.date(today.year, 2, 24)
            start = anchor - datetime.timedelta(days=anchor.weekday())
    wk = ((today - start).days // 7) + 1
    return max(1, min(22, wk))


def _layout_map(layout) -> dict[int, tuple[str, str]]:
    out: dict[int, tuple[str, str]] = {}
    for row in layout or []:
        if not isinstance(row, dict):
            continue
        try:
            idx = int(row.get('index') or 0)
        except (TypeError, ValueError):
            continue
        st = str(row.get('startTime') or '').strip()
        et = str(row.get('endTime') or '').strip()
        if idx > 0 and (st or et):
            out[idx] = (st, et)
    return out


def today_courses(jw_data: dict | None,
                  now_dt: datetime.datetime | None = None) -> list[dict]:
    """从教务缓存提取今天的课程安排并按开始时间排序。"""
    if not isinstance(jw_data, dict):
        return []
    courses = jw_data.get('courses') or []
    if not isinstance(courses, list) or not courses:
        return []

    dt = now_dt or datetime.datetime.now()
    today = dt.date()
    dow = today.isoweekday()
    cur_week = compute_week_index(str(jw_data.get('week1Monday') or ''), today)
    lmap = _layout_map(jw_data.get('layout') or [])

    todays: list[dict] = []
    for c in courses:
        if not isinstance(c, dict):
            continue
        try:
            wd = int(c.get('weekday') or 0)
        except (TypeError, ValueError):
            continue
        if wd != dow:
            continue
        weeks = c.get('weeks') or []
        if isinstance(weeks, list) and weeks:
            try:
                wset = {int(w) for w in weeks}
            except (TypeError, ValueError):
                wset = set()
            if wset and cur_week not in wset:
                continue

        su = int(c.get('startUnit') or 1)
        eu = int(c.get('endUnit') or su)
        st = str(c.get('startTime') or '').strip() or lmap.get(su, ('', ''))[0] or DEFAULT_START_TIMES.get(su, '')
        et = str(c.get('endTime') or '').strip() or lmap.get(eu, ('', ''))[1] or DEFAULT_END_TIMES.get(eu, '')
        s_min = _hhmm_to_min(st)
        e_min = _hhmm_to_min(et)
        if s_min is None:
            continue
        if e_min is None or e_min <= s_min:
            e_min = s_min + 50
            et = f'{e_min // 60:02d}:{e_min % 60:02d}'

        todays.append({
            'name': str(c.get('name') or '').strip() or '课程',
            'room': str(c.get('room') or '').strip(),
            'teachers': str(c.get('teachers') or '').strip(),
            'startTime': st,
            'endTime': et,
            'startMin': s_min,
            'endMin': e_min,
            'startUnit': su,
            'endUnit': eu,
        })

    todays.sort(key=lambda x: (x['startMin'], x['endMin'], x['name']))
    return todays


def schedule_context(jw_data: dict | None,
                     now_dt: datetime.datetime | None = None,
                     pre_min: int = 15,
                     post_min: int = 10) -> dict:
    """计算当前时刻的上课状态，驱动轮询调频与扫描优先级。"""
    if not isinstance(jw_data, dict) or not (jw_data.get('courses') or []):
        return {
            'hasSchedule': False,
            'mode': 'unknown',
            'inWindow': False,
            'current': None,
            'next': None,
            'activeNames': [],
            'todayCount': 0,
            'nextWindowSec': None,
            'label': '',
        }

    dt = now_dt or datetime.datetime.now()
    cur_min = dt.hour * 60 + dt.minute
    todays = today_courses(jw_data, dt)

    active_list = [
        c for c in todays
        if (c['startMin'] - pre_min) <= cur_min <= (c['endMin'] + post_min)
    ]
    ongoing = next(
        (c for c in todays if c['startMin'] <= cur_min <= c['endMin']),
        active_list[0] if active_list else None,
    )
    next_c = None
    for c in todays:
        if c['startMin'] > cur_min:
            next_c = {**c, 'minutesUntil': c['startMin'] - cur_min}
            break

    in_window = bool(active_list)
    active_names = []
    seen = set()
    for c in active_list:
        nm = c['name']
        if nm and nm not in seen:
            seen.add(nm)
            active_names.append(nm)

    next_window_sec = None
    if not in_window and next_c is not None:
        wake_min = next_c['startMin'] - pre_min
        if wake_min > cur_min:
            next_window_sec = max(15.0, float((wake_min - cur_min) * 60))

    if in_window and ongoing:
        label = f'上课高频 · {ongoing["name"]}'
    elif next_c:
        label = f'课间省电 · 下节 {next_c["startTime"]} {next_c["name"]}'
    else:
        label = '今日无课 · 省电巡检'

    return {
        'hasSchedule': True,
        'mode': 'active' if in_window else 'idle',
        'inWindow': in_window,
        'current': ongoing,
        'next': next_c,
        'activeNames': active_names,
        'todayCount': len(todays),
        'nextWindowSec': next_window_sec,
        'label': label,
    }


def prelive_qr_context(jw_data: dict | None,
                       now_dt: datetime.datetime | None = None,
                       lead_sec: int = 60,
                       hold_sec: int = 180) -> dict:
    """精确到秒计算课前预盯流窗口 [start - lead_sec, start + hold_sec]。

    返回 {'active': [...], 'nextWakeSec': float | None}。
    key 固定为 pre:<YYYY-MM-DD>:<归一化课程名>:<HH:MM>（必须以 pre: 开头，
    供 LiveQrWatcher 平台识别与正式任务 handoff 使用）。
    """
    dt = now_dt or datetime.datetime.now()
    todays = today_courses(jw_data, dt)
    if not todays:
        return {'active': [], 'nextWakeSec': None}

    lead = max(0, min(300, int(lead_sec)))
    hold = max(60, min(600, int(hold_sec)))
    today_iso = dt.date().isoformat()
    cur_sec = dt.hour * 3600 + dt.minute * 60 + dt.second + dt.microsecond / 1e6

    active: list[dict] = []
    next_wake: float | None = None
    for c in todays:
        start_sec = float(c['startMin'] * 60)
        win_start = start_sec - lead
        win_end = start_sec + hold
        norm = normalize_course_name(c['name']) or str(c['name'] or '').strip()
        if win_start <= cur_sec <= win_end:
            active.append({
                'key': f'pre:{today_iso}:{norm}:{c["startTime"]}',
                'name': c['name'],
                'room': c.get('room', ''),
                'startTime': c['startTime'],
                'remSec': max(5.0, win_end - cur_sec),
                'startSec': start_sec,
            })
        elif cur_sec < win_start:
            wait = win_start - cur_sec
            if next_wake is None or wait < next_wake:
                next_wake = wait

    return {'active': active, 'nextWakeSec': next_wake}


def break_qr_context(jw_data: dict | None,
                     now_dt: datetime.datetime | None = None,
                     lead_sec: int = 30,
                     tail_sec: int = 60) -> dict:
    """计算连堂课课间补盯窗口 [unit_k 结束 - lead_sec, unit_{k+1} 开始 + tail_sec]。

    仅对 endUnit > startUnit 的连堂课程生效；课间长度 < 3 分钟或 > 30 分钟的间隔跳过。
    返回 {'active': [...], 'nextWakeSec': float | None}；key 以 pre: 开头并带 :brk 后缀，
    复用预盯流的取消 / handoff / 跨日清理与状态展示。
    """
    dt = now_dt or datetime.datetime.now()
    todays = today_courses(jw_data, dt)
    if not todays:
        return {'active': [], 'nextWakeSec': None}

    lead = max(0, min(120, int(lead_sec)))
    tail = max(0, min(300, int(tail_sec)))
    lmap = _layout_map((jw_data or {}).get('layout') or [])
    today_iso = dt.date().isoformat()
    cur_sec = dt.hour * 3600 + dt.minute * 60 + dt.second + dt.microsecond / 1e6

    def _unit_start_min(k: int) -> int | None:
        st = str((lmap.get(k) or ('', ''))[0] or DEFAULT_START_TIMES.get(k) or '').strip()
        return _hhmm_to_min(st)

    def _unit_end_min(k: int) -> int | None:
        et = str((lmap.get(k) or ('', ''))[1] or DEFAULT_END_TIMES.get(k) or '').strip()
        return _hhmm_to_min(et)

    active: list[dict] = []
    next_wake: float | None = None
    for c in todays:
        su = int(c.get('startUnit') or 1)
        eu = int(c.get('endUnit') or su)
        if eu <= su:
            continue
        norm = normalize_course_name(c['name']) or str(c['name'] or '').strip()
        for k in range(su, eu):
            end_min = _unit_end_min(k)
            next_start_min = _unit_start_min(k + 1)
            if end_min is None or next_start_min is None:
                continue
            gap_sec = (next_start_min - end_min) * 60
            if gap_sec < 180 or gap_sec > 1800:
                continue
            win_start = end_min * 60 - lead
            win_end = next_start_min * 60 + tail
            if win_start <= cur_sec <= win_end:
                active.append({
                    'key': f'pre:{today_iso}:{norm}:{c["startTime"]}:brk{k}',
                    'name': c['name'],
                    'room': c.get('room', ''),
                    'startTime': c['startTime'],
                    'breakStart': f'{end_min // 60:02d}:{end_min % 60:02d}',
                    'breakEnd': f'{next_start_min // 60:02d}:{next_start_min % 60:02d}',
                    'remSec': max(5.0, win_end - cur_sec),
                    'brk': True,
                })
            elif cur_sec < win_start:
                wait = win_start - cur_sec
                if next_wake is None or wait < next_wake:
                    next_wake = wait
    return {'active': active, 'nextWakeSec': next_wake}


def due_class_reminders(jw_data: dict | None,
                        now_dt: datetime.datetime | None = None,
                        lead_min: int = 10) -> list[dict]:
    """返回即将上课（0 < 距离开课 <= lead_min 分钟）的今日课程列表。"""
    dt = now_dt or datetime.datetime.now()
    cur_min = dt.hour * 60 + dt.minute
    today_iso = dt.date().isoformat()
    out: list[dict] = []
    for c in today_courses(jw_data, dt):
        diff = c['startMin'] - cur_min
        if 0 < diff <= lead_min:
            out.append({
                'key': f'{today_iso}:cls:{c["name"]}:{c["startTime"]}',
                'name': c['name'],
                'room': c['room'],
                'teachers': c['teachers'],
                'startTime': c['startTime'],
                'minutesUntil': diff,
            })
    return out


def due_exam_reminders(jw_data: dict | None,
                       now_dt: datetime.datetime | None = None,
                       days_ahead: int = 1,
                       start_hour: int = 7) -> list[dict]:
    """返回今天/明天的考试提醒（早上 start_hour 之后才发，避免半夜吵醒）。"""
    if not isinstance(jw_data, dict):
        return []
    dt = now_dt or datetime.datetime.now()
    if dt.hour < start_hour:
        return []
    today = dt.date()
    today_iso = today.isoformat()
    out: list[dict] = []
    for ex in jw_data.get('exams') or []:
        if not isinstance(ex, dict):
            continue
        date_str = str(ex.get('dateTime') or '').strip()
        m = re.search(r'(\d{4})-(\d{1,2})-(\d{1,2})', date_str)
        if not m:
            continue
        try:
            ex_date = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        dl = (ex_date - today).days
        if 0 <= dl <= days_ahead:
            nm = str(ex.get('name') or '考试').strip()
            out.append({
                'key': f'{today_iso}:exam:{nm}:{date_str}',
                'name': nm,
                'dateTime': date_str,
                'place': str(ex.get('place') or '').strip(),
                'seatNo': str(ex.get('seatNo') or '').strip(),
                'daysLeft': dl,
            })
    return out
