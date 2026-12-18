"""aicache.py —— AI 解析结果的共享缓存（纯标准库）。

前端「✦ AI 解析」与后端「提前备答案」共用同一份缓存：
- 前端先解析过的题，后端预生成直接命中，不再调一次 AI；
- 后端预生成的题，前端打开题目时直接显示，不用再点解析。

落盘到 `.config/ai-answers.json`（由 server 启动时 configure）。
未 configure 时退化为纯内存，测试与独立导入不会写真实配置目录。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

MAX_ITEMS = 500
TTL_SEC = 24 * 3600

_lock = threading.RLock()
_data: dict[str, dict] = {}
_path: Path | None = None
_loaded = False


def configure(path: Path | str | None) -> None:
    """设置落盘路径；None 表示只放内存。"""
    global _path, _loaded
    with _lock:
        _path = Path(path) if path else None
        _loaded = False
        _data.clear()


def body_hash(body: str, options) -> str:
    """只对题干与选项的 key/value 取哈希。

    课件里预埋的题和正式发布的题，options 往往多带 isCorrect 等字段；
    直接对整个 options 取哈希会导致两者对不上、预生成白做。
    """
    opts = []
    for opt in options or []:
        if isinstance(opt, dict):
            opts.append([str(opt.get('key') or ''), str(opt.get('value') or '')])
        else:
            opts.append(str(opt))
    raw = json.dumps([body or '', opts], ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]


def _load_locked() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    if not _path or not _path.is_file():
        return
    try:
        d = json.loads(_path.read_text('utf-8'))
    except (OSError, ValueError):
        return
    if isinstance(d, dict):
        _data.update({str(k): v for k, v in d.items() if isinstance(v, dict)})


def _save_locked() -> None:
    if not _path:
        return
    try:
        _path.parent.mkdir(parents=True, exist_ok=True)
        tmp = _path.with_suffix(_path.suffix + '.tmp')
        tmp.write_text(json.dumps(_data, ensure_ascii=False, indent=1), 'utf-8')
        os.replace(tmp, _path)
    except OSError:
        pass


def get(problem_id: str, h: str = '') -> dict | None:
    pid = str(problem_id or '')
    if not pid:
        return None
    with _lock:
        _load_locked()
        item = _data.get(pid)
        if not item:
            return None
        if (time.time() - float(item.get('at') or 0)) > TTL_SEC:
            _data.pop(pid, None)
            _save_locked()
            return None
        # 题干/选项变了就不算命中，让调用方重新解析
        if h and item.get('hash') and item['hash'] != h:
            return None
        return dict(item)


def put(problem_id: str, *, suggested: str, explanation: str = '',
        model: str = '', h: str = '', est_minutes: float = 0,
        confidence: str = '') -> dict:
    pid = str(problem_id or '')
    if not pid:
        return {}
    item = {
        'suggested': suggested,
        'explanation': explanation,
        'model': model,
        'hash': h,
        'at': time.time(),
        # AI 对「普通中等水平学生完成本题预计耗时（分钟）」的估算；
        # 只在不限时题的「AI 推测提交」模式下用到，0 表示没估。
        'estMinutes': float(est_minutes or 0),
        # AI 置信度：high / medium / low / ''；低置信度在自动提交时降级为人工确认
        'confidence': str(confidence or '').strip().lower(),
    }
    with _lock:
        _load_locked()
        _data[pid] = item
        if len(_data) > MAX_ITEMS:
            oldest = sorted(_data, key=lambda k: float(_data[k].get('at') or 0))
            for k in oldest[:len(_data) - MAX_ITEMS]:
                _data.pop(k, None)
        _save_locked()
    return dict(item)


def lookup_many(pids) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for pid in pids or []:
        key = str(pid or '')
        item = get(key)
        if item:
            out[key] = item
    return out