"""tests/test_jw_ahu.py —— 安大教务与双校运行时切换离线自检（学期/课表/考试/学籍/缓存隔离）。

完全离线：页面片段按安大 EAMS 真实返回结构裁剪，不发任何网络请求。
"""
import datetime
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

import jwapi  # noqa: E402
import yktcore  # noqa: E402

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


print('--- 1. 课表页内嵌学期与学员号解析 ---')
PAGE = """
<script>
var personId = 203566;
var studentIds = [173540];
var currentSemester = {'approvedYear':'2026','calendarAssoc':{'id':1},'code':'26271',
  'endDate':{'dayOfMonth':24},'id':132,'name':'2026-2027-1','nameZh':'2026-2027-1',
  'startDate':{'centuryOfEra':20,'dayOfMonth':7,'monthOfYear':9,'yearOfEra':2026}};
var semesters = JSON.parse('[{\\"nameZh\\":\\"2026-2027-1\\",\\"id\\":132,\\"code\\":\\"26271\\",
  \\"startDate\\":\\"2026-09-07\\",\\"endDate\\":\\"2027-01-24\\"}]');
var timeTableLayoutId = 1;
var bizTypeId = 2;
</script>
"""

cli = jwapi.JwClient(cache_path=Path(__file__).resolve().parent / '_ahu-tmp-cache.json',
                     get_credentials=lambda: ('', ''), school='ahu')
cli._jw_request = lambda *a, **kw: (200, {}, PAGE.encode('utf-8'), '')
sid, biz = cli._ensure_student_meta()
check(sid == '173540' and biz == '2', f'解析出 studentId/bizTypeId（{sid}/{biz}）')
check(cli.person_id == '203566', f'解析出 personId（{cli.person_id}）')
check(cli.semester_id == 132 and cli.semester_name == '2026-2027-1',
      f'当前学期识别正确（{cli.semester_id} / {cli.semester_name}）')
check(cli.week1_monday == '2026-09-07', f'开学第一周周一识别正确（{cli.week1_monday}）')
check(len(cli.semesters) == 1 and cli.semesters[0]['code'] == '26271', '学期列表解析正确')

print('--- 2. 周次串解析（含单双周/乱序） ---')
check(jwapi._ahu_parse_weeks('1~3,5~18') == [1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18],
      '_ahu_parse_weeks 处理逗号分段')
check(jwapi._ahu_parse_weeks('2') == [2], '单周次')
check(jwapi._ahu_parse_weeks('1~6(单)') == [1, 3, 5], '单周过滤')
check(jwapi._ahu_parse_weeks('1~6双') == [2, 4, 6], '双周过滤')

print('--- 3. get-data lessons 解析为课程块 ---')
LAYOUT = [{'index': 1, 'startTime': '08:00', 'endTime': '08:45'},
          {'index': 3, 'startTime': '09:50', 'endTime': '10:35'},
          {'index': 4, 'startTime': '10:40', 'endTime': '11:25'},
          {'index': 5, 'startTime': '11:30', 'endTime': '12:15'},
          {'index': 6, 'startTime': '14:00', 'endTime': '14:45'},
          {'index': 9, 'startTime': '16:45', 'endTime': '17:30'}]
DATA = {
    'lessons': [
        {'id': 1, 'course': {'nameZh': '离散数学（上）', 'code': 'CS1001'},
         'teacherAssignmentString': '王姗姗',
         'scheduleText': {'dateTimePlacePersonText': {
             'textZh': '1~18周 星期一 3~5节 磬苑校区 博学北楼B503 王姗姗'}}},
        {'id': 2, 'course': {'nameZh': '大学物理实验A（下）', 'code': 'GG32010'},
         'teacherAssignmentString': '王章银, 周胜',
         'scheduleText': {'dateTimePlacePersonText': {
             'textZh': '2~11周 星期一 6~9节 磬苑校区 笃行北楼物理实验中心2 王章银; '
                       '2~11周 星期一 6~9节 磬苑校区 笃行北楼物理实验中心2 周胜'}}},
        {'id': 3, 'course': {'nameZh': '大学英语（A）III', 'code': 'EN2001'},
         'teacherAssignmentString': '刘文如',
         'scheduleText': {'dateTimePlacePersonText': {
             'textZh': '1~4,6~18周 星期二 3~4节 磬苑校区 博学南楼C103 刘文如'}}},
        {'id': 4, 'course': {'nameZh': '没排课的理论课'}, 'teacherAssignmentString': '',
         'scheduleText': {}},
    ]
}
courses = jwapi.parse_ahu_lessons(DATA, LAYOUT)
by_name = {c['name']: c for c in courses}
check(len(courses) == 3, f'跳过无排课课程并合成分块（{len(courses)} 块）')
d1 = by_name.get('离散数学（上）') or {}
check(d1.get('weekday') == 1 and d1.get('startUnit') == 3 and d1.get('endUnit') == 5,
      '星期与起止节解析正确')
check(d1.get('startTime') == '09:50' and d1.get('endTime') == '12:15', '起止时间按作息表回填')
check(d1.get('room') == '磬苑校区 博学北楼B503', f'教室解析并剥离教师名（{d1.get("room")}）')
check(d1.get('weekText') == '1-18周', f'周次压缩正确（{d1.get("weekText")}）')
d2 = by_name.get('大学物理实验A（下）') or {}
check(len(d2.get('weeks') or []) == 10 and d2.get('weekText') == '2-11周',
      '同一时段多教师段去重合并为一条')
d3 = by_name.get('大学英语（A）III') or {}
check(d3.get('weekText') == '1-4, 6-18周', f'断档周次压缩正确（{d3.get("weekText")}）')

print('--- 3b. 单双周排课文本完整链路（_AHU_SEG_RE -> _ahu_parse_weeks） ---')
DATA_WEEK = {
    'lessons': [
        {'id': 11, 'course': {'nameZh': '单周体育'},
         'scheduleText': {'dateTimePlacePersonText': {
             'textZh': '1~8周(单) 星期三 1~2节 磬苑校区 东区操场'}}},
        {'id': 12, 'course': {'nameZh': '双周实验'},
         'scheduleText': {'dateTimePlacePersonText': {
             'textZh': '1~8双周 星期四 3~4节 磬苑校区 实验楼A'}}},
        {'id': 13, 'course': {'nameZh': '括号前单周'},
         'scheduleText': {'dateTimePlacePersonText': {
             'textZh': '2~6(单)周 星期五 5~6节 磬苑校区 博学北楼'}}},
    ]
}
wc = {c['name']: c for c in jwapi.parse_ahu_lessons(DATA_WEEK, LAYOUT)}
check(wc.get('单周体育', {}).get('weeks') == [1, 3, 5, 7],
      f'1~8周(单) 应解析为单周（{wc.get("单周体育", {}).get("weeks")}）')
check(wc.get('双周实验', {}).get('weeks') == [2, 4, 6, 8],
      f'1~8双周 应解析为双周（{wc.get("双周实验", {}).get("weeks")}）')
check(wc.get('括号前单周', {}).get('weeks') == [3, 5],
      f'2~6(单)周 应解析为单周（{wc.get("括号前单周", {}).get("weeks")}）')
check(len(wc) == 3, f'单双周课程不应被整段丢弃（{len(wc)} 条）')

print('--- 4. 考试页解析（三格无表头） ---')
EXAM_HTML = '''
<table class="table exam-table" id="exams"><tbody>
<tr class="tr-empty hide"><td colspan="3">暂无"未结束"的考试安排</td></tr>
<tr data-finished="true"><td><div class="time">2026-12-20 19:00~21:00</div>
  <div>
    <span>磬苑校区</span>
    <span>博学北楼</span>
    <span>博学北楼B114</span>
  </div></td>
  <td><div><span>汇编语言程序设计</span></div><div><span class="tag-span">期末</span></div></td>
  <td class="text-center"></td></tr>
<tr data-finished="true"><td><div class="time">2026-11-15 13:40~15:40</div>
  <div>
    <span>磬苑校区</span>
    <span>博学北楼</span>
    <span>博学北楼A104</span>
  </div></td>
  <td><div><span>离散数学（上）</span></div><div><span class="tag-span">期中</span></div></td>
  <td class="text-center">已结束</td></tr>
</tbody></table>
'''
ex = jwapi.parse_exams_html_ahu(EXAM_HTML, today=datetime.date(2026, 12, 7))
check(len(ex) == 2, f'解析出 2 场考试（{len(ex)}）')
check(ex[0]['name'] == '汇编语言程序设计' and ex[0]['type'] == '期末' and ex[0]['daysLeft'] == 13,
      f'未考在前、科目与类型正确（{ex[0]["name"]} / {ex[0]["type"]} / {ex[0]["daysLeft"]} 天）')
check(ex[0]['place'] == '磬苑校区 博学北楼 博学北楼B114', f'地点拼接正确（{ex[0]["place"]}）')
check(ex[1]['daysLeft'] == -22 and ex[1]['status'] == '已结束', '已考在后且状态保留')

print('--- 5. 学籍页解析与脱敏 ---')
PROFILE_HTML = '''
<span class="studentName">测试同学</span> Test Student
<div><span class="student-info-wrap">学号：E125304010</span>
<span class="student-info-wrap">政治面貌：群众</span>
<span class="student-info-wrap">证件类型：居民身份证</span>
<span class="student-info-wrap">证件号码：341************014</span></div>
<table class="table table-three-bisection"><tbody>
<tr><td>学号</td><td>E125304010</td><td>培养类型</td><td>主修</td><td>管理部门</td><td>计算机科学与技术学院</td></tr>
<tr><td>专业</td><td>信息安全</td><td>行政班</td><td>25级信息安全2班</td><td>校区</td><td>磬苑校区</td></tr>
<tr><td>学籍状态</td><td>在校</td><td>学制</td><td>4.0</td><td>入学日期</td><td>2025-09-10</td></tr>
</tbody></table>
'''
prof = jwapi.parse_profile_html_ahu(PROFILE_HTML)
check(prof['name'] == '测试同学' and prof['studentNo'] == 'E125304010', '姓名与学号解析正确')
check(prof['department'] == '计算机科学与技术学院' and prof['major'] == '信息安全', '院系与专业解析正确')
check(prof['className'] == '25级信息安全2班' and prof['campus'] == '磬苑校区', '班级与校区解析正确')
check(prof['idNo'] == '341************014', f'证件号保持脱敏（{prof["idNo"]}）')
check(any(e['label'] == '政治面貌' for e in prof['extra']), '未映射字段落到 extra')

print('--- 6. 双校运行时切换与缓存严格隔离 ---')
orig_cfg = yktcore.CONFIG_DIR
with tempfile.TemporaryDirectory() as td:
    yktcore.CONFIG_DIR = Path(td)
    try:
        sw = jwapi.JwClient(school='hfut', get_credentials=lambda: ('hfut_u', 'hfut_p'))
        sw.courses = [{'name': '工大高数', 'weekday': 1, 'startUnit': 1, 'endUnit': 2, 'weeks': [1]}]
        sw._save_cache()
        p_hfut = sw.cached_payload()
        check(p_hfut['school'] == 'hfut' and p_hfut['capabilities']['hasJw'] is True
              and p_hfut['capabilities']['hasCard'] is False and p_hfut['capabilities']['hasLive'] is True,
              '合工大模式能力标志正确')
        p_ahu = sw.set_school('ahu')
        check(p_ahu['school'] == 'ahu' and p_ahu['capabilities']['hasJw'] is True
              and p_ahu['capabilities']['hasCard'] is True and p_ahu['capabilities']['hasLive'] is False,
              '切至安大模式能力标志正确')
        check(p_ahu['courses'] == [], '切至安大后不串用合工大课表缓存')
        sw.courses = [{'name': '安大模电', 'weekday': 2, 'startUnit': 3, 'endUnit': 4, 'weeks': [1]}]
        sw._save_cache()
        p_none = sw.set_school('none')
        check(p_none['school'] == 'none' and p_none['capabilities']['hasJw'] is False
              and p_none['courses'] == [], '免教务模式返回空课表且关闭教务能力')
        check(sw.login()['ok'] is False, '免教务模式禁止登录教务')
        p_back_h = sw.set_school('hfut')
        check(len(p_back_h['courses']) == 1 and p_back_h['courses'][0]['name'] == '工大高数',
              '切回合工大准确恢复合工大缓存')
        p_back_a = sw.set_school('ahu')
        check(len(p_back_a['courses']) == 1 and p_back_a['courses'][0]['name'] == '安大模电',
              '再切回安大准确恢复安大缓存')
    finally:
        yktcore.CONFIG_DIR = orig_cfg

print('--- 7. 安大登录会话复核分支 ---')


class _FakeHdrs:
    def __init__(self, lines):
        self._lines = lines

    def get_all(self, name):
        return list(self._lines) if name.lower() == 'set-cookie' else []


class _FakeResp:
    def __init__(self, lines):
        self.headers = _FakeHdrs(lines)


def _login_case(home_result):
    """home_result: (code, body_bytes, final_url) 或 Exception 实例。"""
    with tempfile.TemporaryDirectory() as td:
        cli = jwapi.JwClient(cache_path=Path(td) / 'jw-cache.json',
                             get_credentials=lambda: ('E125304010', 'pw'), school='ahu')
        cookie = types.SimpleNamespace(domain='jw.ahu.edu.cn', name='SESSION', value='sess-ok')

        def fake_make_opener(follow_redirects=True):
            return ('opener-follow' if follow_redirects else 'opener-nofollow'), [cookie]

        def fake_http(opener, method, url, data=None, headers=None, timeout=20):
            if url.endswith('/login') and method == 'GET':
                return 200, {}, b'<html>login</html>', url
            if url.endswith('/login-salt'):
                return 200, {}, b'salt-123', url
            if url.endswith('/login') and method == 'POST':
                return 200, {}, b'{"result": true}', url
            if url.endswith('/home'):
                if isinstance(home_result, Exception):
                    raise home_result
                code, body, final = home_result
                return code, {}, body, final
            raise AssertionError('unexpected url ' + url)

        orig_make = cli._make_opener
        orig_http = cli._http
        cli._make_opener = fake_make_opener
        cli._http = fake_http
        try:
            return cli.login(username='E125304010', password='pw', force=True), cli
        finally:
            cli._make_opener = orig_make
            cli._http = orig_http


r1, _c1 = _login_case(RuntimeError('boom'))
check(r1.get('ok') is False and '网络异常' in str(r1.get('error')),
      f'复核网络异常应判失败（{r1}）')
r2, _c2 = _login_case((500, b'server err', 'https://jw.ahu.edu.cn/student/home'))
check(r2.get('ok') is False and 'HTTP 500' in str(r2.get('error')),
      f'复核 HTTP 500 应判失败（{r2}）')
r3, _c3 = _login_case((200, '<html><title>登录</title></html>'.encode('utf-8'),
                       'https://jw.ahu.edu.cn/student/login'))
check(r3.get('ok') is False and '会话未生效' in str(r3.get('error')),
      f'复核被踢回登录页应判失败（{r3}）')
r4, c4 = _login_case((200, b'<html>home ok</html>', 'https://jw.ahu.edu.cn/student/home'))
check(r4.get('ok') is True and 'SESSION=sess-ok' in (c4.session_cookie or ''),
      f'复核通过应成功并保存会话（{r4}）')

print('--- 8. 切换账号清理新增字段 ---')
c4.person_id = '203566'
c4.semester_name = '2026-2027-1'
c4._reset_user_data()
check(c4.person_id == '' and c4.semester_name == '',
      '切号清理应包含 person_id 与 semester_name')

print('--- 9. 安大探活路径与 currentSemester 双引号兼容 ---')
with tempfile.TemporaryDirectory() as td:
    probe = jwapi.JwClient(cache_path=Path(td) / 'jw-cache.json',
                           get_credentials=lambda: ('', ''), school='ahu')
    probe.student_id = '173540'
    probe.session_cookie = 'SESSION=probe-ok'
    probe.session_at = time.time()
    seen_urls = []
    probe._make_opener = lambda follow_redirects=True: ('opener', [])
    def fake_probe_http(opener, method, url, data=None, headers=None, timeout=20):
        seen_urls.append(url)
        return 200, {}, b'<html>home ok</html>', url
    probe._http = fake_probe_http
    ok_probe = probe._probe_alive_inner(5)
    check(ok_probe is True and seen_urls and seen_urls[-1].endswith('/student/for-std/course-table')
          and '/info/' not in seen_urls[-1],
          f'安大探活应请求 /for-std/course-table（实际 {seen_urls[-1] if seen_urls else "无"}）')

    dq = jwapi.JwClient(cache_path=Path(td) / 'jw-cache-dq.json',
                        get_credentials=lambda: ('', ''), school='ahu')
    dq._parse_semesters_ahu(
        'var currentSemester = {"code":"26271","name":"2026-2027-1"};\n'
        'var semesters = JSON.parse(\'[{"nameZh":"2026-2027-1","id":132,"code":"26271",'
        '"startDate":"2026-09-07"}]\');')
    check(dq.semester_id == 132 and dq.week1_monday == '2026-09-07',
          f'双引号 currentSemester 也应匹配学期（{dq.semester_id} / {dq.week1_monday}）')

for _p in ('_ahu-tmp-cache.json', '_ahu-tmp-cache-ahu.json'):
    tmp = Path(__file__).resolve().parent / _p
    if tmp.exists():
        tmp.unlink()

print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for m in fails:
        print('  -', m)
    sys.exit(1)
print('安大教务与双校隔离离线自检全部通过')
