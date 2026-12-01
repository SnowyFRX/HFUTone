"""二维码解析：过期码只标记、不拦截。

学习通签到接口只认 enc，c（signCode）只是老师那边的展示码。所以展示码
过期不影响提交——早先这里 c 对不上就返回错误，把本来能签的路堵死了。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import cxsign
import yktqr

fails = []


def check(cond, msg):
    print(('  [通过] ' if cond else '  [FAIL] ') + msg)
    if not cond:
        fails.append(msg)


class FakeApi:
    def __init__(self, server_code='NEW'):
        self.server_code = server_code

    def sign_detail(self, aid, code):
        if self.server_code is None:
            raise OSError('网络挂了')
        return {'signCode': self.server_code}


def parse(url, server_code='NEW'):
    s = cxsign.CxSigner.__new__(cxsign.CxSigner)
    s.api = FakeApi(server_code)
    return s.parse_qr(url)


BASE = 'https://mobilelearn.chaoxing.com/widget/sign/e?id=1&enc=ENC'

print('--- 1. 纯离线解析：放行且不向服务端发 sign_detail 请求 ---')
s_chk = cxsign.CxSigner.__new__(cxsign.CxSigner)
s_chk.api = FakeApi('NEW')
called = [0]
s_chk.api.sign_detail = lambda *a, **kw: (called.__setitem__(0, called[0] + 1) or {'signCode': 'NEW'})
d, e = s_chk.parse_qr(BASE + '&c=OLD')
check(e == '', '不返回错误')
check(called[0] == 0, '不请求服务端 sign_detail，避免刷新过期码 enc')
check(d.get('enc') == 'ENC', 'enc 原样带出')

print('--- 2. 展示码当前：不标记 ---')
d, e = parse(BASE + '&c=NEW', 'NEW')
check(e == '' and d.get('expired') is False, '不标记过期')

print('--- 3. 服务端没给 signCode（非动态码）：放行 ---')
d, e = parse(BASE + '&c=X', '')
check(e == '' and d.get('expired') is False, '按未过期处理')

print('--- 4. 复核请求失败：仍然放行 ---')
d, e = parse(BASE + '&c=OLD', None)
check(e == '', '复核失败不阻断提交')

print('--- 5. 非学习通链接：拒绝 ---')
d, e = parse('https://example.com/x')
check(e != '', '返回错误')

print('--- 6. 安卓：没有 cv2 时改走 Java/ZXing 解码器 ---')
# 安卓端的 APK 里没有 cv2/numpy，图片解码靠 app 自带的 QrDecode.java（ZXing）。
# 这里只替换 yktqr 里那两个内部函数来模拟两条路，不依赖真机、也不依赖 zxing。
CX_URL = 'https://mobilelearn.chaoxing.com/widget/sign/e?id=1&c=NEW&enc=ENC'
_orig_cv2 = yktqr._decode_cv2
_orig_android = yktqr._decode_android

yktqr._decode_cv2 = lambda buf, scale=1.0: []          # cv2 不可用/解不出
yktqr._decode_android = lambda buf: [CX_URL]           # 假 Java 解码器交出一条码
got = yktqr.decode_bytes(b'fake-jpeg-bytes')
check(got == [CX_URL], 'cv2 解不出时由 Java 解码器兜住')
check(yktqr.pick_cx(got) == [CX_URL], 'Java 给的码能过学习通白名单')

print('--- 7. 两边都不可用：返回空，且不抛 ---')
yktqr._decode_cv2 = lambda buf, scale=1.0: []
yktqr._decode_android = lambda buf: []
try:
    got, crashed = yktqr.decode_bytes(b'not-an-image'), False
except Exception:                                      # noqa: BLE001
    got, crashed = None, True
check(not crashed and got == [], '两条路都空时返回空列表')

print('--- 8. Java 侧自己抛异常：decode_bytes 不能跟着炸 ---')
def _boom(buf):
    raise RuntimeError('Java 侧炸了')

yktqr._decode_cv2 = lambda buf, scale=1.0: []
yktqr._decode_android = _boom
try:
    got, crashed = yktqr.decode_bytes(b'xxx'), False
except Exception:                                      # noqa: BLE001
    got, crashed = None, True
check(not crashed and got == [], 'Java 抛出的异常被吞掉')

yktqr._decode_cv2 = _orig_cv2
yktqr._decode_android = _orig_android

print('--- 9. 桌面上探测 Java 解码器：不误报、不 import java ---')
if yktqr._looks_android():
    print('  [跳过] 本机是安卓，这条桌面断言不适用')
else:
    sys.modules.pop('java', None)
    try:
        probe = yktqr._java_decoder()
        crashed = False
    except Exception:                                  # noqa: BLE001
        probe, crashed = 'boom', True
    check(not crashed and probe is None, '桌面上拿不到 Java 解码器（不误报）')
    check('java' not in sys.modules, '探测过程没有 import java')

print()
if fails:
    print(len(fails), '条不通过')
    sys.exit(1)
print('二维码解析自检全部通过')
