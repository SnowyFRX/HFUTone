"""server_state.py —— 本地服务核心业务状态机（直播 / 雨课堂 / 学习通）。

通过 `_sv()` 延迟读取 `server` 模块全局符号与凭据/设置函数，保证单测对
`server.CRED_DIR`、`server.read_creds` 等的 monkeypatch 行为与拆分前完全一致。
"""
from __future__ import annotations

import json
import socket
import sys
import threading
import time

import autosign
import cxapi
import cxim
import cxinteract
import cxpool
import cxsign
import jwapi
import jwschedule
import ycard
import yktapi
import yktcore
import yktpool
from hfutlive import HfutLive, HfutLiveError, check_intranet, friendly_error


def _sv():
    mod = sys.modules.get('server')
    return mod if mod is not None else sys.modules['__main__']


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.api: HfutLive | None = None
        self.courses: list[dict] = []
        self.courses_at: float = 0.0
        self.loaded = False
        self.loading = False
        self.no_account = False
        self.error = ''
        self.status = '正在初始化…'
        self.username = ''
        self._done = threading.Event()
        self._done.set()
        self.offline = False
        self.cached_at = ''
        self.net = {}
        self.stream_cache: dict[str, tuple[float, list]] = {}
        self.player_pids: list[int] = []          # 我们拉起的播放器，供一键关闭
        self.stream_ttl = 45          # 流地址短时间内不变，缓存 45 秒
        self.auto = {'phase': 'waiting', 'lessonId': '', 'title': '',
                     'message': '等待课程开播', 'players': 0,
                     'playerNames': [], 'at': 0}

    def ensure_api(self, fresh: bool = False) -> HfutLive:
        if getattr(JW, 'school', 'hfut') != 'hfut':
            raise HfutLiveError('当前学校模式不启用合工大教室直播')
        if fresh:
            self.api = None
        if self.api is None:
            u, p = _sv().read_active_jw_creds()
            self.username = u
            if not u or not p:
                raise HfutLiveError(
                    '还没有保存统一认证学号和密码，请先在「工大教务」登录（桌面端也可点右上角「账号」）。')
            self.api = HfutLive(u, p)
        return self.api

    def load(self, force: bool = False) -> None:
        with self.lock:
            if self.loading:
                pending = self._done
            else:
                pending = None
                self.loading = True
                self._done = threading.Event()
                self.error = ''
                self.status = '正在获取最新课表…'
        if pending is not None:
            pending.wait(timeout=30)          # 已经有一轮在跑，等它结束再返回
            return

        # 统一用外层 try/finally 兜底：无论哪个分支提前返回或抛异常，
        # self.loading / self._done 都绝不能泄漏，否则后续 load() 永久卡死。
        try:
            # 非合工大模式（安徽大学 / 免教务）不具备工大教室直播能力：
            # 直接返回空列表，不探工大内网、不读残留 creds.json/courses-cache.json。
            sc = getattr(JW, 'school', 'hfut')
            if sc != 'hfut':
                with self.lock:
                    self.username = ''
                    self.courses = []
                    self.no_account = True
                    self.loaded = True
                    self.offline = False
                    self.error = ''
                    self.status = (
                        '安徽大学模式 · 可使用教务 / 校园卡 / 在线课堂'
                        if sc == 'ahu'
                        else '免教务模式 · 可直接使用雨课堂 / 学习通'
                    )
                return
            # 未登录合工大账号（外校同学或暂不用工大直播）时，若有本地缓存可离线读，
            # 否则直接进入「免工大账号模式」，不花 4 秒探校内网、不报错也不轮询 30 次。
            u, p = _sv().read_creds()
            cached_early = _read_courses_cache() if (not u or not p) else None
            if (not u or not p) and not cached_early:
                with self.lock:
                    self.username = u or ''
                    self.courses = []
                    self.no_account = True
                    self.loaded = True
                    self.offline = False
                    self.error = ''
                    self.status = '免工大账号模式 · 可直接使用雨课堂 / 学习通'
                return

            # 先花 ~4 秒探测校内可达性。校外宽带下 CAS 能过、内网必超时，
            # 直接走离线缓存，省掉 30 秒的登录等待。
            net = check_intranet()
            with self.lock:
                self.net = net
            if not net.get('api'):
                cached = _read_courses_cache()
                if cached:
                    try:
                        with self.lock:
                            self.courses = cached['courses']
                            _ts = str(cached.get('ts') or '未知时间')
                            self.cached_at = _ts
                            self.no_account = not bool(u and p)
                            self.offline = True
                            self.loaded = True
                            self.error = ''
                            self.status = f'离线数据 · {_ts} 缓存'
                        return
                    except Exception as exc:                 # noqa: BLE001
                        yktcore.log(f'[直播] 离线缓存不可用，改走在线加载：{exc}')
                        try:
                            _sv().COURSES_CACHE.unlink()           # 删掉坏缓存，别下次再踩
                        except OSError:
                            pass
                if not u or not p:
                    with self.lock:
                        self.username = u or ''
                        self.courses = []
                        self.no_account = True
                        self.loaded = True
                        self.offline = False
                        self.error = ''
                        self.status = '免工大账号模式 · 可直接使用雨课堂 / 学习通'
                    return

            try:
                api = self.ensure_api(fresh=force)
                if force:
                    api.login(force=True)
                else:
                    api.login()
                courses = api.list_lives()
                with self.lock:
                    self.courses = courses
                    self.courses_at = time.time()
                    self.loaded = True
                    self.no_account = False
                    self.offline = False
                    self.status = f'就绪 · {len(courses)} 场直播'
                try:
                    _sv().COURSES_CACHE.write_text(json.dumps({
                        'ts': time.strftime('%m-%d %H:%M'), 'courses': courses,
                    }, ensure_ascii=False), 'utf-8')
                except OSError:
                    pass
            except Exception as e:                       # noqa: BLE001
                net = check_intranet()
                cached = _read_courses_cache()
                with self.lock:
                    self.net = net
                    self.no_account = not bool(u and p)
                    self.loaded = True
                    self.error = friendly_error(e)
                    if cached and not self.courses:
                        self.courses = cached['courses']
                        _ts2 = str(cached.get('ts') or '未知时间')
                        self.cached_at = _ts2
                        self.offline = True
                        self.status = f'离线数据 · {_ts2} 缓存'
                    else:
                        self.status = '加载失败'
        finally:
            with self.lock:
                self.loading = False
                self._done.set()


def get_streams(api, live_id: str) -> list:
    """带缓存的取流：点播放时省掉一次网络往返（约 200–500ms）。"""
    now = time.time()
    with STATE.lock:
        hit = STATE.stream_cache.get(live_id)
        if hit and now - hit[0] < STATE.stream_ttl:
            return hit[1]
    streams = api.streams(live_id)
    with STATE.lock:
        STATE.stream_cache[live_id] = (now, streams)
        if len(STATE.stream_cache) > 200:
            oldest = min(STATE.stream_cache.items(), key=lambda kv: kv[1][0])[0]
            STATE.stream_cache.pop(oldest, None)
    return streams


def _read_courses_cache() -> dict | None:
    try:
        blob = json.loads(_sv().COURSES_CACHE.read_text('utf-8'))
        if isinstance(blob, dict) and isinstance(blob.get('courses'), list) and blob['courses']:
            return blob
    except (OSError, ValueError, TypeError):
        pass
    return None


def append_client_log(body: dict) -> None:
    """只接收白名单诊断字段；不记录表单正文、凭据或完整请求头。"""
    entry = {
        'at': str(body.get('at') or time.strftime('%Y-%m-%dT%H:%M:%S'))[:40],
        'version': str(body.get('version') or '')[:40],
        'kind': str(body.get('kind') or 'error')[:30],
        'message': str(body.get('message') or '')[:1000],
        'stack': str(body.get('stack') or '')[:4000],
        'source': str(body.get('source') or '')[:500],
        'line': body.get('line') if isinstance(body.get('line'), int) else 0,
        'href': str(body.get('href') or '')[:500],
    }
    line = json.dumps(entry, ensure_ascii=False) + '\n'
    with _sv().CLIENT_LOG_LOCK:
        _sv().CLIENT_LOG.parent.mkdir(parents=True, exist_ok=True)
        # 单文件最多约 512 KB，异常刷屏也不会无限占盘。
        if _sv().CLIENT_LOG.exists() and _sv().CLIENT_LOG.stat().st_size > 512 * 1024:
            _sv().CLIENT_LOG.write_text('', encoding='utf-8')
        with _sv().CLIENT_LOG.open('a', encoding='utf-8') as f:
            f.write(line)


STATE = State()


# --------------------------------------------------------------- 雨课堂会话
class YktState:
    """雨课堂那一栏的会话状态。

    cookie 落在 yktcore.Store（DPAPI 加密），这里只放内存态：课程列表、
    二维码 token、忙碌标记。协议细节全在 src/yktapi.py。
    """

    def __init__(self):
        self.lock = threading.RLock()
        # 主账号始终保持为用户本人（.config/config.json），绝不因多账号操作切走；
        # self.pool 仅作为「帮签副账号池」（室友池）独立存放。
        self._primary = yktapi.Ykt()
        self.pool = yktpool.YktPool()
        self.lessons: list[dict] = []
        self.loaded = False
        self.loading = False
        self.no_account = False
        self.error = ''
        self.busy = False

    @property
    def ykt(self):
        """始终返回主账号（自己）的 Ykt 实例。"""
        return self._primary

    def primary_summary(self) -> dict:
        logged = self.logged_in
        u = dict(self._primary.user) if (logged and self._primary.user) else {}
        uid = str(u.get('userId') or '').strip() if logged else ''
        if logged and not uid:
            try:
                uid = str(yktapi.user_id_from_cookie(self._primary.cookie) or '').strip()
            except Exception:                        # noqa: BLE001
                uid = ''
        return {
            'name': (str(u.get('name') or '').strip() or '主账号') if logged else '未登录',
            'userId': uid,
            'hasApp': bool(logged and self._primary.store.get_app_cookie()),
            'hasWeb': bool(logged and self._primary.store.get_cookie()),
            'loggedIn': logged,
        }

    @property
    def logged_in(self) -> bool:
        return bool(self.ykt.cookie)

    def refresh(self, force: bool = False) -> None:
        """拉一次进行中的课堂。cookie 失效就把状态标成过期。"""
        with self.lock:
            if self.loading:
                return
            self.loading = True
            self.error = ''
        try:
            if not self.logged_in:
                with self.lock:
                    self.lessons = []
                    self.loaded = True
                    self.status_text = '未登录'
                return
            self.ykt.ensure_user()
            rows = self.ykt.on_lesson()
            with self.lock:
                self.lessons = rows
                self.loaded = True
                self.last_refresh_at = time.time()
                self.status_text = f'就绪 · {len(rows)} 节在播'
        except yktapi.AuthExpired as e:
            self.ykt.clear_cookie()              # 凭据死透了，清掉，让用户重扫
            with self.lock:
                self.lessons = []
                self.loaded = True
                self.error = str(e)
                self.status_text = '登录已过期'
        except Exception as e:                   # noqa: BLE001
            with self.lock:
                self.error = str(e)
                self.status_text = '加载失败'
                self.loaded = True
        finally:
            with self.lock:
                self.loading = False

    def start_monitor(self, interval: float = 25.0) -> None:
        """后台盯盘：定时拉一次"进行中的课堂"，让前端那 15 秒一次的 pull
        能拿到最新状态（红点、未签到提示都靠它）。

        签到只有开课那几分钟有效，界面停在直播那栏也该被叫起来。
        """
        if getattr(self, '_monitor_on', False):
            return
        self._monitor_on = True

        def loop():
            while True:
                time.sleep(interval)
                try:
                    if not self.logged_in or self.busy:
                        continue
                    if not _POWER_STATE.get('online', True):
                        continue
                    if 'AUTOSIGN' in globals() and AUTOSIGN.is_sleeping():
                        continue
                    # 后台态完全交给具备教务课表感知的 AUTOSIGN._poll_loop 统一调度：
                    # 既砍掉全天每 50s 的无差别射频唤醒，又彻底消除与 AUTOSIGN 抢 YKT.busy 导致跳过签到的隐患。
                    if not _POWER_STATE.get('foreground', True):
                        continue
                    if time.time() - float(getattr(self, 'last_refresh_at', 0.0) or 0.0) < 12.0:
                        continue
                    self.refresh()
                except Exception:            # noqa: BLE001  后台线程不能因为一次失败就死
                    pass

        threading.Thread(target=loop, name='ykt-monitor', daemon=True).start()

    def payload(self) -> dict:
        with self.lock:
            return {
                'loggedIn': self.logged_in,
                'status': getattr(self, 'status_text', '未登录'),
                'error': self.error,
                'loaded': self.loaded,
                'busy': self.busy,
                'lessons': self.lessons,
                'user': dict(self.ykt.user) if self.ykt.user else {},
                'identity': 'app' if self.ykt.app_identity else 'web',
            }


YKT = YktState()

# 身份恢复必须放在模块导入这一层：打包入口是 app_qt.pyw，Qt 自己起服务，
# 根本不走 main()。放 main() 里等于永不执行，App 登录重启后就白做（identity
# 退回 web，界面上看着"什么也没变"）。
try:
    yktcore.restore_identity(YKT.ykt.store)
    if yktcore.APP_IDENTITY:
        yktcore.set_app_uid(str((YKT.ykt.user or {}).get('userId') or ''))
except Exception:                                    # noqa: BLE001
    pass


class AppLoginState:
    """雨课堂 App 登录的临时状态（方案 A）。

    支持三种登录方式（kind）：1=手机号+密码  2=邮箱+密码  3=手机号+短信验证码。
    短信那条是两步，每步都要一次人机验证：
        1) stage='send'   —— 发码，POST /api/v3/user/code/send
        2) stage='login'  —— 核码 + 登录，POST /code/verify 再 POST /login/app
    `stage` 就是告诉 callback 这次滑完的人机验证该拿去哪一步用。

    账号密码/验证码只在内存里放几分钟，用完立刻清掉，不落盘。
    """

    def __init__(self):
        self.lock = threading.RLock()
        self.account = ''
        self.password = ''
        self.kind = 1
        self.stage = ''              # ''/send/login —— 这次人机验证给哪一步用
        self.state = 'idle'          # idle/waiting/sent/verifying/ok/fail
        self.message = ''
        self.user = {}
        self.verify = {}             # verify_identity() 的结果
        self.target_account_id = ''  # 非空 = 给指定帮签副账号重登
        self.create_helper = False   # True = 登录成功后新建帮签副账号，不碰主账号
        self.target_remark = ''      # 新增帮签副账号的备注名
        self.at = 0.0

    def begin(self, account: str, password: str, kind: int = 1,
              stage: str = 'login', target_account_id: str = '',
              create_helper: bool = False, target_remark: str = '') -> None:
        with self.lock:
            self.account = account
            self.password = password
            self.kind = kind
            self.stage = stage
            self.state = 'waiting'
            self.message = '等待人机验证'
            self.user = {}
            self.verify = {}
            self.target_account_id = str(target_account_id or '').strip()
            self.create_helper = bool(create_helper)
            self.target_remark = str(target_remark or '').strip()[:24]
            self.at = time.time()

    def mark_sent(self) -> None:
        with self.lock:
            self.state = 'sent'
            self.password = ''
            self.stage = ''
            self.message = '验证码已发送'

    def mark_sending(self, message: str = '正在发送验证码…') -> None:
        with self.lock:
            self.state = 'sending'
            self.message = message

    def clear(self) -> None:
        with self.lock:
            self.account = ''
            self.password = ''
            self.stage = ''
            self.state = 'idle'
            self.message = ''
            self.target_account_id = ''
            self.create_helper = False
            self.target_remark = ''

    def payload(self) -> dict:
        with self.lock:
            return {'ok': True, 'state': self.state, 'message': self.message,
                    'account': self.account, 'stage': self.stage,
                    'kind': self.kind, 'user': dict(self.user),
                    'verify': dict(self.verify),
                    'targetAccountId': self.target_account_id,
                    'isHelper': bool(self.create_helper or self.target_account_id),
                    'at': self.at}


APPLOGIN = AppLoginState()


class QrLoginState:
    """雨课堂微信扫码登录会话状态（同时支持主账号与帮签副账号）。"""

    def __init__(self):
        self.lock = threading.RLock()
        self.token = ''
        self.target_account_id = ''
        self.create_helper = False
        self.target_remark = ''
        self.at = 0.0

    def begin(self, token: str, target_account_id: str = '',
              create_helper: bool = False, target_remark: str = '') -> None:
        with self.lock:
            self.token = str(token or '').strip()
            self.target_account_id = str(target_account_id or '').strip()
            self.create_helper = bool(create_helper)
            self.target_remark = str(target_remark or '').strip()[:24]
            self.at = time.time()

    def clear(self) -> None:
        with self.lock:
            self.token = ''
            self.target_account_id = ''
            self.create_helper = False
            self.target_remark = ''


QRLOGIN = QrLoginState()


def _commit_helper_store(tmp_store: yktcore.Store, user: dict,
                         target_aid: str = '', remark: str = '') -> tuple[str, str]:
    """把临时登录凭据落盘为帮签副账号（自动去重主账号与已有室友槽位）。

    返回 (account_id, note)。若登录的是主账号本人或账号池已满，返回 ('', 提示文案)。
    若目标室友槽位已存在，合并写入新凭据而不覆盖原有另一套凭据与 device_uuid。
    """
    uid = str((user or {}).get('userId') or '').strip()
    primary_uid = YKT.primary_summary().get('userId') or ''
    if not target_aid and uid and primary_uid and uid == primary_uid:
        try:
            tmp_store.path.unlink(missing_ok=True)
        except OSError:
            pass
        return '', '该账号已是当前主账号，无需重复加入帮签池'

    aid = target_aid or (YKT.pool.find_by_user_id(uid) if uid else '')
    if not aid:
        try:
            aid = YKT.pool.create_helper(
                name=remark or str((user or {}).get('name') or ''),
                user_id=uid,
            )
        except ValueError as exc:
            try:
                tmp_store.path.unlink(missing_ok=True)
            except OSError:
                pass
            return '', str(exc)
    dst = YKT.pool.store_path(aid)
    try:
        same_file = (tmp_store.path.resolve() == dst.resolve())
    except OSError:
        same_file = False
    if not same_file:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            # 目标室友已有独立配置文件：合并新凭据，保留原 device_uuid / checked 与另一套凭据
            dst_store = yktcore.Store(dst)
            raw_new = tmp_store.read_raw()
            if raw_new.get('app_cookie'):
                dst_store.save_app_cookie(str(raw_new['app_cookie']))
            if raw_new.get('cookie'):
                dst_store.save_cookie(str(raw_new['cookie']))
            if 'app_identity' in raw_new:
                dst_store.save_app_identity(bool(raw_new['app_identity']))
            if isinstance(raw_new.get('user'), dict) and raw_new['user']:
                dst_store.save_user(raw_new['user'])
            try:
                tmp_store.path.unlink(missing_ok=True)
            except OSError:
                pass
        else:
            try:
                tmp_store.path.replace(dst)
            except OSError:
                try:
                    dst.write_bytes(tmp_store.path.read_bytes())
                    tmp_store.path.unlink(missing_ok=True)
                except OSError:
                    pass
    with YKT.pool._lock:
        YKT.pool._instances.pop(aid, None)
    YKT.pool.update_user_meta(aid, user or {}, remark=remark)
    return aid, ''


# ------------------------------------------------------------- 学习通签到
def _cx_priority_names() -> list[str]:
    """当前时段正在上的课程名，扫描时置顶。JW 是后初始化的，取值时才引用。"""
    try:
        return jwschedule.schedule_context(
            JW.cached_payload(cached=True)).get('activeNames') or []
    except Exception:                                    # noqa: BLE001
        return []


def _apply_cx_signer_settings(signer) -> None:
    """把设置灌进任意一个 signer（每个账号 slot 与无账号 fallback 都走这里）。"""
    cx_cfg = _sv().read_settings()['cx']
    signer.default_location = dict(cx_cfg['location'] or {})
    signer.probe_warn_km = float(cx_cfg.get('probeWarnKm') or 5.0)
    signer.map_key = str(cx_cfg.get('mapKey') or '')
    signer.place_switch_km = float(cx_cfg.get('placeSwitchKm') or 10.0)
    signer.scan_inactive = bool(cx_cfg.get('scanInactive', True))
    by_id = {x['id']: x for x in (cx_cfg.get('locations') or [])}
    signer.primary_location = dict(by_id.get(cx_cfg.get('primaryId')) or {})
    signer.secondary_location = dict(by_id.get(cx_cfg.get('secondaryId')) or {})
    signer.extra_courses = list(cx_cfg.get('extraCourses') or [])
    signer.priority_names_fn = _cx_priority_names


def _init_cx_signer(signer) -> None:
    """CxPool 创建新账号 slot 时注入设置，避免切号后设置丢失。"""
    _apply_cx_signer_settings(signer)


class CxState:
    """学习通签到状态。协议在 src/cxapi.py + cxsign.py，这里只管并发和缓存。

    多账号下 signer 是动态属性：永远指向 CxPool 当前账号的 slot。
    没有账号时返回纯内存 fallback，绝不重建 cx.json。
    """

    def __init__(self, pool=None):
        self.lock = threading.RLock()
        self.pool = pool
        self._fallback_signer = None
        self.qr_uuid = ''
        self.qr_enc = ''
        self.qr_state = 'idle'
        self.qr_msg = ''
        self.qr_born = 0.0
        self.last_scan = 0.0
        self.error = ''

    @property
    def signer(self):
        slot = self.pool.active() if self.pool is not None else None
        if slot is not None:
            return slot.signer
        if self._fallback_signer is None:
            uid = getattr(self.pool, 'unique_id', '') if self.pool is not None else ''
            store = cxapi.CxStore(path=None, unique_id=uid, persist=False)
            api = cxapi.Cx(store=store)
            self._fallback_signer = cxsign.CxSigner(api=api, signed_path=None)
            _apply_cx_signer_settings(self._fallback_signer)
        return self._fallback_signer

    @property
    def logged_in(self) -> bool:
        return self.signer.ready

    def payload(self) -> dict:
        """给前端的一份完整快照。不触发网络请求，扫不扫由 /api/cx/scan 决定。"""
        with self.lock:
            try:
                prof = self.signer.profile()
            except Exception:                        # noqa: BLE001
                prof = {'ok': False}
            snap = self.signer._snapshot()
            return {
                'ok': True,
                'loggedIn': self.logged_in,
                'profile': prof,
                'courses': snap.get('courses') or [],
                'signs': snap.get('signs') or [],
                'lastScan': self.last_scan,
                'error': self.error,
                'qr': {'state': self.qr_state, 'msg': self.qr_msg,
                       'uuid': self.qr_uuid},
            }

    def sync_location(self) -> None:
        """把设置灌给当前账号的签到器；每次扫描/签到前调一次。"""
        _apply_cx_signer_settings(self.signer)

    def sync_extra_courses(self) -> None:
        """与 sync_location 同源：手动加课也在 _apply_cx_signer_settings 里同步。"""
        _apply_cx_signer_settings(self.signer)

    def scan(self, force: bool = True, fast: bool = False) -> dict:
        with self.lock:
            try:
                self.sync_location()
                self.sync_extra_courses()
                data = self.signer.scan(force=force, fast=fast)
                self.last_scan = time.time()
                self.error = '' if data.get('ok') else str(data.get('error') or '')
                if data.get('ok') and 'AUTOSIGN' in globals():
                    AUTOSIGN.sync_cx_signs(data.get('signs') or [])
                return data
            except Exception as exc:                 # noqa: BLE001
                self.error = friendly_error(exc)
                return {'ok': False, 'courses': [], 'signs': [], 'error': self.error}


CX_POOL = cxpool.CxPool(yktcore.CONFIG_DIR, init_signer_fn=_init_cx_signer)
CX = CxState(pool=CX_POOL)
CX_INTERACT = cxinteract.CxInteractService()


def _on_backend_im_activities(items: list[dict], realtime: bool,
                              account_uid: str = '') -> None:
    """后端环信长连接收到群聊签到后，直接并入列表并触发秒签（不依赖 WebView）。"""
    added = cxsign.set_chat_signs(items, account_uid=account_uid)
    if realtime and items:
        with CX.lock:
            signer = CX.signer
            cur_uid = str(getattr(signer.api, 'uid', '') or '')
        if (not account_uid or account_uid == cur_uid) and hasattr(signer, 'upsert_im_sign'):
            for raw in items:
                signer.upsert_im_sign(raw)
    queued = AUTOSIGN.on_im_events(items, realtime=realtime, account_uid=account_uid)
    if added or queued:
        tag = '实时推送' if realtime else '漫游补录'
        yktcore.log(f'[后端IM] {tag}：新增 {added} 条，入秒签队 {queued} 条')


_AUTO_QUIZ_LOCK = threading.Lock()
_AUTO_QUIZ_EVENTS: dict[tuple[str, str], threading.Event] = {}
_AUTO_QUIZ_PRE_NOTIFIED: set[tuple[str, str]] = set()
_AUTO_QUIZ_PRE_NOTIFY_MIN_SEC = 5.0


def _cancel_auto_quiz(uid: str, active_id: str) -> None:
    """毫秒级唤醒并取消指定随堂练习的定时自动交题等待线程。"""
    key = (str(uid or ''), str(active_id or '').strip())
    with _AUTO_QUIZ_LOCK:
        ev = _AUTO_QUIZ_EVENTS.get(key)
    if ev is not None:
        ev.set()


def _cancel_all_auto_quiz(uid: str | None = None) -> None:
    """关闭开关或账号登出/移除时，一次性唤醒并取消待提交线程（支持按 uid 过滤）。"""
    target = str(uid or '').strip() if uid is not None else ''
    with _AUTO_QUIZ_LOCK:
        if target:
            evs = [ev for (u, _aid), ev in _AUTO_QUIZ_EVENTS.items() if u == target]
            _AUTO_QUIZ_PRE_NOTIFIED.difference_update(
                [k for k in _AUTO_QUIZ_PRE_NOTIFIED if k[0] == target])
        else:
            evs = list(_AUTO_QUIZ_EVENTS.values())
            _AUTO_QUIZ_PRE_NOTIFIED.clear()
    for ev in evs:
        ev.set()


def _maybe_schedule_auto_quiz(api, items: list[dict]) -> None:
    """当用户开启「自动交随堂练习」时，按雨课堂同款限时尾声策略自动填入并定时提交（零 AI 依赖）。"""
    try:
        cfg = _sv().read_settings()
        if not (cfg.get('cx') or {}).get('autoQuiz'):
            return
    except Exception:                                    # noqa: BLE001
        return
    uid = str(getattr(api, 'uid', '') or '')
    if not uid:
        return
    for raw in (items or []):
        if cxapi._int(raw.get('type'), 0) != 42:
            continue
        if raw.get('answered') or raw.get('expired'):
            continue
        if cxapi._int(raw.get('status'), 1) != 1:
            continue
        aid = str(raw.get('activeId') or '').strip()
        if not aid or not CX_INTERACT.should_auto_attempt(uid, aid):
            continue
        snap = dict(raw)
        found_ts = time.time()
        cancel_ev = threading.Event()
        with _AUTO_QUIZ_LOCK:
            old_ev = _AUTO_QUIZ_EVENTS.get((uid, aid))
            if old_ev is not None:
                old_ev.set()
            _AUTO_QUIZ_EVENTS[(uid, aid)] = cancel_ev

        def _worker(target_api=api, target_item=snap, target_aid=aid, target_uid=uid,
                    t0=found_ts, ev=cancel_ev):
            import random
            key = (target_uid, target_aid)
            try:
                cur_cfg = _sv().read_settings()
                subj_mode = str((cur_cfg.get('cx') or {}).get('autoQuizSubjective') or 'skip_notify')
                ai_cfg = cur_cfg.get('ai') or {}
                jitter = random.uniform(-0.04, 0.04)
                prep = CX_INTERACT.prepare_auto_quiz(
                    target_api, target_item, found_at=t0, jitter=jitter,
                    subjective_mode=subj_mode, ai_cfg=ai_cfg,
                )
                course_lbl = str(target_item.get('courseName') or '').strip()
                quiz_lbl = str(target_item.get('name') or '随堂练习').strip()
                ev_name = (f'{course_lbl} · {quiz_lbl}'
                           if (course_lbl and course_lbl not in quiz_lbl) else quiz_lbl)
                if not prep.get('ready'):
                    if prep.get('retryable'):
                        CX_INTERACT.reset_auto_attempt(target_uid, target_aid)
                    yktcore.log(
                        f'[学习通][自动交题] activeId={target_aid} 跳过：{prep.get("msg")}')
                    if prep.get('needNotify'):
                        try:
                            AUTOSIGN._record(
                                'cx', 'notice', ev_name,
                                str(prep.get('notifyReason') or prep.get('msg') or '含简答题，请手动处理'),
                                trigger='随堂练习提醒',
                                notify=True,
                                ref_id=target_aid,
                            )
                        except Exception as nexc:        # noqa: BLE001
                            yktcore.log(f'[学习通][自动交题] 推送主观题提醒失败：{nexc}')
                    return
                submit_at = float(prep.get('submitAt') or time.time())
                eta_str = time.strftime('%H:%M:%S', time.localtime(submit_at))
                yktcore.log(
                    f'[学习通][自动交题] activeId={target_aid} 已就绪（{prep.get("reason")}），'
                    f'预计 {eta_str} 提交 {prep.get("filled")} 题')
                # 单次精准睡眠：零轮询 CPU 唤醒，手动提交或关开关时由 ev.set() 毫秒级打断
                rem = submit_at - time.time()
                if (rem > _AUTO_QUIZ_PRE_NOTIFY_MIN_SEC
                        and not CX_INTERACT.is_submitted(target_uid, target_aid)
                        and not ev.is_set()):
                    need_pre_notify = False
                    with _AUTO_QUIZ_LOCK:
                        if key not in _AUTO_QUIZ_PRE_NOTIFIED:
                            if len(_AUTO_QUIZ_PRE_NOTIFIED) > 500:
                                _AUTO_QUIZ_PRE_NOTIFIED.clear()
                            _AUTO_QUIZ_PRE_NOTIFIED.add(key)
                            need_pre_notify = True
                    if need_pre_notify:
                        try:
                            used_ai = bool(prep.get('usedAi'))
                            filled_n = prep.get('filled') or 0
                            AUTOSIGN._record(
                                'cx', 'notice', ev_name,
                                f'即将于 {eta_str} 自动提交（共 {filled_n} 题'
                                + ('，含 AI 作答' if used_ai else '')
                                + '；提前手动提交后后台将不再自动提交）',
                                trigger='AI 随堂练习预告' if used_ai else '随堂练习自动交题预告',
                                notify=True,
                                ref_id=target_aid,
                            )
                        except Exception as nexc:        # noqa: BLE001
                            yktcore.log(f'[学习通][自动交题] 推送提交预告失败：{nexc}')
                if rem > 0 and not CX_INTERACT.is_submitted(target_uid, target_aid):
                    ev.wait(timeout=rem)
                if CX_INTERACT.is_submitted(target_uid, target_aid):
                    CX_INTERACT.clear_auto_schedule(target_uid, target_aid)
                    return
                try:
                    latest_cx = (_sv().read_settings().get('cx') or {})
                    if not latest_cx.get('autoQuiz'):
                        CX_INTERACT.reset_auto_attempt(target_uid, target_aid)
                        yktcore.log(f'[学习通][自动交题] activeId={target_aid} 已取消（开关已关闭）')
                        return
                    if prep.get('hasSubjective'):
                        latest_subj = str(latest_cx.get('autoQuizSubjective') or 'skip_notify')
                        if latest_subj != subj_mode:
                            CX_INTERACT.reset_auto_attempt(target_uid, target_aid)
                            yktcore.log(
                                f'[学习通][自动交题] activeId={target_aid} 已取消（简答题策略已变更为 {latest_subj}）')
                            return
                except Exception as cexc:                # noqa: BLE001
                    yktcore.log(f'[学习通][自动交题] 复检开关状态异常：{cexc}')
                if ev.is_set():
                    CX_INTERACT.clear_auto_schedule(target_uid, target_aid)
                    return
                res = CX_INTERACT.quiz_submit(
                    target_api, prep['courseId'], prep['classId'], target_aid, prep['answers'])
                CX_INTERACT.clear_auto_schedule(target_uid, target_aid)
                yktcore.log(
                    f'[学习通][自动交题] activeId={target_aid} '
                    f'ok={res.get("ok")} msg={res.get("msg")}')
                try:
                    if res.get('ok'):
                        used_ai = bool(prep.get('usedAi'))
                        AUTOSIGN._record(
                            'cx', 'answered', ev_name,
                            f'已自动提交（共 {prep.get("filled") or 0} 题' + ('，含 AI 作答）' if used_ai else '）'),
                            trigger='AI 随堂练习作答' if used_ai else '随堂练习自动交题',
                            notify=True,
                            ref_id=target_aid,
                        )
                    elif res.get('code') == 'already_submitted' or res.get('alreadySubmitted'):
                        yktcore.log(f'[学习通][自动交题] activeId={target_aid} 已被手动提交，静默跳过')
                    elif res.get('code') == 'ended':
                        yktcore.log(f'[学习通][自动交题] activeId={target_aid} 已结束，跳过')
                    else:
                        AUTOSIGN._record(
                            'cx', 'failed', ev_name,
                            f'自动交题失败：{res.get("msg") or "未知错误"}',
                            trigger='随堂练习自动交题',
                            notify=True,
                            ref_id=target_aid,
                        )
                except Exception:                        # noqa: BLE001
                    pass
            except Exception as exc:                     # noqa: BLE001
                CX_INTERACT.reset_auto_attempt(target_uid, target_aid)
                CX_INTERACT.clear_auto_schedule(target_uid, target_aid)
                yktcore.log(f'[学习通][自动交题] activeId={target_aid} 异常：{exc}')
            finally:
                CX_INTERACT.clear_auto_schedule(target_uid, target_aid)
                with _AUTO_QUIZ_LOCK:
                    if _AUTO_QUIZ_EVENTS.get(key) is ev:
                        _AUTO_QUIZ_EVENTS.pop(key, None)

        threading.Thread(target=_worker, name=f'cx-autoquiz-{aid}', daemon=True).start()


def _on_backend_im_interaction(item: dict, account_uid: str = '') -> None:
    """后端环信收到课堂互动（非签到）通知：写缓存，并在开启自动交题时异步触发。"""
    try:
        uid = str(account_uid or '')
        api = None
        if uid:
            slot = CX_POOL.get(uid)
            if slot and getattr(slot, 'signer', None):
                api = slot.signer.api
        if api is None:
            try:
                api = CX.signer.api
                if not uid:
                    uid = str(api.uid or '')
            except Exception:                            # noqa: BLE001
                api = None
        CX_INTERACT.record_activity(uid, item, source='im')
        yktcore.log(
            f'[后端IM] 收到课堂互动 type={item.get("type")} '
            f'name={item.get("name")}')
        if api is not None and cxapi._int(item.get('type'), 0) == 42:
            _maybe_schedule_auto_quiz(api, [item])
    except Exception as exc:                             # noqa: BLE001
        yktcore.log(f'[后端IM] 记录互动事件异常：{exc}')


# 扫码新增副账号用的临时会话：绝不写 .config/cx.json，确认成功后才转正。
_QR_ADD = {'store': None, 'api': None, 'uuid': '', 'enc': '', 'remark': ''}
# P0-1（2026-12-17 第三轮审查）：普通扫码登录同样走临时 store，
# 这里必须有自己的会话槽。上一轮只写了用法没写定义，/api/cx/qr 每次都 NameError。
_QR_NORMAL = {'store': None, 'api': None}


def _cx_accounts_payload() -> dict:
    meta = CX_POOL.list_accounts()
    rows = []
    for a in meta.get('accounts') or []:
        uid = str(a.get('uid') or '')
        slot = CX_POOL.get(uid)
        rows.append({
            'uid': uid,
            'name': str(a.get('name') or ''),
            'remark': str(a.get('label') or ''),
            'school': str(a.get('school') or ''),
            'loggedIn': bool(slot is not None and slot.api.ready),
            'hasFace': bool(cxapi.has_local_face(uid)),
            'status': str(a.get('status') or 'ok'),
        })
    return {
        'ok': True,
        'primaryUid': str(meta.get('primary_uid') or ''),
        'activeUid': str(meta.get('active_uid') or ''),
        'epoch': int(meta.get('epoch') or CX_POOL.epoch),
        'accounts': rows,
    }


def _cx_promote_login_if_needed(api) -> bool:
    """把临时 store 的登录态落到 cx-acc-<uid>.json，并重建该账号的 slot。

    返回 True 表示活跃账号从旧 uid 换成了另一个 uid（调用方要跑切号重置）。

    P0-2（2026-12-17 第三轮审查）：上一版在 `active_uid == uid` 时直接 return ''，
    前提是「cookie 已经写回它自己的文件」—— 那个前提在改成临时 store 登录之后
    已经不成立：临时 store 是纯内存（persist=False），不落盘就等于凭据被 GC 丢弃。
    症状是同号登出/过期后重登，接口回 ok=True 但 loggedIn 仍 False。

    现在「落盘」与「是否换号」拆开：
      · 无论同号还是换号，一律 add_from_temp_store 落盘 + 驱逐旧 slot；
      · 只有 old_active 与 uid 不同，才返回 True 触发切号重置。
    """
    uid = str(getattr(api, 'uid', '') or '').strip()
    if not uid:
        return False
    old_active = str(CX_POOL.active_uid() or '').strip()
    user_info = {'uid': uid, 'name': getattr(api, 'name', ''),
                 'school': getattr(api, 'school', '')}
    CX_POOL.add_from_temp_store(api.store, user_info, make_active=True)
    # 临时登录用的是 cx-block-add.json，落盘后顺手清掉目标账号与临时登录的旧封禁
    for _bp in (yktcore.CONFIG_DIR / f'cx-block-{uid}.json',
                yktcore.CONFIG_DIR / 'cx-block-add.json'):
        try:
            cxapi.clear_block(_bp)
        except Exception:                            # noqa: BLE001
            pass
    return bool(old_active and old_active != uid)


def _reset_cx_runtime_for_switch() -> None:
    """切号/删当前号后统一重置：自动签到、互动缓存、IM 长连接、前端快照。"""
    _cancel_all_auto_quiz()
    if 'AUTOSIGN' in globals():
        AUTOSIGN.reset_cx_state()
    CX.last_scan = 0.0
    CX.error = ''
    CX_INTERACT.clear_cache()
    # P1-4：切号必须清空群聊签到池，否则旧号的消息会串进新号的列表
    try:
        _cleared = cxsign.clear_chat_signs()
        if _cleared:
            yktcore.log(f'[学习通] 切号清空群聊签到池 {_cleared} 条')
    except Exception:                                # noqa: BLE001
        pass
    if 'CX_IM' in globals():
        CX_IM.reset_for_account_switch()
        CX_IM.notify_login_changed()
    if 'AUTOSIGN' in globals():
        AUTOSIGN.resume()


_POWER_STATE = {'foreground': True, 'online': True}


_LAST_NET_PROBE = 0.0


def _probe_network() -> bool:
    """轻量探测业务域名与外网；只用于纠正前端漏报的联网状态（最坏 <=2.1s，不阻塞生命周期接口）。"""
    for host in ('a1-vip6.easecdn.com', 'mobilelearn.chaoxing.com', 'www.baidu.com'):
        try:
            with socket.create_connection((host, 443), timeout=0.7):
                return True
        except OSError:
            continue
    return False


def _cx_im_should_connect() -> tuple[bool, str]:
    """根据网络、深夜休眠、前后台与自动签到开关决定是否维持环信长连接。"""
    global _LAST_NET_PROBE
    # 学习通账号被风控限制期间连 IM 也是白撞墙，直接停到解除时间
    try:
        until = cxapi.blocked_until(getattr(CX.signer.api, 'block_path', None))
    except Exception:                                # noqa: BLE001
        until = 0.0
    if until:
        return False, ('学习通账号受限，' +
                       time.strftime('%m-%d %H:%M', time.localtime(until)) + ' 解除')
    if not _POWER_STATE.get('online', True):
        # 安卓 WebView 切网时 online 事件可能不触发，前端会一直报 offline。
        # 每 30 秒自己探一次外网，通了就恢复，不把长连接永久卡在 paused。
        now = time.time()
        if now - _LAST_NET_PROBE >= 30.0:
            _LAST_NET_PROBE = now
            if _probe_network():
                _POWER_STATE['online'] = True
                yktcore.log('[后端IM] 前端漏报网络恢复，主动探测成功，恢复连接')
            else:
                return False, '等待网络恢复'
        else:
            return False, '等待网络恢复'
    cfg = _sv().read_settings()
    if 'AUTOSIGN' in globals() and AUTOSIGN.is_sleeping(cfg):
        return False, '夜间休眠（07:00 恢复）'
    if not _POWER_STATE.get('foreground', True):
        cx_cfg = cfg.get('cx') or {}
        if not bool(cx_cfg.get('autoSign')) and not bool(cx_cfg.get('autoQuiz')):
            return False, '后台省电暂停'
    return True, ''


def _on_autosign_location_used(item: dict, used_loc: dict) -> None:
    """后台自动位置签到成功后，把所用坐标同步写入课程位置记忆。"""
    cid = str(item.get('courseId') or '').strip()
    if not cid or used_loc.get('lat') is None or used_loc.get('lng') is None:
        return
    stamp = time.strftime('%m-%d %H:%M', time.localtime())
    entry = {
        'address': str(used_loc.get('address') or '').strip()[:120],
        'lat': float(used_loc['lat']),
        'lng': float(used_loc['lng']),
        'at': stamp,
        'courseName': str(item.get('courseName') or '').strip()[:60],
    }
    _sv().write_settings({'cx': {'locationMemory': {cid: entry}}})


def _set_power_state(foreground=None, online=None,
                     network_changed: bool = False,
                     wake: bool = False) -> dict:
    global _LAST_NET_PROBE
    prev_fg = bool(_POWER_STATE['foreground'])
    prev_on = bool(_POWER_STATE['online'])
    if isinstance(foreground, bool):
        _POWER_STATE['foreground'] = foreground
    if isinstance(online, bool):
        _POWER_STATE['online'] = online
        if not online:
            # 刚报断网时先给 30 秒宽限，别被主动探测立刻改回在线
            _LAST_NET_PROBE = time.time()
    try:
        if network_changed or ((not prev_on) and _POWER_STATE['online']):
            CX_IM.notify_network_changed()
        elif wake or ((not prev_fg) and _POWER_STATE['foreground']):
            CX_IM.notify_policy_changed()
            CX_IM.ensure_connected()
        else:
            CX_IM.notify_policy_changed()
    except Exception:                                  # noqa: BLE001
        pass
    try:
        AUTOSIGN.notify_settings_changed()
    except Exception:                                  # noqa: BLE001
        pass
    # 切回前台瞬间：若雨课堂已登录且有网，顺手后台补刷一次，零体感延迟
    if (not prev_fg) and _POWER_STATE['foreground'] and _POWER_STATE['online']:
        if YKT.logged_in and not YKT.busy:
            threading.Thread(target=YKT.refresh, daemon=True).start()
    return dict(_POWER_STATE)


def _today_priority_courses() -> list[str]:
    """返回今日教务课表（优先正在上/即将上的课）课程名列表，供 IM 漫游置顶排序。"""
    try:
        jw_data = JW.cached_payload(cached=True)
        out: list[str] = []
        seen: set[str] = set()
        for nm in (jwschedule.schedule_context(jw_data).get('activeNames') or []):
            s = str(nm or '').strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        for row in (jwschedule.today_courses(jw_data) or []):
            s = str((row or {}).get('name') or '').strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out
    except Exception:                                  # noqa: BLE001
        return []


CX_IM = cxim.BackendIMClient(
    get_cx_state=lambda: CX,
    on_activities=_on_backend_im_activities,
    should_connect=_cx_im_should_connect,
    priority_courses_fn=_today_priority_courses,
    on_interaction=_on_backend_im_interaction,
    on_connecting=_sv()._on_im_connecting,
)

try:
    _init_jw_cfg = (_sv().read_settings().get('jw') or {})
except Exception:                                            # noqa: BLE001
    _init_jw_cfg = {}
JW = jwapi.JwClient(
    get_credentials=_sv().read_active_jw_creds,
    school=jwapi.normalize_school(_init_jw_cfg.get('school')),
)
try:
    if JW.school == 'hfut':
        JW.use_webvpn = bool(_init_jw_cfg.get('webVpn'))
except Exception:                                            # noqa: BLE001
    pass

# 安大校园卡客户端：token 缓存在 .config/ycard.json，密码单独存 card-creds.json（DPAPI）
CARD = ycard.YcardClient(cache_path=_sv().CRED_DIR / 'ycard.json', log=yktcore.log)
CARD_LOCK = threading.RLock()


def _sync_ahu_card(login) -> dict:
    """扫码拿到校园卡登录态后的统一收尾：持锁登录，学号不一致时清理旧保存凭据。"""
    with CARD_LOCK:
        saved_u, saved_p = _sv().read_card_creds()
        res = login()
        if res.get('loggedIn'):
            new_sno = str((res.get('profile') or {}).get('sno') or '').strip()
            if (saved_u or saved_p) and (not new_sno or str(saved_u).strip() != new_sno):
                _sv().clear_card_creds()
        return res


def _sync_ahu_card_from_cas_cookie(cas_cookie: str) -> dict:
    return _sync_ahu_card(lambda: CARD.login_via_cas_cookie(cas_cookie, force=True))


def _sync_ahu_card_from_ticket(ticket: str, ycard_cookie: str = '') -> dict:
    return _sync_ahu_card(
        lambda: CARD.login_with_ticket(ticket, force=True, ycard_cookie=ycard_cookie)
    )


JW.set_ahu_cas_hook(_sync_ahu_card_from_cas_cookie)
JW.set_ahu_card_ticket_hook(_sync_ahu_card_from_ticket)
JW.set_ahu_creds_clear_hook(_sv().clear_ahu_creds)

def _trigger_cx_fanout(source_uid: str, item: dict, sign_ctx: dict | None = None,
                       res: dict | None = None,
                       target_uids: list[str] | None = None,
                       force: bool = False) -> None:
    """主号/当前号动态二维码签成功后，按需在后台 0.8~1.4s 错峰串行帮签共有课副账号。"""
    if CX_POOL is None or not isinstance(item, dict):
        return
    aid = str(item.get('activeId') or '').strip()
    ctx_chk = sign_ctx or {}
    is_qr = (str(item.get('signType') or '').lower() == 'qrcode' or bool(str(ctx_chk.get('enc') or '').strip()))
    if not aid or not is_qr:
        return
    try:
        if not force and not (_sv().read_settings().get('cx') or {}).get('autoFanout'):
            return
        accs = CX_POOL.list_accounts().get('accounts') or []
        if len(accs) < 2:
            return
    except Exception:                                        # noqa: BLE001
        return

    src_uid = str(source_uid or CX_POOL.active_uid() or '').strip()
    ctx = dict(sign_ctx or {})
    used_loc = (res or {}).get('usedLocation') if isinstance(res, dict) else None
    if isinstance(used_loc, dict) and used_loc.get('lat') is not None and used_loc.get('lng') is not None:
        lat = used_loc.get('lat')
        lng = used_loc.get('lng')
        address = str(used_loc.get('address') or ctx.get('address') or '')
    else:
        lat = ctx.get('lat')
        lng = ctx.get('lng')
        address = str(ctx.get('address') or '')
    item_snap = dict(item)
    label = str(item_snap.get('courseName') or item_snap.get('name') or '学习通签到')

    def _worker():
        try:
            out = CX_POOL.fanout_sign(
                src_uid,
                item_snap,
                pattern=str(ctx.get('pattern') or ''),
                code=str(ctx.get('code') or ''),
                enc=str(ctx.get('enc') or ''),
                enc2=str(ctx.get('enc2') or ''),
                address=address,
                lat=lat,
                lng=lng,
                target_uids=target_uids,
            )
        except Exception as exc:                             # noqa: BLE001
            yktcore.log(f'[学习通] 多账号帮签异常：{exc}')
            return
        if out.get('dedup') or not out.get('total'):
            return
        signed = out.get('signed') or []
        already = out.get('already') or []
        skipped = out.get('skipped') or []
        failed = out.get('failed') or []
        aborted = bool(out.get('aborted'))
        parts = []
        if signed:
            parts.append('已帮签：' + '、'.join(x.get('name') or x.get('uid') or '' for x in signed))
        if already:
            parts.append(f'已签过 {len(already)}')
        if skipped:
            parts.append(f'跳过 {len(skipped)}')
        if failed:
            f_txt = '、'.join(f"{x.get('name') or x.get('uid')}({x.get('reason') or '失败'})" for x in failed[:2])
            parts.append(f'失败：{f_txt}')
        if aborted and out.get('abortReason'):
            parts.append(str(out['abortReason']))
        summary = ' · '.join(parts) if parts else '无共有课副账号需要帮签'
        yktcore.log(f'[学习通] 多账号帮签完成 {label}：{summary}')
        # 仅在真正帮签成功、失败或触发风控熔断时推守护通知；全是非共有课/已签过则静默不打扰
        if signed or failed or aborted:
            st = 'signed' if (signed and not failed and not aborted) else 'need_action'
            try:
                AUTOSIGN._record('cx', st, label, summary,
                                 trigger='多账号帮签', notify=True,
                                 ref_id=f'fanout:{aid}')
            except Exception:                                # noqa: BLE001
                pass

    threading.Thread(target=_worker, name=f'cx-fanout-{aid}', daemon=True).start()


_YKT_FANOUT_LOCK = threading.Lock()
_YKT_FANOUT_INFLIGHT: set[str] = set()


def _trigger_ykt_qr_fanout(lid: str, cid: str, cname: str, qr_url: str,
                           account_ids: list[str] | None = None) -> None:
    """雨课堂主号动态二维码签成功后，后台 0.2~0.4s 错峰串行帮签帮签池中的共有课室友号。"""
    lid = str(lid or '').strip()
    qr_url = str(qr_url or '').strip()
    if not lid or not qr_url:
        return
    try:
        pri = YKT.primary_summary()
        helpers = [a for a in YKT.pool.list(exclude_user_id=pri.get('userId') or '')
                   if a.get('hasApp') or a.get('hasWeb')]
        if isinstance(account_ids, list):
            wanted = {str(x).strip() for x in account_ids if str(x).strip()}
            helpers = [a for a in helpers if str(a.get('id') or '') in wanted]
    except Exception:                                        # noqa: BLE001
        return
    if not helpers:
        return
    with _YKT_FANOUT_LOCK:
        if lid in _YKT_FANOUT_INFLIGHT:
            return
        _YKT_FANOUT_INFLIGHT.add(lid)

    def _is_not_in_class(res_obj: dict) -> bool:
        c = res_obj.get('code')
        txt = f'{res_obj.get("msg") or ""} {res_obj.get("detail") or ""}'
        return (c in (50004, 50014, 50015, 50019)
                or any(k in txt for k in ('不在班', '未加入', '不是该班', '无权限', 'NOT_IN_CLASS')))

    def _worker():
        import random
        signed, already, skipped, failed = [], [], [], []
        try:
            for info in helpers:
                aid = info['id']
                acc_name = info.get('name') or aid
                time.sleep(random.uniform(0.2, 0.4))
                try:
                    inst = YKT.pool.get(aid)
                    if not inst.cookie:
                        skipped.append(acc_name)
                        continue
                    r = inst.signin_full(
                        lid, cid, cname, allow_wait=False,
                        sign_mode='scan', qr_url=qr_url,
                        scan_free_first=False,
                        allow_lid_fetch=False,
                    )
                    st_r = str(r.get('status') or '')
                    if st_r in ('checked', 'already'):
                        real_lid = str(r.get('lessonId') or lid).strip() or lid
                        try:
                            inst.store.mark_checked(real_lid)
                        except Exception:                    # noqa: BLE001
                            pass
                        (already if st_r == 'already' else signed).append(acc_name)
                    elif _is_not_in_class(r):
                        skipped.append(acc_name)
                    else:
                        failed.append(f"{acc_name}({str(r.get('detail') or st_r or '失败')[:30]})")
                except Exception as exc:                     # noqa: BLE001
                    failed.append(f'{acc_name}({str(exc)[:30]})')
        finally:
            with _YKT_FANOUT_LOCK:
                _YKT_FANOUT_INFLIGHT.discard(lid)
        parts = []
        if signed:
            parts.append('已帮签：' + '、'.join(signed))
        if already:
            parts.append(f'已签过 {len(already)}')
        if skipped:
            parts.append(f'跳过 {len(skipped)}')
        if failed:
            parts.append('失败：' + '、'.join(failed[:2]))
        summary = ' · '.join(parts) if parts else '无共有课室友需要帮签'
        yktcore.log(f'[雨课堂] 动态码多账号帮签完成 {cname or lid}：{summary}')
        if signed or failed:
            st = 'signed' if (signed and not failed) else 'need_action'
            try:
                AUTOSIGN._record('ykt', st, cname or '雨课堂签到', summary,
                                 trigger='多账号帮签', notify=True,
                                 ref_id=f'fanout:{lid}')
            except Exception:                                # noqa: BLE001
                pass

    threading.Thread(target=_worker, name=f'ykt-fanout-{lid}', daemon=True).start()


AUTOSIGN = autosign.AutoSignEngine(
    get_settings=_sv().read_settings,
    get_cx=lambda: CX,
    get_ykt=lambda: YKT,
    qr_grabber=_sv().qr_from_relay,
    live_qr_watcher=_sv().LIVE_QR_WATCHER,
    im_status_fn=CX_IM.status_payload,
    on_location_used=_on_autosign_location_used,
    is_foreground=lambda: bool(_POWER_STATE['foreground']),
    is_online=lambda: bool(_POWER_STATE['online']),
    get_jw=lambda: JW.cached_payload(cached=True),
    get_jw_raw=lambda: JW,
    campus_reachable=lambda: _sv()._is_campus_live_reachable(),
    on_event=lambda _ev: _sv()._notify_android_poll(),
    live_qr_ready_fn=_sv()._live_qr_ready_payload,
    cx_identity_fn=lambda: (CX_POOL.active_uid() if CX_POOL else '', CX_POOL.epoch if CX_POOL else 0),
    on_im_wake=CX_IM.ensure_connected,
    has_pending_quiz=lambda: bool(_AUTO_QUIZ_EVENTS),
)


def _num(v):
    """把前端传来的坐标转成 float；空串/None 一律当「没给」。"""
    if v is None or v == '':
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def state_payload() -> dict:
    sc = getattr(JW, 'school', 'hfut')
    if sc != 'hfut':
        return {
            'status': (
                '安徽大学模式 · 可使用教务 / 校园卡 / 在线课堂'
                if sc == 'ahu'
                else '免教务模式 · 可直接使用雨课堂 / 学习通'
            ),
            'error': '',
            'username': '',
            'loaded': True,
            'noAccount': True,
            'offline': False,
            'cachedAt': '',
            'net': {},
            'courses': [],
        }
    with STATE.lock:
        return {
            'status': STATE.status,
            'error': STATE.error,
            'username': STATE.username,
            'loaded': STATE.loaded,
            'noAccount': STATE.no_account,
            'offline': STATE.offline,
            'cachedAt': STATE.cached_at,
            'net': STATE.net,
            'courses': [
                {
                    'id': c.get('id'),
                    'courseId': c.get('courseId'),
                    'userId': c.get('userId'),
                    'name': c.get('name'),
                    'statusName': c.get('statusName'),
                    'startTime': c.get('startTime'),
                    'endTime': c.get('endTime'),
                    'classroomName': c.get('classroomName'),
                    'organizationName': c.get('organizationName'),
                    'moocWebPath': c.get('moocWebPath'),
                }
                for c in STATE.courses
            ],
        }
