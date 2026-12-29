"""server_settings.py —— 本地设置读写、导入导出、清洗与环信会话参数。

通过 `_sv()` 延迟读取 `server` 模块的路径与全局状态对象，保持单测对
`server.SETTINGS_FILE`、`server.CRED_DIR` 等的 monkeypatch 行为一致。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

import aihelper
import autosign
import cxchat
import jwapi
import yktcore
from hfutlive import friendly_error

_SETTINGS_LOCK = threading.RLock()


def _sv():
    mod = sys.modules.get('server')
    return mod if mod is not None else sys.modules['__main__']


# PPT 默认只嵌进侧栏、不开窗口；勾上 streams.ppt 就退回原始行为，三路各开一个
# 播放器窗口。老师流默认开（要听声音），学生流默认关——学生流没有音频，实测还会
# 持续报错拖慢其他两路。
#
# ykt.signMode 决定雨课堂签到走哪条路：
#   app  只走伪装 Android App 头那条（能过动态码 50070，但没在真课上验证过）
#   scan 只走 /api/v3/app/scan，把二维码 URL 交给服务器解析
#   both 先 scan，不通再回退 app（默认，两条腿走路最稳）
#
# cx.location 是学习通位置签到的默认坐标。签到那一栏没有让人当场输坐标的地方，
# 因为 5 秒窗口里根本来不及打字——坐标得提前配好。
DEFAULT_SETTINGS = {
    'autoPlay': True,
    'streams': {'teacher': True, 'student': False, 'ppt': False},
    'ppt': {'fps': 20, 'quality': 4},
    # signMode 默认 app：实测（2026-11-23）App 登录拿到的凭据配 App 头，
    # on-lesson 直接 200，动态码考勤不再要求交码；而且同一套凭据连 web 头也能通。
    # 所以 App 身份就是主形态，"先扫码再 App 头对照"除了多一次失败请求没意义。
    'ykt': {'signMode': 'app', 'autoSign': False, 'aiAutoAnswer': False,
            # 动态码截到就自动 verify+checkin。默认开=保持旧行为（原来截到码就会试签）；
            # 关掉则只把二维码放大给人用官方 App 扫。
            'qrAutoSign': True,
            # 实验性：签到时优先尝试免扫码通道（source=91），失败自动回退原有流程。
            # 默认关；手动签到与自动签到都生效。
            'scanFreeFirst': False,
            # 不限时题目的提交策略：notice=仅提醒 / delay=发题后 N 分钟 / ai=AI 估时
            'unlimitedMode': 'notice', 'unlimitedDelayMin': 5},
    'cx': {'location': {'address': '', 'lat': 0.0, 'lng': 0.0},
            # 多地点：每条形如 {id, name, address, lat, lng}。location 是「当前默认」
            # 的镜像，保留它是为了旧版前端与 cxsign 只认一组坐标的读取路径不炸。
            'locations': [],
            'locationId': '',
            # 课程记忆：{courseId: {address, lat, lng, at}}。第一次签成功就记住，
            # 之后同一门课直接命中，不再问人。
            'locationMemory': {},
            # 三角定位的距离提示线（公里）：超过只提醒「可能跨校区」，不禁止探测
            'probeWarnKm': 5.0,
            # 腾讯地图 WebService key（用户自配）：地名搜索 + 坐标逆解析
            'mapKey': '',
            # 地名搜索必须带城市（腾讯 boundary 必填）
            'mapCity': '合肥',
            # 主 / 次两个主要地点（指向 locations 的 id）
            'primaryId': '',
            'secondaryId': '',
            # 定位点离主地点超过多少公里就切次地点
            'placeSwitchKm': 10.0,
            # 扫描时是否连未激活课程一起扫；关掉刷新更快，但可能漏签到
            'scanInactive': True,
            'extraCourses': [],
            # 自动刷新签到信息：程序开着时定时扫一遍（两端都支持）
            # 自动提交签到：由后端守护线程执行（桌面 + 安卓两端均支持，默认关）
            'autoSign': False,
            # 二维码签到自动从教室 PPT 直播截帧识码（仅校园网下生效）
            'autoLiveQr': True,
            # 随堂练习自带参考答案时后台自动填入并提交（默认关）
            'autoQuiz': False,
            # 随堂练习简答题（主观题）处理策略：skip_notify / ref_direct / ai_answer
            'autoQuizSubjective': 'skip_notify',
            # 主号/当前号签成功后，后台错峰串行帮签账号池中其他共有课副账号（默认关）
            'autoFanout': False},
    'autoSign': {
        'pollIntervalSec': autosign.DEFAULT_POLL_INTERVAL,
        'webhookUrl': '',
        'nightSleep': True,
        'scheduleSmartPoll': True,
        'classRemind': True,
        'examRemind': True,
        'preLiveQrWatch': True,     # 总闸；默认开启（仅在导入课表+校园网+开启自动截码时生效）
        'preLiveQrLeadSec': 60,     # 提前启动秒数 0~300，默认 60 => 07:59:00
        'preLiveQrHoldSec': 180,    # 开课后持续秒数 60~600，默认 180 => 08:03:00
        'breakQrWatch': True,       # 课间条件补盯：仅连堂课且有未签未截止二维码活动时，课间静默补盯
        'courseRules': {},
    },
    'jw': {
        'school': 'hfut',
        'webVpn': False,
    },
    'onboarding': {
        'done': False,
        'skipped': False,
        'version': 1,
    },
    'ai': {
        'provider': 'deepseek',
        'protocol': 'openai',
        'baseUrl': 'https://api.deepseek.com/v1',
        'model': 'deepseek-reasoner',
        'apiKey': '',
        # 思考强度：low / medium / high；默认 high（拒绝无深度思考的快速模式）
        'reasoningEffort': 'high',
    },
}

YKT_SIGN_MODES = ('app', 'scan', 'both')


def _clamp(v, lo: float, hi: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    if f != f:                                    # NaN
        return 0.0
    return max(lo, min(hi, f))


def _clean_extra_courses(items) -> list:
    """手动加课：每条形如 {'courseId','classId','cpi','name'}。

    学习通的课程中心（backclazzdata）不收录"老师临时建、未开课"的课
    （如商益学），但它的签到活动照常在。这类课只能手动把三个 ID
    填进设置，扫描时合并进去。cpi 可留空——空的话扫描时现查
    clazzperson 补上（一次查询，结果缓存在 signer）。
    只留字段非空的合法条目，去重（按 courseId+classId）。
    """
    out, seen = [], set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        cid = str(it.get('courseId') or '').strip()
        lid = str(it.get('classId') or '').strip()
        if not cid or not lid:
            continue
        key = (cid, lid)
        if key in seen:
            continue
        seen.add(key)
        out.append({
            'courseId': cid,
            'classId': lid,
            'cpi': str(it.get('cpi') or '').strip(),
            'name': str(it.get('name') or '').strip(),
        })
    return out


def _clean_locations(items) -> list:
    """地点档案：[{id, name, address, lat, lng}]，最多 20 条，id 去重。

    这是「校园地点库」：用户把常去的教学楼都录进来，签到失败时逐个试，
    比让程序盲猜坐标稳得多。
    """
    out, seen = [], set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        address = str(it.get('address') or '').strip()[:120]
        lat = _clamp(it.get('lat'), -90, 90)
        lng = _clamp(it.get('lng'), -180, 180)
        if not address and not lat and not lng:
            continue
        lid = str(it.get('id') or '').strip()[:40] or ('p%d' % (len(out) + 1))
        if lid in seen:
            continue
        seen.add(lid)
        out.append({
            'id': lid,
            'name': str(it.get('name') or '').strip()[:40] or '未命名地点',
            'address': address, 'lat': lat, 'lng': lng,
        })
        if len(out) >= 20:
            break
    return out


def _clean_course_rules(raw) -> dict:
    """按课程定制自动签到策略：{courseId: {mode, delaySec, courseName}}。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        cid = str(key or '').strip()[:48]
        if not cid:
            continue
        mode = str(val.get('mode') or 'instant').strip()
        if mode not in ('instant', 'delay', 'manual'):
            mode = 'instant'
        try:
            dsec = int(val.get('delaySec') or 0)
        except (TypeError, ValueError):
            dsec = 0
        dsec = max(0, min(1800, dsec))
        if mode == 'delay' and dsec < 10:
            dsec = 60
        out[cid] = {
            'mode': mode,
            'delaySec': dsec if mode == 'delay' else 0,
            'courseName': str(val.get('courseName') or '').strip()[:60],
        }
        if len(out) >= 100:
            break
    return out


def _clean_location_memory(raw) -> dict:
    """课程记忆：{courseId: {address, lat, lng, at}}，最多 200 条。"""
    out = {}
    if not isinstance(raw, dict):
        return out
    for key, val in raw.items():
        if not isinstance(val, dict):
            continue
        k = str(key or '').strip()[:48]
        if not k:
            continue
        out[k] = {
            'address': str(val.get('address') or '').strip()[:120],
            'lat': _clamp(val.get('lat'), -90, 90),
            'lng': _clamp(val.get('lng'), -180, 180),
            'at': str(val.get('at') or '').strip()[:20],
            'courseName': str(val.get('courseName') or '').strip()[:60],
        }
        if len(out) >= 200:
            break
    return out


def _enrich_location_memory_names(cfg: dict) -> None:
    """为历史只存了 courseId 的 locationMemory 补全真实课程名，方便用户在设置页辨认。"""
    sv = _sv()
    mem = (cfg.get('cx') or {}).get('locationMemory')
    if not isinstance(mem, dict) or not mem:
        return
    missing = [k for k, v in mem.items() if isinstance(v, dict) and not str(v.get('courseName') or '').strip()]
    if not missing:
        return
    names: dict[str, str] = {}
    try:
        cx_state = sv.CX
        signer = cx_state.signer
        for cid, c in (getattr(signer, '_cache', None) or {}).items():
            if isinstance(c, dict) and c.get('name'):
                names[str(cid)] = str(c['name']).strip()
        for c in (getattr(signer, 'extra_courses', None) or []):
            if isinstance(c, dict) and c.get('courseId') and c.get('name'):
                names.setdefault(str(c['courseId']), str(c['name']).strip())
        api_obj = getattr(signer, 'api', None)
        for c in (getattr(api_obj, '_courses_cache', None) or []):
            if isinstance(c, dict) and c.get('courseId') and c.get('name'):
                names.setdefault(str(c['courseId']), str(c['name']).strip())
        # 若仍有未命中的 courseId 且已登录，借 courses()（带 15 分钟缓存）补拉一次
        if any(k not in names for k in missing) and cx_state.logged_in and api_obj is not None:
            for c in api_obj.courses(include_rest=True) or []:
                if isinstance(c, dict) and c.get('courseId') and c.get('name'):
                    names.setdefault(str(c['courseId']), str(c['name']).strip())
    except Exception:                                  # noqa: BLE001
        pass
    patch = {}
    for k in missing:
        nm = names.get(str(k))
        if nm:
            mem[k]['courseName'] = nm[:60]
            patch[k] = dict(mem[k])
    if patch:
        try:
            sv.write_settings({'cx': {'locationMemory': patch}})
        except Exception:                              # noqa: BLE001
            pass


def read_settings() -> dict:
    sv = _sv()
    blob = json.loads(json.dumps(DEFAULT_SETTINGS))        # 深拷贝
    try:
        raw = json.loads(sv.SETTINGS_FILE.read_text('utf-8'))
    except (OSError, ValueError):
        return blob
    if isinstance(raw, dict):
        if isinstance(raw.get('autoPlay'), bool):
            blob['autoPlay'] = raw['autoPlay']
        streams = raw.get('streams')
        if isinstance(streams, dict):
            for k in ('teacher', 'student', 'ppt'):
                if isinstance(streams.get(k), bool):
                    blob['streams'][k] = streams[k]
        ppt = raw.get('ppt')
        if isinstance(ppt, dict):
            try:
                blob['ppt']['fps'] = max(5, min(30, int(ppt.get('fps') or 20)))
                blob['ppt']['quality'] = max(1, min(10, int(ppt.get('quality') or 4)))
            except (TypeError, ValueError):
                pass
        ykt = raw.get('ykt')
        if isinstance(ykt, dict):
            mode = str(ykt.get('signMode') or '').strip().lower()
            if mode in YKT_SIGN_MODES:
                blob['ykt']['signMode'] = mode
            if isinstance(ykt.get('autoSign'), bool):
                blob['ykt']['autoSign'] = ykt['autoSign']
            if isinstance(ykt.get('qrAutoSign'), bool):
                blob['ykt']['qrAutoSign'] = ykt['qrAutoSign']
            if isinstance(ykt.get('scanFreeFirst'), bool):
                blob['ykt']['scanFreeFirst'] = ykt['scanFreeFirst']
            if isinstance(ykt.get('aiAutoAnswer'), bool):
                blob['ykt']['aiAutoAnswer'] = ykt['aiAutoAnswer']
            um = str(ykt.get('unlimitedMode') or '').strip().lower()
            if um in ('notice', 'delay', 'ai'):
                blob['ykt']['unlimitedMode'] = um
            if ykt.get('unlimitedDelayMin') is not None:
                try:
                    blob['ykt']['unlimitedDelayMin'] = max(1, min(180, int(ykt['unlimitedDelayMin'])))
                except (TypeError, ValueError):
                    pass
        auto_cfg = raw.get('autoSign')
        if isinstance(auto_cfg, dict):
            if auto_cfg.get('pollIntervalSec') is not None:
                try:
                    sec = int(auto_cfg['pollIntervalSec'])
                    blob['autoSign']['pollIntervalSec'] = max(
                        autosign.MIN_POLL_INTERVAL,
                        min(autosign.MAX_POLL_INTERVAL, sec),
                    )
                except (TypeError, ValueError):
                    pass
            if isinstance(auto_cfg.get('webhookUrl'), str):
                wh = auto_cfg['webhookUrl'].strip()
                if not wh or wh.startswith(('http://', 'https://')):
                    blob['autoSign']['webhookUrl'] = wh
            if isinstance(auto_cfg.get('nightSleep'), bool):
                blob['autoSign']['nightSleep'] = auto_cfg['nightSleep']
            for ak in ('scheduleSmartPoll', 'classRemind', 'examRemind'):
                if isinstance(auto_cfg.get(ak), bool):
                    blob['autoSign'][ak] = auto_cfg[ak]
            if isinstance(auto_cfg.get('preLiveQrWatch'), bool):
                blob['autoSign']['preLiveQrWatch'] = auto_cfg['preLiveQrWatch']
            if isinstance(auto_cfg.get('breakQrWatch'), bool):
                blob['autoSign']['breakQrWatch'] = auto_cfg['breakQrWatch']
            for _lk, _lo, _hi in (('preLiveQrLeadSec', 0, 300), ('preLiveQrHoldSec', 60, 600)):
                if auto_cfg.get(_lk) is not None:
                    try:
                        blob['autoSign'][_lk] = max(_lo, min(_hi, int(auto_cfg[_lk])))
                    except (TypeError, ValueError):
                        pass
            if isinstance(auto_cfg.get('courseRules'), dict):
                blob['autoSign']['courseRules'] = _clean_course_rules(auto_cfg['courseRules'])
        jw_cfg = raw.get('jw')
        if isinstance(jw_cfg, dict):
            if isinstance(jw_cfg.get('school'), str):
                blob['jw']['school'] = jwapi.normalize_school(jw_cfg['school'])
            if isinstance(jw_cfg.get('webVpn'), bool):
                blob['jw']['webVpn'] = jw_cfg['webVpn']
        ob_cfg = raw.get('onboarding')
        if isinstance(ob_cfg, dict):
            if isinstance(ob_cfg.get('done'), bool):
                blob['onboarding']['done'] = ob_cfg['done']
            if isinstance(ob_cfg.get('skipped'), bool):
                blob['onboarding']['skipped'] = ob_cfg['skipped']
            if ob_cfg.get('version') is not None:
                try:
                    blob['onboarding']['version'] = max(1, int(ob_cfg['version']))
                except (TypeError, ValueError):
                    pass
        ai_cfg = raw.get('ai')
        if isinstance(ai_cfg, dict):
            prov = str(ai_cfg.get('provider') or 'deepseek').strip().lower()
            if prov in aihelper.PRESETS:
                blob['ai']['provider'] = prov
            proto = str(ai_cfg.get('protocol') or '').strip().lower()
            if proto in aihelper.PROTOCOLS:
                blob['ai']['protocol'] = proto
            elif prov in aihelper.PRESETS:
                blob['ai']['protocol'] = aihelper.PRESETS[prov]['protocol']
            for k, lim in (('baseUrl', 240), ('model', 120), ('apiKey', 240)):
                if isinstance(ai_cfg.get(k), str):
                    blob['ai'][k] = ai_cfg[k].strip()[:lim]
            if str(ai_cfg.get('reasoningEffort') or '').strip().lower() in aihelper.EFFORT_LEVELS:
                blob['ai']['reasoningEffort'] = str(ai_cfg['reasoningEffort']).strip().lower()
        cx = raw.get('cx')
        if isinstance(cx, dict):
            loc = cx.get('location')
            if isinstance(loc, dict):
                blob['cx']['location'] = {
                    'address': str(loc.get('address') or '').strip(),
                    'lat': _clamp(loc.get('lat'), -90, 90),
                    'lng': _clamp(loc.get('lng'), -180, 180),
                }
            ec = cx.get('extraCourses')
            if isinstance(ec, list):
                blob['cx']['extraCourses'] = _clean_extra_courses(ec)
            # 这两个开关必须也读回来，否则保存进去的 false 在下次读取时
            # 被忽略、退回默认的 true —— 表现就是「取消勾选后又被自动勾上」。
            if isinstance(cx.get('autoSign'), bool):
                blob['cx']['autoSign'] = cx['autoSign']
            if isinstance(cx.get('autoLiveQr'), bool):
                blob['cx']['autoLiveQr'] = cx['autoLiveQr']
            if isinstance(cx.get('autoQuiz'), bool):
                blob['cx']['autoQuiz'] = cx['autoQuiz']
            if cx.get('autoQuizSubjective') in ('skip_notify', 'ref_direct', 'ai_answer'):
                blob['cx']['autoQuizSubjective'] = cx['autoQuizSubjective']
            if isinstance(cx.get('autoFanout'), bool):
                blob['cx']['autoFanout'] = cx['autoFanout']
            blob['cx']['locations'] = _clean_locations(cx.get('locations'))
            blob['cx']['locationMemory'] = _clean_location_memory(cx.get('locationMemory'))
            lid = str(cx.get('locationId') or '').strip()
            if lid:
                blob['cx']['locationId'] = lid
            if cx.get('probeWarnKm') is not None:
                blob['cx']['probeWarnKm'] = _clamp(cx.get('probeWarnKm'), 1, 100)
            for k in ('mapKey', 'mapCity', 'primaryId', 'secondaryId'):
                if isinstance(cx.get(k), str):
                    blob['cx'][k] = cx[k].strip()[:120]
            if isinstance(cx.get('scanInactive'), bool):
                blob['cx']['scanInactive'] = cx['scanInactive']
            if cx.get('placeSwitchKm') is not None:
                blob['cx']['placeSwitchKm'] = _clamp(cx.get('placeSwitchKm'), 1, 200)
    # 旧配置只有一组 location：迁移成一条地点档案，多地点从第一版起就有内容
    cx_blob = blob['cx']
    if not cx_blob['locations']:
        loc0 = cx_blob['location']
        if loc0.get('address') or loc0.get('lat') or loc0.get('lng'):
            cx_blob['locations'] = [{
                'id': 'default', 'name': '默认地点',
                'address': loc0.get('address') or '',
                'lat': loc0.get('lat') or 0.0,
                'lng': loc0.get('lng') or 0.0,
            }]
            cx_blob['locationId'] = 'default'
    ids = [x['id'] for x in cx_blob['locations']]
    if ids and cx_blob['locationId'] not in ids:
        cx_blob['locationId'] = ids[0]
    return blob


def im_session() -> dict:
    """给前端环信 Web SDK 用的连接参数（uid + access token）。

    环信域名必须是 VIP6 的 a1-vip6.easecdn.com —— 老域名下任何用户名都
    返回 user not found，容易误判成账号问题。
    """
    sv = _sv()
    store = sv.CX.signer.api.store
    user_obj = store.get_user() or {}
    im = user_obj.get('imAccount') or {}
    user = str(im.get('userName') or '')
    pwd = str(im.get('password') or '')

    # 老版本登录过的 store 里没有 imAccount 字段（那时候还没解析它）。
    # 光提示"重新登录"没用——用户重登后如果 refresh 失败，store 还是旧的。
    # 这里现场补一次：refresh_user 会重新拉用户信息、解析 accountInfo.imAccount 并写盘。
    if not user or not pwd:
        try:
            ok, why = sv.CX.signer.api.refresh_user()
            yktcore.log(f'[群聊] 现场补 IM 账号：ok={ok} {why}')
        except Exception as e:                           # noqa: BLE001
            yktcore.log(f'[群聊] 现场补 IM 账号失败：{e}')
        user_obj = store.get_user() or {}
        im = user_obj.get('imAccount') or {}
        user = str(im.get('userName') or '')
        pwd = str(im.get('password') or '')

    if not user or not pwd:
        # 把诊断信息带回前端：有 cookie 但服务端没给 accountInfo，和根本没登录是两回事
        diag_info = {
            'hasCookie': bool(store.get_cookie()),
            'userKeys': sorted(user_obj.keys()),
            'imKeys': sorted(im.keys()) if isinstance(im, dict) else [],
        }
        yktcore.log(f'[群聊] 仍然没有 IM 账号：{diag_info}')
        return {'ok': False, 'error': '服务端没给 IM 账号（cookie '
                + ('在' if diag_info['hasCookie'] else '不在') + '，user 字段 '
                + ','.join(diag_info['userKeys']) + '）', 'diag': diag_info}
    try:
        tok, err = cxchat.login(user, pwd)
    except Exception as e:                               # noqa: BLE001
        return {'ok': False, 'error': friendly_error(e)}
    if err:
        return {'ok': False, 'error': err}
    groups: list[dict] = []
    try:
        groups = cxchat.joined_groups(tok, user)[:20]
    except Exception as e:                               # noqa: BLE001
        yktcore.log(f'[群聊] 取群列表失败：{e}')
    return {'ok': True, 'uid': user, 'token': tok, 'appKey': cxchat.APP_KEY,
            'groups': [{'groupId': g.get('groupId'), 'name': g.get('name')} for g in groups]}


def write_settings(patch: dict, force_ai: bool = False) -> dict:
    with _SETTINGS_LOCK:
        return _write_settings_locked(patch, force_ai=force_ai)


def _write_settings_locked(patch: dict, force_ai: bool = False) -> dict:
    sv = _sv()
    cfg = sv.read_settings()
    if isinstance(patch.get('autoPlay'), bool):
        cfg['autoPlay'] = patch['autoPlay']
    streams = patch.get('streams') or {}
    if isinstance(streams, dict):
        for k in ('teacher', 'student', 'ppt'):
            if isinstance(streams.get(k), bool):
                cfg['streams'][k] = streams[k]
    ppt = patch.get('ppt') or {}
    if isinstance(ppt, dict):
        for k, lo, hi in (('fps', 5, 30), ('quality', 1, 10)):
            if ppt.get(k) is not None:
                try:
                    cfg['ppt'][k] = max(lo, min(hi, int(ppt[k])))
                except (TypeError, ValueError):
                    pass
    ykt = patch.get('ykt') or {}
    if isinstance(ykt, dict):
        mode = str(ykt.get('signMode') or '').strip().lower()
        if mode in YKT_SIGN_MODES:
            cfg['ykt']['signMode'] = mode
        if isinstance(ykt.get('autoSign'), bool):
            cfg['ykt']['autoSign'] = ykt['autoSign']
        if isinstance(ykt.get('qrAutoSign'), bool):
            cfg['ykt']['qrAutoSign'] = ykt['qrAutoSign']
        if isinstance(ykt.get('scanFreeFirst'), bool):
            cfg['ykt']['scanFreeFirst'] = ykt['scanFreeFirst']
        if isinstance(ykt.get('aiAutoAnswer'), bool):
            cfg['ykt']['aiAutoAnswer'] = ykt['aiAutoAnswer']
        um = str(ykt.get('unlimitedMode') or '').strip().lower()
        if um in ('notice', 'delay', 'ai'):
            cfg['ykt']['unlimitedMode'] = um
        if ykt.get('unlimitedDelayMin') is not None:
            try:
                cfg['ykt']['unlimitedDelayMin'] = max(1, min(180, int(ykt['unlimitedDelayMin'])))
            except (TypeError, ValueError):
                pass
    auto_cfg = patch.get('autoSign') or {}
    if isinstance(auto_cfg, dict):
        if auto_cfg.get('pollIntervalSec') is not None:
            try:
                sec = int(auto_cfg['pollIntervalSec'])
                cfg['autoSign']['pollIntervalSec'] = max(
                    autosign.MIN_POLL_INTERVAL,
                    min(autosign.MAX_POLL_INTERVAL, sec),
                )
            except (TypeError, ValueError):
                pass
        if isinstance(auto_cfg.get('webhookUrl'), str):
            wh = auto_cfg['webhookUrl'].strip()
            if not wh or wh.startswith(('http://', 'https://')):
                cfg['autoSign']['webhookUrl'] = wh
        if isinstance(auto_cfg.get('nightSleep'), bool):
            cfg['autoSign']['nightSleep'] = auto_cfg['nightSleep']
        for ak in ('scheduleSmartPoll', 'classRemind', 'examRemind'):
            if isinstance(auto_cfg.get(ak), bool):
                cfg['autoSign'][ak] = auto_cfg[ak]
        if isinstance(auto_cfg.get('preLiveQrWatch'), bool):
            cfg['autoSign']['preLiveQrWatch'] = auto_cfg['preLiveQrWatch']
        if isinstance(auto_cfg.get('breakQrWatch'), bool):
            cfg['autoSign']['breakQrWatch'] = auto_cfg['breakQrWatch']
        for _lk, _lo, _hi in (('preLiveQrLeadSec', 0, 300), ('preLiveQrHoldSec', 60, 600)):
            if auto_cfg.get(_lk) is not None:
                try:
                    cfg['autoSign'][_lk] = max(_lo, min(_hi, int(auto_cfg[_lk])))
                except (TypeError, ValueError):
                    pass
        if isinstance(auto_cfg.get('courseRules'), dict):
            cur_rules = cfg['autoSign'].setdefault('courseRules', {})
            cur_rules.update(_clean_course_rules(auto_cfg['courseRules']))
        rdel = auto_cfg.get('courseRulesDelete')
        if rdel == '__all__':
            cfg['autoSign']['courseRules'] = {}
        elif isinstance(rdel, list):
            cur_rules = cfg['autoSign'].setdefault('courseRules', {})
            for rk in rdel:
                cur_rules.pop(str(rk or '').strip(), None)
    jw_cfg = patch.get('jw') or {}
    if isinstance(jw_cfg, dict):
        if isinstance(jw_cfg.get('school'), str):
            sc = jwapi.normalize_school(jw_cfg['school'])
            cfg['jw']['school'] = sc
            jw_obj = getattr(sv, 'JW', None)
            state_obj = getattr(sv, 'STATE', None)
            if jw_obj is not None and state_obj is not None:
                jw_obj.set_school(sc)
                if sc == 'hfut':
                    with state_obj.lock:
                        if state_obj.no_account and not state_obj.courses:
                            state_obj.loaded = False
                else:
                    watcher = getattr(sv, 'LIVE_QR_WATCHER', None)
                    if watcher is not None:
                        watcher.cancel_all()
                    relay = getattr(sv, 'PPT_RELAY', None)
                    if relay is not None and relay.running and not relay.manual:
                        relay.stop()
                    with state_obj.lock:
                        state_obj.api = None
                        state_obj.username = ''
                        state_obj.courses = []
                        state_obj.no_account = True
                        state_obj.loaded = True
                        state_obj.offline = False
                        state_obj.error = ''
                        state_obj.status = (
                            '安徽大学模式 · 可使用教务 / 校园卡 / 在线课堂'
                            if sc == 'ahu'
                            else '免教务模式 · 可直接使用雨课堂 / 学习通'
                        )
                        state_obj.auto.update(phase='off', lessonId='', title='', streams=[],
                                              message='当前学校模式不启用教室直播',
                                              players=0, playerNames=[])
        if isinstance(jw_cfg.get('webVpn'), bool):
            cfg['jw']['webVpn'] = jw_cfg['webVpn']
            jw_obj = getattr(sv, 'JW', None)
            if jw_obj is not None:
                jw_obj.set_use_webvpn(jw_cfg['webVpn'])
    ob_cfg = patch.get('onboarding') or {}
    if isinstance(ob_cfg, dict):
        if isinstance(ob_cfg.get('done'), bool):
            cfg['onboarding']['done'] = ob_cfg['done']
        if isinstance(ob_cfg.get('skipped'), bool):
            cfg['onboarding']['skipped'] = ob_cfg['skipped']
        if ob_cfg.get('version') is not None:
            try:
                cfg['onboarding']['version'] = max(1, int(ob_cfg['version']))
            except (TypeError, ValueError):
                pass
    ai_cfg = patch.get('ai') or {}
    if isinstance(ai_cfg, dict):
        prov = str(ai_cfg.get('provider') or '').strip().lower()
        if prov in aihelper.PRESETS:
            cfg['ai']['provider'] = prov
        proto = str(ai_cfg.get('protocol') or '').strip().lower()
        if proto in aihelper.PROTOCOLS:
            cfg['ai']['protocol'] = proto
        for k, lim in (('baseUrl', 240), ('model', 120), ('apiKey', 240)):
            if isinstance(ai_cfg.get(k), str):
                val = ai_cfg[k].strip()[:lim]
                if k == 'baseUrl' and val and not val.startswith(('http://', 'https://')):
                    continue
                cfg['ai'][k] = val
        effort = str(ai_cfg.get('reasoningEffort') or '').strip().lower()
        if effort in aihelper.EFFORT_LEVELS:
            cfg['ai']['reasoningEffort'] = effort
        # 保存时校验：模型必须支持深度思考（用户要求「拒绝快速模式」）。
        # 只在新配的模型非空且确实换了模型时校验，避免旧配置被误拦。
        touched_model = ('model' in ai_cfg) or ('reasoningEffort' in ai_cfg)
        new_model = str(cfg['ai'].get('model') or '').strip()
        if (touched_model and new_model and not force_ai
                and not aihelper.model_supports_thinking(new_model)):
            raise ValueError(
                f'当前模型 {new_model} 不支持深度思考，请换用支持思考的模型'
                f'（如 deepseek-reasoner / o3 / claude-sonnet-4 / gemini-2.5 等）')
    cx = patch.get('cx') or {}
    if isinstance(cx, dict):
        loc = cx.get('location')
        if isinstance(loc, dict):
            cur = cfg['cx']['location']
            if 'address' in loc:
                cur['address'] = str(loc.get('address') or '').strip()
            if loc.get('lat') is not None:
                cur['lat'] = _clamp(loc.get('lat'), -90, 90)
            if loc.get('lng') is not None:
                cur['lng'] = _clamp(loc.get('lng'), -180, 180)
        # 下面这几项与 location 无关，必须在外层判断里 —— 之前误缩进到
        # `if isinstance(loc, dict)` 内部，导致只有同时改坐标时才生效：
        # 单独关「自动刷新」、单独加课都会被静默丢掉。
        ec = cx.get('extraCourses')
        if isinstance(ec, list):
            cfg['cx']['extraCourses'] = _clean_extra_courses(ec)
        if isinstance(cx.get('autoSign'), bool):
            cfg['cx']['autoSign'] = cx['autoSign']
        if isinstance(cx.get('autoLiveQr'), bool):
            cfg['cx']['autoLiveQr'] = cx['autoLiveQr']
        if isinstance(cx.get('locations'), list):
            cfg['cx']['locations'] = _clean_locations(cx['locations'])
        lid = str(cx.get('locationId') or '').strip()
        if lid:
            ids = [x['id'] for x in cfg['cx']['locations']]
            if lid in ids:
                cfg['cx']['locationId'] = lid
        if cx.get('probeWarnKm') is not None:
            cfg['cx']['probeWarnKm'] = _clamp(cx.get('probeWarnKm'), 1, 100)
        for k in ('mapKey', 'mapCity', 'primaryId', 'secondaryId'):
            if isinstance(cx.get(k), str):
                cfg['cx'][k] = cx[k].strip()[:120]
        if isinstance(cx.get('scanInactive'), bool):
            cfg['cx']['scanInactive'] = cx['scanInactive']
        if isinstance(cx.get('autoQuiz'), bool):
            cfg['cx']['autoQuiz'] = cx['autoQuiz']
        if cx.get('autoQuizSubjective') in ('skip_notify', 'ref_direct', 'ai_answer'):
            cfg['cx']['autoQuizSubjective'] = cx['autoQuizSubjective']
        if isinstance(cx.get('autoFanout'), bool):
            cfg['cx']['autoFanout'] = cx['autoFanout']
        if cx.get('placeSwitchKm') is not None:
            cfg['cx']['placeSwitchKm'] = _clamp(cx.get('placeSwitchKm'), 1, 200)
        mem = cx.get('locationMemory')
        if isinstance(mem, dict):
            cur = cfg['cx']['locationMemory']
            cur.update(_clean_location_memory(mem))
            if len(cur) > 200:
                for k in list(cur.keys())[:-200]:
                    cur.pop(k, None)
        mem_del = cx.get('locationMemoryDelete')
        if mem_del == '__all__':
            cfg['cx']['locationMemory'] = {}
        elif isinstance(mem_del, list):
            cur = cfg['cx']['locationMemory']
            for k in mem_del:
                cur.pop(str(k or '').strip(), None)
        # 让 location 始终等于当前默认地点：旧 UI 改 location、新 UI 改
        # locations/locationId，两条路最后都落到同一个状态。
        if cfg['cx']['locations']:
            if isinstance(loc, dict):
                for it in cfg['cx']['locations']:
                    if it['id'] == cfg['cx']['locationId']:
                        it['address'] = cfg['cx']['location']['address']
                        it['lat'] = cfg['cx']['location']['lat']
                        it['lng'] = cfg['cx']['location']['lng']
                        break
            else:
                for it in cfg['cx']['locations']:
                    if it['id'] == cfg['cx']['locationId']:
                        cfg['cx']['location'] = {'address': it['address'],
                                                 'lat': it['lat'],
                                                 'lng': it['lng']}
                        break
    try:
        sv.CRED_DIR.mkdir(parents=True, exist_ok=True)
        tmp = sv.SETTINGS_FILE.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), 'utf-8')
        os.replace(tmp, sv.SETTINGS_FILE)
    except OSError:
        pass
    if not (cfg.get('cx') or {}).get('autoQuiz'):
        cancel_fn = getattr(sv, '_cancel_all_auto_quiz', None)
        if cancel_fn is not None:
            cancel_fn()
    autosign_obj = getattr(sv, 'AUTOSIGN', None)
    if autosign_obj is not None:
        autosign_obj.notify_config_changed()
    return cfg


def export_settings(include_secrets: bool = False) -> dict:
    """导出当前设置供跨设备迁移；默认擦除 API Key / 地图 Key / Webhook。"""
    sv = _sv()
    cfg = sv.read_settings()
    try:
        _enrich_location_memory_names(cfg)
    except Exception:                                  # noqa: BLE001
        pass
    if not include_secrets:
        if isinstance(cfg.get('ai'), dict):
            cfg['ai']['apiKey'] = ''
        if isinstance(cfg.get('cx'), dict):
            cfg['cx']['mapKey'] = ''
        if isinstance(cfg.get('autoSign'), dict):
            cfg['autoSign']['webhookUrl'] = ''
    return {
        'hfutoneConfig': 1,
        'includeSecrets': bool(include_secrets),
        'exportedAt': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'settings': cfg,
    }


def import_settings(payload: dict) -> tuple[bool, dict | str]:
    """导入另一台设备导出的设置；空敏感字段不会覆盖本机已填写的密钥。"""
    sv = _sv()
    if not isinstance(payload, dict):
        return False, '配置格式必须是 JSON 对象'
    raw = payload.get('settings') if ('settings' in payload and isinstance(payload.get('settings'), dict)) else payload
    if not isinstance(raw, dict):
        return False, '缺少 settings 对象'
    if not any(k in raw for k in DEFAULT_SETTINGS):
        return False, '未识别到有效的 HFUTone 配置项'
    patch = json.loads(json.dumps(raw))
    # 若导出时选择脱敏（密钥为空字符串），导入时不抹掉本机已有密钥
    if isinstance(patch.get('ai'), dict) and not str(patch['ai'].get('apiKey') or '').strip():
        patch['ai'].pop('apiKey', None)
    if isinstance(patch.get('cx'), dict) and not str(patch['cx'].get('mapKey') or '').strip():
        patch['cx'].pop('mapKey', None)
    if isinstance(patch.get('autoSign'), dict) and not str(patch['autoSign'].get('webhookUrl') or '').strip():
        patch['autoSign'].pop('webhookUrl', None)
    try:
        return True, sv.write_settings(patch)
    except ValueError as exc:
        return False, str(exc)
