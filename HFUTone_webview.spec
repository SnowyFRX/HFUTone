# -*- mode: python ; coding: utf-8 -*-
"""HFUTone 轻量版打包配置（WebView2 / pywebview + pystray + Pillow + zxing-cpp，
不含 PyQt5 / QtWebEngine / mpv / OpenCV / NumPy）。

构建前置：pip install pywebview pystray winotify pillow zxing-cpp
构建命令：python build.py --webview
"""
import os
from pathlib import Path
try:
    from PyInstaller.utils.hooks import collect_dynamic_libs
    _ZXING_BINS = collect_dynamic_libs('zxingcpp')
except Exception:                                # noqa: BLE001
    _ZXING_BINS = []

ROOT = Path(SPECPATH)          # noqa: F821
WEB = ROOT / 'web'
SRC = ROOT / 'src'
CURL = ROOT / 'vendor' / 'curl'
_FFMPEG_EXE = ROOT / 'vendor' / 'ffmpeg' / 'ffmpeg.exe'
_ALLOW_NO_FFMPEG = os.environ.get('HFUT_ALLOW_NO_FFMPEG', '').strip().lower() in ('1', 'true', 'yes')

a = Analysis(                  # noqa: F821
    [str(ROOT / 'app_webview.pyw')],
    pathex=[str(WEB), str(SRC)],
    binaries=list(_ZXING_BINS),
    datas=[
        (str(p), 'web') for p in WEB.glob('*') if p.is_file()
    ] + [
        (str(p), 'web/im') for p in (WEB / 'im').glob('*') if p.is_file()
    ] + [
        (str(p), 'web/vendor') for p in (WEB / 'vendor').glob('*') if p.is_file()
    ] + [
        (str(CURL / name), 'vendor/curl')
        for name in ('curl.exe.gz', 'libcurl-x64.dll.gz', 'cacert.pem.gz', 'manifest.txt')
    ] + (
        [(str(_FFMPEG_EXE), 'vendor/ffmpeg')]
        if (_FFMPEG_EXE.is_file() or not _ALLOW_NO_FFMPEG) else []
    ) + [(str(ROOT / 'assets' / 'hfutlive-hd.png'), 'assets')],
    hiddenimports=['server', 'routes', 'routes.card', 'routes.jw', 'routes.cx', 'routes.ykt',
                   'routes.live', 'routes.autosign', 'routes.ai', 'routes.system',
                   'hfutlive', 'yktcore', 'yktapi', 'ykt_timeline', 'yktws',
                   'yktapplogin', 'yktqr', 'hfutplay', 'streamhub', 'wsserve',
                   'cxapi', 'cxsign', 'cxcrypto', 'cxdes', 'cxchat', 'cxim',
                   'cxinteract', 'cxinteract_parsers', 'cxpool', 'cxgeo', 'yktpool', 'liveqr', 'rtmp2flv',
                   'autosign', 'autosign_liveqr', 'autosign_ai', 'jw_parsers', 'jw_ahu',
                   'server_state', 'server_creds', 'server_settings', 'server_live',
                   'jwapi', 'jwschedule', 'jwnews', 'jwcaptcha', 'webvpn', 'qrencode', 'ycard', 'aihelper', 'aicache', 'updater', 'diag',
                   'webview', 'pystray', 'winotify', 'PIL', 'zxingcpp'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'QtWebEngine',
              'cv2', 'numpy', 'scipy', 'matplotlib',
              'tkinter', 'unittest', 'pydoc', 'doctest', 'lib2to3'],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)              # noqa: F821

exe = EXE(                     # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='HFUTone',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / 'assets' / 'hfutlive.ico'),
    version=str((ROOT / 'build' / 'version_info.txt')
                if (ROOT / 'build' / 'version_info.txt').is_file()
                else (ROOT / 'version_info.txt')),
)

coll = COLLECT(                # noqa: F821
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='HFUTone',
)
