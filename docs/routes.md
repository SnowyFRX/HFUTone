# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 88 条：GET 37 / POST 51；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（42 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2820 |
| GET | `/api/ykt/*` | 前缀 | 2827 |
| GET | `/api/cx/*` | 前缀 | 2830 |
| GET | `/api/jw/*` | 前缀 | 2833 |
| GET | `/api/settings` | 精确 | 2836 |
| GET | `/api/update/check` | 精确 | 2841 |
| GET | `/api/update/status` | 精确 | 2846 |
| GET | `/api/diag/text` | 精确 | 2849 |
| GET | `/api/diag/export` | 精确 | 2863 |
| GET | `/api/autosign/state` | 精确 | 2877 |
| GET | `/api/autosign/report` | 精确 | 2881 |
| GET | `/api/live/state` | 精确 | 2884 |
| GET | `/api/live/ppt/ws` | 精确 | 2893 |
| GET | `/api/*` | 前缀 | 2896 |
| POST | `/api/ykt/*` | 前缀 | 2953 |
| POST | `/api/cx/*` | 前缀 | 2956 |
| POST | `/api/jw/*` | 前缀 | 2959 |
| POST | `/api/settings` | 精确 | 2964 |
| POST | `/api/app/lifecycle` | 精确 | 2975 |
| POST | `/api/ai/cache` | 精确 | 2985 |
| POST | `/api/ai/models` | 精确 | 3009 |
| POST | `/api/ai/test` | 精确 | 3018 |
| POST | `/api/ai/explain` | 精确 | 3027 |
| POST | `/api/ai/explain_stream` | 精确 | 3036 |
| POST | `/api/update/download` | 精确 | 3068 |
| POST | `/api/update/cancel` | 精确 | 3073 |
| POST | `/api/update/open` | 精确 | 3077 |
| POST | `/api/autosign/backfill` | 精确 | 3081 |
| POST | `/api/autosign/trigger` | 精确 | 3114 |
| POST | `/api/autosign/test_webhook` | 精确 | 3120 |
| POST | `/api/autosign/clear` | 精确 | 3126 |
| POST | `/api/autosign/report/save` | 精确 | 3131 |
| POST | `/api/live/ppt/stop` | 精确 | 3184 |
| POST | `/api/live/ppt/start` | 精确 | 3191 |
| POST | `/api/client_log` | 精确 | 3229 |
| POST | `/api/diagnose` | 精确 | 3237 |
| POST | `/api/refresh` | 精确 | 3248 |
| POST | `/api/relogin` | 精确 | 3255 |
| POST | `/api/login` | 精确 | 3260 |
| POST | `/api/streams` | 精确 | 3289 |
| POST | `/api/play` | 精确 | 3298 |
| POST | `/api/close_players` | 精确 | 3372 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2357 |
| GET | `/api/ykt/applogin/state` | 精确 | 2368 |
| GET | `/api/ykt/state` | 精确 | 2372 |
| GET | `/api/ykt/qrframe` | 精确 | 2380 |
| GET | `/api/ykt/img` | 精确 | 2385 |
| GET | `/api/ykt/profile` | 精确 | 2409 |
| GET | `/api/ykt/lessons` | 精确 | 2418 |
| GET | `/api/ykt/pres` | 精确 | 2427 |
| GET | `/api/ykt/preslist` | 精确 | 2450 |
| GET | `/api/ykt/questions` | 精确 | 2459 |
| POST | `/api/ykt/applogin/start` | 精确 | 2483 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2496 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2508 |
| POST | `/api/ykt/applogin/state` | 精确 | 2595 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2599 |
| POST | `/api/ykt/logout` | 精确 | 2607 |
| POST | `/api/ykt/refresh` | 精确 | 2617 |
| POST | `/api/ykt/checkin` | 精确 | 2622 |
| POST | `/api/ykt/checkin_all` | 精确 | 2684 |
| POST | `/api/ykt/mark` | 精确 | 2748 |
| POST | `/api/ykt/answer` | 精确 | 2764 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1756 |
| GET | `/api/cx/captcha/img` | 精确 | 1774 |
| GET | `/api/cx/im/session` | 精确 | 1791 |
| GET | `/api/cx/im/status` | 精确 | 1795 |
| GET | `/api/cx/state` | 精确 | 1799 |
| GET | `/api/cx/qr` | 精确 | 1803 |
| GET | `/api/cx/qr/img` | 精确 | 1827 |
| GET | `/api/cx/qr/poll` | 精确 | 1849 |
| GET | `/api/cx/courses` | 精确 | 1874 |
| GET | `/api/cx/face` | 精确 | 1905 |
| GET | `/api/cx/place/search` | 精确 | 1929 |
| GET | `/api/cx/place/suggest` | 精确 | 1948 |
| GET | `/api/cx/scan` | 精确 | 1967 |
| POST | `/api/cx/login` | 精确 | 1979 |
| POST | `/api/cx/logout` | 精确 | 1998 |
| POST | `/api/cx/im/reconnect` | 精确 | 2010 |
| POST | `/api/cx/scan` | 精确 | 2015 |
| POST | `/api/cx/sign` | 精确 | 2020 |
| POST | `/api/cx/face` | 精确 | 2186 |
| POST | `/api/cx/sign_all` | 精确 | 2208 |
| POST | `/api/cx/im/events` | 精确 | 2230 |
| POST | `/api/cx/captcha/verify` | 精确 | 2247 |
| POST | `/api/cx/chat/scan` | 精确 | 2264 |
| POST | `/api/cx/qr_image` | 精确 | 2296 |
| POST | `/api/cx/qr_parse` | 精确 | 2335 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
