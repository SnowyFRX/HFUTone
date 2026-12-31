"""AI 辅助路由模块（/api/ai/*）与图片预处理辅助函数。"""
from __future__ import annotations

import base64
import json

import aicache
import aihelper
import yktcore

_MAX_AI_IMAGE_BYTES = 4 * 1024 * 1024
_MAX_AI_IMAGE_EDGE = 1568


def _image_mime_from_magic(raw: bytes) -> str:
    """按文件头识别真实 mime，别信 URL 后缀。"""
    if raw[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if raw[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'image/webp'
    if raw[:6] in (b'GIF87a', b'GIF89a'):
        return 'image/gif'
    if raw[:2] == b'BM':
        return 'image/bmp'
    if raw[4:8] == b'ftyp' and raw[8:12] in (b'heic', b'heix', b'mif1', b'msf1'):
        return 'image/heic'
    return ''


def _prepare_ai_image(raw: bytes) -> tuple[bytes | None, str, str]:
    """识图入参预处理：魔数识别 mime，桌面端用 cv2 压到长边 1568，4MB 守卫。

    安卓端没有 cv2/numpy（见 src/yktqr.py 的说明），只做魔数与大小检查。
    """
    if not raw:
        return None, 'image/jpeg', ''
    mime = _image_mime_from_magic(raw) or 'image/jpeg'
    try:
        import cv2
        import numpy as np
        arr = np.frombuffer(raw, np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is not None:
            h, w = img.shape[:2]
            long_edge = max(h, w)
            if long_edge > _MAX_AI_IMAGE_EDGE:
                scale = _MAX_AI_IMAGE_EDGE / float(long_edge)
                img = cv2.resize(img, (max(1, int(w * scale)), max(1, int(h * scale))),
                                 interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode('.jpg', img, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
            if ok and len(buf) < len(raw):
                raw = buf.tobytes()
                mime = 'image/jpeg'
    except Exception:                                # noqa: BLE001
        pass
    if len(raw) > _MAX_AI_IMAGE_BYTES:
        return None, mime, '图片过大（超过 4MB），请截取题目区域后再试'
    return raw, mime, ''


def _ai_request_params(body, *, read_settings) -> tuple[dict, dict, str]:
    """把 /api/ai/explain* 的请求体归一成 (cfg, explain kwargs, error)。"""
    cfg_ai = dict((read_settings().get('ai') or {}))
    if not isinstance(body, dict):
        body = {}
    q_body = str(body.get('body') or '').strip()
    q_type = str(body.get('typeName') or '').strip()
    q_pid = str(body.get('problemId') or '').strip()
    q_opts = body.get('options') if isinstance(body.get('options'), list) else []
    q_ctx = str(body.get('context') or '').strip()
    img_data = str(body.get('imageData') or '').strip()
    img_url = str(body.get('imageUrl') or '').strip()
    # 默认启用识图：带公式/电路/图表的 PPT 题只看文字极易误判；
    # 若用户的模型不支持识图，aihelper.explain_question 会自动无缝降级纯文本重试。
    use_vis = body.get('useVision') is not False
    force = bool(body.get('force'))
    img_bytes = None
    img_mime = 'image/jpeg'
    err = ''
    # 共享缓存命中时不需要再下载课件图，省一次 12 秒的网络请求（强制重算时跳过缓存）
    cached = None
    if q_pid and not force:
        try:
            cached = aicache.get(q_pid, aicache.body_hash(q_body, q_opts))
        except Exception:                            # noqa: BLE001
            cached = None
    if cached and cached.get('suggested'):
        pass
    elif img_data:
        raw = None
        try:
            b64 = img_data.split(',', 1)[1] if img_data.startswith('data:') and ',' in img_data else img_data
            raw = base64.b64decode(''.join(b64.split()), validate=True)
        except Exception:                            # noqa: BLE001
            raw = None
        if raw:
            img_bytes, img_mime, err = _prepare_ai_image(raw)
    elif img_url and (use_vis or not q_body):
        try:
            if yktcore.is_safe_public_url(img_url, allowed_domains=yktcore.AI_IMAGE_DOMAINS):
                # 注意：yktcore.Resp 无 .raw 属性（__slots__ 仅含文本 body），
                # 下载二进制 PPT 课件图必须走 fetch_bytes，且附带雨课堂 Referer 防七牛 CDN 403。
                raw_img = yktcore.fetch_bytes(
                    img_url, referer=yktcore.SERVER + '/', timeout=12)
                if raw_img:
                    img_bytes, img_mime, err = _prepare_ai_image(raw_img)
        except Exception:                            # noqa: BLE001
            img_bytes = None
    kwargs = dict(type_name=q_type, body=q_body, options=q_opts, context_text=q_ctx,
                  image_bytes=img_bytes, image_mime=img_mime, problem_id=q_pid,
                  use_cache=not force)
    return cfg_ai, kwargs, err


def handle_post(handler, path: str, *, sv):
    """AI 辅助 POST 路由（缓存查询/模型列表/连通测试/题解/流式题解）。"""
    body = handler._body()
    if not isinstance(body, dict):
        body = {}

    if path == '/api/ai/cache':
        autosign = getattr(sv, 'AUTOSIGN', None)
        get_progress = getattr(autosign, 'ai_prepare_status', None)
        items = body.get('items')
        if isinstance(items, list) and items:
            out = {}
            req_pids = []
            for it in items[:200]:
                if not isinstance(it, dict):
                    continue
                pid = str(it.get('problemId') or '')
                if not pid:
                    continue
                req_pids.append(pid)
                h = aicache.body_hash(str(it.get('body') or ''),
                                      it.get('options') or [])
                hit = aicache.get(pid, h)
                if hit:
                    out[pid] = hit
            prog = {}
            if callable(get_progress) and req_pids:
                try:
                    raw_prog = get_progress(req_pids) or {}
                    prog = {k: v for k, v in raw_prog.items() if k not in out}
                except Exception:                    # noqa: BLE001
                    prog = {}
            handler._json({'ok': True, 'answers': out, 'progress': prog})
            return
        pids = body.get('problemIds')
        if not isinstance(pids, list):
            pids = []
        req_pids = [str(p) for p in pids if p][:200]
        out = aicache.lookup_many(req_pids)
        prog = {}
        if callable(get_progress) and req_pids:
            try:
                raw_prog = get_progress(req_pids) or {}
                prog = {k: v for k, v in raw_prog.items() if k not in out}
            except Exception:                        # noqa: BLE001
                prog = {}
        handler._json({'ok': True, 'answers': out, 'progress': prog})
        return

    if path == '/api/ai/models':
        cfg_ai = dict((sv.read_settings().get('ai') or {}))
        for k in ('protocol', 'baseUrl', 'apiKey'):
            if isinstance(body.get(k), str) and body.get(k).strip():
                cfg_ai[k] = body[k].strip()
        handler._json(aihelper.list_models(cfg_ai))
        return

    if path == '/api/ai/test':
        cfg_ai = dict((sv.read_settings().get('ai') or {}))
        for k in ('protocol', 'baseUrl', 'model', 'apiKey', 'reasoningEffort'):
            if isinstance(body.get(k), str) and body.get(k).strip():
                cfg_ai[k] = body[k].strip()
        handler._json(aihelper.test_connection(cfg_ai))
        return

    if path == '/api/ai/explain':
        cfg_ai, kwargs, img_err = sv._ai_request_params(body)
        if img_err:
            handler._json({'ok': False, 'error': img_err, 'kind': 'bad_request',
                           'hint': '图片过大时请截取题目区域后再试', 'retryable': False})
            return
        handler._json(aihelper.explain_question(cfg_ai, **kwargs))
        return

    if path == '/api/ai/explain_stream':
        cfg_ai, kwargs, img_err = sv._ai_request_params(body)
        if img_err:
            handler._json({'ok': False, 'error': img_err, 'kind': 'bad_request',
                           'hint': '图片过大时请截取题目区域后再试', 'retryable': False})
            return
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/event-stream; charset=utf-8')
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('Connection', 'close')
        handler.end_headers()

        def _emit(piece: str):
            handler.wfile.write(
                ('data: ' + json.dumps({'delta': piece}, ensure_ascii=False) + '\n\n')
                .encode('utf-8'))
            handler.wfile.flush()

        try:
            res = aihelper.explain_question_stream(cfg_ai, emit=_emit, **kwargs)
        except Exception as e:                    # noqa: BLE001
            res = {'ok': False, 'error': f'解析异常：{e}', 'kind': 'server',
                   'hint': '服务端异常，可稍后重试', 'retryable': True}
        try:
            handler.wfile.write(
                ('data: ' + json.dumps({'done': True, **res}, ensure_ascii=False) + '\n\n')
                .encode('utf-8'))
            handler.wfile.flush()
        except Exception:                        # noqa: BLE001
            pass
        return

    handler._json({'error': 'unknown ai endpoint'}, 404)
