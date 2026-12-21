"""tests/test_cxscan.py —— 扫描分组的自检（fast 两阶段 / 跳过未激活 / 缓存）。

不联网：api 与 _scan_batch 全部替换成假的，只验证 scan() 的分组与调度。
"""
import sys
import threading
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


COURSES = [
    {'courseId': 'c1', 'classId': 'l1', 'cpi': 'p1', 'name': '课1', 'inactive': False},
    {'courseId': 'c2', 'classId': 'l2', 'cpi': 'p2', 'name': '课2', 'inactive': False},
    {'courseId': 'c3', 'classId': 'l3', 'cpi': 'p3', 'name': '课3', 'inactive': True},
]


class FakeApi:
    device = {'sc': 'x', '_t': 't', 'cid': 'c'}

    def courses(self, include_rest=False):
        return [dict(c) for c in COURSES]


class Signer(cxsign.CxSigner):
    def __init__(self):
        self._lock = threading.RLock()
        self._cache = {}
        self._last_scan = 0.0
        self._last_signs = []
        self.scan_inactive = True
        self._inactive_filling = False
        self.extra_courses = []
        self._cpi_cache = {}
        self._dead_chat_ids = set()
        self.api = FakeApi()
        self.batches = []
        self._fill_done = threading.Event()

    @property
    def ready(self):
        return True

    def _scan_batch(self, courses):
        ids = [c['courseId'] for c in courses]
        self.batches.append(ids)
        return [], set(ids), set(), set(), {}, []

    def _chat_signs(self, **kw):
        return []


print('--- 1. fast=True：先扫已激活，未激活放后台 ---')
sig = Signer()
sig.scan(force=True, fast=True)
check(sig.batches and set(sig.batches[0]) == {'c1', 'c2'},
      '第一次只扫已激活课程（%s）' % (sig.batches[0] if sig.batches else None))
sig._fill_done.wait(2.0)
import time
for _ in range(40):
    if len(sig.batches) > 1:
        break
    time.sleep(0.05)
check(len(sig.batches) > 1 and set(sig.batches[1]) == {'c3'},
      '后台补扫只扫未激活课程（%s）' % (sig.batches[1] if len(sig.batches) > 1 else None))

print('--- 2. fast=False：一次扫全部 ---')
sig2 = Signer()
sig2.scan(force=True, fast=False)
check(set(sig2.batches[0]) == {'c1', 'c2', 'c3'}, '非 fast 时一次扫完三门')

print('--- 3. scan_inactive=False：完全不扫未激活 ---')
sig3 = Signer()
sig3.scan_inactive = False
sig3.scan(force=True, fast=True)
check(set(sig3.batches[0]) == {'c1', 'c2'}, '关掉后第一批只有已激活')
time.sleep(0.3)
check(len(sig3.batches) == 1, '关掉后不起后台补扫（批次 %d）' % len(sig3.batches))

print('--- 4. 缓存 TTL：90 秒内不重扫 ---')
sig4 = Signer()
sig4.scan(force=True)
n1 = len(sig4.batches)
sig4.scan(force=False)
check(len(sig4.batches) == n1, 'TTL 内第二次走缓存，不再扫')

print('--- 5. force=True 无视缓存 ---')
sig4.scan(force=True)
check(len(sig4.batches) == n1 + 1, 'force 会重新扫')

print('--- 6. routes/cx.py POST /api/cx/scan 透传 fast + place/search 正确定义 city ---')
server_src = (Path(__file__).resolve().parent.parent / 'web' / 'routes' / 'cx.py').read_text('utf-8')
check("fast=bool(body.get('fast'" in server_src, 'POST /api/cx/scan 透传 fast 参数')
import ast
tree = ast.parse(server_src)
search_has_city = False
suggest_uses_city = False
for node in ast.walk(tree):
    if isinstance(node, ast.If) and isinstance(node.test, ast.Compare):
        src_seg = ast.get_source_segment(server_src, node) or ''
        if "path == '/api/cx/place/search'" in src_seg:
            search_has_city = ('city = ' in src_seg and 'region=city' in src_seg)
        if "path == '/api/cx/place/suggest'" in src_seg:
            suggest_uses_city = ('region=city' in src_seg)
check(search_has_city, '/api/cx/place/search 已定义 city 并传给 cxgeo.search')
check(suggest_uses_city, '/api/cx/place/suggest 使用带 mapCity 兜底的 city')

print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for m in fails:
        print('  -', m)
    sys.exit(1)
print('扫描分组自检全部通过')
