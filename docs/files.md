# 项目文件清单

> 只列源码、工具、文档与配置；`dist/`、`build/`、`.config/`、`vendor/ffmpeg/` 这类构建/运行目录不列。
> 最后更新：2026-12-29

## 顶层

| 文件 | 作用 |
|---|---|
| `README.md` | 下载、安装、双校模式、日常使用、常见问题、隐私说明 |
| `CHANGELOG.md` | 近期主要版本演进摘要与 `docs/releases/` 索引 |
| `AGENTS.md` | 协作约定：先读 git、发布物不带登录态、发版前闸门、发布节奏 |
| `pyproject.toml` | Ruff 静态检查配置（高信噪比 lint 规则与门面模块按文件放行） |
| `.gitattributes` | 统一换行符规范（源码/文档 LF，Windows 脚本 CRLF，二进制 binary） |
| `requirements.txt` | Windows 桌面端源码运行与构建依赖 |
| `build.py` | Windows 构建：对齐版本号、刷新前端指纹、PyInstaller 打包、mpv 内置 |
| `app_qt.pyw` / `launch_qt.pyw` | 桌面 Qt 入口：主窗口 + QWebEngineView 加载本地服务 |
| `app_webview.pyw` | 桌面轻量壳：WebView2 / pywebview + 托盘守护 |
| `HFUTone.spec` / `HFUTone_webview.spec` | PyInstaller 打包配置（含 `routes.*` 与拆分子模块 `hiddenimports`） |

## src/ — Python 业务层

| 文件 | 作用 |
|---|---|
| `yktcore.py` | 基础设施：`.config` 目录、按天日志、curl/HTTP 封装、`Store`、SSRF 守卫 |
| `yktapi.py` / `ykt_timeline.py` | 雨课堂接口（登录/课表/签到/课件/答题）与结果归一化/时间线解析/WS 拉题 |
| `yktapplogin.py` / `yktpool.py` / `yktqr.py` / `yktws.py` | 雨课堂 App 登录与人机验证、多账号池、二维码解码、直播 WebSocket |
| `aihelper.py` / `aicache.py` | AI 随堂题辅助（四协议、流式 SSE、重试与容错）与共享缓存 |
| `cxapi.py` / `cxsign.py` / `cxpool.py` | 学习通接口、签到执行与定位记忆、多账号池 |
| `cxinteract.py` / `cxinteract_parsers.py` | 学习通课堂互动服务与 HTML 清洗 / JS JSON 提取 / 图片拉取 / 错误码归一 |
| `cxchat.py` / `cxim.py` | 学习通群聊 REST 与环信 MSYNC 后端常驻长连接 |
| `cxcrypto.py` / `cxdes.py` / `cxgeo.py` | 学习通加解密、DES-ECB 与腾讯地图地点搜索/逆地理 |
| `autosign.py` / `autosign_ai.py` / `autosign_liveqr.py` | 自动签到守护核心、AI 预解/作答子模块、直播截码与预盯流子模块 |
| `jwapi.py` / `jw_parsers.py` / `jw_ahu.py` | 双校教务会话、HFUT/AHU/UniApp 解析器、安大教务与扫码登录 |
| `jwschedule.py` / `jwnews.py` / `jwcaptcha.py` / `webvpn.py` | 课表上下文、教务处通知解析、纯标准库滑块识别、WebVPN 链接转换 |
| `ycard.py` / `qrencode.py` | 安大校园卡查询/流水/付款码与纯标准库 ISO/IEC 18004 二维码编码 |
| `server_state.py` / `server_creds.py` / `server_settings.py` / `server_live.py` | 本地服务拆分模块：业务状态机、跨校凭据存储、设置读写、直播选流与自动推流 |
| `hfutlive.py` / `hfutplay.py` / `streamhub.py` / `rtmp2flv.py` / `liveqr.py` / `wsserve.py` | 教室直播、mpv 拉起、低延迟 FLV/HLS 转发、RTMP→FLV、盯流截码与 WS 帧推送 |
| `diag.py` / `updater.py` / `android_boot.py` | 脱敏诊断报告、多源降级更新器、安卓端启动引导 |

## web/ — 前端与本地服务

| 文件 | 作用 |
|---|---|
| `server.py` | 本地 HTTP 入口、安全校验、全局装配与兼容导出 |
| `routes/ykt.py` / `routes/cx.py` / `routes/jw.py` / `routes/card.py` | 雨课堂、学习通、双校教务、校园卡业务路由 |
| `routes/live.py` / `routes/autosign.py` / `routes/ai.py` / `routes/system.py` | 教室直播/流代理、自动签到、AI 辅助、系统设置/更新/诊断/前端错误日志路由 |
| `index.html` | 主页面：在线课堂、课表、校园卡、设置与各弹层 |
| `error-reporter.js` | 前端全局异常监听（防风暴去重/节流、脱敏、静默上报 `/api/frontend/error`） |
| `app.js` / `ykt.js` / `cx.js` / `cxinteract.js` / `jw.js` / `card.js` | 各业务面板前端脚本 |
| `ppt.js` / `ppt-guard.js` / `scan.js` / `im.js` / `cxgap.js` / `gesture.js` / `location.js` | 直播播放与后台雷达、光学扫码、环信封装、滑块/手势/定位弹层 |
| `mobile.js` / `onboarding.js` / `update.js` / `motion.js` / `fun.js` / `timer-hub.js` / `select-enhance.js` | 安卓适配、首次引导、更新提示、动效与通用前端组件 |
| `app.css` / `ykt.css` / `jw.css` / `card.css` / `mobile.css` / `motion.css` / `onboarding.css` / `flex-gap-fallback.css` | 样式表与 Chromium 83 flex-gap 兜底样式 |
| `version.json` / `im/` / `vendor/` | 当前版本号、环信 Web SDK 与前端三方静态库 |

## android/ — 安卓壳

| 文件 | 作用 |
|---|---|
| `build.gradle` / `settings.gradle` / `gradle.properties` | 顶层 Gradle 与 AGP / Chaquopy 配置 |
| `app/build.gradle` | 版本号（`versionName` / `versionCode`）、资源指纹同步、Chaquopy 跨平台 `buildPython`、ZXing 依赖 |
| `app/src/main/AndroidManifest.xml` | 权限、Activity、前台服务声明 |
| `MainActivity.java` / `KeepAliveService.java` / `Boot.java` / `OverlayAlert.java` / `CrashHandler.java` / `QrDecode.java` / `App.java` | WebView 壳、前台保活、资源解压、悬浮提醒、崩溃日志与硬件/ZXing 解码 |

## tools/ 与 .github/workflows/ — 工程与 CI

| 文件 | 作用 |
|---|---|
| `tools/check_all.py` | 跑 `tests/test_*.py` 全部自检，退出码即结论（打包/CI 用） |
| `tools/dump_routes.py` | 扫 `server.py` 与 `web/routes/*.py` 生成 `docs/routes.md`，`--check` 校验 |
| `tools/check_web.py` / `tools/gen_flex_gap_fallback.py` / `tools/namecheck.py` | 前端静态自检、flex-gap 兜底样式校验、未定义名称静态扫描 |
| `tools/make_release_zip.py` / `tools/release_check.py` / `tools/release.py` / `tools/prune_releases.py` | Windows 白名单打包、三层隐私检查、一键发版与旧 Release 清理 |
| `.github/workflows/tests.yml` | 自检与 Ruff 静态检查 + Node 前端单测 CI |
| `.github/workflows/privacy.yml` | 隐私闸门与工作树凭据检查 CI |
| `.github/workflows/build.yml` | 双端构建 CI（Windows `win64.zip` 与 Android APK） |

## tests/ — 自动化测试

| 文件 | 覆盖 |
|---|---|
| `test_routes_smoke.py` / `test_frontend_error.py` / `test_core_robustness.py` | 路由冒烟、直跑入口回归、前端错误日志脱敏与轮转、拆分模块/wsserve/cxdes/cxim/updater 稳健性 |
| `test_api_contracts.py` / `replay.py` / `fixtures/` | 外部接口契约快照预警（HFUT/AHU/校园卡/雨课堂/学习通）与离线回放 |
| `test_web.mjs` / `test_cxgap.py` + `cxgap_runner.mjs` | 前端 Node 单元测试（含 `error-reporter.js` / `ppt.js` / `cxinteract.js` 等）与滑块缺口算法 |
| `test_autosign.py` / `test_cx*.py` / `test_ykt*.py` / `test_jw*.py` / `test_ahu_qr.py` / `test_ycard.py` / `test_ai*.py` / `test_liveqr.py` / `test_preliveqr.py` / `test_rtmp2flv.py` / `test_streamhub.py` / `test_updater.py` / `test_diag.py` / `test_release.py` | 各业务域与基础设施专项单元测试 |

## docs/ — 文档

| 文件 | 内容 |
|---|---|
| `architecture.md` | 进程/线程模型、模块职责、核心数据链路 |
| `config-files.md` | `.config/` 每个文件的字段契约与敏感性 |
| `files.md` | 本文件（仓库文件索引） |
| `routes.md` | 全量 HTTP 路由表（由 `tools/dump_routes.py` 自动生成） |
| `release-checklist.md` | 发版前手测清单 |
| `releases/release-*.md` | 各历史版本完整发布说明归档（1.4.3 → 3.3.8） |
| `直播协议逆向报告.md` / `动态码-*.md` / `ui-redesign-plan*.md` | 协议逆向记录与交互设计方案 |
