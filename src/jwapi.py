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


from jw_ahu import _JwAhuMixin
from jw_parsers import (
    parse_semester,
    semester_id_for,
    guess_current_semester_id,
    recent_semesters,
    _fmt_hhmm,
    _compress_weeks,
    parse_layout_json,
    parse_layout_name,
    _min_to_hhmm,
    _is_legacy_default_layout,
    infer_layout_from_courses,
    _extract_layout_id_from_obj,
    _hhmm_to_minutes,
    _STD_UNIT_STARTS,
    _infer_units_from_time,
    extract_week1_monday,
    _AHU_WEEKDAY,
    _AHU_SEG_RE,
    _AHU_WEEKS_RE,
    _ahu_parse_weeks,
    parse_ahu_lessons,
    parse_datum_json,
    _SimpleTableParser,
    _ProfileHtmlParser,
    _mask_id_no,
    parse_exams_html,
    _looks_like_login_page,
    refresh_exam_days,
    _PROFILE_LABEL_MAP,
    parse_profile_html,
    parse_exams_html_ahu,
    parse_profile_html_ahu,
    _asn1_read_tlv,
    _parse_spki_rsa_pub,
    rsa_pkcs1_encrypt_b64,
    _ml_zh,
    parse_uniapp_courses,
    parse_uniapp_exams,
    parse_uniapp_profile,
    _num_float,
    parse_program_json,
)

class JwClient(_JwAhuMixin):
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
