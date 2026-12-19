# -*- coding: utf-8 -*-
"""tests/test_jwcaptcha.py —— 安大教务滑块识别离线自检（PNG 解码 + numpy/纯 Python 双路径）。"""
import base64
import struct
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))

import jwcaptcha  # noqa: E402

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


def _chunk(typ, data):
    return (struct.pack('>I', len(data)) + typ + data
            + struct.pack('>I', zlib.crc32(typ + data) & 0xFFFFFFFF))


def _png(w, h, ch, rows):
    raw = b''.join(b'\x00' + bytes(r) for r in rows)
    ihdr = struct.pack('>IIBBBBB', w, h, 8, 6 if ch == 4 else 2, 0, 0, 0)
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', ihdr)
            + _chunk(b'IDAT', zlib.compress(raw)) + _chunk(b'IEND', b''))


def _bg_pixel(x, y):
    return ((x * 3 + y * 5) % 200, (x * 7 + y * 2) % 200, (x + y * 11) % 200)


def _make_case():
    """80x30 背景 + 20x30 拼图（透明掩膜 x=5..14, y=2..27），缺口真实左边界在 x=40（拖动距离 35）。"""
    bw, bh, pw, ph = 80, 30, 20, 30
    bg_rows = []
    for y in range(bh):
        row = []
        for x in range(bw):
            row.extend(_bg_pixel(x, y))
        bg_rows.append(row)
    piece_rows = []
    for y in range(ph):
        row = []
        for x in range(pw):
            if 5 <= x <= 14 and 2 <= y <= 27:
                r, g, b = _bg_pixel(40 + (x - 5), y)
                row.extend((r, g, b, 255))
            else:
                row.extend((0, 0, 0, 0))
        piece_rows.append(row)
    return _png(bw, bh, 3, bg_rows), _png(pw, ph, 4, piece_rows)


print('--- 1. PNG 解码边界 ---')
try:
    jwcaptcha._decode_png(b'not a png')
    check(False, '非法 PNG 应抛 ValueError')
except ValueError:
    check(True, '非法 PNG 抛 ValueError')
bg, piece = _make_case()
w, h, ch, buf = jwcaptcha._decode_png(bg)
check(w == 80 and h == 30 and ch == 3 and len(buf) == 80 * 30 * 3, 'RGB PNG 解码尺寸/通道正确')
w2, h2, ch2, buf2 = jwcaptcha._decode_png(piece)
check(w2 == 20 and h2 == 30 and ch2 == 4 and len(buf2) == 20 * 30 * 4, 'RGBA PNG 解码尺寸/通道正确')

print('--- 2. 缺口定位（numpy 路径，如可用） ---')
if jwcaptcha.np is not None:
    sol = jwcaptcha.solve(bg, piece)
    check(bool(sol) and sol.get('x') == 35 and sol.get('gapLeft') == 40,
          f'numpy 路径应定位到拖动距离 35（{sol}）')
else:
    print('  [跳过] 当前环境没有 numpy')

print('--- 3. 缺口定位（纯 Python 路径，模拟安卓） ---')
orig_np = jwcaptcha.np
try:
    jwcaptcha.np = None
    sol_pure = jwcaptcha.solve(bg, piece)
    check(bool(sol_pure) and sol_pure.get('x') == 35 and sol_pure.get('gapLeft') == 40,
          f'纯 Python 路径应定位到拖动距离 35（{sol_pure}）')
finally:
    jwcaptcha.np = orig_np

print('--- 4. solve_b64 与 data URI ---')
b64_bg = 'data:image/png;base64,' + base64.b64encode(bg).decode('ascii')
b64_piece = base64.b64encode(piece).decode('ascii')
sol_b64 = jwcaptcha.solve_b64(b64_bg, b64_piece)
check(bool(sol_b64) and sol_b64.get('x') == 35, f'solve_b64 支持 data URI 前缀（{sol_b64}）')
check(jwcaptcha.solve_b64('', '') is None, '空输入返回 None')
check(jwcaptcha.solve_b64('AAAA', 'AAAA') is None, '非 PNG base64 返回 None')

print('--- 5. 形状过小/尺寸异常拒绝 ---')
tiny_bg = _png(40, 20, 3, [[(x + y) % 200 for x in range(40) for _ in range(3)] for y in range(20)])
tiny_piece = _png(10, 20, 4, [[0] * 40 for _ in range(20)])
check(jwcaptcha.solve(tiny_bg, tiny_piece) is None, '掩膜像素不足 60 时应判不可信')
check(jwcaptcha.solve(piece, bg) is None, '拼图比背景宽时应拒绝')

print('--- 6. PNG 坏 CRC / 截断必须拒绝 ---')


def _raises(fn):
    try:
        fn()
        return False
    except ValueError:
        return True


_good = _png(8, 8, 3, [[255, 0, 0] * 8 for _ in range(8)])
check(jwcaptcha._decode_png(_good)[:2] == (8, 8), '正常 PNG 能解码')

_bad = bytearray(_good)
_bad[_bad.find(b'IDAT') + 10] ^= 0xFF
check(_raises(lambda: jwcaptcha._decode_png(bytes(_bad))), 'IDAT 内容被改后 CRC 不匹配应拒绝')
check(_raises(lambda: jwcaptcha._decode_png(_good[:-6])), '截断 IEND 的 CRC 应拒绝')
check(_raises(lambda: jwcaptcha._decode_png(_good[:-20])), '大幅截断应拒绝')


print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for m in fails:
        print('  -', m)
    sys.exit(1)
print('安大滑块识别离线自检全部通过')
