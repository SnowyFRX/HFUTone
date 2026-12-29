"""自动签到守护路由模块（/api/autosign/*）。"""
from __future__ import annotations

import base64
import subprocess
import sys
import time
from pathlib import Path

import updater
import yktcore


def handle_get(handler, path: str, *, sv):
    """自动签到守护 GET 路由（状态/战报）。"""
    if path == '/api/autosign/state':
        handler._json(sv.AUTOSIGN.status_payload())
        return
    if path == '/api/autosign/report':
        handler._json(sv.AUTOSIGN.report_payload())
        return
    handler._json({'error': 'unknown autosign endpoint'}, 404)


def handle_post(handler, path: str, *, sv):
    """自动签到守护 POST 路由（补全战报/立即扫描/测试通知/清空/导出战报图）。"""
    body = handler._body()
    if not isinstance(body, dict):
        body = {}

    if path == '/api/autosign/backfill':
        # 战报打开前调用：把今天已签但漏记事件的活动补进战报
        try:
            with sv.YKT.lock:
                rows = [dict(r) for r in (sv.YKT.lessons or [])]
            seen = {str(r.get('lessonId') or '') for r in rows}
            try:
                hist = sv.YKT.ykt.store.load_checked()
            except Exception:                    # noqa: BLE001
                hist = {}
            prefix = time.strftime('%m-%d')
            names = {}
            try:
                names = sv.YKT.ykt.lesson_names()
            except Exception:                    # noqa: BLE001
                names = {}
            for lid, when in (hist or {}).items():
                lid = str(lid or '')
                when = str(when or '')
                if not lid or lid in seen or not when.startswith(prefix):
                    continue
                nm = str(names.get(lid) or '')
                if not nm:
                    continue      # 没有课程名就不补，别把一串 id 写进战报
                rows.append({'lessonId': lid, 'checkedAt': when, 'name': nm})
            added = sv.AUTOSIGN.backfill_ykt_today(rows)
        except Exception as e:                   # noqa: BLE001
            handler._json({'ok': False, 'error': str(e)[:160]})
            return
        handler._json({'ok': True, 'added': added,
                       'state': sv.AUTOSIGN.status_payload()})
        return

    if path == '/api/autosign/trigger':
        platform = str(body.get('platform') or 'all')
        res = sv.AUTOSIGN.trigger_now(platform=platform)
        handler._json({**res, 'state': sv.AUTOSIGN.status_payload()})
        return

    if path == '/api/autosign/test_webhook':
        url = str(body.get('url') or '')
        ok, msg = sv.AUTOSIGN.test_webhook(url=url)
        handler._json({'ok': ok, 'detail': msg})
        return

    if path == '/api/autosign/test_notify':
        mode = str(body.get('mode') or 'all')
        ev = sv.AUTOSIGN.emit_test_notice(mode=mode)
        handler._json({'ok': True, 'event': ev, 'state': sv.AUTOSIGN.status_payload()})
        return

    if path == '/api/autosign/clear':
        sv.AUTOSIGN.clear_events()
        handler._json({'ok': True, 'state': sv.AUTOSIGN.status_payload()})
        return

    if path == '/api/autosign/report/save':
        raw = str(body.get('image') or '').strip()
        if ',' in raw and raw.startswith('data:image/'):
            raw = raw.split(',', 1)[1]
        try:
            blob = base64.b64decode(raw)
        except Exception:                          # noqa: BLE001
            handler._json({'ok': False, 'error': '图片数据无效'})
            return
        if len(blob) < 500 or len(blob) > 10 * 1024 * 1024:
            handler._json({'ok': False, 'error': '图片大小异常'})
            return
        fname = f'HFUTone-report-{time.strftime("%Y%m%d-%H%M%S")}.png'
        is_android = (updater.current_platform() == 'android')
        if is_android:
            # 安卓 10+ 禁止直接写公共 Pictures 目录：先落到私有 config/reports，
            # 再返回 hfutone://save-image 让 MainActivity 通过 MediaStore 写入系统相册。
            rep_dir = yktcore.CONFIG_DIR / 'reports'
            try:
                rep_dir.mkdir(parents=True, exist_ok=True)
                p = rep_dir / fname
                p.write_bytes(blob)
            except OSError as exc:
                handler._json({'ok': False, 'error': f'保存失败：{exc}'})
                return
            handler._json({'ok': True, 'path': str(p), 'name': fname,
                           'platform': 'android',
                           'scheme': f'hfutone://save-image?file={fname}'})
            return
        cands = [Path.home() / 'Desktop', Path.home() / 'Downloads',
                 yktcore.CONFIG_DIR / 'reports']
        saved_path = None
        for d in cands:
            try:
                d.mkdir(parents=True, exist_ok=True)
                p = d / fname
                p.write_bytes(blob)
                saved_path = p
                break
            except OSError:
                continue
        if not saved_path:
            handler._json({'ok': False, 'error': '没有可写目录保存图片'})
            return
        if sys.platform == 'win32':
            try:
                subprocess.Popen(['explorer', '/select,', str(saved_path)])
            except Exception:                      # noqa: BLE001
                pass
        handler._json({'ok': True, 'path': str(saved_path), 'name': fname,
                       'platform': 'windows'})
        return

    handler._json({'error': 'unknown autosign endpoint'}, 404)
