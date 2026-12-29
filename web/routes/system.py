"""系统与通用路由模块（设置 / 更新 / 诊断 / 生命周期 / 前端错误日志）。"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path

import diag
import updater
import yktcore
from hfutlive import friendly_error

# 前端错误日志限制与脱敏规则（32 KB 可容纳含中文与转义的完整合法堆栈，仍远低于 DoS 阈值）
FRONTEND_LOG_MAX_PAYLOAD_BYTES = 32 * 1024
FRONTEND_LOG_ROTATE_BYTES = 256 * 1024
_FRONTEND_LOG_LOCK = threading.Lock()
_LOCAL_LOOPBACK_HOSTS = frozenset({'127.0.0.1', '::1', '::ffff:127.0.0.1'})

_REDACT_KV_RE = re.compile(
    r'(?i)(\\?["\']?)(?<![A-Za-z0-9_])(cookie|set-cookie|sessionid|session_id|jsessionid|csrftoken|'
    r'token|lessontoken|auth_token|x-auth-token|id_token|access_token|refresh_token|'
    r'authorization|apikey|api_key|app_cookie|password|passwd|pwd|secret|ticket|tgc|'
    r'vc3|_d|uf|fid|uid_token)(?![A-Za-z0-9_])\1\s*([=:])\s*'
    r'(?:\\"(?:[^"\r\n]*?)(?:\\"|$)|"(?:\\.|[^"\\\r\n])*(?:"|$)|\'(?:\\.|[^\'\\\r\n])*(?:\'|$)|[^\s&;,"\'\r\n]+)'
)
_REDACT_AUTH_SCHEME_RE = re.compile(r'(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}')
_REDACT_JWT_RE = re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?')


def sanitize_frontend_text(raw, limit: int) -> str:
    """对前端上报文本先脱敏再截断，禁止 cookie/token/JWT 在截断边界逃逸落盘。"""
    text = str(raw or '')
    text = text.replace('\r', ' ').replace('\x00', '')
    pre_cap = max(limit * 4, 16384)
    if len(text) > pre_cap:
        text = text[:pre_cap]
    text = _REDACT_AUTH_SCHEME_RE.sub(lambda m: f'{m.group(1)} [REDACTED]', text)
    text = _REDACT_JWT_RE.sub('[REDACTED_JWT]', text)
    text = _REDACT_KV_RE.sub(lambda m: f'{m.group(1)}{m.group(2)}{m.group(1)}{m.group(3)}[REDACTED]', text)
    if len(text) > limit:
        text = text[:limit] + '…'
    return text


def frontend_log_path() -> Path:
    """复用项目现有日志目录（.config/logs/frontend.log），天然在 release_check 排除范围内。"""
    return yktcore.CONFIG_DIR / 'logs' / 'frontend.log'


def append_frontend_error(body: dict) -> Path:
    """白名单提取、脱敏截断并按 256 KB 轮转写入 .config/logs/frontend.log。"""
    if not isinstance(body, dict):
        body = {}
    try:
        line_no = max(0, int(body.get('line') or 0))
    except (TypeError, ValueError):
        line_no = 0
    try:
        col_no = max(0, int(body.get('col') or 0))
    except (TypeError, ValueError):
        col_no = 0
    try:
        count = max(1, min(10000, int(body.get('count') or 1)))
    except (TypeError, ValueError):
        count = 1

    kind = sanitize_frontend_text(body.get('kind') or 'error', 32).strip() or 'error'
    entry = {
        'at': sanitize_frontend_text(body.get('at') or time.strftime('%Y-%m-%dT%H:%M:%S'), 40),
        'version': sanitize_frontend_text(body.get('version') or '', 40),
        'kind': kind,
        'message': sanitize_frontend_text(body.get('message') or '', 1000),
        'stack': sanitize_frontend_text(body.get('stack') or '', 4000),
        'source': sanitize_frontend_text(body.get('source') or '', 500),
        'line': line_no,
        'col': col_no,
        'href': sanitize_frontend_text(body.get('href') or '', 500),
        'count': count,
    }
    raw_line = json.dumps(entry, ensure_ascii=False) + '\n'
    line_bytes = raw_line.encode('utf-8')
    log_file = frontend_log_path()
    with _FRONTEND_LOG_LOCK:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            if log_file.exists() and (log_file.stat().st_size + len(line_bytes)) > FRONTEND_LOG_ROTATE_BYTES:
                backup = log_file.with_name(log_file.name + '.1')
                os.replace(log_file, backup)
        except OSError:
            pass
        with log_file.open('a', encoding='utf-8') as f:
            f.write(raw_line)
    return log_file


def _is_loopback_request(handler) -> bool:
    addr = getattr(handler, 'client_address', None)
    host = str(addr[0] if isinstance(addr, (tuple, list)) and addr else '').strip()
    return host in _LOCAL_LOOPBACK_HOSTS


def handle_get(handler, path: str, *, sv) -> bool:
    """系统设置 / 更新 / 诊断 GET 路由。已处理返回 True，否则 False。"""
    if path == '/api/settings':
        cfg = sv.read_settings()
        sv._enrich_location_memory_names(cfg)
        handler._json({
            'ok': True,
            'settings': cfg,
            'capabilities': sv.JW.capabilities(),
            'hasExistingData': sv._has_existing_user_data(),
        })
        return True

    if path == '/api/settings/export':
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        inc = '1' in (qs.get('secrets') or []) or 'true' in (qs.get('secrets') or [])
        handler._json({'ok': True, **sv.export_settings(include_secrets=inc)})
        return True

    if path == '/api/update/check':
        # force=1 是用户手动点「检查更新」，否则走 30 分钟缓存
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        handler._json(updater.check(sv.HERE, force='1' in (qs.get('force') or [])))
        return True

    if path == '/api/update/status':
        handler._json({'ok': True, **updater.download_status()})
        return True

    if path == '/api/diag/text':
        # 不落盘，直接把报告给页面：安卓上 Android/data 不好找，
        # 显示出来让用户复制更实际。
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(handler.path).query)
        raw_sec = (qs.get('sections') or [''])[0]
        sections = [x for x in raw_sec.split(',') if x] if raw_sec else None
        try:
            text = diag.build_report(sv.HERE, sections=sections)
            handler._json({'ok': True, 'text': text,
                           'bytes': len(text.encode('utf-8'))})
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': friendly_error(e)})
        return True

    if path == '/api/diag/export':
        # 诊断包：版本、平台、守护状态、最近日志落成一个文本文件，内容已
        # 脱敏。出问题时让用户自己导出、自己发，不用再靠复述「点一下就崩了」。
        try:
            out = diag.export(sv.HERE)
            size = 0
            try:
                size = out.stat().st_size
            except OSError:
                pass
            handler._json({'ok': True, 'path': str(out), 'bytes': size})
        except Exception as exc:                 # noqa: BLE001
            handler._json({'ok': False, 'error': str(exc)[:200] or '导出失败'})
        return True

    return False


def handle_post(handler, path: str, body: dict, *, sv) -> bool:
    """系统设置 / 生命周期 / 更新 / 日志 POST 路由。已处理返回 True，否则 False。"""
    if path == '/api/settings':
        force_ai = bool((body or {}).get('forceThinking'))
        try:
            cfg = sv.write_settings(body or {}, force_ai=force_ai)
        except ValueError as exc:
            # needConfirm：前端弹一次确认，用户认可后带 forceThinking=true 重发
            handler._json({'ok': False, 'error': str(exc), 'needConfirm': True}, code=400)
            return True
        if isinstance(body, dict) and ('autoPlay' in body or 'streams' in body):
            sv.wake_autopilot()
        try:
            sv.CX_IM.notify_policy_changed()
        except Exception:                        # noqa: BLE001
            pass
        handler._json({'ok': True, 'settings': cfg})
        return True

    if path == '/api/settings/import':
        ok, out = sv.import_settings(body or {})
        if not ok:
            handler._json({'ok': False, 'error': str(out)}, code=400)
            return True
        sv.wake_autopilot()
        try:
            sv.CX_IM.notify_policy_changed()
        except Exception:                        # noqa: BLE001
            pass
        handler._json({'ok': True, 'settings': out})
        return True

    if path == '/api/app/lifecycle':
        fg = body.get('foreground') if isinstance(body, dict) else None
        on = body.get('online') if isinstance(body, dict) else None
        net_chg = bool(body.get('networkChanged')) if isinstance(body, dict) else False
        wake = bool(body.get('wake')) if isinstance(body, dict) else False
        st = sv._set_power_state(
            foreground=fg if isinstance(fg, bool) else None,
            online=on if isinstance(on, bool) else None,
            network_changed=net_chg,
            wake=wake,
        )
        handler._json({'ok': True, **st})
        return True

    if path == '/api/update/download':
        ver = str(body.get('version') or '').strip()
        force_dl = bool(body.get('force'))
        mirror = str(body.get('mirror') or '').strip()
        handler._json(updater.start_download(ver, force=force_dl, mirror=mirror))
        return True

    if path == '/api/update/cancel':
        handler._json(updater.cancel_download())
        return True

    if path == '/api/update/reset':
        delete_file = bool(body.get('deleteFile', True))
        handler._json(updater.reset_download(delete_file=delete_file))
        return True

    if path == '/api/update/open':
        handler._json(updater.open_downloaded())
        return True

    if path == '/api/client_log':
        try:
            sv.append_client_log(body)
            handler._json({'ok': True})
        except OSError:
            handler._json({'ok': False}, 500)
        return True

    if path == '/api/frontend/error':
        if not _is_loopback_request(handler):
            handler._json({'ok': False, 'error': '仅允许本机请求'}, 403)
            return True
        try:
            clen = int(handler.headers.get('Content-Length') or 0)
        except ValueError:
            clen = 0
        if clen > FRONTEND_LOG_MAX_PAYLOAD_BYTES:
            handler._json({'ok': False, 'error': '前端日志载荷过大'}, 413)
            return True
        try:
            append_frontend_error(body)
            handler._json({'ok': True})
        except OSError:
            handler._json({'ok': False, 'error': '写入前端日志失败'}, 500)
        return True

    return False
