"""HFUTone 原生窗口版（PyQt5 + QtWebEngine）。

和原版 rtmp_gui.exe 一样：双击就是一个独立窗口，没有浏览器外壳，
不依赖 Edge 的 app 模式、profile、代理设置。

进程内结构：
    QApplication
      └ QMainWindow
          └ QWebEngineView  → http://127.0.0.1:<port>/
    后台线程：ThreadingHTTPServer（复用 web/server.py 的路由与状态）

播放仍走原逻辑：点「开启直播」后由服务端直接拉起 mpv 独立窗口；
关闭本窗口时会顺手结束这些播放器，避免留下孤儿进程。
"""
from __future__ import annotations

import os
import signal
import sys
import threading
from pathlib import Path

# pythonw.exe 下 sys.stdout/stderr 为 None，QtWebEngine（Chromium）初始化时会往
# 这两个流写日志，句柄缺失会直接初始化失败、窗口不出现。先接上 devnull。
if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w', encoding='utf-8')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w', encoding='utf-8')

ROOT = Path(__file__).resolve().parent          # .../HFUTone（打包后为 _MEIPASS）
WEB = ROOT / 'web'
sys.path.insert(0, str(WEB))

# 打包版：可写数据（配置/缓存）放在 exe 旁边，便携运行；
# 资源文件仍在 PyInstaller 的 _MEIPASS 里，由 ROOT 指向。
FROZEN = bool(getattr(sys, 'frozen', False))
BASE = Path(sys.executable).resolve().parent if FROZEN else ROOT

# QtWebEngine 5.15（Chromium 83）在 Windows 11 新显卡驱动上开启 GPU 光栅化与 2D Canvas 加速
# 会出现竖纹花屏、字体图集错位和背景 Canvas 灰块残影；改为 CPU 光栅化可彻底消除花屏且更稳定。
os.environ.setdefault(
    'QTWEBENGINE_CHROMIUM_FLAGS',
    '--disable-gpu-rasterization --disable-accelerated-2d-canvas',
)
os.environ.setdefault('QTWEBENGINE_DISABLE_SANDBOX', '1')
# 用户目录写不进去（安全软件锁了 LocalLow），缓存改放到可写目录，避免每次启动迁移失败
os.environ.setdefault('QTWEBENGINE_DISK_CACHE', str(BASE / '.qtcache'))

from PyQt5.QtCore import Qt, QUrl, QEvent, QTimer  # noqa: E402
from PyQt5.QtGui import QKeySequence, QIcon        # noqa: E402
from PyQt5.QtWidgets import QShortcut, QSystemTrayIcon  # noqa: E402
from PyQt5.QtWidgets import (QApplication, QMainWindow, QMessageBox)  # noqa: E402
from PyQt5.QtWebEngineWidgets import (QWebEngineView, QWebEngineProfile,
                                      QWebEnginePage, QWebEngineSettings)  # noqa: E402

import server as sv                             # noqa: E402  复用 web/server.py


def start_server() -> int:
    """在后台线程起 HTTP 服务，返回实际端口。"""
    sv.startup_housekeeping()                  # 崩溃钩子 + 清理 7 天前的日志
    port = sv.pick_port(sv.DEFAULT_PORT)
    srv = sv.LocalServer(('127.0.0.1', port), sv.Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=sv.STATE.load, daemon=True).start()
    sv.YKT.start_monitor()
    sv.CX_IM.start()
    sv.AUTOSIGN.start()
    sv.start_autopilot()
    return port


class MainWindow(QMainWindow):
    def __init__(self, url: str, icon_path: Path | None):
        super().__init__()
        self.setWindowTitle('HFUTone · 直播课堂与雨课堂')
        self.resize(1500, 940)
        self.setMinimumSize(900, 600)

        if icon_path and icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.view = QWebEngineView(self)
        try:
            self.view.settings().setAttribute(QWebEngineSettings.PlaybackRequiresUserGesture, False)
        except AttributeError:
            pass
        self.view.setContextMenuPolicy(Qt.NoContextMenu)   # 去掉浏览器右键菜单
        self.view.page().featurePermissionRequested.connect(self._on_feature_permission)
        self.view.setUrl(QUrl(url))
        self.setCentralWidget(self.view)
        # 自检：确认页面真正渲染（不只是窗口标题），结果打到 stderr
        self.view.loadFinished.connect(self._on_load)

        # 改样式后按 F5 / Ctrl+R 刷新，不用重启整个程序
        for seq in ('F5', 'Ctrl+R'):
            QShortcut(QKeySequence(seq), self,
                      activated=self.view.reload)

        # 桌面端系统通知：窗口最小化或在后台时，自动签到成功 / 需人工处理直接弹系统气泡
        self._tray = None
        self._last_ev_id = 0
        self._init_tray_notifier(icon_path)

    def _init_tray_notifier(self, icon_path: Path) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self)
        if icon_path.is_file():
            tray.setIcon(QIcon(str(icon_path)))
        tray.setToolTip('HFUTone')
        tray.messageClicked.connect(self._raise_window)
        tray.activated.connect(lambda reason: self._raise_window()
                               if reason == QSystemTrayIcon.DoubleClick else None)
        tray.show()
        self._tray = tray
        try:
            evs = sv.AUTOSIGN.status_payload().get('events') or []
            if evs:
                self._last_ev_id = int(evs[0].get('id') or 0)
        except Exception:                      # noqa: BLE001
            self._last_ev_id = 0
        self._ev_timer = QTimer(self)
        self._ev_timer.setInterval(2500)
        self._ev_timer.timeout.connect(self._poll_autosign_notify)
        self._ev_timer.start()

    def _raise_window(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def _sync_tray_interval(self, st: dict | None = None) -> None:
        timer = getattr(self, '_ev_timer', None)
        if not timer:
            return
        sleeping = bool((st or {}).get('sleeping'))
        if st is None:
            enabled = True
        else:
            enabled = bool(
                st.get('running') and (
                    st.get('cxAutoSign')
                    or st.get('cxAutoQuiz')
                    or st.get('yktAutoSign')
                    or st.get('remindersActive')
                )
            )
        if sleeping or not enabled:
            want = 30000
        elif self.isMinimized():
            want = 8000
        else:
            want = 2500
        if timer.interval() != want:
            timer.setInterval(want)

    @staticmethod
    def _tray_event_meta(ev: dict) -> tuple[str, QSystemTrayIcon.MessageIcon, int]:
        status = str(ev.get('status') or '')
        if status == 'need_action':
            return '需要手动处理签到', QSystemTrayIcon.Warning, 7000
        if status == 'notice':
            tr = str(ev.get('trigger') or '')
            nm = str(ev.get('name') or '')
            dt = str(ev.get('detail') or '')
            if '课表' in tr:
                title = '上课提醒'
            elif '考试' in tr:
                title = '考前提醒'
            elif '测试' in tr:
                title = '通知测试'
            elif '按课程' in tr or '手动签到' in dt or '仅提醒' in dt:
                title = '手动签到提醒'
            elif 'AI' in tr or '新题' in nm or '新题' in dt or '主观题' in dt or '作答' in dt:
                title = '随堂题提醒'
            else:
                title = '课堂提醒'
            return title, QSystemTrayIcon.Information, 6000
        if status == 'answered':
            return 'AI 已自动作答', QSystemTrayIcon.Information, 4500
        return '已自动签到', QSystemTrayIcon.Information, 4500

    def _poll_autosign_notify(self) -> None:
        if not self._tray:
            return
        try:
            st = sv.AUTOSIGN.status_payload() or {}
        except Exception:                      # noqa: BLE001
            return
        running = bool(st.get('running'))
        active = bool(running and (st.get('cxAutoSign') or st.get('cxAutoQuiz') or st.get('yktAutoSign')))
        reminders = bool(running and st.get('remindersActive'))
        sched = str(st.get('scheduleLabel') or '').strip()
        if st.get('sleeping') and (active or reminders):
            tip = 'HFUTone · 签到守护（夜间休眠）'
        elif active:
            tip = f'HFUTone · 签到守护（{sched}）' if sched else 'HFUTone · 签到守护运行中'
        elif reminders:
            tip = 'HFUTone · 课表与考前提醒中'
        else:
            tip = 'HFUTone'
        if self._tray.toolTip() != tip:
            self._tray.setToolTip(tip)
        self._sync_tray_interval(st)
        evs = st.get('events') or []
        if not evs:
            return
        fresh = [e for e in evs if int(e.get('id') or 0) > self._last_ev_id]
        if not fresh:
            return
        self._last_ev_id = max(int(e.get('id') or 0) for e in fresh)
        # 仅在有新事件时按重要程度挑一条提示，避免短时间连弹刷屏或被 info 掩盖
        prio = {'need_action': 4, 'notice': 3, 'signed': 2, 'answered': 1}
        alert_evs = [e for e in fresh if str(e.get('status') or '') in prio]
        if not alert_evs:
            return
        top = max(alert_evs, key=lambda e: (prio.get(str(e.get('status') or ''), 0), int(e.get('id') or 0)))
        title, icon, ms = self._tray_event_meta(top)
        name = str(top.get('name') or '签到')
        detail = str(top.get('detail') or '')
        body = f'{name}：{detail}' if detail else name
        self._tray.showMessage(title, body, icon, ms)

    @staticmethod
    def _log(msg: str) -> None:
        try:
            if sys.stderr is not None:
                print(msg, file=sys.stderr, flush=True)
        except Exception:                      # noqa: BLE001
            pass

    def _on_feature_permission(self, origin: QUrl, feature) -> None:
        # 仅放行本机页面的摄像头请求（人脸签到现场捕获），其它来源一律拒绝
        if (feature == QWebEnginePage.MediaVideoCapture
                and origin.host() in ('127.0.0.1', 'localhost')):
            policy = QWebEnginePage.PermissionGrantedByUser
        else:
            policy = QWebEnginePage.PermissionDeniedByUser
        self.view.page().setFeaturePermission(origin, feature, policy)

    def _on_load(self, ok: bool) -> None:
        self._log(f'[qt] loadFinished={ok}')
        if not ok:
            return
        self.view.page().runJavaScript('document.title', lambda t: self._log(f'[qt] doc.title={t!r}'))
        self.view.page().runJavaScript(
            'document.getElementById("rows") ? document.getElementById("rows").children.length : -1',
            lambda n: self._log(f'[qt] rows={n}'))

    def changeEvent(self, event):              # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange:
            fg = not self.isMinimized()
            active = 'true' if fg else 'false'
            try:
                sv._set_power_state(foreground=fg)
            except Exception:                  # noqa: BLE001
                pass
            self._sync_tray_interval()
            self.view.page().runJavaScript(
                f'window.HFUTLive && window.HFUTLive.setActive({active})')

    def closeEvent(self, event):              # noqa: N802
        # 结束本进程拉起的播放器，别留下孤儿 mpv / VLC 窗口
        with sv.STATE.lock:
            pids, sv.STATE.player_pids = sv.STATE.player_pids, []
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
        # 停掉 PPT 抽帧的 ffmpeg：它一直在读 exe 目录下的二进制，
        # 不停就会把 dist 锁住（下次打包/删除直接 PermissionError）。
        try:
            sv.PPT_RELAY.stop()
        except Exception:                     # noqa: BLE001
            pass
        if getattr(self, '_tray', None):
            try:
                self._tray.hide()
            except Exception:                 # noqa: BLE001
                pass
        self.view.stop()
        super().closeEvent(event)


def main() -> int:
    # 打包版自带 mpv（exe 同级 mpv/mpv.exe），优先用它；
    # 不在 PATH、也不需要对方装任何播放器。HFUT_PLAYER 已设置时不覆盖。
    if FROZEN:
        bundled_mpv = BASE / 'mpv' / 'mpv.exe'
        if bundled_mpv.is_file() and not os.environ.get('HFUT_PLAYER'):
            os.environ['HFUT_PLAYER'] = str(bundled_mpv)

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)

    app = QApplication(sys.argv)
    app.setApplicationName('HFUTone')
    # 本地静态文件由服务端 no-store + URL 版本号控制，不再使用 Chromium 磁盘缓存，
    # 避免 index.html 与 app.js 版本错位导致按钮事件绑定异常。
    QWebEngineProfile.defaultProfile().setHttpCacheType(QWebEngineProfile.NoCache)

    try:
        port = start_server()
    except Exception as e:                   # noqa: BLE001
        QMessageBox.critical(None, 'HFUTone', f'本地服务启动失败：\n{e}')
        return 1

    icon = ROOT / 'assets' / 'hfutlive-hd.png'
    win = MainWindow(f'http://127.0.0.1:{port}/', icon)
    win.show()
    return app.exec_()


if __name__ == '__main__':
    sys.exit(main())
