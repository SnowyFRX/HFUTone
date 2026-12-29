import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import cxapi as cx
import cxsign


class FakeStore:
    """群聊那条路要读 IM 账号。这里给个空 store，让它走「没有 IM 账号」的分支。"""

    def get_user(self):
        return {}


class FakeApi:
    """假学习通：只实现编排层用到的那几个方法。"""

    def __init__(self):
        self.cookie = 'k=v'
        self.uid = '100'
        self.name = '张三'
        self.school = 'HFUT'
        self.avatar = ''
        self.device = {'sc': 'sc-token', 'cid': 'cid-1'}
        self.signed = set()
        self.calls = []
        self.store = FakeStore()

    @property
    def ready(self):
        return True

    def profile(self):
        return {'ok': True, 'uid': self.uid, 'name': self.name}

    def courses(self):
        return [{'courseId': 'C1', 'classId': 'K1', 'cpi': 'P1',
                 'name': '高等数学', 'teacher': '李老师'}]

    def _raw_activities(self, course_id, class_id, cpi):
        return [
            {'activeId': 'A-normal', 'type': 2, 'name': '签到', 'desc': '普通',
             'startTime': 0, 'url': 'http://x/a', 'attendNum': 0,
             'status': True, 'signType': 'normal'},
            {'activeId': 'A-pattern', 'type': 2, 'name': '手势签到', 'desc': '',
             'startTime': 0, 'url': 'http://x/b', 'attendNum': 0,
             'status': True, 'signType': 'pattern'},
            {'activeId': 'A-code', 'type': 2, 'name': '签到码', 'desc': '',
             'startTime': 0, 'url': 'http://x/c', 'attendNum': 0,
             'status': True, 'signType': 'code'},
            {'activeId': 'A-loc', 'type': 2, 'name': '位置签到', 'desc': '',
             'startTime': 0, 'url': 'http://x/d', 'attendNum': 0,
             'status': True, 'signType': 'location'},
            {'activeId': 'A-qr', 'type': 2, 'name': '二维码签到', 'desc': '',
             'startTime': 0, 'url': 'http://x/e', 'attendNum': 0,
             'status': True, 'signType': 'qrcode'},
            # 非签到活动，应被过滤
            {'activeId': 'A-vote', 'type': 43, 'name': '投票', 'desc': '',
             'startTime': 0, 'url': 'http://x/f', 'attendNum': 0,
             'status': True, 'signType': None},
            # 已结束，应被过滤
            {'activeId': 'A-old', 'type': 2, 'name': '旧签到', 'desc': '',
             'startTime': 0, 'url': 'http://x/g', 'attendNum': 0,
             'status': False, 'signType': 'normal'},
        ]

    def active_info(self, aid):
        extra = {}
        if aid == 'A-normal':
            extra = {'showVCode': 1}          # 要验证码
        if aid == 'A-loc':
            extra = {'locationText': '翡翠湖校区', 'locationRange': '500'}
        return dict({'otherId': None}, **extra)

    def attend_info(self, aid):
        return {'status': 1 if aid in self.signed else 0}

    def sign_normal(self, cid, aid, url, object_id='', validate=''):
        self.calls.append(('normal', aid, validate))
        if not validate:
            return False, 'validate_enc2abc'
        self.signed.add(aid)
        return True, ''

    def sign_code(self, cid, aid, code, url, validate='', address='', lat=None, lng=None):
        self.calls.append(('code', aid, code))
        if code == 'bad':
            return False, '手势不正确'
        self.signed.add(aid)
        return True, ''

    def sign_location(self, cid, aid, addr, lat, lng, url, validate='', face_id='', face_enc=''):
        self.calls.append(('location', aid, addr, lat, lng))
        self.signed.add(aid)
        return True, ''

    def sign_qrcode(self, cid, aid, enc, url, **kw):
        self.calls.append(('qrcode', aid, enc))
        self.signed.add(aid)
        return True, ''

    def sign_detail(self, aid, code=''):
        return {'signCode': code or 'good'}

    def sign_token(self, fields):
        return cx.cc.md5(str(sorted(fields.items())))


fails = []
def check(cond, msg):
    if not cond:
        fails.append(msg)
        print('  [FAIL]', msg)


api = FakeApi()
s = cxsign.CxSigner(api)

print('--- 1. 扫描与分类 ---')
data = s.scan(force=True)
ids = [x['activeId'] for x in data['signs']]
print('发现签到:', ids)
check(data['ok'], 'scan 应成功')
check('A-vote' not in ids, '投票不该算签到')
check('A-old' not in ids, '已结束的不该出现')
check(len(ids) == 5, f'应有 5 个签到，实际 {len(ids)}')

by = {x['activeId']: x for x in data['signs']}
check(by['A-normal']['canAuto'] is False, '要验证码的普通签到不该算自动')
check('验证码' in by['A-normal']['missing'], '普通签到缺验证码')
check(by['A-pattern']['canAuto'] is False, '手势不该自动')
check(by['A-pattern']['missing'] == ['手势'], '手势 missing 不对')
check(by['A-code']['missing'] == ['签到码'], '签到码 missing 不对')
# 没配坐标时位置签到不算能自动，且标出缺位置
check(by['A-loc']['canAuto'] is False, '没配坐标时位置签到不该算自动')
check('位置' in by['A-loc']['missing'], '没配坐标时应标缺位置')
check(by['A-loc']['place'] == '翡翠湖校区', '位置描述没取到')
check(by['A-qr']['canAuto'] is False, '二维码不该自动')

print('--- 2. 缺输入时拒绝提交 ---')
r = s.sign(by['A-pattern'])
check(r['status'] == 'need', '手势缺输入应返回 need')
check(r['needs'] == ['手势'], 'needs 不对')
r = s.sign(by['A-code'])
check(r['needs'] == ['签到码'], '签到码 needs 不对')
r = s.sign(by['A-qr'])
check(r['needs'] == ['二维码'], '二维码 needs 不对')
r = s.sign(by['A-loc'])
check(r['needs'] == ['位置'], '位置 needs 不对')

print('--- 3. 给齐输入就签 ---')
r = s.sign(by['A-pattern'], pattern='12369')
check(r['ok'] and by['A-pattern']['signed'], f'手势签到应成功: {r}')

r = s.sign(by['A-code'], code='1234')
check(r['ok'], f'签到码应成功: {r}')

r = s.sign(by['A-loc'], address='翡翠湖校区', lat=31.86, lng=117.28)
check(r['ok'], f'位置签到应成功: {r}')
check(('location', 'A-loc', '翡翠湖校区', 31.86, 117.28) in api.calls,
      '位置参数没传对')

r = s.sign(by['A-qr'], enc='ENCTOKEN')
check(r['ok'], f'二维码签到应成功: {r}')

print('--- 4. 验证码回环 ---')
r = s.sign(by['A-normal'])
check(r['status'] == 'need' and '验证码' in r['needs'], f'应要求验证码: {r}')
check(r.get('enc2') == 'enc2abc', f'enc2 没解析出来: {r}')
r = s.sign(by['A-normal'], validate='VALID123')
check(r['ok'], f'带 validate 应成功: {r}')
check(('normal', 'A-normal', 'VALID123') in api.calls, 'validate 没传下去')

print('--- 5. 失败原因透传 ---')
api2 = FakeApi()
s2 = cxsign.CxSigner(api2)
d2 = s2.scan(force=True)
b2 = {x['activeId']: x for x in d2['signs']}
r = s2.sign(b2['A-code'], code='bad')
check(not r['ok'] and '手势不正确' in r['detail'], f'失败原因应透传: {r}')

print('--- 6. 一键自动 ---')
api3 = FakeApi()
s3 = cxsign.CxSigner(api3)
res = s3.sign_all_auto(address='翡翠湖校区', lat=31.86, lng=117.28)
print('done   :', [x['name'] for x in res['done']])
print('failed :', [x['name'] for x in res['failed']])
print('skipped:', [(x['name'], x['why']) for x in res['skipped']])
check(len(res['done']) == 1, f'只有位置签到能全自动，实际 {len(res["done"])}')
check(len(res['failed']) == 0, f'不该有失败（要验证码的应被跳过），实际 {len(res["failed"])}')
skipped_ids = {x['activeId'] for x in res['skipped']}
check({'A-pattern', 'A-code', 'A-qr', 'A-normal'} <= skipped_ids,
      f'待输入的应被跳过: {skipped_ids}')

print('--- 7. 二维码纯离线解析（不触碰服务端 sign_detail） ---')
sd_called = [0]
orig_sd = api.sign_detail
api.sign_detail = lambda *a, **kw: (sd_called.__setitem__(0, sd_called[0] + 1) or {})
try:
    ok, err = s.parse_qr('https://mobilelearn.chaoxing.com/widget/sign/e?id=A1&c=123&enc=E1')
    check(ok.get('activeId') == 'A1' and ok.get('enc') == 'E1', f'解析不对: {ok} {err}')
    check(sd_called[0] == 0, 'parse_qr 不应请求服务端 sign_detail（避免触发过期码 enc 刷新）')
    bad, err = s.parse_qr('https://example.com/x')
    check(not bad and '不是学习通' in err, f'非签到码应拒绝: {bad} {err}')
finally:
    api.sign_detail = orig_sd

print('--- 7b. 已结束活动检测与群聊去重 ---')
cxsign._CHAT_SIGNS.clear()
n_add = cxsign.set_chat_signs([
    {'activeId': ' 9001 ', 'title': '乐'},
    {'activeId': '9001', 'title': '乐'},
])
check(n_add == 1 and len(cxsign._CHAT_SIGNS) == 1, 'set_chat_signs 应对空白/重复 activeId 严格去重')
cxsign._CHAT_SIGNS.clear()

orig_ai = api.active_info
api.active_info = lambda aid: {'otherId': 2, 'status': 2, 'starttime': 1700000000000}
try:
    ended_item = s._describe(
        {'courseId': 'C1', 'classId': 'K1', 'cpi': '', 'name': '乐'},
        {'activeId': 'A-ended', 'name': '二维码签到', 'desc': '', 'url': '',
         'startTime': 0, 'endTime': 0, 'signType': 'qrcode', 'status': 0},
    )
    check(ended_item.get('ended') is True, 'active_info.status == 2 应判定为已结束')
    check(ended_item.get('startTime') == 1700000000000, '应从 active_info 回填 startTime')
finally:
    api.active_info = orig_ai

# 课程中心已包含 C1 时，哪怕群聊消息本身缺失 courseId（靠 sign_detail 补齐或课名匹配），
# 只要不在实时 activities() 中也应被立即识别为残影淘汰
cxsign._CHAT_SIGNS.clear()
cxsign.set_chat_signs([
    {'activeId': 'A-stale-chat-1', 'courseId': 'C1', 'classId': 'K1', 'courseName': '高等数学', 'title': '乐'},
    {'activeId': 'A-stale-chat-2', 'courseId': '', 'classId': '', 'courseName': '高等数学', 'title': '乐'},
])
scan_fresh = s.scan(force=True)
fresh_ids = {x['activeId'] for x in scan_fresh['signs']}
check('A-stale-chat-1' not in fresh_ids and 'A-stale-chat-2' not in fresh_ids,
      f'已知课程中已结束的群聊旧活动（含缺 courseId 的消息）不应残留在列表中: {fresh_ids}')
cxsign._CHAT_SIGNS.clear()

# 带范围限制的二维码签到返回距离时，自动触发三点定位校准
import math
target_lat, target_lng = 31.8650, 117.2850
qr_calls = []
orig_sqr = api.sign_qrcode
def fake_sign_qr_dist(cid, aid, enc, url, address='', lat=None, lng=None, **kw):
    qr_calls.append((lat, lng, enc, kw.get('enc2', ''), kw.get('validate', '')))
    if lat is None or lng is None:
        return False, 'errorLocation'
    # 近似欧氏米数用于三点反解
    dy = (lat - target_lat) * 111320.0
    dx = (lng - target_lng) * 111320.0 * math.cos(math.radians(target_lat))
    dist = math.hypot(dx, dy)
    if dist <= 120.0:
        return True, ''
    return False, f'距教师指定签到地点{dist:.1f}米'

api.sign_qrcode = fake_sign_qr_dist
try:
    qr_loc_item = dict(by['A-qr'], activeId='A-qr-loc', place='教学楼')
    res_qrloc = s.sign(qr_loc_item, enc='ENC_OK', enc2='ENC2_OK', address='教学楼',
                       lat=31.8580, lng=117.2780, validate='VAL_PRE', probe=True)
    check(res_qrloc['ok'], f'二维码签到遇距离超限应自动三点定位成功: {res_qrloc}')
    check(len(qr_calls) >= 3 and qr_calls[-1][2] == 'ENC_OK'
          and qr_calls[-1][3] == 'ENC2_OK' and qr_calls[-1][4] == 'VAL_PRE',
          f'二维码三点定位应全程分离携带 enc + enc2 + validate: {qr_calls}')
finally:
    api.sign_qrcode = orig_sqr

print('--- 8. 人脸现场捕获回环 ---')
import tempfile
import os
orig_face_cls = cx.CxFace
orig_has_local = cx.has_local_face
try:
    face_calls = []

    class FakeFace:
        def __init__(self, _api):
            pass

        def face_id(self, image_path=''):
            face_calls.append(image_path)
            if image_path:
                return 'OID_LIVE', ''
            return '', '取历史人脸失败'

        def face_enc(self, aid, fid):
            return f'ENC_{fid}', ''

    cx.CxFace = FakeFace
    cx.has_local_face = lambda: False
    face_item = dict(by['A-loc'], activeId='A-face', needFace=True)
    # 1) 缺历史人脸且没传现场照片 -> 返回 need=['人脸'] 引导现场捕获
    r = s.sign(face_item, address='翡翠湖校区', lat=31.86, lng=117.28)
    check(r['status'] == 'need' and '人脸' in r['needs'],
          f'拿不到人脸时应返回 need=[人脸]: {r}')
    # 2) 传入现场捕获照片 -> 拿到 OID_LIVE + ENC_OID_LIVE 并签到成功
    fd, tmp_jpg = tempfile.mkstemp(suffix='.jpg')
    os.close(fd)
    try:
        r2 = s.sign(face_item, address='翡翠湖校区', lat=31.86, lng=117.28,
                    face_path=tmp_jpg)
        check(r2['ok'], f'带现场人脸照片应签到成功: {r2}')
        check(tmp_jpg in face_calls, 'face_id 应收到现场照片路径')
    finally:
        if os.path.exists(tmp_jpg):
            os.remove(tmp_jpg)
finally:
    cx.CxFace = orig_face_cls
    cx.has_local_face = orig_has_local

# 3) 真路径校验本机底图读写（不 mock local_face_path / core.CONFIG_DIR）
orig_cfg_dir = cx.core.CONFIG_DIR
tmp_cfg = Path(tempfile.mkdtemp(prefix='hfutone-face-test-'))
try:
    cx.core.CONFIG_DIR = tmp_cfg
    check(cx.has_local_face() is False, '初始不应有本机人脸底图')
    saved_p = cx.save_local_face(b'\xff\xd8\xff\xe0FACE\xff\xd9')
    check(os.path.isfile(saved_p) and cx.has_local_face() is True, 'save_local_face 应成功落盘')
    check(cx.clear_local_face() is True and cx.has_local_face() is False, 'clear_local_face 应清理底图')
finally:
    cx.core.CONFIG_DIR = orig_cfg_dir
    try:
        for p in tmp_cfg.iterdir():
            p.unlink()
        tmp_cfg.rmdir()
    except OSError:
        pass

print('--- 9. 多重条件全堆叠（手势 + 位置三点定位 + 验证码 enc2/validate + 人脸） ---')
orig_sc = api.sign_code
orig_face_cls2 = cx.CxFace
stack_calls = []


class StackFace:
    def __init__(self, _api):
        pass

    def face_id(self, image_path=''):
        return 'FACE_STACK', ''

    def face_enc(self, aid, fid):
        return f'FENC_{fid}', ''


def fake_sign_code_stacked(cid, aid, code, url, validate='', address='', lat=None, lng=None, **kw):
    stack_calls.append({
        'code': code, 'validate': validate, 'enc2': kw.get('enc2', ''),
        'face_id': kw.get('face_id', ''), 'face_enc': kw.get('face_enc', ''),
        'lat': lat, 'lng': lng, 'addr': address,
    })
    dy = (lat - target_lat) * 111320.0
    dx = (lng - target_lng) * 111320.0 * math.cos(math.radians(target_lat))
    dist = math.hypot(dx, dy)
    if dist <= 120.0:
        return True, ''
    return False, f'errorLocation2_{dist:.1f}'


api.sign_code = fake_sign_code_stacked
cx.CxFace = StackFace
try:
    stacked_item = dict(by['A-pattern'], activeId='A-stacked',
                        needFace=True, needLocation=True, needCaptcha=True,
                        place='西二教学楼')
    res_st = s.sign(stacked_item, pattern='14789', address='西二教学楼',
                    lat=31.8580, lng=117.2780, validate='V_STACK',
                    enc2='E2_STACK', probe=True)
    check(res_st['ok'], f'手势+位置+验证码+人脸四重堆叠应自动三点定位并签到成功: {res_st}')
    last_c = stack_calls[-1]
    check(last_c['code'] == '14789' and last_c['validate'] == 'V_STACK'
          and last_c['enc2'] == 'E2_STACK' and last_c['face_id'] == 'FACE_STACK'
          and last_c['face_enc'] == 'FENC_FACE_STACK',
          f'堆叠字段未完整送达底层接口: {last_c}')
finally:
    api.sign_code = orig_sc
    cx.CxFace = orig_face_cls2

print('--- 10. active_info 缺失时不误标「可直接签」且 clear_runtime_cache 彻底清空 ---')
orig_ai10 = api.active_info
api.active_info = lambda aid: {}
try:
    gest_item = s._describe(
        {'courseId': 'C1', 'classId': 'K1', 'cpi': '', 'name': '概率论与数理统计'},
        {'activeId': 'A-gest-noinfo', 'name': '手势签到', 'desc': '', 'url': '',
         'startTime': 0, 'endTime': 0, 'signType': '', 'status': 0,
         'msgTime': 1700000123000},
    )
    check(gest_item.get('signType') == 'pattern' and gest_item.get('canAuto') is False
          and '手势' in (gest_item.get('missing') or []),
          f'active_info 缺失时手势签到应按标题推断类型且绝不标 canAuto=True: {gest_item}')
    check(gest_item.get('infoOk') is False and gest_item.get('startTime') == 1700000123000,
          'active_info 缺失时应标 infoOk=False 并回落到 msgTime')
    qr_noinfo = s._describe(
        {'courseId': 'C1', 'classId': 'K1', 'cpi': '', 'name': '乐'},
        {'activeId': 'A-qr-noinfo', 'name': '二维码签到', 'desc': '', 'url': '',
         'startTime': 0, 'endTime': 0, 'signType': '', 'status': 0},
    )
    check(qr_noinfo.get('signType') == 'qrcode' and qr_noinfo.get('canAuto') is False,
          f'active_info 缺失时二维码签到不应标 canAuto=True: {qr_noinfo}')
    norm_noinfo = s._describe(
        {'courseId': 'C1', 'classId': 'K1', 'cpi': '', 'name': '电工'},
        {'activeId': 'A-norm-noinfo', 'name': '20261211课堂签到', 'desc': '', 'url': '',
         'startTime': 0, 'endTime': 0, 'signType': '', 'status': 0},
    )
    check(norm_noinfo.get('canAuto') is False,
          f'active_info 缺失且无 signType 的未知群聊签到不得误标 canAuto=True: {norm_noinfo}')
finally:
    api.active_info = orig_ai10

s.upsert_im_sign({'activeId': 'A-clear-test', 'courseName': '测试课', 'name': '签到'})
check(any(x.get('activeId') == 'A-clear-test' for x in s._snapshot()['signs']),
      'upsert_im_sign 写入内存快照')
s.clear_runtime_cache()
snap_after = s._snapshot()
check(not snap_after['signs'] and not snap_after['courses'],
      'clear_runtime_cache 登出后彻底清空 _last_signs 与 _cache')

if fails:
    print(f'\n共 {len(fails)} 项失败')
    raise SystemExit(1)
print('\n全部通过')
