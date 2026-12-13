# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 102 条：GET 43 / POST 59；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3544 |
| GET | `/api/ykt/*` | 前缀 | 3551 |
| GET | `/api/cx/*` | 前缀 | 3554 |
| GET | `/api/jw/*` | 前缀 | 3557 |
| GET | `/api/settings` | 精确 | 3560 |
| GET | `/api/settings/export` | 精确 | 3565 |
| GET | `/api/cloud/notices` | 精确 | 3570 |
| GET | `/api/update/check` | 精确 | 3576 |
| GET | `/api/update/status` | 精确 | 3581 |
| GET | `/api/diag/text` | 精确 | 3584 |
| GET | `/api/diag/export` | 精确 | 3598 |
| GET | `/api/autosign/state` | 精确 | 3612 |
| GET | `/api/autosign/report` | 精确 | 3616 |
| GET | `/api/live/campus` | 精确 | 3619 |
| GET | `/api/live/state` | 精确 | 3628 |
| GET | `/api/live/flv` | 精确 | 3639 |
| GET | `/api/live/hls` | 精确 | 3642 |
| GET | `/api/live/ppt/ws` | 精确 | 3645 |
| GET | `/api/*` | 前缀 | 3648 |
| POST | `/api/ykt/*` | 前缀 | 3808 |
| POST | `/api/cx/*` | 前缀 | 3811 |
| POST | `/api/jw/*` | 前缀 | 3814 |
| POST | `/api/cloud/notices` | 精确 | 3821 |
| POST | `/api/cloud/read` | 精确 | 3825 |
| POST | `/api/cloud/telemetry` | 精确 | 3839 |
| POST | `/api/settings` | 精确 | 3874 |
| POST | `/api/settings/import` | 精确 | 3891 |
| POST | `/api/app/lifecycle` | 精确 | 3904 |
| POST | `/api/ai/cache` | 精确 | 3914 |
| POST | `/api/ai/models` | 精确 | 3938 |
| POST | `/api/ai/test` | 精确 | 3947 |
| POST | `/api/ai/explain` | 精确 | 3956 |
| POST | `/api/ai/explain_stream` | 精确 | 3965 |
| POST | `/api/update/download` | 精确 | 3997 |
| POST | `/api/update/cancel` | 精确 | 4002 |
| POST | `/api/update/open` | 精确 | 4006 |
| POST | `/api/autosign/backfill` | 精确 | 4010 |
| POST | `/api/autosign/trigger` | 精确 | 4043 |
| POST | `/api/autosign/test_webhook` | 精确 | 4049 |
| POST | `/api/autosign/test_notify` | 精确 | 4055 |
| POST | `/api/autosign/clear` | 精确 | 4061 |
| POST | `/api/autosign/report/save` | 精确 | 4066 |
| POST | `/api/live/ppt/stop` | 精确 | 4119 |
| POST | `/api/live/stop` | 精确 | 4127 |
| POST | `/api/live/qr_frame` | 精确 | 4137 |
| POST | `/api/live/ppt/start` | 精确 | 4155 |
| POST | `/api/client_log` | 精确 | 4213 |
| POST | `/api/diagnose` | 精确 | 4221 |
| POST | `/api/refresh` | 精确 | 4232 |
| POST | `/api/relogin` | 精确 | 4239 |
| POST | `/api/login` | 精确 | 4244 |
| POST | `/api/streams` | 精确 | 4276 |
| POST | `/api/play` | 精确 | 4285 |
| POST | `/api/close_players` | 精确 | 4359 |

## 雨课堂（23 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2934 |
| GET | `/api/ykt/applogin/state` | 精确 | 2945 |
| GET | `/api/ykt/state` | 精确 | 2949 |
| GET | `/api/ykt/qrframe` | 精确 | 2957 |
| GET | `/api/ykt/live_qr` | 精确 | 2962 |
| GET | `/api/ykt/img` | 精确 | 3009 |
| GET | `/api/ykt/profile` | 精确 | 3033 |
| GET | `/api/ykt/lessons` | 精确 | 3042 |
| GET | `/api/ykt/pres` | 精确 | 3051 |
| GET | `/api/ykt/preslist` | 精确 | 3075 |
| GET | `/api/ykt/questions` | 精确 | 3084 |
| POST | `/api/ykt/applogin/start` | 精确 | 3111 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3124 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3136 |
| POST | `/api/ykt/applogin/state` | 精确 | 3223 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3227 |
| POST | `/api/ykt/logout` | 精确 | 3235 |
| POST | `/api/ykt/refresh` | 精确 | 3245 |
| POST | `/api/ykt/checkin` | 精确 | 3250 |
| POST | `/api/ykt/checkin_all` | 精确 | 3320 |
| POST | `/api/ykt/mark` | 精确 | 3392 |
| POST | `/api/ykt/probe_now` | 精确 | 3423 |
| POST | `/api/ykt/answer` | 精确 | 3486 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2248 |
| GET | `/api/cx/captcha/img` | 精确 | 2266 |
| GET | `/api/cx/im/session` | 精确 | 2283 |
| GET | `/api/cx/im/status` | 精确 | 2287 |
| GET | `/api/cx/state` | 精确 | 2291 |
| GET | `/api/cx/qr` | 精确 | 2305 |
| GET | `/api/cx/qr/img` | 精确 | 2329 |
| GET | `/api/cx/qr/poll` | 精确 | 2351 |
| GET | `/api/cx/courses` | 精确 | 2376 |
| GET | `/api/cx/face` | 精确 | 2472 |
| GET | `/api/cx/place/search` | 精确 | 2496 |
| GET | `/api/cx/place/suggest` | 精确 | 2515 |
| GET | `/api/cx/scan` | 精确 | 2534 |
| POST | `/api/cx/login` | 精确 | 2546 |
| POST | `/api/cx/logout` | 精确 | 2565 |
| POST | `/api/cx/im/reconnect` | 精确 | 2577 |
| POST | `/api/cx/scan` | 精确 | 2582 |
| POST | `/api/cx/sign` | 精确 | 2597 |
| POST | `/api/cx/face` | 精确 | 2763 |
| POST | `/api/cx/sign_all` | 精确 | 2785 |
| POST | `/api/cx/im/events` | 精确 | 2807 |
| POST | `/api/cx/captcha/verify` | 精确 | 2824 |
| POST | `/api/cx/chat/scan` | 精确 | 2841 |
| POST | `/api/cx/qr_image` | 精确 | 2873 |
| POST | `/api/cx/qr_parse` | 精确 | 2912 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
