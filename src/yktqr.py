"""yktqr.py —— 从画面里读雨课堂动态码。

为什么需要它：动态二维码考勤（50070）要的是"把码交给服务器"，不是"装成
App 客户端"。工小湖能签，是因为它用相机扫了码；而我们在电脑上本来就拉着
老师的课件/PGM 画面 —— 老师把码打在大屏上，画面里就有。截一帧、解出来、
交给 /api/v3/app/scan，效果和手机相机完全等价。

实测要点（2026-11-23）：
  * 50070 与 UA / x-client 无关：只有 x-client: app 会触发另一套鉴权，而那套
    鉴权过不了码校验。所以别再往"伪装 App 头"上使力。
  * 二维码里就是一个 URL，服务器（/api/v3/app/scan）负责解析出 lessonId。

解码有三条路，谁在用谁（按序回退）：
  * zxing-cpp：纯原生 wheel（约 2MB），配合 Pillow 解 JPEG/PNG。桌面瘦身
    （WebView2 壳去掉 126M 的 cv2）的主力解码器，识别率不低于 cv2。
  * OpenCV（cv2 >= 4.5 自带 QRCodeDetector）：旧桌面包的解码路，保留兜底。
  * 安卓：APK 里既没有 cv2 也没有 numpy（Chaquopy 只装标准库），所以走
    app 自带的 Java 解码器 android/app/src/main/java/.../QrDecode.java
    （ZXing core）。Python 与 Java 同进程，jclass(...).decode(buf) 即可。
    三条都失败才返回空，由上层给"没有解码器"的提示。
"""
from __future__ import annotations

import io
import os
import sys
from typing import Iterable

# yktqr 顶层不 import yktcore（避免模块循环与安卓端多余依赖）。
# 日志在函数内惰性 import，拿不到就退回 print——绝不让日志把识别流程打断。
def _log(msg: str) -> None:
    try:
        import yktcore
        yktcore.log(msg)
    except Exception:                                # noqa: BLE001
        print(msg)

# 只认雨课堂自己的域，避免把画面里无关的二维码（公众号、支付码）当成动态码
YKT_HOSTS = ('yuketang.cn', 'yuketang.com', 'changjiang.yuketang')

# 学习通的签到码也长在老师屏幕/课件里，形态是
#   https://mobilelearn.chaoxing.com/widget/sign/e?id=<activeId>&c=<code>&enc=<enc>
# 解码器（OpenCV / ZXing）本来就能读任何二维码，之前只是被上面那张雨课堂白名单挡在外面。
CX_HOSTS = ('mobilelearn.chaoxing.com',)

# 安卓端 app 自带的 Java 解码器（android/app/src/main/java/com/hfutone/app/QrDecode.java）
_JAVA_QR_CLASS = 'com.hfutone.app.QrDecode'

_cv2_ok = None                 # 三态：None 没探测过，True/False 探过了
_zxing_ok = None               # 三态：None 没探测过，True/False 探过了
_java_cls = None               # 取到的 Java 解码器类；取不到就一直 None
_java_probed = False           # 只探测一次，别每个请求都 jclass


def _zxing_available() -> bool:
    """zxing-cpp + Pillow 是否可用（桌面瘦身的主力解码组合，约 12MB）。"""
    global _zxing_ok
    if _zxing_ok is None:
        try:
            import PIL.Image          # noqa: F401
            import zxingcpp           # noqa: F401
            _zxing_ok = True
        except Exception:
            _zxing_ok = False
    return _zxing_ok


def _decode_zxing(buf: bytes) -> list[str]:
    """zxing-cpp 解码：PIL 解 JPEG/PNG，zxingcpp 读二维码。

    未安装 zxingcpp/Pillow 时返回 []，由上层落回 cv2 / 安卓 Java——
    与 _cv2_available() 同一套优雅降级约定，绝不让取码打断签到。
    """
    if not buf or not _zxing_available():
        return []
    try:
        import PIL.Image
        import zxingcpp
        img = PIL.Image.open(io.BytesIO(buf))
        img.load()
        results = zxingcpp.read_barcodes(img)
        texts = [str(r.text) for r in results if getattr(r, 'text', '')]
        if not texts:
            import PIL.ImageOps
            padded = PIL.ImageOps.expand(img.convert('RGB'), border=24, fill='white')
            results2 = zxingcpp.read_barcodes(padded)
            texts = [str(r.text) for r in results2 if getattr(r, 'text', '')]
        return texts
    except Exception:                          # noqa: BLE001  兜底：绝不许往上抛
        return []


def _looks_android() -> bool:
    """当前是不是安卓（Chaquopy）进程。

    仓库里现成的判法是 diag.is_android()：`sys.platform == 'win32'` 认 Windows，
    而安卓上 Chaquopy 报的是 'linux'，光看 sys.platform 分不出来 —— 靠
    ANDROID_ROOT / ANDROID_DATA / sys.getandroidapilevel() 这几条系统注入的信号。
    这里不 import diag（它比这个模块重得多），只抄那几条廉价信号。

    Windows / macOS 上直接 False：探测必须在桌面上快且无副作用，
    连 `java` 这个模块都不去 import（那边的 Chaquopy 根本不存在）。
    """
    if sys.platform in ('win32', 'darwin', 'cygwin'):
        return False
    if sys.platform == 'android':
        return True
    if hasattr(sys, 'getandroidapilevel'):
        return True
    return bool(os.environ.get('ANDROID_ROOT') or os.environ.get('ANDROID_DATA')
                or os.environ.get('ANDROID_STORAGE'))


def _cv2_available() -> bool:
    """OpenCV + NumPy 是否可用（桌面版；安卓的 APK 里没有）。"""
    global _cv2_ok
    if _cv2_ok is None:
        try:
            import cv2                             # noqa: F401
            import numpy                           # noqa: F401
            _cv2_ok = True
        except Exception:                          # noqa: BLE001  还可能是坏 dll
            _cv2_ok = False
    return _cv2_ok


def _java_decoder():
    """安卓端取 app 自带的 Java 解码器类；拿不到返回 None。

    非安卓、Chaquopy 没把类打进包、类名被改，全都算拿不到，绝不抛。
    """
    global _java_cls, _java_probed
    if _java_probed:
        return _java_cls
    _java_probed = True
    if not _looks_android():
        return None
    try:
        from java import jclass
        _java_cls = jclass(_JAVA_QR_CLASS)
    except Exception:                              # noqa: BLE001
        _java_cls = None
    return _java_cls


def _java_texts(raw) -> list[str]:
    """Java String[] → list[str]，保序去重。"""
    if raw is None:
        return []
    try:
        items = list(raw)                          # Chaquopy 通常直接给成 list
    except Exception:                              # noqa: BLE001
        items = []
        try:
            n = len(raw)                           # 退一步：按 Java 数组下标取
            items = [raw[i] for i in range(n)]
        except Exception:                          # noqa: BLE001
            return []
    out: list[str] = []
    for item in items:
        try:
            text = '' if item is None else str(item).strip()
        except Exception:                          # noqa: BLE001
            continue
        if text and text not in out:
            out.append(text)
    return out


def _decode_android(buf: bytes) -> list[str]:
    """安卓端：把图片字节交给 app 自带的 Java（ZXing）解码器。

    没 java、类不存在、Java 侧抛异常、返回 null —— 一律 []，
    绝不让异常漏给上层（这条路在签到流程正中间）。
    """
    try:
        cls = _java_decoder()
        if cls is None:
            return []
        return _java_texts(cls.decode(buf))
    except Exception:                              # noqa: BLE001
        return []


def decoder_available() -> bool:
    """本机是否具备二维码图片解码能力：zxing-cpp、桌面 OpenCV，或安卓 Java/ZXing。"""
    return _zxing_available() or _cv2_available() or _java_decoder() is not None


def _decode(img) -> list[str]:
    import cv2
    try:
        det = cv2.QRCodeDetector()
        ok, texts, _pts, _ = det.detectAndDecodeMulti(img)
        if ok:
            res = [t for t in texts if t]
            if res:
                return res
    except Exception:                      # noqa: BLE001  OpenCV 版本差异
        pass
    try:
        det = cv2.QRCodeDetector()
        t, _pts, _ = det.detectAndDecode(img)
        return [t] if t else []
    except Exception:                      # noqa: BLE001
        return []


def _decode_cv2(buf: bytes, scale: float = 1.0) -> list[str]:
    """桌面这条路：OpenCV。没有 cv2 / 解不出 / cv2 自己炸了，都返回 []。"""
    try:
        import cv2
        import numpy as np
    except Exception:                              # noqa: BLE001
        return []
    try:
        arr = np.frombuffer(buf, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return []
        if scale and scale != 1.0:
            img = cv2.resize(img, None, fx=scale, fy=scale,
                             interpolation=cv2.INTER_CUBIC)

        # 截图经常紧贴二维码边缘裁剪，缺少白色静区（quiet zone）会导致 OpenCV 解不出；
        # 先补一圈白边，再按原图/多尺度/灰度二值化逐层尝试。
        h, w = img.shape[:2]
        pad = max(16, min(48, min(h, w) // 10))
        padded = cv2.copyMakeBorder(img, pad, pad, pad, pad,
                                    cv2.BORDER_CONSTANT, value=(255, 255, 255))

        candidates = [padded, img]
        max_dim = max(h, w)
        if max_dim > 1200:
            f = 900.0 / max_dim
            candidates.append(cv2.resize(padded, None, fx=f, fy=f,
                                         interpolation=cv2.INTER_AREA))
        elif max_dim < 500:
            candidates.append(cv2.resize(padded, None, fx=1.8, fy=1.8,
                                         interpolation=cv2.INTER_CUBIC))

        for cand in candidates:
            found = _decode(cand)
            if found:
                return found

        # 再来一轮：灰度 + Otsu / 自适应阈值，屏幕反光/低对比度/暗色主题截图更容易出码
        try:
            gray = cv2.cvtColor(padded, cv2.COLOR_BGR2GRAY)
            _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            found = _decode(otsu)
            if found:
                return found
            for block in (31, 51):
                th = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                           cv2.THRESH_BINARY, block, 7)
                found = _decode(th)
                if found:
                    return found
        except Exception:                  # noqa: BLE001
            pass
    except Exception:                      # noqa: BLE001  cv2 自己炸了也不能往上传
        return []
    return []


def decode_bytes(buf: bytes, scale: float = 1.0) -> list[str]:
    """从一张 JPEG/PNG 字节流里解出所有二维码文本。

    三级回退：zxing-cpp（瘦身高优先）→ OpenCV（识别率兜底）→ 安卓端
    Java/ZXing。三条都不行返回空，由上层给"没有解码器"的提示 —— 绝不能让
    取码这一步把签到流程整个打断。
    """
    if not buf:
        return []
    found = _decode_zxing(buf)
    if found:
        return found
    found = _decode_cv2(buf, scale)
    if found:
        return found
    try:
        return _decode_android(buf)            # 非安卓上直接 []，不做任何 import
    except Exception:                          # noqa: BLE001  兜底：绝不许往上抛
        return []


def _pick(codes: Iterable[str], hosts: tuple) -> list[str]:
    """按域名白名单筛码，去重保序。"""
    out: list[str] = []
    for c in codes or ():
        c = str(c or '').strip()
        if not c:
            continue
        low = c.lower()
        if any(h in low for h in hosts) and c not in out:
            out.append(c)
    return out


def pick_ykt(codes: Iterable[str]) -> list[str]:
    """筛出雨课堂域名的码，并去重保序。"""
    return _pick(codes, YKT_HOSTS)


def pick_cx(codes: Iterable[str]) -> list[str]:
    """筛出学习通签到码，并去重保序。"""
    return _pick(codes, CX_HOSTS)


def release_android_h264_session() -> None:
    """盯流会话结束时立即释放安卓端热复用的 MediaCodec 实例，确保后台 0 常驻硬件占用。"""
    try:
        cls = _java_decoder()
        if cls is not None and hasattr(cls, 'releaseH264Session'):
            cls.releaseH264Session()
    except Exception:                                  # noqa: BLE001
        pass


def decode_h264_keyframe(sps: bytes, pps: bytes, idr: bytes,
                         width: int = 0, height: int = 0,
                         hosts: tuple = CX_HOSTS, label: str = '学习通') -> dict:
    """安卓端专用：调用系统原生 MediaCodec 硬件解 H.264 IDR 关键帧 + Java ZXing 识码。

    Java 返回 null 时置 codecError=True，上层立即无缝回退 HLS .ts 通路。
    """
    if not sps or not pps or not idr:
        return {'ok': False, 'urls': [], 'all': [], 'codecError': True,
                'note': '关键帧数据不完整'}
    cls = _java_decoder()
    if cls is None or not hasattr(cls, 'decodeH264Keyframe'):
        return {'ok': False, 'urls': [], 'all': [], 'codecError': True,
                'note': '当前环境不支持硬件关键帧解码'}
    try:
        raw_java = cls.decodeH264Keyframe(sps, pps, idr, int(width or 0), int(height or 0))
    except Exception:                                  # noqa: BLE001
        raw_java = None
    if raw_java is None:
        return {'ok': False, 'urls': [], 'all': [], 'codecError': True,
                'note': '硬件关键帧解码未出帧'}
    raw = _java_texts(raw_java)
    urls = _pick(raw, hosts)
    if urls:
        return {'ok': True, 'urls': urls, 'all': raw, 'note': ''}
    if raw:
        return {'ok': False, 'urls': [], 'all': raw,
                'note': f'画面里有二维码，但不是{label}的码'}
    return {'ok': False, 'urls': [], 'all': [],
            'note': '这一帧里没识别到二维码'}


def decode_video_file(file_path: str, hosts: tuple = CX_HOSTS,
                      label: str = '学习通') -> dict:
    """安卓端专用：直接调用系统 MediaMetadataRetriever + Java ZXing 从本地 .ts 分片解二维码。"""
    if not file_path:
        return {'ok': False, 'urls': [], 'all': [], 'note': '分片路径为空'}
    raw: list[str] = []
    try:
        cls = _java_decoder()
        if cls is not None:
            raw = _java_texts(cls.decodeVideoFile(str(file_path)))
    except Exception:                                  # noqa: BLE001
        raw = []
    urls = _pick(raw, hosts)
    if urls:
        return {'ok': True, 'urls': urls, 'all': raw, 'note': ''}
    if raw:
        return {'ok': False, 'urls': [], 'all': raw,
                'note': f'画面里有二维码，但不是{label}的码'}
    return {'ok': False, 'urls': [], 'all': [],
            'note': '这一分片里没识别到二维码'}


def decode_frame(buf: bytes, hosts: tuple = YKT_HOSTS,
                 label: str = '雨课堂') -> dict:
    """给界面/服务端用的统一入口：返回 {ok, urls, all, note}。

    hosts 决定这次认谁的码：默认只认雨课堂（动态考勤），传 CX_HOSTS 就认
    学习通签到码。画面里同一帧可能同时有别的二维码，白名单是防误判的。
    """
    raw = decode_bytes(buf)
    urls = _pick(raw, hosts)
    if urls:
        return {'ok': True, 'urls': urls, 'all': raw, 'note': ''}
    if raw:
        # 解出了码但被白名单滤掉：把原文前缀记下来。
        # 万一 1.3.7 的动态码换了域名格式，第一堂课日志里就能看到，
        # 秒级补进白名单，不用盲猜。
        try:
            _log(f'[截码] 解出非{label}白名单码({len(raw)}个): {str(raw[0])[:80]}')
        except Exception:                            # noqa: BLE001
            pass
        return {'ok': False, 'urls': [], 'all': raw,
                'note': f'画面里有二维码，但不是{label}的码'}
    return {'ok': False, 'urls': [], 'all': [],
            'note': '这一帧里没识别到二维码'}


def _crop_box_pil(buf: bytes, pts: list[tuple[float, float]]) -> tuple[bytes, str] | None:
    """用 Pillow 把二维码区域裁成带白边静区的清晰正方形 PNG（适合手机正版 App 对屏直扫）。"""
    try:
        import PIL.Image
        import PIL.ImageOps
        img = PIL.Image.open(io.BytesIO(buf)).convert('RGB')
        w, h = img.size
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1 = max(0, int(min(xs))), min(w, int(max(xs)))
        y0, y1 = max(0, int(min(ys))), min(h, int(max(ys)))
        bw, bh = x1 - x0, y1 - y0
        if bw < 20 or bh < 20:
            return None
        side = max(bw, bh)
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        margin = max(12, int(side * 0.10))
        half = side // 2 + margin
        left, top = max(0, cx - half), max(0, cy - half)
        right, bottom = min(w, cx + half), min(h, cy + half)
        crop = img.crop((left, top, right, bottom))
        cw, ch = crop.size
        if cw < 360 or ch < 360:
            scale = max(1, int(round(360 / max(1, min(cw, ch)))))
            crop = crop.resize((cw * scale, ch * scale), PIL.Image.NEAREST)
        padded = PIL.ImageOps.expand(crop, border=24, fill='white')
        out = io.BytesIO()
        padded.save(out, format='PNG', optimize=True)
        return out.getvalue(), 'image/png'
    except Exception:                                  # noqa: BLE001
        return None


def _crop_box_cv2(buf: bytes, pts: list[tuple[float, float]]) -> tuple[bytes, str] | None:
    """OpenCV 兜底裁剪：与 _crop_box_pil 同语义，无 Pillow 时生效。"""
    try:
        import cv2
        import numpy as np
        arr = np.frombuffer(buf, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return None
        h, w = img.shape[:2]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, x1 = max(0, int(min(xs))), min(w, int(max(xs)))
        y0, y1 = max(0, int(min(ys))), min(h, int(max(ys)))
        bw, bh = x1 - x0, y1 - y0
        if bw < 20 or bh < 20:
            return None
        side = max(bw, bh)
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        margin = max(12, int(side * 0.10))
        half = side // 2 + margin
        crop = img[max(0, cy - half):min(h, cy + half),
                   max(0, cx - half):min(w, cx + half)]
        if crop.size == 0:
            return None
        ch, cw = crop.shape[:2]
        if min(cw, ch) < 360:
            scale = max(1, int(round(360 / max(1, min(cw, ch)))))
            crop = cv2.resize(crop, (cw * scale, ch * scale), interpolation=cv2.INTER_NEAREST)
        padded = cv2.copyMakeBorder(crop, 24, 24, 24, 24,
                                    cv2.BORDER_CONSTANT, value=(255, 255, 255))
        ok, enc = cv2.imencode('.png', padded)
        if ok:
            return bytes(enc), 'image/png'
    except Exception:                                  # noqa: BLE001
        pass
    return None


def _locate_qr_points(buf: bytes, hosts: tuple) -> tuple[str, list[tuple[float, float]] | None]:
    """定位画面里首个命中白名单的二维码，返回 (url, [(x, y), ...])。"""
    if _zxing_available():
        try:
            import PIL.Image
            import zxingcpp
            img = PIL.Image.open(io.BytesIO(buf))
            img.load()
            for r in zxingcpp.read_barcodes(img):
                txt = str(getattr(r, 'text', '') or '').strip()
                if not txt or not _pick([txt], hosts):
                    continue
                pos = getattr(r, 'position', None)
                if pos is not None:
                    pts = []
                    for attr in ('top_left', 'top_right', 'bottom_right', 'bottom_left'):
                        pt = getattr(pos, attr, None)
                        if pt is not None:
                            pts.append((float(pt.x), float(pt.y)))
                    if len(pts) == 4:
                        return txt, pts
                return txt, None
        except Exception:                              # noqa: BLE001
            pass

    if _cv2_available():
        try:
            import cv2
            import numpy as np
            arr = np.frombuffer(buf, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is not None:
                det = cv2.QRCodeDetector()
                try:
                    ok, texts, pts_list, _ = det.detectAndDecodeMulti(img)
                    if ok and texts is not None:
                        for i, txt in enumerate(texts):
                            txt = str(txt or '').strip()
                            if txt and _pick([txt], hosts):
                                poly = None
                                if pts_list is not None and i < len(pts_list):
                                    poly = [(float(p[0]), float(p[1])) for p in pts_list[i]]
                                return txt, poly
                except Exception:                      # noqa: BLE001
                    pass
                txt, pts, _ = det.detectAndDecode(img)
                txt = str(txt or '').strip()
                if txt and _pick([txt], hosts):
                    poly = [(float(p[0]), float(p[1])) for p in pts[0]] if pts is not None and len(pts) else None
                    return txt, poly
        except Exception:                              # noqa: BLE001
            pass

    # 安卓 Java / 兜底解码（无坐标）
    urls = _pick(decode_bytes(buf), hosts)
    return (urls[0], None) if urls else ('', None)


def crop_qr_from_frame(buf: bytes, hosts: tuple = YKT_HOSTS,
                       label: str = '雨课堂') -> dict:
    """定位并裁剪 PPT 帧里的动态码区域（补白边静区放大），供手机官方 App 对屏直扫。

    绝不把解出的码拿去提交任何校验接口，纯粹放大原画面里的二维码改善扫码体验。
    返回 {ok, found, url, image, mime, cropped, note}。
    """
    if not buf:
        return {'ok': False, 'found': False, 'url': '', 'image': b'',
                'mime': 'image/jpeg', 'cropped': False, 'note': '暂无 PPT 画面'}
    raw_mime = 'image/png' if buf.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg'
    url, pts = _locate_qr_points(buf, hosts)
    if url:
        cropped = None
        if pts:
            cropped = _crop_box_pil(buf, pts) or _crop_box_cv2(buf, pts)
        if cropped:
            return {'ok': True, 'found': True, 'url': url,
                    'image': cropped[0], 'mime': cropped[1],
                    'cropped': True, 'note': f'已定位{label}动态码，请用手机官方 App 对准扫码'}
        return {'ok': True, 'found': True, 'url': url,
                'image': buf, 'mime': raw_mime,
                'cropped': False, 'note': f'画面中已检测到{label}动态码，请用手机官方 App 扫码'}
    return {'ok': True, 'found': False, 'url': '',
            'image': buf, 'mime': raw_mime,
            'cropped': False, 'note': f'当前 PPT 画面暂未出现{label}二维码，等待老师投出…'}