# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 91 条：GET 38 / POST 53；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（45 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3004 |
| GET | `/api/ykt/*` | 前缀 | 3011 |
| GET | `/api/cx/*` | 前缀 | 3014 |
| GET | `/api/jw/*` | 前缀 | 3017 |
| GET | `/api/settings` | 精确 | 3020 |
| GET | `/api/settings/export` | 精确 | 3025 |
| GET | `/api/update/check` | 精确 | 3030 |
| GET | `/api/update/status` | 精确 | 3035 |
| GET | `/api/diag/text` | 精确 | 3038 |
| GET | `/api/diag/export` | 精确 | 3052 |
| GET | `/api/autosign/state` | 精确 | 3066 |
| GET | `/api/autosign/report` | 精确 | 3070 |
| GET | `/api/live/state` | 精确 | 3073 |
| GET | `/api/live/ppt/ws` | 精确 | 3082 |
| GET | `/api/*` | 前缀 | 3085 |
| POST | `/api/ykt/*` | 前缀 | 3142 |
| POST | `/api/cx/*` | 前缀 | 3145 |
| POST | `/api/jw/*` | 前缀 | 3148 |
| POST | `/api/settings` | 精确 | 3153 |
| POST | `/api/settings/import` | 精确 | 3164 |
| POST | `/api/app/lifecycle` | 精确 | 3177 |
| POST | `/api/ai/cache` | 精确 | 3187 |
| POST | `/api/ai/models` | 精确 | 3211 |
| POST | `/api/ai/test` | 精确 | 3220 |
| POST | `/api/ai/explain` | 精确 | 3229 |
| POST | `/api/ai/explain_stream` | 精确 | 3238 |
| POST | `/api/update/download` | 精确 | 3270 |
| POST | `/api/update/cancel` | 精确 | 3275 |
| POST | `/api/update/open` | 精确 | 3279 |
| POST | `/api/autosign/backfill` | 精确 | 3283 |
| POST | `/api/autosign/trigger` | 精确 | 3316 |
| POST | `/api/autosign/test_webhook` | 精确 | 3322 |
| POST | `/api/autosign/test_notify` | 精确 | 3328 |
| POST | `/api/autosign/clear` | 精确 | 3334 |
| POST | `/api/autosign/report/save` | 精确 | 3339 |
| POST | `/api/live/ppt/stop` | 精确 | 3392 |
| POST | `/api/live/ppt/start` | 精确 | 3399 |
| POST | `/api/client_log` | 精确 | 3437 |
| POST | `/api/diagnose` | 精确 | 3445 |
| POST | `/api/refresh` | 精确 | 3456 |
| POST | `/api/relogin` | 精确 | 3463 |
| POST | `/api/login` | 精确 | 3468 |
| POST | `/api/streams` | 精确 | 3499 |
| POST | `/api/play` | 精确 | 3508 |
| POST | `/api/close_players` | 精确 | 3582 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2540 |
| GET | `/api/ykt/applogin/state` | 精确 | 2551 |
| GET | `/api/ykt/state` | 精确 | 2555 |
| GET | `/api/ykt/qrframe` | 精确 | 2563 |
| GET | `/api/ykt/img` | 精确 | 2568 |
| GET | `/api/ykt/profile` | 精确 | 2592 |
| GET | `/api/ykt/lessons` | 精确 | 2601 |
| GET | `/api/ykt/pres` | 精确 | 2610 |
| GET | `/api/ykt/preslist` | 精确 | 2633 |
| GET | `/api/ykt/questions` | 精确 | 2642 |
| POST | `/api/ykt/applogin/start` | 精确 | 2666 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2679 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2691 |
| POST | `/api/ykt/applogin/state` | 精确 | 2778 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2782 |
| POST | `/api/ykt/logout` | 精确 | 2790 |
| POST | `/api/ykt/refresh` | 精确 | 2800 |
| POST | `/api/ykt/checkin` | 精确 | 2805 |
| POST | `/api/ykt/checkin_all` | 精确 | 2867 |
| POST | `/api/ykt/mark` | 精确 | 2931 |
| POST | `/api/ykt/answer` | 精确 | 2947 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1874 |
| GET | `/api/cx/captcha/img` | 精确 | 1892 |
| GET | `/api/cx/im/session` | 精确 | 1909 |
| GET | `/api/cx/im/status` | 精确 | 1913 |
| GET | `/api/cx/state` | 精确 | 1917 |
| GET | `/api/cx/qr` | 精确 | 1921 |
| GET | `/api/cx/qr/img` | 精确 | 1945 |
| GET | `/api/cx/qr/poll` | 精确 | 1967 |
| GET | `/api/cx/courses` | 精确 | 1992 |
| GET | `/api/cx/face` | 精确 | 2088 |
| GET | `/api/cx/place/search` | 精确 | 2112 |
| GET | `/api/cx/place/suggest` | 精确 | 2131 |
| GET | `/api/cx/scan` | 精确 | 2150 |
| POST | `/api/cx/login` | 精确 | 2162 |
| POST | `/api/cx/logout` | 精确 | 2181 |
| POST | `/api/cx/im/reconnect` | 精确 | 2193 |
| POST | `/api/cx/scan` | 精确 | 2198 |
| POST | `/api/cx/sign` | 精确 | 2203 |
| POST | `/api/cx/face` | 精确 | 2369 |
| POST | `/api/cx/sign_all` | 精确 | 2391 |
| POST | `/api/cx/im/events` | 精确 | 2413 |
| POST | `/api/cx/captcha/verify` | 精确 | 2430 |
| POST | `/api/cx/chat/scan` | 精确 | 2447 |
| POST | `/api/cx/qr_image` | 精确 | 2479 |
| POST | `/api/cx/qr_parse` | 精确 | 2518 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
