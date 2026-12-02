"""tests/test_cxlocate.py —— 位置探测（三点定位 / 两层主次地点）的行为自检。

不联网：submit 与逆地理都替换成假实现，只验证几何与分支逻辑。
覆盖 2026-12-02 那轮修复：
  1. 探测点直接命中 → 不再重复提交
  2. 探测偏移按距离自适应（含上下限与经度折算）
  3. depth>=1 时不再切次地点（防止同一组坐标重复提交）
  4. 逆地理失败时 _calibrated.addrSource == 'local'
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import cxsign

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


def meters(msg):
    d = cxsign._parse_meters(msg)
    return d if d is not None else 0


class FakeSigner(cxsign.CxSigner):
    """只带探测所需的最小状态，跳过真正的网络初始化。"""

    def __init__(self, target, reverse=None):
        self.primary_location = {}
        self.secondary_location = {}
        self.place_switch_km = 10.0
        self.map_key = ''
        self.default_location = {}
        self.target = target          # 假想的「老师设的点」
        self.reverse = reverse        # None 表示逆地理失败
        self.calls = []
        self.rev_calls = []

    def dist_to_target(self, lat, lng):
        return self._haversine_km(lat, lng, self.target[0], self.target[1]) * 1000

    def _reverse_addr(self, lat, lng):
        self.rev_calls.append((lat, lng))
        if self.reverse is None:
            return ''
        return self.reverse(lat, lng)


def make_submit(signer):
    """假提交：落在目标 30 米内算成功，否则回距离文案。"""
    def submit(lat, lng, addr=None):
        signer.calls.append((round(lat, 6), round(lng, 6), addr))
        d = signer.dist_to_target(lat, lng)
        if d <= 30:
            return True, 'success'
        return False, '距教师指定签到地点%.1f米，不在可签到范围内。' % d
    return submit


print('--- 1. _solve_point：三点定位解出目标点 ---')
T = (31.85, 117.30)
base = (31.84, 117.29)
off_lat, off_lng = 0.004, 0.0047
obs = [
    (base[0], base[1], 0),
    (base[0] + off_lat, base[1], 0),
    (base[0], base[1] + off_lng, 0),
]
def hav(a, b, c, d):
    return cxsign.CxSigner._haversine_km(a, b, c, d) * 1000
obs = [
    (obs[0][0], obs[0][1], hav(obs[0][0], obs[0][1], T[0], T[1])),
    (obs[1][0], obs[1][1], hav(obs[1][0], obs[1][1], T[0], T[1])),
    (obs[2][0], obs[2][1], hav(obs[2][0], obs[2][1], T[0], T[1])),
]
pt = cxsign._solve_point(obs)
check(pt is not None, '三个观测能解出交点')
if pt:
    err = hav(pt[0], pt[1], T[0], T[1])
    check(err < 60, '解出的点离真实目标 %.1f 米（<60m）' % err)
check(cxsign._solve_point(obs[:2]) is None, '只有两个观测时返回 None')

print('--- 2. 探测偏移按距离自适应 ---')
signer = FakeSigner(T)
for d0, lo, hi in ((100, 0.30, 0.40), (800, 0.35, 0.50),
                   (5000, 2.5, 3.0), (50000, 2.9, 3.1)):
    d_lat, d_lng = signer._probe_offset_deg(d0, 31.84)
    km_lat = d_lat * 111.32
    check(lo <= km_lat <= hi, 'd0=%dm 时纬度位移 %.2fkm 落在 %.1f~%.1f' % (d0, km_lat, lo, hi))
small = signer._probe_offset_deg(300, 31.84)
big = signer._probe_offset_deg(8000, 31.84)
check(small[0] < big[0], '距离越大偏移越大（%.5f < %.5f）' % (small[0], big[0]))
check(small[1] > small[0], '经度偏移大于纬度（按 cos(lat) 等距折算）')

print('--- 3. 探测点直接命中：不再重复提交 ---')
signer = FakeSigner(T)
signer.primary_location = {'address': '主地点', 'lat': 31.84, 'lng': 117.29}
submit = make_submit(signer)
# 当前点距目标 300 米 → 第一个探测点（d0*55%=165m，被夹到 350m）可能正好覆盖
signer.target = (31.84, 117.2927)      # 约 250 米外
d0 = signer.dist_to_target(31.84, 117.29)
ok, msg = signer._sign_location_auto(
    'c1', 'a1', 'u', '主地点', 31.84, 117.29, d0, {}, submit)
check(ok, '最终返回成功（%s）' % msg)
check(len(signer.calls) <= 3, '提交次数 %d <= 3，没有重复提交' % len(signer.calls))
check('校准' in msg or 'success' in msg, '文案说明已校准')

print('--- 4. 三个距离解出坐标 → 逆地理 → 提交一次 ---')
signer = FakeSigner((31.8600, 117.3100))
signer.primary_location = {'address': '主地点', 'lat': 31.84, 'lng': 117.29}
signer.reverse = lambda la, ln: '安徽省合肥市蜀山区测试路 1 号'
submit = make_submit(signer)
d0 = signer.dist_to_target(31.84, 117.29)
ok, msg = signer._sign_location_auto(
    'c1', 'a1', 'u', '主地点', 31.84, 117.29, d0, {}, submit)
check(ok, '定位后签到成功（%s）' % msg)
check(len(signer.rev_calls) >= 1, '调用过逆地理')
item = {}
signer2 = FakeSigner((31.8600, 117.3100))
signer2.primary_location = signer.primary_location
signer2.reverse = lambda la, ln: '测试路 1 号'
submit2 = make_submit(signer2)
signer2._sign_location_auto('c1', 'a1', 'u', '主地点', 31.84, 117.29, d0, item, submit2)
check(item.get('_calibrated', {}).get('addrSource') == 'map', '逆地理成功时 addrSource=map')

print('--- 5. 逆地理失败：addrSource=local，地址沿用旧值 ---')
item = {}
signer = FakeSigner((31.8600, 117.3100))     # reverse=None → 失败
signer.primary_location = {'address': '主地点', 'lat': 31.84, 'lng': 117.29}
submit = make_submit(signer)
signer._sign_location_auto('c1', 'a1', 'u', '主地点', 31.84, 117.29, d0, item, submit)
cal = item.get('_calibrated') or {}
check(cal.get('addrSource') == 'local', '逆地理失败时 addrSource=local')
check(cal.get('address') == '主地点', '地址沿用调用方给的那行')

print('--- 6. 主地点太远 → 切次地点；次地点失败后不再切 ---')
# 目标在次地点附近，主地点在 13km 外
signer = FakeSigner((31.7659, 117.1855))     # 次地点附近
signer.primary_location = {'address': '主地点', 'lat': 31.8447, 'lng': 117.2954}
signer.secondary_location = {'address': '次地点', 'lat': 31.7659, 'lng': 117.1855}
signer.reverse = lambda la, ln: '反解地址'
submit = make_submit(signer)
d0 = signer.dist_to_target(31.8447, 117.2954)
ok, msg = signer._sign_location_auto(
    'c1', 'a1', 'u', '主地点', 31.8447, 117.2954, d0, {}, submit)
check(ok, '切到次地点后签上（%s）' % msg)
check(any(c[2] == '次地点' for c in signer.calls), '有一次提交用的是次地点的地址')

print('--- 7. depth>=1 不再切次地点（防重复） ---')
signer = FakeSigner((40.0, 100.0))           # 目标在极远处，谁都签不上
signer.primary_location = {'address': '主地点', 'lat': 31.8447, 'lng': 117.2954}
signer.secondary_location = {'address': '次地点', 'lat': 31.7659, 'lng': 117.1855}
submit = make_submit(signer)
d0 = signer.dist_to_target(31.8447, 117.2954)
ok, msg = signer._sign_location_auto(
    'c1', 'a1', 'u', '主地点', 31.8447, 117.2954, d0, {}, submit)
check(not ok, '全都签不上，返回失败')
check(len(signer.calls) <= 8, '提交次数 %d 有上限（<=8）' % len(signer.calls))
addrs = [c[2] for c in signer.calls]
check(addrs.count('次地点') <= 4, '次地点最多被提交 4 次（1 次起测 + 2 次探测 + 最多 1 次落点，实际 %d）' % addrs.count('次地点'))

print('--- 8. 没有坐标来源时的兜底 ---')
signer = FakeSigner(T)
submit = make_submit(signer)
ok, msg = signer._sign_location_auto(
    'c1', 'a1', 'u', '校区', 31.84, 117.29, 0, {}, submit)
check(isinstance(ok, bool), 'd0=0 时不炸，返回布尔')


print('--- 9. 探测命中但地址不同：补交一次修正地址 ---')
import threading


class OverlayApi:
    """按调用顺序回放的假接口：第 1 次失败给距离，之后成功。"""

    def __init__(self):
        self.calls = []

    def sign_code(self, cid, aid, code, url, validate='', address='',
                  lat=None, lng=None, **kw):
        self.calls.append((address, round(lat, 6) if lat is not None else None))
        if len(self.calls) == 1:
            return False, 'errorLocation2_900.0'
        return True, 'success'


class OverlaySigner(cxsign.CxSigner):
    def __init__(self, rev):
        self.api = OverlayApi()
        self._lock = threading.RLock()
        self._signing = set()
        self.primary_location = {}
        self.secondary_location = {}
        self.default_location = {}
        self.place_switch_km = 10.0
        self.map_key = ''
        self.probe_warn_km = 5.0
        self._rev = rev

    def _reverse_addr(self, la, ln):
        return self._rev

    def _mark_local_signed(self, aid):
        pass

    def _refresh_one(self, item):
        pass


ITEM = {'activeId': 'a1', 'courseId': 'c1', 'signType': 'pattern',
        'url': 'u', 'needLocation': True}

sig = OverlaySigner('安徽省合肥市蜀山区九龙路111号')
ok, _ = sig._sign_location_auto(
    'c1', 'a1', 'u', '工大屯溪路', 31.84, 117.29, 900, dict(ITEM),
    lambda la, ln, ad=None: sig.api.sign_code('c1', 'a1', '1', 'u',
                                              address=ad or '工大屯溪路',
                                              lat=la, lng=ln))
check(ok, '命中后返回成功')
addrs = [c[0] for c in sig.api.calls]
check('安徽省合肥市蜀山区九龙路111号' in addrs, '补交时用的是逆地理地址')
check(len(sig.api.calls) <= 3, '提交 %d 次（<=3）' % len(sig.api.calls))

sig2 = OverlaySigner('工大屯溪路')
sig2._sign_location_auto(
    'c1', 'a1', 'u', '工大屯溪路', 31.84, 117.29, 900, dict(ITEM),
    lambda la, ln, ad=None: sig2.api.sign_code('c1', 'a1', '1', 'u',
                                               address=ad or '工大屯溪路',
                                               lat=la, lng=ln))
check(len(sig2.api.calls) == 2, '地址相同不补交（%d 次）' % len(sig2.api.calls))

sig3 = OverlaySigner('')
sig3._sign_location_auto(
    'c1', 'a1', 'u', '工大屯溪路', 31.84, 117.29, 900, dict(ITEM),
    lambda la, ln, ad=None: sig3.api.sign_code('c1', 'a1', '1', 'u',
                                               address=ad or '工大屯溪路',
                                               lat=la, lng=ln))
check(len(sig3.api.calls) == 2, '逆地理失败不补交（%d 次）' % len(sig3.api.calls))

# 探测命中 + 老师填了 place：应跳过逆地理，且补交用老师填的 place（绝不传空串）
sig_tp = OverlaySigner('')
rev_calls = []
sig_tp._reverse_addr = lambda la, ln: (rev_calls.append((la, ln)) or '')
item_tp = dict(ITEM, place='主楼301')
ok_tp, _ = sig_tp._sign_location_auto(
    'c1', 'a1', 'u', '工大屯溪路', 31.84, 117.29, 900, item_tp,
    lambda la, ln, ad=None: sig_tp.api.sign_code('c1', 'a1', '1', 'u',
                                                 address=ad,
                                                 lat=la, lng=ln))
check(ok_tp, '老师填 place 时探测命中返回成功')
check(len(rev_calls) == 0, '老师填 place 时不调用逆地理（节省额度）')
check(sig_tp.api.calls[-1][0] == '主楼301',
      '补交修正地址传的是老师填的 place（实际 %r）' % (sig_tp.api.calls[-1][0],))

print('--- 10. 提示线：probe=False 时按距离给提示 ---')
cs = cxsign.CxSigner.__new__(cxsign.CxSigner)
cs.probe_warn_km = 5.0
notes = {}
cs._note_probe(notes, 800, False)
check(notes.get('probeAvailable') is True and 'probeHint' not in notes,
      '未超提示线：只给「可再试」，不吓人')
notes = {}
cs._note_probe(notes, 12000, False)
check('可能不是这个校区' in (notes.get('probeHint') or ''), '超提示线：文案提醒可能换校区')
notes = {}
cs._note_probe(notes, 12000, True)
check(notes == {}, '自动路径不写纸条（不打断）')

print('--- 11. usedLocation 不携带错地址 + 空地址记忆不阻断下次签到 ---')
item2 = dict(ITEM, _calibrated={'lat': 31.84, 'lng': 117.29, 'address': '主地点', 'addrSource': 'local'})
sig4 = OverlaySigner('')
sig4._local_signed = {}
sig4.api.sign_code = lambda *a, **k: (True, 'success')
res = sig4.sign(item2, pattern='12369', address='主地点',
                lat=31.84, lng=117.29, probe=True)
loc = res.get('usedLocation') or {}
check(loc.get('address') == '', '逆地理失败时 usedLocation.address 为空')
check(loc.get('lat') is not None, '坐标仍然保留')

# 下次拿着空地址的课程记忆 + 老师没填 place 的普通位置签到：应兜底主地点地址而不是判「要位置」
sig5 = OverlaySigner('')
sig5._local_signed = {}
sig5.primary_location = {'address': '工大翡翠湖校区', 'lat': 31.7659, 'lng': 117.1855}
seen_addrs = []
sig5.api.sign_location = lambda cid, aid, addr, la, ln, url, **k: (seen_addrs.append(addr) or True, 'success')
item_mem = {'activeId': 'a_mem', 'courseId': 'c1', 'signType': 'location', 'url': 'u', 'place': ''}
res_mem = sig5.sign(item_mem, address='', lat=31.84, lng=117.29, probe=False)
check(res_mem.get('ok') is True, '课程记忆空地址 + 无 place 时仍能签到成功（%s）' % res_mem)
check(seen_addrs == ['工大翡翠湖校区'], '兜底使用主地点地址（实际 %s）' % seen_addrs)


print('--- 12. 探测冷却：自动路径被挡，手动路径不受限 ---')


class CoolApi:
    def __init__(self):
        self.calls = []

    def sign_code(self, cid, aid, code, url, validate='', address='',
                  lat=None, lng=None, **kw):
        self.calls.append((address, round(lat, 6) if lat is not None else None))
        return False, 'errorLocation2_900.0'      # 永远差 900 米


class CoolSigner(cxsign.CxSigner):
    def __init__(self):
        self.api = CoolApi()
        self._lock = threading.RLock()
        self._signing = set()
        self.primary_location = {'address': '主地点', 'lat': 31.84, 'lng': 117.29}
        self.secondary_location = {}
        self.default_location = {}
        self.place_switch_km = 10.0
        self.map_key = ''
        self.probe_warn_km = 5.0
        self._probe_cool = {}
        self.probe_cooldown_sec = 1800

    def _reverse_addr(self, la, ln):
        return ''

    def _mark_local_signed(self, aid):
        pass

    def _refresh_one(self, item):
        pass


ITEM5 = {'activeId': 'a1', 'courseId': 'c1', 'signType': 'pattern',
         'url': 'u', 'needLocation': True}

# 第一次自动探测：会探（调用次数 > 1）
sig = CoolSigner()
sig.sign(ITEM5, pattern='1', address='主地点', lat=31.84, lng=117.29,
         trigger='auto')
first_n = len(sig.api.calls)
check(first_n > 1, '自动路径第一次会探测（%d 次调用）' % first_n)
check(sig._probe_cooled('c1'), '探测失败后进入冷却')

# 第二次自动探测：冷却期内只提交一次
sig.api.calls = []
sig.sign(ITEM5, pattern='1', address='主地点', lat=31.84, lng=117.29,
         trigger='auto')
second_n = len(sig.api.calls)
check(second_n == 1, '冷却期内自动路径只提交不探测（%d 次）' % second_n)

# 手动点：不受冷却限制，照探
sig.api.calls = []
sig.sign(ITEM5, pattern='1', address='主地点', lat=31.84, lng=117.29,
         trigger='manual')
manual_n = len(sig.api.calls)
check(manual_n > 1, '手动路径不受冷却限制（%d 次）' % manual_n)

print('--- 13. 老师填的地点名优先于逆地理 ---')
sig2 = CoolSigner()
sig2._reverse_addr = lambda la, ln: '逆地理地址'
sig2.api.sign_code = lambda *a, **k: (True, 'success')
item6 = dict(ITEM5, place='主楼301')
sig2._sign_location_auto('c1', 'a1', 'u', '主地点', 31.84, 117.29, 900, item6,
                         lambda la, ln, ad=None: (True, 'success'))
cal6 = item6.get('_calibrated') or {}
check(cal6.get('address') == '主楼301', '地址用老师填的「主楼301」')
check(cal6.get('addrSource') == 'teacher', 'addrSource=teacher')

# 首次直接命中（无需三角定位）时，只要老师填了 place，也必须优先提交 place 而不是旧的本地地址
sig_direct = OverlaySigner('')
sig_direct._local_signed = {}
direct_addrs = []
sig_direct.api.sign_location = lambda cid, aid, addr, la, ln, url, **k: (
    direct_addrs.append(addr) or True, 'success'
)
item_direct = {'activeId': 'a_dir', 'courseId': 'c1', 'signType': 'location',
               'url': 'u', 'place': '合肥工业大学-西二教学楼'}
res_dir = sig_direct.sign(item_direct, address='马鞍山路辅路', lat=31.84, lng=117.29, probe=True)
check(res_dir.get('ok') is True and direct_addrs == ['合肥工业大学-西二教学楼'],
      '首次直接命中时也优先使用老师填的 locationText（实际 %s）' % direct_addrs)

print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for m in fails:
        print('  -', m)
    sys.exit(1)
print('位置探测自检全部通过')
