# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 109 条：GET 44 / POST 65；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3746 |
| GET | `/api/ykt/*` | 前缀 | 3753 |
| GET | `/api/cx/*` | 前缀 | 3756 |
| GET | `/api/jw/*` | 前缀 | 3759 |
| GET | `/api/settings` | 精确 | 3762 |
| GET | `/api/settings/export` | 精确 | 3767 |
| GET | `/api/cloud/notices` | 精确 | 3772 |
| GET | `/api/update/check` | 精确 | 3778 |
| GET | `/api/update/status` | 精确 | 3783 |
| GET | `/api/diag/text` | 精确 | 3786 |
| GET | `/api/diag/export` | 精确 | 3800 |
| GET | `/api/autosign/state` | 精确 | 3814 |
| GET | `/api/autosign/report` | 精确 | 3818 |
| GET | `/api/live/campus` | 精确 | 3821 |
| GET | `/api/live/state` | 精确 | 3830 |
| GET | `/api/live/flv` | 精确 | 3841 |
| GET | `/api/live/hls` | 精确 | 3844 |
| GET | `/api/live/ppt/ws` | 精确 | 3847 |
| GET | `/api/*` | 前缀 | 3850 |
| POST | `/api/ykt/*` | 前缀 | 4015 |
| POST | `/api/cx/*` | 前缀 | 4018 |
| POST | `/api/jw/*` | 前缀 | 4021 |
| POST | `/api/cloud/notices` | 精确 | 4028 |
| POST | `/api/cloud/read` | 精确 | 4032 |
| POST | `/api/cloud/telemetry` | 精确 | 4046 |
| POST | `/api/settings` | 精确 | 4081 |
| POST | `/api/settings/import` | 精确 | 4098 |
| POST | `/api/app/lifecycle` | 精确 | 4111 |
| POST | `/api/ai/cache` | 精确 | 4121 |
| POST | `/api/ai/models` | 精确 | 4145 |
| POST | `/api/ai/test` | 精确 | 4154 |
| POST | `/api/ai/explain` | 精确 | 4163 |
| POST | `/api/ai/explain_stream` | 精确 | 4172 |
| POST | `/api/update/download` | 精确 | 4204 |
| POST | `/api/update/cancel` | 精确 | 4209 |
| POST | `/api/update/open` | 精确 | 4213 |
| POST | `/api/autosign/backfill` | 精确 | 4217 |
| POST | `/api/autosign/trigger` | 精确 | 4250 |
| POST | `/api/autosign/test_webhook` | 精确 | 4256 |
| POST | `/api/autosign/test_notify` | 精确 | 4262 |
| POST | `/api/autosign/clear` | 精确 | 4268 |
| POST | `/api/autosign/report/save` | 精确 | 4273 |
| POST | `/api/live/ppt/stop` | 精确 | 4326 |
| POST | `/api/live/stop` | 精确 | 4334 |
| POST | `/api/live/qr_frame` | 精确 | 4344 |
| POST | `/api/live/ppt/start` | 精确 | 4362 |
| POST | `/api/client_log` | 精确 | 4420 |
| POST | `/api/diagnose` | 精确 | 4428 |
| POST | `/api/refresh` | 精确 | 4439 |
| POST | `/api/relogin` | 精确 | 4446 |
| POST | `/api/login` | 精确 | 4451 |
| POST | `/api/streams` | 精确 | 4483 |
| POST | `/api/play` | 精确 | 4492 |
| POST | `/api/close_players` | 精确 | 4566 |

## 雨课堂（30 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 2951 |
| GET | `/api/ykt/applogin/page` | 精确 | 2957 |
| GET | `/api/ykt/applogin/state` | 精确 | 2968 |
| GET | `/api/ykt/state` | 精确 | 2972 |
| GET | `/api/ykt/qrframe` | 精确 | 2980 |
| GET | `/api/ykt/live_qr` | 精确 | 2985 |
| GET | `/api/ykt/img` | 精确 | 3032 |
| GET | `/api/ykt/profile` | 精确 | 3056 |
| GET | `/api/ykt/lessons` | 精确 | 3065 |
| GET | `/api/ykt/pres` | 精确 | 3074 |
| GET | `/api/ykt/preslist` | 精确 | 3098 |
| GET | `/api/ykt/questions` | 精确 | 3107 |
| POST | `/api/ykt/applogin/start` | 精确 | 3134 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3147 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3159 |
| POST | `/api/ykt/applogin/state` | 精确 | 3246 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3250 |
| POST | `/api/ykt/logout` | 精确 | 3258 |
| POST | `/api/ykt/refresh` | 精确 | 3268 |
| POST | `/api/ykt/checkin` | 精确 | 3273 |
| POST | `/api/ykt/checkin_all` | 精确 | 3343 |
| POST | `/api/ykt/accounts` | 精确 | 3415 |
| POST | `/api/ykt/accounts/activate` | 精确 | 3432 |
| POST | `/api/ykt/accounts/rename` | 精确 | 3457 |
| POST | `/api/ykt/accounts/remove` | 精确 | 3467 |
| POST | `/api/ykt/fanout` | 精确 | 3480 |
| POST | `/api/ykt/scan_signin` | 精确 | 3547 |
| POST | `/api/ykt/mark` | 精确 | 3594 |
| POST | `/api/ykt/probe_now` | 精确 | 3625 |
| POST | `/api/ykt/answer` | 精确 | 3688 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2265 |
| GET | `/api/cx/captcha/img` | 精确 | 2283 |
| GET | `/api/cx/im/session` | 精确 | 2300 |
| GET | `/api/cx/im/status` | 精确 | 2304 |
| GET | `/api/cx/state` | 精确 | 2308 |
| GET | `/api/cx/qr` | 精确 | 2322 |
| GET | `/api/cx/qr/img` | 精确 | 2346 |
| GET | `/api/cx/qr/poll` | 精确 | 2368 |
| GET | `/api/cx/courses` | 精确 | 2393 |
| GET | `/api/cx/face` | 精确 | 2489 |
| GET | `/api/cx/place/search` | 精确 | 2513 |
| GET | `/api/cx/place/suggest` | 精确 | 2532 |
| GET | `/api/cx/scan` | 精确 | 2551 |
| POST | `/api/cx/login` | 精确 | 2563 |
| POST | `/api/cx/logout` | 精确 | 2582 |
| POST | `/api/cx/im/reconnect` | 精确 | 2594 |
| POST | `/api/cx/scan` | 精确 | 2599 |
| POST | `/api/cx/sign` | 精确 | 2614 |
| POST | `/api/cx/face` | 精确 | 2780 |
| POST | `/api/cx/sign_all` | 精确 | 2802 |
| POST | `/api/cx/im/events` | 精确 | 2824 |
| POST | `/api/cx/captcha/verify` | 精确 | 2841 |
| POST | `/api/cx/chat/scan` | 精确 | 2858 |
| POST | `/api/cx/qr_image` | 精确 | 2890 |
| POST | `/api/cx/qr_parse` | 精确 | 2929 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
