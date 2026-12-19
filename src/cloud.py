"""cloud.py —— 联网公告与匿名使用统计。

两条独立链路，都是「拉不到就静默降级」，绝不阻塞签到 / 教务 / 直播：

  公告  GET  https://47.122.109.83/hfutone/notices.json
        · 带 If-None-Match，无更新返回 304（Nginx 静态，0 字节 body）
        · 冷启动一次，之后按服务端下发的 poll_interval_sec 轮询（默认 300s）
        · 失败用本地缓存，缓存也没有就当作没有公告

  统计  POST https://47.122.109.83/api/v1/telemetry/ping
        · 每日 1 次；登录态变化时补报一次
        · 只带「设备随机 ID + 已哈希的账号指纹 + 每日签到次数」
        · 学号 / 手机号 / 姓名 / Cookie 一律不出本机

隐私边界（写死在代码里）：
  · install_id 是首次运行生成的 UUIDv4，与账号无关
  · ykt_hash / cx_hash 来自平台内部数字 ID，经 PBKDF2-HMAC-SHA256
    （固定盐 + 100000 次迭代，截 16 字节转 32 位十六进制）后再上传
  · 服务端拿不到原始 ID，也无法把它还原成账号
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

NOTICE_URL = 'https://47.122.109.83/hfutone/notices.json'
TELEMETRY_URL = 'https://47.122.109.83/api/v1/telemetry/ping'

NOTICE_TIMEOUT = 6          # 公告：短超时，失败不打扰
TELEMETRY_TIMEOUT = 5
HASH_SALT = 'hfutone-telemetry-v1'
HASH_ITER = 100_000

_LOCK = threading.RLock()
_CACHE_NAME = 'cloud-cache.json'


# ------------------------------------------------------------------ 本机状态

def _cache_path(config_dir: Path) -> Path:
    return Path(config_dir) / _CACHE_NAME


def _load_cache(config_dir: Path) -> dict:
    try:
        d = json.loads(_cache_path(config_dir).read_text('utf-8'))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_cache(config_dir: Path, data: dict) -> None:
    p = _cache_path(config_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), 'utf-8')
        tmp.replace(p)
    except OSError:
        pass


def install_id(config_dir: Path) -> str:
    """本次安装的设备随机 ID（UUIDv4）。首次生成后长期复用。"""
    with _LOCK:
        c = _load_cache(config_dir)
        v = str(c.get('install_id') or '')
        if v:
            return v
        v = str(uuid.uuid4())
        c['install_id'] = v
        _save_cache(config_dir, c)
        return v


def hash_id(raw: object) -> str:
    """把平台内部数字 ID 变成不可逆指纹：PBKDF2-HMAC-SHA256 → 32 位 hex。

    空值 / 0 / 'None' 一律返回空串（表示"没登录"，不上报）。
    """
    s = str(raw or '').strip()
    if not s or s in ('0', 'None', 'null'):
        return ''
    try:
        dk = hashlib.pbkdf2_hmac('sha256', s.encode('utf-8'),
                                 HASH_SALT.encode('utf-8'), HASH_ITER, dklen=16)
        return dk.hex()
    except (ValueError, TypeError):
        return ''


# --------------------------------------------------------------------- 公告

def fetch_notices(config_dir: Path, request: Callable[..., object],
                  force: bool = False) -> dict:
    """拉公告。返回 {notices, poll_interval_sec, cached, error, fetched_at}。

    request 是 yktcore.request 签名的适配器（注入是为了可测）。
    网络失败时回退本地缓存；缓存也没有就是空列表，绝不抛异常。
    """
    with _LOCK:
        c = _load_cache(config_dir)
    cached = c.get('notices') if isinstance(c.get('notices'), dict) else None
    etag = str((cached or {}).get('etag') or '')
    now = time.time()
    last = float((cached or {}).get('fetched_at') or 0.0)

    if cached and not force:
        interval = max(60, min(int((cached.get('payload') or {}).get('poll_interval_sec') or 300), 3600))
        if (now - last) < interval:
            return {'ok': True, 'cached': True, 'error': '',
                    'notices': (cached.get('payload') or {}).get('notices') or [],
                    'poll_interval_sec': interval, 'fetched_at': last}

    headers = {'If-None-Match': etag} if etag else {}
    try:
        r = request('GET', NOTICE_URL, timeout=NOTICE_TIMEOUT,
                    with_headers=True, extra_headers=headers, tag='notice')
        status = int(getattr(r, 'status', 0) or 0)
        if status == 304:
            if cached:
                with _LOCK:
                    fresh_c = _load_cache(config_dir)
                    cur_cached = fresh_c.get('notices') if isinstance(fresh_c.get('notices'), dict) else cached
                    cur_cached['fetched_at'] = now
                    fresh_c['notices'] = cur_cached
                    _save_cache(config_dir, fresh_c)
                pl = cur_cached.get('payload') or {}
                interval = max(60, min(int(pl.get('poll_interval_sec') or 300), 3600))
                return {'ok': True, 'cached': True, 'error': '',
                        'notices': pl.get('notices') or [],
                        'poll_interval_sec': interval, 'fetched_at': now}
            return {'ok': True, 'cached': False, 'error': '',
                    'notices': [], 'poll_interval_sec': 300, 'fetched_at': now}
        if status != 200:
            raise RuntimeError(f'HTTP {status or "network"}')
        raw_body = (getattr(r, 'body', '') or '').strip()
        if not raw_body:
            raise ValueError('empty notice body')
        payload = json.loads(raw_body)
        if not isinstance(payload, dict):
            raise ValueError('notice payload is not an object')
    except Exception as exc:                         # noqa: BLE001
        if cached:
            return {'ok': True, 'cached': True, 'error': str(exc)[:120],
                    'notices': (cached.get('payload') or {}).get('notices') or [],
                    'poll_interval_sec': int((cached.get('payload') or {}).get('poll_interval_sec') or 300),
                    'fetched_at': last}
        return {'ok': False, 'cached': False, 'error': str(exc)[:120],
                'notices': [], 'poll_interval_sec': 300, 'fetched_at': 0.0}

    interval = int(payload.get('poll_interval_sec') or 300)
    interval = max(60, min(interval, 3600))
    entry = {
        'etag': _etag_of(r),
        'fetched_at': now,
        'payload': payload,
    }
    with _LOCK:
        # 重新读盘再合并，避免覆盖网络请求期间并发写入的 read / telemetry 状态
        fresh_c = _load_cache(config_dir)
        fresh_c['notices'] = entry
        _save_cache(config_dir, fresh_c)
    return {'ok': True, 'cached': False, 'error': '',
            'notices': payload.get('notices') or [],
            'poll_interval_sec': interval, 'fetched_at': now}


def _etag_of(resp) -> str:
    """从响应头原文里抠 ETag。"""
    raw = getattr(resp, 'headers', '') or ''
    for line in raw.splitlines():
        if line.lower().startswith('etag:'):
            return line.split(':', 1)[1].strip()
    return ''


def is_android() -> bool:
    """安卓判定：与 diag.is_android() 对齐，兼容 Chaquopy / Kivy 等环境变量。"""
    if sys.platform == 'android':
        return True
    if hasattr(sys, 'getandroidapilevel'):
        return True
    return bool(
        os.environ.get('ANDROID_ARGUMENT')
        or os.environ.get('ANDROID_ROOT')
        or os.environ.get('ANDROID_DATA')
        or os.environ.get('ANDROID_STORAGE')
    )


def _platform_matches(plats: list, current: str) -> bool:
    """平台白名单匹配：兼容 windows / windows_webview / windows_qt / desktop。"""
    if not plats:
        return True
    norm = {str(p or '').strip().lower() for p in plats if str(p or '').strip()}
    if not norm:
        return True
    cur = str(current or '').strip().lower()
    if cur in norm:
        return True
    if cur.startswith('windows') or cur == 'desktop':
        return bool(norm & {'windows', 'windows_webview', 'windows_qt', 'desktop'})
    return False


def _notice_priority(n: dict) -> int:
    """公告紧急度排序权重（越大越靠前）。"""
    lvl = str(n.get('level') or 'info').strip().lower()
    if lvl == 'critical':
        return 3
    if lvl == 'urgent' or n.get('popup') or n.get('force_popup') or n.get('modal'):
        return 2
    if lvl == 'warning':
        return 1
    return 0


VALID_SCHOOLS = ('hfut', 'ahu', 'none')


def _school_matches(schools: list, current: str) -> bool:
    """公告学校定向匹配：空列表 = 全学校；否则要求当前学校命中。

    未传 current 时按 hfut 处理（兼容尚未支持双校的旧客户端）。
    """
    norm = {str(s or '').strip().lower() for s in (schools or []) if str(s or '').strip()}
    if not norm:
        return True
    cur = str(current or '').strip().lower() or 'hfut'
    return cur in norm


def active_notices(notices: list, platform_name: str, version: str,
                   read_ids: list | None = None,
                   now: float | None = None,
                   school: str = '') -> list:
    """按平台 / 学校 / 版本 / 有效期过滤，返回所有当前有效公告（含已读，附带 read 字段）。

    排序：未读优先 > 紧急度高优先 > id 倒序。
    """
    now = time.time() if now is None else now
    read_set = {str(x) for x in (read_ids or []) if str(x)}
    out = []
    for n in notices or []:
        if not isinstance(n, dict):
            continue
        nid = str(n.get('id') or '').strip()
        if not nid:
            continue
        plats = n.get('platforms') or []
        if not _platform_matches(plats, platform_name):
            continue
        if not _school_matches(n.get('schools') or [], school):
            continue
        mn = str(n.get('min_version') or '')
        mx = str(n.get('max_version') or '')
        if mn and _ver_lt(version, mn):
            continue
        if mx and _ver_lt(mx, version):
            continue
        start = _parse_ts(n.get('start_at'))
        if start and now < start:
            continue
        expire = _parse_ts(n.get('expire_at'))
        if expire and now > expire:
            continue
        item = dict(n)
        item['read'] = nid in read_set
        out.append(item)
    out.sort(key=lambda x: (not x.get('read'), _notice_priority(x), str(x.get('id') or '')),
             reverse=True)
    return out


def visible_notices(notices: list, platform_name: str, version: str,
                    read_ids: list, now: float | None = None,
                    school: str = '') -> list:
    """按平台 / 学校 / 版本 / 有效期 / 已读过滤，返回应当展示的未读公告。"""
    now = time.time() if now is None else now
    read_set = {str(x) for x in (read_ids or []) if str(x)}
    out = []
    for n in notices or []:
        if not isinstance(n, dict):
            continue
        nid = str(n.get('id') or '').strip()
        if not nid or nid in read_set:
            continue
        plats = n.get('platforms') or []
        if not _platform_matches(plats, platform_name):
            continue
        if not _school_matches(n.get('schools') or [], school):
            continue
        mn = str(n.get('min_version') or '')
        mx = str(n.get('max_version') or '')
        if mn and _ver_lt(version, mn):
            continue
        if mx and _ver_lt(mx, version):
            continue
        start = _parse_ts(n.get('start_at'))
        if start and now < start:
            continue
        expire = _parse_ts(n.get('expire_at'))
        if expire and now > expire:
            continue
        out.append(n)
    out.sort(key=lambda x: (_notice_priority(x), str(x.get('id') or '')), reverse=True)
    return out


def _parse_ts(v: object) -> float:
    s = str(v or '').strip()
    if not s:
        return 0.0
    try:
        from datetime import datetime
        return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()
    except ValueError:
        return 0.0


def _ver_tuple(s: str) -> tuple:
    parts = []
    for p in str(s or '').split('.'):
        try:
            parts.append(int(p))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _ver_lt(a: str, b: str) -> bool:
    return _ver_tuple(a) < _ver_tuple(b)


# --------------------------------------------------------------------- 统计

def platform_name() -> str:
    """windows_qt / windows_webview / android —— 与后端 Literal 对齐。"""
    if is_android():
        return 'android'
    if platform.system() == 'Windows':
        if 'PyQt5' in sys.modules or os.environ.get('HFUTONE_SHELL') == 'qt':
            return 'windows_qt'
        return 'windows_webview'
    return 'windows_webview'


def _norm_counts(counts: Optional[dict]) -> dict:
    src = counts if isinstance(counts, dict) else {}
    out = {}
    for k in ('ykt_sign', 'cx_sign', 'ai_ask'):
        try:
            out[k] = max(0, int(src.get(k) or 0))
        except (TypeError, ValueError):
            out[k] = 0
    return out


def should_ping(config_dir: Path, today: str, login_sig: str,
                counts: Optional[dict] = None, version: str = '') -> bool:
    """今天报过、登录态/版本都没变且计数未增长 → 不重复报。

    2026-12-14 修：以前只比 day + login_sig + counts，漏了版本。
    结果用户当天升级后不会再上报，服务端 last_version 永远停在旧版
    （看板「版本分布」显示 3.1.2，实际已经装 3.2.1）。
    版本一变就必须重报，这是唯一能让版本分布准确的时机。
    """
    with _LOCK:
        c = _load_cache(config_dir)
    last = c.get('telemetry') if isinstance(c.get('telemetry'), dict) else {}
    if last.get('day') != today or last.get('login_sig') != login_sig:
        return True
    if str(last.get('version') or '') != str(version or ''):
        return True
    if counts is not None:
        cur = _norm_counts(counts)
        prev = _norm_counts(last.get('counts'))
        if any(cur[k] > prev[k] for k in ('ykt_sign', 'cx_sign', 'ai_ask')):
            return True
    return False


def send_ping(config_dir: Path, request: Callable[..., object],
              version: str, ykt_uid: object = '', cx_uid: object = '',
              jw_logged_in: bool = False, counts: Optional[dict] = None,
              force: bool = False, jw_school: str = '') -> dict:
    """上报一次匿名统计。同一天同一登录态且计数未增长只报一次（force 可跳过）。

    jw_school 为当前生效学校模式（hfut / ahu / none），会并入 login_sig：
    当天切换学校后即使计数没涨也会补报一次，服务端才能准确统计合工大/安大教务分布。
    """
    from datetime import datetime, timezone, timedelta
    today = datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d')

    ykt_h = hash_id(ykt_uid)
    cx_h = hash_id(cx_uid)
    sc = str(jw_school or '').strip().lower()
    if sc not in VALID_SCHOOLS:
        sc = ''
    login_sig = ((ykt_h or '-') + '|' + (cx_h or '-') + '|'
                 + ('1' if jw_logged_in else '0') + '|' + (sc or '-'))
    norm_cnt = _norm_counts(counts)

    if not force and not should_ping(config_dir, today, login_sig, norm_cnt, version):
        return {'ok': True, 'skipped': 'already_pinged'}

    body = {
        'schema': 1,
        'install_id': install_id(config_dir),
        'ykt_hash': ykt_h or None,
        'cx_hash': cx_h or None,
        'jw_logged_in': bool(jw_logged_in),
        'jw_school': sc or None,
        'app_version': version,
        'platform': platform_name(),
        'os': f'{platform.system()} {platform.release()}'[:64],
        'daily_counts': norm_cnt,
    }
    try:
        r = request('POST', TELEMETRY_URL, data=body,
                    timeout=TELEMETRY_TIMEOUT, tag='telemetry')
        status = getattr(r, 'status', 0)
        if status != 200:
            return {'ok': False, 'error': f'HTTP {status}'}
    except Exception as exc:                         # noqa: BLE001
        return {'ok': False, 'error': str(exc)[:120]}

    with _LOCK:
        c = _load_cache(config_dir)
        c['telemetry'] = {'day': today, 'login_sig': login_sig,
                          'counts': norm_cnt, 'version': str(version or ''),
                          'at': time.time()}
        _save_cache(config_dir, c)
    return {'ok': True}


def mark_read(config_dir: Path, notice_id: str) -> None:
    """记录单条公告已读。"""
    mark_read_many(config_dir, [notice_id])


def mark_read_many(config_dir: Path, notice_ids: list) -> None:
    """批量记录公告已读（单次原子落盘）。"""
    clean = [str(x or '').strip() for x in (notice_ids or []) if str(x or '').strip()]
    if not clean:
        return
    with _LOCK:
        c = _load_cache(config_dir)
        read = c.get('read') if isinstance(c.get('read'), list) else []
        for nid in clean:
            if nid not in read:
                read.append(nid)
        c['read'] = read[-200:]
        _save_cache(config_dir, c)


def read_ids(config_dir: Path) -> list:
    with _LOCK:
        c = _load_cache(config_dir)
    r = c.get('read')
    return list(r) if isinstance(r, list) else []