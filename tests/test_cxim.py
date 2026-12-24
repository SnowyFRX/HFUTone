"""tests/test_cxim.py —— 纯 Python 环信 MSYNC Protobuf 编解码与自适应降级自检。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))

import autosign
import cxim

fails = []


def check(cond, msg):
    if not cond:
        fails.append(msg)
        print('  [FAIL]', msg)
    else:
        print('  [PASS]', msg)


print('--- 1. JID / Provision / MSync 编解码 ---')
jid_raw = cxim.encode_jid(app_key='cx-dev#cxstudy', name='10086', domain='easemob.com', client_resource='webim_1')
jid_dec = cxim.decode_jid(jid_raw)
check(jid_dec == {'appKey': 'cx-dev#cxstudy', 'name': '10086', 'domain': 'easemob.com', 'clientResource': 'webim_1'},
      'JID 编解码一致')

prov_msync, res = cxim.encode_provision('10086', 'replay_token_val')
ms = cxim.decode_msync(prov_msync)
check(ms['command'] == 3 and len(ms['payload']) > 10, 'Provision MSync command=3 且含 payload')
check(res.startswith('webim_'), 'Provision resource 格式正确')

# 构造服务端返回的 Provision 回执（status.errorCode=0, resource=webim_99）
prov_dl_raw = cxim._pb_bytes(8, cxim._pb_varint(1, 0)) + cxim._pb_str(13, 'webim_99')
prov_dl = cxim.decode_provision_dl(prov_dl_raw)
check(prov_dl['status']['errorCode'] == 0 and prov_dl['resource'] == 'webim_99', 'Provision 回执解码正确')

print('--- 2. CommNotice / CommUnreadDL / CommSyncDL 解码 ---')
notice_raw = cxim._pb_bytes(1, cxim.encode_jid(name='998877', domain='conference.easemob.com'))
q_notice = cxim.decode_notice(notice_raw)
check(q_notice and q_notice['name'] == '998877' and 'conference' in q_notice['domain'], 'CommNotice 队列解码正确')

unread_raw = cxim._pb_bytes(
    2,
    cxim._pb_bytes(1, cxim.encode_jid(name='112233', domain='conference.easemob.com'))
    + cxim._pb_varint(2, 3),
)
queues = cxim.decode_unread_dl(unread_raw)
check(len(queues) == 1 and queues[0]['name'] == '112233' and queues[0]['n'] == 3,
      'CommUnreadDL 未读队列与未读数 n 解码正确')

print('--- 3. Meta -> MessageBody -> 签到活动提取 ---')
att_json = json.dumps({
    'attachmentType': 15,
    'att_chat_course': {
        'aid': 7000182999999,
        'atype': 2,
        'atypeName': '位置签到',
        'title': '签到',
        'url': 'https://mobilelearn.chaoxing.com/newsign/preSign?activePrimaryId=7000182999999',
        'courseInfo': {'courseid': 269364950, 'classid': 160114240, 'coursename': '高等数学'},
    },
}, ensure_ascii=False)
kv_att = cxim._pb_str(1, 'attachment') + cxim._pb_varint(2, 8) + cxim._pb_str(6, att_json)
msg_body = cxim._pb_varint(1, 2) + cxim._pb_bytes(5, kv_att)
meta_sign = cxim._pb_varint(1, 987654321) + cxim._pb_varint(5, 1) + cxim._pb_bytes(6, msg_body)
act = cxim.decode_meta_to_activity(meta_sign)
check(act is not None and act['activeId'] == '7000182999999', '签到 Meta 解码出 activeId')
check(act['courseId'] == '269364950' and act['courseName'] == '高等数学', '课程信息解码完整')
check(act['msgId'] == '987654321', '消息 ID 提取正确')

# Meta 字段 7 = 服务器时间戳（毫秒）；互动解码要带上 msgTime，用于过滤上午旧消息
inter_json = json.dumps({
    'att_chat_course': {
        'aid': 7000188888888, 'atype': 42, 'atypeName': '随堂练习', 'title': '随堂练习',
        'url': 'https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=7000188888888',
        'courseInfo': {'courseid': 269364950, 'classid': 160114240, 'coursename': '高等数学'},
    },
}, ensure_ascii=False)
kv_inter = cxim._pb_str(1, 'attachment') + cxim._pb_varint(2, 8) + cxim._pb_str(6, inter_json)
inter_body = cxim._pb_varint(1, 2) + cxim._pb_bytes(5, kv_inter)
meta_inter = (
    cxim._pb_varint(1, 987654322)
    + cxim._pb_varint(5, 1)
    + cxim._pb_bytes(6, inter_body)
    + cxim._pb_varint(7, 1797500000000)
)
inter = cxim.decode_meta_to_interaction(meta_inter)
check(inter is not None and inter.get('msgTime') == 1797500000000,
      'Meta 字段 7 时间戳解出 msgTime（毫秒）')
inter_hint = cxim.decode_meta_to_interaction(
    cxim._pb_varint(1, 987654323) + cxim._pb_varint(5, 1) + cxim._pb_bytes(6, inter_body),
    ts_hint=1797500000)
check(inter_hint is not None and inter_hint.get('msgTime') == 1797500000000,
      'Meta 缺时间戳时用漫游条目 time 兜底（秒级自动换算毫秒）')

# 自定义标题签到（标题不含“签到”字样但 atype=2/74/54）必须保留
custom_json = json.dumps({
    'att_chat_course': {
        'aid': 7000199999999, 'atype': 2, 'atypeName': '', 'title': '第三周课堂考勤',
        'courseInfo': {'courseid': 10, 'classid': 20, 'coursename': '大学物理'},
    },
}, ensure_ascii=False)
kv_custom = cxim._pb_str(1, 'attachment') + cxim._pb_varint(2, 8) + cxim._pb_str(6, custom_json)
meta_custom = cxim._pb_varint(1, 222) + cxim._pb_varint(5, 1) + cxim._pb_bytes(6, cxim._pb_bytes(5, kv_custom))
act_custom = cxim.decode_meta_to_activity(meta_custom)
check(act_custom is not None and act_custom['activeId'] == '7000199999999',
      '自定义标题但 atype=2 的签到活动被正确识别')

# 非签到消息（作业通知）必须过滤
hw_json = json.dumps({
    'att_chat_course': {
        'aid': 8888, 'atype': 42, 'atypeName': '作业', 'title': '第一次作业',
        'courseInfo': {'courseid': 1, 'classid': 2, 'coursename': '英语'},
    },
}, ensure_ascii=False)
kv_hw = cxim._pb_str(1, 'attachment') + cxim._pb_varint(2, 8) + cxim._pb_str(6, hw_json)
meta_hw = cxim._pb_varint(1, 111) + cxim._pb_varint(5, 1) + cxim._pb_bytes(6, cxim._pb_bytes(5, kv_hw))
check(cxim.decode_meta_to_activity(meta_hw) is None, '非签到活动（作业）被正确过滤')

# CommSyncDL 封包测试：省略 isLast(field 7) 时必须默认 False，避免漏掉下一页和未读游标 ACK
sync_dl_not_last_raw = (
    cxim._pb_bytes(1, cxim._pb_varint(1, 0))
    + cxim._pb_bytes(4, meta_sign)
    + cxim._pb_varint(5, 555666)
    + cxim._pb_bytes(6, cxim.encode_jid(name='998877', domain='conference.easemob.com'))
)
sdl_not_last = cxim.decode_sync_dl(sync_dl_not_last_raw)
check(sdl_not_last['isLast'] is False and sdl_not_last['nextKey'] == 555666,
      'CommSyncDL 省略 isLast 时默认 False（符合 Protobuf 语义）')

sync_dl_raw = sync_dl_not_last_raw + cxim._pb_varint(7, 1)
sdl = cxim.decode_sync_dl(sync_dl_raw)
check(len(sdl['metas']) == 1 and sdl['nextKey'] == 555666 and sdl['isLast'] is True, 'CommSyncDL 显式 isLast=True 解码正确')

print('--- 4. 实时 CommNotice 非阻塞与 nextKey ACK 回归测试 ---')
import base64


def _sockjs_a(pb_bytes: bytes) -> str:
    return 'a' + json.dumps([base64.b64encode(pb_bytes).decode('ascii')])


class _FakeWS:
    """模拟环信服务端：先插一条无 queue 的 rebuild 回执，再推实时 CommNotice，再验 nextKey ACK。"""

    def __init__(self, host, port, path, timeout=10.0):
        self.sent: list[dict] = []
        self.inbox: list[str] = ['o']
        self._closed = False

    def connect(self):
        pass

    def send_text(self, text: str):
        arr = json.loads(text)
        raw = base64.b64decode(arr[0])
        ms = cxim.decode_msync(raw)
        cmd, pl = ms['command'], ms['payload']
        self.sent.append({'cmd': cmd, 'payload': pl})
        if cmd == 3:
            prov_dl = cxim._pb_bytes(8, cxim._pb_varint(1, 0)) + cxim._pb_str(13, 'webim_fake')
            self.inbox.append(_sockjs_a(cxim.encode_msync(3, prov_dl)))
        elif cmd == 1:
            # 首次 UNREAD 返回一个旧队列
            u_pl = cxim._pb_bytes(
                2,
                cxim._pb_bytes(1, cxim.encode_jid(name='old_q', domain=''))
                + cxim._pb_varint(2, 1),
            )
            self.inbox.append(_sockjs_a(cxim.encode_msync(1, u_pl)))
        elif cmd == 0:
            # 区分 rebuild（field 1=Meta）与 queue sync（field 3=JID, field 2=key）
            fields = cxim._pb_parse(pl)
            q_bytes = next((v for f, wt, v in fields if f == 3 and wt == 2), b'')
            key_val = next((int(v) for f, wt, v in fields if f == 2 and wt == 0), 0)
            if not q_bytes:
                # rebuild 回执：queue=None, isLast 省略（旧代码在此会干扰队列并导致死锁）
                self.inbox.append(_sockjs_a(cxim.encode_msync(0, cxim._pb_bytes(1, cxim._pb_varint(1, 0)))))
                # 紧接着服务端推一条实时 CommNotice（群聊有新签到）
                self.inbox.append(_sockjs_a(cxim.encode_msync(2, notice_raw)))
            else:
                q_dec = cxim.decode_jid(q_bytes)
                if q_dec['name'] == '998877':
                    if key_val == 0:
                        # 第一页返回签到 Meta，省略 isLast（False），带 nextKey=555666
                        self.inbox.append(_sockjs_a(cxim.encode_msync(0, sync_dl_not_last_raw)))
                    else:
                        # 收到客户端带 key=555666 的 ACK 后返回 isLast=True
                        ack_dl = (
                            cxim._pb_bytes(1, cxim._pb_varint(1, 0))
                            + cxim._pb_bytes(6, q_bytes)
                            + cxim._pb_varint(7, 1)
                        )
                        self.inbox.append(_sockjs_a(cxim.encode_msync(0, ack_dl)))
                        self._closed = True
                else:
                    # old_q 故意不回包（模拟最坏丢包/未匹配场景），验证不能阻塞 998877 的实时推送
                    pass

    def recv_text(self):
        if self.inbox:
            return self.inbox.pop(0)
        if self._closed:
            raise ConnectionError('done')
        return None

    def close(self):
        self._closed = True


received_realtime: list[tuple[list[dict], bool]] = []
fake_ws_holder: list[_FakeWS] = []
orig_ws = cxim.SimpleWebSocket


def _ws_factory(*args, **kwargs):
    inst = _FakeWS(*args, **kwargs)
    fake_ws_holder.append(inst)
    return inst


cxim.SimpleWebSocket = _ws_factory
try:
    client = cxim.BackendIMClient(
        get_cx_state=lambda: type('_Cx', (), {'logged_in': True})(),
        on_activities=lambda acts, rt, account_uid='': received_realtime.append((acts, rt)),
    )
    try:
        client._session_once('10086', 'replay_tok', [])
    except ConnectionError:
        pass
finally:
    cxim.SimpleWebSocket = orig_ws

check(
    len(received_realtime) == 1
    and received_realtime[0][1] is True
    and received_realtime[0][0][0]['activeId'] == '7000182999999',
    '旧队列未回包 + rebuild 回执交错时，实时 CommNotice 仍能秒级拉取并分发签到事件',
)
sent_ack_keys = []
if fake_ws_holder:
    for pkt in fake_ws_holder[0].sent:
        if pkt['cmd'] == 0:
            fs = cxim._pb_parse(pkt['payload'])
            kv = next((int(v) for f, wt, v in fs if f == 2 and wt == 0), 0)
            if kv:
                sent_ack_keys.append(kv)
check(555666 in sent_ack_keys, 'isLast=False 时自动回发 CommSyncUL(key=nextKey) 推进服务端游标')

print('--- 5. AutoSignEngine IM 离线自适应降级 ---')
im_online = [False]
eng = autosign.AutoSignEngine(
    get_settings=lambda: {'cx': {'autoSign': True}, 'ykt': {'autoSign': False}, 'autoSign': {'pollIntervalSec': 180}},
    get_cx=lambda: None,
    get_ykt=lambda: None,
    im_status_fn=lambda: {'connected': im_online[0]},
)
# 2026-12-10 调整：签到都从群走 IM 推送，轮询只做兜底，不再「掉线就疯扫」
check(eng.status_payload()['effectiveCxPollSec'] == 180,
      'IM 离线时兜底间隔为 3 分钟（不再是 45s）')
im_online[0] = True
check(eng.status_payload()['effectiveCxPollSec'] == 600,
      'IM 在线时间隔放宽到 10 分钟（签到走实时推送）')

print('--- 6. FIFO 去重窗口超过上限只淘汰最老记录 ---')
cli_dedup = cxim.BackendIMClient(get_cx_state=lambda: None, on_activities=lambda a, r: None)
for i in range(5):
    check(cli_dedup._remember_msg_id(f'm{i}', limit=3) is True, f'新消息 m{i} 应放行')
check(cli_dedup._remember_msg_id('m4', limit=3) is False, '最近消息 m4 仍应被去重')
check(cli_dedup._remember_msg_id('m2', limit=3) is False, '窗口内消息 m2 仍应被去重')
check(cli_dedup._remember_msg_id('m0', limit=3) is True, '最老消息 m0 已被 FIFO 淘汰')

print('--- 7. Provision 超时防假死 / Token 缓存 / 切网立刻断开 ---')


class _SilentProvisionWS:
    """模拟服务端持续下发 SockJS 'h' 心跳帧但永远不回 Provision 回执。"""

    def __init__(self, host, port, path, timeout=10.0):
        self.inbox = ['o', 'h', 'h', 'h']
        self.closed = False

    def connect(self):
        pass

    def send_text(self, text: str):
        pass

    def recv_text(self):
        if self.inbox:
            return self.inbox.pop(0)
        return 'h'

    def close(self):
        self.closed = True


orig_ws2 = cxim.SimpleWebSocket
orig_prov_t = cxim.PROVISION_TIMEOUT
cxim.SimpleWebSocket = _SilentProvisionWS
cxim.PROVISION_TIMEOUT = 0.05
try:
    cli_hang = cxim.BackendIMClient(
        get_cx_state=lambda: type('_Cx', (), {'logged_in': True})(),
        on_activities=lambda acts, rt, account_uid='': None,
    )
    timed_out = False
    try:
        import time as _t
        _orig_recv = _SilentProvisionWS.recv_text

        def _slow_h(self):
            if self.inbox:
                return self.inbox.pop(0)
            _t.sleep(0.03)
            return 'h'

        _SilentProvisionWS.recv_text = _slow_h
        try:
            cli_hang._session_once('10086', 'tok', [])
        finally:
            _SilentProvisionWS.recv_text = _orig_recv
    except ConnectionError as exc:
        timed_out = 'Provision' in str(exc)
    check(timed_out, '收到 SockJS h 心跳但无 Provision 回执时，必须在硬超时后断连重试')
finally:
    cxim.SimpleWebSocket = orig_ws2
    cxim.PROVISION_TIMEOUT = orig_prov_t

# 验证切网 notify_network_changed 立即关闭旧连接并置位重置退避
cli_net = cxim.BackendIMClient(get_cx_state=lambda: None, on_activities=lambda a, r: None)
closed_flag = [False]
cli_net._ws = type('_W', (), {'close': lambda self: closed_flag.__setitem__(0, True)})()
cli_net.notify_network_changed()
check(closed_flag[0] is True and cli_net._reset_backoff is True,
      'notify_network_changed 立即关闭旧网卡 socket 并重置退避')

# 验证 on_connecting 回调在 Provision 成功瞬间立刻释放短暂建连锁（严格校验 [True, False] 顺序）
conn_events = []
cxim.SimpleWebSocket = _ws_factory
try:
    cli_cb = cxim.BackendIMClient(
        get_cx_state=lambda: type('_Cx', (), {'logged_in': True})(),
        on_activities=lambda acts, rt, account_uid='': None,
        on_connecting=lambda active: conn_events.append(bool(active)),
    )
    cli_cb._notify_connecting(True)
    try:
        cli_cb._session_once('10086', 'replay_tok', [])
    except ConnectionError:
        pass
finally:
    cxim.SimpleWebSocket = orig_ws2
check(conn_events == [True, False], 'Provision 成功后立刻回调 on_connecting(False) 释放短暂建连锁（精确序列 [True, False]）')

# 验证 Provision 超时也失效 token 缓存（不仅限 Provision 失败）
cli_tok = cxim.BackendIMClient(
    get_cx_state=lambda: type('_Cx', (), {
        'logged_in': True,
        'signer': type('_S', (), {'api': type('_A', (), {
            'uid': 'u1',
            'store': type('_St', (), {'get_user': lambda self: {'imAccount': {'userName': 'im1', 'password': 'p1'}}})(),
        })()})(),
    })(),
    on_activities=lambda a, r: None,
)
cli_tok._cached_token = 'OLD_BAD_TOK'
cli_tok._cached_token_uid = 'im1'
cli_tok._cached_token_exp = __import__('time').time() + 3600
cxim.SimpleWebSocket = _SilentProvisionWS
orig_prov_t2 = cxim.PROVISION_TIMEOUT
cxim.PROVISION_TIMEOUT = 0.03
orig_slow = _SilentProvisionWS.recv_text


def _slow_h2(self):
    if self.inbox:
        return self.inbox.pop(0)
    __import__('time').sleep(0.02)
    return 'h'


_SilentProvisionWS.recv_text = _slow_h2
try:
    # 跑一轮：遇到 Provision 鉴权回执超时时必须清空缓存 token
    def _stop_after_one(active: bool):
        if not active:
            cli_tok._stop.set()

    cli_tok._on_connecting = _stop_after_one
    cli_tok._run_loop()
finally:
    _SilentProvisionWS.recv_text = orig_slow
    cxim.SimpleWebSocket = orig_ws2
    cxim.PROVISION_TIMEOUT = orig_prov_t2
check(cli_tok._cached_token == '', 'Provision 超时时必须作废缓存的环信 access_token')

# 验证 notify_policy_changed 仅在 allow 由 False -> True 时重置退避，常规 True -> True 不清退避
allow_flag = [True]
cli_pol = cxim.BackendIMClient(
    get_cx_state=lambda: None,
    on_activities=lambda a, r: None,
    should_connect=lambda: (allow_flag[0], ''),
)
cli_pol._reset_backoff = False
cli_pol.notify_policy_changed()
check(cli_pol._reset_backoff is False, 'notify_policy_changed 在 allow 持续为 True 时不反复重置退避')
allow_flag[0] = False
cli_pol.notify_policy_changed()
allow_flag[0] = True
cli_pol.notify_policy_changed()
check(cli_pol._reset_backoff is True, 'notify_policy_changed 在 allow 由 False -> True 恢复时重置退避')

# 验证群列表为空时也受 5 分钟 _last_groups_fetch_at 节流，不绕过冷却高频重拉
cli_grp = cxim.BackendIMClient(
    get_cx_state=lambda: type('_Cx', (), {'logged_in': True})(),
    on_activities=lambda a, r: None,
)
roam_spawns = []
cli_grp._pull_roaming_bg = lambda *args, **kwargs: roam_spawns.append(args)
cxim.SimpleWebSocket = _ws_factory
try:
    for _ in range(2):
        try:
            cli_grp._session_once('10086', 'replay_tok', [])
        except ConnectionError:
            pass
finally:
    cxim.SimpleWebSocket = orig_ws2
check(len(roam_spawns) == 1, '群列表为空时受 5 分钟节流约束，连续重连只拉一次而非绕过冷却')

print('--- 8. Token 缓存复用 / 切号清空 / ensure_connected 踢僵死 / status_payload 新字段 ---')
import time as _time8
login_calls = []
orig_login_ex = getattr(cxim.cxchat, 'login_ex', None)
cxim.cxchat.login_ex = lambda u, p: (login_calls.append(u) or ('TOK_%d' % len(login_calls), 86400, ''))
try:
    cli_cache = cxim.BackendIMClient(get_cx_state=lambda: None, on_activities=lambda a, r: None)
    t1, _ = cli_cache._get_token('im1', 'pw')
    t2, _ = cli_cache._get_token('im1', 'pw')
    check(t1 == t2 and len(login_calls) == 1, '有效期内重连复用缓存 token，不重复 /token 往返')
    cli_cache._groups_count = 7
    cli_cache.reset_for_account_switch()
    t3, _ = cli_cache._get_token('im1', 'pw')
    check(len(login_calls) == 2 and t3 != t1, '切号后缓存 token 被清空并重新登录')
    cli_cache._groups_count = 7
    cli_cache.notify_login_changed()
    check(cli_cache._groups_count == 0, 'notify_login_changed 同步清空旧群数')
finally:
    if orig_login_ex is not None:
        cxim.cxchat.login_ex = orig_login_ex

cli_kick = cxim.BackendIMClient(get_cx_state=lambda: None, on_activities=lambda a, r: None)
kicked = [False]
cli_kick._ws = type('_W', (), {'close': lambda self: kicked.__setitem__(0, True)})()
cli_kick._state = 'connecting'
cli_kick._connecting_since = _time8.time() - 10
cli_kick.ensure_connected()
check(kicked[0] is False and cli_kick._reset_backoff is True, 'connecting 不足 25s 不打断握手但重置退避')
cli_kick._connecting_since = _time8.time() - 30
cli_kick.ensure_connected()
check(kicked[0] is True, 'connecting 超过 25s 判定僵死并主动关闭 socket')

eng2 = autosign.AutoSignEngine(
    get_settings=lambda: {'cx': {'autoSign': False, 'autoQuiz': True}, 'ykt': {'autoSign': False},
                          'autoSign': {'pollIntervalSec': 180}},
    get_cx=lambda: None,
    get_ykt=lambda: None,
    im_status_fn=lambda: {'connected': False, 'state': 'paused', 'detail': '后台省电暂停', 'error': ''},
    has_pending_quiz=lambda: True,
)
pl = eng2.status_payload()
check(pl.get('cxAutoQuiz') is True and pl.get('imState') == 'paused'
      and pl.get('imDetail') == '后台省电暂停' and pl.get('autoQuizPending') is True,
      'status_payload 暴露 cxAutoQuiz / imState / imDetail / autoQuizPending')
check('hasSchedule' in pl and 'inWindow' in pl and 'nextWindowSec' in pl,
      'status_payload 暴露 hasSchedule / inWindow / nextWindowSec 供安卓闹钟调度')

print('--- 9. 漫游历史签到 2 小时窗口过滤与 ts_hint 兜底 ---')
import base64 as _b64

def _build_sign_meta(aid_str: str, cname: str, title: str) -> bytes:
    att = json.dumps({
        'attachmentType': 15,
        'att_chat_course': {
            'aid': aid_str, 'atype': 2, 'atypeName': title, 'title': title,
            'url': f'https://mobilelearn.chaoxing.com/newsign/preSign?activePrimaryId={aid_str}',
            'courseInfo': {'courseid': '100', 'classid': '200', 'coursename': cname},
        },
    }, ensure_ascii=False)
    kv = cxim._pb_str(1, 'attachment') + cxim._pb_varint(2, 8) + cxim._pb_str(6, att)
    body = cxim._pb_varint(1, 2) + cxim._pb_bytes(5, kv)
    return cxim._pb_varint(1, 1001) + cxim._pb_varint(5, 1) + cxim._pb_bytes(6, body)

_now_ms9 = int(_time8.time() * 1000)
_meta_fresh = _build_sign_meta('ROAM_FRESH', '概率论', '手势签到')
_meta_old = _build_sign_meta('ROAM_OLD', '电工与电子技术B', '20261211课堂签到')
act_hint = cxim.decode_meta_to_activity(_meta_fresh, ts_hint=_now_ms9 - 60_000)
check(act_hint is not None and act_hint.get('msgTime') == _now_ms9 - 60_000,
      'decode_meta_to_activity 在 Meta 缺时间戳时应回落到 ts_hint')

orig_req9 = cxim.core.request
def _fake_roam_req(method, url, **kw):
    payload = {
        'data': {
            'msgs': [
                {'msg': _b64.b64encode(_meta_fresh).decode(), 'time': _now_ms9 - 300_000},
                {'msg': _b64.b64encode(_meta_old).decode(), 'time': _now_ms9 - 5 * 86400 * 1000},
            ]
        }
    }
    return type('_R', (), {'status': 200, 'body': json.dumps(payload)})()

cxim.core.request = _fake_roam_req
try:
    roam_res = cxim.fetch_roaming_activities('tok', 'uid1', [{'groupId': 'g1'}])
    roam_ids = [x['activeId'] for x in roam_res]
    check(roam_ids == ['ROAM_FRESH'],
          f'漫游拉取应只保留 2 小时内签到并过滤几天前旧历史（实际 {roam_ids}）')
finally:
    cxim.core.request = orig_req9

if fails:
    print(f'\n共 {len(fails)} 项失败')
    raise SystemExit(1)
print('\n后端环信 IM 客户端测试全部通过')
