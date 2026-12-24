"""tests/test_autosign.py —— 方案三后端自动签到引擎与配置自检。"""
import sys
import atexit
import shutil
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'web'))

import autosign
import server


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
    if not cond:
        fails.append(msg)
        print('  [FAIL]', msg)
    else:
        print('  [PASS]', msg)


# ---- 1. 设置读写与边界校验 ------------------------------------------------
print('--- 1. 自动签到设置读写与校验 ---')
tmp = _mktmp('autosign')
autosign.core.CONFIG_DIR = tmp
server.CRED_DIR = tmp
server.SETTINGS_FILE = tmp / 'settings.json'

cfg = server.read_settings()
check(cfg['ykt']['autoSign'] is False, 'ykt.autoSign 默认应为 False')
check(cfg['autoSign']['pollIntervalSec'] == 180, 'pollIntervalSec 默认应为 180')
check(cfg['autoSign']['webhookUrl'] == '', 'webhookUrl 默认应为空')

cfg = server.write_settings({
    'ykt': {'autoSign': True},
    'cx': {'autoSign': True},
    'autoSign': {'pollIntervalSec': 10, 'webhookUrl': 'https://example.com/hook'},
})
check(cfg['ykt']['autoSign'] is True, 'ykt.autoSign 写入成功')
check(cfg['autoSign']['pollIntervalSec'] == 60, 'pollIntervalSec 下限钳制到 60')
check(cfg['autoSign']['webhookUrl'] == 'https://example.com/hook', 'webhookUrl 写入成功')

cfg = server.write_settings({'autoSign': {'pollIntervalSec': 9999, 'webhookUrl': 'file:///etc/passwd'}})
check(cfg['autoSign']['pollIntervalSec'] == 600, 'pollIntervalSec 上限钳制到 600')
check(cfg['autoSign']['webhookUrl'] == 'https://example.com/hook', '非法 scheme 不得覆盖原 webhookUrl')


# ---- 2. Webhook payload 构造 ---------------------------------------------
print('--- 2. Webhook 多渠道 payload 适配 ---')
_, p_ding = autosign._build_webhook_payload('https://oapi.dingtalk.com/robot/send?access_token=replay', '标题', '正文')
check(p_ding.get('msgtype') == 'text' and '标题' in p_ding['text']['content'], '钉钉格式正确')

_, p_wx = autosign._build_webhook_payload('https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=replay', '标题', '正文')
check(p_wx.get('msgtype') == 'text', '企业微信格式正确')

_, p_fs = autosign._build_webhook_payload('https://open.feishu.cn/open-apis/bot/v2/hook/replay', '标题', '正文')
check(p_fs.get('msg_type') == 'text', '飞书格式正确')

_, p_sct = autosign._build_webhook_payload('https://sctapi.ftqq.com/replay.send', '标题', '正文')
check(p_sct.get('title') == '标题' and p_sct.get('desp') == '正文', 'Server酱格式正确')

_, p_bark = autosign._build_webhook_payload('https://api.day.app/replay', '标题', '正文')
check(p_bark.get('title') == '标题' and p_bark.get('body') == '正文', 'Bark 格式正确')


# ---- 3. IM 秒签 + 人工验证拦截 + 去重 ------------------------------------
print('--- 3. 学习通 IM 秒签与人工介入通知 ---')


class FakeCxSigner:
    def __init__(self):
        self.sign_calls = []
        self.described = {}
        self.sign_results = {}
        self.scan_items = []
        self.api = type('Api', (), {'active_info': lambda _self, aid: {}})()

    def _describe(self, course, act):
        aid = act['activeId']
        return dict(self.described[aid])

    def sign(self, item, **kw):
        # autosign 会带着课程记忆里的地址/坐标调用；fake 只要接住就行
        aid = item['activeId']
        self.sign_calls.append(aid)
        return dict(self.sign_results.get(aid, {'ok': True, 'status': 'signed', 'detail': '签到成功', 'needs': []}))


class FakeCxState:
    def __init__(self, signer):
        self.logged_in = True
        self.signer = signer

    def sync_location(self):
        pass

    def scan(self, force=True):
        return {'ok': True, 'signs': list(self.signer.scan_items)}


class FakeYktStore:
    def load_checked(self):
        return {'L1': '21:55:00'}


class FakeYktApi:
    def __init__(self):
        self.store = FakeYktStore()
        self.calls = []
        self.kwargs_calls = []
        self.responses = {}

    def signin_full(self, lid, cid, name, **kw):
        self.calls.append((lid, kw.get('sign_mode')))
        self.kwargs_calls.append(dict(kw))
        return dict(self.responses[lid])


class FakeYktState:
    def __init__(self, api):
        self.logged_in = True
        self.busy = False
        self.lock = threading.RLock()
        self.ykt = api
        self.lessons = []

    def refresh(self, force=False):
        pass


now_box = [10000.0]
webhooks = []
webhooks_done = threading.Event()


def fake_webhook(url, title, content, level='info'):
    webhooks.append((url, title, content, level))
    webhooks_done.set()
    return True, 'HTTP 200'


settings_state = {
    'cx': {'autoSign': True},
    'ykt': {'signMode': 'app', 'autoSign': True},
    'autoSign': {'pollIntervalSec': 180, 'webhookUrl': 'https://example.com/hook'},
}

cx_signer = FakeCxSigner()
cx_state = FakeCxState(cx_signer)
ykt_api = FakeYktApi()
ykt_state = FakeYktState(ykt_api)

engine = autosign.AutoSignEngine(
    get_settings=lambda: settings_state,
    get_cx=lambda: cx_state,
    get_ykt=lambda: ykt_state,
    webhook_sender=fake_webhook,
    clock=lambda: now_box[0],
    rng=lambda a, b: 1.0,
)

# 3a. 普通签到：IM 秒签直接成功
cx_signer.described['A1'] = {
    'activeId': 'A1', 'courseId': 'C1', 'courseName': '高等数学', 'name': '普通签到',
    'signType': 'normal', 'signed': False, 'canAuto': True, 'missing': [],
    'needCaptcha': False, 'endTime': 0,
}
r1 = engine.process_im_item({'activeId': 'A1', 'courseId': 'C1', 'courseName': '高等数学'}, realtime=True)
check(r1 and r1['status'] == 'signed', 'IM 秒签普通签到成功')
check(cx_signer.sign_calls == ['A1'], '仅调用了一次 sign')

# 重复 IM 推送不重复签
r1_dup = engine.process_im_item({'activeId': 'A1', 'courseId': 'C1', 'courseName': '高等数学'}, realtime=True)
check(r1_dup and r1_dup['status'] == 'already', '重复 IM 活动自动去重')
check(cx_signer.sign_calls == ['A1'], '去重后未再次提交')

# 3b. 带验证码（showVCode=1）活动：绝不绕过，直接报 need_action 通知人工
cx_signer.described['A_CAP'] = {
    'activeId': 'A_CAP', 'courseId': 'C2', 'courseName': '大学物理', 'name': '位置签到',
    'signType': 'location', 'signed': False, 'canAuto': False, 'missing': ['验证码'],
    'needCaptcha': True, 'endTime': 0,
}
r_cap = engine.process_im_item({'activeId': 'A_CAP', 'courseId': 'C2', 'courseName': '大学物理'}, realtime=True)
check(r_cap and r_cap['status'] == 'need_action', '验证码活动正确拦截为 need_action')
check('A_CAP' not in cx_signer.sign_calls, '验证码活动未尝试绕过提交')

# 3c. 服务端动态返回 validate_ 验证码要求：立即停止自动重试
cx_signer.described['A_DYN'] = {
    'activeId': 'A_DYN', 'courseId': 'C3', 'courseName': '线性代数', 'name': '普通签到',
    'signType': 'normal', 'signed': False, 'canAuto': True, 'missing': [],
    'needCaptcha': False, 'endTime': 0,
}
cx_signer.sign_results['A_DYN'] = {
    'ok': False, 'status': 'need', 'detail': '要验证码', 'needs': ['验证码'],
}
r_dyn1 = engine.process_im_item({'activeId': 'A_DYN', 'courseId': 'C3'}, realtime=True)
r_dyn2 = engine.process_im_item({'activeId': 'A_DYN', 'courseId': 'C3'}, realtime=True)
check(r_dyn1 and r_dyn1['status'] == 'need_action', '动态验证码回执转为 need_action')
check(r_dyn2 and r_dyn2['status'] == 'exhausted', '动态验证码后不再自动重试')
check(cx_signer.sign_calls.count('A_DYN') == 1, '动态验证码活动只尝试一次即交由人工')

snap_mid = engine.status_payload()
check(snap_mid['stats']['needAction'] == 2, f'此时待人工应为 2，实际 {snap_mid["stats"]["needAction"]}')
cap_ev = next((e for e in snap_mid['events'] if e.get('refId') == 'A_CAP'), None)
check(bool(cap_ev and cap_ev.get('item') and cap_ev['item'].get('needCaptcha')),
      'need_action 事件应附带 item 供前端直接弹出人工验证')

# 手动完成 A_CAP 签到后，对应 need_action 应立即翻为 signed 并减少待人工计数
resolved_n = engine.mark_resolved('cx', 'A_CAP', detail='手动签到成功')
check(resolved_n == 1, 'mark_resolved 成功同步翻正 A_CAP 记录')
check(engine.status_payload()['stats']['needAction'] == 1, '手动签完 A_CAP 后待人工降为 1')


# ---- 4. 低频兜底轮询（学习通 + 雨课堂） ----------------------------------
print('--- 4. 学习通与雨课堂低频轮询兜底 ---')
cx_signer.scan_items = [
    {
        'activeId': 'A_POLL', 'courseId': 'C4', 'courseName': '数据结构', 'name': '位置签到',
        'signType': 'location', 'signed': False, 'canAuto': True, 'missing': [],
        'needCaptcha': False, 'endTime': 0,
    },
]
pcx = engine.poll_cx_once()
check(pcx.get('ok') and pcx.get('signed') == 1, '学习通兜底轮询成功补签 1 条')

ykt_state.lessons = [
    {'lessonId': 'L1', 'classroomId': 'R1', 'name': '操作系统', 'checkedAt': '', 'signinStatus': 0},
    {'lessonId': 'L2', 'classroomId': 'R2', 'name': '计算机网络', 'checkedAt': '', 'signinStatus': 0},
    {'lessonId': 'L3', 'classroomId': 'R3', 'name': '离散数学', 'checkedAt': '', 'signinStatus': 0},
]
ykt_api.responses = {
    'L1': {'ok': True, 'status': 'checked', 'detail': '已进班且老师已发起签到'},
    'L2': {'ok': True, 'status': 'joined', 'detail': '进班成功，老师还没发起签到'},
    'L3': {'ok': False, 'status': 'need_scan', 'detail': '动态二维码签到：需手机扫码'},
}
pykt = engine.poll_ykt_once()
check(pykt.get('ok') and pykt.get('signed') == 1 and pykt.get('needAction') == 1,
      f'雨课堂轮询判定正确：{pykt}')
check(ykt_state.lessons[0]['signinStatus'] == 1, '雨课堂签到成功后同步回写 lesson 状态')

# 冷却期内再次轮询不重复打 L1/L2/L3
calls_before = len(ykt_api.calls)
engine.poll_ykt_once()
check(len(ykt_api.calls) == calls_before, '冷却期内不重复提交雨课堂签到')

# 推进时间超过 joined 冷却后，L2 会复查（老师此时发起了签到）
now_box[0] += autosign.YKT_JOINED_COOLDOWN + 5
ykt_api.responses['L2'] = {'ok': True, 'status': 'checked', 'detail': '签到成功'}
pykt2 = engine.poll_ykt_once()
check(pykt2.get('signed') == 1, 'joined 冷却到期后成功补签 L2')

# 等待异步 Webhook 线程落盘
time.sleep(0.15)
snap = engine.status_payload()
check(snap['stats']['signed'] == 4, f'统计已签应为 4，实际 {snap["stats"]["signed"]}')
# A_CAP 已手动消掉，A_DYN 在轮询同步中已消掉，仅剩雨课堂 L3 仍为待人工
check(snap['stats']['needAction'] == 1, f'统计当前待人工应为 1，实际 {snap["stats"]["needAction"]}')
check(len(webhooks) >= 4, f'Webhook 异步推送触发次数正常（{len(webhooks)} 次）')

print('--- 7. 跟踪表超期自动淘汰 ---')
old_now = now_box[0]
with engine.lock:
    engine._cx_track['OLD_ACT'] = {'done': True, 'updated_at': old_now - 90000}
    engine._cx_track['FRESH_ACT'] = {'done': False, 'updated_at': old_now - 60}
removed = engine._prune_tracks(old_now, ttl=86400.0)
check(removed >= 1 and 'OLD_ACT' not in engine._cx_track, '超过 24 小时的旧跟踪记录应被清理')
check('FRESH_ACT' in engine._cx_track, '近期跟踪记录应保留')

print('--- 8. 手动雨课堂签到补记战报 ---')


def _ykt_signed_count():
    return sum(1 for e in engine._events
               if e.get('platform') == 'ykt' and e.get('status') in ('signed', 'already'))


mem_before = _ykt_signed_count()
ev1 = engine.record_manual_ykt('L_MANUAL', '高等数学·手动', '手动签到成功')
check(ev1 is not None and ev1.get('platform') == 'ykt' and ev1.get('status') == 'signed',
      '手动签到写入 ykt/signed 事件')
check(_ykt_signed_count() == mem_before + 1, '事件表已签 +1')
ev2 = engine.record_manual_ykt('L_MANUAL', '高等数学·手动', '重复点击')
check(ev2 is not None and ev2.get('id') == ev1.get('id'), '同一天同一课堂返回原事件')
check(_ykt_signed_count() == mem_before + 1, '重复手动签到不重复计数')
check(any(r.get('refId') == 'L_MANUAL' for r in engine._events), '事件表含该课堂 refId')
ev3 = engine.record_manual_signin('cx', 'CX_MANUAL', '高数·学习通', '签到成功')
check(ev3 is not None and ev3.get('platform') == 'cx', '学习通手动签到也写入事件')
check(engine.record_manual_signin('cx', 'CX_MANUAL', '重复').get('id') == ev3.get('id'),
      '学习通同一天同一活动去重')
report = engine.report_payload()
check(report.get('totalSigned', 0) >= 1, '战报接口能统计到雨课堂签到')

print('--- 9. 战报补录今日已签 ---')
today = time.strftime('%m-%d', time.localtime(now_box[0]))
bf_before = _ykt_signed_count()
check(engine.backfill_ykt_today([
    {'lessonId': 'L_BF1', 'name': '补录课·今天', 'checkedAt': today + ' 08:10'},
]) == 1, '今天已签的课堂补录 1 条')
check(_ykt_signed_count() == bf_before + 1, '补录后事件表已签 +1')
check(engine.backfill_ykt_today([
    {'lessonId': 'L_BF1', 'name': '补录课·今天', 'checkedAt': today + ' 08:10'},
]) == 0, '重复补录不新增')
old_day = '12-31' if not today.startswith('12-31') else '01-01'
check(engine.backfill_ykt_today([
    {'lessonId': 'L_OLD', 'name': '旧课', 'checkedAt': old_day + ' 08:00'},
]) == 0, '非今天的记录不补录')
check(engine.backfill_ykt_today([
    {'lessonId': 'L_NONAME', 'checkedAt': today + ' 09:00'},
]) == 0, '没有课程名时不补录')
engine.record_manual_signin('ykt', 'L_BADNAME', '课堂 1234567890', '补录')
rep2 = engine.report_payload()
check(all(not (str(c.get('name') or '').startswith('课堂 ')
               and str(c.get('name') or '')[3:].isdigit())
          for c in (rep2.get('topCourses') or [])), '高频课程列表不展示 lessonId 兜底名')

print('--- 11. AI 自动作答（自适应提交点：限时 50%~85%） ---')


class _FakeCred:
    bearer = 'bearer-x'


class AiYktApi(FakeYktApi):
    def __init__(self):
        super().__init__()
        self.submitted = []
        self.questions_resp = {}
        self.cur_si = {}          # lid -> 当前放映页 si（1-based）

    def questions(self, lid, wait=4.0):
        # 第三个返回值是当前放映页 si（1-based，0=没拿到）
        return list(self.questions_resp.get(lid) or []), '', self.cur_si.get(lid, 0)

    def submit_auto(self, pid, ptype, result, dt, bearer='', lesson_id=''):
        self.submitted.append((pid, ptype, result, dt, lesson_id))
        return {'ok': True}

    def creds_for(self, lid):
        return _FakeCred()


ai_api = AiYktApi()
ai_state = FakeYktState(ai_api)
settings_state['ykt']['aiAutoAnswer'] = True
settings_state['ai'] = {
    'provider': 'custom', 'protocol': 'openai',
    'baseUrl': 'http://127.0.0.1:1/v1', 'model': 'm', 'apiKey': '',
}
ai_engine = autosign.AutoSignEngine(
    get_settings=lambda: settings_state,
    get_cx=lambda: cx_state,
    get_ykt=lambda: ai_state,
    webhook_sender=lambda *a, **k: True,
    clock=lambda: now_box[0],
    rng=lambda a, b: 1.0,
)
ai_state.lessons = [{'lessonId': 'Q1', 'name': '概率论', 'checkedAt': '服务器'}]
base = int(now_box[0]) + 1000
now_box[0] = base
ai_api.questions_resp['Q1'] = [{
    'problemId': 'P1', 'problemType': 1, 'typeName': '单选',
    'body': '题干', 'options': [{'key': 'A', 'value': '甲'}, {'key': 'C', 'value': '丙'}],
    'dt': base, 'limitSec': 100, 'extendSec': 0,
    'unlimited': False, 'closed': False, 'answered': False,
}]
_orig_ai = autosign.aihelper.explain_question
autosign.aihelper.explain_question = lambda cfg, **kw: {'ok': True, 'suggested': 'C'}
try:
    now_box[0] = base + 50
    r = ai_engine.poll_ykt_questions_once()
    check(r.get('handled') == 0 and not ai_api.submitted, '未到 65% 不提交')
    check('P1' in ai_engine._q_pending, '未到点的题已缓存快照')

    now_box[0] = base + 65
    n = ai_engine._run_due_questions(now_box[0])
    check(n == 1 and len(ai_api.submitted) == 1 and ai_api.submitted[0][0] == 'P1',
          '65% 到点直接提交（不重新拉题）')
    check(ai_api.submitted[0][2] == ['C'], '答案映射正确（单选的 result 也是数组）')

    now_box[0] = base + 80
    ai_engine.poll_ykt_questions_once()
    check(len(ai_api.submitted) == 1, '同一题只提交一次')

    ai_api.questions_resp['Q1'] = [{
        'problemId': 'P2', 'problemType': 5, 'typeName': '主观',
        'body': '简述', 'options': [], 'dt': base, 'limitSec': 100,
        'extendSec': 0, 'unlimited': False, 'closed': False, 'answered': False,
    }]
    now_box[0] = base + 90
    n0 = len([e for e in ai_engine._events if e.get('status') == 'notice'])
    ai_engine.poll_ykt_questions_once()
    notices = [e for e in ai_engine._events if e.get('status') == 'notice']
    check(len(notices) == n0 + 1 and notices[-1].get('refId') == 'P2',
          '主观题只发提醒不提交')
    check(len(ai_api.submitted) == 1, '主观题不自动提交')

    ai_engine.poll_ykt_questions_once()
    check(len([e for e in ai_engine._events if e.get('status') == 'notice']) == n0 + 1,
          '主观题提醒只发一次')

    autosign.aihelper.explain_question = lambda cfg, **kw: {'ok': False, 'error': 'no key'}
    _orig_backoff = autosign.AI_ANSWER_RETRY
    autosign.AI_ANSWER_RETRY = (1.0, 1.0, 1.0)
    ai_api.questions_resp['Q1'] = [{
        'problemId': 'P3', 'problemType': 1, 'typeName': '单选',
        'body': '题干', 'options': [{'key': 'A', 'value': '甲'}],
        'dt': base + 200, 'limitSec': 100, 'extendSec': 0,
        'unlimited': False, 'closed': False, 'answered': False,
    }]
    now_box[0] = base + 208
    ai_engine.poll_ykt_questions_once()      # 先发现，存快照，到提交点再调 AI
    for delta in (257, 258, 259):
        now_box[0] = base + delta
        ai_engine.poll_ykt_questions_once()
    pre_notice = [e for e in ai_engine._events
                  if e.get('status') == 'notice' and e.get('refId') == 'P3'
                  and e.get('trigger') == 'AI 自动答题预告']
    final_notice = [e for e in ai_engine._events
                    if e.get('status') == 'notice' and e.get('refId') == 'P3'
                    and e.get('trigger') != 'AI 自动答题预告']
    check(len(pre_notice) == 1, '排程进入倒计时应发一次即将自动提交预告')
    check(len(final_notice) == 1, 'AI 连续失败后发一次人工提醒')
    check(len(ai_api.submitted) == 1, 'AI 失败不提交')
    autosign.AI_ANSWER_RETRY = _orig_backoff

    # 预生成：课件里的未发布题先备答案，发布后直接用
    ai_api.lesson_info_resp = {'Q1': [{'slides': [
        {'index': 3, 'problem': {
            'problemId': 'P4', 'problemType': 1, 'typeName': '单选',
            'body': '预埋题：选 B',
            'options': [{'key': 'A', 'value': '甲'}, {'key': 'B', 'value': '乙'}],
        }},
    ]}]}
    ai_api.lesson_info = lambda lid: list(ai_api.lesson_info_resp.get(lid) or [])
    calls = {'n': 0}

    def fake_ai_ok(cfg, **kw):
        calls['n'] += 1
        return {'ok': True, 'suggested': 'B'}

    autosign.aihelper.explain_question = fake_ai_ok
    ai_engine._prepare_from_presentation(ai_state, 'Q1')
    while ai_engine._q_prepare_q:
        p_pid, p_prob = ai_engine._q_prepare_q.popleft()
        ai_engine._prepare_one(p_pid, p_prob)
        ai_engine._q_prepare_set.discard(p_pid)
    check('P4' in ai_engine._q_answers
          and ai_engine._q_answers['P4']['answer'] == 'B', '未发布题提前备好答案')
    check(calls['n'] == 1, '预生成只调一次 AI')

    ai_api.questions_resp['Q1'] = [{
        'problemId': 'P4', 'problemType': 1, 'typeName': '单选',
        'body': '预埋题：选 B',
        'options': [{'key': 'A', 'value': '甲'}, {'key': 'B', 'value': '乙'}],
        'dt': base + 300, 'limitSec': 100, 'extendSec': 0,
        'unlimited': False, 'closed': False, 'answered': False,
    }]
    now_box[0] = base + 365
    ai_engine.poll_ykt_questions_once()
    check(calls['n'] == 1, '发布后用预生成答案，不再调 AI')
    check(ai_engine._q_pending.get('P4', {}).get('submit_at') == base + 367,
          '预生成答案发现后 2 秒提交')
    now_box[0] = base + 367
    ai_engine._run_due_questions(now_box[0])
    check(ai_api.submitted[-1][0] == 'P4' and ai_api.submitted[-1][2] == ['B'],
          '预生成答案直接提交')

    # 60 秒短题：提交点提前到 30 秒（50%），留 30 秒余量
    ai_api.questions_resp['Q1'] = [{
        'problemId': 'P5', 'problemType': 1, 'typeName': '单选',
        'body': '短题', 'options': [{'key': 'A', 'value': '甲'}],
        'dt': base + 500, 'limitSec': 60, 'extendSec': 0,
        'unlimited': False, 'closed': False, 'answered': False,
    }]
    now_box[0] = base + 520
    ai_engine.poll_ykt_questions_once()
    check('P5' in ai_engine._q_pending
          and ai_engine._q_pending['P5']['submit_at'] == base + 528,
          '60 秒题发现晚时提前到 28 秒（留 8 秒准备）')
    now_box[0] = base + 527
    ai_engine._run_due_questions(now_box[0])
    check(not any(s[0] == 'P5' for s in ai_api.submitted), '未到提交点不交')
    now_box[0] = base + 528
    ai_engine._run_due_questions(now_box[0])
    check(any(s[0] == 'P5' for s in ai_api.submitted), '60 秒题到点提交')

    # 截止后的容错缓冲期：服务端不在倒计时归零瞬间掐接口，只要老师没结束作答
    # 就还能收。所以 due 之后、due + AI_ANSWER_GRACE_SEC 之内依然要提交。
    ai_api.questions_resp['Q1'] = [{
        'problemId': 'P6', 'problemType': 1, 'typeName': '单选',
        'body': '缓冲期题', 'options': [{'key': 'A', 'value': '甲'}],
        'dt': base + 1000, 'limitSec': 60, 'extendSec': 0,
        'unlimited': False, 'closed': False, 'answered': False,
    }]
    # 截止 = base+1000+60 = base+1060。取 base+1100（超时 40 秒，仍在缓冲期）
    now_box[0] = base + 1100
    before_n = len(ai_api.submitted)
    ai_engine.poll_ykt_questions_once()
    check(any(s[0] == 'P6' for s in ai_api.submitted[before_n:]),
          '超时 40 秒（缓冲期内）仍然提交')

    # 已发布的题**不按页过滤**：老师翻到第 11 页之后，才发布挂在第 5 页的题，
    # 这道题仍然是"当前要作答"的，不能当历史题丢掉。
    ai_api.cur_si['Q1'] = 11          # 老师在第 11 页（1-based）
    ai_api.questions_resp['Q1'] = [
        {'problemId': 'OLD1', 'problemType': 1, 'typeName': '单选',
         'body': '第 5 页的题（老师翻页后才发布）',
         'options': [{'key': 'A', 'value': '甲'}],
         'dt': base + 3000, 'limitSec': 600, 'extendSec': 0,
         'index': 4, 'unlimited': False, 'closed': False, 'answered': False},
        {'problemId': 'NEW1', 'problemType': 1, 'typeName': '单选',
         'body': '当前页附近的题', 'options': [{'key': 'A', 'value': '甲'}],
         'dt': base + 3000, 'limitSec': 600, 'extendSec': 0,
         'index': 12, 'unlimited': False, 'closed': False, 'answered': False},
    ]
    # 先让它在 base+3010 被发现（记 found_at），再到提交点后触发
    now_box[0] = base + 3010
    ai_engine.poll_ykt_questions_once()
    now_box[0] = base + 3550          # 已过自适应提交点（约 base+3500），未到截止
    before_n = len(ai_api.submitted)
    ai_engine.poll_ykt_questions_once()
    submitted_now = [x[0] for x in ai_api.submitted[before_n:]]
    check('OLD1' in submitted_now,
          '已发布题即使页号早于当前页也要提交（页号不能当历史判据）')
    check('NEW1' in submitted_now, '当前页附近的题正常提交')

    # 不限时题：三种策略（notice / delay / ai）
    ai_api.questions_resp['Q1'] = [{
        'problemId': 'U1', 'problemType': 1, 'typeName': '单选',
        'body': '不限时题', 'options': [{'key': 'A', 'value': '甲'}],
        'dt': base + 4000, 'limitSec': 0, 'extendSec': 0,
        'unlimited': True, 'closed': False, 'answered': False,
    }]
    settings_state['ykt']['unlimitedMode'] = 'notice'
    now_box[0] = base + 4010
    before_n = len(ai_api.submitted)
    ai_engine.poll_ykt_questions_once()
    check(not any(x[0] == 'U1' for x in ai_api.submitted[before_n:]),
          '不限时题 notice 模式不提交')

    settings_state['ykt']['unlimitedMode'] = 'delay'
    settings_state['ykt']['unlimitedDelayMin'] = 5
    now_box[0] = base + 4020
    ai_engine.poll_ykt_questions_once()          # 未到点，存 pending
    before_n = len(ai_api.submitted)
    now_box[0] = base + 4310                      # dt+300s 之后
    ai_engine._run_due_questions(now_box[0])
    check(any(x[0] == 'U1' for x in ai_api.submitted[before_n:]),
          '不限时题 delay 模式到点提交')

    # 不限时题 ai 模式：异常大 estMinutes 应被钳制到 120 分钟，且 expire_at=0 不被提前清理
    _prev_ai = autosign.aihelper.explain_question

    def _huge_est_ai(*a, **k):
        return {'ok': True, 'suggested': 'A', 'explanation': '估时异常大', 'estMinutes': 9999}
    autosign.aihelper.explain_question = _huge_est_ai
    settings_state['ykt']['unlimitedMode'] = 'ai'
    ai_api.questions_resp['Q1'] = [{
        'problemId': 'U_AI', 'problemType': 1, 'typeName': '单选',
        'body': '不限时 AI 估时题', 'options': [{'key': 'A', 'value': '甲'}],
        'dt': base + 5000, 'limitSec': 0, 'extendSec': 0,
        'unlimited': True, 'closed': False, 'answered': False,
    }]
    now_box[0] = base + 5010
    ai_engine.poll_ykt_questions_once()
    snap_u = ai_engine._q_pending.get('U_AI')
    check(bool(snap_u) and snap_u['submit_at'] == base + 5000 + 120 * 60,
          '不限时题 AI 估时上限应钳制在 120 分钟')
    # 即使超过 submit_at + 60 秒（未答），expire_at == 0 的快照仍应保留而非被误清
    ai_api.questions_resp['Q1'] = []
    now_box[0] = base + 5000 + 120 * 60 + 120
    ai_engine.poll_ykt_questions_once()
    check('U_AI' in ai_engine._q_pending,
          '不限时题 expire_at=0 快照不得被截止清理逻辑误删')
    ai_engine._q_pending.pop('U_AI', None)
    autosign.aihelper.explain_question = _prev_ai

    settings_state['ykt']['unlimitedMode'] = 'notice'
    settings_state['ykt'].pop('unlimitedDelayMin', None)
    ai_api.questions_resp['Q1'] = []

    # 已收题 / 已作答才是真正的"历史题"：不处理
    ai_api.questions_resp['Q1'] = [
        {'problemId': 'DONE1', 'problemType': 1, 'typeName': '单选',
         'body': '已收题', 'options': [{'key': 'A', 'value': '甲'}],
         'dt': base + 3000, 'limitSec': 600, 'extendSec': 0,
         'index': 4, 'unlimited': False, 'closed': True, 'answered': False},
        {'problemId': 'DONE2', 'problemType': 1, 'typeName': '单选',
         'body': '已作答', 'options': [{'key': 'A', 'value': '甲'}],
         'dt': base + 3000, 'limitSec': 600, 'extendSec': 0,
         'index': 12, 'unlimited': False, 'closed': False, 'answered': True},
    ]
    before_n = len(ai_api.submitted)
    ai_engine.poll_ykt_questions_once()
    now_box[0] = base + 3560
    ai_engine.poll_ykt_questions_once()
    ai_engine._run_due_questions(now_box[0])
    done_ids = [x[0] for x in ai_api.submitted[before_n:]]
    check('DONE1' not in done_ids, '已收题的题不处理')
    check('DONE2' not in done_ids, '已作答的题不处理')
    ai_api.cur_si['Q1'] = 0
    ai_api.questions_resp['Q1'] = []

    # 超过缓冲期（due + GRACE）就真放弃
    ai_api.questions_resp['Q1'] = [{
        'problemId': 'P7', 'problemType': 1, 'typeName': '单选',
        'body': '过缓冲期题', 'options': [{'key': 'A', 'value': '甲'}],
        'dt': base + 2000, 'limitSec': 60, 'extendSec': 0,
        'unlimited': False, 'closed': False, 'answered': False,
    }]
    # 截止 = base+2060；缓冲期 = +120 → base+2180。取 base+2200 已超
    now_box[0] = base + 2200
    before_n = len(ai_api.submitted)
    ai_engine.poll_ykt_questions_once()
    check(not any(s[0] == 'P7' for s in ai_api.submitted[before_n:]),
          '超过缓冲期不再提交')
finally:
    autosign.aihelper.explain_question = _orig_ai

print('--- 12. 雨课堂按课程延迟 ---')


class DelayYktApi(AiYktApi):
    def rollcall(self, lid, cid):
        return 1, '', False


delay_api = DelayYktApi()
delay_state = FakeYktState(delay_api)
delay_state.lessons = [{'lessonId': 'L_D', 'courseId': 'C_YKT', 'name': '雨课堂课', 'checkedAt': ''}]
settings_state['autoSign']['courseRules'] = {
    'C_YKT': {'mode': 'delay', 'delaySec': 60, 'courseName': '雨课堂课'}}
delay_api.responses['L_D'] = {'ok': True, 'status': 'checked', 'detail': '签到成功'}
delay_engine = autosign.AutoSignEngine(
    get_settings=lambda: settings_state,
    get_cx=lambda: cx_state,
    get_ykt=lambda: delay_state,
    webhook_sender=lambda *a, **k: True,
    clock=lambda: now_box[0],
    rng=lambda a, b: 1.0,
)
_t0 = base + 3000
now_box[0] = _t0
delay_engine.poll_ykt_once()
check(len(delay_api.calls) == 0, '雨课堂延迟期内不签')
now_box[0] = _t0 + 30
delay_engine.poll_ykt_once()
check(len(delay_api.calls) == 0, '雨课堂 30s 仍未到点')
now_box[0] = _t0 + 61
delay_engine.poll_ykt_once()
check(len(delay_api.calls) == 1, '雨课堂到点后自动签')

print('--- 13. 教务课表联动：提醒去重与跨平台课名策略 ---')
import datetime as _dt_jw
_jw_day = _dt_jw.datetime(2026, 9, 7, 7, 52)
_jw_ts = time.mktime(_jw_day.timetuple())
_jw_payload = {
    'week1Monday': '2026-09-07',
    'layout': [{'index': 1, 'startTime': '08:00', 'endTime': '08:50'}],
    'courses': [
        {'name': '高等数学(1)', 'room': '翡翠科教楼A101', 'teachers': '陈老师',
         'weekday': 1, 'startUnit': 1, 'endUnit': 1, 'startTime': '08:00', 'endTime': '08:50', 'weeks': [1]},
    ],
    'exams': [
        {'name': '线性代数期末', 'dateTime': '2026-09-08 09:00', 'place': '西二201', 'seatNo': '12'},
    ],
}
settings_state['autoSign']['courseRules'] = {
    'jw:高等数学': {'mode': 'manual', 'delaySec': 0, 'courseName': '高等数学'},
}
_jw_engine = autosign.AutoSignEngine(
    get_settings=lambda: settings_state,
    get_cx=lambda: cx_state,
    get_ykt=lambda: delay_state,
    get_jw=lambda: _jw_payload,
    webhook_sender=lambda *a, **k: True,
    clock=lambda: _jw_ts,
)
_emitted_1 = _jw_engine.check_jw_reminders_once(_jw_ts)
_emitted_2 = _jw_engine.check_jw_reminders_once(_jw_ts)
check(_emitted_1 == 2, f'应发出 1 条课前提醒 + 1 条考前提醒，实际 {_emitted_1}')
check(_emitted_2 == 0, f'同一天重复检查不应重复提醒，实际 {_emitted_2}')
_matched_rule = _jw_engine._course_rule({'courseId': 'OTHER_PLATFORM_ID', 'name': '高等数学（实验）'})
check(_matched_rule.get('mode') == 'manual', '按教务课名配置的策略应跨平台匹配生效')

print('--- 14. 通知语义路由与外校空教务降级 ---')
check(autosign._resolve_notice_title('教务课表') == '上课提醒', '课表触发应归类为上课提醒')
check(autosign._resolve_notice_title('教务考试') == '考前提醒', '考试触发应归类为考前提醒')
check(autosign._resolve_notice_title('通知测试') == '通知测试', '测试触发应归类为通知测试')
check(autosign._resolve_notice_title('轮询', detail='按课程策略仅提醒，请手动签到') == '手动签到提醒', '仅提醒策略应归类为手动签到提醒')
check(autosign._resolve_notice_title('AI监测', name='高数', detail='主观题已发布') == '随堂题提醒', 'AI 主观题应归类为随堂题提醒')
_test_ev = _jw_engine.emit_test_notice(mode='banner')
check(_test_ev.get('status') == 'notice' and _test_ev.get('notifyMode') == 'banner', 'emit_test_notice 应写入 notifyMode=banner 的 notice 事件')
check(_jw_engine.status_payload().get('remindersActive') is True, '有教务缓存且开启提醒时 remindersActive 应为 True')
_no_jw_engine = autosign.AutoSignEngine(
    get_settings=lambda: settings_state,
    get_cx=lambda: cx_state,
    get_ykt=lambda: delay_state,
    get_jw=lambda: {'courses': [], 'exams': []},
    clock=lambda: _jw_ts,
)
check(_no_jw_engine.check_jw_reminders_once(_jw_ts) == 0, '外校空教务应安静返回 0 条提醒')
check(_no_jw_engine.status_payload().get('remindersActive') is False, '无教务缓存时 remindersActive 应为 False')

print('--- 15. 免扫码实验开关透传到自动签到 signin_full ---')
sf_api = FakeYktApi()
sf_state = FakeYktState(sf_api)
sf_state.lessons = [{'lessonId': 'L_SF', 'classroomId': 'R_SF', 'name': '免扫码课',
                     'checkedAt': '', 'signinStatus': 0}]
sf_api.responses = {'L_SF': {'ok': True, 'status': 'checked', 'detail': '签到成功'}}
settings_state['ykt']['scanFreeFirst'] = True
sf_engine = autosign.AutoSignEngine(
    get_settings=lambda: settings_state,
    get_cx=lambda: cx_state,
    get_ykt=lambda: sf_state,
    webhook_sender=lambda *a, **k: True,
    clock=lambda: now_box[0],
    rng=lambda a, b: 1.0,
)
sf_engine.poll_ykt_once()
check(len(sf_api.kwargs_calls) == 1
      and sf_api.kwargs_calls[-1].get('scan_free_first') is True,
      f'开启 scanFreeFirst 应透传给 signin_full（实际 {sf_api.kwargs_calls}）')
settings_state['ykt']['scanFreeFirst'] = False
sf_state.lessons = [{'lessonId': 'L_SF2', 'classroomId': 'R_SF2', 'name': '普通课',
                     'checkedAt': '', 'signinStatus': 0}]
sf_api.responses['L_SF2'] = {'ok': True, 'status': 'checked', 'detail': '签到成功'}
sf_engine.poll_ykt_once()
check(sf_api.kwargs_calls[-1].get('scan_free_first') is False,
      f'关闭时应传 False（实际 {sf_api.kwargs_calls[-1]}）')

print('--- 16. 自动提交第一时间预告（限时/不限时去重 + <=5s 跳过） ---')
pre_api = AiYktApi()
pre_state = FakeYktState(pre_api)
pre_state.lessons = [{'lessonId': 'Q_PRE', 'courseId': 'C_PRE', 'name': '信号与系统', 'checkedAt': '服务器'}]
pre_engine = autosign.AutoSignEngine(
    get_settings=lambda: settings_state,
    get_cx=lambda: cx_state,
    get_ykt=lambda: pre_state,
    webhook_sender=lambda *a, **k: True,
    clock=lambda: now_box[0],
    rng=lambda a, b: 1.0,
)
_orig_ai_16 = autosign.aihelper.explain_question
try:
    autosign.aihelper.explain_question = lambda cfg, **kw: {
        'ok': True, 'suggested': 'B', 'explanation': '选 B', 'estMinutes': 3,
    }
    # 1) 限时题 rem > 5s：首次排程立即推 1 条预告，二次轮询严格去重
    pre_api.questions_resp['Q_PRE'] = [{
        'problemId': 'PRE_TIMED', 'problemType': 1, 'typeName': '单选',
        'body': '预告测试题', 'options': [{'key': 'A', 'value': '甲'}, {'key': 'B', 'value': '乙'}],
        'dt': base + 9000, 'limitSec': 120, 'extendSec': 0,
        'unlimited': False, 'closed': False, 'answered': False,
    }]
    now_box[0] = base + 9005
    pre_engine.poll_ykt_questions_once()
    pre_engine.poll_ykt_questions_once()
    timed_pre = [e for e in pre_engine._events
                 if e.get('refId') == 'PRE_TIMED' and e.get('trigger') == 'AI 自动答题预告']
    check(len(timed_pre) == 1 and '即将于' in timed_pre[0].get('detail', ''),
          f'限时题排程应只推一次即将自动提交预告（实际 {len(timed_pre)} 条）')

    # 2) 限时题 rem <= 5s：跳过预告，防与结果通知连弹
    pre_engine._q_track['PRE_SOON'] = {
        'notified': False, 'answered': False, 'attempts': 0,
        'next_try': 0.0, 'found_at': base + 9000,
    }
    emitted_soon = pre_engine._notify_scheduled_submit(
        'PRE_SOON', '信号与系统', '单选', base + 9004, base + 9000, 'B')
    check(emitted_soon is False, '距离提交 <= 5 秒应跳过预告通知')

    # 3) 不限时题 ai 模式：排程时已知答案，预告文案带出「预计选 B」且去重
    settings_state['ykt']['unlimitedMode'] = 'ai'
    pre_api.questions_resp['Q_PRE'] = [{
        'problemId': 'PRE_UNLIM', 'problemType': 1, 'typeName': '单选',
        'body': '不限时预告题', 'options': [{'key': 'A', 'value': '甲'}, {'key': 'B', 'value': '乙'}],
        'dt': base + 9500, 'limitSec': 0, 'extendSec': 0,
        'unlimited': True, 'closed': False, 'answered': False,
    }]
    now_box[0] = base + 9505
    pre_engine.poll_ykt_questions_once()
    pre_engine.poll_ykt_questions_once()
    unlim_pre = [e for e in pre_engine._events
                 if e.get('refId') == 'PRE_UNLIM' and e.get('trigger') == 'AI 自动答题预告']
    check(len(unlim_pre) == 1 and '预计选 B' in unlim_pre[0].get('detail', ''),
          f'不限时 AI 题预告应带出预计选项且去重（实际 {unlim_pre}）')
    check(autosign._resolve_notice_title('AI 自动答题预告') == '随堂题提醒',
          '雨课堂自动答题预告应归类为随堂题提醒')
    check(autosign._resolve_notice_title('随堂练习自动交题预告') == '随堂题提醒',
          '学习通自动交题预告应归类为随堂题提醒')
finally:
    settings_state['ykt']['unlimitedMode'] = 'notice'
    autosign.aihelper.explain_question = _orig_ai_16

if fails:
    print(f'\n共 {len(fails)} 项失败')
    raise SystemExit(1)
print('\n自动签到引擎全部测试通过')
