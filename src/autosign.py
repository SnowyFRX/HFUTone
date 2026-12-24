"""autosign.py —— 方案三后端自动签到引擎（IM 事件驱动秒签 + 后台低频轮询兜底）。

设计原则：
  1. 学习通与雨课堂统一由后端守护线程调度，Windows 桌面端与 Android
     （配合 KeepAliveService 前台服务）共用同一份逻辑，不依赖前端页面活跃。
  2. 学习通优先由环信 IM 推送触发秒级定向签到（on_im_events），低频全量扫描
     退居二线作为兜底（默认 180s + 随机抖动），兼顾响应速度与低频抗风控。
  3. 遇到需要人工交互的环节（验证码 showVCode/validate、手势、签到码、无画面二维码、
     未配置位置坐标）绝不硬试或绕过，只记录一次 need_action 并通过状态面板 /
     可选 Webhook 通知用户人工处理。
  4. 仅使用 Python 标准库，保证 Android Chaquopy 环境零额外依赖。
"""
from __future__ import annotations

import concurrent.futures
import json
import queue
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import datetime
from typing import Callable

import aicache
import aihelper
import cxapi
import jwschedule
import yktapi
import yktcore as core
import yktqr

# 失败重试上限与退避（秒）
MAX_ATTEMPTS = 3
RETRY_BACKOFF = (60.0, 180.0, 600.0)
# 雨课堂「已进班·待签到」时的复查间隔（秒）
YKT_JOINED_COOLDOWN = 45.0
# 雨课堂轮询基础间隔（秒），以及接入教务课表后的上课高频/课间省电间隔
YKT_POLL_BASE = 30.0
YKT_POLL_ACTIVE = 15.0
YKT_POLL_IDLE = 120.0
JW_REMIND_CHECK_SEC = 60.0
# 学习通低频兜底轮询默认间隔（秒）
DEFAULT_POLL_INTERVAL = 180
MIN_POLL_INTERVAL = 60
MAX_POLL_INTERVAL = 600
# 当后端 IM 长连接暂时离线时，自动把学习通兜底轮询收紧到 45 秒以内，避免退化成 180 秒漏签
# 学习通轮询（2026-12-10 被封 24 小时后调整）：
# 签到实际都从班级群走 IM 实时推送，轮询只是兜底，不需要高频。
#   IM 在线 → 至少 10 分钟一轮（请求量降 70%）
#   IM 掉线 → 最多 3 分钟一轮（原来是 45 秒，请求量降 75%）
CX_POLL_IM_ONLINE_SEC = 600.0
CX_POLL_IM_OFFLINE_SEC = 180.0
# 刚解封后的冷静期：10 分钟内保持低频，防止解封即刻再被封
CX_UNBLOCK_QUIET_SEC = 600.0
CX_UNBLOCK_QUIET_INTERVAL = 900.0
# IM 连续不可用多久提醒一次（秒）：自动签到完全依赖 IM 推送，断了必须让用户知道
IM_DOWN_NOTIFY_SEC = 300.0
# 跟踪表（_cx_track / _ykt_track）旧活动保留时长（秒）：超期自动淘汰防长驻内存增长
TRACK_TTL_SEC = 86400.0
# 课间条件补盯：连堂课第一节下课后，仅当本地挂着未签且未截止的二维码活动才静默起流
BREAK_QR_LEAD_SEC = 30
BREAK_QR_TAIL_SEC = 60
BREAK_QR_MAX_WATCH_SEC = 720.0
BREAK_QR_NO_STREAM_RETRIES = 28

# AI 自动作答：题目轮询间隔（发现新题）、提交点（限时过去 65%），只自动交客观题。
# 多节课并发拉题，每轮 ≈4 秒，所以间隔可以压到 8 秒。
YKT_Q_POLL_SEC = 8.0
AI_ANSWER_AT = 0.65
AI_ANSWER_TYPES = (1, 2, 4)          # 单选 / 多选 / 判断；填空与主观只提醒
AI_ANSWER_MAX_ATTEMPTS = 3
# 提交点比例随限时递增：60 秒 50%，240 秒 76%，300 秒以上 85%
AI_ANSWER_RATIO_SHORT = 0.50
AI_ANSWER_RATIO_LONG = 0.85
AI_ANSWER_RATIO_RAMP_SEC = 240.0
# 至少给截止留 30 秒；发现延迟扣除后比例不低于 40%
AI_ANSWER_MIN_REMAIN = 30.0
AI_ANSWER_MIN_RATIO = 0.40
# 发现后至少留的准备时间（秒）：有预生成答案 2s，否则按一次 AI 调用估 8s
AI_ANSWER_PREP_SEC = 8.0
AI_ANSWER_CACHE_PREP = 2.0
# 题目提交失败退避：比签到短，短时限题也来得及重试
AI_ANSWER_RETRY = (5.0, 10.0, 20.0)
# 截止后的容错缓冲期（秒）。服务端并不在倒计时归零的瞬间掐死 /problem/answer：
# 只要老师还没点「结束作答 / 生成成绩分析」，接口一直能收（外部实测结论 +
# 2026-12-10 本地抓包一次 200 佐证）。以前 now >= due 就直接放弃，白白错过
# 这段窗口；现在继续尝试到 due + 这个值为止，真收题后服务端回明确错误再停。
AI_ANSWER_GRACE_SEC = 120.0
# 自动提交预告阈值（秒）：距离预计提交超过该秒数时第一时间推预告，否则直接等结果通知防连弹
AI_ANSWER_PRE_NOTIFY_MIN_SEC = 5.0
# 预生成（AI 解析）失败退避：连续失败 3 次后冷却 10 分钟再试，
# 避免断网 / Key 失效时每 120 秒重新排一次队、白烧请求。
# 注意：只作用于「调用 AI」；提交失败仍走 5/10/20 秒三次后转人工。
AI_PREPARE_FAIL_MAX = 3
AI_PREPARE_COOLDOWN_SEC = 600.0
# 教务 SESSION 真实探活间隔（秒）：cached_payload.loggedIn 只看本地时间窗会假在线
JW_PROBE_SEC = 600.0
# 课件里的题（未发布）先让 AI 解析好；每节课最多多久拉一次课件
PRES_REFRESH_SEC = 120.0
AI_ANSWER_CACHE_MAX = 500

# ── 雨课堂动态码猎取（2026-12-14）──────────────────────────────────
# 实测动态码约 5 秒一换。以前 need_scan 只重抓 2 次、每次之间 sleep 1.2s，
# 且单次 grab 内部还有 2×1.2s，一轮就把码等过期了。
# 现在改成「抓一帧 → 验一帧 → 失败立刻抓下一帧」，帧间隔 0.4s，
# 5 秒窗口里至少有 12 次机会。
YKT_QR_HUNT_SEC = 60.0      # 一次猎取最多连试多久
YKT_QR_GRAB_GAP = 0.40      # 帧间隔（秒）


def _now_str(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or time.time()).strftime('%H:%M:%S')


def _event_category(status: str, trigger: str = '', name: str = '', detail: str = '') -> str:
    """把事件分成签到记录与系统提醒，前端据此分组，别让上课/考前提醒冒充签到。"""
    s = str(status or '')
    if s in ('signed', 'already', 'need_action', 'failed', 'answered', 'info'):
        return 'signin'
    tr = str(trigger or '')
    dt = str(detail or '')
    nm = str(name or '')
    if '课表' in tr or '上课' in nm:
        return 'class'
    if '考试' in tr or '考前' in nm:
        return 'exam'
    if 'AI' in tr or '随堂' in tr or '新题' in nm or '新题' in dt or '主观题' in dt or '简答' in dt or '作答' in dt:
        return 'question'
    if '测试' in tr:
        return 'test'
    return 'system'


def _resolve_notice_title(trigger: str, name: str = '', detail: str = '') -> str:
    """根据触发来源与文案精确归类 notice 事件标题（与 Android/桌面端保持一致）。"""
    tr = str(trigger or '')
    nm = str(name or '')
    dt = str(detail or '')
    if '课表' in tr:
        return '上课提醒'
    if '考试' in tr:
        return '考前提醒'
    if '教务' in tr or '教务' in nm:
        return '教务提醒'
    if '测试' in tr:
        return '通知测试'
    if '按课程' in tr or '手动签到' in dt or '仅提醒' in dt:
        return '手动签到提醒'
    if 'AI' in tr or '随堂' in tr or '新题' in nm or '新题' in dt or '主观题' in dt or '简答' in dt or '作答' in dt:
        return '随堂题提醒'
    return '课堂提醒'


def _build_webhook_payload(url: str, title: str, content: str,
                           level: str = 'info') -> tuple[str, dict]:
    """根据常见通知渠道 URL 形态构造对应的 JSON payload。"""
    low = url.lower()
    text = f'{title}\n{content}' if content else title

    if 'oapi.dingtalk.com/robot/send' in low:
        return url, {'msgtype': 'text', 'text': {'content': text}}
    if 'qyapi.weixin.qq.com/cgi-bin/webhook/send' in low:
        return url, {'msgtype': 'text', 'text': {'content': text}}
    if 'open.feishu.cn/open-apis/bot/v2/hook' in low or 'open.larksuite.com' in low:
        return url, {'msg_type': 'text', 'content': {'text': text}}
    if 'sctapi.ftqq.com' in low:
        return url, {'title': title, 'desp': content or title}
    if 'pushplus.plus' in low:
        parsed = urllib.parse.urlsplit(url)
        qs = urllib.parse.parse_qs(parsed.query)
        payload = {'title': title, 'content': content or title}
        tok = (qs.get('token') or [''])[0]
        if tok:
            payload['token'] = tok
        return url, payload
    if 'api.day.app' in low:
        return url, {'title': title, 'body': content or title}

    return url, {
        'title': title,
        'content': content,
        'level': level,
        'source': 'HFUTone',
        'timestamp': int(time.time()),
    }


def send_webhook(url: str, title: str, content: str,
                 level: str = 'info', timeout: float = 8.0) -> tuple[bool, str]:
    """向用户配置的 Webhook 发送文本通知。仅支持 http(s)，失败不抛异常。"""
    u = str(url or '').strip()
    if not u:
        return False, '未配置 Webhook 地址'
    parsed = urllib.parse.urlsplit(u)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return False, 'Webhook 地址必须以 http:// 或 https:// 开头'

    target, payload = _build_webhook_payload(u, title, content, level=level)
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    req = urllib.request.Request(
        target,
        data=body,
        headers={
            'Content-Type': 'application/json; charset=utf-8',
            'User-Agent': 'HFUTone-AutoSign/1.0',
        },
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, 'status', 200)
            if 200 <= status < 300:
                return True, f'HTTP {status}'
            return False, f'HTTP {status}'
    except urllib.error.HTTPError as exc:
        return False, f'HTTP {exc.code}'
    except Exception as exc:                             # noqa: BLE001
        return False, str(exc)[:120]


class AutoSignEngine:
    """学习通（IM 秒签 + 低频轮询）与雨课堂（后台轮询）统一自动签到引擎。"""

    def __init__(
        self,
        get_settings: Callable[[], dict],
        get_cx: Callable[[], object],
        get_ykt: Callable[[], object],
        qr_grabber: Callable[..., dict] | None = None,
        webhook_sender: Callable[..., tuple[bool, str]] = send_webhook,
        clock: Callable[[], float] = time.time,
        rng: Callable[[float, float], float] = random.uniform,
        im_status_fn: Callable[[], dict] | None = None,
        on_location_used: Callable[[dict, dict], None] | None = None,
        is_foreground: Callable[[], bool] | None = None,
        is_online: Callable[[], bool] | None = None,
        get_jw: Callable[[], dict] | None = None,
        get_jw_raw: Callable[[], object] | None = None,
        campus_reachable: Callable[[], bool] | None = None,
        live_qr_watcher: object | None = None,
        on_event: Callable[[dict], None] | None = None,
        live_qr_ready_fn: Callable[[], dict] | None = None,
        cx_identity_fn: Callable[[], tuple[str, int]] | None = None,
        on_im_wake: Callable[[], None] | None = None,
        has_pending_quiz: Callable[[], bool] | None = None,
    ):
        self._get_settings = get_settings
        self._get_cx = get_cx
        self._get_ykt = get_ykt
        self._qr_grabber = qr_grabber
        self._live_qr_watcher = live_qr_watcher
        self._on_event = on_event
        self._live_qr_ready_fn = live_qr_ready_fn
        self._cx_identity_fn = cx_identity_fn
        self._on_im_wake = on_im_wake
        self._has_pending_quiz = has_pending_quiz
        self._webhook_sender = webhook_sender
        self._clock = clock
        self._rng = rng
        self._im_status_fn = im_status_fn
        self._on_location_used = on_location_used
        self._is_foreground = is_foreground
        self._is_online = is_online
        self._get_jw = get_jw
        self._get_jw_raw = get_jw_raw
        self._campus_reachable = campus_reachable
        self._jw_dead_notified = False
        # IM 断线计时：连续不可用超过 5 分钟提醒一次（之后自动签到全靠它）
        self._im_down_since = 0.0
        self._im_down_notified = False
        self._last_im_kick = 0.0
        self._was_sleeping = False
        # 上次「封禁解除」的时间点：用来在解封后 10 分钟内保持低频
        self._last_unblock_at = 0.0
        self._was_blocked = False

        self.lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        # 暂停闸：切换账号时短暂置位，避免引擎拿着旧账号继续发下一次签到。
        # 已经在飞的那一次请求不受影响（它的 identity 已经绑在 Ykt 实例上，
        # 不会串到新账号）。
        self._paused = threading.Event()
        self._im_queue: queue.Queue[tuple[dict, bool]] = queue.Queue(maxsize=256)
        self._started = False

        # 事件环形日志（最新在右，输出时倒序给前端）
        self._events: deque[dict] = deque(maxlen=60)
        self._event_seq = 0
        self._events_path = core.CONFIG_DIR / 'cx-events.jsonl'
        self._events_retention_sec = 30 * 86400
        # 事件落盘/裁剪单独一把锁：IM、轮询、预生成线程可能同时写
        self._file_lock = threading.Lock()

        # 每个活动的去重、冷却与重试状态
        self._cx_track: dict[str, dict] = {}
        self._ykt_track: dict[str, dict] = {}
        # 课间补盯活性确认：按课名缓存课程定位结果（课名→(ts, course|None)），避免每拍都拉课程列表
        self._break_course_memo: dict[str, tuple[float, dict | None]] = {}
        # 随堂题：problemId -> {answered, notified, attempts, next_try, updated_at}
        self._q_track: dict[str, dict] = {}
        # 已发现但还没到 65% 的题：problemId -> {q, row, submit_at}
        self._q_pending: dict[str, dict] = {}
        self._next_q_fire = 0.0
        self._last_q_refresh = 0.0
        # 预生成答案：problemId -> {answer, hash, at, est, confidence}
        self._q_answers: dict[str, dict] = {}
        # 题目对应的课件原图 URL 与相邻页上下文：problemId -> {imageUrl, context, at}
        # 让 AI 自动作答不仅看文字题干，还同时看对应的 PPT 原图和前后页公式/定义。
        self._q_media: dict[str, dict] = {}
        self._q_prepare_q: deque[tuple[str, dict]] = deque()
        self._q_prepare_set: set[str] = set()
        # pid -> {'count': 连续失败次数, 'next_at': 冷却到什么时候}
        # AI 调用失败 3 次后冷却 10 分钟，避免断网/Key 失效时每 120 秒烧一次请求。
        self._prepare_fail: dict[str, dict] = {}
        self._pres_at: dict[str, float] = {}
        self._pres_busy: set[str] = set()

        # 运行统计与时间点
        self._last_cx_poll = 0.0
        self._last_ykt_poll = 0.0
        self._next_cx_poll = 0.0
        self._next_ykt_poll = 0.0
        self._next_q_poll = 0.0
        self._next_jw_probe = 0.0
        self._last_jw_remind = 0.0
        self._jw_reminded: set[str] = set()
        self._jw_reminded_day = ''
        self._last_sched_ctx: dict = {}
        # 课前预盯流：{pre_key: 'signed'|'handoff'|'expired'}
        self._prelive_done: dict[str, str] = {}
        self._prelive_day: str = ''
        # 雨课堂预盯流抓到的二维码缓存：{归一化课程名: (qr_url, ts)}
        self._prelive_last_ykt_qr: dict[str, tuple[str, float]] = {}
        self._stats = {
            'signed': 0,
            'needAction': 0,
            'failed': 0,
            'imTriggered': 0,
        }
        self._load_persisted_events()

    def _load_persisted_events(self) -> None:
        """重启后从 .config/cx-events.jsonl 恢复近 30 天的签到记录。"""
        p = self._events_path
        if not p.is_file():
            return
        cutoff = self._clock() - self._events_retention_sec
        loaded: list[dict] = []
        try:
            for line in p.read_text('utf-8', errors='replace').splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if float(rec.get('ts') or 0) < cutoff:
                    continue
                loaded.append(rec)
        except OSError:
            return
        if not loaded:
            return
        # 收集文件中后续已解决的 (platform, refId)，避免同一活动的旧 need_action 复活
        resolved_keys: set[tuple[str, str]] = set()
        for rec in loaded:
            st = str(rec.get('status') or '')
            ref = str(rec.get('refId') or '').strip()
            pl = str(rec.get('platform') or '').strip()
            if ref and st in ('signed', 'already', 'ended', 'answered'):
                resolved_keys.add((pl, ref))
        with self.lock:
            for rec in loaded[-60:]:
                st = str(rec.get('status') or '')
                pl = str(rec.get('platform') or '').strip()
                ref = str(rec.get('refId') or '').strip()
                if st == 'need_action':
                    # 重启后不复活历史「需人工」红点：
                    # 1) 已有后续已签/结束记录的直接跳过（历史日志只追加不改行）；
                    # 2) 其余历史会话遗留的 need_action 没有实时 item 载荷，降级为历史展示态，
                    #    若签到此刻仍在继续，下一拍实时巡检/IM 会重新生成带实况的 need_action。
                    if ref and (pl, ref) in resolved_keys:
                        continue
                    cat = rec.get('category') or _event_category(
                        st, rec.get('trigger', ''), rec.get('name', ''), rec.get('detail', ''))
                    rec['status'] = 'notice' if cat == 'question' else 'ended'
                    rec['category'] = cat
                self._event_seq += 1
                rec['id'] = self._event_seq
                if not rec.get('category'):
                    rec['category'] = _event_category(
                        rec.get('status', ''), rec.get('trigger', ''),
                        rec.get('name', ''), rec.get('detail', ''))
                self._events.append(rec)
                if rec.get('status') == 'signed':
                    self._stats['signed'] += 1
                elif rec.get('status') == 'failed':
                    self._stats['failed'] += 1
            self._recount_need_action_locked()

    def _persist_event(self, ev: dict) -> None:
        """追加单条签到事件到 .config/cx-events.jsonl（超 400 行时按 30 天窗口裁剪）。"""
        p = self._events_path
        slim = {
            'ts': ev.get('ts'),
            'time': ev.get('time', ''),
            'platform': ev.get('platform', ''),
            'status': ev.get('status', ''),
            'name': ev.get('name', ''),
            'detail': ev.get('detail', ''),
            'trigger': ev.get('trigger', ''),
            'refId': ev.get('refId', ''),
            'category': ev.get('category', ''),
        }
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            with self._file_lock:
                with p.open('a', encoding='utf-8') as f:
                    f.write(json.dumps(slim, ensure_ascii=False) + '\n')
                if p.stat().st_size > 128 * 1024:
                    cutoff = self._clock() - self._events_retention_sec
                    kept = []
                    for line in p.read_text('utf-8', errors='replace').splitlines():
                        try:
                            obj = json.loads(line)
                            if float(obj.get('ts') or 0) >= cutoff:
                                kept.append(line)
                        except ValueError:
                            continue
                    p.write_text('\n'.join(kept[-300:]) + ('\n' if kept else ''), 'utf-8')
        except OSError:
            pass

    # ------------------------------------------------------------ 生命周期

    def start(self) -> None:
        with self.lock:
            if self._started:
                return
            self._started = True
            self._stop.clear()
        threading.Thread(target=self._im_loop, name='autosign-im', daemon=True).start()
        threading.Thread(target=self._poll_loop, name='autosign-poll', daemon=True).start()
        threading.Thread(target=self._prepare_loop, name='autosign-ai-prepare',
                         daemon=True).start()
        core.log('[自动签到] 后端引擎已启动（IM 事件秒签 + 低频轮询兜底）')

    def pause(self) -> None:
        """暂停下一轮签到（不打断已在飞的请求），并停止后台直播盯流防止切号串签。"""
        self._paused.set()
        if self._live_qr_watcher is not None:
            try:
                self._live_qr_watcher.cancel_all()
            except Exception:                            # noqa: BLE001
                pass

    def resume(self) -> None:
        self._paused.clear()

    def _cx_identity_ok(self, account_uid: str) -> bool:
        """多账号下丢弃切号前到达的 IM 事件，避免用旧身份签新活动。"""
        if not account_uid or self._cx_identity_fn is None:
            return True
        try:
            cur_uid = str((self._cx_identity_fn() or ('', 0))[0] or '')
        except Exception:                                # noqa: BLE001
            return True
        return not cur_uid or cur_uid == str(account_uid)

    def reset_cx_state(self) -> None:
        """切学习通账号：暂停引擎、丢掉旧号的活动去重状态与 IM 队列。

        _q_pending 是随堂题待提交队列，与签到身份无关，故意不清。
        """
        self.pause()
        with self.lock:
            self._cx_track.clear()
            # 切学习通账号后新账号在同一窗口可重新预盯
            self._prelive_done.clear()
            self._prelive_last_ykt_qr.clear()
            self._break_course_memo.clear()
        while True:
            try:
                self._im_queue.get_nowait()
            except queue.Empty:
                break
        core.log('[自动签到] 学习通账号已切换：清理旧账号签到状态')

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._live_qr_watcher is not None:
            try:
                self._live_qr_watcher.cancel_all()
            except Exception:                            # noqa: BLE001
                pass
        try:
            self._im_queue.put_nowait(({}, False, ''))
        except queue.Full:
            pass

    def notify_config_changed(self) -> None:
        """设置变更时立刻唤醒轮询线程，让新开关/间隔即时生效。"""
        with self.lock:
            self._next_cx_poll = 0.0
            self._next_ykt_poll = 0.0
            self._next_q_poll = 0.0
        self._wake.set()

    def trigger_now(self, platform: str = 'all') -> dict:
        """手动触发一次即时检查（异步或供 API 同步调用）。"""
        p = (platform or 'all').strip().lower()
        out = {'ok': True, 'cx': None, 'ykt': None}
        if p in ('all', 'cx'):
            out['cx'] = self.poll_cx_once(trigger='手动触发')
        if p in ('all', 'ykt'):
            out['ykt'] = self.poll_ykt_once(trigger='手动触发')
        return out

    def clear_events(self) -> None:
        with self.lock:
            self._events.clear()
            self._recount_need_action_locked()
        try:
            if self._events_path.exists():
                self._events_path.unlink()
        except OSError:
            pass

    def _recount_need_action_locked(self) -> None:
        self._stats['needAction'] = sum(
            1 for ev in self._events if ev.get('status') == 'need_action'
        )

    def record_manual_signin(self, platform: str, ref_id: str, name: str,
                             detail: str = '', trigger: str = '手动签到') -> dict | None:
        """手动签到成功后补记事件；同一天同一活动只计一次。

        自动轮询走 _record，手动单条/批量签到原来只 mark_resolved，战报漏计。
        """
        plat = str(platform or '').strip().lower()
        rid = str(ref_id or '')
        if plat not in ('cx', 'ykt') or not rid:
            return None
        today = datetime.fromtimestamp(self._clock()).strftime('%Y-%m-%d')
        with self.lock:
            for ev in reversed(self._events):
                if (ev.get('platform') == plat
                        and str(ev.get('refId') or '') == rid
                        and ev.get('status') in ('signed', 'already')):
                    try:
                        ev_day = datetime.fromtimestamp(
                            float(ev.get('ts') or 0)).strftime('%Y-%m-%d')
                    except (TypeError, ValueError, OSError):
                        ev_day = ''
                    if ev_day == today:
                        return ev
        return self._record(plat, 'signed', name or rid,
                            detail or '签到成功', trigger=trigger,
                            notify=False, ref_id=rid)

    def record_manual_ykt(self, lesson_id: str, name: str, detail: str = '',
                          trigger: str = '手动签到') -> dict | None:
        return self.record_manual_signin('ykt', lesson_id, name, detail, trigger)

    def _read_persisted_events(self) -> list[dict]:
        """读取持久化事件流（autosign-events.jsonl），忽略损坏行。"""
        out: list[dict] = []
        p = self._events_path
        if p.is_file():
            try:
                for line in p.read_text('utf-8', errors='replace').splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        out.append(obj)
            except OSError:
                pass
        return out

    def backfill_ykt_today(self, lessons) -> int:
        """把今天已签、但没写进事件流的雨课堂课堂补记进战报（跨重启幂等不重复计数）。"""
        added = 0
        now_dt = datetime.fromtimestamp(self._clock())
        prefix = now_dt.strftime('%m-%d')
        today_ymd = now_dt.strftime('%Y-%m-%d')
        # 同时检查持久化事件文件与内存事件，防止重启或清空内存后重复补录导致计数虚高
        existing_ykt_refs: set[str] = set()
        persisted = self._read_persisted_events()
        with self.lock:
            combined = list(persisted) + list(self._events)
        for ev in combined:
            if (ev.get('platform') == 'ykt'
                    and ev.get('status') in ('signed', 'already')):
                ref = str(ev.get('refId') or '').strip()
                if ref:
                    existing_ykt_refs.add(ref)
        for row in lessons or []:
            if not isinstance(row, dict):
                continue
            lid = str(row.get('lessonId') or '').strip()
            if not lid or lid in existing_ykt_refs:
                continue
            checked_at = str(row.get('checkedAt') or '').strip()
            if not (row.get('signinStatus') or checked_at.startswith(prefix)):
                continue
            name = str(row.get('name') or row.get('courseName') or '').strip()
            if not name:
                continue
            ev = self.record_manual_signin('ykt', lid, name, '补录今日已签', trigger='战报补录')
            # 若 checkedAt 含真实签到时刻（如 "12-09 08:05"），保留真实时刻避免早八统计失真
            if ev and len(checked_at) >= 11:
                m_hhmm = re.search(r'(\d{2}:\d{2})', checked_at)
                if m_hhmm:
                    ev['time'] = m_hhmm.group(1) + ':00'
                    ev['day'] = today_ymd
            existing_ykt_refs.add(lid)
            added += 1
        return added

    def mark_resolved(self, platform: str, ref_id: str,
                      detail: str = '已完成签到', count_signed: bool = False,
                      trigger: str = '') -> int:
        """手动签到成功或后续扫描确认已签后，同步将对应「需人工」记录翻为已签并落盘战报。"""
        ref = str(ref_id or '').strip()
        if not ref:
            return 0
        if self._live_qr_watcher is not None and platform in ('cx', 'ykt'):
            try:
                self._live_qr_watcher.cancel(f'{platform}:{ref}')
            except Exception:                            # noqa: BLE001
                pass
        updated = 0
        resolved_name = ''
        resolved_course = ''
        now = self._clock()
        with self.lock:
            track = self._cx_track if platform == 'cx' else self._ykt_track
            st = track.setdefault(ref, {
                'done': False, 'attempts': 0, 'next_try': 0.0, 'notified_need': False,
            })
            was_done = bool(st.get('done'))
            st['done'] = True
            if platform == 'cx':
                _qi = st.get('qr_item') if isinstance(st.get('qr_item'), dict) else {}
                resolved_course = str(_qi.get('courseName') or '')
            else:
                resolved_course = str(st.get('courseName') or st.get('name') or '')
            # 清掉探测状态，杜绝「已签了还在等扫码」的僵尸跟踪
            if platform == 'ykt':
                st['awaiting_scan'] = False
                st['verify_blocked'] = False
                st['next_try'] = 0.0
                st['probe_since'] = 0.0
                st['probed_once'] = False
            for ev in self._events:
                if ev.get('platform') == platform and ev.get('refId') == ref and ev.get('status') == 'need_action':
                    ev['status'] = 'signed'
                    ev['detail'] = detail
                    ev['time'] = _now_str(now)
                    if trigger:
                        ev['trigger'] = trigger
                    resolved_name = resolved_name or str(ev.get('name') or '')
                    ev.pop('item', None)
                    updated += 1
            if count_signed and not was_done:
                self._stats['signed'] += 1
            self._recount_need_action_locked()
            # 同步落盘一条 signed 记录，避免战报读文件时仍只看到旧的 need_action / failed
            persist_rec: dict | None = None
            if updated > 0 and platform in ('cx', 'ykt'):
                ev_name = resolved_name or ref
                persist_rec = {
                    'ts': round(now, 3),
                    'time': _now_str(now),
                    'platform': platform,
                    'status': 'signed',
                    'name': ev_name,
                    'detail': detail,
                    'trigger': trigger or '手动处理',
                    'refId': ref,
                    'category': _event_category('signed', trigger or '手动处理', ev_name, detail),
                }
        if persist_rec is not None:
            self._persist_event(persist_rec)
        if not resolved_course and platform == 'ykt':
            try:
                ykt_st = self._get_ykt()
                with ykt_st.lock:
                    for r in (ykt_st.lessons or []):
                        if str(r.get('lessonId') or '') == ref:
                            resolved_course = str(r.get('name') or r.get('courseName') or '')
                            break
            except Exception:                            # noqa: BLE001
                resolved_course = ''
        # 已签上/已截止后同课程的预盯流/课间补盯没必要继续拉流：取消并标 done，防止窗口内被重启。
        # 但同一门课可能同时挂着多个二维码活动（如普通签到 + 二维码签到），签掉一个不能把
        # 另一个还在等补盯的预盯任务一并取消；只有该课程已无其他待补盯活动时才收尾。
        if resolved_course:
            try:
                if not self._other_break_pending(resolved_course, platform, ref):
                    mark = 'expired' if '结束' in str(detail or '') else 'signed'
                    self._handoff_prelive_for_course(resolved_course, mark=mark)
            except Exception:                            # noqa: BLE001
                pass
        return updated

    def _other_break_pending(self, course_name: str, platform: str, ref: str) -> bool:
        """同课程是否还存在除 ref 之外的待补盯活动（只读判断，不做过期结案等副作用）。"""
        if not course_name:
            return False
        with self.lock:
            for aid_key, tr in self._cx_track.items():
                if tr.get('done') or not tr.get('qr_watch_done'):
                    continue
                if platform == 'cx' and str(aid_key) == ref:
                    continue
                it = tr.get('qr_item')
                if not isinstance(it, dict):
                    continue
                if platform == 'cx' and str(it.get('activeId') or '') == ref:
                    continue
                if not jwschedule.course_names_match(
                        str(it.get('courseName') or ''), course_name):
                    continue
                if self._cx_expired(it):
                    continue
                return True
        try:
            ykt_st = self._get_ykt()
        except Exception:                                # noqa: BLE001
            ykt_st = None
        if ykt_st is not None:
            try:
                with ykt_st.lock:
                    rows = [dict(r) for r in (ykt_st.lessons or [])]
            except Exception:                            # noqa: BLE001
                rows = []
            by_lid = {str(r.get('lessonId') or ''): r for r in rows}
            with self.lock:
                for lid, tr in self._ykt_track.items():
                    if tr.get('done') or not tr.get('awaiting_scan') or tr.get('verify_blocked'):
                        continue
                    if platform == 'ykt' and str(lid) == ref:
                        continue
                    row = by_lid.get(lid)
                    if not row:
                        continue
                    nm = str(row.get('name') or row.get('courseName') or '')
                    if not jwschedule.course_names_match(nm, course_name):
                        continue
                    if row.get('checkedAt') or row.get('signinStatus'):
                        continue
                    return True
        return False

    def sync_cx_signs(self, signs: list[dict]) -> None:
        """扫描结果回来后，把已经签上或已从进行中列表消失的「需人工」记录同步消掉。"""
        live_unsigned: set[str] = set()
        for s in signs or []:
            aid = str(s.get('activeId') or '')
            if not aid:
                continue
            if s.get('signed') or self._cx_expired(s):
                self.mark_resolved('cx', aid, detail='已签到（状态已同步）', count_signed=False)
            else:
                live_unsigned.add(aid)

        with self.lock:
            pending_ids = [
                ev.get('refId') for ev in self._events
                if ev.get('platform') == 'cx'
                and ev.get('status') == 'need_action'
                and ev.get('refId')
                and ev.get('refId') not in live_unsigned
            ]
        if not pending_ids:
            return
        cx_state = self._get_cx()
        signer = getattr(cx_state, 'signer', None)
        api = getattr(signer, 'api', None)
        for aid in set(pending_ids):
            try:
                attend = api.attend_info(aid) if api and hasattr(api, 'attend_info') else {}
                st = int(attend.get('status') or 0)
            except Exception:                            # noqa: BLE001
                st = 0
            if st != 0:
                self.mark_resolved('cx', aid, detail='已完成签到（已同步）', count_signed=True)
            else:
                # 服务端 attend_info 有时回 0（接口延迟、换头），但本地刚签成功过。
                # 这种时候判「签到已结束」就是在打自己的脸，以本地记录为准。
                local = False
                try:
                    local = bool(getattr(signer, 'is_local_signed', lambda _a: False)(aid))
                except Exception:                    # noqa: BLE001
                    local = False
                if local:
                    self.mark_resolved('cx', aid, detail='已完成签到（本地记录）',
                                       count_signed=True)
                else:
                    self.mark_resolved('cx', aid, detail='签到已结束', count_signed=False)

    # ------------------------------------------------------------ 配置与通知

    def _cfg(self) -> dict:
        try:
            return self._get_settings() or {}
        except Exception:                                # noqa: BLE001
            return {}

    def _cx_enabled(self, cfg: dict | None = None) -> bool:
        c = cfg if cfg is not None else self._cfg()
        return bool((c.get('cx') or {}).get('autoSign'))

    def _ykt_enabled(self, cfg: dict | None = None) -> bool:
        c = cfg if cfg is not None else self._cfg()
        return bool((c.get('ykt') or {}).get('autoSign'))

    def _ykt_qr_auto_sign(self, cfg: dict | None = None) -> bool:
        """动态码截到后是否自动 verify+checkin。

        默认 True：旧版行为就是「截到码就试签」，加开关只是让人能关掉
        （比如想保留二维码放大、只用官方 App 扫的姿势）。
        """
        c = cfg if cfg is not None else self._cfg()
        v = (c.get('ykt') or {}).get('qrAutoSign')
        return True if v is None else bool(v)

    def _ykt_scan_free_first(self, cfg: dict | None = None) -> bool:
        """雨课堂签到时是否优先尝试免扫码通道（设置 ykt.scanFreeFirst）。

        实验性开关，默认关：只在显式打开时传给 signin_full，失败会自动回退。
        """
        c = cfg if cfg is not None else self._cfg()
        return bool((c.get('ykt') or {}).get('scanFreeFirst'))

    def _poll_interval(self, cfg: dict | None = None) -> int:
        c = cfg if cfg is not None else self._cfg()
        raw = (c.get('autoSign') or {}).get('pollIntervalSec', DEFAULT_POLL_INTERVAL)
        try:
            val = int(raw)
        except (TypeError, ValueError):
            val = DEFAULT_POLL_INTERVAL
        return max(MIN_POLL_INTERVAL, min(MAX_POLL_INTERVAL, val))

    def _webhook_url(self, cfg: dict | None = None) -> str:
        c = cfg if cfg is not None else self._cfg()
        return str((c.get('autoSign') or {}).get('webhookUrl') or '').strip()

    def _record(self, platform: str, status: str, name: str, detail: str,
                trigger: str = '轮询', notify: bool = False,
                ref_id: str = '', item: dict | None = None,
                extra: dict | None = None) -> dict:
        now = self._clock()
        ref = str(ref_id or '')
        with self.lock:
            self._event_seq += 1
            ev = {
                'id': self._event_seq,
                'ts': int(now),
                'time': _now_str(now),
                'platform': platform,       # 'cx' | 'ykt' | 'system'
                'status': status,           # 'signed' | 'already' | 'need_action' | 'failed' | 'info' | 'notice' | 'answered'
                'category': _event_category(status, trigger, name, detail),
                'name': name,
                'detail': detail,
                'trigger': trigger,
                'refId': ref,
            }
            if isinstance(extra, dict):
                for ek, ev_val in extra.items():
                    if ek not in ev and ev_val is not None:
                        ev[ek] = ev_val
            if status == 'need_action' and isinstance(item, dict):
                ev['item'] = {
                    'activeId': str(item.get('activeId') or ref),
                    'courseId': str(item.get('courseId') or ''),
                    'classId': str(item.get('classId') or ''),
                    'courseName': str(item.get('courseName') or ''),
                    'name': str(item.get('name') or ''),
                    'url': str(item.get('url') or ''),
                    'signType': str(item.get('signType') or 'normal'),
                    'needCaptcha': bool(item.get('needCaptcha')),
                    'needFace': bool(item.get('needFace')),
                    'needPhoto': bool(item.get('needPhoto')),
                    'numberCount': int(item.get('numberCount') or 0),
                    'missing': list(item.get('missing') or []),
                }
            self._events.append(ev)
            if status == 'signed':
                self._stats['signed'] += 1
            elif status == 'failed':
                self._stats['failed'] += 1
            self._recount_need_action_locked()

        self._persist_event(ev)
        core.log(f'[自动签到][{platform}][{trigger}] {name}: {status} - {detail}')
        if self._on_event is not None:
            try:
                self._on_event(ev)
            except Exception:                            # noqa: BLE001
                pass

        if notify:
            url = self._webhook_url()
            if url:
                plat_label = {'cx': '学习通', 'ykt': '雨课堂'}.get(platform, 'HFUTone')
                st_label = {
                    'signed': '签到成功',
                    'need_action': '需要人工介入',
                    'failed': '签到失败',
                    'notice': _resolve_notice_title(trigger, name, detail),
                    'answered': '已自动交题' if platform == 'cx' else 'AI 已作答',
                }.get(status, status)
                title = f'[HFUTone] {plat_label}{st_label}：{name}'
                content = f'触发方式：{trigger}\n详情：{detail}\n时间：{_now_str(now)}'
                # 异步发送 Webhook，避免慢网阻塞签到线程
                threading.Thread(
                    target=self._send_webhook_safe,
                    args=(url, title, content, status),
                    daemon=True,
                ).start()
        return ev

    def _send_webhook_safe(self, url: str, title: str, content: str, level: str) -> None:
        ok, msg = self._webhook_sender(url, title, content, level)
        if not ok:
            core.log(f'[自动签到] Webhook 推送失败：{msg}')

    def test_webhook(self, url: str = '') -> tuple[bool, str]:
        target = str(url or '').strip() or self._webhook_url()
        return self._webhook_sender(
            target,
            '[HFUTone] 自动签到推送测试',
            f'如果你看到这条消息，说明 Webhook 推送已连通（{_now_str(self._clock())}）。',
            'info',
        )

    def emit_test_notice(self, mode: str = 'all') -> dict:
        """发送一条本地测试提醒，用于立即检验常驻守护、悬浮窗、系统横幅与桌面托盘。"""
        m = str(mode or 'all').strip().lower()
        if m not in ('all', 'banner', 'overlay'):
            m = 'all'
        detail_map = {
            'banner': '系统横幅测试：请确认通知栏顶部弹出横幅并有震动/声音提示',
            'overlay': '悬浮窗测试：请确认屏幕顶部弹出灵动岛悬浮横幅（支持上滑关闭）',
            'all': '如果你看到这条提示，说明常驻守护、顶部悬浮窗、系统横幅/托盘与页面提醒均已连通',
        }
        return self._record(
            'system',
            'notice',
            '本地通知测试',
            detail_map[m],
            trigger='通知测试',
            notify=False,
            ref_id=f'test:{m}:{int(self._clock())}',
            extra={'notifyMode': m},
        )

    # ------------------------------------------------------------ IM 事件入口

    def on_im_events(self, items: list[dict], realtime: bool = True,
                     account_uid: str = '') -> int:
        """收到后端环信上报的群聊签到活动后立刻入队，由秒签线程处理。"""
        if not items or not self._cx_enabled():
            return 0
        if not self._cx_identity_ok(account_uid):
            core.log(f'[自动签到] 丢弃切号前的 IM 事件（来源 {account_uid}）')
            return 0
        cx_state = self._get_cx()
        if not getattr(cx_state, 'logged_in', False):
            return 0

        queued = 0
        for raw in items:
            if not isinstance(raw, dict):
                continue
            aid = str(raw.get('activeId') or raw.get('aid') or '').strip()
            if not aid:
                continue
            with self.lock:
                st = self._cx_track.get(aid)
                if st and st.get('done'):
                    continue
            try:
                self._im_queue.put_nowait((dict(raw), bool(realtime), str(account_uid or '')))
                queued += 1
            except queue.Full:
                core.log('[自动签到] IM 事件队列已满，丢弃冗余事件')
                break
        return queued

    def _im_loop(self) -> None:
        while not self._stop.is_set():
            try:
                item = self._im_queue.get(timeout=1.0)
            except queue.Empty:
                continue
            raw, realtime, account_uid = (tuple(item) + ('',))[:3] if isinstance(item, tuple) else (item, True, '')
            if self._stop.is_set() or not raw:
                continue
            try:
                self.process_im_item(raw, realtime=realtime, account_uid=account_uid)
            except Exception as exc:                     # noqa: BLE001
                core.log(f'[自动签到] IM 秒签异常：{exc}')

    def process_im_item(self, raw: dict, realtime: bool = True,
                        account_uid: str = '') -> dict | None:
        """定向解析并签掉单条 IM 推送过来的学习通签到活动（无需全量扫 27 门课）。"""
        if not self._cx_enabled() or not self._cx_identity_ok(account_uid):
            return None
        cx_state = self._get_cx()
        if not getattr(cx_state, 'logged_in', False):
            return None

        aid = str(raw.get('activeId') or raw.get('aid') or '').strip()
        if not aid:
            return None

        msg_time = int(raw.get('msgTime') or 0)
        if 0 < msg_time < 10_000_000_000:
            msg_time *= 1000
        # 漫游补扫只处理 2 小时内的历史签到，彻底屏蔽几天/几周前班级群旧通知
        if (not realtime) and msg_time > 0:
            if (self._clock() * 1000 - msg_time) > 2 * 3600 * 1000:
                return None

        signer = cx_state.signer
        cx_state.sync_location()

        course = {
            'courseId': str(raw.get('courseId') or ''),
            'classId': str(raw.get('classId') or ''),
            'cpi': '',
            'name': str(raw.get('courseName') or ''),
        }
        act = {
            'activeId': aid,
            'name': str(raw.get('title') or raw.get('atypeName') or '签到'),
            'desc': str(raw.get('atypeName') or ''),
            'url': str(raw.get('url') or ''),
            'startTime': 0,
            'endTime': 0,
            'signType': '',
            'status': 0,
            'msgTime': msg_time,
        }

        try:
            item = signer._describe(course, act)
        except Exception as exc:                         # noqa: BLE001
            core.log(f'[自动签到] IM 活动 {aid} 预检失败：{exc}')
            return None

        # 补齐 courseId（有些群聊卡片只在 active_info 里给）
        if not item.get('courseId'):
            try:
                info = signer.api.active_info(aid)
                if info.get('courseId'):
                    item['courseId'] = str(info.get('courseId'))
                if not item.get('url') and info.get('url'):
                    item['url'] = str(info.get('url'))
            except Exception as exc:                       # noqa: BLE001
                core.log(f'[自动签到] IM 活动 {aid} 补齐 active_info 失败：{exc}')

        if not self._cx_identity_ok(account_uid):
            return None

        # 漫游翻出来的历史签到：若已结束、已签或未能拿到服务端 active_info 确认存活，
        # 不写入 _last_signs 也不触发签到，避免大量失效历史签到灌屏。
        if not realtime:
            if item.get('ended') or item.get('signed') or not item.get('infoOk', True):
                return None

        if hasattr(signer, 'upsert_im_sign'):
            signer.upsert_im_sign(item)

        trigger = 'IM秒签' if realtime else 'IM漫游'
        if realtime:
            with self.lock:
                self._stats['imTriggered'] += 1
        res = self._handle_cx_item(item, trigger=trigger, allow_notify_need=realtime)
        if (isinstance(res, dict)
                and res.get('status') in ('signed', 'already')
                and self._cx_identity_ok(account_uid)
                and hasattr(signer, 'mark_signed')):
            signer.mark_signed(item)
        return res

    # ------------------------------------------------------------ 学习通单条处理

    def _cx_expired(self, item: dict) -> bool:
        end_ts = int(item.get('endTime') or 0)
        return bool(end_ts) and self._clock() * 1000 > end_ts

    def _schedule_course_rescan(self, item: dict) -> None:
        """签到失败后，只重扫失败的那一门课（后台线程，60 秒防抖）。"""
        aid = str(item.get('activeId') or '')
        cid = str(item.get('courseId') or '')
        cls = str(item.get('classId') or '')
        if not (aid and cid and cls):
            return
        now = self._clock()
        with self.lock:
            tr = self._cx_track.setdefault(aid, {})
            if now - float(tr.get('rescan_at') or 0.0) < 60.0:
                return                       # 60 秒内不重复重扫，避免打转
            tr['rescan_at'] = now
        threading.Thread(target=self._rescan_course_once, args=(dict(item),),
                         name='cx-rescan', daemon=True).start()

    def _rescan_course_once(self, item: dict) -> None:
        """只问一门课有没有变化；活动还在且可自动就重新走一遍处理。"""
        aid = str(item.get('activeId') or '')
        course = {
            'courseId': str(item.get('courseId') or ''),
            'classId': str(item.get('classId') or ''),
            'cpi': str(item.get('cpi') or ''),
            'name': str(item.get('courseName') or ''),
        }
        try:
            cx = self._get_cx()
            items = cx.signer.rescan_course(course)
        except Exception as exc:                     # noqa: BLE001
            core.log(f'[自动签到] 失败重扫课程异常：{exc}')
            return
        for fresh in items or []:
            if str(fresh.get('activeId') or '') != aid:
                continue
            if fresh.get('signed') or not fresh.get('canAuto'):
                return                     # 已签上 / 仍需人工，没得重试
            # 重扫看到活动有变化（enc 更新 / 重新发起）：清掉退避计时，
            # 否则 _handle_cx_item 会因 now < next_try 直接返回 cooldown，
            # 这次重扫等于白跑。attempts 保留，避免无限重试。
            with self.lock:
                tr = self._cx_track.setdefault(aid, {})
                tr['next_try'] = 0.0
            core.log(f'[自动签到] {course.get("name")} 重扫到活动变化，重试一次')
            try:
                self._handle_cx_item(fresh, trigger='失败重扫', allow_notify_need=False)
            except Exception as exc:                 # noqa: BLE001
                core.log(f'[自动签到] 失败重扫重试异常：{exc}')
            return

    def _handle_cx_item(self, item: dict, trigger: str,
                        allow_notify_need: bool = True) -> dict | None:
        aid = str(item.get('activeId') or '')
        if not aid:
            return None
        label = (f"{item.get('courseName') or '学习通'} · {item.get('name') or '签到'}").strip(' ·')

        if item.get('signed'):
            self.mark_resolved('cx', aid, detail='已签到（状态已同步）', count_signed=True)
            cname = str(item.get('courseName') or '')
            if cname and not self._other_break_pending(cname, 'cx', aid):
                self._handoff_prelive_for_course(cname, mark='signed')
            return {'status': 'already', 'activeId': aid}

        if self._cx_expired(item):
            self.mark_resolved('cx', aid, detail='签到已结束', count_signed=False)
            return {'status': 'expired', 'activeId': aid}

        now = self._clock()
        with self.lock:
            tr = self._cx_track.setdefault(aid, {
                'done': False, 'attempts': 0, 'next_try': 0.0,
                'notified_need': False, 'updated_at': now,
            })
            tr['updated_at'] = now
            if tr['done']:
                return {'status': 'already', 'activeId': aid}
            if tr['next_try'] and now < tr['next_try']:
                return {'status': 'cooldown', 'activeId': aid}
            if tr['attempts'] >= MAX_ATTEMPTS:
                return {'status': 'exhausted', 'activeId': aid}

        # 若该课程被显式设为「仅提醒（手动签到）」，优先立即提醒，不再白跑直播截码或延迟等待
        rule = self._course_rule(item)
        rmode = str(rule.get('mode') or 'instant')
        if rmode == 'manual':
            why = '已设该课仅提醒（手动签到）'
            should_notify = False
            with self.lock:
                tr = self._cx_track[aid]
                tr['attempts'] = MAX_ATTEMPTS
                if not tr.get('notified_need') and allow_notify_need:
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                self._record('cx', 'need_action', label, why, trigger=trigger,
                             notify=True, ref_id=aid, item=item)
            return {'status': 'need_action', 'activeId': aid, 'detail': why}

        # 二维码签到且无验证码/人脸限制时，自动从正在播的 PPT 直播流截码并直接对当前活动使用
        qr_enc = ''
        qr_code = ''
        qr_grab_tried = False
        qr_retryable = False
        qr_grab_note = ''
        # 校园网门控：直播截码只在校园网可达时进行（校外/断网不发无意义请求）
        campus_ok = True
        if self._campus_reachable is not None:
            try:
                campus_ok = bool(self._campus_reachable())
            except Exception:                        # noqa: BLE001
                campus_ok = True
        auto_live_qr = ((self._get_settings() or {}).get('cx') or {}).get('autoLiveQr', True) is not False
        is_auto_qr_candidate = (
            not item.get('canAuto')
            and str(item.get('signType') or '') == 'qrcode'
            and not item.get('needCaptcha')
            and not item.get('needFace')
            and auto_live_qr
        )
        # 异步长连接盯流模式：不阻塞主轮询，默认盯到活动结束或 5 分钟，换码自动重提；
        # 保留同步 _qr_grabber 兜底路径以兼容未注入 watcher 的场景与既有单测。
        if is_auto_qr_candidate and self._live_qr_watcher is not None and campus_ok:
            watch_key = f'cx:{aid}'
            with self.lock:
                already_done_watch = bool(self._cx_track.get(aid, {}).get('qr_watch_done'))
            if self._live_qr_watcher.is_watching(watch_key):
                return {'status': 'qr_watching', 'activeId': aid}
            if not already_done_watch or trigger == '手动触发':
                started = self._start_cx_live_qr_watch(
                    item, aid=aid, label=label, trigger=trigger,
                    allow_notify_need=allow_notify_need, now=now,
                )
                if started:
                    return {'status': 'qr_watching', 'activeId': aid}

        if is_auto_qr_candidate and self._live_qr_watcher is None and self._qr_grabber is not None and campus_ok:
            qr_grab_tried = True
            try:
                import yktqr
                grab = self._qr_grabber(
                    tries=3,
                    hosts=yktqr.CX_HOSTS,
                    label='学习通',
                    course_name=str(item.get('courseName') or ''),
                )
                if grab and grab.get('ok') and grab.get('urls'):
                    cx_st_tmp = self._get_cx()
                    qr_data, qr_err = cx_st_tmp.signer.parse_qr(grab['urls'][0])
                    # 纯离线字符串比对 id，零网络请求，不触碰服务端/老师端，避免串课误签
                    aid_in_qr = str((qr_data or {}).get('activeId') or '')
                    if not qr_err and qr_data and qr_data.get('enc') and (not aid_in_qr or aid_in_qr == aid):
                        qr_enc = str(qr_data.get('enc') or '')
                        qr_code = str(qr_data.get('code') or '')
                    else:
                        qr_retryable = True
                elif isinstance(grab, dict):
                    qr_retryable = bool(grab.get('retryable'))
                    qr_grab_note = str(grab.get('note') or '')
            except Exception as exc:                       # noqa: BLE001
                core.log(f'[自动签到] 学习通直播截码异常：{exc}')
        elif is_auto_qr_candidate and not campus_ok:
            qr_grab_note = '校外网络：截码需要校园网或 VPN'

        # HLS 直播流有 6~15 秒切片缓冲：若教室在播但首轮未出现二维码，先静默隔 6 秒再追截最多 2 轮，
        # 避免还没等到二维码画面就过早弹出「需人工」打扰用户。
        if qr_grab_tried and not qr_enc and qr_retryable:
            end_ms = int(item.get('endTime') or 0)
            retry_gap = 6.0
            retry_max = 2
            scheduled_retry = 0
            with self.lock:
                tr = self._cx_track[aid]
                cur_retries = int(tr.get('qr_retries') or 0)
                if cur_retries < retry_max and (end_ms <= 0 or (now + retry_gap) * 1000 < end_ms):
                    scheduled_retry = cur_retries + 1
                    target = now + retry_gap
                    tr['qr_retries'] = scheduled_retry
                    tr['qr_retry_until'] = target
                    tr['qr_retry_item'] = dict(item)
                    tr['qr_retry_notify'] = bool(allow_notify_need)
                    tr['next_try'] = target
            if scheduled_retry:
                self._wake.set()
                core.log(f'[自动签到] {label} 直播画面暂未出现二维码，'
                         f'{int(retry_gap)} 秒后静默重试（{scheduled_retry}/{retry_max}）')
                return {'status': 'qr_retry', 'activeId': aid, 'retry': scheduled_retry}

        if qr_grab_tried:
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is not None:
                    tr.pop('qr_retry_item', None)
                    tr.pop('qr_retry_until', None)
                    tr.pop('qr_retry_notify', None)

        # 需要验证码或手势/签到码/二维码/坐标：绝不绕过，通知用户人工在界面完成
        if not item.get('canAuto') and not qr_enc:
            missing = list(item.get('missing') or [])
            if item.get('needCaptcha') and '验证码' not in missing:
                missing.append('验证码')
            why = '需人工完成：' + (' / '.join(missing) if missing else '不支持全自动')
            # 仅二维码自动截码候选才附带直播/校外说明，绝不污染手势/签到码/位置等非二维码签到
            if is_auto_qr_candidate and qr_grab_note:
                why += f'（{qr_grab_note}）'
            should_notify = False
            with self.lock:
                tr = self._cx_track[aid]
                if not tr.get('notified_need') and allow_notify_need:
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                self._record('cx', 'need_action', label, why, trigger=trigger,
                             notify=True, ref_id=aid, item=item)
            return {'status': 'need_action', 'activeId': aid, 'detail': why}

        # 按课程延迟策略（instant / delay），未配置默认立即自动签

        if rmode == 'delay':
            delay_sec = int(rule.get('delaySec') or 0)
            if delay_sec > 0:
                with self.lock:
                    tr = self._cx_track[aid]
                    due = float(tr.get('delayed_until') or 0.0)
                    if due <= 0.0:
                        jittered = float(delay_sec) * self._rng(0.85, 1.15)
                        target = now + jittered
                        end_ms = int(item.get('endTime') or 0)
                        if end_ms > 0:
                            # 距截止不足 25 秒时绝不因延迟错过签到，提前执行
                            target = min(target, end_ms / 1000.0 - 25.0)
                        if target > now + 3.0:
                            tr['delayed_until'] = target
                            tr['next_try'] = target
                            tr['delayed_item'] = dict(item)
                            wait_s = int(max(1, round(target - now)))
                            self._wake.set()
                            self._record('cx', 'info', label,
                                         f'已设延迟，约 {wait_s} 秒后自动签到',
                                         trigger=trigger, notify=False, ref_id=aid)
                            return {'status': 'delayed', 'activeId': aid,
                                    'delaySec': wait_s}
                    elif now < due:
                        tr['delayed_item'] = dict(item)
                        return {'status': 'delayed', 'activeId': aid,
                                'delaySec': int(max(1, round(due - now)))}
                    else:
                        tr.pop('delayed_item', None)

        # 全自动类型（普通 / 已配坐标的位置签到，且无验证码）
        cx_state = self._get_cx()
        cx_state.sync_location()
        # 第一层：这门课签过的坐标直接用
        one = {}
        try:
            mem = ((self._get_settings() or {}).get('cx') or {}).get('locationMemory') or {}
            one = mem.get(str(item.get('courseId') or '')) or {}
        except Exception:                                # noqa: BLE001
            one = {}
        try:
            res = cx_state.signer.sign(
                item,
                enc=qr_enc,
                code=qr_code,
                address=str(one.get('address') or ''),
                lat=one.get('lat'), lng=one.get('lng'),
                trigger='auto')
        except Exception as exc:                         # noqa: BLE001
            res = {'ok': False, 'status': 'failed', 'detail': str(exc)[:120], 'needs': []}

        if res.get('ok'):
            # 后台自动签成功时同步把 usedLocation 写回课程位置记忆，不再只靠前端手动签才记
            used_loc = res.get('usedLocation')
            if (self._on_location_used is not None
                    and isinstance(used_loc, dict)
                    and used_loc.get('lat') is not None
                    and used_loc.get('lng') is not None):
                try:
                    self._on_location_used(item, used_loc)
                except Exception:                        # noqa: BLE001
                    pass
            self.mark_resolved('cx', aid, detail=res.get('detail') or '签到成功', count_signed=False)
            self._record('cx', 'signed', label, res.get('detail') or '签到成功',
                         trigger=trigger, notify=True, ref_id=aid)
            return {'status': 'signed', 'activeId': aid, 'detail': res.get('detail') or ''}

        # 服务端动态要求验证码或额外输入：立即停止重试，通知人工处理（不绕过）
        needs = list(res.get('needs') or [])
        if res.get('status') == 'need' or needs:
            why = '需人工完成：' + (' / '.join(needs) if needs else (res.get('detail') or '验证'))
            should_notify = False
            with self.lock:
                tr = self._cx_track[aid]
                tr['attempts'] = MAX_ATTEMPTS   # 不再自动重打
                if not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                item_snap = dict(item)
                if '验证码' in needs:
                    item_snap['needCaptcha'] = True
                self._record('cx', 'need_action', label, why, trigger=trigger,
                             notify=True, ref_id=aid, item=item_snap)
            return {'status': 'need_action', 'activeId': aid, 'detail': why}

        # 普通失败：退避重试
        with self.lock:
            tr = self._cx_track[aid]
            tr['attempts'] += 1
            idx = min(tr['attempts'] - 1, len(RETRY_BACKOFF) - 1)
            tr['next_try'] = now + RETRY_BACKOFF[idx]
            exhausted = tr['attempts'] >= MAX_ATTEMPTS
        # 失败后立即重扫这一门课（只 1~2 个请求，不扫全部课程）：
        # 老师可能重新发起了活动或换了 enc，重扫能拿到最新状态。
        if not exhausted:
            self._schedule_course_rescan(item)
        detail = res.get('detail') or '签到失败'
        self._record('cx', 'failed', label, detail, trigger=trigger,
                     notify=exhausted, ref_id=aid)
        return {'status': 'failed', 'activeId': aid, 'detail': detail}

    @staticmethod
    def _classify_qr_platform(url: str) -> str:
        """纯离线判断二维码归属平台，仅用于分流；最终仍以 parse_qr/signin_full 校验为准。"""
        low = str(url or '').lower()
        if any(h in low for h in ('chaoxing.com', 'mobilelearn', 'widget/sign', 'activeid=')):
            return 'cx'
        if any(h in low for h in ('yuketang.cn', 'yuketang.com', 'changjiang', 'pro.yuketang')):
            return 'ykt'
        return ''

    @staticmethod
    def _map_cx_qr_result(res: dict) -> dict:
        """学习通 sign() 结果 → LiveQrWatcher sign_fn 协议（正式/预盯流共用）。"""
        res = res if isinstance(res, dict) else {}
        if res.get('ok'):
            return {'done': True, 'signed': True, 'status': 'signed',
                    'detail': res.get('detail') or '从 PPT 直播画面识别二维码签到成功',
                    'raw': res}
        needs = list(res.get('needs') or [])
        if res.get('status') == 'need' or needs:
            why = '需人工完成：' + (' / '.join(needs) if needs else (res.get('detail') or '验证'))
            return {'done': True, 'signed': False, 'status': 'need', 'detail': why, 'raw': res}
        return {'done': False, 'detail': str(res.get('detail') or '签到失败'), 'raw': res}

    @staticmethod
    def _map_ykt_qr_result(res: dict) -> dict:
        """雨课堂 signin_full() 结果 → LiveQrWatcher sign_fn 协议（正式/预盯流共用）。"""
        res = res if isinstance(res, dict) else {}
        st = str(res.get('status') or '')
        code = res.get('code')
        if st in ('checked', 'already'):
            return {'done': True, 'signed': True, 'status': st,
                    'detail': str(res.get('detail') or '从 PPT 直播画面动态码签到成功'),
                    'raw': res}
        if st == 'ended' or res.get('needUpgrade') or code in (50000, 50005, 50026):
            return {'done': True, 'signed': False,
                    'status': 'ended' if st == 'ended' else 'blocked',
                    'detail': str(res.get('detail') or st), 'raw': res}
        return {'done': False, 'detail': str(res.get('detail') or st), 'raw': res}

    def _sign_cx_qr_item(self, item: dict, qr_data: dict) -> dict:
        cx_st = self._get_cx()
        try:
            mem = ((self._get_settings() or {}).get('cx') or {}).get('locationMemory') or {}
            one = mem.get(str(item.get('courseId') or '')) or {}
        except Exception:                                    # noqa: BLE001
            one = {}
        res = cx_st.signer.sign(
            item,
            enc=str(qr_data.get('enc') or ''),
            code=str(qr_data.get('code') or ''),
            address=str(one.get('address') or ''),
            lat=one.get('lat'),
            lng=one.get('lng'),
            trigger='auto',
        )
        return self._map_cx_qr_result(res)

    # ------------------------------------------------------------ 课前预盯流

    def _prelive_platforms(self, cfg: dict, cx_on: bool, ykt_on: bool) -> tuple[bool, bool]:
        """当前可用的预盯流平台（已登录 + 开关开启 + 学习通未封禁）。"""
        cx_ok = False
        ykt_ok = False
        if cx_on and ((cfg.get('cx') or {}).get('autoLiveQr', True) is not False):
            try:
                cx_st = self._get_cx()
                if getattr(cx_st, 'logged_in', False):
                    bpath = getattr(getattr(cx_st.signer, 'api', None), 'block_path', None)
                    cx_ok = not cxapi.blocked_until(bpath)
            except Exception:                                # noqa: BLE001
                cx_ok = False
        if ykt_on and self._ykt_qr_auto_sign(cfg):
            try:
                ykt_ok = bool(getattr(self._get_ykt(), 'logged_in', False))
            except Exception:                                # noqa: BLE001
                ykt_ok = False
        return cx_ok, ykt_ok

    def _find_cx_course(self, cx_st, course_name: str) -> dict | None:
        if not course_name:
            return None
        courses: list[dict] = []
        try:
            courses = list(cx_st.signer.cached_courses() or [])
        except Exception:                                    # noqa: BLE001
            courses = []
        if not courses:
            try:
                courses = list(cx_st.signer.api.courses(include_rest=True) or [])
            except Exception:                                # noqa: BLE001
                courses = []
        for c in courses:
            if not isinstance(c, dict):
                continue
            if jwschedule.course_names_match(str(c.get('name') or ''), course_name):
                return c
        return None

    def _has_official_watch_for_course(self, course_name: str) -> bool:
        watcher = self._live_qr_watcher
        if watcher is None or not course_name:
            return False
        try:
            snap = watcher.snapshot() or {}
        except Exception:                                    # noqa: BLE001
            return False
        for k, info in (snap.get('tasks') or {}).items():
            if str(k or '').startswith('pre:'):
                continue
            if jwschedule.course_names_match(str((info or {}).get('course') or ''), course_name):
                return True
        return False

    def _release_prelive_for_course(self, course_name: str) -> list[str]:
        """取消同课程正在跑的 pre:* 任务，返回被取消的 key（暂不标 done）。"""
        watcher = self._live_qr_watcher
        if watcher is None or not course_name:
            return []
        try:
            snap = watcher.snapshot() or {}
        except Exception:                                    # noqa: BLE001
            return []
        released: list[str] = []
        for k, info in (snap.get('tasks') or {}).items():
            ks = str(k or '')
            if not ks.startswith('pre:'):
                continue
            if jwschedule.course_names_match(str((info or {}).get('course') or ''), course_name):
                if watcher.cancel(ks):
                    released.append(ks)
        return released

    def _mark_prelive_done(self, keys: list[str], mark: str) -> None:
        if not keys:
            return
        with self.lock:
            for k in keys:
                self._prelive_done[str(k)] = str(mark)

    def _handoff_prelive_for_course(self, course_name: str, mark: str = 'handoff') -> list[str]:
        released = self._release_prelive_for_course(course_name)
        self._mark_prelive_done(released, mark)
        return released

    def _cancel_prelive_tasks(self, kind: str = 'all') -> None:
        """取消预盯流任务：kind='pre' 仅课前预盯，'brk' 仅课间补盯，'all' 全部。"""
        watcher = self._live_qr_watcher
        if watcher is None:
            return
        try:
            snap = watcher.snapshot() or {}
        except Exception:                                    # noqa: BLE001
            return
        for k in list((snap.get('tasks') or {}).keys()):
            ks = str(k or '')
            if not ks.startswith('pre:'):
                continue
            is_brk = ':brk' in ks
            if kind == 'pre' and is_brk:
                continue
            if kind == 'brk' and not is_brk:
                continue
            try:
                watcher.cancel(ks)
            except Exception:                                # noqa: BLE001
                pass

    def _cancel_all_prelive(self) -> None:
        self._cancel_prelive_tasks('all')

    def _break_qr_watch_on(self, cfg: dict | None = None) -> bool:
        c = cfg if cfg is not None else self._cfg()
        return (c.get('autoSign') or {}).get('breakQrWatch') is not False

    def _break_pending_local(self, course_name: str) -> tuple[list[dict], list[dict]]:
        """本地挂着「未签且未截止」的二维码活动：学习通 qr_watch_done 未 done，雨课堂 awaiting_scan 未 done。"""
        cx_items: list[dict] = []
        ykt_items: list[dict] = []
        expired_aids: list[str] = []
        if not course_name:
            return cx_items, ykt_items
        with self.lock:
            for aid_key, tr in self._cx_track.items():
                if tr.get('done') or not tr.get('qr_watch_done'):
                    continue
                it = tr.get('qr_item')
                if not isinstance(it, dict):
                    continue
                if not jwschedule.course_names_match(
                        str(it.get('courseName') or ''), course_name):
                    continue
                if self._cx_expired(it):
                    tr['done'] = True
                    tr['qr_watch_done'] = False
                    expired_aids.append(str(it.get('activeId') or aid_key))
                    continue
                cx_items.append(dict(it))
        # 过期活动走统一结案：历史 need_action 翻成「签到已结束」，不再挂在「需人工」
        for _aid in expired_aids:
            if _aid:
                try:
                    self.mark_resolved('cx', _aid, detail='签到已结束', count_signed=False)
                except Exception:                            # noqa: BLE001
                    pass
        try:
            ykt_st = self._get_ykt()
        except Exception:                                    # noqa: BLE001
            ykt_st = None
        if ykt_st is not None:
            try:
                with ykt_st.lock:
                    rows = [dict(r) for r in (ykt_st.lessons or [])]
            except Exception:                                # noqa: BLE001
                rows = []
            by_lid = {str(r.get('lessonId') or ''): r for r in rows}
            with self.lock:
                for lid, tr in self._ykt_track.items():
                    if tr.get('done') or not tr.get('awaiting_scan') or tr.get('verify_blocked'):
                        continue
                    row = by_lid.get(lid)
                    if not row:
                        continue
                    nm = str(row.get('name') or row.get('courseName') or '')
                    if not jwschedule.course_names_match(nm, course_name):
                        continue
                    if row.get('checkedAt') or row.get('signinStatus'):
                        continue
                    ykt_items.append({
                        'lid': lid,
                        'classroomId': str(row.get('classroomId') or ''),
                        'name': nm,
                    })
        return cx_items, ykt_items

    def _cx_course_for_item(self, cx_st, item: dict, course_name: str) -> dict | None:
        """优先用活动快照自带的 courseId/classId/cpi 定位课程，缺失再按课名兜底查找。"""
        cid = str(item.get('courseId') or '').strip()
        cls = str(item.get('classId') or '').strip()
        cpi = str(item.get('cpi') or '').strip()
        cname = str(item.get('courseName') or course_name or '')
        if cid and cls and cpi:
            return {'courseId': cid, 'classId': cls, 'cpi': cpi, 'name': cname}
        course = self._find_cx_course(cx_st, course_name)
        if course is not None:
            return course
        if cid and cls:
            return {'courseId': cid, 'classId': cls, 'cpi': cpi, 'name': cname}
        return None

    def _break_course_lookup(self, cx_st, item: dict, course_name: str,
                             now: float) -> dict | None:
        """课间活性确认用的课程定位，结果缓存 60s，避免窗口内每拍都打一次课程列表接口。"""
        key = str(course_name or '')
        hit = self._break_course_memo.get(key)
        if hit is not None and now - hit[0] < 60.0:
            return hit[1]
        course = self._cx_course_for_item(cx_st, item, course_name)
        self._break_course_memo[key] = (now, course)
        return course

    def _confirm_break_pending(self, course_name: str, now: float,
                               cx_ok: bool, ykt_ok: bool) -> tuple[list[dict], list[dict]]:
        """课间起流前的活性确认：学习通轻量查在播列表，已签/已结束直接结案不拉流。

        关键区分（2026-12-17 代码评审修复）：
          - `live_active_ids` 异常返回 None：视为「本轮无法确认」，不标 done、不拉流，下一拍重试，
            绝不把一次网络抖动当成活动已消失而永久放弃课间补盯；
          - 活动确实不在进行中列表：查 `attend_info` 区分「已签到」和「已结束」，
            走 `mark_resolved` 把历史 need_action 翻成已签/已结束，不留僵尸「需人工」。
        """
        cx_items, ykt_items = self._break_pending_local(course_name)
        if not cx_ok:
            cx_items = []
        if not ykt_ok:
            ykt_items = []
        if not cx_items:
            return [], ykt_items
        try:
            cx_st = self._get_cx()
            if not getattr(cx_st, 'logged_in', False):
                return [], ykt_items
            api = getattr(getattr(cx_st, 'signer', None), 'api', None)
            if cxapi.blocked_until(getattr(api, 'block_path', None)):
                return [], ykt_items
        except Exception as exc:                             # noqa: BLE001
            core.log(f'[课间补盯] {course_name} 活性确认异常：{exc}')
            return [], ykt_items
        alive_cx: list[dict] = []
        # 同一拍内同班多个活动共用一次在播列表查询，避免重复打接口
        live_memo: dict[tuple[str, str], set | None] = {}
        live_warned: set[tuple[str, str]] = set()
        for it in cx_items:
            aid = str(it.get('activeId') or '')
            if not aid:
                continue
            try:
                course = self._break_course_lookup(cx_st, it, course_name, now)
                if course is None:
                    continue
                ckey = (str(course.get('courseId') or ''), str(course.get('classId') or ''))
                if ckey in live_memo:
                    live = live_memo[ckey]
                else:
                    live = None
                    if api is not None and hasattr(api, 'live_active_ids'):
                        try:
                            live = api.live_active_ids(ckey[0], ckey[1])
                        except Exception:                        # noqa: BLE001
                            live = None
                    live_memo[ckey] = live
                if live is None:
                    # 无法确认（网络/接口异常）：本轮不标 done 不拉流，下一拍再试
                    if ckey not in live_warned:
                        live_warned.add(ckey)
                        core.log(f'[课间补盯] {course_name} 在播列表查询失败，本轮不确认，下一拍重试')
                    continue
                if aid not in live:
                    # 不在进行中列表：必须拿到明确的签到状态才结案；接口异常/空回包视为
                    # 「本轮无法确认」，不能把一次查询失败当成活动已结束而永久放弃补盯
                    att = None
                    if api is not None and hasattr(api, 'attend_info'):
                        try:
                            att = api.attend_info(aid)
                        except Exception as exc:                 # noqa: BLE001
                            core.log(f'[课间补盯] {course_name} 签到状态查询异常：{exc}')
                            att = None
                    if (not isinstance(att, dict)
                            or att.get('status') in (None, '')):
                        continue
                    try:
                        st_code = int(att.get('status') or 0)
                    except (TypeError, ValueError):
                        st_code = 0
                    if st_code == 1:
                        self.mark_resolved('cx', aid, detail='已签到（课间确认）',
                                           count_signed=True, trigger='课间补盯')
                    elif st_code == 2:
                        self.mark_resolved('cx', aid, detail='已签到（代签，课间确认）',
                                           count_signed=False, trigger='课间补盯')
                    else:
                        self.mark_resolved('cx', aid, detail='签到已结束',
                                           count_signed=False, trigger='课间补盯')
                    continue
                # 仍在进行中：尽量刷新一次活动快照（拿到最新 endTime），失败沿用旧快照
                fresh: dict | None = None
                try:
                    fresh_list = cx_st.signer.rescan_course(course) or []
                    for cand in fresh_list:
                        if isinstance(cand, dict) and str(cand.get('activeId') or '') == aid:
                            fresh = cand
                            break
                except Exception:                            # noqa: BLE001
                    fresh = None
                if fresh is not None:
                    if fresh.get('signed'):
                        self.mark_resolved('cx', aid, detail='已签到（课间确认）',
                                           count_signed=True, trigger='课间补盯')
                        continue
                    if fresh.get('ended') or self._cx_expired(fresh):
                        self.mark_resolved('cx', aid, detail='签到已结束',
                                           count_signed=False, trigger='课间补盯')
                        continue
                    with self.lock:
                        tr = self._cx_track.get(aid)
                        if tr is not None:
                            tr['qr_item'] = dict(fresh)
                    alive_cx.append(fresh)
                else:
                    if self._cx_expired(it):
                        self.mark_resolved('cx', aid, detail='签到已结束',
                                           count_signed=False, trigger='课间补盯')
                        continue
                    alive_cx.append(dict(it))
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[课间补盯] {course_name} 活性确认异常：{exc}')
                continue
        return alive_cx, ykt_items

    def _maybe_notify_break_retry(self, course_name: str,
                                  status: str = '') -> None:
        """课前预盯结束仍未签：开了课间补盯且有本地待补盯活动时，按 notified_need 去重提醒一次。"""
        if not self._break_qr_watch_on():
            return
        cx_items, ykt_items = self._break_pending_local(course_name)
        if not cx_items and not ykt_items:
            return
        if status == 'failed':
            detail = '识别到二维码但自动提交未成功，可手动签；课间若补亮码会自动再试'
        else:
            detail = '暂未截到二维码，活动仍在进行，可手动签；课间若补亮码会自动再试'
        if cx_items:
            it = cx_items[0]
            aid = str(it.get('activeId') or '')
            should = False
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is not None and not tr.get('done') and not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should = True
            if should:
                label = (f"{it.get('courseName') or course_name} · "
                         f"{it.get('name') or '签到'}").strip(' ·')
                self._record('cx', 'need_action', label, detail,
                             trigger='课前预盯流', notify=True, ref_id=aid, item=dict(it))
        if ykt_items:
            row = ykt_items[0]
            lid = str(row.get('lid') or '')
            should = False
            with self.lock:
                tr = self._ykt_track.get(lid)
                if tr is not None and not tr.get('done') and not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should = True
            if should:
                self._record('ykt', 'need_action', str(row.get('name') or course_name),
                             detail, trigger='课前预盯流', notify=True, ref_id=lid)

    def _prelive_cx_sign(self, slot_name: str, url: str, state: dict | None = None) -> dict:
        if state is None:
            state = {}
        cx_st = self._get_cx()
        qr_data, qr_err = cx_st.signer.parse_qr(url)
        if qr_err or not qr_data or not qr_data.get('enc'):
            return {'done': False, 'detail': qr_err or '二维码解析失败'}
        aid = str(qr_data.get('activeId') or '')
        if not aid:
            # 没有 activeId 就无法安全映射到具体活动；宁可放弃这张码，也绝不拿 rescan 的第一条乱签
            return {'done': False, 'detail': '二维码缺少 activeId，无法安全匹配活动'}
        item = None
        for it in list(getattr(cx_st.signer, '_last_signs', []) or []):
            if str(it.get('activeId') or '') == aid:
                item = it
                break
        if item is None:
            now = self._clock()
            # 封禁期内绝不发 rescan 请求，直接放弃这张码
            try:
                bpath = getattr(getattr(cx_st.signer, 'api', None), 'block_path', None)
                if cxapi.blocked_until(bpath):
                    return {'done': True, 'signed': False, 'status': 'blocked', 'detail': '学习通封禁中'}
            except Exception:                                # noqa: BLE001
                pass
            # 预盯流 rescan 防抖：同一任务 60s 内不重复扫，且单窗口最多 2 次
            last_at = float(state.get('last_cx_rescan_at') or 0.0)
            count = int(state.get('cx_rescan_count') or 0)
            if count >= 2 or (last_at > 0.0 and now - last_at < 60.0):
                return {'done': False, 'detail': '活动未同步，等待 IM 或冷却后再扫'}
            state['last_cx_rescan_at'] = now
            state['cx_rescan_count'] = count + 1
            course = self._find_cx_course(cx_st, slot_name)
            if course is not None:
                try:
                    fresh = cx_st.signer.rescan_course(course) or []
                except Exception:                            # noqa: BLE001
                    fresh = []
                for it in fresh:
                    if not isinstance(it, dict):
                        continue
                    if str(it.get('activeId') or '') == aid:
                        item = it
                        break
        if item is None:
            return {'done': False, 'detail': '尚未拿到对应的学习通签到活动'}
        raw0 = {'_prelive_platform': 'cx', '_aid': aid, '_item': dict(item),
                '_course_id': str(item.get('courseId') or ''), '_course': slot_name}
        if item.get('signed'):
            if self._other_break_pending(slot_name, 'cx', aid):
                # 同课还有别的待补盯活动：不能因为这张码对应的活动已签就停掉整个任务
                return {'done': False, 'detail': '该活动已签到，继续等待其他活动二维码'}
            return {'done': True, 'signed': False, 'status': 'already', 'detail': '已签到', 'raw': raw0}
        if item.get('ended'):
            if self._other_break_pending(slot_name, 'cx', aid):
                return {'done': False, 'detail': '该活动已结束，继续等待其他活动二维码'}
            return {'done': True, 'signed': False, 'status': 'ended', 'detail': '签到已结束', 'raw': raw0}
        out = self._sign_cx_qr_item(item, qr_data)
        raw = dict(out.get('raw') or {}) if isinstance(out.get('raw'), dict) else {}
        raw.update({
            '_prelive_platform': 'cx',
            '_aid': str(item.get('activeId') or aid),
            '_item': dict(item),
            '_course_id': str(item.get('courseId') or ''),
            '_label': (f"{item.get('courseName') or slot_name} · {item.get('name') or '签到'}").strip(' ·'),
            '_course': str(item.get('courseName') or slot_name),
        })
        out['raw'] = raw
        return out

    def _prelive_ykt_sign(self, slot_name: str, url: str, state: dict | None = None) -> dict:
        if state is None:
            state = {}
        ykt_st = self._get_ykt()
        now = self._clock()
        norm = jwschedule.normalize_course_name(slot_name) or slot_name

        def _rows() -> list[dict]:
            with ykt_st.lock:
                return [dict(r) for r in (ykt_st.lessons or [])]

        def _match_lesson() -> tuple[dict | None, bool]:
            """返回 (同名 lesson 行, 是否已签)；精确归一化同名优先，其次模糊同名，未签优先。"""
            rows = _rows()
            exact: list[dict] = []
            fuzzy: list[dict] = []
            for r in rows:
                nm = str(r.get('name') or r.get('courseName') or '')
                if not jwschedule.course_names_match(nm, slot_name):
                    continue
                if norm and jwschedule.normalize_course_name(nm) == norm:
                    exact.append(r)
                else:
                    fuzzy.append(r)
            for group in (exact, fuzzy):
                for r in group:
                    if not (r.get('checkedAt') or r.get('signinStatus')):
                        return r, False
            signed_row = (exact or fuzzy or [None])[0]
            return signed_row, bool(signed_row)

        def _single_unsigned_lesson() -> dict | None:
            """兜底：当前账号恰好只有 1 节进行中且未签的课堂时，直接返回该课堂。"""
            cands = [r for r in _rows()
                     if str(r.get('lessonId') or '')
                     and not (r.get('checkedAt') or r.get('signinStatus'))]
            return cands[0] if len(cands) == 1 else None

        row, is_signed = _match_lesson()
        if row is None:
            # 按课名没匹配到：先看是不是只有唯一一节进行中且未签的课堂
            row = _single_unsigned_lesson()
            if row is not None:
                is_signed = False
        if row is None:
            # 仍无对应课堂：照常缓存二维码，但按任务 30s 冷却限制 refresh 频率，
            # 不再清零 _next_ykt_poll / 不再 _wake.set()，避免每张新码都触发一次刷新+唤醒
            with self.lock:
                self._prelive_last_ykt_qr[norm] = (url, now)
            last_miss = float(state.get('last_ykt_miss_at') or 0.0)
            if last_miss > 0.0 and now - last_miss < 30.0:
                return {'done': False, 'detail': '课堂尚未出现（冷却中）'}
            attempted = False
            try:
                if not getattr(ykt_st, 'busy', False):
                    attempted = True
                    ykt_st.refresh(force=True)
                    row, is_signed = _match_lesson()
                    if row is None:
                        row = _single_unsigned_lesson()
                        if row is not None:
                            is_signed = False
            except Exception:                                # noqa: BLE001
                attempted = True
            if row is None:
                # 只有真正发起过 refresh 仍未命中才进入 30s 冷却；
                # busy（已有刷新在跑）时不记冷却，避免白白错过下一张新码的秒签时机
                if attempted:
                    state['last_ykt_miss_at'] = now
                return {'done': False, 'detail': '雨课堂课堂尚未出现，已缓存二维码待下一拍秒签'}
        if is_signed and row is not None:
            with self.lock:
                self._prelive_last_ykt_qr.pop(norm, None)
            return {'done': True, 'signed': False, 'status': 'already', 'detail': '雨课堂已签到',
                    'raw': {'_prelive_platform': 'ykt',
                            '_lid': str(row.get('lessonId') or ''),
                            '_ykt_name': str(row.get('name') or row.get('courseName') or slot_name)}}
        lid = str((row or {}).get('lessonId') or '')
        if not lid:
            # 防御：lesson 行缺 lessonId 时不拿空 lid 去调 signin_full，先缓存二维码等下一拍
            with self.lock:
                self._prelive_last_ykt_qr[norm] = (url, now)
            return {'done': False, 'detail': '雨课堂课堂尚未出现，已缓存二维码待下一拍秒签'}
        try:
            res = ykt_st.ykt.signin_full(
                lid,
                str(row.get('classroomId') or ''),
                str(row.get('name') or row.get('courseName') or slot_name),
                allow_wait=False,
                signin_status=int(row.get('signinStatus') or 0),
                sign_mode='scan',
                qr_url=url,
                allow_lid_fetch=False,
                scan_free_first=self._ykt_scan_free_first(),
            )
        except Exception as exc:                             # noqa: BLE001
            return {'done': False, 'detail': str(exc)[:120]}
        out = self._map_ykt_qr_result(res)
        if out.get('done'):
            raw = dict(out.get('raw') or {}) if isinstance(out.get('raw'), dict) else {}
            raw.update({
                '_prelive_platform': 'ykt',
                '_lid': lid,
                '_ykt_name': str(row.get('name') or row.get('courseName') or slot_name),
            })
            out['raw'] = raw
            with self.lock:
                # done（signed / blocked / ended）都清掉缓存码，避免 poll_ykt_once 20s 内再消费旧码
                self._prelive_last_ykt_qr.pop(norm, None)
        return out

    def _prelive_on_done(self, key: str, slot_name: str, outcome: dict) -> None:
        outcome = outcome if isinstance(outcome, dict) else {}
        signed = bool(outcome.get('signed'))
        status = str(outcome.get('status') or '')
        raw = outcome.get('raw') if isinstance(outcome.get('raw'), dict) else {}
        now = self._clock()
        is_break = ':brk' in str(key or '')
        trig = '课间补盯' if is_break else '课前预盯流'
        if signed:
            plat = str(raw.get('_prelive_platform') or '')
            detail = str(outcome.get('detail') or '')
            if plat == 'cx':
                aid = str(raw.get('_aid') or '')
                label = str(raw.get('_label') or slot_name)
                if aid:
                    with self.lock:
                        _tr = self._cx_track.get(aid)
                        _already_done = bool(_tr and _tr.get('done'))
                    if not _already_done:
                        # 正式任务/IM 已先签上并记过事件，不重复写 signed
                        used_loc = raw.get('usedLocation')
                        if (self._on_location_used is not None
                                and isinstance(used_loc, dict)
                                and used_loc.get('lat') is not None
                                and used_loc.get('lng') is not None):
                            try:
                                self._on_location_used(
                                    {'courseId': str(raw.get('_course_id') or ''),
                                     'courseName': str(raw.get('_course') or slot_name)},
                                    used_loc,
                                )
                            except Exception:                # noqa: BLE001
                                pass
                        _resolved = self.mark_resolved(
                            'cx', aid, detail=detail or '从 PPT 直播画面识别二维码签到成功',
                            count_signed=False, trigger=trig)
                        if not _resolved:
                            # mark_resolved 已把历史 need_action 翻成 signed 时不再重复写
                            self._record('cx', 'signed', label,
                                         detail or '从 PPT 直播画面识别二维码签到成功',
                                         trigger=trig, notify=True, ref_id=aid)
            elif plat == 'ykt':
                lid = str(raw.get('_lid') or '')
                ykt_name = str(raw.get('_ykt_name') or slot_name)
                if lid:
                    with self.lock:
                        _tr = self._ykt_track.get(lid)
                        _already_done = bool(_tr and _tr.get('done'))
                    if not _already_done:
                        # 先落事件（关键路径）；下面同步 lessons/store 失败不能吞掉战报
                        _resolved = self.mark_resolved(
                            'ykt', lid, detail=detail or '从 PPT 直播画面动态码签到成功',
                            count_signed=False, trigger=trig)
                        if not _resolved:
                            self._record('ykt', 'signed', ykt_name,
                                         detail or '从 PPT 直播画面动态码签到成功',
                                         trigger=trig, notify=True, ref_id=lid)
                        try:
                            ykt_st = self._get_ykt()
                            try:
                                checked_at = ykt_st.ykt.store.load_checked().get(lid, '')
                            except Exception:            # noqa: BLE001
                                checked_at = ''
                            with ykt_st.lock:
                                for it in (ykt_st.lessons or []):
                                    if str(it.get('lessonId') or '') == lid:
                                        it['checkedAt'] = checked_at or _now_str(now)
                                        it['signinStatus'] = 1
                            with self.lock:
                                tr = self._ykt_track.get(lid)
                                if tr is not None:
                                    tr['first_seen'] = 0.0
                                    tr['due_at'] = 0.0
                                    tr['scan_tries'] = 0
                            self.wake_ykt_questions()
                        except Exception as exc:         # noqa: BLE001
                            core.log(f'[预盯流] 雨课堂签上后同步状态异常：{exc}')
        elif status == 'need' and raw.get('_prelive_platform') == 'cx':
            # 截到码但需验证码/人脸等人工环节：静默停止会漏签，按正式任务同款记 need_action
            aid = str(raw.get('_aid') or '')
            if aid:
                should_notify = False
                with self.lock:
                    tr = self._cx_track.setdefault(aid, {
                        'done': False, 'attempts': 0, 'next_try': 0.0, 'notified_need': False,
                    })
                    if not tr.get('done'):
                        tr['attempts'] = MAX_ATTEMPTS
                        if not tr.get('notified_need'):
                            tr['notified_need'] = True
                            should_notify = True
                if should_notify:
                    snap = raw.get('_item') if isinstance(raw.get('_item'), dict) else {}
                    snap = dict(snap) if snap else {
                        'activeId': aid,
                        'courseId': str(raw.get('_course_id') or ''),
                        'courseName': str(raw.get('_course') or slot_name),
                    }
                    if '验证码' in list(raw.get('needs') or []):
                        snap['needCaptcha'] = True
                    self._record('cx', 'need_action', str(raw.get('_label') or slot_name),
                                 str(outcome.get('detail') or '需人工完成验证'),
                                 trigger=trig, notify=True, ref_id=aid, item=snap)
        elif status == 'blocked' and raw.get('_prelive_platform') == 'ykt':
            # 51203/50000 等要求新版客户端或手动扫码：对齐正式流程进入 awaiting_scan 轻探态，
            # 手机官方 App 扫完由 poll_ykt_once 的 probe_joined 自动同步；need_action 只通知一次
            lid = str(raw.get('_lid') or '')
            if lid:
                should_notify = False
                with self.lock:
                    tr = self._ykt_track.setdefault(lid, {
                        'done': False, 'attempts': 0, 'next_try': 0.0, 'notified_need': False,
                    })
                    if not tr.get('done'):
                        tr['awaiting_scan'] = True
                        tr['probe_since'] = tr.get('probe_since') or now
                        tr['next_try'] = now + 15.0
                        tr['probed_once'] = True
                        if raw.get('needUpgrade'):
                            tr['verify_blocked'] = True
                        if not tr.get('notified_need'):
                            tr['notified_need'] = True
                            should_notify = True
                        # 与 mark_ykt_awaiting_scan 同款：把下一拍轮询钳到 15s 内并立即唤醒，
                        # 否则课间 _next_ykt_poll 可能还在 120s 外，官方 App 扫完要等两分钟才同步
                        self._next_ykt_poll = min(self._next_ykt_poll or (now + 15.0), now + 15.0)
                self._wake.set()
                if should_notify:
                    self._record('ykt', 'need_action', str(raw.get('_ykt_name') or slot_name),
                                 str(outcome.get('detail') or '服务端要求手动扫码'),
                                 trigger=trig, notify=True, ref_id=lid)
        if not signed and status not in ('offline', 'already', 'ended', 'need', 'blocked'):
            if is_break:
                why = ('识别到二维码但自动提交未成功'
                       if status == 'failed' else '未截到二维码')
                core.log(f'[课间补盯] {slot_name} 结束仍未签上（{why}：'
                         f'{outcome.get("detail") or status}）')
            else:
                self._maybe_notify_break_retry(slot_name, status)
        with self.lock:
            if signed:
                self._prelive_done[key] = 'signed'
            elif status != 'offline':
                self._prelive_done[key] = 'expired'

    def _tick_prelive_qr(self, now: float, cfg: dict, cx_on: bool, ykt_on: bool) -> float | None:
        acfg = cfg.get('autoSign') or {}
        pre_on = acfg.get('preLiveQrWatch') is not False
        break_on = acfg.get('breakQrWatch') is not False
        if not pre_on:
            self._cancel_prelive_tasks('pre')
        if not break_on:
            self._cancel_prelive_tasks('brk')
        if not (pre_on or break_on):
            return None
        if self._paused.is_set() or self._stop.is_set():
            return None
        # 跨日清理放在最前：即使当天无课/平台不可用，也要清掉昨天残留
        dt = datetime.fromtimestamp(now)
        day = dt.date().isoformat()
        with self.lock:
            if self._prelive_day != day:
                self._prelive_day = day
                self._prelive_done.clear()
                self._prelive_last_ykt_qr.clear()
                self._break_course_memo.clear()
        watcher = self._live_qr_watcher
        if watcher is None or self._get_jw is None:
            return None
        if self.is_sleeping(cfg):
            self._cancel_all_prelive()
            return None
        try:
            jw_data = self._get_jw()
        except Exception:                                    # noqa: BLE001
            return None
        if not isinstance(jw_data, dict) or not jw_data.get('courses'):
            return None
        # 仅合工大具备教室 PPT 直播源，安大与免教务模式绝不尝试匹配合工大直播教室
        if str(jw_data.get('school') or 'hfut') != 'hfut':
            return None
        try:
            lead = max(0, min(300, int(acfg.get('preLiveQrLeadSec', 60))))
        except (TypeError, ValueError):
            lead = 60
        try:
            hold = max(60, min(600, int(acfg.get('preLiveQrHoldSec', 180))))
        except (TypeError, ValueError):
            hold = 180
        active_slots: list[dict] = []
        next_wake: float | None = None
        if pre_on:
            try:
                ctx = jwschedule.prelive_qr_context(jw_data, dt, lead, hold)
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[预盯流] 计算窗口异常：{exc}')
                ctx = {'active': [], 'nextWakeSec': None}
            active_slots.extend(ctx.get('active') or [])
            next_wake = ctx.get('nextWakeSec')
        if break_on:
            try:
                bctx = jwschedule.break_qr_context(
                    jw_data, dt, BREAK_QR_LEAD_SEC, BREAK_QR_TAIL_SEC)
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[预盯流] 计算课间窗口异常：{exc}')
                bctx = {'active': [], 'nextWakeSec': None}
            for bslot in (bctx.get('active') or []):
                if isinstance(bslot, dict):
                    item_slot = dict(bslot)
                    item_slot['brk'] = True
                    active_slots.append(item_slot)
            b_wake = bctx.get('nextWakeSec')
            if b_wake is not None:
                next_wake = b_wake if next_wake is None else min(float(next_wake), float(b_wake))
        if not active_slots:
            # 没有预盯/课间窗口时直接返回：不在全天每 15s 探一次校园网/平台登录态
            return next_wake
        # 课间补盯只在「本地确实挂着未签且未截止的二维码活动」时才起流，否则直接跳过不探校园网
        filtered: list[dict] = []
        for s in active_slots:
            if s.get('brk'):
                cx_p, ykt_p = self._break_pending_local(str(s.get('name') or ''))
                if not cx_p and not ykt_p:
                    continue
            filtered.append(s)
        active_slots = filtered
        if not active_slots:
            return next_wake
        # 确有窗口才做校园网与平台可用性检查（校内直播网探测有 1.2s 超时，不能空转）
        if self._campus_reachable is not None:
            try:
                if not bool(self._campus_reachable()):
                    self._cancel_all_prelive()
                    return next_wake
            except Exception:                                # noqa: BLE001
                pass
        cx_ok, ykt_ok = self._prelive_platforms(cfg, cx_on, ykt_on)
        if not (cx_ok or ykt_ok):
            self._cancel_all_prelive()
            return next_wake
        retry_wake: float | None = None
        for slot in active_slots:
            key = str(slot.get('key') or '')
            name = str(slot.get('name') or '')
            is_break = bool(slot.get('brk')) or ':brk' in key
            if not key or not name:
                continue
            with self.lock:
                if key in self._prelive_done:
                    continue
            if getattr(watcher, 'is_watching', None) and watcher.is_watching(key):
                continue
            if self._has_official_watch_for_course(name):
                continue
            max_watch = float(slot.get('remSec') or 60.0)
            if is_break:
                # 起流前确认活动死活：已签/已截止直接放弃，零拉流
                cx_alive, ykt_alive = self._confirm_break_pending(name, now, cx_ok, ykt_ok)
                if not cx_alive and not ykt_alive:
                    cx_rest, ykt_rest = self._break_pending_local(name)
                    if not cx_rest and not ykt_rest:
                        with self.lock:
                            self._prelive_done[key] = 'expired'
                    continue
                # 以最晚结束的存活活动为准：同一门课多个活动时，不能因为其中一个
                # 快截止就把整个课程的补盯任务提前结案
                if cx_alive and all(int(_it.get('endTime') or 0) > 0 for _it in cx_alive):
                    _end_rem = max(max(5.0, int(_it.get('endTime') or 0) / 1000.0 - now)
                                   for _it in cx_alive)
                    max_watch = min(max_watch, _end_rem)
                max_watch = min(max_watch, BREAK_QR_MAX_WATCH_SEC)
                if max_watch < 10.0:
                    # 剩余可盯时长不足 10s（活动即将截止/窗口将结束）：直接结案，避免每拍重复确认
                    with self.lock:
                        self._prelive_done[key] = 'expired'
                    continue

            # 单个预盯任务窗口内的防抖/风控状态：雨课堂「课堂尚未出现」30s 冷却，
            # 学习通 rescan 60s 防抖且单窗口最多 2 次
            prelive_state: dict = {
                'last_ykt_miss_at': 0.0,
                'last_cx_rescan_at': 0.0,
                'cx_rescan_count': 0,
            }

            def _sign(url: str, _name=name, _key=key, _state=prelive_state,
                      _is_break=is_break) -> dict:
                plat = self._classify_qr_platform(url)
                # 每次抓码都读最新配置，避免运行中关闭开关后仍用旧快照继续签
                cfg_now = self._cfg()
                acfg_now = cfg_now.get('autoSign') or {}
                if _is_break:
                    if acfg_now.get('breakQrWatch') is False:
                        self._cancel_prelive_tasks('brk')
                        return {'done': False, 'detail': '课间补盯开关已关闭'}
                elif acfg_now.get('preLiveQrWatch') is False:
                    self._cancel_prelive_tasks('pre')
                    return {'done': False, 'detail': '预盯流开关已关闭'}
                cx_now, ykt_now = self._prelive_platforms(
                    cfg_now, self._cx_enabled(cfg_now), self._ykt_enabled(cfg_now))
                if not (cx_now or ykt_now):
                    self._cancel_all_prelive()
                    return {'done': False, 'detail': '平台开关已关闭或登录失效'}
                if plat == 'cx' and cx_now:
                    out = self._prelive_cx_sign(_name, url, state=_state)
                elif plat == 'ykt' and ykt_now:
                    out = self._prelive_ykt_sign(_name, url, state=_state)
                else:
                    return {'done': False, 'detail': '忽略非目标平台或未开启平台的二维码'}
                if isinstance(out, dict) and out.get('done'):
                    # 先占位，堵住 watcher 弹出任务到 on_done 落盘之间的微秒级重启窗口
                    with self.lock:
                        self._prelive_done[_key] = 'signed' if out.get('signed') else 'expired'
                return out

            def _on_done(outcome: dict, _key=key, _name=name) -> None:
                self._prelive_on_done(_key, _name, outcome)

            started = False
            try:
                started = watcher.watch(
                    key=key,
                    course_name=name,
                    hosts=tuple(yktqr.CX_HOSTS) + tuple(yktqr.YKT_HOSTS),
                    label='课间补盯' if is_break else '预盯流',
                    max_duration=max_watch,
                    sign_fn=_sign,
                    on_done=_on_done,
                    on_still_watching=None,
                    soft_notify_after=0.0,
                    match_url=lambda u: bool(self._classify_qr_platform(u)),
                    max_no_stream_retries=(BREAK_QR_NO_STREAM_RETRIES if is_break else 10),
                )
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[预盯流] 启动异常 {name}：{exc}')
                started = False
            if started:
                if is_break:
                    self._record('system', 'info', name,
                                 f'课间补盯已启动（{slot.get("breakStart") or ""}–'
                                 f'{slot.get("breakEnd") or ""}），截到二维码自动签',
                                 trigger='课间补盯', notify=False, ref_id=key)
                    core.log(f'[课间补盯] {name} 已开启课间静默补盯（最长 {int(max_watch)}s）')
                else:
                    core.log(f'[预盯流] {name} 已开启课前静默预盯流（至 {slot.get("startTime")} + {hold}s）')
            else:
                retry_wake = 5.0
        if retry_wake is not None:
            next_wake = retry_wake if next_wake is None else min(float(next_wake), retry_wake)
        return next_wake

    def _start_cx_live_qr_watch(
        self,
        item: dict,
        *,
        aid: str,
        label: str,
        trigger: str,
        allow_notify_need: bool,
        now: float,
    ) -> bool:
        """启动学习通二维码签到后台异步盯流（单连接持续出帧 + 换码自动重交 + 35s 静默宽限）。"""
        watcher = self._live_qr_watcher
        if watcher is None:
            return False
        import yktqr
        item_copy = dict(item)
        course_name = str(item_copy.get('courseName') or '')
        end_ms = int(item_copy.get('endTime') or 0)
        if end_ms > 0:
            rem_sec = max(30.0, (end_ms / 1000.0) - now)
            max_dur = min(300.0, rem_sec)
        else:
            max_dur = 300.0

        def _match_url(url: str) -> bool:
            cx_st = self._get_cx()
            qr_data, qr_err = cx_st.signer.parse_qr(url)
            if qr_err or not qr_data or not qr_data.get('enc'):
                return False
            aid_in_qr = str(qr_data.get('activeId') or '')
            return (not aid_in_qr) or (aid_in_qr == aid)

        def _sign_url(url: str) -> dict:
            cx_st = self._get_cx()
            qr_data, qr_err = cx_st.signer.parse_qr(url)
            if qr_err or not qr_data or not qr_data.get('enc'):
                return {'done': False, 'detail': qr_err or '二维码解析失败'}
            return self._sign_cx_qr_item(item_copy, qr_data)

        def _on_still_watching(_info: dict) -> None:
            if not allow_notify_need:
                return
            should_notify = False
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is None or tr.get('done'):
                    return
                if not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                why = '需人工完成：二维码（直播暂未出现，后台仍在持续盯流，如在现场也可提前扫码）'
                if self._break_qr_watch_on():
                    why += '；课间若补亮码会自动再试'
                self._record('cx', 'need_action', label, why, trigger=trigger,
                             notify=True, ref_id=aid, item=item_copy)

        def _on_done(outcome: dict) -> None:
            if outcome.get('signed'):
                raw = outcome.get('raw') or {}
                used_loc = raw.get('usedLocation') if isinstance(raw, dict) else None
                if (self._on_location_used is not None
                        and isinstance(used_loc, dict)
                        and used_loc.get('lat') is not None
                        and used_loc.get('lng') is not None):
                    try:
                        self._on_location_used(item_copy, used_loc)
                    except Exception:                    # noqa: BLE001
                        pass
                detail = str(outcome.get('detail') or '从 PPT 直播画面识别二维码签到成功')
                self.mark_resolved('cx', aid, detail=detail, count_signed=False)
                self._record('cx', 'signed', label, detail, trigger='直播截码',
                             notify=True, ref_id=aid)
                return

            st_out = str(outcome.get('status') or 'not_seen')
            detail = str(outcome.get('detail') or '')
            raw = outcome.get('raw') or {}
            should_notify = False
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is None or tr.get('done'):
                    return
                tr['qr_watch_done'] = True
                if st_out == 'need':
                    tr['attempts'] = MAX_ATTEMPTS
                if not tr.get('notified_need') and allow_notify_need:
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                if st_out == 'need':
                    why = detail or '需人工完成：验证'
                    snap = dict(item_copy)
                    if '验证码' in list((raw.get('needs') or []) if isinstance(raw, dict) else []):
                        snap['needCaptcha'] = True
                    self._record('cx', 'need_action', label, why, trigger=trigger,
                                 notify=True, ref_id=aid, item=snap)
                else:
                    why = '需人工完成：二维码' + (f'（{detail}）' if detail else '')
                    self._record('cx', 'need_action', label, why, trigger=trigger,
                                 notify=True, ref_id=aid, item=item_copy)

        released_pre = self._release_prelive_for_course(course_name)
        ok = watcher.watch(
            key=f'cx:{aid}',
            course_name=course_name,
            hosts=yktqr.CX_HOSTS,
            label='学习通',
            max_duration=max_dur,
            sign_fn=_sign_url,
            on_done=_on_done,
            on_still_watching=_on_still_watching,
            soft_notify_after=35.0,
            match_url=_match_url,
        )
        if ok:
            self._mark_prelive_done(released_pre, 'handoff')
            with self.lock:
                tr = self._cx_track.get(aid)
                if tr is not None:
                    tr['qr_watch_done'] = False
                    # 留存活动快照：课间条件补盯时据此判断是否还有未签的二维码活动
                    tr['qr_item'] = dict(item_copy)
            core.log(f'[自动签到] {label} 已启动后台 PPT 直播盯流（最长 {int(max_dur)}s）')
        return bool(ok)

    def _start_ykt_live_qr_watch(
        self,
        *,
        lid: str,
        classroom_id: str,
        name: str,
        signin_status: int,
        trigger: str,
    ) -> bool:
        """启动雨课堂动态码后台异步盯流（不阻塞主轮询，换码自动重交，遇 51203/ended 立即停止）。"""
        watcher = self._live_qr_watcher
        if watcher is None:
            return False
        import yktqr
        max_dur = 150.0

        def _sign_url(url: str) -> dict:
            ykt_st = self._get_ykt()
            res = ykt_st.ykt.signin_full(
                lid,
                classroom_id,
                name,
                allow_wait=False,
                signin_status=signin_status,
                sign_mode='scan',
                qr_url=url,
                allow_lid_fetch=False,
                scan_free_first=self._ykt_scan_free_first(),
            )
            return self._map_ykt_qr_result(res)

        def _on_still_watching(_info: dict) -> None:
            should_notify = False
            with self.lock:
                tr = self._ykt_track.get(lid)
                if tr is None or tr.get('done'):
                    return
                if not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                why = '需要动态码签到（后台仍在盯 PPT 直播流，也可直接用官方 App 扫码）'
                if self._break_qr_watch_on():
                    why += '；课间若补亮码会自动再试'
                self._record(
                    'ykt', 'need_action', name, why,
                    trigger=trigger, notify=True, ref_id=lid,
                )

        def _on_done(outcome: dict) -> None:
            now_done = self._clock()
            ykt_st = self._get_ykt()
            if outcome.get('signed'):
                detail = str(outcome.get('detail') or '从 PPT 直播画面动态码签到成功')
                self.mark_resolved('ykt', lid, detail=detail, count_signed=False)
                try:
                    checked_at = ykt_st.ykt.store.load_checked().get(lid, '')
                except Exception:                        # noqa: BLE001
                    checked_at = _now_str(now_done)
                with ykt_st.lock:
                    for it in ykt_st.lessons:
                        if str(it.get('lessonId') or '') == lid:
                            it['checkedAt'] = checked_at or _now_str(now_done)
                            it['signinStatus'] = 1
                with self.lock:
                    tr = self._ykt_track.get(lid)
                    if tr is not None:
                        tr['first_seen'] = 0.0
                        tr['due_at'] = 0.0
                        tr['scan_tries'] = 0
                self._record('ykt', 'signed', name, detail, trigger='直播截码',
                             notify=True, ref_id=lid)
                self.wake_ykt_questions()
                return

            raw = outcome.get('raw') if isinstance(outcome.get('raw'), dict) else {}
            need_upgrade = bool(raw.get('needUpgrade'))
            st_out = str(outcome.get('status') or '')
            detail = str(outcome.get('detail') or '')
            should_notify = False
            with self.lock:
                tr = self._ykt_track.get(lid)
                if tr is None or tr.get('done'):
                    return
                if st_out == 'ended':
                    tr['done'] = True
                    return
                tr['awaiting_scan'] = True
                tr['probe_since'] = tr.get('probe_since') or now_done
                if need_upgrade:
                    tr['verify_blocked'] = True
                tr['next_try'] = now_done + 15.0
                if not tr.get('notified_need'):
                    tr['notified_need'] = True
                    should_notify = True
            if should_notify:
                why = '服务端要求最新版客户端扫码（51203）' if need_upgrade else (
                    (detail or '需要手动扫码') + '（手机官方 App 扫码后会自动同步）'
                )
                self._record('ykt', 'need_action', name, why, trigger=trigger,
                             notify=True, ref_id=lid)

        released_pre = self._release_prelive_for_course(name)
        ok = watcher.watch(
            key=f'ykt:{lid}',
            course_name=name,
            hosts=yktqr.YKT_HOSTS,
            label='雨课堂',
            max_duration=max_dur,
            sign_fn=_sign_url,
            on_done=_on_done,
            on_still_watching=_on_still_watching,
            soft_notify_after=35.0,
        )
        if ok:
            self._mark_prelive_done(released_pre, 'handoff')
            core.log(f'[雨课堂] {name} 已启动后台 PPT 动态码盯流（最长 {int(max_dur)}s）')
        return bool(ok)

    # ------------------------------------------------------------ 轮询兜底

    def poll_cx_once(self, trigger: str = '低频轮询') -> dict:
        if not self._cx_enabled():
            return {'ok': True, 'skipped': 'disabled'}
        cx_state = self._get_cx()
        if not getattr(cx_state, 'logged_in', False):
            return {'ok': True, 'skipped': 'not_logged_in'}

        self._last_cx_poll = self._clock()
        data = cx_state.scan(force=True)
        if not data or not data.get('ok'):
            return {'ok': False, 'error': (data or {}).get('error') or '扫描失败'}

        signs_list = data.get('signs') or []
        self.sync_cx_signs(signs_list)
        signed = need = failed = 0
        for item in signs_list:
            r = self._handle_cx_item(item, trigger=trigger, allow_notify_need=True)
            if not r:
                continue
            if r['status'] == 'signed':
                signed += 1
            elif r['status'] == 'need_action':
                need += 1
            elif r['status'] == 'failed':
                failed += 1
        return {'ok': True, 'signed': signed, 'needAction': need, 'failed': failed}

    def poll_ykt_once(self, trigger: str = '雨课堂轮询') -> dict:
        cfg = self._cfg()
        # 切换账号期间不跑：避免这一轮拿着旧账号去签到
        if self._paused.is_set():
            return {'ok': True, 'skipped': 'paused'}
        if not self._ykt_enabled(cfg):
            return {'ok': True, 'skipped': 'disabled'}
        ykt_state = self._get_ykt()
        if not getattr(ykt_state, 'logged_in', False):
            return {'ok': True, 'skipped': 'not_logged_in'}
        if getattr(ykt_state, 'busy', False):
            # 前台刷新或手动操作可能正占着 busy，短等最多 2.4 秒复用结果，避免直接丢弃整轮自动签到
            for _ in range(16):
                if not getattr(ykt_state, 'busy', False):
                    break
                if self._stop.wait(0.15):
                    return {'ok': True, 'skipped': 'stopped'}
            if getattr(ykt_state, 'busy', False):
                return {'ok': True, 'skipped': 'busy'}

        self._last_ykt_poll = self._clock()
        fresh_age = time.time() - float(getattr(ykt_state, 'last_refresh_at', 0.0) or 0.0)
        if fresh_age >= 5.0 or not getattr(ykt_state, 'loaded', True):
            try:
                ykt_state.refresh(force=True)
            except Exception as exc:                     # noqa: BLE001
                return {'ok': False, 'error': str(exc)[:120]}

        with ykt_state.lock:
            lessons = [dict(r) for r in (ykt_state.lessons or [])]

        # 下课清理：不在进行中列表里的旧课，必须清掉探测状态。
        # 否则 awaiting_scan 会让 _next_ykt_probe 一直返回小值，
        # _poll_loop 每 1 秒醒一次空转（2026-12-12 差点踩的死循环）。
        # 注意：**不能**套 if lessons —— 全部课程都下课时 lessons 是空列表，
        # 正是最该清理的时刻。套上条件会让 awaiting_scan 永久残留，
        # _next_ykt_probe 一直返回 1.0，_poll_loop 每秒空转一次。
        # （refresh 失败会提前 return，所以走到这里 lessons 一定是可信的。）
        active_lids = {str(r.get('lessonId') or '') for r in lessons}
        ended_lids: list[str] = []
        with self.lock:
            for _lid, _tr in list(self._ykt_track.items()):
                if _lid in active_lids or not _tr.get('awaiting_scan'):
                    continue
                _tr['awaiting_scan'] = False
                _tr['verify_blocked'] = False
                _tr['next_try'] = 0.0
                _tr['probe_since'] = 0.0
                _tr['probed_once'] = False
                ended_lids.append(_lid)
        if self._live_qr_watcher is not None:
            for _lid in ended_lids:
                try:
                    self._live_qr_watcher.cancel(f'ykt:{_lid}')
                except Exception:                        # noqa: BLE001
                    pass

        sign_mode = ((cfg.get('ykt') or {}).get('signMode') or 'app')
        scan_free_first = self._ykt_scan_free_first(cfg)
        signed = need = failed = 0
        now = self._clock()

        for row in lessons:
            # 每节课独立：grab 必须在这里重置。
            # 否则第 1 节截码成功、第 2 节是 need_location 时，下面的
            # locals().get('grab') 会拿到第 1 节的旧值，误判成「校园网可用」
            # 而去追帧（位置签到根本不需要码）。
            grab = None
            lid = str(row.get('lessonId') or '')
            if not lid:
                continue
            name = str(row.get('name') or row.get('courseName') or f'课堂 {lid}')
            if row.get('checkedAt') or row.get('signinStatus'):
                with self.lock:
                    _prev_tr = self._ykt_track.get(lid)
                    _was_pending = bool(_prev_tr and (
                        _prev_tr.get('awaiting_scan') or not _prev_tr.get('done')
                    ))
                self.mark_resolved('ykt', lid, detail='已签到（状态已同步）', count_signed=False)
                with self.lock:
                    tr = self._ykt_track.get(lid)
                    if tr is not None:
                        tr['first_seen'] = 0.0
                        tr['due_at'] = 0.0
                if _was_pending:
                    # 此前在等扫码/未签，现在 on-lesson 率先确认已签：立即唤醒课件与随堂题
                    self.wake_ykt_questions()
                self._handoff_prelive_for_course(name, mark='signed')
                continue
            # 按课程策略：manual = 只提醒；delay = 检测到活动后延迟 N 秒再签
            rule = self._course_rule(row, cfg)
            mode = str(rule.get('mode') or '')
            if mode == 'manual':
                with self.lock:
                    tr = self._ykt_track.setdefault(lid, {
                        'done': False, 'attempts': 0, 'next_try': 0.0,
                        'notified_need': False, 'notified_manual': False,
                        'updated_at': now,
                    })
                    tr['updated_at'] = now
                    first = not tr.get('notified_manual')
                    tr['notified_manual'] = True
                if first:
                    self._record('ykt', 'notice', name,
                                 '按课程策略仅提醒，请手动签到',
                                 trigger=trigger, notify=True, ref_id=lid)
                continue
            if mode == 'delay':
                with self.lock:
                    _awaiting_now = bool((self._ykt_track.get(lid) or {}).get('awaiting_scan'))
                delay_sec = int(rule.get('delaySec') or 0)
                if delay_sec > 0 and not _awaiting_now:
                    # 只读探测有没有新活动（不签），避免"老师一发就秒签"
                    try:
                        n_act, _, _ = ykt_state.ykt.rollcall(
                            lid, str(row.get('classroomId') or ''))
                    except Exception:                # noqa: BLE001
                        n_act = -1                    # 探测失败：不延迟，直接签，别永远等
                    with self.lock:
                        tr = self._ykt_track.setdefault(lid, {
                            'done': False, 'attempts': 0, 'next_try': 0.0,
                            'notified_need': False, 'first_seen': 0.0,
                            'updated_at': now,
                        })
                        tr['updated_at'] = now
                        if n_act == 0:
                            tr['first_seen'] = 0.0
                            tr['due_at'] = 0.0
                            continue
                        if n_act > 0:
                            if not tr.get('first_seen'):
                                tr['first_seen'] = now
                                core.log(f'[雨课堂] {name} 检测到活动，延迟 {delay_sec}s 再签')
                            due = float(tr['first_seen']) + delay_sec
                            remain = due - now
                            if remain > 0:
                                tr['due_at'] = due
                                continue
                            tr['due_at'] = 0.0

            with self.lock:
                tr = self._ykt_track.setdefault(lid, {
                    'done': False, 'attempts': 0, 'next_try': 0.0,
                    'notified_need': False, 'updated_at': now,
                })
                tr['updated_at'] = now
                if tr['done'] or (tr['next_try'] and now < tr['next_try']):
                    continue
                # awaiting_scan 的课在等官方 App 扫码，不是「重试失败」，
                # 不能被 attempts 上限挡死——否则失败过 3 次的课永远进不了
                # 探测分支，awaiting_scan 也就永远设不上（2026-12-12 审查发现）。
                if not tr.get('awaiting_scan') and tr['attempts'] >= MAX_ATTEMPTS:
                    continue

            # ── 等待官方 App 扫码的课：只做轻量探测，不重复 signin_full ──
            # 官方 App 扫完后服务端才放行，这边提前调 qr-code/verify 只会拿
            # 51203/50070；截帧对安卓端没用、对桌面端也可能没开播。
            if tr.get('awaiting_scan'):
                try:
                    pr = ykt_state.ykt.probe_joined(lid, str(row.get('classroomId') or ''))
                except Exception as exc:                 # noqa: BLE001
                    pr = {'ok': False, 'status': 'failed', 'msg': str(exc)[:120]}
                pst = str(pr.get('status') or 'failed')
                if pst == 'checked':
                    core.log(f'[雨课堂] {name} 官方 App 已签到，同步状态并接管课件/答题')
                    # mark_resolved 把旧的 need_action 改写成 signed 并落盘，
                    # 返回值是「改了几条」。>0 说明事件已经有了，不能再 _record
                    # 一条（会变成两条 signed 重复计）；==0 说明从没通知过，
                    # 才需要补一条。
                    _resolved = self.mark_resolved(
                        'ykt', lid, detail='官方 App 扫码签到已同步',
                        count_signed=False)
                    try:
                        checked_at = ykt_state.ykt.store.load_checked().get(lid, '')
                    except Exception:                    # noqa: BLE001
                        checked_at = _now_str(now)
                    with ykt_state.lock:
                        for item in ykt_state.lessons:
                            if str(item.get('lessonId') or '') == lid:
                                item['checkedAt'] = checked_at or _now_str(now)
                                item['signinStatus'] = 1
                    if not _resolved:
                        self._record('ykt', 'signed', name, '官方 App 扫码签到已同步',
                                     trigger=trigger, notify=True, ref_id=lid)
                    self.wake_ykt_questions()          # 同一拍立刻拉课件/随堂题
                    self._handoff_prelive_for_course(name, mark='signed')
                    signed += 1
                    continue
                if pst == 'ended':
                    with self.lock:
                        _tr = self._ykt_track.get(lid)
                        if _tr is not None:
                            _tr['done'] = True
                            _tr['awaiting_scan'] = False
                            _tr['next_try'] = 0.0
                    continue
                # 还没签上：三档智能退避——前 3 分钟 15s，3~15 分钟 45s，超过 15 分钟 120s
                with self.lock:
                    _tr = self._ykt_track.get(lid)
                    if _tr is not None:
                        since = float(_tr.get('probe_since') or now)
                        wait = self._probe_interval_for(now - since)
                        _tr['next_try'] = now + wait
                need += 1
                continue

            _norm_name = jwschedule.normalize_course_name(name) or name
            _cached_key = _norm_name
            qr_cached = ''
            with self.lock:
                _ent = self._prelive_last_ykt_qr.get(_norm_name)
                if _ent is None:
                    for _ck, _cv in self._prelive_last_ykt_qr.items():
                        if jwschedule.course_names_match(_ck, name):
                            _ent = _cv
                            _cached_key = _ck
                            break
            if _ent and (now - float(_ent[1] or 0.0)) <= 20.0:
                qr_cached = str(_ent[0] or '')
            _sign_kwargs = dict(allow_wait=False, signin_status=row.get('signinStatus') or 0,
                                sign_mode=sign_mode, scan_free_first=scan_free_first)
            if qr_cached:
                _sign_kwargs.update(sign_mode='scan', qr_url=qr_cached, allow_lid_fetch=False)
            try:
                res = ykt_state.ykt.signin_full(
                    lid,
                    str(row.get('classroomId') or ''),
                    name,
                    **_sign_kwargs,
                )
            except Exception as exc:                     # noqa: BLE001
                res = {'ok': False, 'status': 'failed', 'detail': str(exc)[:120]}

            # 动态码猎取：有 live_qr_watcher 时直接转后台异步盯流（不阻塞 60 秒轮询）；
            # 未注入 watcher 时保留原有同步猎取路径，兼容单测与轻量调用。
            ykt_campus_ok = True
            if self._campus_reachable is not None:
                try:
                    ykt_campus_ok = bool(self._campus_reachable())
                except Exception:                        # noqa: BLE001
                    ykt_campus_ok = True
            if (res.get('status') == 'need_scan'
                    and self._live_qr_watcher is not None
                    and self._ykt_qr_auto_sign()
                    and ykt_campus_ok
                    and not res.get('needUpgrade')):
                started_ykt_watch = self._start_ykt_live_qr_watch(
                    lid=lid,
                    classroom_id=str(row.get('classroomId') or ''),
                    name=name,
                    signin_status=int(row.get('signinStatus') or 0),
                    trigger=trigger,
                )
                if started_ykt_watch:
                    with self.lock:
                        tr = self._ykt_track[lid]
                        if not tr.get('done'):
                            tr['awaiting_scan'] = True
                            tr['probe_since'] = tr.get('probe_since') or now
                            tr['next_try'] = now + 15.0
                            tr['probed_once'] = True
                    continue

            if (res.get('status') == 'need_scan'
                    and self._live_qr_watcher is None
                    and self._qr_grabber is not None
                    and self._ykt_qr_auto_sign()
                    and ykt_campus_ok
                    and not res.get('needUpgrade')):
                def _grab_once():
                    # 逐级降级，兼容老签名/测试替身：带 tries → 只带 kwargs → 无参
                    for kwargs in ({'tries': 1, 'hosts': yktqr.YKT_HOSTS,
                                    'label': '雨课堂', 'course_name': name},
                                   {'hosts': yktqr.YKT_HOSTS, 'label': '雨课堂',
                                    'course_name': name},
                                   {}):
                        try:
                            return self._qr_grabber(**kwargs)
                        except TypeError:
                            continue
                        except Exception:                # noqa: BLE001
                            return None
                    return None

                deadline = time.time() + YKT_QR_HUNT_SEC
                seen_urls: list[str] = []
                stopped_early = False
                while time.time() < deadline:
                    if self._stop.is_set() or self._paused.is_set():
                        stopped_early = True
                        break
                    grab = _grab_once()
                    if not (grab and grab.get('ok') and grab.get('urls')):
                        if isinstance(grab, dict) and grab.get('retryable') is False:
                            break
                        if self._stop.wait(YKT_QR_GRAB_GAP):
                            stopped_early = True
                            break
                        continue
                    url = str(grab['urls'][0])
                    if url in seen_urls:
                        # 老师还没换码：不重复提交同一张码，等下一帧
                        if self._stop.wait(YKT_QR_GRAB_GAP):
                            stopped_early = True
                            break
                        continue
                    seen_urls.append(url)
                    try:
                        res = ykt_state.ykt.signin_full(
                            lid,
                            str(row.get('classroomId') or ''),
                            name,
                            allow_wait=False,
                            signin_status=row.get('signinStatus') or 0,
                            sign_mode='scan',
                            qr_url=url,
                            # autosign 已经拿到 lessonId，禁止在 5 秒窗口里
                            # 再发一次 app/scan 换课号（P0-1）
                            allow_lid_fetch=False,
                            scan_free_first=scan_free_first,
                        )
                    except Exception:                    # noqa: BLE001
                        if self._stop.wait(YKT_QR_GRAB_GAP):
                            stopped_early = True
                            break
                        continue
                    st_try = str(res.get('status') or '')
                    code_try = res.get('code')
                    if (st_try in ('checked', 'already', 'ended')
                            or res.get('needUpgrade')
                            or code_try in (50000, 50005, 50026)):
                        break
                    core.log(f'[雨课堂] {name} 扫码未成'
                             f'（{st_try}），继续抓下一帧')
                    if self._stop.wait(YKT_QR_GRAB_GAP):
                        stopped_early = True
                        break
                if (not stopped_early
                        and res.get('status') not in ('checked', 'already', 'ended')):
                    core.log(f'[雨课堂] {name} 动态码猎取结束（{YKT_QR_HUNT_SEC:.0f}s，'
                             f'共试 {len(seen_urls)} 张码）')

            st = str(res.get('status') or 'failed')
            detail = str(res.get('detail') or '')

            if st in ('checked', 'already'):
                self.mark_resolved('ykt', lid, detail=detail or '签到成功', count_signed=False)
                with self.lock:
                    _tr = self._ykt_track.get(lid)
                    if _tr is not None:
                        _tr['scan_tries'] = 0
                if qr_cached:
                    with self.lock:
                        self._prelive_last_ykt_qr.pop(_cached_key, None)
                self._handoff_prelive_for_course(name, mark='signed')
                # 同步回写 YKT.lessons，前端红点立即更新
                try:
                    checked_at = ykt_state.ykt.store.load_checked().get(lid, '')
                except Exception:                        # noqa: BLE001
                    checked_at = _now_str(now)
                with ykt_state.lock:
                    for item in ykt_state.lessons:
                        if str(item.get('lessonId') or '') == lid:
                            item['checkedAt'] = checked_at or _now_str(now)
                            item['signinStatus'] = 1
                with self.lock:
                    tr = self._ykt_track.get(lid)
                    if tr is not None:
                        tr['first_seen'] = 0.0
                        tr['due_at'] = 0.0
                self._record('ykt', 'signed', name, detail or '签到成功',
                             trigger=('课前预盯流' if qr_cached else trigger),
                             notify=True, ref_id=lid)
                signed += 1
            elif st == 'joined':
                # 老师尚未发起签到，不计失败，等待下次复查
                with self.lock:
                    self._ykt_track[lid]['next_try'] = now + YKT_JOINED_COOLDOWN
                    self._ykt_track[lid]['first_seen'] = 0.0
                    self._ykt_track[lid]['due_at'] = 0.0
            elif st in ('need_scan', 'need_location'):
                # need_scan 一律进入「等官方 App 扫码」状态机：
                #   · awaiting_scan=True 后，下一拍起只跑 probe_joined 轻量探测
                #   · 不再递增 attempts、不置 done，避免撞 MAX_ATTEMPTS 后放弃跟踪
                # 51203（服务端要求升级客户端）额外置 verify_blocked，彻底停掉
                # 截帧与 qr-code/verify —— 那条路已经有确定结论，重试只会白烧。
                # need_location 不进入该状态机（要的是坐标补录，与扫码无关）。
                campus_ok = bool(st == 'need_scan' and self._qr_grabber is not None)
                if campus_ok and isinstance(locals().get('grab'), dict):
                    campus_ok = grab.get('campus', True) is not False
                need_upgrade = bool(res.get('needUpgrade'))
                should_notify = False
                with self.lock:
                    tr = self._ykt_track[lid]
                    if st == 'need_scan':
                        tr['awaiting_scan'] = True
                        tr['probe_since'] = tr.get('probe_since') or now
                        if need_upgrade:
                            tr['verify_blocked'] = True
                        # 首次立刻探一次，别干等 15 秒
                        tr['next_try'] = now + (0.5 if not tr.get('probed_once') else 15.0)
                        tr['probed_once'] = True
                        tr['scan_tries'] = 0
                        if not tr.get('notified_need'):
                            tr['notified_need'] = True
                            should_notify = True
                    else:
                        tr['next_try'] = now + 120.0
                        if not tr.get('notified_need'):
                            tr['notified_need'] = True
                            should_notify = True
                if should_notify:
                    why = detail or '需要手动扫码或补充位置'
                    if need_upgrade:
                        why = '服务端要求最新版客户端扫码（51203）'
                    elif not campus_ok and st == 'need_scan':
                        why += '（手机官方 App 扫码后会自动同步）'
                    self._record('ykt', 'need_action', name, why,
                                 trigger=trigger, notify=True, ref_id=lid)
                need += 1
            else:
                with self.lock:
                    tr = self._ykt_track[lid]
                    tr['attempts'] += 1
                    idx = min(tr['attempts'] - 1, len(RETRY_BACKOFF) - 1)
                    tr['next_try'] = now + RETRY_BACKOFF[idx]
                    exhausted = tr['attempts'] >= MAX_ATTEMPTS
                self._record('ykt', 'failed', name, detail or '签到失败',
                             trigger=trigger, notify=exhausted, ref_id=lid)
                failed += 1

        return {'ok': True, 'signed': signed, 'needAction': need, 'failed': failed}

    # ------------------------------------------------------------ AI 自动作答

    def _ykt_ai_enabled(self, cfg: dict | None = None) -> bool:
        c = cfg if cfg is not None else self._cfg()
        return bool((c.get('ykt') or {}).get('aiAutoAnswer'))

    def poll_ykt_questions_once(self, trigger: str = 'AI 自动作答') -> dict:
        """同步雨课堂随堂题；客观题到自适应提交点（限时 50%~85%）由 AI 作答并提交。

        提交点由 _submit_at 计算：比例随限时递增（60s→50%，300s+→85%），
        再扣掉发现延迟（下限 40%），并保证不晚于截止前 30 秒、不早于发现时刻+准备时间。
        未到点的题存进 _q_pending，由 _poll_loop 按 _next_q_fire 精确唤醒提交。
        """
        cfg = self._cfg()
        if not self._ykt_ai_enabled(cfg):
            return {'ok': True, 'skipped': 'disabled'}
        ykt_state = self._get_ykt()
        if not getattr(ykt_state, 'logged_in', False):
            return {'ok': True, 'skipped': 'not_logged_in'}
        if getattr(ykt_state, 'busy', False):
            return {'ok': True, 'skipped': 'busy'}

        now = self._clock()
        with ykt_state.lock:
            lessons = [dict(r) for r in (ykt_state.lessons or [])]
        # 没有进行中课堂：题目本来就不存在，只低频探测 on_lesson（60 秒一次）
        if not lessons:
            refreshed = False
            if (now - self._last_q_refresh) >= 60:
                try:
                    ykt_state.refresh(force=True)
                    refreshed = True
                    self._last_q_refresh = now
                    with ykt_state.lock:
                        lessons = [dict(r) for r in (ykt_state.lessons or [])]
                except Exception:                    # noqa: BLE001
                    pass
            if not lessons:
                # 课堂都结束了：缓存里没交出去的题别再等到点提交（服务端已收题）
                if refreshed:
                    with self.lock:
                        self._q_pending.clear()
                        self._next_q_fire = 0.0
                return {'ok': True, 'skipped': 'no_lesson', 'lessons': 0}
        # 只开 AI 作答、没开自动签到时，也要保持课堂列表新鲜
        elif (now - self._last_ykt_poll) > 60:
            try:
                ykt_state.refresh(force=True)
                self._last_ykt_poll = now
                with ykt_state.lock:
                    lessons = [dict(r) for r in (ykt_state.lessons or [])]
            except Exception:                        # noqa: BLE001
                pass
        cfg_ai = dict((cfg.get('ai') or {}))
        targets = [row for row in lessons
                   if str(row.get('lessonId') or '')
                   and (row.get('checkedAt') or row.get('signinStatus'))]
        # 课件里的未发布题：每节课 120 秒拉一次，后台预生成答案
        for row in targets:
            lid = str(row.get('lessonId') or '')
            if (now - float(self._pres_at.get(lid) or 0)) > PRES_REFRESH_SEC:
                self._pres_at[lid] = now
                threading.Thread(
                    target=self._prepare_from_presentation,
                    args=(ykt_state, lid), daemon=True).start()
        fetched: dict[str, tuple] = {}
        if targets:
            # 每节课一条独立 WS，串行拉 3 节要 12 秒；并发后整轮 ≈4 秒
            workers = min(4, len(targets))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {
                    ex.submit(ykt_state.ykt.questions,
                              str(row.get('lessonId') or ''), wait=4.0): row
                    for row in targets
                }
                for fut in concurrent.futures.as_completed(futs):
                    row = futs[fut]
                    lid = str(row.get('lessonId') or '')
                    try:
                        fetched[lid] = fut.result()
                    except Exception as exc:         # noqa: BLE001
                        fetched[lid] = ([], str(exc), 0)

        handled = 0
        for row in targets:
            lid = str(row.get('lessonId') or '')
            qs, err, cur_si = fetched.get(lid, ([], 'no result', 0))
            if err or not qs:
                continue
            # 这里拿到的是 WS timeline 里的**已发布题**，一律不按页过滤：
            # 页号不能当时间线用 —— 老师可能翻到第 30 页之后才发布挂在第 10 页
            # 的题，按「页号 < 当前页」判断会漏掉真正需要作答的题。
            # 要不要处理由 _handle_ykt_question 依据 closed / answered 决定。
            for q in qs:
                if self._handle_ykt_question(ykt_state, q, row, cfg_ai, trigger):
                    handled += 1

        # 顺手清掉一天前的题目跟踪
        with self.lock:
            for pid in list(self._q_track):
                tr = self._q_track.get(pid) or {}
                if (now - float(tr.get('updated_at') or 0)) > TRACK_TTL_SEC:
                    self._q_track.pop(pid, None)
            for pid in list(self._q_answers):
                if (now - float(self._q_answers[pid].get('at') or 0)) > TRACK_TTL_SEC:
                    self._q_answers.pop(pid, None)
            for pid in list(self._q_media):
                if (now - float(self._q_media[pid].get('at') or 0)) > TRACK_TTL_SEC:
                    self._q_media.pop(pid, None)
            # 快照过期（超过截止 60 秒）或已答的丢弃；expire_at == 0 表示不限时题，
            # 不按截止时间清理（仍受 24h 跟踪 TTL 与课堂结束清理约束）。
            for pid in list(self._q_pending):
                snap = self._q_pending[pid]
                tr = self._q_track.get(pid) or {}
                raw_exp = snap.get('expire_at')
                if raw_exp is None:
                    _exp = float(snap.get('submit_at') or 0) + 60.0
                else:
                    _exp = float(raw_exp)
                expired = (_exp > 0) and (now > _exp)
                if tr.get('answered') or expired:
                    self._q_pending.pop(pid, None)
            self._next_q_fire = min(
                (float(s.get('submit_at') or 0) for s in self._q_pending.values()),
                default=0.0)
        return {'ok': True, 'handled': handled, 'lessons': len(lessons)}

    def _run_due_questions(self, now: float) -> int:
        """到点提交：用已缓存的题目快照，不再重新拉题。"""
        cfg = self._cfg()
        if not self._ykt_ai_enabled(cfg):
            return 0
        with self.lock:
            due = [(pid, dict(snap)) for pid, snap in self._q_pending.items()
                   if float(snap.get('submit_at') or 0) <= now]
        if not due:
            with self.lock:
                self._next_q_fire = min(
                    (float(s.get('submit_at') or 0) for s in self._q_pending.values()),
                    default=0.0)
            return 0
        ykt_state = self._get_ykt()
        if not getattr(ykt_state, 'logged_in', False):
            return 0
        cfg_ai = dict((cfg.get('ai') or {}))
        n = 0
        for pid, snap in due:
            try:
                if self._handle_ykt_question(ykt_state, snap.get('q') or {},
                                             snap.get('row') or {}, cfg_ai,
                                             'AI 到点提交'):
                    n += 1
            except Exception as exc:                 # noqa: BLE001
                core.log(f'[AI 作答] 到点提交异常：{exc}')
            with self.lock:
                cur = self._q_pending.get(pid)
                # _handle 可能因为准备时间变长又存了更晚的快照，别误删
                if not cur or float(cur.get('submit_at') or 0) <= now:
                    self._q_pending.pop(pid, None)
        with self.lock:
            self._next_q_fire = min(
                (float(s.get('submit_at') or 0) for s in self._q_pending.values()),
                default=0.0)
        return n

    def _handle_ykt_question(self, ykt_state, q: dict, row: dict,
                             cfg_ai: dict, trigger: str) -> bool:
        if not isinstance(q, dict):
            return False
        pid = str(q.get('problemId') or '')
        if not pid or q.get('closed') or q.get('answered'):
            return False
        ptype = int(q.get('problemType') or 1)
        name = str(row.get('name') or row.get('courseName') or '课堂')
        type_name = str(q.get('typeName') or yktapi.TYPE_NAME.get(ptype, '题目'))
        now = self._clock()

        # 主观/填空：不代答，只提醒（桌面托盘 + 安卓悬浮窗/通知）
        if ptype not in AI_ANSWER_TYPES:
            with self.lock:
                tr = self._q_track.setdefault(pid, {'notified': False, 'answered': False})
                tr['updated_at'] = now
                if tr.get('notified'):
                    return False
                tr['notified'] = True
            self._record('ykt', 'notice', name,
                         f'{type_name}已发布，请手动作答（AI 只提供解析）',
                         trigger=trigger, notify=True, ref_id=pid)
            return True

        dt = int(q.get('dt') or 0)
        limit = int(q.get('limitSec') or 0)
        ext = int(q.get('extendSec') or 0)
        if dt <= 0:
            return False
        # 不限时（服务端没给单题时限）：交给独立策略，不再一律跳过
        if q.get('unlimited') or limit <= 0:
            return self._handle_unlimited_question(
                ykt_state, q, row, cfg_ai, trigger, pid, name, type_name, ptype, now)
        window = limit + ext
        due = dt + window
        with self.lock:
            tr = self._q_track.setdefault(pid, {
                'notified': False, 'answered': False, 'attempts': 0,
                'next_try': 0.0, 'found_at': now})
            tr['updated_at'] = now
            found_at = float(tr.get('found_at') or now)
        cached_answer = self._answer_from_cache(pid, q)
        # 预生成答案若已被判定为低置信度：限时题不要白等到 85% 提交点，立刻通知人工确认！
        if cached_answer and self._q_confidence(pid, q) == 'low':
            return self._q_low_confidence(pid, name, tr, cached_answer, trigger)
        prep = AI_ANSWER_CACHE_PREP if cached_answer else AI_ANSWER_PREP_SEC
        submit_at = self._submit_at(dt, window, found_at, prep)
        # 超过截止 + 缓冲期才算真没戏；之前一到 due 就 return，等于放弃服务端
        # 给的那段容错窗口（见 AI_ANSWER_GRACE_SEC 注释）。
        if now >= due + AI_ANSWER_GRACE_SEC:
            with self.lock:
                self._q_pending.pop(pid, None)
            return False
        if now < submit_at:
            # 还没到提交点：把题目快照留到内存里，让 _poll_loop 到点精确提交。
            # expire_at 记截止 + 缓冲期：快照要活到缓冲期末尾，否则提交失败后
            # 还没来得及重试就被清理掉了。
            with self.lock:
                self._q_pending[pid] = {'q': dict(q), 'row': dict(row),
                                        'submit_at': submit_at,
                                        'expire_at': due + AI_ANSWER_GRACE_SEC}
                if not self._next_q_fire or submit_at < self._next_q_fire:
                    self._next_q_fire = submit_at
            self._notify_scheduled_submit(
                pid, name, type_name, submit_at, now, cached_answer)
            return False

        with self.lock:
            tr = self._q_track.get(pid) or tr
            if tr.get('answered') or (tr.get('next_try') and now < tr['next_try']):
                return False
            if int(tr.get('attempts') or 0) >= AI_ANSWER_MAX_ATTEMPTS:
                return False

        return self._submit_answer(ykt_state, q, row, cfg_ai, trigger,
                                   pid, name, ptype, tr)

    def _notify_scheduled_submit(self, pid: str, name: str, type_name: str,
                                 submit_at: float, now: float,
                                 cached_answer: str = '') -> bool:
        """进入自动提交倒计时排程时第一时间推预告（按 pid 去重，临近 ≤5s 跳过防连弹）。"""
        if (submit_at - now) <= AI_ANSWER_PRE_NOTIFY_MIN_SEC:
            return False
        with self.lock:
            tr = self._q_track.get(pid)
            if not tr or tr.get('scheduled_notified') or tr.get('answered'):
                return False
            tr['scheduled_notified'] = True
        eta_str = _now_str(submit_at)
        ans_hint = f'（预计选 {cached_answer}）' if cached_answer else ''
        self._record(
            'ykt', 'notice', name,
            f'{type_name}即将于 {eta_str} 自动提交{ans_hint}',
            trigger='AI 自动答题预告',
            notify=True,
            ref_id=pid,
        )
        return True

    def _est_minutes(self, pid: str, q: dict) -> float:
        """取 AI 对「中等学生完成本题预计耗时」的估算（分钟）。0 = 没估过。"""
        h = self._body_hash(q)
        with self.lock:
            c = self._q_answers.get(pid)
            if c and c.get('hash') == h and c.get('est'):
                return float(c['est'])
        try:
            shared = aicache.get(pid, h)
            if shared:
                return float(shared.get('estMinutes') or 0)
        except Exception:                            # noqa: BLE001
            pass
        return 0.0

    def _handle_unlimited_question(self, ykt_state, q: dict, row: dict,
                                   cfg_ai: dict, trigger: str, pid: str,
                                   name: str, type_name: str, ptype: int,
                                   now: float) -> bool:
        """不限时题目的提交策略（设置 ykt.unlimitedMode）：

        - notice：只提醒一次，不提交（默认）
        - delay ：发题后 ykt.unlimitedDelayMin 分钟提交
        - ai    ：由 AI 估算「普通中等水平学生完成本题所需分钟数」，到点提交
        """
        cfg = self._cfg()
        cfg_ykt = (cfg.get('ykt') or {})
        mode = str(cfg_ykt.get('unlimitedMode') or 'notice').strip().lower()
        if mode not in ('notice', 'delay', 'ai'):
            mode = 'notice'
        dt = int(q.get('dt') or 0)

        with self.lock:
            tr = self._q_track.setdefault(pid, {
                'notified': False, 'answered': False, 'attempts': 0,
                'next_try': 0.0, 'found_at': now})
            tr['updated_at'] = now

        if mode == 'notice':
            with self.lock:
                if tr.get('notified'):
                    return False
                tr['notified'] = True
            self._record('ykt', 'notice', name,
                         f'{type_name}不限时，请手动作答（AI 只提供解析）',
                         trigger=trigger, notify=True, ref_id=pid)
            return False

        cached_answer = self._answer_from_cache(pid, q)
        est = 0.0
        if mode == 'delay':
            try:
                delay_min = int(cfg_ykt.get('unlimitedDelayMin') or 5)
            except (TypeError, ValueError):
                delay_min = 5
            delay_min = max(1, delay_min)
            target = dt + delay_min * 60
        else:  # ai
            if cached_answer:
                if self._q_confidence(pid, q) == 'low':
                    return self._q_low_confidence(pid, name, tr, cached_answer, trigger)
                est = self._est_minutes(pid, q)
            else:
                if self._should_fetch_ai_media(cfg_ai):
                    img_bytes, img_mime, ctx_text = self._resolve_q_media(
                        ykt_state, str(row.get('lessonId') or ''), pid)
                else:
                    img_bytes, img_mime, ctx_text = None, 'image/jpeg', ''
                res = aihelper.explain_question(
                    cfg_ai, type_name=type_name,
                    body=str(q.get('body') or ''),
                    options=q.get('options') or [],
                    context_text=ctx_text,
                    image_bytes=img_bytes,
                    image_mime=img_mime,
                    problem_id=pid)
                if not res.get('ok'):
                    return self._q_fail(pid, name, tr, f'AI 解析失败：{res.get("error")}', trigger)
                answer = self._answer_key(ptype, str(res.get('suggested') or ''),
                                          q.get('options') or [])
                if not answer:
                    return self._q_fail(pid, name, tr, 'AI 没给出可用答案', trigger)
                est = float(res.get('estMinutes') or 0)
                conf = str(res.get('confidence') or '').strip().lower()
                with self.lock:
                    self._q_answers[pid] = {'answer': answer, 'hash': self._body_hash(q),
                                            'at': now, 'est': est,
                                            'confidence': conf}
                if conf == 'low':
                    return self._q_low_confidence(pid, name, tr, answer, trigger)
                cached_answer = answer
            if est <= 0:
                est = 5.0            # AI 没给估时就按 5 分钟兜底
            # 防止模型偶发输出异常大数字（如题号/年份）导致永远不提交
            est = max(1.0, min(120.0, est))
            target = dt + int(est * 60)

        prep = AI_ANSWER_CACHE_PREP if cached_answer else AI_ANSWER_PREP_SEC
        # 已经过了目标时间就立即提交；只有还没到点时才预留准备时间。
        # 否则每到点都会被 now+prep 再推后，永远交不上。
        submit_at = int(now) if target <= now else max(int(target), int(now + prep))
        with self.lock:
            tr2 = self._q_track.get(pid) or tr
            if tr2.get('answered') or (tr2.get('next_try') and now < tr2['next_try']):
                return False
            if int(tr2.get('attempts') or 0) >= AI_ANSWER_MAX_ATTEMPTS:
                return False
        if now < submit_at:
            with self.lock:
                self._q_pending[pid] = {'q': dict(q), 'row': dict(row),
                                        'submit_at': submit_at,
                                        'expire_at': 0}   # 0 = 不限时，不按截止清理
                if not self._next_q_fire or submit_at < self._next_q_fire:
                    self._next_q_fire = submit_at
            self._notify_scheduled_submit(
                pid, name, type_name, submit_at, now, cached_answer)
            return False
        # 到点：复用正常提交路径（答案已在缓存里）
        return self._submit_answer(ykt_state, q, row, cfg_ai, trigger, pid, name, ptype, tr)

    def _submit_answer(self, ykt_state, q: dict, row: dict, cfg_ai: dict,
                       trigger: str, pid: str, name: str, ptype: int, tr: dict) -> bool:
        """真正提交一道题（正常题与不限时题共用）。"""
        cached_answer = self._answer_from_cache(pid, q)
        answer = cached_answer
        conf = self._q_confidence(pid, q) if answer else ''
        if not answer:
            if self._should_fetch_ai_media(cfg_ai):
                img_bytes, img_mime, ctx_text = self._resolve_q_media(
                    ykt_state, str(row.get('lessonId') or ''), pid)
            else:
                img_bytes, img_mime, ctx_text = None, 'image/jpeg', ''
            res = aihelper.explain_question(
                cfg_ai, type_name=str(q.get('typeName') or ''),
                body=str(q.get('body') or ''),
                options=q.get('options') or [],
                context_text=ctx_text,
                image_bytes=img_bytes,
                image_mime=img_mime,
                problem_id=pid)
            if not res.get('ok'):
                return self._q_fail(pid, name, tr, f'AI 解析失败：{res.get("error")}', trigger)
            answer = self._answer_key(ptype, str(res.get('suggested') or ''),
                                      q.get('options') or [])
            if not answer:
                return self._q_fail(pid, name, tr, 'AI 没给出可用答案', trigger)
            conf = str(res.get('confidence') or '').strip().lower()
            with self.lock:
                self._q_answers[pid] = {'answer': answer, 'hash': self._body_hash(q),
                                        'at': self._clock(),
                                        'est': float(res.get('estMinutes') or 0),
                                        'confidence': conf}
        # 低置信度护栏：AI 明确判断「图看不清 / 题干残缺 / 依赖口述」时，
        # 不冒险盲交，改发强提醒把参考答案推给用户人工确认。
        if conf == 'low':
            return self._q_low_confidence(pid, name, tr, answer, trigger)
        try:
            bearer = ykt_state.ykt.creds_for(str(row.get('lessonId') or '')).bearer
        except Exception:                            # noqa: BLE001
            bearer = ''
        out = ykt_state.ykt.submit_auto(
            pid, ptype, yktapi.normalize_result(ptype, answer),
            yktapi.now_dt_ms(), bearer=bearer,
            lesson_id=str(row.get('lessonId') or ''))
        if out.get('ok'):
            with self.lock:
                tr['answered'] = True
                tr['next_try'] = 0.0
            self._record('ykt', 'answered', name,
                         f'AI 自动作答：{answer}', trigger=trigger, ref_id=pid)
            return True
        return self._q_fail(pid, name, tr, f'提交失败：{out.get("error") or out}', trigger)

    def _q_low_confidence(self, pid: str, name: str, tr: dict,
                          answer: str, trigger: str) -> bool:
        """AI 置信度为低时降级为人工确认提醒，绝不盲交。"""
        should_notify = False
        with self.lock:
            tr['attempts'] = AI_ANSWER_MAX_ATTEMPTS
            tr['next_try'] = 0.0
            if not tr.get('notified'):
                tr['notified'] = True
                should_notify = True
            self._q_pending.pop(pid, None)
        if should_notify:
            self._record(
                'ykt', 'need_action', name,
                f'AI 把握较低（参考：{answer}），已暂停自动提交，请人工确认',
                trigger=trigger, notify=True, ref_id=pid,
            )
        core.log(f'[AI 作答] {name} {pid} 置信度低（参考 {answer}），降级人工确认')
        return False

    def _q_fail(self, pid: str, name: str, tr: dict, detail: str, trigger: str) -> bool:
        with self.lock:
            attempts = int(tr.get('attempts') or 0) + 1
            tr['attempts'] = attempts
            idx = min(attempts - 1, len(AI_ANSWER_RETRY) - 1)
            tr['next_try'] = self._clock() + AI_ANSWER_RETRY[idx]
            final = attempts >= AI_ANSWER_MAX_ATTEMPTS and not tr.get('notified')
            if final:
                tr['notified'] = True
        if final:
            self._record('ykt', 'notice', name, detail + '（请手动作答）',
                         trigger=trigger, notify=True, ref_id=pid)
        core.log(f'[AI 作答] {name} {pid} 失败：{detail}')
        return False

    @staticmethod
    def _submit_at(dt: int, window: int, found_at: float, prep: float = AI_ANSWER_PREP_SEC) -> int:
        """提交点：比例随限时递增（60s 50% → 300s+ 85%），再扣发现延迟。

        - 短题受"截止前 30 秒"约束，不会晚于 50%；
        - 长题没有 65% 上限，300 秒以上按 85% 提交；
        - 发现越晚比例越提前（下限 40%），并保证发现后留出准备时间；
        - 已预生成答案时 prep 只需 2 秒，否则按一次 AI 调用估 8 秒。
        """
        if window <= 0:
            return int(dt)
        ramp = min(1.0, max(0.0, (window - 60.0) / AI_ANSWER_RATIO_RAMP_SEC))
        base_ratio = AI_ANSWER_RATIO_SHORT + (AI_ANSWER_RATIO_LONG - AI_ANSWER_RATIO_SHORT) * ramp
        delay = max(0.0, float(found_at) - float(dt))
        ratio = base_ratio - delay / window
        ratio = max(AI_ANSWER_MIN_RATIO, min(AI_ANSWER_RATIO_LONG, ratio))
        target = dt + int(ratio * window)
        target = min(target, dt + int(window - AI_ANSWER_MIN_REMAIN))
        target = max(target, int(found_at + prep))
        return min(target, dt + int(window) - 1)

    @staticmethod
    def _answer_key(ptype: int, suggested: str, options: list) -> str:
        """把 AI 的「推荐答案」映射成题目选项 key。"""
        s = str(suggested or '').strip()
        if not s:
            return ''
        if ptype == 2:
            return re.sub(r'[，、\s]+', ',', s).strip(',').upper()
        letters = re.findall(r'[A-Ha-h]', s)
        if len(s) == 1 and letters:
            return letters[0].upper()
        for opt in options or []:
            if not isinstance(opt, dict):
                continue
            val = str(opt.get('value') or '').strip()
            key = str(opt.get('key') or '').strip()
            if val and (val == s or s in val or val in s):
                return key.upper()
        if ptype == 4:
            if '正确' in s or s in ('对', '√', 'T', 'true'):
                return 'A'
            if '错误' in s or s in ('错', '×', 'F', 'false'):
                return 'B'
        return s[:1].upper()

    # ------------------------------------------------------------ 提前备答案

    @staticmethod
    def _body_hash(q: dict) -> str:
        return aicache.body_hash(q.get('body') or '', q.get('options') or [])

    @staticmethod
    def _build_slide_context(slides: list, pos: int, deck_title: str = '') -> str:
        """抽取相邻 2~3 页课件文本作为推理上下文（老师常在前一两页放公式/定义）。"""
        if not isinstance(slides, list) or not slides:
            return f'课件标题：{deck_title}' if deck_title else ''
        snippets: list[str] = []
        if deck_title:
            snippets.append(f'课件：{deck_title}')
        lo = max(0, pos - 2)
        hi = min(len(slides), pos + 2)
        for i in range(lo, hi):
            if i == pos:
                continue
            s = slides[i]
            if not isinstance(s, dict):
                continue
            parts: list[str] = []
            for k in ('title', 'text', 'note'):
                v = str(s.get(k) or '').strip()
                if v:
                    parts.append(v)
            pr = s.get('problem')
            if isinstance(pr, dict):
                pb = str(pr.get('body') or '').strip()
                if pb:
                    parts.append(pb)
            if parts:
                pno = s.get('index') or (i + 1)
                snippets.append(f'[第{pno}页] ' + ' '.join(parts))
        return '\n'.join(snippets)[:600]

    @staticmethod
    def _fetch_slide_image(url: str) -> tuple[bytes | None, str]:
        """下载随堂题对应的 PPT 原图（≤4MB），供多模态思考模型读公式/电路/图表。"""
        u = str(url or '').strip()
        if not u.startswith(('http://', 'https://')):
            return None, 'image/jpeg'
        try:
            # 必须走 core.fetch_bytes（yktcore.Resp 仅存解码后文本 body，没有 .raw）
            raw = core.fetch_bytes(u, referer=core.SERVER + '/', timeout=12)
            if not raw or len(raw) > 4 * 1024 * 1024:
                return None, 'image/jpeg'
            if raw.startswith(b'\x89PNG\r\n\x1a\n'):
                mime = 'image/png'
            elif raw.startswith(b'RIFF') and raw[8:12] == b'WEBP':
                mime = 'image/webp'
            elif raw.startswith((b'GIF87a', b'GIF89a')):
                mime = 'image/gif'
            else:
                mime = 'image/jpeg'
            return raw, mime
        except Exception:                            # noqa: BLE001
            return None, 'image/jpeg'

    def _index_presentation_media(self, items: list | None) -> None:
        """从 lesson_info() 结果里索引每道题的 PPT 原图 URL 与相邻课件上下文。"""
        now = self._clock()
        updates: dict[str, dict] = {}
        for item in items or []:
            if not isinstance(item, dict):
                continue
            slides = item.get('slides') or []
            if not isinstance(slides, list):
                continue
            deck_title = str(item.get('title') or '').strip()
            for pos, slide in enumerate(slides):
                if not isinstance(slide, dict):
                    continue
                prob = slide.get('problem')
                if not isinstance(prob, dict):
                    continue
                pid = str(prob.get('problemId') or '').strip()
                if not pid:
                    continue
                img_url = str(slide.get('url') or prob.get('cover') or '').strip()
                ctx = self._build_slide_context(slides, pos, deck_title=deck_title)
                if img_url or ctx:
                    updates[pid] = {'imageUrl': img_url, 'context': ctx, 'at': now}
        if updates:
            with self.lock:
                self._q_media.update(updates)
                if len(self._q_media) > AI_ANSWER_CACHE_MAX:
                    oldest = sorted(self._q_media,
                                    key=lambda k: float(self._q_media[k].get('at') or 0))
                    for k in oldest[:len(self._q_media) - AI_ANSWER_CACHE_MAX]:
                        self._q_media.pop(k, None)

    def _resolve_q_media(self, ykt_state, lid: str, pid: str) -> tuple[bytes | None, str, str]:
        """获取一道题的 (PPT原图字节, mime, 相邻课件文本上下文)。"""
        with self.lock:
            entry = dict(self._q_media.get(pid) or {})
        if not entry and lid and ykt_state is not None:
            try:
                fn = getattr(getattr(ykt_state, 'ykt', None), 'lesson_info', None)
                if callable(fn):
                    self._index_presentation_media(fn(lid))
                    with self.lock:
                        entry = dict(self._q_media.get(pid) or {})
            except Exception:                        # noqa: BLE001
                pass
        img_url = str(entry.get('imageUrl') or '')
        ctx = str(entry.get('context') or '')
        img_bytes, img_mime = self._fetch_slide_image(img_url) if img_url else (None, 'image/jpeg')
        return img_bytes, img_mime, ctx

    def _q_confidence(self, pid: str, q: dict) -> str:
        h = self._body_hash(q)
        with self.lock:
            c = self._q_answers.get(pid)
            if c and c.get('hash') == h and c.get('confidence'):
                return str(c['confidence'])
        try:
            shared = aicache.get(pid, h)
            if shared and shared.get('confidence'):
                return str(shared['confidence'])
        except Exception:                            # noqa: BLE001
            pass
        return ''

    def _schedule_prepare(self, pid: str, prob: dict,
                          image_url: str = '', context: str = '') -> None:
        pid = str(pid or '')
        if not pid or not isinstance(prob, dict):
            return
        # 纯图片题（题干文字为空但有 PPT 原图）也要允许预生成！
        if not (prob.get('body') or prob.get('options') or image_url):
            return
        h = self._body_hash(prob)
        now = self._clock()
        with self.lock:
            if image_url or context:
                self._q_media[pid] = {'imageUrl': str(image_url or ''),
                                      'context': str(context or ''), 'at': now}
            cached = self._q_answers.get(pid)
            if cached and cached.get('hash') == h:
                return
            fail = self._prepare_fail.get(pid)
            if fail and float(fail.get('next_at') or 0) > now:
                return          # 冷却中，跳过
            if pid in self._q_prepare_set:
                return
            self._q_prepare_set.add(pid)
            item = dict(prob)
            if image_url:
                item['_imageUrl'] = str(image_url)
            if context:
                item['_context'] = str(context)
            self._q_prepare_q.append((pid, item))

    @staticmethod
    def _should_fetch_ai_media(cfg_ai: dict | None) -> bool:
        """未配齐 AI 接口/模型/Key 时跳过 PPT 图片下载，避免白等最高 12 秒超时。"""
        # 仅在走真实 explain_question 时拦截，不影响单测 stub 替换 explain_question
        fn = getattr(aihelper, 'explain_question', None)
        if getattr(fn, '__module__', '') == 'aihelper' and getattr(fn, '__name__', '') == 'explain_question':
            return aihelper.is_configured(cfg_ai)
        return True

    def _prepare_one(self, pid: str, prob: dict) -> bool:
        """预生成一道题的答案（同时发送 PPT 原图与相邻课件上下文）。返回 True=成功（含跳过）。"""
        cfg = self._cfg()
        if not self._ykt_ai_enabled(cfg):
            return True
        cfg_ai = dict(cfg.get('ai') or {})
        if not self._should_fetch_ai_media(cfg_ai):
            return False
        # presentation/fetch 返回的题型键名是 'type' 而非 'problemType'，
        # 必须两处兼顾，否则多选题（type=2）会被当单选截断、主观/填空题（type=3/5）也会白跑预生成。
        ptype = int(prob.get('problemType') or prob.get('type') or 1)
        if ptype not in AI_ANSWER_TYPES:
            return True
        img_url = str(prob.get('_imageUrl') or '')
        ctx_text = str(prob.get('_context') or '')
        if not img_url or not ctx_text:
            with self.lock:
                m = self._q_media.get(pid) or {}
            img_url = img_url or str(m.get('imageUrl') or '')
            ctx_text = ctx_text or str(m.get('context') or '')
        img_bytes, img_mime = self._fetch_slide_image(img_url) if img_url else (None, 'image/jpeg')
        type_name = str(prob.get('typeName') or yktapi.TYPE_NAME.get(ptype, '') or '')
        res = aihelper.explain_question(
            cfg_ai,
            type_name=type_name,
            body=str(prob.get('body') or ''),
            options=prob.get('options') or [],
            context_text=ctx_text,
            image_bytes=img_bytes,
            image_mime=img_mime,
            problem_id=pid,
        )
        if not res.get('ok'):
            return False
        answer = self._answer_key(ptype, str(res.get('suggested') or ''),
                                  prob.get('options') or [])
        if not answer:
            return False
        with self.lock:
            self._q_answers[pid] = {'answer': answer,
                                    'hash': self._body_hash(prob),
                                    'at': self._clock(),
                                    'est': float(res.get('estMinutes') or 0),
                                    'confidence': str(res.get('confidence') or '').strip().lower()}
            if len(self._q_answers) > AI_ANSWER_CACHE_MAX:
                oldest = sorted(self._q_answers,
                                key=lambda k: float(self._q_answers[k].get('at') or 0))
                for k in oldest[:len(self._q_answers) - AI_ANSWER_CACHE_MAX]:
                    self._q_answers.pop(k, None)
        return True

    def _prepare_loop(self) -> None:
        while not self._stop.is_set():
            try:
                pid, prob = self._q_prepare_q.popleft()
            except IndexError:
                self._stop.wait(2.0)
                continue
            ok = True
            try:
                ok = self._prepare_one(pid, prob)
            except Exception as exc:                 # noqa: BLE001
                ok = False
                core.log(f'[AI 作答] 预生成异常 {pid}: {exc}')
            finally:
                with self.lock:
                    self._q_prepare_set.discard(pid)
            with self.lock:
                if ok:
                    self._prepare_fail.pop(pid, None)          # 成功清零
                else:
                    f = self._prepare_fail.setdefault(pid, {'count': 0, 'next_at': 0.0})
                    f['count'] = int(f.get('count') or 0) + 1
                    if f['count'] >= AI_PREPARE_FAIL_MAX:
                        f['next_at'] = self._clock() + AI_PREPARE_COOLDOWN_SEC
                        core.log(f'[AI 作答] {pid} 连续失败 {f["count"]} 次，'
                                 f'冷却 {int(AI_PREPARE_COOLDOWN_SEC/60)} 分钟')

    def _prepare_from_presentation(self, ykt_state, lesson_id: str) -> None:
        lid = str(lesson_id or '')
        with self.lock:
            if lid in self._pres_busy:
                return
            self._pres_busy.add(lid)
        try:
            items = ykt_state.ykt.lesson_info(lid)
            # 先把整份课件的原图 URL 与相邻页上下文索引下来，后续自动作答直接复用
            self._index_presentation_media(items)
            for item in items or []:
                if not isinstance(item, dict):
                    continue
                # 只给「老师当前页及之后」的题预生成答案：前面讲过的页不再浪费
                # AI 调用（今天从第 30 多页开始上课，前 30 页的预埋题就没意义）。
                _ci = item.get('currentIndex')
                # 别用 `or -1`：currentIndex == 0 是合法的「第 1 页」，
                # 会被 falsy 判成 -1。显式判 None。
                cur = int(_ci) if isinstance(_ci, (int, float)) else -1
                slides = item.get('slides') or []
                deck_title = str(item.get('title') or '').strip()
                for pos, slide in enumerate(slides):
                    prob = slide.get('problem') if isinstance(slide, dict) else None
                    if not isinstance(prob, dict):
                        continue
                    idx = int(slide.get('index') or 0)
                    if cur >= 0 and idx < cur - 1:
                        continue
                    img_url = str(slide.get('url') or prob.get('cover') or '').strip()
                    ctx = self._build_slide_context(slides, pos, deck_title=deck_title)
                    self._schedule_prepare(str(prob.get('problemId') or ''), prob,
                                           image_url=img_url, context=ctx)
        except Exception as exc:                     # noqa: BLE001
            core.log(f'[AI 作答] 拉课件失败 {lid}: {exc}')
        finally:
            with self.lock:
                self._pres_busy.discard(lid)

    def _answer_from_cache(self, pid: str, q: dict) -> str:
        h = self._body_hash(q)
        with self.lock:
            cached = self._q_answers.get(pid)
        if cached and cached.get('hash') == h:
            return str(cached.get('answer') or '')
        # 共享缓存里可能已经有前端手动解析过的答案，直接复用并回填
        try:
            shared = aicache.get(pid, h)
        except Exception:                            # noqa: BLE001
            shared = None
        if shared and shared.get('suggested'):
            answer = self._answer_key(int(q.get('problemType') or q.get('type') or 1),
                                      str(shared.get('suggested') or ''),
                                      q.get('options') or [])
            if answer:
                with self.lock:
                    self._q_answers[pid] = {'answer': answer,
                                            'hash': h,
                                            'at': self._clock(),
                                            'est': float(shared.get('estMinutes') or 0),
                                            'confidence': str(shared.get('confidence') or '').strip().lower()}
                return answer
        return ''

    def _jitter(self, base: float) -> float:
        factor = self._rng(0.85, 1.15)
        return max(10.0, base * factor)

    def _im_status(self) -> tuple[bool, dict]:
        """统一读取后端 IM 状态快照；未挂载状态函数时按在线处理。"""
        if self._im_status_fn is None:
            return True, {}
        try:
            st = self._im_status_fn() or {}
            return bool(st.get('connected')), st if isinstance(st, dict) else {}
        except Exception:                                # noqa: BLE001
            return False, {}

    def _im_connected(self) -> bool:
        ok, _st = self._im_status()
        return ok

    def wake_ykt_questions(self) -> None:
        """立刻唤醒 _poll_loop 去拉课件与随堂题。

        HTTP 线程（手动标记已签）和轮询线程都可能调，所以除了改时间戳
        还要 set 事件，否则最多要睡满 120 秒才醒。
        """
        with self.lock:
            self._next_q_poll = 0.0
        try:
            self._wake.set()
        except Exception:                            # noqa: BLE001
            pass

    def unmark_ykt(self, lesson_id: str) -> None:
        """取消「已签到」标记：把跟踪状态复位，允许重新探测。"""
        lid = str(lesson_id or '').strip()
        if not lid:
            return
        with self.lock:
            tr = self._ykt_track.setdefault(lid, {
                'done': False, 'attempts': 0, 'next_try': 0.0,
                'notified_need': False, 'updated_at': self._clock(),
            })
            tr['done'] = False
            tr['awaiting_scan'] = False
            tr['verify_blocked'] = False
            tr['next_try'] = 0.0
            tr['probe_since'] = 0.0
            tr['probed_once'] = False
            tr['scan_tries'] = 0
            tr['notified_need'] = False
            tr['updated_at'] = self._clock()

    @staticmethod
    def _probe_interval_for(elapsed: float) -> float:
        """官方 App 扫码探测三档智能退避：前 3 分钟 15s → 3~15 分钟 45s → 超过 15 分钟 120s。"""
        if elapsed < 180.0:
            return 15.0
        if elapsed < 900.0:
            return 45.0
        return 120.0

    def mark_ykt_awaiting_scan(self, lesson_id: str,
                               verify_blocked: bool = False) -> None:
        """手动点击签到命中 need_scan / 51203 时，同步进入 awaiting_scan 轻探态。"""
        lid = str(lesson_id or '').strip()
        if not lid:
            return
        now = self._clock()
        with self.lock:
            tr = self._ykt_track.setdefault(lid, {
                'done': False, 'attempts': 0, 'next_try': 0.0,
                'notified_need': False, 'updated_at': now,
            })
            if tr.get('done'):
                return
            tr['awaiting_scan'] = True
            tr['probe_since'] = tr.get('probe_since') or now
            if verify_blocked:
                tr['verify_blocked'] = True
            tr['next_try'] = now + 15.0
            tr['probed_once'] = True
            tr['updated_at'] = now
            self._next_ykt_poll = min(self._next_ykt_poll or (now + 15.0), now + 15.0)
        try:
            self._wake.set()
        except Exception:                            # noqa: BLE001
            pass

    def reset_ykt_probe(self, lesson_id: str) -> None:
        """用户手动点「我已扫码/重新探测」时，把该课探测节奏重置回 15s 快速档并立即唤醒。"""
        lid = str(lesson_id or '').strip()
        if not lid:
            return
        now = self._clock()
        with self.lock:
            tr = self._ykt_track.get(lid)
            if tr is not None and not tr.get('done'):
                tr['awaiting_scan'] = True
                tr['probe_since'] = now
                tr['next_try'] = now + 15.0
                self._next_ykt_poll = min(self._next_ykt_poll or (now + 15.0), now + 15.0)
        try:
            self._wake.set()
        except Exception:                            # noqa: BLE001
            pass

    def _probe_payload(self) -> dict:
        """给前端的探测状态快照。

        awaiting: 正在等官方 App 扫码的 lessonId 列表
        blocked:  命中 51203（服务端要求最新版客户端）而停掉截帧的 lessonId
        interval: 当前探测节奏（秒），3 分钟内 15s，3~15 分钟 45s，15 分钟后 120s
        """
        awaiting: list[str] = []
        blocked: list[str] = []
        now = self._clock()
        with self.lock:
            for lid, tr in self._ykt_track.items():
                if tr.get('done') or not tr.get('awaiting_scan'):
                    continue
                awaiting.append(lid)
                if tr.get('verify_blocked'):
                    blocked.append(lid)
                _ = now
        waiting = bool(awaiting)
        # 节奏按「最早那节课的 probe_since」算，前端只需一句提示文案
        interval = 0
        if waiting:
            since = 0.0
            with self.lock:
                for lid in awaiting:
                    tr = self._ykt_track.get(lid) or {}
                    s0 = float(tr.get('probe_since') or 0.0)
                    if s0 and (not since or s0 < since):
                        since = s0
            elapsed = (now - since) if since else 0.0
            interval = int(self._probe_interval_for(elapsed))
        return {'awaiting': awaiting, 'blocked': blocked,
                'waiting': waiting, 'interval': interval}

    def _next_ykt_probe(self, now: float) -> float | None:
        """离最近一次「等待官方 App 扫码」探测还有多久（秒）。没有就返回 None。

        没有这个钳制，_next_ykt_poll 在课间是 120 秒，而动态码窗口只有 10~30 秒，
        手机扫完了这边还要傻等两分钟。
        """
        best = None
        with self.lock:
            for tr in self._ykt_track.values():
                if tr.get('done') or not tr.get('awaiting_scan'):
                    continue
                nt = float(tr.get('next_try') or 0.0)
                if nt <= 0:
                    continue
                rem = max(1.0, nt - now)
                best = rem if best is None else min(best, rem)
        return best

    def _effective_cx_interval(self, cfg: dict | None = None) -> float:
        """学习通轮询间隔。签到走 IM 实时推送，轮询只做兜底。"""
        base = float(self._poll_interval(cfg))
        # 刚解封：先低频冷静一段时间，别一放出来就全量扫
        if self._last_unblock_at and \
                (self._clock() - self._last_unblock_at) < CX_UNBLOCK_QUIET_SEC:
            return max(base, CX_UNBLOCK_QUIET_INTERVAL)
        if self._im_connected():
            # IM 在线：至少 10 分钟一轮
            return max(base, CX_POLL_IM_ONLINE_SEC)
        # IM 掉线：最多 3 分钟一轮（先重连，别靠疯扫兜底）
        return max(min(base, CX_POLL_IM_OFFLINE_SEC), MIN_POLL_INTERVAL)

    def _prune_tracks(self, now: float | None = None,
                      ttl: float = TRACK_TTL_SEC) -> int:
        """清理超过 ttl 秒未更新的旧活动跟踪记录，防止长驻进程内存缓慢增长。"""
        ts = self._clock() if now is None else now
        cutoff = ts - ttl
        removed = 0
        with self.lock:
            for table in (self._cx_track, self._ykt_track):
                stale = [
                    k for k, v in table.items()
                    if float(v.get('updated_at') or v.get('next_try') or 0) < cutoff
                ]
                for k in stale:
                    table.pop(k, None)
                    removed += 1
        return removed

    def _course_rule(self, item: dict, cfg: dict | None = None) -> dict:
        cid = str(item.get('courseId') or '').strip()
        c = cfg if cfg is not None else self._cfg()
        rules = ((c.get('autoSign') or {}).get('courseRules')) or {}
        if cid:
            rule = rules.get(cid)
            if isinstance(rule, dict):
                return rule
        # 跨平台课程名兜底：教务课表(jw:xxx)或另一平台设定的策略按归一化课名同步生效
        nm = str(item.get('courseName') or item.get('name') or '').strip()
        if nm and isinstance(rules, dict):
            for rk, rv in rules.items():
                if not isinstance(rv, dict):
                    continue
                rname = str(rv.get('courseName') or '').strip()
                if not rname and str(rk).startswith('jw:'):
                    rname = str(rk)[3:]
                if rname and jwschedule.course_names_match(nm, rname):
                    return rv
        return {}

    def _has_jw_cache(self) -> bool:
        if self._get_jw is None:
            return False
        try:
            data = self._get_jw()
        except Exception:                                  # noqa: BLE001
            return False
        if not isinstance(data, dict):
            return False
        return bool((data.get('courses') or []) or (data.get('exams') or []))

    # ------------------------------------------------------------ 教务会话保活

    def probe_jw_session(self, force: bool = False) -> dict:
        """真实探活教务 SESSION；失效时按 TGC 免密免验证码续签 → 账密重登 → UniApp 兜底保活。

        前端 cached_payload.loggedIn 只看本地时间窗，会假在线；
        这里每隔 JW_PROBE_SEC 发一次轻量请求验证服务端是否仍认这个 SESSION，
        并参考 HFUT-Schedule 优先使用持久化 CAS TGC 无感续签，彻底避免频繁撞图形验证码。
        """
        get_jw = getattr(self, '_get_jw_raw', None)
        jw = get_jw() if get_jw else None
        jw_school = str(getattr(jw, 'school', 'hfut') or 'hfut')
        if jw_school == 'none':
            return {'ok': True, 'skipped': 'school_none'}
        has_any = bool(
            jw is not None and (
                getattr(jw, 'session_at', 0.0)
                or (jw_school == 'hfut' and getattr(jw, 'cas_tgc', ''))
            )
        )
        if not has_any:
            return {'ok': True, 'skipped': 'no_session'}
        now = self._clock()
        if not force and now < self._next_jw_probe:
            return {'ok': True, 'skipped': 'throttled'}
        self._next_jw_probe = now + JW_PROBE_SEC
        alive = False
        if getattr(jw, 'session_at', 0.0):
            try:
                alive = jw.probe_alive()
            except Exception as exc:                         # noqa: BLE001
                core.log(f'[教务保活] 探活异常：{exc}')
                alive = None
        if alive is None:
            core.log('[教务保活] 网络异常或超时，本次跳过失效判定')
            return {'ok': True, 'alive': None, 'skipped': 'network'}
        if alive is False:
            # jw.login(force=True) 内部会优先用持久化 CAS TGC 免验证码续签，TGC 失效才退回账密
            res = {}
            try:
                res = jw.login(force=True) or {}
            except Exception as exc:                 # noqa: BLE001
                res = {'ok': False, 'error': str(exc)[:120]}
            if res.get('ok'):
                via_tgc = (res.get('via') == 'tgc')
                core.log('[教务保活] ' + ('已通过 CAS TGC 免验证码无感续签成功' if via_tgc else '已用保存的凭据自动重登成功'))
                if not via_tgc:
                    self._record('system', 'info', '教务已自动重新登录',
                                 '统一认证会话过期，已用保存的凭据恢复，数据同步继续',
                                 trigger='教务保活', ref_id='jw-session')
                self._jw_dead_notified = False
                return {'ok': True, 'alive': True, 'relogged': True, 'via': res.get('via') or 'login'}
            # 仅合工大支持 UniApp 移动端兜底；安大教务无此通道
            uni_ok = False
            if jw_school == 'hfut' and hasattr(jw, 'uniapp_login'):
                try:
                    uni_ok = bool((jw.uniapp_login() or {}).get('ok'))
                except Exception:                            # noqa: BLE001
                    uni_ok = False
            jw_label = '安大教务' if jw_school == 'ahu' else '工大教务'
            err = str(res.get('error') or '教务会话过期')
            if res.get('needCreds'):
                err = f'未保存教务账号密码，请到「{jw_label}」重新登录'
            elif res.get('needCaptcha'):
                err = ('统一认证要求图形验证码（已启用 UniApp 兜底同步课表/考试）'
                       if uni_ok else f'登录要求验证码，请到「{jw_label}」手动完成登录')
            if not self._jw_dead_notified:
                self._jw_dead_notified = True
                core.log(f'[教务保活] SESSION 已失效，自动重登未成功：{err}')
                self._record('system', 'notice', '教务登录已失效',
                             err + ('' if uni_ok else '；教务数据无法同步'),
                             trigger='教务保活', notify=not uni_ok, ref_id='jw-session')
        else:
            self._jw_dead_notified = False
        return {'ok': True, 'alive': bool(alive)}

    def _jw_context(self, now: float | None = None) -> dict:
        if self._get_jw is None:
            return {'hasSchedule': False, 'mode': 'unknown', 'inWindow': False,
                    'activeNames': [], 'label': '', 'nextWindowSec': None}
        try:
            data = self._get_jw()
        except Exception:                                  # noqa: BLE001
            data = None
        ts = self._clock() if now is None else now
        ctx = jwschedule.schedule_context(data, datetime.fromtimestamp(ts))
        with self.lock:
            self._last_sched_ctx = dict(ctx)
        return ctx

    def check_jw_reminders_once(self, now: float | None = None) -> int:
        """纯本地读取教务课表与考试缓存，触发课前 10 分钟与考前 1 天/当天提醒。"""
        if self._get_jw is None:
            return 0
        ts = self._clock() if now is None else now
        self._last_jw_remind = ts
        dt = datetime.fromtimestamp(ts)
        today_iso = dt.date().isoformat()
        with self.lock:
            if self._jw_reminded_day != today_iso:
                self._jw_reminded.clear()
                self._jw_reminded_day = today_iso
        try:
            data = self._get_jw()
        except Exception:                                  # noqa: BLE001
            return 0
        if not isinstance(data, dict):
            return 0

        cfg = self._cfg()
        acfg = cfg.get('autoSign') or {}
        class_on = True if acfg.get('classRemind') is None else bool(acfg.get('classRemind'))
        exam_on = True if acfg.get('examRemind') is None else bool(acfg.get('examRemind'))
        emitted = 0

        if class_on:
            for c in jwschedule.due_class_reminders(data, dt, lead_min=10):
                key = str(c['key'])
                with self.lock:
                    if key in self._jw_reminded:
                        continue
                    self._jw_reminded.add(key)
                room_s = c['room'] or '教室见课表'
                self._record(
                    'system', 'notice',
                    f'即将上课：{c["name"]}',
                    f'{c["startTime"]} · {room_s}（还有 {c["minutesUntil"]} 分钟）',
                    trigger='教务课表', notify=True, ref_id=key,
                )
                emitted += 1

        if exam_on:
            for ex in jwschedule.due_exam_reminders(data, dt, days_ahead=1, start_hour=7):
                key = str(ex['key'])
                with self.lock:
                    if key in self._jw_reminded:
                        continue
                    self._jw_reminded.add(key)
                day_tag = '今天' if ex['daysLeft'] == 0 else '明天'
                place_s = ex['place'] or '考场见教务'
                seat_s = f' · 座号 {ex["seatNo"]}' if ex.get('seatNo') else ''
                self._record(
                    'system', 'notice',
                    f'考前提醒：{ex["name"]}',
                    f'{day_tag} {ex["dateTime"]} · {place_s}{seat_s}',
                    trigger='教务考试', notify=True, ref_id=key,
                )
                emitted += 1
        return emitted

    def _night_sleep_enabled(self, cfg: dict | None = None) -> bool:
        c = cfg if cfg is not None else self._cfg()
        val = (c.get('autoSign') or {}).get('nightSleep')
        return True if val is None else bool(val)

    def is_sleeping(self, cfg: dict | None = None) -> bool:
        """是否处于深夜省电休眠（默认 23:30 ~ 07:00，且仅当页面在后台时生效）。"""
        if not self._night_sleep_enabled(cfg):
            return False
        if self._is_foreground is None:
            return False
        try:
            if self._is_foreground():
                return False
        except Exception:                                # noqa: BLE001
            return False
        lt = time.localtime(self._clock())
        mins = lt.tm_hour * 60 + lt.tm_min
        return mins >= 23 * 60 + 30 or mins < 7 * 60

    def _run_due_delayed(self, now: float) -> float | None:
        """执行已到点的延迟签到与二维码直播静默追截任务，返回最近未到点任务的剩余秒数。"""
        due_items: list[tuple[dict, str, bool]] = []
        nearest: float | None = None
        with self.lock:
            for tr in self._cx_track.values():
                if tr.get('done'):
                    tr.pop('delayed_item', None)
                    tr.pop('qr_retry_item', None)
                    tr.pop('qr_retry_until', None)
                    tr.pop('qr_retry_notify', None)
                    continue
                it = tr.get('delayed_item')
                due = float(tr.get('delayed_until') or 0.0)
                if it and due > 0.0:
                    if now >= due:
                        due_items.append((it, '延迟签到', True))
                    else:
                        rem = due - now
                        if nearest is None or rem < nearest:
                            nearest = rem
                q_it = tr.get('qr_retry_item')
                q_due = float(tr.get('qr_retry_until') or 0.0)
                if q_it and q_due > 0.0:
                    if now >= q_due:
                        allow_n = bool(tr.pop('qr_retry_notify', True))
                        tr.pop('qr_retry_item', None)
                        tr.pop('qr_retry_until', None)
                        due_items.append((q_it, '直播截码重试', allow_n))
                    else:
                        rem = q_due - now
                        if nearest is None or rem < nearest:
                            nearest = rem
        for it, trig, allow_n in due_items:
            try:
                self._handle_cx_item(it, trigger=trig, allow_notify_need=allow_n)
            except Exception as exc:                     # noqa: BLE001
                core.log(f'[自动签到] {trig}执行异常：{exc}')
        return nearest

    def _next_ykt_delay(self, now: float) -> float | None:
        """返回最近一个雨课堂延迟签到的剩余等待秒数（无则返回 None）。"""
        nearest: float | None = None
        with self.lock:
            for tr in self._ykt_track.values():
                if tr.get('done'):
                    continue
                due = float(tr.get('due_at') or 0.0)
                if due > 0.0:
                    rem = max(0.0, due - now)
                    if nearest is None or rem < nearest:
                        nearest = rem
        return nearest

    def _poll_loop(self) -> None:
        # 启动后稍等 5 秒，等登录态/IM 连接预热
        self._wake.wait(timeout=5.0)
        while not self._stop.is_set():
            self._wake.clear()
            now = self._clock()
            self._prune_tracks(now)
            cfg = self._cfg()
            cx_on = self._cx_enabled(cfg)
            ykt_on = self._ykt_enabled(cfg)
            ai_on = self._ykt_ai_enabled(cfg)

            # 断网或深夜后台休眠：暂停外网轮询，把射频和 CPU 唤醒压到最低
            offline = (self._is_online is not None and not self._is_online())
            sleeping = self.is_sleeping(cfg)
            if not sleeping and self._get_jw is not None and (now - self._last_jw_remind) >= JW_REMIND_CHECK_SEC:
                try:
                    self.check_jw_reminders_once(now)
                except Exception as exc:                 # noqa: BLE001
                    core.log(f'[教务提醒] 检查异常：{exc}')
            if offline or sleeping:
                # 断网/休眠时 IM 断开是正常的，不提醒；同时清计时
                self._was_sleeping = bool(sleeping)
                self._im_down_since = 0.0
                self._im_down_notified = False
                self._last_im_kick = 0.0
                self._wake.wait(timeout=60.0)
                continue

            # 刚退出夜间休眠（例如 07:00 醒来）：立刻踢醒后端 IM 建连，不等 30s 休眠周期
            if self._was_sleeping:
                self._was_sleeping = False
                if self._on_im_wake is not None:
                    try:
                        self._on_im_wake()
                    except Exception:                # noqa: BLE001
                        pass

            # IM 连续不可用超过 5 分钟：自动签到完全依赖它，必须让用户知道。
            # 但必须先确认学习通真的登录了 —— 未登录时 IM 本来就是断的，
            # 不判这一下会每隔 5 分钟误报一条「实时通道未连接」。
            cx_need_im = cx_on or bool((cfg.get('cx') or {}).get('autoQuiz'))
            cx_logged = False
            if cx_need_im:
                try:
                    cx_logged = bool(getattr(self._get_cx(), 'logged_in', False))
                except Exception:                    # noqa: BLE001
                    cx_logged = False
            cx_blocked = 0.0
            if cx_need_im and cx_logged:
                try:
                    cx_blocked = cxapi.blocked_until()
                except Exception:                    # noqa: BLE001
                    cx_blocked = 0.0
            if cx_need_im and cx_logged and not cx_blocked:
                im_ok, im_st = self._im_status()
                if im_ok:
                    self._im_down_since = 0.0
                    self._im_down_notified = False
                    self._last_im_kick = 0.0
                else:
                    if not self._im_down_since:
                        self._im_down_since = now
                    else:
                        down_sec = now - self._im_down_since
                        # 断连超过 60s（及此后每 90s）主动踢一次自愈重连，打破退避或僵死握手
                        if (down_sec >= 60.0 and self._on_im_wake is not None
                                and (now - self._last_im_kick) >= 90.0):
                            self._last_im_kick = now
                            try:
                                self._on_im_wake()
                            except Exception:        # noqa: BLE001
                                pass
                        if down_sec >= IM_DOWN_NOTIFY_SEC and not self._im_down_notified:
                            self._im_down_notified = True
                            reason_s = str(im_st.get('error') or im_st.get('detail') or '').strip()
                            suffix = f'（当前状态：{reason_s[:60]}）' if reason_s else ''
                            self._record('system', 'notice', '学习通实时通道未连接',
                                         f'IM 已连续 5 分钟未连上{suffix}，正在自动重连。'
                                         '到「守护」页可看连接状态。',
                                         trigger='IM 守护', notify=True, ref_id='cx-im-down')

            # 教务 SESSION 真实探活：防前端假在线（仅在联网且非休眠时执行）
            if self._get_jw_raw is not None and now >= self._next_jw_probe:
                try:
                    self.probe_jw_session()
                except Exception as exc:                 # noqa: BLE001
                    core.log(f'[教务保活] 异常：{exc}')

            acfg = cfg.get('autoSign') or {}
            smart_on = True if acfg.get('scheduleSmartPoll') is None else bool(acfg.get('scheduleSmartPoll'))
            sched = self._jw_context(now) if self._get_jw is not None else {'hasSchedule': False, 'inWindow': False}

            # 学习通已不轮询，这里不再需要 cx_interval；
            # 保留 _effective_cx_interval 仅供 status_payload 展示。
            # 先处理已到点的按课程延迟签到
            next_delay = self._run_due_delayed(now) if cx_on else None

            # 已缓存的题到 65% 就交，不等下一轮拉题
            if ai_on and self._q_pending:
                try:
                    self._run_due_questions(now)
                except Exception as exc:             # noqa: BLE001
                    core.log(f'[AI 作答] 到点提交异常：{exc}')

            if ykt_on and now >= self._next_ykt_poll:
                try:
                    self.poll_ykt_once()
                except Exception as exc:                 # noqa: BLE001
                    core.log(f'[自动签到] 雨课堂轮询异常：{exc}')
                t_after = self._clock()
                ykt_base = YKT_POLL_BASE
                if smart_on and sched.get('hasSchedule'):
                    ykt_base = YKT_POLL_ACTIVE if sched.get('inWindow') else YKT_POLL_IDLE
                self._next_ykt_poll = t_after + self._jitter(ykt_base)
                if smart_on and sched.get('hasSchedule') and not sched.get('inWindow') and sched.get('nextWindowSec'):
                    self._next_ykt_poll = min(
                        self._next_ykt_poll,
                        t_after + max(5.0, float(sched['nextWindowSec'])),
                    )
                ykt_rem = self._next_ykt_delay(t_after)
                if ykt_rem is not None:
                    self._next_ykt_poll = min(self._next_ykt_poll, t_after + max(1.0, ykt_rem))
                # 有课在等官方 App 扫码：把课间 120s 的轮询间隔钳到探测节奏，
                # 否则手机扫完了这边要傻等两分钟。
                probe_rem = self._next_ykt_probe(t_after)
                if probe_rem is not None:
                    self._next_ykt_poll = min(self._next_ykt_poll,
                                              t_after + max(1.0, probe_rem))

            if ai_on and now >= self._next_q_poll:
                qres = {}
                try:
                    qres = self.poll_ykt_questions_once()
                except Exception as exc:             # noqa: BLE001
                    core.log(f'[AI 作答] 题目轮询异常：{exc}')
                # 有进行中课堂才高频；没有就 60 秒探测一次
                interval = YKT_Q_POLL_SEC if (qres or {}).get('lessons') else 60.0
                self._next_q_poll = self._clock() + interval

            if cx_on and now >= self._next_cx_poll:
                # 学习通签到不再自动全量轮询（2026-12-10 决定）：
                #   · 签到统一从班级群走 IM 实时推送，秒级到达；
                #   · IM 断线由 cxim 自己指数退避重连，重连后拉一次漫游补漏；
                #   · 提交失败会立即重扫那一门课（见 _rescan_course）；
                #   · 用户手动点刷新就是最后一层轮询。
                # 这里不再调 poll_cx_once()，只保留封禁检测与状态维护。
                blocked_until = 0.0
                try:
                    blocked_until = cxapi.blocked_until()
                except Exception:                        # noqa: BLE001
                    blocked_until = 0.0
                if blocked_until:
                    if not self._was_blocked:
                        self._was_blocked = True
                        core.log('[学习通] 账号受限，暂停所有请求，解除时间 '
                                 + time.strftime('%Y-%m-%d %H:%M:%S',
                                                 time.localtime(blocked_until)))
                    self._next_cx_poll = blocked_until + 30.0
                else:
                    if self._was_blocked:
                        self._was_blocked = False
                        self._last_unblock_at = self._clock()
                        core.log('[学习通] 封禁已解除')
                    # 空转：仅维持唤醒节奏，不再发请求
                    self._next_cx_poll = self._clock() + 300.0

            # 计算下次唤醒等待时间
            now2 = self._clock()
            waits = [30.0 if (not cx_on and not ykt_on) else 15.0]
            if next_delay is not None and next_delay > 0:
                waits.append(next_delay)
            if ykt_on and self._next_ykt_poll > now2:
                waits.append(self._next_ykt_poll - now2)
            if cx_on and self._next_cx_poll > now2:
                waits.append(self._next_cx_poll - now2)
            if ai_on and self._next_q_poll > now2:
                waits.append(self._next_q_poll - now2)
            if ai_on and self._next_q_fire > now2:
                waits.append(self._next_q_fire - now2)
            try:
                pre_wake = self._tick_prelive_qr(now2, cfg, cx_on, ykt_on)
            except Exception as exc:                     # noqa: BLE001
                core.log(f'[预盯流] 调度异常：{exc}')
                pre_wake = None
            if pre_wake is not None and pre_wake > 0:
                waits.append(pre_wake)
            wait_sec = max(0.2, min(waits))
            self._wake.wait(timeout=wait_sec)

    # ------------------------------------------------------------ 状态快照

    def status_payload(self) -> dict:
        cfg = self._cfg()
        im_ok, im_st_snap = self._im_status()
        sleeping = self.is_sleeping(cfg)
        sched = self._jw_context() if (self._get_jw is not None and not self._last_sched_ctx) else dict(self._last_sched_ctx or {})
        acfg = cfg.get('autoSign') or {}
        smart_on = True if acfg.get('scheduleSmartPoll') is None else bool(acfg.get('scheduleSmartPoll'))
        class_rem = True if acfg.get('classRemind') is None else bool(acfg.get('classRemind'))
        exam_rem = True if acfg.get('examRemind') is None else bool(acfg.get('examRemind'))
        reminders_active = bool((class_rem or exam_rem) and self._has_jw_cache())
        with self.lock:
            events = list(reversed(self._events))
            stats = dict(self._stats)
            running = self._started and not self._stop.is_set()
        live_qr_snap: dict = {'activeCount': 0, 'tasks': {}, 'list': []}
        pre_live_active: list[dict] = []
        if self._live_qr_watcher is not None and hasattr(self._live_qr_watcher, 'snapshot'):
            try:
                all_snap = self._live_qr_watcher.snapshot() or {}
                all_tasks = all_snap.get('tasks') or {}
                all_list = all_snap.get('list') or []
                formal_tasks = {k: v for k, v in all_tasks.items()
                                if not str(k or '').startswith('pre:')}
                formal_list = [t for t in all_list
                               if not str((t or {}).get('key') or '').startswith('pre:')]
                pre_list = [t for t in all_list
                            if str((t or {}).get('key') or '').startswith('pre:')]
                live_qr_snap = {'activeCount': len(formal_tasks),
                                'tasks': formal_tasks, 'list': formal_list}
                pre_live_active = [{'course': str(t.get('course') or ''),
                                    'label': str(t.get('label') or '预盯流'),
                                    'seconds': int(t.get('seconds') or 0)}
                                   for t in pre_list if isinstance(t, dict)]
            except Exception:                            # noqa: BLE001
                pass
        live_qr_ready: dict = {
            'credsConfigured': True,
            'cxLiveQr': bool((cfg.get('cx') or {}).get('autoLiveQr', True) is not False),
            'yktLiveQr': self._ykt_qr_auto_sign(cfg),
        }
        if self._live_qr_ready_fn is not None:
            try:
                extra_ready = self._live_qr_ready_fn()
                if isinstance(extra_ready, dict):
                    live_qr_ready.update(extra_ready)
            except Exception:                            # noqa: BLE001
                pass
        quiz_pending = bool(self._q_pending)
        if not quiz_pending and self._has_pending_quiz is not None:
            try:
                quiz_pending = bool(self._has_pending_quiz())
            except Exception:                            # noqa: BLE001
                pass
        next_win = sched.get('nextWindowSec')
        return {
            'ok': True,
            'running': running,
            'cxAutoSign': self._cx_enabled(cfg),
            'cxAutoQuiz': bool((cfg.get('cx') or {}).get('autoQuiz')),
            'yktAutoSign': self._ykt_enabled(cfg),
            'remindersActive': reminders_active,
            'nightSleep': self._night_sleep_enabled(cfg),
            'sleeping': sleeping,
            'scheduleSmartPoll': smart_on,
            'scheduleMode': sched.get('mode') or 'unknown',
            'scheduleLabel': sched.get('label') if smart_on else '',
            'hasSchedule': bool(sched.get('hasSchedule')),
            'inWindow': bool(sched.get('inWindow')),
            'nextWindowSec': int(next_win) if isinstance(next_win, (int, float)) and next_win > 0 else 0,
            'autoQuizPending': quiz_pending,
            'pollIntervalSec': self._poll_interval(cfg),
            # 已取消自动轮询：这个值仅供展示，前端要显示「已停用」而不是「每 N 秒兜底」
            'effectiveCxPollSec': int(self._effective_cx_interval(cfg)),
            'cxPollingEnabled': False,
            'imConnected': im_ok,
            'imState': str(im_st_snap.get('state') or ''),
            'imDetail': str(im_st_snap.get('detail') or ''),
            'imError': str(im_st_snap.get('error') or ''),
            'webhookConfigured': bool(self._webhook_url(cfg)),
            'imQueued': self._im_queue.qsize(),
            'lastCxPoll': int(self._last_cx_poll),
            'lastYktPoll': int(self._last_ykt_poll),
            # 官方 App 扫码探测状态：前端据此显示「每 15s 轻探进班」/
            # 「已跳过 51203 截帧」，否则界面还停在旧的「需要手动扫码」。
            'yktProbe': self._probe_payload(),
            'liveQr': live_qr_snap,
            'preLiveQrActive': pre_live_active,
            'liveQrReady': live_qr_ready,
            'stats': stats,
            'events': events[:30],
        }

    def report_payload(self) -> dict:
        """汇总近 30 天持久化签到事件（严格按活动去重、排除系统/测试事件、先失败后成功不重复算失败）。"""
        now = self._clock()
        cutoff = now - 30 * 86400.0
        records = self._read_persisted_events()
        with self.lock:
            mem_events = list(self._events)
        if mem_events:
            # 合并尚未刷盘的内存事件（按 (platform, refId, status, time) 去重）
            seen_raw = {
                (str(r.get('platform') or ''), str(r.get('refId') or ''),
                 str(r.get('status') or ''), str(r.get('time') or ''))
                for r in records
            }
            for ev in mem_events:
                sig = (str(ev.get('platform') or ''), str(ev.get('refId') or ''),
                       str(ev.get('status') or ''), str(ev.get('time') or ''))
                if sig not in seen_raw:
                    records.append(ev)
                    seen_raw.add(sig)

        # 按「唯一签到活动」聚合，彻底消除同一场签到被自动签/手动签/补录/重启重复计数的 bug
        signed_by_key: dict[tuple, dict] = {}
        failed_by_key: dict[tuple, dict] = {}

        for r in records:
            if not isinstance(r, dict):
                continue
            pl = str(r.get('platform') or '').strip()
            if pl not in ('cx', 'ykt'):
                continue
            trig = str(r.get('trigger') or '')
            if '测试' in trig:
                continue
            st = str(r.get('status') or '')
            if st not in ('signed', 'already', 'failed'):
                continue
            try:
                ts_val = float(r.get('ts') or 0.0)
            except (TypeError, ValueError):
                ts_val = 0.0
            if ts_val > 0 and ts_val < cutoff:
                continue
            ref = str(r.get('refId') or '').strip()
            nm_base = str(r.get('name') or '').split('·', 1)[0].strip()
            tm = str(r.get('time') or '')
            hhmm = tm[:5] if (len(tm) >= 5 and tm[2] == ':') else ''
            if ref:
                key = (pl, ref)
            else:
                day_s = ''
                if ts_val > 0:
                    try:
                        day_s = datetime.fromtimestamp(ts_val).strftime('%Y-%m-%d')
                    except (ValueError, OSError):
                        day_s = ''
                key = (pl, day_s, nm_base, hhmm)

            if st in ('signed', 'already'):
                prev = signed_by_key.get(key)
                if prev is None:
                    signed_by_key[key] = dict(r)
                else:
                    # 合并更优字段：保留 IM 触发标记、真实课程名、位置特征与最早有效签到时间
                    if 'IM' in trig and 'IM' not in str(prev.get('trigger') or ''):
                        prev['trigger'] = trig
                    prev_nm = str(prev.get('name') or '').split('·', 1)[0].strip()
                    if (not prev_nm or (prev_nm.startswith('课堂 ') and prev_nm[3:].isdigit())) and nm_base:
                        prev['name'] = r.get('name')
                    if '校准' in str(r.get('detail') or '') and '校准' not in str(prev.get('detail') or ''):
                        prev['detail'] = r.get('detail')
                    prev_tm = str(prev.get('time') or '')
                    prev_hhmm = prev_tm[:5] if (len(prev_tm) >= 5 and prev_tm[2] == ':') else ''
                    if hhmm and (not prev_hhmm or hhmm < prev_hhmm):
                        prev['time'] = tm
            elif st == 'failed':
                failed_by_key.setdefault(key, dict(r))

        # 同一活动若最终已签上，不再把它先前重试时的 failed 计入失败数
        for k in list(failed_by_key.keys()):
            if k in signed_by_key:
                failed_by_key.pop(k, None)

        signed_rows = list(signed_by_key.values())
        failed_rows = list(failed_by_key.values())
        total_signed = len(signed_rows)
        total_failed = len(failed_rows)
        im_signed = sum(1 for r in signed_rows if 'IM' in str(r.get('trigger') or ''))
        geo_signed = sum(1 for r in signed_rows
                         if ('校准' in str(r.get('detail') or '')
                             or '位置' in str(r.get('name') or '')))

        early_eight = 0
        times: list[str] = []
        course_counts: dict[str, int] = {}
        plats: set[str] = set()
        for r in signed_rows:
            pl = str(r.get('platform') or '')
            if pl:
                plats.add(pl)
            tm = str(r.get('time') or '')
            if len(tm) >= 5 and tm[2] == ':':
                hhmm = tm[:5]
                times.append(hhmm)
                if hhmm <= '08:35':
                    early_eight += 1
            nm = str(r.get('name') or '').split('·', 1)[0].strip()
            # 补录早期可能把 lessonId 当名字（"课堂 1832…"），高频列表里不展示
            if nm and not (nm.startswith('课堂 ') and nm[3:].isdigit()):
                course_counts[nm] = course_counts.get(nm, 0) + 1

        top_courses = [
            {'name': k, 'count': v}
            for k, v in sorted(course_counts.items(), key=lambda x: (-x[1], x[0]))[:3]
        ]
        denom = total_signed + total_failed
        rate = int(round(total_signed * 100 / denom)) if denom > 0 else 100

        if total_signed == 0:
            title = '静待开课'
        elif early_eight >= 3:
            title = '早八守望者'
        elif im_signed >= 3:
            title = 'IM 光速侠'
        elif total_signed >= 15 and rate >= 90:
            title = '全勤战神'
        elif total_signed >= 5:
            title = '稳健签手'
        else:
            title = '初露锋芒'

        badges = [
            {'id': 'first', 'icon': '✦', 'name': '破冰一签',
             'desc': '完成首次签到记录',
             'unlocked': total_signed >= 1},
            {'id': 'early', 'icon': '☀', 'name': '早八守望者',
             'desc': '08:35 前签上 3 次',
             'unlocked': early_eight >= 3},
            {'id': 'flash', 'icon': '⚡', 'name': '光速响应',
             'desc': 'IM 实时通道秒签 3 次',
             'unlocked': im_signed >= 3},
            {'id': 'steady', 'icon': '◈', 'name': '十全十美',
             'desc': '近 30 天累计签上 10 次',
             'unlocked': total_signed >= 10},
            {'id': 'geo', 'icon': '◎', 'name': '百米穿杨',
             'desc': '位置签到校准或命中成功',
             'unlocked': geo_signed >= 1},
            {'id': 'dual', 'icon': '∞', 'name': '双栖玩家',
             'desc': '雨课堂与学习通均有记录',
             'unlocked': ('cx' in plats and 'ykt' in plats)},
        ]

        return {
            'ok': True,
            'title': title,
            'totalSigned': total_signed,
            'totalFailed': total_failed,
            'successRate': rate,
            'imSigned': im_signed,
            'earlyEight': early_eight,
            'earliestTime': min(times) if times else '—',
            'latestTime': max(times) if times else '—',
            'topCourses': top_courses,
            'badges': badges,
            'unlockedCount': sum(1 for b in badges if b['unlocked']),
        }
