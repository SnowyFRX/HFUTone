# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 91 条：GET 38 / POST 53；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（45 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3002 |
| GET | `/api/ykt/*` | 前缀 | 3009 |
| GET | `/api/cx/*` | 前缀 | 3012 |
| GET | `/api/jw/*` | 前缀 | 3015 |
| GET | `/api/settings` | 精确 | 3018 |
| GET | `/api/settings/export` | 精确 | 3023 |
| GET | `/api/update/check` | 精确 | 3028 |
| GET | `/api/update/status` | 精确 | 3033 |
| GET | `/api/diag/text` | 精确 | 3036 |
| GET | `/api/diag/export` | 精确 | 3050 |
| GET | `/api/autosign/state` | 精确 | 3064 |
| GET | `/api/autosign/report` | 精确 | 3068 |
| GET | `/api/live/state` | 精确 | 3071 |
| GET | `/api/live/ppt/ws` | 精确 | 3080 |
| GET | `/api/*` | 前缀 | 3083 |
| POST | `/api/ykt/*` | 前缀 | 3140 |
| POST | `/api/cx/*` | 前缀 | 3143 |
| POST | `/api/jw/*` | 前缀 | 3146 |
| POST | `/api/settings` | 精确 | 3151 |
| POST | `/api/settings/import` | 精确 | 3162 |
| POST | `/api/app/lifecycle` | 精确 | 3175 |
| POST | `/api/ai/cache` | 精确 | 3185 |
| POST | `/api/ai/models` | 精确 | 3209 |
| POST | `/api/ai/test` | 精确 | 3218 |
| POST | `/api/ai/explain` | 精确 | 3227 |
| POST | `/api/ai/explain_stream` | 精确 | 3236 |
| POST | `/api/update/download` | 精确 | 3268 |
| POST | `/api/update/cancel` | 精确 | 3273 |
| POST | `/api/update/open` | 精确 | 3277 |
| POST | `/api/autosign/backfill` | 精确 | 3281 |
| POST | `/api/autosign/trigger` | 精确 | 3314 |
| POST | `/api/autosign/test_webhook` | 精确 | 3320 |
| POST | `/api/autosign/test_notify` | 精确 | 3326 |
| POST | `/api/autosign/clear` | 精确 | 3332 |
| POST | `/api/autosign/report/save` | 精确 | 3337 |
| POST | `/api/live/ppt/stop` | 精确 | 3390 |
| POST | `/api/live/ppt/start` | 精确 | 3397 |
| POST | `/api/client_log` | 精确 | 3435 |
| POST | `/api/diagnose` | 精确 | 3443 |
| POST | `/api/refresh` | 精确 | 3454 |
| POST | `/api/relogin` | 精确 | 3461 |
| POST | `/api/login` | 精确 | 3466 |
| POST | `/api/streams` | 精确 | 3497 |
| POST | `/api/play` | 精确 | 3506 |
| POST | `/api/close_players` | 精确 | 3580 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2538 |
| GET | `/api/ykt/applogin/state` | 精确 | 2549 |
| GET | `/api/ykt/state` | 精确 | 2553 |
| GET | `/api/ykt/qrframe` | 精确 | 2561 |
| GET | `/api/ykt/img` | 精确 | 2566 |
| GET | `/api/ykt/profile` | 精确 | 2590 |
| GET | `/api/ykt/lessons` | 精确 | 2599 |
| GET | `/api/ykt/pres` | 精确 | 2608 |
| GET | `/api/ykt/preslist` | 精确 | 2631 |
| GET | `/api/ykt/questions` | 精确 | 2640 |
| POST | `/api/ykt/applogin/start` | 精确 | 2664 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2677 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2689 |
| POST | `/api/ykt/applogin/state` | 精确 | 2776 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2780 |
| POST | `/api/ykt/logout` | 精确 | 2788 |
| POST | `/api/ykt/refresh` | 精确 | 2798 |
| POST | `/api/ykt/checkin` | 精确 | 2803 |
| POST | `/api/ykt/checkin_all` | 精确 | 2865 |
| POST | `/api/ykt/mark` | 精确 | 2929 |
| POST | `/api/ykt/answer` | 精确 | 2945 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1872 |
| GET | `/api/cx/captcha/img` | 精确 | 1890 |
| GET | `/api/cx/im/session` | 精确 | 1907 |
| GET | `/api/cx/im/status` | 精确 | 1911 |
| GET | `/api/cx/state` | 精确 | 1915 |
| GET | `/api/cx/qr` | 精确 | 1919 |
| GET | `/api/cx/qr/img` | 精确 | 1943 |
| GET | `/api/cx/qr/poll` | 精确 | 1965 |
| GET | `/api/cx/courses` | 精确 | 1990 |
| GET | `/api/cx/face` | 精确 | 2086 |
| GET | `/api/cx/place/search` | 精确 | 2110 |
| GET | `/api/cx/place/suggest` | 精确 | 2129 |
| GET | `/api/cx/scan` | 精确 | 2148 |
| POST | `/api/cx/login` | 精确 | 2160 |
| POST | `/api/cx/logout` | 精确 | 2179 |
| POST | `/api/cx/im/reconnect` | 精确 | 2191 |
| POST | `/api/cx/scan` | 精确 | 2196 |
| POST | `/api/cx/sign` | 精确 | 2201 |
| POST | `/api/cx/face` | 精确 | 2367 |
| POST | `/api/cx/sign_all` | 精确 | 2389 |
| POST | `/api/cx/im/events` | 精确 | 2411 |
| POST | `/api/cx/captcha/verify` | 精确 | 2428 |
| POST | `/api/cx/chat/scan` | 精确 | 2445 |
| POST | `/api/cx/qr_image` | 精确 | 2477 |
| POST | `/api/cx/qr_parse` | 精确 | 2516 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
