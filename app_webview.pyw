"""HFUTone 轻量桌面壳（Edge WebView2 / pywebview + pystray + 原生通知）。

相比 app_qt.pyw（PyQt5 + QtWebEngine / Chromium 83，约 243 MB）：
  - 直接复用 Windows 系统内置 Edge WebView2 运行时，原生支持 H.264/AAC 硬解；
  - 配合 server.py 的 /api/live/flv（ffmpeg -c copy 无损转封装 + mpegts.js）实现 1~2s
    低延迟内嵌播放，不再依赖 mpv 外部播放器与高 CPU 软解 MJPEG；
  - 若目标机器未安装 WebView2 Runtime 或未装 pywebview，自动降级用系统浏览器打开本地服务。
"""
from __future__ import annotations

import os
import signal
import sys
import threading
import time
import webbrowser
from pathlib import Path

if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w', encoding='utf-8')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w', encoding='utf-8')

ROOT = Path(__file__).resolve().parent
WEB = ROOT / 'web'
sys.path.insert(0, str(WEB))

FROZEN = bool(getattr(sys, 'frozen', False))
BASE = Path(sys.executable).resolve().parent if FROZEN else ROOT

import server as sv                                                  # noqa: E402


WEBVIEW2_GUID = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'


def has_webview2_runtime() -> bool:
    """检测系统是否安装了 Edge WebView2 Runtime（Win10 1803+/Win11 默认自带）。"""
    if sys.platform != 'win32':
        return True
    try:
        import winreg
        subkeys = (
            rf'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}',
            rf'SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_GUID}',
        )
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in subkeys:
                try:
                    with winreg.OpenKey(hive, sub) as k:
                        ver, _ = winreg.QueryValueEx(k, 'pv')
                        if ver and str(ver).strip() not in ('', '0.0.0.0'):
                            return True
                except OSError:
                    continue
    except Exception:                                                # noqa: BLE001
        return True
    return False


def start_server() -> int:
    """在后台线程起 HTTP 服务，返回实际端口。"""
    sv.startup_housekeeping()
    port = sv.pick_port(sv.DEFAULT_PORT)
    srv = sv.LocalServer(('127.0.0.1', port), sv.Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name='hfut-http', daemon=True).start()
    threading.Thread(target=sv.STATE.load, name='hfut-load', daemon=True).start()
    sv.YKT.start_monitor()
    sv.CX_IM.start()
    sv.AUTOSIGN.start()
    sv.start_autopilot()
    return port


def _event_title(ev: dict) -> str:
    status = str(ev.get('status') or '')
    if status == 'need_action':
        return '需要手动处理签到'
    if status == 'notice':
        tr = str(ev.get('trigger') or '')
        nm = str(ev.get('name') or '')
        dt = str(ev.get('detail') or '')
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
        if 'AI' in tr or '新题' in nm or '新题' in dt or '主观题' in dt or '作答' in dt:
            return '随堂题提醒'
        return '课堂提醒'
    if status == 'answered':
        return 'AI 已自动作答'
    return '已自动签到'


def _send_native_toast(title: str, body: str, icon_path: Path | None, tray=None) -> None:
    try:
        from winotify import Notification                            # type: ignore
        toast = Notification(
            app_id='HFUTone',
            title=title,
            msg=body,
            icon=str(icon_path) if (icon_path and icon_path.is_file()) else '',
        )
        toast.show()
        return
    except Exception:                                                # noqa: BLE001
        pass
    if tray is not None:
        try:
            tray.notify(body, title)
        except Exception:                                            # noqa: BLE001
            pass


class _TrayController:
    """轻量系统托盘 + 自动签到/提醒轮询通知器（pystray，不依赖 Qt）。"""

    def __init__(self, icon_path: Path | None, on_show, on_quit) -> None:
        self._icon_path = icon_path
        self._on_show = on_show
        self._on_quit = on_quit
        self._tray = None
        self._stop = threading.Event()
        self._minimized = False
        self._last_ev_id = 0
        try:
            evs = sv.AUTOSIGN.status_payload().get('events') or []
            if evs:
                self._last_ev_id = int(evs[0].get('id') or 0)
        except Exception:                                            # noqa: BLE001
            self._last_ev_id = 0

    def set_minimized(self, flag: bool) -> None:
        self._minimized = bool(flag)

    def start(self) -> None:
        threading.Thread(target=self._run_tray, name='hfut-tray', daemon=True).start()
        threading.Thread(target=self._poll_loop, name='hfut-tray-poll', daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        if self._tray is not None:
            try:
                self._tray.stop()
            except Exception:                                        # noqa: BLE001
                pass

    def _run_tray(self) -> None:
        try:
            import pystray                                           # type: ignore
            from PIL import Image
            if self._icon_path and self._icon_path.is_file():
                img = Image.open(self._icon_path)
            else:
                img = Image.new('RGBA', (64, 64), (28, 28, 28, 255))
            menu = pystray.Menu(
                pystray.MenuItem('打开 HFUTone', lambda _ic, _it: self._on_show(), default=True),
                pystray.MenuItem('退出', lambda _ic, _it: self._on_quit()),
            )
            self._tray = pystray.Icon('HFUTone', img, 'HFUTone', menu)
            self._tray.run()
        except Exception:                                            # noqa: BLE001
            self._tray = None

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            wait_sec = 2.5
            try:
                st = sv.AUTOSIGN.status_payload() or {}
                running = bool(st.get('running'))
                active = bool(running and (st.get('cxAutoSign') or st.get('cxAutoQuiz') or st.get('yktAutoSign')))
                reminders = bool(running and st.get('remindersActive'))
                sleeping = bool(st.get('sleeping'))
                if sleeping or not (active or reminders):
                    wait_sec = 30.0
                elif self._minimized:
                    wait_sec = 8.0
                if self._tray is not None:
                    sched = str(st.get('scheduleLabel') or '').strip()
                    if sleeping and (active or reminders):
                        tip = 'HFUTone · 签到守护（夜间休眠）'
                    elif active:
                        tip = f'HFUTone · 签到守护（{sched}）' if sched else 'HFUTone · 签到守护运行中'
                    elif reminders:
                        tip = 'HFUTone · 课表与考前提醒中'
                    else:
                        tip = 'HFUTone'
                    if self._tray.title != tip:
                        self._tray.title = tip

                evs = st.get('events') or []
                fresh = [e for e in evs if int(e.get('id') or 0) > self._last_ev_id]
                if fresh:
                    self._last_ev_id = max(int(e.get('id') or 0) for e in fresh)
                    prio = {'need_action': 4, 'notice': 3, 'signed': 2, 'answered': 1}
                    alert_evs = [e for e in fresh if str(e.get('status') or '') in prio]
                    if alert_evs:
                        top = max(alert_evs, key=lambda e: (
                            prio.get(str(e.get('status') or ''), 0), int(e.get('id') or 0)))
                        title = _event_title(top)
                        name = str(top.get('name') or '签到')
                        detail = str(top.get('detail') or '')
                        body = f'{name}：{detail}' if detail else name
                        _send_native_toast(title, body, self._icon_path, self._tray)
            except Exception:                                        # noqa: BLE001
                pass
            self._stop.wait(timeout=wait_sec)


def cleanup_children() -> None:
    """退出时统一回收所有播放器与 ffmpeg 流转发进程。"""
    with sv.STATE.lock:
        pids, sv.STATE.player_pids = sv.STATE.player_pids, []
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    try:
        sv.PPT_RELAY.stop()
    except Exception:                                                # noqa: BLE001
        pass
    try:
        sv.STREAM_HUB.stop_all()
    except Exception:                                                # noqa: BLE001
        pass


def main() -> int:
    port = start_server()
    url = f'http://127.0.0.1:{port}/'
    icon = ROOT / 'assets' / 'hfutlive-hd.png'
    print(f'[webview] 本地服务已启动：{url}', flush=True)

    webview = None
    has_rt = has_webview2_runtime()
    if has_rt:
        try:
            import webview as _wv                                    # type: ignore
            webview = _wv
        except Exception as exc:                                     # noqa: BLE001
            print(f'[webview] 导入 pywebview 失败，回退系统浏览器：{exc}', flush=True)
            webview = None
    else:
        print('[webview] 未检测到 Edge WebView2 Runtime，回退系统浏览器', flush=True)

    if webview is None:
        # 兜底：缺少 pywebview 或 WebView2 Runtime 时直接用系统浏览器打开，确保软件永远能用
        stop_ev = threading.Event()
        tray = _TrayController(icon, lambda: webbrowser.open(url), lambda: stop_ev.set())
        tray.start()
        webbrowser.open(url)
        try:
            while not stop_ev.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            tray.stop()
            cleanup_children()
        return 0

    win_ref: dict = {'win': None, 'quit': False}

    def _guardian_active() -> bool:
        try:
            st = sv.AUTOSIGN.status_payload() or {}
            if not st.get('running'):
                return False
            return bool(st.get('cxAutoSign') or st.get('cxAutoQuiz')
                        or st.get('yktAutoSign') or st.get('remindersActive'))
        except Exception:                                            # noqa: BLE001
            return False

    def _show_win() -> None:
        w = win_ref.get('win')
        if w is not None:
            try:
                w.restore()
                w.show()
                tray.set_minimized(False)
                sv._set_power_state(foreground=True)
                w.evaluate_js('window.HFUTLive && window.HFUTLive.setActive(true)')
            except Exception:                                        # noqa: BLE001
                pass

    def _quit_app() -> None:
        win_ref['quit'] = True
        w = win_ref.get('win')
        if w is not None:
            try:
                w.destroy()
            except Exception:                                        # noqa: BLE001
                pass

    tray = _TrayController(icon, _show_win, _quit_app)
    win = webview.create_window(
        'HFUTone · 直播课堂与雨课堂',
        url=url,
        width=1500,
        height=940,
        min_size=(900, 600),
        background_color='#F7F4ED',
    )
    win_ref['win'] = win

    def _on_minimized() -> None:
        tray.set_minimized(True)
        try:
            sv._set_power_state(foreground=False)
            win.evaluate_js('window.HFUTLive && window.HFUTLive.setActive(false)')
        except Exception:                                            # noqa: BLE001
            pass

    def _on_restored() -> None:
        tray.set_minimized(False)
        try:
            sv._set_power_state(foreground=True)
            win.evaluate_js('window.HFUTLive && window.HFUTLive.setActive(true)')
        except Exception:                                            # noqa: BLE001
            pass

    def _on_closing():
        # 守护或课表提醒运行中时，点右上角 × 默认最小化到托盘继续后台守护；
        # 仅当从托盘菜单点「退出」时才真正退出进程并清理子进程。
        if not win_ref.get('quit') and _guardian_active():
            tray.set_minimized(True)
            try:
                sv._set_power_state(foreground=False)
                win.evaluate_js('window.HFUTLive && window.HFUTLive.setActive(false)')
                win.hide()
            except Exception:                                        # noqa: BLE001
                pass
            _send_native_toast('HFUTone 仍在后台守护',
                               '自动签到与课堂提醒运行中，右键系统托盘图标可退出。',
                               icon, tray._tray)
            return False
        tray.stop()
        cleanup_children()
        return True

    win.events.minimized += _on_minimized
    win.events.restored += _on_restored
    win.events.closing += _on_closing

    import yktcore
    cache_dir = Path(yktcore.CONFIG_DIR) / '.wv2cache'
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    os.environ.setdefault('WEBVIEW2_USER_DATA_FOLDER', str(cache_dir))
    # 桌面端 Edge WebView2 允许教室直播老师流有声起播，避免首次异步加载 mpegts.min.js 被策略静音
    _wv_args = os.environ.get('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS', '')
    if '--autoplay-policy=' not in _wv_args:
        os.environ['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = (
            (_wv_args + ' --autoplay-policy=no-user-gesture-required').strip()
        )

    print(f'[webview] 正在打开 Edge WebView2 窗口（缓存目录：{cache_dir}）…', flush=True)
    try:
        webview.start(
            func=tray.start,
            gui='edgechromium',
            debug=False,
            private_mode=False,
            storage_path=str(cache_dir),
            icon=str(icon) if icon.is_file() else None,
        )
    except Exception as exc:                                         # noqa: BLE001
        import traceback
        traceback.print_exc()
        print(f'[webview] WebView2 启动异常，已回退系统浏览器：{exc}', flush=True)
        tray.stop()
        stop_ev = threading.Event()
        fb_tray = _TrayController(icon, lambda: webbrowser.open(url), lambda: stop_ev.set())
        fb_tray.start()
        webbrowser.open(url)
        try:
            while not stop_ev.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            pass
        finally:
            fb_tray.stop()
    finally:
        tray.stop()
        cleanup_children()
    return 0


if __name__ == '__main__':
    sys.exit(main())
