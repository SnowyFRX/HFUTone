"""HFUTone 本地服务 —— 给网页 UI 提供数据与动作。

纯标准库：http.server + 已逆向复刻的 hfutlive.HfutLive。
凭据默认 DPAPI 加密写入持久配置文件（仅兼容读取旧版明文与注册表回落）。
业务逻辑与路由已按域拆至 `src/server_*.py` 与 `web/routes/*.py`，本文件保留
HTTP 入口、全局状态装配与兼容导出。
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# 桌面版：把同级 src/ 加进导入路径。Android(Chaquopy) 里模块已由 apk 自带，
# 而且这里的 __file__ 是虚拟 assets 路径 —— resolve() 在那种路径上会抛
# FileNotFoundError，所以既不 resolve，也先确认目录真实存在。
_web_dir = Path(__file__).parent
_src_dir = _web_dir.parent / 'src'
for _d in (_web_dir, _src_dir):
    try:
        if _d.is_dir() and str(_d) not in sys.path:
            sys.path.insert(0, str(_d))
    except OSError:
        pass

from hfutlive import HfutLive, HfutLiveError, check_intranet, friendly_error  # noqa: E402,F401
import hfutplay                                                     # noqa: E402
import wsserve                                                      # noqa: E402,F401
import yktapi                                                       # noqa: E402,F401
import yktcore                                                      # noqa: E402
import cxapi                                                        # noqa: E402,F401
import cxsign                                                       # noqa: E402,F401
import cxinteract                                                   # noqa: E402,F401
import cxpool                                                       # noqa: E402,F401
import cxchat                                                       # noqa: E402,F401
import cxim                                                         # noqa: E402,F401
import yktqr                                                        # noqa: E402,F401
import autosign                                                     # noqa: E402,F401
import updater                                                      # noqa: E402,F401
import yktpool                                                      # noqa: E402,F401
import diag                                                         # noqa: E402,F401
import jwapi                                                        # noqa: E402,F401
import jwschedule                                                   # noqa: E402,F401
import ycard                                                        # noqa: E402
import aihelper                                                     # noqa: E402,F401
import aicache                                                      # noqa: E402
import streamhub                                                    # noqa: E402
import liveqr                                                       # noqa: E402
from routes import ai as ai_routes                                  # noqa: E402
from routes import autosign as autosign_routes                      # noqa: E402
from routes import card as card_routes                              # noqa: E402
from routes import cx as cx_routes                                  # noqa: E402
from routes import jw as jw_routes                                  # noqa: E402
from routes import live as live_routes                              # noqa: E402
from routes import system as system_routes                          # noqa: E402
from routes import ykt as ykt_routes                                # noqa: E402

aicache.configure(yktcore.CONFIG_DIR / 'ai-answers.json')

PPT_RELAY = hfutplay.RELAY                       # PPT 抽帧转发（旧版 QtWebEngine 兜底）
STREAM_HUB = streamhub.HUB                       # 低延迟 HTTP-FLV 无损转封装转发器
_LIVE_QR_GRAB_LOCK = threading.Lock()
_LIVE_QR_GRAB_CACHE: dict = {'src': '', 'frame': b'', 'at': 0.0, 'seq': 0}
_AUTOPILOT_LAST_REFRESH = 0.0

if getattr(sys, 'frozen', False):                # PyInstaller 打包后
    HERE = Path(sys._MEIPASS) / 'web'
else:
    HERE = Path(__file__).resolve().parent
# Android 上网页资源打进了 apk 的 assets，启动时解到 filesDir/web，
# 这个变量把服务指向那份解出来的目录（assets 里的文件不能用 open() 直接读）。
_web_override = os.environ.get('HFUT_WEB_DIR')
if _web_override:
    HERE = Path(_web_override)
REG_PATH = r'Software\HFUTLiveTool'
try:
    from hfutlive import CONFIG_DIR as _CFG
except Exception:                                     # noqa: BLE001
    _CFG = Path(__file__).resolve().parent.parent / '.config'
CRED_DIR = yktcore.CONFIG_DIR
CRED_FILE = CRED_DIR / 'jw-creds.json'
AHU_CRED_FILE = CRED_DIR / 'jw-creds-ahu.json'
CARD_CRED_FILE = CRED_DIR / 'card-creds.json'
LEGACY_CRED_FILE = _CFG / 'creds.json'
COURSES_CACHE = CRED_DIR / 'courses.json'
CLIENT_LOG = CRED_DIR / 'client-errors.log'
CLIENT_LOG_LOCK = threading.Lock()
DEFAULT_PORT = 8765
SETTINGS_FILE = CRED_DIR / 'settings.json'

# 直接运行 `python web/server.py` 时模块名为 '__main__'，先注册 'server' 别名，
# 避免 server_creds / server_settings / server_live / server_state 的 _sv() 查 sys.modules['server'] 抛 KeyError。
sys.modules.setdefault('server', sys.modules[__name__])

from server_creds import (  # noqa: E402
    _enc_secret,
    _dec_secret,
    _migrate_legacy_creds,
    read_creds,
    write_creds,
    read_ahu_creds,
    _atomic_write_secret_json,
    write_ahu_creds,
    clear_ahu_creds,
    read_active_jw_creds,
    read_card_creds,
    write_card_creds,
    clear_card_creds,
    _has_existing_user_data,
)
from server_settings import (  # noqa: E402
    DEFAULT_SETTINGS,
    YKT_SIGN_MODES,
    _clamp,
    _clean_extra_courses,
    _clean_locations,
    _clean_course_rules,
    _clean_location_memory,
    _enrich_location_memory_names,
    read_settings,
    im_session,
    write_settings,
    export_settings,
    import_settings,
)
from server_live import (  # noqa: E402
    LIVE_WORDS,
    _PRELIVE_HOSTS,
    _serialize_live_streams,
    _allowed_stream_hosts,
    _is_campus_live_reachable,
    _fetch_hls_bytes,
    _course_name_prefix_score,
    _rank_live_courses,
    _pick_best_live_course,
    _fresh_live_courses,
    _resolve_ppt_for_course,
    grab_qr_from_ppt,
    grab_cx_qr_from_ppt,
    qr_from_relay,
    _is_campus_reachable_for_watch,
    _iter_live_qr_codes,
    _android_service_cls,
    _notify_android_poll,
    _on_live_qr_watch_state,
    _on_im_connecting,
    _live_qr_ready_payload,
    live_courses,
    ppt_stream,
    open_players,
    start_autopilot,
    wake_autopilot,
    autopilot_loop,
    autopilot_tick,
)

# 兼容导出 AI 图片预处理常量与辅助函数（保持单真源引用）
_MAX_AI_IMAGE_BYTES = ai_routes._MAX_AI_IMAGE_BYTES
_MAX_AI_IMAGE_EDGE = ai_routes._MAX_AI_IMAGE_EDGE
_image_mime_from_magic = ai_routes._image_mime_from_magic
_prepare_ai_image = ai_routes._prepare_ai_image


def _ai_request_params(body) -> tuple[dict, dict, str]:
    return ai_routes._ai_request_params(body, read_settings=read_settings)


LIVE_QR_WATCHER = liveqr.LiveQrWatcher(
    _iter_live_qr_codes,
    campus_check=_is_campus_reachable_for_watch,
    on_state_change=_on_live_qr_watch_state,
    max_concurrent=3,          # 预盯流 + 正式学习通 + 正式雨课堂
)

# --------------------------------------------------------------------- 状态
from server_state import (  # noqa: E402
    State,
    get_streams,
    _read_courses_cache,
    append_client_log,
    STATE,
    YktState,
    YKT,
    AppLoginState,
    APPLOGIN,
    QrLoginState,
    QRLOGIN,
    _commit_helper_store,
    _cx_priority_names,
    _apply_cx_signer_settings,
    _init_cx_signer,
    CxState,
    CX_POOL,
    CX,
    CX_INTERACT,
    _on_backend_im_activities,
    _AUTO_QUIZ_LOCK,
    _AUTO_QUIZ_EVENTS,
    _AUTO_QUIZ_PRE_NOTIFIED,
    _AUTO_QUIZ_PRE_NOTIFY_MIN_SEC,
    _cancel_auto_quiz,
    _cancel_all_auto_quiz,
    _maybe_schedule_auto_quiz,
    _on_backend_im_interaction,
    _QR_ADD,
    _QR_NORMAL,
    _cx_accounts_payload,
    _cx_promote_login_if_needed,
    _reset_cx_runtime_for_switch,
    _POWER_STATE,
    _probe_network,
    _cx_im_should_connect,
    _on_autosign_location_used,
    _set_power_state,
    _today_priority_courses,
    CX_IM,
    JW,
    CARD,
    CARD_LOCK,
    _sync_ahu_card,
    _sync_ahu_card_from_cas_cookie,
    _sync_ahu_card_from_ticket,
    _trigger_cx_fanout,
    _YKT_FANOUT_LOCK,
    _YKT_FANOUT_INFLIGHT,
    _trigger_ykt_qr_fanout,
    AUTOSIGN,
    _num,
    state_payload,
)

_MAX_POST_BODY_BYTES = 24 * 1024 * 1024


class _BodyTooLargeError(Exception):
    """POST 请求体超过单次允许上限，避免超大 Content-Length 导致 OOM。"""


# --------------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = 'HFUTone/1.0'

    # 静默日志，只在出错时打
    def log_message(self, fmt, *args):               # noqa: A003
        pass

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        # _send 已经统一带了 Cache-Control: no-store，这里不用再加
        self._send(code, json.dumps(obj, ensure_ascii=False).encode('utf-8'),
                   'application/json; charset=utf-8')

    def _body(self) -> dict:
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > _MAX_POST_BODY_BYTES:
            raise _BodyTooLargeError(n)
        raw = self.rfile.read(n)
        try:
            parsed = json.loads(raw.decode('utf-8'))
            return parsed if isinstance(parsed, dict) else {}
        except (UnicodeDecodeError, ValueError):
            return {}

    # ------------------------------------------------------------- 安大校园卡
    def _card_guard(self, fn):
        """统一把 CardError 翻成 {ok:false, error, kind}。"""
        try:
            payload = fn()
            if isinstance(payload, dict):
                payload.setdefault('ok', True)
            self._json(payload)
        except ycard.CardError as exc:
            self._json({'ok': False, 'error': str(exc), 'kind': exc.kind})
        except Exception as exc:                              # noqa: BLE001
            yktcore.log(f'[校园卡] {exc.__class__.__name__}: {exc}')
            self._json({'ok': False, 'error': f'校园卡服务异常：{exc}', 'kind': 'error'})

    @staticmethod
    def _card_login_with_saved(force: bool = False):
        user, pwd = read_card_creds()
        if not CARD.logged_in or force:
            if not pwd:
                raise ycard.CardError('还没有填「智慧安大」密码（和教务密码不是同一个）', 'credentials')
            CARD.login(user, pwd, force=force)
        return user

    def _card_with_retry(self, fn):
        """统一封装校园卡请求：token 过期时自动用本地凭据重登并重试一次。"""
        with CARD_LOCK:
            self._card_login_with_saved()
            try:
                return fn()
            except ycard.CardError as exc:
                if exc.kind != 'expired':
                    raise
                self._card_login_with_saved(force=True)
                return fn()

    def _card_get(self, path: str):
        card_routes.handle_get(
            self, path,
            card=CARD, jw=JW, read_card_creds=read_card_creds,
            card_guard=self._card_guard, card_with_retry=self._card_with_retry,
        )

    def _card_post(self, path: str):
        card_routes.handle_post(
            self, path,
            card=CARD, card_lock=CARD_LOCK, jw=JW,
            read_card_creds=read_card_creds, write_card_creds=write_card_creds,
            clear_card_creds=clear_card_creds,
            card_guard=self._card_guard, card_with_retry=self._card_with_retry,
        )

    def _jw_get(self, path: str):
        """双校教务系统 GET 路由（状态/缓存/通知公告）。"""
        jw_routes.handle_get(
            self, path,
            jw=JW, read_active_jw_creds=read_active_jw_creds,
        )

    def _jw_post(self, path: str):
        """双校教务系统 POST 路由（切校/登录/课表刷新/WebVPN 链接转换）。"""
        jw_routes.handle_post(
            self, path,
            jw=JW, write_settings=write_settings,
            read_active_jw_creds=read_active_jw_creds,
            write_creds=write_creds, write_ahu_creds=write_ahu_creds,
        )

    def _cx_get(self, path: str):
        """学习通 GET 路由。签到是写操作，全在 POST 那边。"""
        cx_routes.handle_get(self, path, sys.modules[__name__])

    def _cx_post(self, path: str):
        cx_routes.handle_post(self, path, sys.modules[__name__])

    def _ykt_get(self, path: str):
        ykt_routes.handle_get(self, path, sys.modules[__name__])

    def _ykt_post(self, path: str):
        ykt_routes.handle_post(self, path, sys.modules[__name__])

    def _ai_post(self, path: str):
        ai_routes.handle_post(self, path, sv=sys.modules[__name__])

    def _autosign_get(self, path: str):
        autosign_routes.handle_get(self, path, sv=sys.modules[__name__])

    def _autosign_post(self, path: str):
        autosign_routes.handle_post(self, path, sv=sys.modules[__name__])

    def _serve_live_flv(self):
        live_routes._serve_live_flv(self, sys.modules[__name__])

    def _serve_live_hls(self):
        live_routes._serve_live_hls(self, sys.modules[__name__])

    def _serve_ppt_ws(self):
        live_routes._serve_ppt_ws(self, sys.modules[__name__])

    # ------------------------------------------------------------ 静态
    def _static(self, path: str):
        rel = path.lstrip('/') or 'index.html'
        if rel in ('', '/'):
            rel = 'index.html'
        # Android 上 /data/user/0 是指向 /data/data 的符号链接：resolve() 会把
        # 目标规范化成 /data/data/...，而 HERE 还是 /data/user/0/...，用 startswith
        # 比较就会把所有静态资源判成"越界"（整站 404）。两边都比 resolve 后的路径。
        try:
            base = HERE.resolve()
            target = (base / rel).resolve()
            inside = target.is_relative_to(base)
        except (OSError, ValueError):
            inside = False
            target = HERE / rel
        if not inside or not target.is_file():
            self._send(404, b'not found', 'text/plain; charset=utf-8')
            return
        ext = target.suffix.lower()
        ctype = {
            '.html': 'text/html; charset=utf-8',
            '.css': 'text/css; charset=utf-8',
            '.js': 'application/javascript; charset=utf-8',
            '.svg': 'image/svg+xml',
            '.png': 'image/png',
            '.ico': 'image/x-icon',
            '.json': 'application/json; charset=utf-8',
        }.get(ext, 'application/octet-stream')
        self._send(200, target.read_bytes(), ctype)

    # ------------------------------------------------------------ 路由
    def do_GET(self):                                # noqa: N802
        path = urllib.parse.urlsplit(self.path).path
        sv_mod = sys.modules[__name__]
        if path.startswith('/api/ykt/'):
            self._ykt_get(path)
            return
        if path.startswith('/api/cx/'):
            self._cx_get(path)
            return
        if path.startswith('/api/jw/'):
            self._jw_get(path)
            return
        if path.startswith('/api/card/'):
            self._card_get(path)
            return
        if path.startswith('/api/autosign/'):
            self._autosign_get(path)
            return
        if system_routes.handle_get(self, path, sv=sv_mod):
            return
        if live_routes.handle_get(self, path, sv=sv_mod):
            return
        if path.startswith('/api/'):
            self._json({'error': 'unknown endpoint'}, 404)
            return
        self._static(path)

    def do_HEAD(self):                               # noqa: N802
        self.do_GET()

    def _origin_ok(self) -> bool:
        """拦截来自第三方网页的跨站请求（防本地服务 CSRF / CSWSH）。无 Origin 的本机原生调用放行。"""
        sec_site = (self.headers.get('Sec-Fetch-Site') or '').strip().lower()
        if sec_site == 'cross-site':
            return False
        origin = (self.headers.get('Origin') or '').strip()
        if not origin:
            return True
        if origin.lower() == 'null':
            return False
        parsed = urllib.parse.urlsplit(origin)
        return (parsed.scheme in ('http', 'https')
                and (parsed.hostname or '').lower() in ('127.0.0.1', 'localhost'))

    def _drain_small_body(self, limit: int = 65536) -> None:
        """排空小请求体后再返回错误响应，避免 Windows 回环因未读完 body 发送 TCP RST 导致客户端收不到响应。"""
        _cl_raw = (self.headers.get('Content-Length') or '').strip()
        _n = int(_cl_raw) if (_cl_raw.isascii() and _cl_raw.isdigit()) else 0
        if 0 < _n <= limit:
            _prev_to = None
            try:
                _prev_to = self.connection.gettimeout()
                self.connection.settimeout(0.5)
                _got = self.rfile.read(_n)
                if len(_got) < _n:
                    self.close_connection = True
            except OSError:
                self.close_connection = True
            finally:
                try:
                    self.connection.settimeout(_prev_to)
                except OSError:
                    pass
        else:
            self.close_connection = True

    def do_POST(self):                               # noqa: N802
        if not self._origin_ok():
            self._drain_small_body(65536)
            try:
                self._json({'ok': False, 'error': '拒绝跨站请求'}, code=403)
            except OSError:
                self.close_connection = True
            return
        try:
            clen = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            clen = 0
        if clen > _MAX_POST_BODY_BYTES:
            self.close_connection = True
            self._json({'ok': False, 'error': '请求体过大'}, code=413)
            return
        path = urllib.parse.urlsplit(self.path).path
        sv_mod = sys.modules[__name__]
        if path.startswith('/api/ykt/'):
            self._ykt_post(path)
            return
        if path.startswith('/api/cx/'):
            self._cx_post(path)
            return
        if path.startswith('/api/jw/'):
            self._jw_post(path)
            return
        if path.startswith('/api/card/'):
            self._card_post(path)
            return
        if path.startswith('/api/ai/'):
            self._ai_post(path)
            return
        if path.startswith('/api/autosign/'):
            self._autosign_post(path)
            return
        # 前端日志接口单独收紧请求体上限，避免先读入超大载荷再拒绝；小超限包先排空防 Windows 回环 TCP RST
        if path == '/api/frontend/error' and clen > system_routes.FRONTEND_LOG_MAX_PAYLOAD_BYTES:
            self._drain_small_body(65536)
            try:
                self._json({'ok': False, 'error': '前端日志载荷过大'}, code=413)
            except OSError:
                self.close_connection = True
            return
        body = self._body()
        if not isinstance(body, dict):
            body = {}
        if system_routes.handle_post(self, path, body, sv=sv_mod):
            return
        if live_routes.handle_post(self, path, body, sv=sv_mod):
            return
        self._json({'error': 'unknown endpoint'}, 404)


def _install_crash_hooks() -> None:
    """未捕获异常落进日志。

    安卓上进程被系统杀掉什么都留不下，桌面窗口版又没有控制台；没有这段，一次
    崩溃在日志里就是零记录（CrashHandler 只管 Java 那一半）。
    """
    if getattr(_install_crash_hooks, 'done', False):
        return
    _install_crash_hooks.done = True

    def _write(tag: str, exc_type, exc, tb) -> None:
        try:
            text = ''.join(traceback.format_exception(exc_type, exc, tb)).rstrip()
            yktcore.log('[崩溃] %s\n%s' % (tag, text))
        except Exception:                            # noqa: BLE001
            pass

    def _hook(exc_type, exc, tb):
        _write('未捕获异常（主线程）pid=%d' % os.getpid(), exc_type, exc, tb)

    def _thread_hook(args):
        name = getattr(getattr(args, 'thread', None), 'name', '?')
        _write('未捕获异常（线程 %s）pid=%d' % (name, os.getpid()),
               args.exc_type, args.exc_value, args.exc_traceback)

    try:
        sys.excepthook = _hook
    except Exception:                                # noqa: BLE001
        pass
    try:
        threading.excepthook = _thread_hook
    except Exception:                                # noqa: BLE001
        pass


def startup_housekeeping() -> None:
    """真正进入服务进程时跑一次：装崩溃钩子 + 清过期日志。

    这段以前挂在模块加载处，于是 `import server` 也会删日志 —— 测试里那几次
    import 把 .config/logs 下 7 天前的真实文件清掉了。钩子自身没有副作用，
    留在模块级；清理由三个入口各自调：桌面 main()、app_qt.pyw、安卓 boot()。
    """
    if getattr(startup_housekeeping, 'done', False):
        return
    startup_housekeeping.done = True
    _install_crash_hooks()
    try:
        yktcore.prune_logs()
    except Exception:                                # noqa: BLE001
        pass


class LocalServer(ThreadingHTTPServer):
    """本地服务：端口必须独占。

    Windows 的 SO_REUSEADDR 允许两个进程同时监听同一个端口（上一个没退干净时），
    于是新窗口的请求会被旧进程接走，页面拿到旧版的 css/js，
    表现就是"改了样式却没变化"。这里改成独占绑定，端口被占就换下一个。
    """

    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True


def pick_port(preferred: int) -> int:
    for port in range(preferred, preferred + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
    raise SystemExit('没有可用端口')


def main():
    startup_housekeeping()
    port = int(os.environ.get('HFUT_PORT') or 0) or pick_port(DEFAULT_PORT)
    srv = LocalServer(('127.0.0.1', port), Handler)
    YKT.start_monitor()
    CX_IM.start()
    AUTOSIGN.start()
    start_autopilot()
    srv.daemon_threads = True
    url = f'http://127.0.0.1:{port}/'
    print(json.dumps({'port': port, 'url': url}), flush=True)

    # 预热：后台先把课表拉下来，页面一打开就有内容
    threading.Thread(target=STATE.load, daemon=True).start()

    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STREAM_HUB.stop_all()
        PPT_RELAY.stop()
        srv.server_close()


_install_crash_hooks()


if __name__ == '__main__':
    main()
