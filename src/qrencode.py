"""纯标准库 ISO/IEC 18004 二维码编码器（Byte 模式，容错 L，Version 1~10）。

零第三方依赖，Windows 桌面包与 Android Chaquopy 通用；
使用标准库 zlib + struct 直接输出高对比度 PNG 字节或 data URI，
供安大智慧安大 CAS 扫码等场景生成可被微信/钉钉稳定识别的二维码。
"""
from __future__ import annotations

import base64
import struct
import zlib

# Version 1..10 (ECC Level L):
# (total_codewords, ec_per_block, group1_blocks, group1_data_cw, group2_blocks, group2_data_cw)
_VER_SPEC: dict[int, tuple[int, int, int, int, int, int]] = {
    1:  (26,   7, 1, 19, 0,  0),
    2:  (44,  10, 1, 34, 0,  0),
    3:  (70,  15, 1, 55, 0,  0),
    4:  (100, 20, 1, 80, 0,  0),
    5:  (134, 26, 1, 108, 0, 0),
    6:  (172, 18, 2, 68, 0,  0),
    7:  (196, 20, 2, 78, 0,  0),
    8:  (242, 24, 2, 97, 0,  0),
    9:  (292, 30, 2, 116, 0, 0),
    10: (346, 18, 2, 68, 2, 69),
}

# 对齐图形中心坐标（ISO/IEC 18004 Annex E）
_ALIGN_POS: dict[int, tuple[int, ...]] = {
    1:  (),
    2:  (6, 18),
    3:  (6, 22),
    4:  (6, 26),
    5:  (6, 30),
    6:  (6, 34),
    7:  (6, 22, 38),
    8:  (6, 24, 42),
    9:  (6, 26, 46),
    10: (6, 28, 50),
}

# 15-bit 格式信息表（ECC L = 01，mask 0..7，已与 0x5412 异或）
_FORMAT_L: tuple[int, ...] = (
    0x77C4, 0x72F3, 0x7DAA, 0x789D, 0x662F, 0x6318, 0x6C41, 0x6976,
)

# 18-bit 版本信息（Version 7..10）
_VERSION_BITS: dict[int, int] = {
    7:  0x07C94,
    8:  0x085BC,
    9:  0x09A99,
    10: 0x0A4D3,
}

# GF(256) 指数/对数查表（本原多项式 x^8 + x^4 + x^3 + x^2 + 1 = 0x11D）
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        g = _GF_EXP[i]
        for j, coef in enumerate(poly):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, g)
        poly = nxt
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = [0] * ec_len
    for b in data:
        factor = b ^ rem[0]
        rem = rem[1:] + [0]
        if factor:
            for i in range(ec_len):
                rem[i] ^= _gf_mul(gen[i + 1], factor)
    return rem


def _pick_version(byte_len: int) -> int:
    for ver in range(1, 11):
        _tot, _ec, b1, d1, b2, d2 = _VER_SPEC[ver]
        data_cw = b1 * d1 + b2 * d2
        cc_bits = 8 if ver <= 9 else 16
        cap_bytes = (data_cw * 8 - 4 - cc_bits) // 8
        if byte_len <= cap_bytes:
            return ver
    raise ValueError(f'QR payload too long ({byte_len} bytes, max 271)')


def _encode_codewords(payload: bytes, ver: int) -> list[int]:
    _tot, ec_len, b1, d1, b2, d2 = _VER_SPEC[ver]
    total_data_cw = b1 * d1 + b2 * d2
    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        push(b, 8)

    cap_bits = total_data_cw * 8
    term = min(4, cap_bits - len(bits))
    if term > 0:
        bits.extend([0] * term)
    while len(bits) % 8:
        bits.append(0)

    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i:i + 8]:
            val = (val << 1) | b
        data_cw.append(val)

    pad_bytes = (0xEC, 0x11)
    p_idx = 0
    while len(data_cw) < total_data_cw:
        data_cw.append(pad_bytes[p_idx & 1])
        p_idx += 1

    # 分块并生成纠错码，再按规范交织
    data_blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for count, size in ((b1, d1), (b2, d2)):
        for _ in range(count):
            blk = data_cw[pos:pos + size]
            pos += size
            data_blocks.append(blk)
            ec_blocks.append(_rs_remainder(blk, ec_len))

    out: list[int] = []
    max_d = max(len(b) for b in data_blocks)
    for i in range(max_d):
        for blk in data_blocks:
            if i < len(blk):
                out.append(blk[i])
    for i in range(ec_len):
        for ec in ec_blocks:
            out.append(ec[i])
    return out


def _build_base_matrix(ver: int) -> tuple[list[list[int]], list[list[bool]]]:
    n = 17 + 4 * ver
    grid = [[0] * n for _ in range(n)]
    func = [[False] * n for _ in range(n)]

    def set_func(r: int, c: int, dark: int) -> None:
        if 0 <= r < n and 0 <= c < n:
            grid[r][c] = dark
            func[r][c] = True

    def place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if not (0 <= r < n and 0 <= c < n):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    set_func(r, c, 0)
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    set_func(r, c, 1)
                else:
                    set_func(r, c, 0)

    place_finder(0, 0)
    place_finder(0, n - 7)
    place_finder(n - 7, 0)

    # 定位时序线
    for i in range(8, n - 8):
        bit = 1 if (i % 2 == 0) else 0
        if not func[6][i]:
            set_func(6, i, bit)
        if not func[i][6]:
            set_func(i, 6, bit)

    # 对齐图形（仅跳过与三个定位角重叠的 3 个角坐标，不能因时序线 func[6][c]/func[r][6] 跳过中间对齐块）
    apos = _ALIGN_POS[ver]
    if apos:
        skip_corners = {(apos[0], apos[0]), (apos[0], apos[-1]), (apos[-1], apos[0])}
        for r in apos:
            for c in apos:
                if (r, c) in skip_corners:
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        d = max(abs(dr), abs(dc))
                        set_func(r + dr, c + dc, 1 if d != 1 else 0)

    # 固定暗模块
    set_func(4 * ver + 9, 8, 1)

    # 预留格式信息区
    for i in range(9):
        if i != 6:
            func[8][i] = True
            func[i][8] = True
    for i in range(8):
        func[8][n - 1 - i] = True
        func[n - 1 - i][8] = True

    # 预留并写入版本信息区（Version >= 7）
    if ver >= 7:
        vbits = _VERSION_BITS[ver]
        for i in range(18):
            bit = (vbits >> i) & 1
            r = i // 3
            c = n - 11 + (i % 3)
            set_func(r, c, bit)
            set_func(c, r, bit)

    return grid, func


def _place_data(grid: list[list[int]], func: list[list[bool]], codewords: list[int]) -> None:
    n = len(grid)
    bit_idx = 0
    total_bits = len(codewords) * 8
    col = n - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if upward else range(n)
        for row in rows:
            for dc in (0, -1):
                c = col + dc
                if func[row][c]:
                    continue
                if bit_idx < total_bits:
                    b = (codewords[bit_idx >> 3] >> (7 - (bit_idx & 7))) & 1
                    bit_idx += 1
                else:
                    b = 0
                grid[row][c] = b
        upward = not upward
        col -= 2


def _mask_bit(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2 + (r * c) % 3) % 2) == 0
    return (((r + c) % 2 + (r * c) % 3) % 2) == 0


def _apply_format(grid: list[list[int]], mask: int) -> None:
    n = len(grid)
    bits = _FORMAT_L[mask]
    # 左上（跳过时序线 6）
    coords_a = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    # 右上 + 左下
    coords_b = [
        (n - 1, 8), (n - 2, 8), (n - 3, 8), (n - 4, 8),
        (n - 5, 8), (n - 6, 8), (n - 7, 8),
        (8, n - 8), (8, n - 7), (8, n - 6), (8, n - 5),
        (8, n - 4), (8, n - 3), (8, n - 2), (8, n - 1),
    ]
    for i in range(15):
        bit = (bits >> (14 - i)) & 1
        ra, ca = coords_a[i]
        rb, cb = coords_b[i]
        grid[ra][ca] = bit
        grid[rb][cb] = bit


def _penalty(grid: list[list[int]]) -> int:
    n = len(grid)
    score = 0
    # 1. 同色连续 5+ 模块
    for line_is_row in (True, False):
        for i in range(n):
            run_val = -1
            run_len = 0
            for j in range(n):
                v = grid[i][j] if line_is_row else grid[j][i]
                if v == run_val:
                    run_len += 1
                    if run_len == 5:
                        score += 3
                    elif run_len > 5:
                        score += 1
                else:
                    run_val = v
                    run_len = 1
    # 2. 2x2 同色块
    for r in range(n - 1):
        row0 = grid[r]
        row1 = grid[r + 1]
        for c in range(n - 1):
            v = row0[c]
            if v == row0[c + 1] == row1[c] == row1[c + 1]:
                score += 3
    # 3. 暗块比例偏离 50%
    dark = sum(sum(r) for r in grid)
    diff = abs(dark * 20 - n * n * 10) // (n * n)
    score += diff * 10
    return score


def encode_matrix(text: str) -> list[list[int]]:
    """把 UTF-8 字符串编码为 0/1 二维矩阵（1=黑，0=白）。"""
    payload = text.encode('utf-8')
    ver = _pick_version(len(payload))
    cw = _encode_codewords(payload, ver)
    base, func = _build_base_matrix(ver)
    _place_data(base, func, cw)

    best_grid: list[list[int]] | None = None
    best_score = 1 << 30
    n = len(base)
    for mask in range(8):
        cand = [row[:] for row in base]
        for r in range(n):
            for c in range(n):
                if not func[r][c] and _mask_bit(mask, r, c):
                    cand[r][c] ^= 1
        _apply_format(cand, mask)
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_grid = cand
    assert best_grid is not None
    return best_grid


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', crc)


def encode_png(text: str, scale: int = 6, border: int = 4) -> bytes:
    """编码为灰度 PNG 字节流（零第三方依赖，高对比度黑白二维码）。"""
    mat = encode_matrix(text)
    m = len(mat)
    size = (m + border * 2) * scale
    white_row = b'\x00' + (b'\xff' * size)
    raw = bytearray()
    for _ in range(border * scale):
        raw.extend(white_row)
    pad = b'\xff' * (border * scale)
    for row in mat:
        line = bytearray(b'\x00')
        line.extend(pad)
        for v in row:
            line.extend((b'\x00' if v else b'\xff') * scale)
        line.extend(pad)
        for _ in range(scale):
            raw.extend(line)
    for _ in range(border * scale):
        raw.extend(white_row)

    ihdr = struct.pack('>IIBBBBB', size, size, 8, 0, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return (
        b'\x89PNG\r\n\x1a\n'
        + _png_chunk(b'IHDR', ihdr)
        + _png_chunk(b'IDAT', idat)
        + _png_chunk(b'IEND', b'')
    )


def encode_data_uri(text: str, scale: int = 6, border: int = 4) -> str:
    """直接返回可供 <img src="..."> 展示的 data:image/png;base64,... 字符串。"""
    b64 = base64.b64encode(encode_png(text, scale=scale, border=border)).decode('ascii')
    return 'data:image/png;base64,' + b64
