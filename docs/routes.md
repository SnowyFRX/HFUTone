# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 111 条：GET 44 / POST 67；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 4322 |
| GET | `/api/ykt/*` | 前缀 | 4329 |
| GET | `/api/cx/*` | 前缀 | 4332 |
| GET | `/api/jw/*` | 前缀 | 4335 |
| GET | `/api/settings` | 精确 | 4338 |
| GET | `/api/settings/export` | 精确 | 4343 |
| GET | `/api/cloud/notices` | 精确 | 4348 |
| GET | `/api/update/check` | 精确 | 4354 |
| GET | `/api/update/status` | 精确 | 4359 |
| GET | `/api/diag/text` | 精确 | 4362 |
| GET | `/api/diag/export` | 精确 | 4376 |
| GET | `/api/autosign/state` | 精确 | 4390 |
| GET | `/api/autosign/report` | 精确 | 4394 |
| GET | `/api/live/campus` | 精确 | 4397 |
| GET | `/api/live/state` | 精确 | 4406 |
| GET | `/api/live/flv` | 精确 | 4417 |
| GET | `/api/live/hls` | 精确 | 4420 |
| GET | `/api/live/ppt/ws` | 精确 | 4423 |
| GET | `/api/*` | 前缀 | 4426 |
| POST | `/api/ykt/*` | 前缀 | 4591 |
| POST | `/api/cx/*` | 前缀 | 4594 |
| POST | `/api/jw/*` | 前缀 | 4597 |
| POST | `/api/cloud/notices` | 精确 | 4604 |
| POST | `/api/cloud/read` | 精确 | 4608 |
| POST | `/api/cloud/telemetry` | 精确 | 4622 |
| POST | `/api/settings` | 精确 | 4657 |
| POST | `/api/settings/import` | 精确 | 4674 |
| POST | `/api/app/lifecycle` | 精确 | 4687 |
| POST | `/api/ai/cache` | 精确 | 4697 |
| POST | `/api/ai/models` | 精确 | 4721 |
| POST | `/api/ai/test` | 精确 | 4730 |
| POST | `/api/ai/explain` | 精确 | 4739 |
| POST | `/api/ai/explain_stream` | 精确 | 4748 |
| POST | `/api/update/download` | 精确 | 4780 |
| POST | `/api/update/cancel` | 精确 | 4785 |
| POST | `/api/update/open` | 精确 | 4789 |
| POST | `/api/autosign/backfill` | 精确 | 4793 |
| POST | `/api/autosign/trigger` | 精确 | 4826 |
| POST | `/api/autosign/test_webhook` | 精确 | 4832 |
| POST | `/api/autosign/test_notify` | 精确 | 4838 |
| POST | `/api/autosign/clear` | 精确 | 4844 |
| POST | `/api/autosign/report/save` | 精确 | 4849 |
| POST | `/api/live/ppt/stop` | 精确 | 4902 |
| POST | `/api/live/stop` | 精确 | 4910 |
| POST | `/api/live/qr_frame` | 精确 | 4920 |
| POST | `/api/live/ppt/start` | 精确 | 4938 |
| POST | `/api/client_log` | 精确 | 4996 |
| POST | `/api/diagnose` | 精确 | 5004 |
| POST | `/api/refresh` | 精确 | 5015 |
| POST | `/api/relogin` | 精确 | 5022 |
| POST | `/api/login` | 精确 | 5027 |
| POST | `/api/streams` | 精确 | 5059 |
| POST | `/api/play` | 精确 | 5068 |
| POST | `/api/close_players` | 精确 | 5142 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 3348 |
| GET | `/api/ykt/applogin/page` | 精确 | 3356 |
| GET | `/api/ykt/applogin/state` | 精确 | 3367 |
| GET | `/api/ykt/state` | 精确 | 3371 |
| GET | `/api/ykt/qrframe` | 精确 | 3379 |
| GET | `/api/ykt/live_qr` | 精确 | 3384 |
| GET | `/api/ykt/img` | 精确 | 3465 |
| GET | `/api/ykt/profile` | 精确 | 3489 |
| GET | `/api/ykt/lessons` | 精确 | 3498 |
| GET | `/api/ykt/pres` | 精确 | 3507 |
| GET | `/api/ykt/preslist` | 精确 | 3531 |
| GET | `/api/ykt/questions` | 精确 | 3540 |
| POST | `/api/ykt/applogin/start` | 精确 | 3567 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3586 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3602 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 3717 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 3732 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 3787 |
| POST | `/api/ykt/applogin/state` | 精确 | 3792 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3796 |
| POST | `/api/ykt/logout` | 精确 | 3804 |
| POST | `/api/ykt/refresh` | 精确 | 3820 |
| POST | `/api/ykt/checkin` | 精确 | 3825 |
| POST | `/api/ykt/checkin_all` | 精确 | 3895 |
| POST | `/api/ykt/accounts` | 精确 | 3967 |
| POST | `/api/ykt/accounts/rename` | 精确 | 3980 |
| POST | `/api/ykt/accounts/remove` | 精确 | 3992 |
| POST | `/api/ykt/fanout` | 精确 | 4003 |
| POST | `/api/ykt/scan_signin` | 精确 | 4122 |
| POST | `/api/ykt/mark` | 精确 | 4170 |
| POST | `/api/ykt/probe_now` | 精确 | 4201 |
| POST | `/api/ykt/answer` | 精确 | 4264 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2662 |
| GET | `/api/cx/captcha/img` | 精确 | 2680 |
| GET | `/api/cx/im/session` | 精确 | 2697 |
| GET | `/api/cx/im/status` | 精确 | 2701 |
| GET | `/api/cx/state` | 精确 | 2705 |
| GET | `/api/cx/qr` | 精确 | 2719 |
| GET | `/api/cx/qr/img` | 精确 | 2743 |
| GET | `/api/cx/qr/poll` | 精确 | 2765 |
| GET | `/api/cx/courses` | 精确 | 2790 |
| GET | `/api/cx/face` | 精确 | 2886 |
| GET | `/api/cx/place/search` | 精确 | 2910 |
| GET | `/api/cx/place/suggest` | 精确 | 2929 |
| GET | `/api/cx/scan` | 精确 | 2948 |
| POST | `/api/cx/login` | 精确 | 2960 |
| POST | `/api/cx/logout` | 精确 | 2979 |
| POST | `/api/cx/im/reconnect` | 精确 | 2991 |
| POST | `/api/cx/scan` | 精确 | 2996 |
| POST | `/api/cx/sign` | 精确 | 3011 |
| POST | `/api/cx/face` | 精确 | 3177 |
| POST | `/api/cx/sign_all` | 精确 | 3199 |
| POST | `/api/cx/im/events` | 精确 | 3221 |
| POST | `/api/cx/captcha/verify` | 精确 | 3238 |
| POST | `/api/cx/chat/scan` | 精确 | 3255 |
| POST | `/api/cx/qr_image` | 精确 | 3287 |
| POST | `/api/cx/qr_parse` | 精确 | 3326 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
