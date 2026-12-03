# 项目文件清单

> 只列源码、工具、文档与发布物；`dist/`、`build/`、`.config/` 这类构建/运行目录不列。
> 最后更新：2026-12-01

## 顶层

| 文件 | 作用 |
|---|---|
| `README.md` | 下载、安装、日常使用、常见问题、已知限制、隐私说明 |
| `AGENTS.md` | 协作约定：先读 git、发布物不带登录态、发版前闸门、发布节奏 |
| `build.py` | Windows 构建：对齐版本号、刷新前端指纹、PyInstaller 打包、mpv 内置 |
| `app_qt.pyw` | 桌面入口：Qt 主窗口 + QWebEngineView 加载本地服务 |
| `HFUTone.spec` | PyInstaller 配置（hiddenimports 带 cv2/numpy，web/ 整目录打包） |
| `HFUTone-1.6.1-win64.zip` | 当前发布包（桌面端） |

## src/ — Python 业务层

| 文件 | 作用 |
|---|---|
| `yktcore.py` | 基础设施：`.config` 目录、按天日志、curl/HTTP 封装、`Store`（ykt.json）、日志清理 |
| `yktapi.py` | 雨课堂接口：登录、课表、课件、答题、签到 |
| `yktapplogin.py` | 雨课堂 App 身份登录 + 人机验证（TCaptcha） |
| `aihelper.py` | AI 随堂题辅助：四协议、错误分类/重试、流式 SSE、宽松答案解析（零第三方依赖） |
| `aicache.py` | AI 解析结果共享缓存（前端手动解析与后端预生成共用，避免重复调 AI） |
| `yktws.py` | 雨课堂直播 WebSocket |
| `yktqr.py` | 二维码解码：桌面 cv2 → 安卓 Java/ZXing 两条路 |
| `cxapi.py` | 学习通接口：登录、课程、活动、签到提交、`signDetail` |
| `cxsign.py` | 签到执行：普通/二维码/手势/位置/签到码；两层定位 + 逆地理；本地已签记录 |
| `cxchat.py` | 学习通群聊 REST（群列表、漫游消息） |
| `cxim.py` | 环信 MSYNC 长连接（SockJS + WebSocket + Protobuf，纯标准库） |
| `cxcrypto.py` / `cxdes.py` | 学习通加解密细节 |
| `cxgeo.py` | 腾讯地图 WebService：地点搜索、输入联想、逆地址解析（带缓存与 key 脱敏） |
| `autosign.py` | 自动签到守护：IM 秒签、低频轮询、需人工事件、事件流 |
| `diag.py` | 诊断报告：版本/平台/守护状态/配置摘要/日志，三层脱敏 |
| `updater.py` | 检查更新：jsDelivr @latest → @main → atom 三路降级 |
| `wsserve.py` | 课件 PPT 抽帧转发（WebSocket） |
| `hfutlive.py` | HFUT 直播/课表（校园网 + 统一身份认证） |
| `hfutplay.py` | 拉起 mpv 播放器 |
| `android_boot.py` | 安卓启动：解压 assets、起 Python HTTP 服务 |
| `yktapi.py.bak_appcheckin` | 旧备份，可删 |

## web/ — 前端与本地服务

| 文件 | 作用 |
|---|---|
| `server.py` | 本地 HTTP 服务与全部路由（70 条，见 `docs/routes.md`） |
| `index.html` | 主页面：雨课堂/学习通面板、设置四档、各弹层 |
| `app.js` | 主界面逻辑（面板、直播、课表） |
| `ykt.js` | 雨课堂前端：课程、课件、签到、面板切换 |
| `cx.js` | 学习通前端：登录、签到列表、手势/位置/二维码弹层、签到提交 |
| `cxgap.js` | 滑块缺口识别（白化模型） |
| `gesture.js` | 手势签到九宫格画板 |
| `location.js` | 位置签到三字段弹层（地址/纬度/经度 + 粘贴拆解） |
| `im.js` | 环信 Web SDK 前端封装 |
| `ppt.js` | 直播画面、设置面板、诊断弹窗、更新提示 |
| `mobile.js` | 安卓端适配（侧栏常驻、说明入口） |
| `update.js` | 静默检查更新、顶栏红点 |
| `app.css` / `ykt.css` / `mobile.css` | 样式（桌面/雨课堂/移动端） |
| `ascii-sharks.bundle.js` | 背景 ASCII 动画 |
| `version.json` | 当前版本号（构建时由 build.py 对齐） |
| `im/` | 环信 Web SDK 资源 |

## android/ — 安卓壳

| 文件 | 作用 |
|---|---|
| `app/build.gradle` | 版本号（1.6.1 / 33）、ZXing 依赖、Chaquopy 配置 |
| `app/src/main/AndroidManifest.xml` | 权限、Activity、前台服务声明 |
| `MainActivity.java` | WebView、内部 scheme、文件选择器、通知权限 |
| `KeepAliveService.java` | 前台服务：胶囊通知、签到/需人工横幅、轮询状态 |
| `Boot.java` | 解压 assets、启动 Python 服务、端口管理 |
| `OverlayAlert.java` | 悬浮窗横幅（签到成功/需人工） |
| `CrashHandler.java` | Java 崩溃写 `crash.log`（64KB 滚动） |
| `QrDecode.java` | ZXing 图片解码（安卓端二维码） |
| `App.java` | Application 入口（装 CrashHandler） |
| `res/layout/notify_island.xml` | 常驻胶囊布局 |
| `res/layout/notify_alert.xml` | 横幅布局（标题可切换） |
| `res/drawable/` | 胶囊底、状态点、横幅竖条 |

## tools/ — 工具

| 文件 | 作用 |
|---|---|
| `check_all.py` | 跑 `tests/` 全部自检，退出码即结论（打包/CI 用） |
| `dump_routes.py` | 扫 `server.py` 生成 `docs/routes.md`，`--check` 校验 |
| `make_release_zip.py` | 打 Windows 发布 zip（白名单排除 + 前置自检） |
| `release_check.py` | 三层隐私检查：路径/标记/内容 |
| `release.py` | 一键发版：建/替换 Release、传附件、purge、回验 |
| `sync_desktop.py` | 把最新产物同步到桌面，只留一版 |
| `namecheck.py` | 静态查「调用了没定义的名字」 |
| `inspect_focus.py` / `probe_identity.py` / `sync_android_icon.py` / `make_shortcut.ps1` | 排查/图标/快捷方式辅助脚本 |

## tests/ — 自检

| 文件 | 覆盖 |
|---|---|
| `test_cxsign.py` | 签到分类、缺输入、验证码回环、一键签到 |
| `test_cxgeo.py` | 腾讯地图：搜索/逆地理/联想/缓存/脱敏 |
| `test_cxim.py` | 环信协议、心跳、重连 |
| `test_autosign.py` | 守护引擎、事件、统计、webhook |
| `test_diag.py` | 诊断报告、脱敏、日志截断、导出 |
| `test_qr.py` | 二维码解析、安卓 Java 兜底 |
| `test_updater.py` | 版本比较、三路降级、缓存 |
| `test_settings.py` / `test_signmode.py` / `test_headers.py` / `test_upload.py` | 设置、签到通道、请求头、上传 |
| `test_aihelper.py` | AI 解析：多协议、错误分类、重试、流式增量、宽松解析 |
| `test_ai_image.py` | AI 识图入参：魔数识别、大小守卫 |
| `test_cxgap.py` + `cxgap_runner.mjs` | 滑块缺口算法（Node 跑） |
| `replay.py` / `fixtures/` | 回放夹具 |

## docs/ — 文档

| 文件 | 内容 |
|---|---|
| `architecture.md` | 进程/线程模型、模块职责、两条数据链路 |
| `config-files.md` | `.config/` 每个文件的字段契约与敏感性 |
| `routes.md` | 70 条路由表（自动生成） |
| `release-checklist.md` | 发版前 10 分钟手测清单 |
| `release-*.md` | 各版本发布说明（1.4.3 → 1.6.1） |
| `直播协议逆向报告.md` | HFUT 直播协议逆向记录 |

## 仓库外

| 路径 | 说明 |
|---|---|
| `D:\hfutone-secret\hfutone-gh-token` | 发版 token，别同步到公开位置 |
| `C:\Users\<user>\Desktop\HFUTone-1.6.1.apk` / `-win64.zip` | 桌面副本 |
| `C:\Users\<user>\Desktop\HFUTone-说明.txt` | 说明草稿 |
