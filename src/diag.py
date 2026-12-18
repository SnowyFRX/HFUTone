"""diag.py —— 一键诊断报告：把「线上到底出了什么问题」变成一份能直接发出去的事实。

为什么要这个：Java 侧 1.5.2 才有 CrashHandler（只写 crash.log），Python 侧只有
yktcore.log() 的按天日志，**进程被系统杀掉时零记录**。用户报障能给的只有
「点一下就崩了」，排查全靠猜。

`build_report()` 出纯文本（版本 / 平台 / 守护状态 / 最近 200 行日志 / 配置摘要），
`export()` 把它落到用户拿得到的地方。硬要求是脱敏：token、cookie、sessionid、
密码、手机号、真实姓名、经纬度一律不出现 —— 2026-11-24 出过一次登录态泄露
（整个 .config 进了发布包），这条线不碰第二次。判据参考 tools/release_check.py：
那边判「能不能发布」，这里判「能不能发给人看」，所以这里只会更严。

只用标准库。任何一段读不出来都只影响它自己（每段各自 try/except），报告本身
永远能出来；导出失败则以可展示的文案抛 DiagError。
"""
from __future__ import annotations

import json
import os
import platform as _platform
import re
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

import yktcore

# 报告规模：日志只带最近这么多行，别的文件各自再小一点。日志单行也截断，
# 免得一条超长响应体把整份报告撑到几兆。
LOG_TAIL = 30
CRASH_TAIL = 20
CLIENT_TAIL = 8
LINE_MAX = 160

REDACT = '<redacted>'
FILE_PREFIX = 'hfutone-diag-'
FILE_FMT = '%Y%m%d-%H%M%S'
FILE_SUFFIX = '.txt'

# 模块加载时刻 ≈ 应用启动时刻（桌面 Qt 入口和 android_boot 都是先 import 再起服务）
_T0 = time.monotonic()


class DiagError(Exception):
    """带可展示文案的失败原因（不往上抛 traceback）。"""


# --------------------------------------------------------------------- 脱敏
# 判据一：键名。宁可多抹 —— 漏一个就是一次泄露，多抹只是少一点上下文。
SECRET_KEYS = frozenset({
    'cookie', 'cookies', 'set-cookie', 'app_cookie', 'sessionid', 'session_id',
    'token', 'access_token', 'refresh_token', 'id_token', 'xsrf', 'csrf',
    'authorization', 'auth', 'password', 'passwd', 'pwd', 'secret', 'sign',
    'signature', 'uniqueid', 'unique_id', 'device_id', 'deviceid', 'uuid',
    'openid', 'unionid', 'webhookurl', 'webhook_url', 'webhook', 'apikey',
    'api_key', 'key',
})
PERSONAL_KEYS = frozenset({
    'name', 'realname', 'real_name', 'nickname', 'username', 'studentid',
    'student_id', 'school', 'avatar', 'email', 'phone', 'mobile', 'tel',
    'telephone', 'address', 'userid', 'user_id',
})
GEO_KEYS = frozenset({
    'lat', 'lng', 'lon', 'latitude', 'longitude', 'geo', 'location', 'coords',
    'coordinates',
})
SENSITIVE_KEYS = SECRET_KEYS | PERSONAL_KEYS | GEO_KEYS

# 长的键名先匹配，否则 auth 会把 authorization 的前缀吃掉
_KEY_ALT = '|'.join(sorted((re.escape(k) for k in SENSITIVE_KEYS),
                           key=len, reverse=True))

# "token": "abc" / "name": "张三"
_RE_JSON_KV = re.compile(r'"([A-Za-z0-9_.\-]{1,40})"\s*:\s*"([^"]*)"')
# token=abc / sessionid=abc / Cookie: abc / _token=t / webhookUrl=https://...
_RE_EQ = re.compile(
    r'(?i)(?<![A-Za-z0-9_\-])(' + _KEY_ALT + r')(\s*[=:]\s*)'
    r'(?:"([^"]*)"|([^\s,;&"\'<>(){}\[\]]+))')
_RE_PHONE = re.compile(r'(?<!\d)(?:\+?86[\s\-]?)?1[3-9]\d{9}(?!\d)')
_RE_ID_CARD = re.compile(r'(?<!\d)\d{17}[\dXx](?!\d)')
_RE_EMAIL = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')
_RE_JWT = re.compile(r'eyJ[A-Za-z0-9_\-.]{10,}')
_RE_HEX = re.compile(r'(?<![0-9A-Fa-f])[0-9A-Fa-f]{32,}(?![0-9A-Fa-f])')
# 经纬度：带 4~7 位小数的十进制数。版本号（1.5.2 / 2026.11.16.7）不会被命中。
_RE_COORD = re.compile(r'(?<![\d.])-?\d{1,3}\.\d{4,7}(?![\d])')


def _json_kv_sub(m: re.Match) -> str:
    key = m.group(1)
    if key.lower() in SENSITIVE_KEYS:
        return '"%s": "%s"' % (key, REDACT)
    return m.group(0)


def _eq_sub(m: re.Match) -> str:
    return '%s%s"%s"' % (m.group(1), m.group(2), REDACT)


def _walk_personal(obj, out: list, depth: int = 0) -> None:
    """把配置里本人相关的字符串收集出来（姓名、学校、账号…）。

    收集到之后在日志正文里也一并抹掉：日志里出现真名的形态是自由的
    （「学生 张三 签到成功」这种），靠键名规则的匹配不到。
    """
    if depth > 6:
        return
    if isinstance(obj, dict):
        for key, value in obj.items():
            low = str(key).lower()
            if isinstance(value, str) and low in PERSONAL_KEYS and 2 <= len(value) <= 24:
                out.append(value)
            else:
                _walk_personal(value, out, depth + 1)
    elif isinstance(obj, list):
        for value in obj[:50]:
            _walk_personal(value, out, depth + 1)


def _harvest_names() -> list[str]:
    names: list[str] = []
    try:
        # Windows 账户名常被当成路径打印出来（C:\\Users\\<账户名>），也要抹
        home = Path.home().name
        if len(home) >= 2:
            names.append(home)
    except (OSError, RuntimeError):
        pass
    for fname in ('ykt.json', 'cx.json', 'cx-accounts.json', 'session.json', 'settings.json'):
        data = _read_json(_config_dir() / fname)
        if data:
            _walk_personal(data, names)
    seen: list[str] = []
    for name in sorted({n.strip() for n in names if n and n.strip()},
                       key=len, reverse=True):
        if name not in seen:
            seen.append(name)
    return seen


def redact(text, names=None) -> str:
    """把一段文本里的凭据与个人信息抹掉。text 可以是任何能 str() 的东西。

    names 默认从配置里现场收集；传 [] 表示只按规则抹（测试与单元调用用）。
    """
    if text is None:
        return ''
    if names is None:
        names = _harvest_names()
    home = ''
    try:
        home = str(Path.home())
    except (OSError, RuntimeError):
        home = ''
    out: list[str] = []
    for line in str(text).replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        s = line
        if home:
            s = s.replace(home, '~')
            s = s.replace(home.replace('\\', '/'), '~')
            s = s.replace(home.replace('/', '\\'), '~')
        s = _RE_JSON_KV.sub(_json_kv_sub, s)
        s = _RE_EQ.sub(_eq_sub, s)
        for name in names:
            if name and name in s:
                s = s.replace(name, REDACT)
        s = _RE_PHONE.sub(REDACT, s)
        s = _RE_ID_CARD.sub(REDACT, s)
        s = _RE_EMAIL.sub(REDACT, s)
        s = _RE_JWT.sub(REDACT, s)
        s = _RE_HEX.sub(REDACT, s)
        s = _RE_COORD.sub(REDACT, s)
        out.append(s)
    return '\n'.join(out)


# ------------------------------------------------------------- 平台与目录
def is_android() -> bool:
    """安卓判定：沿用仓库里现成的信号，不另造一套。

    这个仓库没有专门的平台标志位。现成的判法是 `sys.platform == 'win32'`
    认 Windows（yktcore._NO_WINDOW、hfutlive 都用它），而安卓上 Chaquopy 报的是
    'linux'，光看 sys.platform 分不出来 —— 但 Android 系统给每个进程都注入
    ANDROID_ROOT / ANDROID_DATA，部分构建还有 sys.getandroidapilevel()。
    这三条任一成立就按安卓处理。
    """
    if sys.platform == 'android':
        return True
    if hasattr(sys, 'getandroidapilevel'):
        return True
    return bool(os.environ.get('ANDROID_ROOT') or os.environ.get('ANDROID_DATA')
                or os.environ.get('ANDROID_STORAGE'))


def _platform_text() -> str:
    if sys.platform == 'win32':
        return 'Windows (win32 %s) 架构 %s' % (
            _platform.release(), _platform.machine() or '?')
    if is_android():
        api = ''
        try:
            api = ' API %s' % sys.getandroidapilevel()
        except (AttributeError, OSError):
            api = ''
        return 'Android (linux%s) 架构 %s' % (api, _platform.machine() or '?')
    return '%s %s 架构 %s' % (sys.platform, _platform.release() or '',
                              _platform.machine() or '?')


def _config_dir() -> Path:
    """配置目录现取，不在导入时定死 —— 测试会把它指到临时目录。"""
    return Path(getattr(yktcore, 'CONFIG_DIR', Path('.config')))


def _log_dir() -> Path:
    return Path(getattr(yktcore, 'LOG_DIR', _config_dir() / 'logs'))


def _android_dirs() -> list[Path]:
    """安卓上的候选落地目录：应用的外部私有目录优先。

    依据是 Boot.java：它传给 Python 的配置目录是 `<getFilesDir()>/config`，
    所以 filesDir 就是配置目录的上一级；应用的外部私有目录是同包名的
    Android/data/<pkg>/files。crash.log 也落在那里（CrashHandler.java），
    所以这里排第一，用户连电脑或文件管理器就能直接拿到。
    """
    cfg = _config_dir()
    files_dir = cfg.parent
    pkg = files_dir.parent.name or 'com.hfutone.app'
    roots: list[Path] = []
    ext = os.environ.get('EXTERNAL_STORAGE') or os.environ.get('ANDROID_STORAGE')
    if ext:
        roots.append(Path(ext) / 'Android' / 'data' / pkg / 'files')
    roots.append(Path('/storage/emulated/0') / 'Android' / 'data' / pkg / 'files')
    roots.append(Path('/sdcard') / 'Android' / 'data' / pkg / 'files')
    return roots


def _usable(directory: Path) -> bool:
    """真写一个小文件探一下：只看 os.access 在安卓上会骗人（SELinux 之后才拒）。"""
    probe = directory / ('.hfutone-write-probe-%d' % os.getpid())
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe.write_bytes(b'x')
        return True
    except OSError:
        return False
    finally:
        try:
            probe.unlink()
        except OSError:
            pass


def export_dir() -> Path:
    """报告落到哪：桌面 Downloads → Desktop → 家目录；安卓应用外部私有目录。"""
    if is_android():
        for cand in _android_dirs():
            if _usable(cand):
                return cand
        # 有的 ROM 直接拒写 Android/data：退回应用私有目录，
        # 文件管理器 / 数据线照样拿得到，总比什么都没有强
        if _usable(_config_dir().parent):
            return _config_dir().parent
        if _usable(_config_dir()):
            return _config_dir()
        raise DiagError('安卓上找不到可写目录')
    home = Path.home()
    for cand in (home / 'Downloads', home / 'Desktop', home,
                 Path(tempfile.gettempdir())):
        if cand.is_dir() and _usable(cand):
            return cand
    raise DiagError('找不到可写目录（Downloads / Desktop 都不可用）')


# ----------------------------------------------------------------- 取素材
def _read_json(path: Path):
    try:
        return json.loads(path.read_text('utf-8'))
    except (OSError, ValueError):
        return None


def _version(web_dir: Path) -> str:
    data = _read_json(Path(web_dir) / 'version.json')
    if isinstance(data, dict):
        return str(data.get('version') or '').strip()
    return ''


def _try(fn, default=''):
    try:
        return fn()
    except Exception:                                # noqa: BLE001
        return default


def _yn(value) -> str:
    return '是' if value else '否'


def _wide_width(text) -> int:
    """终端和记事本里中文占两列：按显示宽度对齐，不然一眼就是歪的。"""
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(text))


def _label(text, width: int = 10) -> str:
    return str(text) + ' ' * max(0, width - _wide_width(text))


def _size(n: int) -> str:
    if n >= 1024 * 1024:
        return '%.1fM' % (n / 1024.0 / 1024.0)
    if n >= 1024:
        return '%.0fK' % (n / 1024.0)
    return '%dB' % n


def _uptime() -> str:
    sec = int(max(0.0, time.monotonic() - _T0))
    if sec >= 3600:
        return '%dh%dm' % (sec // 3600, (sec % 3600) // 60)
    if sec >= 60:
        return '%dm%ds' % (sec // 60, sec % 60)
    return '%ds' % sec


def _ago(ts) -> str:
    try:
        ts = float(ts or 0)
    except (TypeError, ValueError):
        return '未知'
    if ts <= 0:
        return '未执行'
    delta = max(0, int(time.time() - ts))
    if delta >= 3600:
        return '%dh 前' % (delta // 3600)
    if delta >= 60:
        return '%dm 前' % (delta // 60)
    return '%ds 前' % delta


def _read_tail(path: Path, k: int, *, line_max: int = LINE_MAX) -> list[str]:
    """读文件末尾 k 行：从后往前按块读，日志再大也不吃内存。"""
    if k <= 0:
        return []
    data = b''
    pos = 0
    try:
        with open(path, 'rb') as fh:
            fh.seek(0, os.SEEK_END)
            pos = fh.tell()
            while pos > 0 and data.count(b'\n') <= k:
                step = min(65536, pos)
                pos -= step
                fh.seek(pos)
                data = fh.read(step) + data
    except OSError:
        return []
    lines = data.decode('utf-8', 'replace').splitlines()
    if pos > 0 and lines:
        lines = lines[1:]                # 第一行是从中间切开的，不要
    # signDetail / configJson 的字段名是判断「能否自动换新码」的唯一线索，
    # 这两行不截断（它们本身也不含值）
    keep = ('signDetail 字段', 'configJson 字段')
    return [ln if any(t in ln for t in keep) else ln[:line_max]
            for ln in lines[-k:]]


def _tail(n: int = LOG_TAIL):
    """最近 n 行日志：按文件名倒序（ykt-YYYYMMDD.log 名字即日期）从新往旧凑。"""
    directory = _log_dir()
    try:
        files = sorted((p for p in directory.glob('ykt-*.log') if p.is_file()),
                       key=lambda p: p.name, reverse=True)
    except OSError:
        return [], []
    if not files:
        return [], []
    chunks: list[list[str]] = []
    used: list[Path] = []
    left = n
    for path in files:
        if left <= 0:
            break
        got = _read_tail(path, left)
        if not got:
            continue
        chunks.insert(0, got)
        used.insert(0, path)
        left -= len(got)
    return used, [ln for chunk in chunks for ln in chunk]


def tail_lines(n: int = LOG_TAIL) -> list[str]:
    """最近 n 行日志（自检与外部调用用）。"""
    return _tail(n)[1]


# ------------------------------------------------------------ 按天 / 按关键字查日志
# 为什么要有：诊断报告只带最近 30 行、每行截到 160 字，想看"两小时前那节课"
# 就得能挑日期、按关键字筛、自己定条数。安卓上日志在应用私有目录里，用户
# 翻不到文件，所以只能在页面里看 —— 这两个函数就是给页面用的。

def log_dates(limit: int = 21) -> list[str]:
    """有日志的日期，新的在前（文件名 ykt-YYYYMMDD.log 本身就带日期）。"""
    try:
        files = sorted((p for p in _log_dir().glob('ykt-*.log') if p.is_file()),
                       key=lambda p: p.name, reverse=True)
    except OSError:
        return []
    out = []
    for p in files[:limit]:
        day = p.stem.replace('ykt-', '')
        if len(day) == 8 and day.isdigit():
            out.append(day)
    return out


def read_log(date: str = '', keyword: str = '', limit: int = 500,
             line_max: int = 500) -> dict:
    """读某一天的日志，按关键字过滤，返回最后 limit 行。

    返回 {dates, date, lines, total, shown}。date 传空就是最近一天；
    传的日期不存在时自动退到最近一天，并在 date 里回真实用的那天。
    """
    dates = log_dates()
    if not dates:
        return {'dates': [], 'date': '', 'lines': [], 'total': 0, 'shown': 0}
    day = str(date or '').replace('-', '').replace('/', '').strip()
    if day not in dates:
        day = dates[0]
    path = _log_dir() / f'ykt-{day}.log'
    kw = str(keyword or '').strip()
    limit = max(1, min(int(limit or 500), 5000))
    hits: list[str] = []
    try:
        with open(path, 'rb') as fh:
            for raw in fh:
                ln = raw.decode('utf-8', 'replace').rstrip('\r\n')
                if not ln:
                    continue
                if kw and kw not in ln:
                    continue
                hits.append(ln[:line_max])
    except OSError as exc:
        return {'dates': dates, 'date': day, 'lines': [],
                'total': 0, 'shown': 0, 'error': str(exc)[:120]}
    return {'dates': dates, 'date': day, 'lines': hits[-limit:],
            'total': len(hits), 'shown': min(len(hits), limit)}


# --------------------------------------------------------------- 报告各段
def _header(web_dir: Path) -> str:
    version = _try(lambda: _version(web_dir) or '未知', '未知')
    lines = [
        '=' * 64,
        'HFUTone 诊断报告',
        '=' * 64,
        '版本      : %s' % version,
        '平台      : %s' % _try(_platform_text, '未知'),
        'Python    : %s' % _try(lambda: _platform.python_version(), '未知'),
        '生成时间  : %s' % _try(
            lambda: datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S %z'),
            '未知'),
        '进程      : pid=%d  本模块已加载 %s  线程 %d 个' % (
            os.getpid(), _uptime(),
            _try(lambda: threading.active_count(), 0)),
        '配置目录  : %s' % _config_dir(),
        '网页目录  : %s' % Path(web_dir),
        '',
        '说明      : 内容已脱敏。token / cookie / sessionid / 密码 / 手机号 /',
        '            真实姓名 / 经纬度都换成了 %s，这份文件可以直接发出去。' % REDACT,
    ]
    return '\n'.join(lines)


def _server_module():
    """取已加载的 web/server 模块。

    正常路径（报告由 /api/diag/export 触发）一定在 sys.modules 里；独立跑诊断
    脚本时才会走到 import，失败就当看不到守护状态，不影响其它段。
    """
    mod = sys.modules.get('server')
    if mod is not None:
        return mod
    try:
        import server as mod                        # noqa: F401
    except Exception:                                # noqa: BLE001
        return None
    return mod


def _thread_brief() -> str:
    def _run():
        names = [t.name for t in threading.enumerate()]
        tail = '…' if len(names) > 12 else ''
        return '%d 个：%s%s' % (len(names), ', '.join(names[:12]), tail)
    return _try(_run, '未知')


def _guard() -> str:
    lines = ['', '-- 守护状态 --']
    mod = _server_module()
    if mod is None:
        lines.append('%s: 未加载（独立诊断，守护状态不可见）' % _label('服务模块'))
        lines.append('%s: %s' % (_label('后台线程'), _thread_brief()))
        return '\n'.join(lines)

    def _ykt():
        snap = mod.YKT.payload()
        return '已登录=%s 身份=%s 在播=%d 错误=%s' % (
            _yn(snap.get('loggedIn')), snap.get('identity') or '?',
            len(snap.get('lessons') or []),
            str(snap.get('error') or '无')[:120])

    def _cx():
        return '已登录=%s 错误=%s 上次扫描=%s' % (
            _yn(getattr(mod.CX, 'logged_in', False)),
            str(getattr(mod.CX, 'error', '') or '无')[:120],
            _ago(getattr(mod.CX, 'last_scan', 0)))

    def _autosign():
        st = mod.AUTOSIGN.status_payload()
        return ('运行=%s 学习通=%s 雨课堂=%s 间隔=%ss IM=%s webhookConfigured=%s' % (
            _yn(st.get('running')), _yn(st.get('cxAutoSign')),
            _yn(st.get('yktAutoSign')), st.get('pollIntervalSec'),
            _yn(st.get('imConnected')),
            # 键名别写成 webhook：脱敏规则会把值抹成 <redacted>，这里要的是「有没有配」
            _yn(st.get('webhookConfigured'))))

    def _im():
        st = mod.CX_IM.status_payload()
        return '连接=%s 状态=%s 收=%s 心跳=%s' % (
            _yn(st.get('connected')), st.get('state') or '?',
            st.get('received'), _ago(st.get('lastHeartbeat')))

    def _live():
        with mod.STATE.lock:
            return 'status=%s 已加载=%s 课=%d 错误=%s' % (
                mod.STATE.status, _yn(mod.STATE.loaded), len(mod.STATE.courses),
                str(mod.STATE.error or '无')[:120])

    def _ppt():
        snap = mod.PPT_RELAY.snapshot()
        return '运行=%s seq=%s' % (_yn(snap.get('running')), snap.get('seq'))

    def _free(lock) -> bool:
        # 扫描/签到拿着锁时（15~17 秒），诊断不该跟着排队
        try:
            if lock is None:
                return True
            if not lock.acquire(blocking=False):
                return False
            lock.release()
            return True
        except Exception:                            # noqa: BLE001
            return True

    for label, fn, holder in (
            ('雨课堂', _ykt, mod.YKT),
            ('学习通', _cx, mod.CX),
            ('自动签到', _autosign, mod.AUTOSIGN),
            ('后端 IM', _im, mod.CX_IM),
            ('直播状态', _live, None),
            ('PPT 抽帧', _ppt, None)):
        try:
            if not _free(getattr(holder, 'lock', None)):
                lines.append('%s: (正忙，这一段跳过)' % _label(label))
                continue
            lines.append('%s: %s' % (_label(label), fn()))
        except Exception as exc:                     # noqa: BLE001
            lines.append('%s: (读取失败 %s)' % (_label(label), str(exc)[:80]))
    lines.append('%s: %s' % (_label('后台线程'), _thread_brief()))
    return '\n'.join(lines)


def _shape(obj, depth: int = 0) -> str:
    """只报结构：键名 + 类型/长度。配置里的值一个都不进报告。"""
    if depth > 4:
        return '…'
    if isinstance(obj, dict):
        items = ['%s:%s' % (k, _shape(v, depth + 1))
                 for k, v in list(obj.items())[:16]]
        return '{' + ', '.join(items) + '}'
    if isinstance(obj, list):
        if not obj:
            return '[]'
        if len(obj) > 3:
            return '[%d 项]' % len(obj)
        return '[%d 项: %s]' % (len(obj), _shape(obj[0], depth + 1))
    if isinstance(obj, bool):
        return 'bool'
    if isinstance(obj, (int, float)):
        return 'num'
    if isinstance(obj, str):
        return 'str(%d)' % len(obj)
    if obj is None:
        return 'null'
    return type(obj).__name__


_SAFE_SETTINGS = (
    ('autoPlay',), ('streams', 'teacher'), ('streams', 'student'),
    ('streams', 'ppt'), ('ppt', 'fps'), ('ppt', 'quality'),
    ('ykt', 'signMode'), ('ykt', 'autoSign'),
    ('cx', 'autoSign'), ('autoSign', 'pollIntervalSec'),
)


def _settings_bits(data: dict) -> str:
    """设置里只有白名单键的值能进报告（它们本身不含个人信息）。"""
    bits: list[str] = []
    for path in _SAFE_SETTINGS:
        node = data
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if node is None:
            continue
        name = '.'.join(path)
        if isinstance(node, bool):
            bits.append('%s=%s' % (name, '是' if node else '否'))
        else:
            bits.append('%s=%s' % (name, node))
    loc = (data.get('cx') or {}).get('location') or {}
    if any(loc.get(k) for k in ('lat', 'lng', 'address')):
        bits.append('cx.location=%s' % REDACT)
    hook = str((data.get('autoSign') or {}).get('webhookUrl') or '')
    # 键名都不叫 webhookUrl：那条规则会把值抹成 <redacted>，这里要的是「有没有配」
    bits.append('autoSign.webhookConfigured=%s' % ('是' if hook else '否'))
    return ' '.join(bits)


def _configs() -> str:
    cfg = _config_dir()
    lines = ['', '-- 配置摘要 --']
    lines.append('目录      : %s' % cfg)
    try:
        names = sorted(p.name for p in cfg.iterdir() if p.is_file())
        lines.append('文件      : %d 个' % len(names))
    except OSError:
        names = []
        lines.append('文件      : (读不到这个目录)')

    detail: dict = {}
    for name in ('ykt.json', 'cx.json', 'cx-accounts.json', 'cx-device.json',
                 'session.json', 'update.json', 'courses.json'):
        raw = _read_json(cfg / name)
        if raw is not None:
            detail[name] = _shape(raw)
    settings = _read_json(cfg / 'settings.json')
    if isinstance(settings, dict):
        detail['settings.json'] = _settings_bits(settings)

    for name in ('ykt.json', 'cx.json', 'cx-accounts.json', 'cx-device.json',
                 'session.json', 'settings.json', 'update.json', 'courses.json',
                 'client-errors.log',
                 'ykt-cookie.txt'):
        path = cfg / name
        try:
            if not path.is_file():
                continue
            size = _size(path.stat().st_size)
        except OSError:
            continue
        extra = detail.get(name) or ''
        lines.append('%-15s: %s%s' % (name, size, ('  ' + extra) if extra else ''))

    try:
        logs = sorted(p.name for p in _log_dir().glob('ykt-*.log'))
    except OSError:
        logs = []
    lines.append('日志      : %d 个 ykt-*.log%s' % (
        len(logs), ('，最新 %s' % logs[-1]) if logs else ''))
    return '\n'.join(lines)


def _logs() -> str:
    used, lines = _tail(LOG_TAIL)
    out = ['', '-- 最近 %d 行日志 --' % LOG_TAIL]
    if used:
        out.append('来源      : %s' % ', '.join(p.name for p in used))
    if not lines:
        out.append('(没有日志文件)')
        return '\n'.join(out)
    out.extend(lines)
    return '\n'.join(out)


def _find_file(name: str) -> Path | None:
    """在候选目录里找一个文件（crash.log 落在应用外部私有目录）。"""
    cands: list[Path] = []
    if is_android():
        cands.extend(_android_dirs())
        cands.append(_config_dir().parent)
    cands.extend([_config_dir(), _config_dir().parent])
    for directory in cands:
        try:
            path = directory / name
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _crash() -> str:
    out = ['', '-- Java 崩溃日志（crash.log）--']
    path = _find_file('crash.log')
    if path is None:
        out.append('(没有找到 crash.log：1.5.2 之前没有 CrashHandler，或没崩过)')
    else:
        out.append('文件      : %s' % path)
        body = _read_tail(path, CRASH_TAIL)
        out.extend(body if body else ['(空文件)'])
    return '\n'.join(out)


def _client_errors() -> str:
    out = ['', '-- 前端错误（client-errors.log）--']
    path = _config_dir() / 'client-errors.log'
    try:
        exists = path.is_file()
    except OSError:
        exists = False
    if not exists:
        out.append('(没有这个文件)')
        return '\n'.join(out)
    body = _read_tail(path, CLIENT_TAIL, line_max=300)
    out.extend(body if body else ['(空文件)'])
    return '\n'.join(out)


def _recent_sign_events() -> str:
    """读取 .config/cx-events.jsonl 末尾 20 条签到历史，方便定位漏签或成功率。"""
    p = core.CONFIG_DIR / 'cx-events.jsonl'
    out = ['', '-- 最近签到记录（最多 20 条）--']
    if not p.is_file():
        out.append('(暂无持久化记录)')
        return '\n'.join(out)
    lines = _read_tail(p, 20)
    if not lines:
        out.append('(暂无持久化记录)')
        return '\n'.join(out)
    for raw in reversed(lines):
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        out.append('%s  [%s/%s] %s: %s (%s)' % (
            ev.get('time') or '--:--:--',
            ev.get('platform') or '?',
            ev.get('trigger') or '轮询',
            ev.get('name') or '?',
            ev.get('status') or '?',
            str(ev.get('detail') or '')[:60],
        ))
    return '\n'.join(out)


SECTION_FNS = (
    ('header', _header),
    ('status', _guard),
    ('events', _recent_sign_events),
    ('config', _configs),
    ('logs', _logs),
    ('crash', _crash),
    ('client', _client_errors),
)


def build_report(web_dir: Path, sections=None) -> str:
    """组装诊断报告（纯文本，已脱敏）。任何一段失败都只影响它自己。

    sections 为空表示全要；否则只拼指定的段（'header'/'status'/'config'/
    'logs'/'crash'/'client'）。header 永远带上，否则报告没有版本和平台。
    """
    web_dir = Path(web_dir)
    want = set(sections) if sections else {k for k, _ in SECTION_FNS}
    want.add('header')
    parts = []
    for name, fn in SECTION_FNS:
        if name not in want:
            continue
        try:
            parts.append(fn(web_dir) if name == 'header' else fn())
        except Exception as exc:                     # noqa: BLE001
            parts.append('(这一段没生成出来：%s)' % str(exc)[:120])
    text = redact('\n'.join(parts))
    return text.rstrip('\n') + '\n'


def export(web_dir: Path, out_dir: Path | None = None) -> Path:
    """把报告写到用户拿得到的地方，返回文件路径。

    失败抛 DiagError（str() 就是能直接显示给用户的短文案）。同一秒连点两次
    会覆盖同一个文件名——报告是快照，留两份没有意义。
    """
    text = build_report(web_dir)
    try:
        directory = Path(out_dir) if out_dir else export_dir()
        directory.mkdir(parents=True, exist_ok=True)
    except DiagError:
        raise
    except OSError as exc:
        raise DiagError('落地目录不可用（%s）' % exc) from None
    path = directory / ('%s%s%s' % (FILE_PREFIX,
                                    datetime.now().strftime(FILE_FMT),
                                    FILE_SUFFIX))
    try:
        path.write_bytes(text.encode('utf-8'))
    except OSError as exc:
        raise DiagError('写不进去：%s（%s）' % (path.name, exc)) from None
    return path