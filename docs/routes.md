# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 111 条：GET 44 / POST 67；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 4015 |
| GET | `/api/ykt/*` | 前缀 | 4022 |
| GET | `/api/cx/*` | 前缀 | 4025 |
| GET | `/api/jw/*` | 前缀 | 4028 |
| GET | `/api/settings` | 精确 | 4031 |
| GET | `/api/settings/export` | 精确 | 4036 |
| GET | `/api/cloud/notices` | 精确 | 4041 |
| GET | `/api/update/check` | 精确 | 4047 |
| GET | `/api/update/status` | 精确 | 4052 |
| GET | `/api/diag/text` | 精确 | 4055 |
| GET | `/api/diag/export` | 精确 | 4069 |
| GET | `/api/autosign/state` | 精确 | 4083 |
| GET | `/api/autosign/report` | 精确 | 4087 |
| GET | `/api/live/campus` | 精确 | 4090 |
| GET | `/api/live/state` | 精确 | 4099 |
| GET | `/api/live/flv` | 精确 | 4110 |
| GET | `/api/live/hls` | 精确 | 4113 |
| GET | `/api/live/ppt/ws` | 精确 | 4116 |
| GET | `/api/*` | 前缀 | 4119 |
| POST | `/api/ykt/*` | 前缀 | 4284 |
| POST | `/api/cx/*` | 前缀 | 4287 |
| POST | `/api/jw/*` | 前缀 | 4290 |
| POST | `/api/cloud/notices` | 精确 | 4297 |
| POST | `/api/cloud/read` | 精确 | 4301 |
| POST | `/api/cloud/telemetry` | 精确 | 4315 |
| POST | `/api/settings` | 精确 | 4350 |
| POST | `/api/settings/import` | 精确 | 4367 |
| POST | `/api/app/lifecycle` | 精确 | 4380 |
| POST | `/api/ai/cache` | 精确 | 4390 |
| POST | `/api/ai/models` | 精确 | 4414 |
| POST | `/api/ai/test` | 精确 | 4423 |
| POST | `/api/ai/explain` | 精确 | 4432 |
| POST | `/api/ai/explain_stream` | 精确 | 4441 |
| POST | `/api/update/download` | 精确 | 4473 |
| POST | `/api/update/cancel` | 精确 | 4478 |
| POST | `/api/update/open` | 精确 | 4482 |
| POST | `/api/autosign/backfill` | 精确 | 4486 |
| POST | `/api/autosign/trigger` | 精确 | 4519 |
| POST | `/api/autosign/test_webhook` | 精确 | 4525 |
| POST | `/api/autosign/test_notify` | 精确 | 4531 |
| POST | `/api/autosign/clear` | 精确 | 4537 |
| POST | `/api/autosign/report/save` | 精确 | 4542 |
| POST | `/api/live/ppt/stop` | 精确 | 4595 |
| POST | `/api/live/stop` | 精确 | 4603 |
| POST | `/api/live/qr_frame` | 精确 | 4613 |
| POST | `/api/live/ppt/start` | 精确 | 4631 |
| POST | `/api/client_log` | 精确 | 4689 |
| POST | `/api/diagnose` | 精确 | 4697 |
| POST | `/api/refresh` | 精确 | 4708 |
| POST | `/api/relogin` | 精确 | 4715 |
| POST | `/api/login` | 精确 | 4720 |
| POST | `/api/streams` | 精确 | 4752 |
| POST | `/api/play` | 精确 | 4761 |
| POST | `/api/close_players` | 精确 | 4835 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 3075 |
| GET | `/api/ykt/applogin/page` | 精确 | 3083 |
| GET | `/api/ykt/applogin/state` | 精确 | 3094 |
| GET | `/api/ykt/state` | 精确 | 3098 |
| GET | `/api/ykt/qrframe` | 精确 | 3106 |
| GET | `/api/ykt/live_qr` | 精确 | 3111 |
| GET | `/api/ykt/img` | 精确 | 3158 |
| GET | `/api/ykt/profile` | 精确 | 3182 |
| GET | `/api/ykt/lessons` | 精确 | 3191 |
| GET | `/api/ykt/pres` | 精确 | 3200 |
| GET | `/api/ykt/preslist` | 精确 | 3224 |
| GET | `/api/ykt/questions` | 精确 | 3233 |
| POST | `/api/ykt/applogin/start` | 精确 | 3260 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3279 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3295 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 3410 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 3425 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 3480 |
| POST | `/api/ykt/applogin/state` | 精确 | 3485 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3489 |
| POST | `/api/ykt/logout` | 精确 | 3497 |
| POST | `/api/ykt/refresh` | 精确 | 3513 |
| POST | `/api/ykt/checkin` | 精确 | 3518 |
| POST | `/api/ykt/checkin_all` | 精确 | 3588 |
| POST | `/api/ykt/accounts` | 精确 | 3660 |
| POST | `/api/ykt/accounts/rename` | 精确 | 3673 |
| POST | `/api/ykt/accounts/remove` | 精确 | 3685 |
| POST | `/api/ykt/fanout` | 精确 | 3696 |
| POST | `/api/ykt/scan_signin` | 精确 | 3815 |
| POST | `/api/ykt/mark` | 精确 | 3863 |
| POST | `/api/ykt/probe_now` | 精确 | 3894 |
| POST | `/api/ykt/answer` | 精确 | 3957 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2389 |
| GET | `/api/cx/captcha/img` | 精确 | 2407 |
| GET | `/api/cx/im/session` | 精确 | 2424 |
| GET | `/api/cx/im/status` | 精确 | 2428 |
| GET | `/api/cx/state` | 精确 | 2432 |
| GET | `/api/cx/qr` | 精确 | 2446 |
| GET | `/api/cx/qr/img` | 精确 | 2470 |
| GET | `/api/cx/qr/poll` | 精确 | 2492 |
| GET | `/api/cx/courses` | 精确 | 2517 |
| GET | `/api/cx/face` | 精确 | 2613 |
| GET | `/api/cx/place/search` | 精确 | 2637 |
| GET | `/api/cx/place/suggest` | 精确 | 2656 |
| GET | `/api/cx/scan` | 精确 | 2675 |
| POST | `/api/cx/login` | 精确 | 2687 |
| POST | `/api/cx/logout` | 精确 | 2706 |
| POST | `/api/cx/im/reconnect` | 精确 | 2718 |
| POST | `/api/cx/scan` | 精确 | 2723 |
| POST | `/api/cx/sign` | 精确 | 2738 |
| POST | `/api/cx/face` | 精确 | 2904 |
| POST | `/api/cx/sign_all` | 精确 | 2926 |
| POST | `/api/cx/im/events` | 精确 | 2948 |
| POST | `/api/cx/captcha/verify` | 精确 | 2965 |
| POST | `/api/cx/chat/scan` | 精确 | 2982 |
| POST | `/api/cx/qr_image` | 精确 | 3014 |
| POST | `/api/cx/qr_parse` | 精确 | 3053 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
