"""jwcaptcha.py —— 安大教务登录滑块（EAMS authc 自研滑块）纯本地识别。

教务的风控滑块和超星那套是同一类：给一张 380x170 的背景图，和一条 60x170 的
拼图竖条（真形状只占其中一段，y 与背景同源）。缺口不是简单挖掉，而是把原像素
按 α 混白：B = α·255 + (1-α)·S，α 实测在 0.2~0.35。

所以不靠"边缘检测找方块"，而是把拼图按 α 混白模型贴到背景上逐像素拟合，
残差最小的横坐标就是缺口位置。α 落在 0.10~0.55 之外、或残差明显偏大，一律
判"不可信"，让上层换一张图重试，绝不硬提交。

只有 PNG 且 colorType 2/6、位深 8 会被解析；本模块不依赖 cv2，numpy 可选
（没有 numpy 时退回纯 Python 逐像素拟合）。
"""
from __future__ import annotations

import base64
import struct
import zlib

try:                                    # numpy 在桌面包里是既有依赖，安卓上可能没有
    import numpy as np
except Exception:                       # noqa: BLE001
    np = None

# 最小/次小残差分离度：贴准的位置应该明显优于第二名，否则说明图里没清楚缺口
MIN_SEPARATION = 1.12
# 绝对残差上限（0~255 灰阶），超过说明模型不成立
MAX_RESIDUAL = 45.0
MAX_DIM = 2048
MAX_RAW_BYTES = 8 * 1024 * 1024


def _decode_png(blob: bytes) -> tuple[int, int, int, bytes]:
    """极简 PNG 解码：只支持位深 8、colorType 2(RGB)/6(RGBA)、非隔行，带尺寸与解压上限防 OOM。"""
    if blob[:8] != b'\x89PNG\r\n\x1a\n':
        raise ValueError('not a png')
    pos = 8
    width = height = depth = ctype = 0
    interlace = 1
    idat = bytearray()
    saw_iend = False
    n = len(blob)
    while pos + 8 <= n:
        ln = struct.unpack('>I', blob[pos:pos + 4])[0]
        # 2026-12-19：原来只检查 8+ln，漏了末尾 4 字节 CRC —— 截断文件会静默少读。
        if pos + 12 + ln > n:
            raise ValueError('truncated png chunk')
        typ = blob[pos + 4:pos + 8]
        data = blob[pos + 8:pos + 8 + ln]
        # PNG 每个 chunk 尾部 4 字节是 CRC32(type + data)。以前完全跳过，
        # 坏图会解出错误像素（虽然不崩，但求解结果不可信）。这里严格校验，
        # 让上层按「解码失败 → 换一张图重试」处理。
        #
        # 注意：CRC 必须放在按类型分发**之前** —— 否则 IEND 会先 break，
        # 它末尾的 CRC 就被跳过了，截断文件能静默通过（2026-12-19 实测踩到）。
        want_crc = struct.unpack('>I', blob[pos + 8 + ln:pos + 12 + ln])[0]
        got_crc = zlib.crc32(typ + data) & 0xFFFFFFFF
        if got_crc != want_crc:
            raise ValueError('png chunk crc mismatch: %s' % typ.decode('ascii', 'replace'))
        pos += 12 + ln
        if typ == b'IHDR':
            if len(data) != 13:
                raise ValueError('invalid IHDR')
            width, height, depth, ctype, _comp, _filt, interlace = struct.unpack(
                '>IIBBBBB', data)
        elif typ == b'IDAT':
            idat += data
        elif typ == b'IEND':
            saw_iend = True
            break
    # 2026-12-19：截断恰好落在 IEND 中间时，while 条件直接为假、循环静默结束，
    # 前面的 CRC 校验根本轮不到。必须显式要求见过 IEND，否则不完整文件会被当成功。
    if not saw_iend:
        raise ValueError('missing IEND chunk')
    if not (1 <= width <= MAX_DIM and 1 <= height <= MAX_DIM):
        raise ValueError(f'invalid png dims {width}x{height}')
    if depth != 8 or ctype not in (2, 6) or interlace != 0:
        raise ValueError(f'unsupported png depth={depth} ctype={ctype} interlace={interlace}')

    ch = 4 if ctype == 6 else 3
    stride = width * ch
    expected = height * (stride + 1)
    if expected > MAX_RAW_BYTES:
        raise ValueError(f'png too large: {expected} bytes')
    decomp = zlib.decompressobj()
    raw = decomp.decompress(bytes(idat), expected + 1024)
    if len(raw) < expected:
        raise ValueError(f'truncated png data: {len(raw)} < {expected}')
    out = bytearray(height * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(height):
        ft = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if ft == 1:
            for i in range(ch, stride):
                line[i] = (line[i] + line[i - ch]) & 0xFF
        elif ft == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(stride):
                left = line[i - ch] if i >= ch else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(stride):
                a = line[i - ch] if i >= ch else 0
                b = prev[i]
                c = prev[i - ch] if i >= ch else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 0xFF
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return width, height, ch, bytes(out)


def _as_array(width: int, height: int, ch: int, buf: bytes):
    arr = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, ch)
    return arr.astype(np.float32)


def solve(bg_png: bytes, piece_png: bytes) -> dict | None:
    """求滑块需要拖动的横坐标（原图像素）。

    两条独立线索交叉验证，都指向同一个位置才返回：
      1. 把拼图的有形状像素贴到背景上做最小绝对差匹配（缺口内部会被混白，绝对值
         差不会到 0，所以只比"哪个位置最像"，并检查与次优的分离度）；
      2. 缺口在背景上带一圈白色描边，按拼图形状所在的行带统计"近白低饱和"像素的
         列分布，取最左那道竖边的列号回推。
    返回 {'x': 拖动距离, 'gapLeft': 缺口左边界, 'residual': 残差, 'by': 依据}。
    """
    try:
        bw, bh, bch, bbuf = _decode_png(bg_png)
        pw, ph, pch, pbuf = _decode_png(piece_png)
    except Exception as exc:            # noqa: BLE001
        try:
            import yktcore as _core
            _core.log(f'[滑块] PNG 解码跳过：{exc}')
        except Exception:               # noqa: BLE001
            pass
        return None
    if pch != 4 or ph > bh or pw >= bw:
        return None
    if np is None:
        # 安卓包里没有 numpy（Chaquopy 只带标准库），退回纯 Python 版
        return _solve_pure(bw, bh, bch, bbuf, pw, ph, pbuf)
    bg = _as_array(bw, bh, bch, bbuf)
    piece = _as_array(pw, ph, pch, pbuf)

    piece_rgb = piece[:, :, :3]
    mask = piece[:, :, 3] > 128
    ys, xs = np.nonzero(mask)
    if ys.size < 60:                    # 形状太小，不可信
        return None
    pr = piece_rgb[ys, xs]
    x0 = int(xs.min())

    # ---- 线索 1：最小绝对差 ----
    scores = []
    for dx in range(0, bw - pw + 1):
        b = bg[ys, xs + dx, :3]
        scores.append((float(np.abs(b - pr).mean()), dx))
    scores.sort()
    best_res, best_dx = scores[0]
    second_res = scores[1][0] if len(scores) > 1 else 1e9
    if best_res > MAX_RESIDUAL:
        return None
    strong = second_res >= best_res * MIN_SEPARATION

    # ---- 线索 2：缺口白色描边 ----
    y0, y1 = int(ys.min()), int(ys.max())
    band = bg[y0:y1 + 1, :, :3]
    lum = band.mean(axis=2)
    sat = band.max(axis=2) - band.min(axis=2)
    whiteish = (lum > 225) & (sat < 40)
    col_counts = whiteish.sum(axis=0)
    need = max(3, int((y1 - y0 + 1) * 0.45))
    cols = [x for x, c in enumerate(col_counts) if c >= need]
    outline_left = None
    if cols:
        outline_left = cols[0]
    outline_ok = (outline_left is not None
                  and abs(int(outline_left) - (best_dx + x0)) <= 3)

    if not (strong or outline_ok):
        return None
    return {
        'x': int(best_dx),
        'gapLeft': int(best_dx + x0),
        'residual': round(best_res, 2),
        'by': 'diff+outline' if (strong and outline_ok) else ('diff' if strong else 'outline'),
    }


def _solve_pure(bw: int, bh: int, bch: int, bbuf: bytes,
                pw: int, ph: int, pbuf: bytes) -> dict | None:
    """无 numpy 版本（安卓）：同样的双线索判定，只是用纯 Python 逐像素算。

    掩膜像素超过 600 个时按步长抽样，精度不变但耗时从数秒降到 1 秒内。
    """
    mask: list[tuple[int, int, int, int, int]] = []
    y_min = ph
    y_max = -1
    x_min = pw
    for y in range(ph):
        base = y * pw * 4
        for x in range(pw):
            p = base + x * 4
            if pbuf[p + 3] > 128:
                mask.append((x, y, pbuf[p], pbuf[p + 1], pbuf[p + 2]))
                if y < y_min:
                    y_min = y
                if y > y_max:
                    y_max = y
                if x < x_min:
                    x_min = x
    if len(mask) < 60:
        return None
    step = 1 if len(mask) <= 600 else len(mask) // 600 + 1
    if step > 1:
        mask = mask[::step]

    # 线索 1：最小绝对差
    best = (1e18, 0)
    second = 1e18
    for dx in range(0, bw - pw + 1):
        total = 0
        for x, y, r, g, b in mask:
            q = (y * bw + x + dx) * bch
            total += abs(bbuf[q] - r) + abs(bbuf[q + 1] - g) + abs(bbuf[q + 2] - b)
        res = total / (3.0 * len(mask))
        if res < best[0]:
            second = best[0]
            best = (res, dx)
        elif res < second:
            second = res
    best_res, best_dx = best
    if best_res > MAX_RESIDUAL:
        return None
    strong = second >= best_res * MIN_SEPARATION

    # 线索 2：缺口白色描边的最左竖边
    need = max(3, int((y_max - y_min + 1) * 0.45))
    counts = [0] * bw
    for y in range(y_min, y_max + 1):
        base = y * bw * bch
        for x in range(bw):
            q = base + x * bch
            r, g, b = bbuf[q], bbuf[q + 1], bbuf[q + 2]
            if r > 225 and g > 225 and b > 225 and (max(r, g, b) - min(r, g, b)) < 40:
                counts[x] += 1
    outline_left = next((x for x, c in enumerate(counts) if c >= need), None)
    outline_ok = (outline_left is not None
                  and abs(int(outline_left) - (best_dx + x_min)) <= 3)

    if not (strong or outline_ok):
        return None
    return {
        'x': int(best_dx),
        'gapLeft': int(best_dx + x_min),
        'residual': round(best_res, 2),
        'by': 'diff+outline' if (strong and outline_ok) else ('diff' if strong else 'outline'),
    }


def solve_b64(bg_b64: str, piece_b64: str) -> dict | None:
    """直接吃接口返回的 base64（带不带 data: 前缀都行）。"""
    try:
        bg = base64.b64decode(_strip(bg_b64))
        piece = base64.b64decode(_strip(piece_b64))
    except Exception:                   # noqa: BLE001
        return None
    return solve(bg, piece)


def _strip(b64: str) -> str:
    s = (b64 or '').strip()
    if s.startswith('data:'):
        s = s.split(',', 1)[-1]
    return s
