"""tests/test_jw.py —— HFUT 教务阶段 1 自检（AES-CFB / WebVPN / CAS 登录 / 课表四步链路 / 作息解析）。

完全离线运行：所有 HTTP 请求均用本地 mock 响应，不访问外网。
"""
import json
import sys
import atexit
import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

import cxcrypto as cc                                        # noqa: E402
import webvpn                                                # noqa: E402
import jwapi                                                 # noqa: E402
import jwnews                                                # noqa: E402


def _mktmp(tag: str = 't') -> Path:
    """建一个跑完自动删的临时目录。

    以前直接 mkdtemp() 不清理，一次 check_all 留几个，
    十天堆出 2000 多个目录（2026-12-15 清理）。
    prefix 带 hfutone- 是为了让 .gitignore 的 hfutone-*/ 兜住漏网的情况。
    """
    p = Path(tempfile.mkdtemp(prefix='hfutone-%s-' % tag))
    atexit.register(shutil.rmtree, p, True)
    return p

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


print('--- 1. AES-128-CFB 与 WebVPN 链接加解密 ---')
for host in ('210.45.242.57', 'jxglstu.hfut.edu.cn', 'lib.hfut.edu.cn', 'a.b.c.d.e.hfut.edu.cn'):
    enc = cc.aes_cfb_encrypt_hex(host, webvpn.WEBVPN_KEY, webvpn.WEBVPN_KEY)
    dec = cc.aes_cfb_decrypt_hex(enc, webvpn.WEBVPN_KEY, webvpn.WEBVPN_KEY)
    check(dec == host and len(enc) == len(host.encode('utf-8')) * 2,
          f'AES-CFB 往返一致：{host}')

for raw_url in (
    'http://jxglstu.hfut.edu.cn/eams5-student/',
    'https://lib.hfut.edu.cn/search?q=python#top',
    'http://210.45.242.57:8080/seat/book',
):
    vpn_url = webvpn.to_webvpn(raw_url)
    check(webvpn.is_webvpn_url(vpn_url) and webvpn.WEBVPN_KEY_HEX in vpn_url,
          f'转 WebVPN 成功：{raw_url}')
    back = webvpn.from_webvpn(vpn_url)
    check(back == raw_url, f'WebVPN 还原一致：{back}')
    check(webvpn.to_webvpn(vpn_url) == vpn_url, '重复转换保持幂等')

print('--- 2. 学期代号换算 ---')
check(jwapi.parse_semester(234) == '2023~2024年第1学期', '234 -> 2023~2024年第1学期')
check(jwapi.parse_semester(254) == '2023~2024年第2学期', '254 -> 2023~2024年第2学期')
check(jwapi.parse_semester(274) == '2024~2025年第1学期', '274 -> 2024~2025年第1学期')
check(jwapi.semester_id_for(2026, 1) == 354 and jwapi.parse_semester(354) == '2026~2027年第1学期',
      'semester_id_for(2026, 1) == 354')

print('--- 3. 作息时间与课表 datum JSON 解析 ---')
lay = jwapi.parse_layout_json({
    'result': {
        'courseUnitList': [
            {'indexNo': 1, 'nameZh': '第1节', 'startTime': 800, 'endTime': 850},
            {'indexNo': 2, 'nameZh': '第2节', 'startTimeText': '09:00', 'endTimeText': '09:50'},
        ]
    }
})
check(len(lay) == 2 and lay[0]['startTime'] == '08:00' and lay[1]['endTime'] == '09:50',
      'timetable-layout 解析正确')

courses = jwapi.parse_datum_json({
    'result': {
        'lessonList': [
            {'id': 1001, 'courseName': '高等数学', 'courseCode': 'MATH101', 'credits': 5.0},
        ],
        'scheduleList': [
            {'lessonId': 1001, 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weekIndex': 1,
             'room': {'nameZh': '西二302'}, 'personName': '张老师'},
            {'lessonId': 1001, 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weekIndex': 2,
             'room': {'nameZh': '西二302'}, 'personName': '张老师'},
            {'lessonId': 1001, 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weekIndex': 4,
             'room': {'nameZh': '西二302'}, 'personName': '张老师'},
        ],
    }
})
check(len(courses) == 1 and courses[0]['name'] == '高等数学' and courses[0]['weekText'] == '1-2, 4周',
      f'datum 解析与周次压缩正确（{courses[0]["weekText"] if courses else "空"}）')

print('--- 4. CAS 登录（含图形验证码）与课表四步链路 + 本地缓存 ---')
tmp = _mktmp('jw')
cache_file = tmp / 'jw-cache.json'
cli = jwapi.JwClient(cache_path=cache_file, get_credentials=lambda: ('2023210001', 'secret123'))

steps_hit = []
posted_pwd = []


class FakeCookie:
    def __init__(self, name, value, domain='jxglstu.hfut.edu.cn'):
        self.name = name
        self.value = value
        self.domain = domain


class FakeJar(list):
    def set_cookie(self, c):
        self.append(c)


def fake_make_opener(follow_redirects=True):
    jar = FakeJar()
    return jar, jar


def fake_http(opener, method, url, data=None, headers=None, timeout=20):
    steps_hit.append((method, url))
    if 'checkInitParams' in url:
        opener.append(FakeCookie('LOGIN_FLAVORING', '1234567890abcdef', 'cas.hfut.edu.cn'))
        return 200, {}, b'{"vercode": true}', url
    if '/cas/login' in url and method == 'GET':
        return 200, {}, b'<input name="execution" value="e2s1">', url
    if '/cas/vercode' in url:
        return 200, {'Content-Type': 'image/jpeg'}, b'FAKEJPG', url
    if '/cas/login' in url and method == 'POST':
        body_s = (data or b'').decode('utf-8')
        posted_pwd.append(body_s)
        return 302, {'Location': 'http://jxglstu.hfut.edu.cn/eams5-student/neusoft-sso/login?ticket=ST-999'}, b'', url
    if 'neusoft-sso/login?ticket=' in url:
        opener.append(FakeCookie('SESSION', 'MOCK_JW_SESSION_TOKEN', 'jxglstu.hfut.edu.cn'))
        return 200, {}, b'ok', url
    if url.endswith('/for-std/course-table'):
        return 302, {'Location': '/eams5-student/for-std/course-table/info/654321'}, b'', url
    if '/for-std/course-table/info/654321' in url:
        html = '<script>var bizTypeId = 2; var timeTableLayoutId = 17;</script>'
        return 200, {}, html.encode('utf-8'), url
    if '/for-std/course-table/get-data' in url:
        return 200, {}, json.dumps({'lessonIds': [1001]}).encode('utf-8'), url
    if '/ws/schedule-table/datum' in url:
        return 200, {}, json.dumps({
            'result': {
                'lessonList': [{'id': 1001, 'courseName': '大学物理'}],
                'scheduleList': [{'lessonId': 1001, 'weekday': 3, 'startUnit': 3, 'endUnit': 4,
                                  'weekIndex': 1, 'room': {'nameZh': '翡翠湖科教A201'}, 'personName': '李老师'}],
            }
        }).encode('utf-8'), url
    if '/ws/schedule-table/timetable-layout' in url:
        return 200, {}, json.dumps({
            'result': {'courseUnitList': [{'indexNo': 1, 'nameZh': '第1节', 'startTime': 800, 'endTime': 850}]}
        }).encode('utf-8'), url
    if '/for-std/exam-arrange/info/654321' in url:
        exam_html = '''
        <table>
          <thead><tr><th>课程名称</th><th>考试时间</th><th>考场</th><th>座位号</th><th>考试类型</th></tr></thead>
          <tbody>
            <tr><td>线性代数</td><td>2026-12-01 08:30~10:30</td><td>西二101</td><td>12</td><td>期末考试</td></tr>
            <tr><td>数据结构</td><td>2026-12-10 14:00~16:00</td><td>科教B205</td><td>08</td><td>期末考试</td></tr>
          </tbody>
        </table>'''
        return 200, {}, exam_html.encode('utf-8'), url
    if '/for-std/student-info/info/654321' in url:
        # 故意打乱 dt/dd 顺序，验证按中文标签名容错解析而不依赖硬编码索引
        prof_html = '''
        <ul>
          <li class="list-group-item">学号<span>2023210001</span></li>
          <li class="list-group-item">中文姓名<span>张三</span></li>
          <li class="list-group-item">证件号<span>340102200501011234</span></li>
        </ul>
        <dl>
          <dt>校区</dt><dd>翡翠湖校区</dd>
          <dt>专业</dt><dd>计算机科学与技术</dd>
          <dt>院系</dt><dd>计算机与信息学院</dd>
          <dt>学籍状态</dt><dd>在籍</dd>
          <dt>预计毕业时间</dt><dd>2027-06-30</dd>
        </dl>'''
        return 200, {}, prof_html.encode('utf-8'), url
    if '/for-std/program-completion-preview/json/654321' in url:
        return 200, {}, json.dumps({
            'requiredCredits': 160.0,
            'completedCredits': 96.0,
            'children': [
                {
                    'id': 'm_core', 'nameZh': '专业核心课',
                    'requiredCredits': 40.0, 'completedCredits': 24.0,
                    'planCourses': [
                        {'course': {'code': 'CS101', 'nameZh': '数据结构', 'credits': 4.0},
                         'compulsory': True, 'passed': True, 'score': '92'},
                        {'course': {'code': 'CS202', 'nameZh': '操作系统', 'credits': 4.0},
                         'compulsory': True, 'passed': False},
                    ],
                },
                {
                    'id': 'm_gen', 'nameZh': '通识选修课',
                    'requiredCredits': 12.0, 'completedCredits': 8.0,
                    'planCourses': [],
                },
            ],
        }).encode('utf-8'), url
    if '/for-std/program/root-module-json/654321' in url:
        return 200, {}, json.dumps({
            'children': [
                {
                    'id': 'm_gen', 'nameZh': '通识选修课',
                    'planCourses': [
                        {'course': {'code': 'GEN01', 'nameZh': '艺术导论', 'credits': 2.0},
                         'compulsory': False, 'passed': True, 'score': '88'},
                    ],
                },
            ],
        }).encode('utf-8'), url
    return 404, {}, b'', url


cli._make_opener = fake_make_opener
cli._http = fake_http
cli.detect_channel = lambda force=False: False

r1 = cli.login()
check(r1.get('ok') is False and r1.get('needCaptcha') is True and str(r1.get('captchaImage', '')).startswith('data:image/jpeg;base64,'),
      'CAS 要求验证码时返回 needCaptcha 与图片 dataURL')

r2 = cli.login(captcha='8899')
check(r2.get('ok') is True and 'MOCK_JW_SESSION_TOKEN' in cli.session_cookie,
      '提交验证码后成功换取教务 SESSION Cookie')
expected_enc = cc.aes_ecb_encrypt('secret123', '1234567890abcdef')
import urllib.parse  # noqa: E402
check(urllib.parse.quote(expected_enc, safe='') in (posted_pwd[0] if posted_pwd else ''),
      'CAS 登录密码已按 LOGIN_FLAVORING 进行 AES-ECB 加密')

tt = cli.fetch_timetable(semester_id=354, force=True)
check(tt.get('ok') is True and len(tt.get('courses') or []) == 1 and tt['courses'][0]['name'] == '大学物理',
      '课表四步链路完整拉通并解析课程')
check(cli.student_id == '654321' and cli.biz_type_id == '2' and cli.layout_id == 17,
      '正确剥出 studentId / bizTypeId / timeTableLayoutId')
check(cache_file.is_file(), '课表与作息已持久化至 jw-cache.json')

# 阶段 2：考试查询与个人信息容错解析 + 缓存持久化
print('--- 5. 考试查询与个人信息（按标签名容错解析 + 脱敏） ---')
import datetime  # noqa: E402
parsed_ex = jwapi.parse_exams_html(
    '<table><tr><th>课程名称</th><th>考试时间</th><th>考场</th><th>考试类型</th></tr>'
    '<tr><td>已考科目</td><td>2026-12-01 08:30</td><td>西二101</td><td>期末</td></tr>'
    '<tr><td>待考科目</td><td>2026-12-08 14:00</td><td>科教A301</td><td>期末</td></tr></table>',
    today=datetime.date(2026, 12, 3),
)
check(len(parsed_ex) == 2 and parsed_ex[0]['name'] == '待考科目' and parsed_ex[0]['daysLeft'] == 5
      and parsed_ex[1]['daysLeft'] == -2,
      '考试按倒计时排序（未考在前、已考在后）且天数计算正确')

ex_res = cli.fetch_exams(force=True)
check(ex_res.get('ok') is True and len(ex_res.get('exams') or []) == 2
      and '08号' in ''.join(e['place'] for e in ex_res['exams']),
      'fetch_exams 拉取并合并座位号成功')

pr_res = cli.fetch_profile(force=True)
prof = pr_res.get('profile') or {}
check(pr_res.get('ok') is True and prof.get('name') == '张三'
      and prof.get('department') == '计算机与信息学院'
      and prof.get('campus') == '翡翠湖校区'
      and prof.get('idNo') == '3401**********1234',
      'fetch_profile 按中文标签名容错解析且证件号自动脱敏')

# 阶段 3：培养方案分片懒加载 + 通知公告多源解析
print('--- 6. 培养方案完成度摘要 + 按模块懒加载 + 独立落盘 ---')
pg_res = cli.fetch_program_summary(force=True)
prog = pg_res.get('program') or {}
check(pg_res.get('ok') is True and prog.get('percent') == 60.0 and len(prog.get('modules') or []) == 2,
      f'培养方案完成度摘要正确（{prog.get("percent")}%，{len(prog.get("modules") or [])} 个模块）')
check((tmp / 'jw-program.json').is_file(), '培养方案明细落盘到独立文件 jw-program.json')

mod_core = cli.get_program_module('m_core')
mod_gen = cli.get_program_module('m_gen')
check(len(mod_core.get('courses') or []) == 2 and mod_core['courses'][0]['passed'] is True,
      '按模块 ID 懒加载专业核心课明细成功')
check(len(mod_gen.get('courses') or []) == 1 and mod_gen['courses'][0]['name'] == '艺术导论',
      '空明细模块自动从 root-module-json 补齐课程列表')

print('--- 7. 通知公告多源聚合与 WebVPN 外链转换 ---')
sample_news_html = '''
<ul class="news_list">
  <li><a href="../info/1021/8899.htm" title="关于2026-2027学年第一学期期末考试安排的通知">关于期末考试</a><span>2026-12-01</span></li>
  <li><a href="/tzgg/9001.htm">关于本科生选课补退选的补充通知</a><span>2026-11-28</span></li>
</ul>
<div class="pager">共 5 页</div>
'''
nr = jwnews.fetch_news(source='jwc', category='tzgg/jxbzl', page=1,
                       fetcher=lambda m, u, **kw: sample_news_html)
check(nr.get('ok') is True and len(nr.get('news') or []) == 2 and nr.get('totalPage') == 5,
      f'教务处通知 HTML 解析与总页数识别正确（{len(nr.get("news") or [])} 条，共 {nr.get("totalPage")} 页）')
check(nr['news'][0]['link'].startswith('https://jwc.hfut.edu.cn/')
      and webvpn.is_webvpn_url(nr['news'][0]['vpnLink']),
      '通知相对路径自动补全并生成对应 WebVPN 链接')

# 新实例离线加载缓存（含课表 + 考试 + 档案 + 培养方案）
cli2 = jwapi.JwClient(cache_path=cache_file)
cp = cli2.cached_payload()
check(len(cp.get('courses') or []) == 1 and cp['courses'][0]['room'] == '翡翠湖科教A201',
      '重启后可直接离线读取缓存课表')
check(len(cp.get('exams') or []) == 2 and (cp.get('profile') or {}).get('major') == '计算机科学与技术',
      '重启后可直接离线读取缓存考试与个人档案')
check((cp.get('program') or {}).get('percent') == 60.0 and len(cli2.get_program_module('m_core')['courses']) == 2,
      '重启后可直接离线读取培养方案摘要与模块明细')

print('--- 4. 会话持久化（重启免登录窗口） ---')
check(jwapi.SESSION_TTL_SEC >= 7 * 86400 - 1, 'SESSION_TTL 已延长到 7 天信任窗口')
cli3 = jwapi.JwClient(cache_path=cache_file)
cli3.session_cookie = 'SESSION=demo; SRVID=s1'
cli3.session_at = cli3._clock() - 3600       # 1 小时前：旧 2.5h TTL 下已失效
cli3._save_cache()
cli4 = jwapi.JwClient(cache_path=cache_file)
check(cli4.session_at > 0, 'sessionAt 已落盘并在重启后读回')
check(cli4._session_valid(), '1 小时前的会话在 7 天信任窗口内仍有效')
check(cli4.session_cookie == 'SESSION=demo; SRVID=s1', '重启后 cookie 原样读回')

print('--- 5. 考试缓存隔夜重算与登录页保护 ---')
import datetime as _dt
_ex = [{'name': '高数', 'dateTime': (_dt.date.today() + _dt.timedelta(days=3)).strftime('%Y-%m-%d 09:00'),
        'daysLeft': 99}]
_ref = jwapi.refresh_exam_days(_ex)
check(_ref[0]['daysLeft'] == 3, '按当前日期重算 daysLeft')

cli5 = jwapi.JwClient(cache_path=cache_file)
cli5.exams = [{'name': '旧考试', 'dateTime': '2026-12-20 09:00', 'daysLeft': 10}]
cli5.session_cookie = 'SESSION=x'
cli5.session_at = cli5._clock()
cli5._ensure_student_meta = lambda: ('123', '2')
cli5._jw_request = lambda *a, **kw: (200, {}, '<html>统一身份认证 登录</html>'.encode(), '')
_r = cli5.fetch_exams(force=True)
check(_r.get('ok') is False and len(_r.get('exams') or []) == 1,
      '登录页返回时保留旧考试缓存，不覆盖成 0 条')
check(cli5.session_at == 0.0, '登录页判定为会话失效')

print('--- 6. 浏览非当前学期不污染本学期 week1Monday 与首页课表 ---')
cur_sem = jwapi.guess_current_semester_id()
other_sem = cur_sem - 20
cli6 = jwapi.JwClient(cache_path=tmp / 'jw-sem-iso.json')
cli6.semester_id = cur_sem
cli6.week1_monday = '2026-09-07'
cli6.courses = [{'name': '本学期高数', 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weeks': [1, 2]}]
cli6.session_cookie = 'SESSION=ok'
cli6.session_at = cli6._clock()
cli6._ensure_student_meta = lambda: ('123', '2')


def _fake_jw_req_other(method, path, **kw):
    if '/get-data' in path:
        return 200, {}, json.dumps({'lessonIds': [901]}).encode('utf-8'), ''
    if '/datum' in path:
        return 200, {}, json.dumps({
            'result': {
                'lessonList': [{'id': 901, 'courseName': '上学期线代'}],
                'scheduleList': [{'lessonId': 901, 'date': '2026-03-02', 'weekIndex': 1,
                                  'weekday': 1, 'startTime': '08:00', 'endTime': '09:40'}],
            }
        }).encode('utf-8'), ''
    return 404, {}, b'', ''


cli6._jw_request = _fake_jw_req_other
res_other = cli6.fetch_timetable(semester_id=other_sem, force=True)
check(res_other.get('ok') is True and res_other.get('browsingOtherSemester') is True,
      '浏览非当前学期返回 browsingOtherSemester=True')
check(res_other.get('semesterId') == other_sem and res_other.get('week1Monday') == '2026-03-02'
      and res_other['courses'][0]['name'] == '上学期线代',
      '课表页返回值正确展示所选历史学期课表与周次锚点')
check(cli6.semester_id == cur_sem and cli6.week1_monday == '2026-09-07'
      and cli6.courses[0]['name'] == '本学期高数',
      '浏览历史学期绝不覆盖当前学期的 semester_id / week1_monday / courses')
check(res_other.get('homeSemesterId') == cur_sem and res_other.get('homeWeek1Monday') == '2026-09-07'
      and res_other['homeCourses'][0]['name'] == '本学期高数',
      '返回值同时携带 home* 字段供首页今日课程使用')

print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for m in fails:
        print('  -', m)
    sys.exit(1)
print('HFUT 教务全 3 阶段自检全部通过')
