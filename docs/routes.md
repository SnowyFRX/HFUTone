# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 111 条：GET 44 / POST 67；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 4349 |
| GET | `/api/ykt/*` | 前缀 | 4356 |
| GET | `/api/cx/*` | 前缀 | 4359 |
| GET | `/api/jw/*` | 前缀 | 4362 |
| GET | `/api/settings` | 精确 | 4365 |
| GET | `/api/settings/export` | 精确 | 4370 |
| GET | `/api/cloud/notices` | 精确 | 4375 |
| GET | `/api/update/check` | 精确 | 4381 |
| GET | `/api/update/status` | 精确 | 4386 |
| GET | `/api/diag/text` | 精确 | 4389 |
| GET | `/api/diag/export` | 精确 | 4403 |
| GET | `/api/autosign/state` | 精确 | 4417 |
| GET | `/api/autosign/report` | 精确 | 4421 |
| GET | `/api/live/campus` | 精确 | 4424 |
| GET | `/api/live/state` | 精确 | 4433 |
| GET | `/api/live/flv` | 精确 | 4444 |
| GET | `/api/live/hls` | 精确 | 4447 |
| GET | `/api/live/ppt/ws` | 精确 | 4450 |
| GET | `/api/*` | 前缀 | 4453 |
| POST | `/api/ykt/*` | 前缀 | 4638 |
| POST | `/api/cx/*` | 前缀 | 4641 |
| POST | `/api/jw/*` | 前缀 | 4644 |
| POST | `/api/cloud/notices` | 精确 | 4651 |
| POST | `/api/cloud/read` | 精确 | 4655 |
| POST | `/api/cloud/telemetry` | 精确 | 4669 |
| POST | `/api/settings` | 精确 | 4704 |
| POST | `/api/settings/import` | 精确 | 4721 |
| POST | `/api/app/lifecycle` | 精确 | 4734 |
| POST | `/api/ai/cache` | 精确 | 4744 |
| POST | `/api/ai/models` | 精确 | 4768 |
| POST | `/api/ai/test` | 精确 | 4777 |
| POST | `/api/ai/explain` | 精确 | 4786 |
| POST | `/api/ai/explain_stream` | 精确 | 4795 |
| POST | `/api/update/download` | 精确 | 4827 |
| POST | `/api/update/cancel` | 精确 | 4832 |
| POST | `/api/update/open` | 精确 | 4836 |
| POST | `/api/autosign/backfill` | 精确 | 4840 |
| POST | `/api/autosign/trigger` | 精确 | 4873 |
| POST | `/api/autosign/test_webhook` | 精确 | 4879 |
| POST | `/api/autosign/test_notify` | 精确 | 4885 |
| POST | `/api/autosign/clear` | 精确 | 4891 |
| POST | `/api/autosign/report/save` | 精确 | 4896 |
| POST | `/api/live/ppt/stop` | 精确 | 4949 |
| POST | `/api/live/stop` | 精确 | 4957 |
| POST | `/api/live/qr_frame` | 精确 | 4967 |
| POST | `/api/live/ppt/start` | 精确 | 5016 |
| POST | `/api/client_log` | 精确 | 5074 |
| POST | `/api/diagnose` | 精确 | 5082 |
| POST | `/api/refresh` | 精确 | 5093 |
| POST | `/api/relogin` | 精确 | 5100 |
| POST | `/api/login` | 精确 | 5105 |
| POST | `/api/streams` | 精确 | 5137 |
| POST | `/api/play` | 精确 | 5146 |
| POST | `/api/close_players` | 精确 | 5220 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 3374 |
| GET | `/api/ykt/applogin/page` | 精确 | 3382 |
| GET | `/api/ykt/applogin/state` | 精确 | 3393 |
| GET | `/api/ykt/state` | 精确 | 3397 |
| GET | `/api/ykt/qrframe` | 精确 | 3405 |
| GET | `/api/ykt/live_qr` | 精确 | 3410 |
| GET | `/api/ykt/img` | 精确 | 3491 |
| GET | `/api/ykt/profile` | 精确 | 3515 |
| GET | `/api/ykt/lessons` | 精确 | 3524 |
| GET | `/api/ykt/pres` | 精确 | 3533 |
| GET | `/api/ykt/preslist` | 精确 | 3557 |
| GET | `/api/ykt/questions` | 精确 | 3566 |
| POST | `/api/ykt/applogin/start` | 精确 | 3593 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3612 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3628 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 3743 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 3758 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 3813 |
| POST | `/api/ykt/applogin/state` | 精确 | 3818 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3822 |
| POST | `/api/ykt/logout` | 精确 | 3830 |
| POST | `/api/ykt/refresh` | 精确 | 3846 |
| POST | `/api/ykt/checkin` | 精确 | 3851 |
| POST | `/api/ykt/checkin_all` | 精确 | 3921 |
| POST | `/api/ykt/accounts` | 精确 | 3993 |
| POST | `/api/ykt/accounts/rename` | 精确 | 4006 |
| POST | `/api/ykt/accounts/remove` | 精确 | 4018 |
| POST | `/api/ykt/fanout` | 精确 | 4029 |
| POST | `/api/ykt/scan_signin` | 精确 | 4148 |
| POST | `/api/ykt/mark` | 精确 | 4197 |
| POST | `/api/ykt/probe_now` | 精确 | 4228 |
| POST | `/api/ykt/answer` | 精确 | 4291 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2688 |
| GET | `/api/cx/captcha/img` | 精确 | 2706 |
| GET | `/api/cx/im/session` | 精确 | 2723 |
| GET | `/api/cx/im/status` | 精确 | 2727 |
| GET | `/api/cx/state` | 精确 | 2731 |
| GET | `/api/cx/qr` | 精确 | 2745 |
| GET | `/api/cx/qr/img` | 精确 | 2769 |
| GET | `/api/cx/qr/poll` | 精确 | 2791 |
| GET | `/api/cx/courses` | 精确 | 2816 |
| GET | `/api/cx/face` | 精确 | 2912 |
| GET | `/api/cx/place/search` | 精确 | 2936 |
| GET | `/api/cx/place/suggest` | 精确 | 2955 |
| GET | `/api/cx/scan` | 精确 | 2974 |
| POST | `/api/cx/login` | 精确 | 2986 |
| POST | `/api/cx/logout` | 精确 | 3005 |
| POST | `/api/cx/im/reconnect` | 精确 | 3017 |
| POST | `/api/cx/scan` | 精确 | 3022 |
| POST | `/api/cx/sign` | 精确 | 3037 |
| POST | `/api/cx/face` | 精确 | 3203 |
| POST | `/api/cx/sign_all` | 精确 | 3225 |
| POST | `/api/cx/im/events` | 精确 | 3247 |
| POST | `/api/cx/captcha/verify` | 精确 | 3264 |
| POST | `/api/cx/chat/scan` | 精确 | 3281 |
| POST | `/api/cx/qr_image` | 精确 | 3313 |
| POST | `/api/cx/qr_parse` | 精确 | 3352 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
