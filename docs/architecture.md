# 架构

一句话：**一个跑在本机的 HTTP 服务 + 一层 WebView 前端，两套壳共用同一份 Python。**

这么做不是为了好看，是被逼的：学习通的签到消息只在 App 身份下的长连接里推，雨课堂的动态码要 App 头，
这些都不该出现在 JS 里（WebView 的定时器一切后台就被节流）。所以业务全部下沉到 Python，
前端退化成纯视图层，壳只负责「把 Python 拉起来 + 塞一个 WebView」。

## 进程与线程

```
┌──────────────────────────── 桌面（HFUTone.exe, PyInstaller）────────────────────────────┐
│  Qt 主线程                                                                              │
│    QWebEngineView  ──http://127.0.0.1:<port>──┐                                         │
│                                              │                                         │
│  ThreadingHTTPServer（web/server.py）  ◄─────┘                                         │
│    ├─ 请求线程：路由 → src/<业务> → 上游（学习通 / 雨课堂 / 环信）                       │
│    ├─ cx-im 线程：环信长连接（src/cxim.py），心跳 20s、50s 无下行判超时                   │
│    ├─ autosign 线程：轮询与兜底（src/autosign.py），IM 在线走低频、离线降到 45s            │
│    └─ ppt 推流线程：src/wsserve.py（/api/live/ppt/ws）                                   │
│  mpv 子进程：直播画面（src/hfutplay.py 拉起）                                            │
└─────────────────────────────────────────────────────────────────────────────────────────┘

┌──────────────────────────── 安卓（Chaquopy，同一进程）──────────────────────────────────┐
│  MainActivity（WebView）──http://127.0.0.1:<port>──┐                                    │
│                                                   │                                     │
│  KeepAliveService（前台服务）── Boot.ensure ──► Python 运行时（src/android_boot.py）      │
│     └─ 同一个 web/server.py，同一个 ThreadingHTTPServer，同一套 src/<业务>               │
│  没有 mpv、没有直播：手机上只保留签到相关（课表与直播要校园网 + 播放器）                   │
└─────────────────────────────────────────────────────────────────────────────────────────┘
```

端口：`web/server.py` 默认 8765，被占用就 `pick_port` 往上找；`HFUT_PORT` 可覆盖。
壳拿到端口后直接加载 `http://127.0.0.1:<port>/`，静态资源由同一个 server 发。

## 目录职责

| 路径 | 职责 | 改动风险 |
|---|---|---|
| `web/server.py` | HTTP 路由 + 全局状态（2300 多行的分发层，67 条路由） | 高：所有接口都从这里进，见 [routes.md](routes.md) |
| `web/*.js` | 前端视图；`ppt.js` 管直播与设置，`app.js`/`cx.js`/`ykt.js` 各管一摊 | 中：无构建、无类型，改完只能靠手测 |
| `src/yktapi.py` | 雨课堂接口（登录、课表、课件、答题、签到） | 中 |
| `src/yktcore.py` | 基础设施：`.config` 目录、日志、curl 封装、`Store`（ykt.json） | 高：所有模块都依赖它 |
| `src/yktapplogin.py` | App 身份登录 + 人机验证（TCaptcha） | 中 |
| `src/yktws.py` / `src/hfutlive.py` | 直播 WebSocket 与课表 | 低（安卓不用） |
| `src/cxapi.py` | 学习通接口（登录、课程、活动、签到入口） | 中 |
| `src/cxsign.py` | 签到动作本身：位置 / 二维码 / 手势 / 签到码 / 滑块 | 高 |
| `src/cxcrypto.py` / `src/cxdes.py` | 学习通的加解密细节 | 高：改错就整条链 400 |
| `src/cxchat.py` | 群聊 REST（群列表、漫游） | 低 |
| `src/cxim.py` | 环信 MSYNC 长连接（SockJS + WebSocket + Protobuf，纯标准库） | 高：后台秒签全靠它 |
| `src/autosign.py` | 守护线程：轮询、判重、触发签到、发事件 | 高 |
| `src/diag.py` | 诊断包（脱敏后的版本/平台/状态/日志） | 低 |
| `src/updater.py` | 检查更新（jsDelivr @latest → @main → atom 三路降级） | 低 |
| `android/app/src/main/java/` | 安卓壳：WebView、前台服务、通知、悬浮窗、CrashHandler | 高：生命周期与 ROM 差异 |
| `tools/` | 打包、发布自检、路由表、静态检查 | 低 |
| `docs/` | 本文件、[routes.md](routes.md)、[config-files.md](config-files.md)、发布说明 | 低 |

## 一次普通请求

```
前端 fetch('/api/cx/...')
  → ThreadingHTTPServer.do_GET
    → if path.startswith('/api/cx/'): self._cx_get(path)
      → cxapi / cxsign 发请求到学习通
        → self._json({...}) 回前端
```

两条转发口：`/api/ykt/*` → `_ykt_get` / `_ykt_post`，`/api/cx/*` → `_cx_get` / `_cx_post`。
`/api/` 兜底分支排在最后，返回 JSON 404 —— **新接口别写在它后面**。

## 一次自动签到（后端链路）

```
环信推送 CommNotice
  → cxim._session_once 解 MSYNC → decode_meta_to_activity()
    → autosign._on_activities（判重、写事件）
      → cxsign 执行签到（位置 / 滑块 / 二维码 / 手势）
        → 结果写入 stats + events
          → KeepAliveService 每 5s 读 /api/autosign/state
            → 刷新胶囊通知；签成功则弹横幅（悬浮窗优先）
```

人工环节（验证码、手势、签到码、未配坐标的位置签到）**不绕过**，落成「需人工」事件。
二维码是例外：给出二维码或它解析后的链接，过期也照样提交。

## 约定

- 没有自己的服务端。凭据、设置、日志全部落在本机 `.config/`（见 [config-files.md](config-files.md)）。
- 唯一的第三方连接是环信长连接（学习通把群消息托管在环信），拿不到手机号之外的额外身份。
- 发布物里不许出现 `.config/`：`tools/release_check.py` 三层判据，命中即失败。
- 安卓端没有 `fork`：Python 与 Java 同进程，`KeepAliveService` 被杀 = 守护停摆。