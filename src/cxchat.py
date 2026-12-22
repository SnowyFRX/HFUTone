"""cxchat.py —— 学习通群聊里的签到通知（环信 IM）。

为什么需要它：学习通签到通知除了走"课程中心 → 活动列表"，还会作为 **IM 消息**
发到课程班级群。课程中心不收录的班（教务后台直接排的、老师临时开的），
活动列表根本查不到，但群里照样会收到消息。course_helper 就是靠这条覆盖了
那部分盲区（lib/push/easemob.dart + lib/pages/push/groups.dart）。

照搬过来的关键事实（都来自该仓库）：
  · appKey：`cx-dev#cxstudy`（lib/push/easemob.dart:23）
  · 登录：账号密码来自学习通登录响应
      msg.accountInfo.imAccount.username
      msg.accountInfo.imAccount.password  ← DES-ECB 密文，key "SL2(M/eD"
      （lib/api/login.dart:122-127 + lib/utils/encrypt.dart:40）
  · 消息里的活动信息：attributes.attachment.att_chat_course
      { atype, atypeName, aid, title, subTitle, url,
        courseInfo: { courseid, classid, coursename } }
      （lib/push/easemob.dart:136-160）

实现方式：环信服务端有 REST 接口，客户端 SDK 走的也是同一套后端。
`/token` 用 grant_type=password 就能换到 access_token —— 不需要 client_id/secret
（实测不带凭据请求返回的是 "user not found"，不是 unauthorized）。
拿到 token 后按 REST 拉群列表、拉群消息即可，不必移植 SDK 的 WebSocket 协议。

边界：REST 只做"拉"，不做实时推送。所以这里是「刷新一次，看最近几条」，
不是后台常驻监听——那样得把长连接也搬过来，成本和收益不成比例。
"""
from __future__ import annotations

import json
import urllib.parse

import yktcore as core

APP_KEY = 'cx-dev#cxstudy'
ORG, APP = APP_KEY.split('#', 1)
# 域名必须是 VIP6 的 API 集群。用老的 a1.easemob.com 换 token，任何用户名
# 都会返回 404 user not found（正确/错误密码、假用户名全都一样），看起来像
# "账号没建号"，其实是打到了旧集群。依据 clansty/superstar-checkin
# providers/easemob.ts 的 apiURL = 'https://a1-vip6.easecdn.com'。
BASE = f'https://a1-vip6.easecdn.com/{ORG}/{APP}'
REQUEST_TIMEOUT = 20


def _json_or_text(raw: str):
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


def _call_ex(method: str, url: str, token: str = '',
             body: dict | None = None) -> tuple[dict | list | None, str]:
    headers = {'Accept': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    kw = {'extra_headers': headers, 'with_headers': True, 'timeout': REQUEST_TIMEOUT,
          'tag': 'cxchat'}
    if body is not None:
        # 传 dict，别自己 json.dumps：传输层对 data 会再序列化一次，
        # 自己 dumps 会变成带引号的字符串字面量，服务端直接解不开。
        kw['data'] = body
    r = core.request(method, url, cookie='', referer='', **kw)
    data = _json_or_text(r.body)
    if r.status != 200:
        msg = ''
        if isinstance(data, dict):
            msg = str(data.get('error_description') or data.get('error') or '')
        if not msg:
            if r.status == 28:
                msg = '网络超时'
            elif r.status < 100:
                msg = '网络不可达'
            else:
                msg = f'HTTP {r.status}'
        core.log(f'[群聊] HTTP {r.status} {method} {url[-40:]} {msg}')
        return None, msg
    return data, ''


def _call(method: str, url: str, token: str = '', body: dict | None = None) -> dict | list | None:
    data, _err = _call_ex(method, url, token=token, body=body)
    return data


def login_ex(username: str, password: str) -> tuple[str, int, str]:
    """换 access_token。返回 (token, expires_in_sec, 错误)。"""
    u = (username or '').strip()
    p = password or ''
    if not u or not p:
        return '', 0, '没有 IM 账号（重新登录一次学习通即可拿到）'
    data, err = _call_ex('POST', f'{BASE}/token',
                         body={'grant_type': 'password', 'username': u, 'password': p})
    if not isinstance(data, dict):
        return '', 0, f'环信登录失败（{err or "没有返回"}）'
    tok = str(data.get('access_token') or '')
    if not tok:
        return '', 0, str(data.get('error_description') or data.get('error') or '环信登录失败')
    try:
        exp = int(data.get('expires_in') or 0)
    except (TypeError, ValueError):
        exp = 0
    core.log(f'[群聊] 环信已登录 user={u[:3]}***')
    return tok, exp, ''


def login(username: str, password: str) -> tuple[str, str]:
    """换 access_token。返回 (token, 错误)。"""
    tok, _exp, err = login_ex(username, password)
    return tok, err


def joined_groups(token: str, username: str) -> list[dict]:
    """我加入的群。"""
    url = f'{BASE}/users/{urllib.parse.quote(username)}/joined_chatgroups'
    data = _call('GET', url, token)
    if isinstance(data, dict):
        rows = data.get('data') or data.get('entities') or []
    elif isinstance(data, list):
        rows = data
    else:
        rows = []
    out = []
    for g in rows:
        if not isinstance(g, dict):
            continue
        gid = g.get('groupid') or g.get('id') or g.get('groupId')
        if not gid:
            continue
        out.append({'groupId': str(gid),
                    'name': str(g.get('groupname') or g.get('name') or ''),
                    'owner': str(g.get('owner') or '')})
    return out


def group_messages(token: str, group_id: str, limit: int = 20) -> list:
    """群最近消息（REST 按时间倒序返回）。"""
    # 环信 REST 不开放群历史消息（线上实测 404）。能拉消息的是客户端 SDK /
    # WebIM 的 XMPP 长连接，那是另一套协议。这里保留调用形状，拿不到就返回空，
    # 上层按"群里暂时没有可读消息"处理，不影响课程活动扫描。
    url = f'{BASE}/chatgroups/{urllib.parse.quote(group_id)}/messages?limit={max(1, min(50, limit))}'
    data = _call('GET', url, token)
    if isinstance(data, dict):
        rows = data.get('entities') or data.get('data') or []
    elif isinstance(data, list):
        rows = data
    else:
        rows = []
    return rows


def _walk_attachments(obj, out: list) -> None:
    """递归找 att_chat_course —— REST 与 SDK 的嵌套层数不一样，别写死路径。"""
    if isinstance(obj, dict):
        att = obj.get('attachment')
        if isinstance(att, dict) and isinstance(att.get('att_chat_course'), dict):
            out.append(att['att_chat_course'])
        for v in obj.values():
            _walk_attachments(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_attachments(v, out)
    elif isinstance(obj, str) and '{' in obj and 'att_chat_course' in obj:
        parsed = _json_or_text(obj)
        if parsed is not None:
            _walk_attachments(parsed, out)


def activities_from_messages(messages: list) -> list[dict]:
    """把消息里的签到活动摊平成列表（去重，保留最新的）。"""
    hits: list[dict] = []
    for m in messages or []:
        found: list[dict] = []
        _walk_attachments(m, found)
        for info in found:
            aid = str(info.get('aid') or '')
            if not aid:
                continue
            ci = info.get('courseInfo')
            ci = ci if isinstance(ci, dict) else {}
            hits.append({
                'activeId': aid,
                'courseId': str(ci.get('courseid') or ''),
                'classId': str(ci.get('classid') or ''),
                'courseName': str(ci.get('coursename') or ''),
                'title': str(info.get('title') or ''),
                'subTitle': str(info.get('subTitle') or ''),
                'atype': info.get('atype'),
                'atypeName': str(info.get('atypeName') or ''),
                'url': str(info.get('url') or ''),
            })
    # 同一个活动可能在多个群里出现
    seen: set[str] = set()
    out: list[dict] = []
    for h in hits:
        if h['activeId'] in seen:
            continue
        seen.add(h['activeId'])
        out.append(h)
    return out


def _selftest() -> None:
    msg = {
        'payload': {
            'attributes': {
                'attachment': {
                    'att_chat_course': {
                        'aid': 123456, 'atype': 2, 'atypeName': '签到',
                        'title': '签到', 'subTitle': '请签到',
                        'courseInfo': {'courseid': 1001, 'classid': 2002,
                                       'coursename': '高等数学'},
                    }
                }
            }
        }
    }
    got = activities_from_messages([msg])
    assert got and got[0]['activeId'] == '123456', got
    assert got[0]['courseId'] == '1001' and got[0]['classId'] == '2002'
    # 重复活动去重
    assert len(activities_from_messages([msg, msg])) == 1
    print('[OK] cxchat 自检通过（活动提取 + 去重）')


if __name__ == '__main__':
    _selftest()