# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 与 `web/routes/*.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 140 条：GET 57 / POST 83；
顶层是 `do_GET` / `do_POST`，其余分组位于 `web/routes/*.py` 或 `server.py` 对应分发函数。

## 顶层（56 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/state` | 精确 | server.py:3544 |
| GET | `/api/ykt/*` | 前缀 | server.py:3551 |
| GET | `/api/cx/*` | 前缀 | server.py:3554 |
| GET | `/api/jw/*` | 前缀 | server.py:3557 |
| GET | `/api/card/*` | 前缀 | server.py:3560 |
| GET | `/api/settings` | 精确 | server.py:3563 |
| GET | `/api/settings/export` | 精确 | server.py:3573 |
| GET | `/api/cloud/notices` | 精确 | server.py:3578 |
| GET | `/api/update/check` | 精确 | server.py:3584 |
| GET | `/api/update/status` | 精确 | server.py:3589 |
| GET | `/api/diag/text` | 精确 | server.py:3592 |
| GET | `/api/diag/export` | 精确 | server.py:3606 |
| GET | `/api/autosign/state` | 精确 | server.py:3620 |
| GET | `/api/autosign/report` | 精确 | server.py:3624 |
| GET | `/api/live/campus` | 精确 | server.py:3627 |
| GET | `/api/live/state` | 精确 | server.py:3636 |
| GET | `/api/live/flv` | 精确 | server.py:3647 |
| GET | `/api/live/hls` | 精确 | server.py:3650 |
| GET | `/api/live/ppt/ws` | 精确 | server.py:3653 |
| GET | `/api/*` | 前缀 | server.py:3656 |
| POST | `/api/ykt/*` | 前缀 | server.py:3845 |
| POST | `/api/cx/*` | 前缀 | server.py:3848 |
| POST | `/api/jw/*` | 前缀 | server.py:3851 |
| POST | `/api/card/*` | 前缀 | server.py:3854 |
| POST | `/api/cloud/notices` | 精确 | server.py:3861 |
| POST | `/api/cloud/read` | 精确 | server.py:3865 |
| POST | `/api/cloud/telemetry` | 精确 | server.py:3879 |
| POST | `/api/settings` | 精确 | server.py:3886 |
| POST | `/api/settings/import` | 精确 | server.py:3903 |
| POST | `/api/app/lifecycle` | 精确 | server.py:3916 |
| POST | `/api/ai/cache` | 精确 | server.py:3926 |
| POST | `/api/ai/models` | 精确 | server.py:3950 |
| POST | `/api/ai/test` | 精确 | server.py:3959 |
| POST | `/api/ai/explain` | 精确 | server.py:3968 |
| POST | `/api/ai/explain_stream` | 精确 | server.py:3977 |
| POST | `/api/update/download` | 精确 | server.py:4009 |
| POST | `/api/update/cancel` | 精确 | server.py:4014 |
| POST | `/api/update/open` | 精确 | server.py:4018 |
| POST | `/api/autosign/backfill` | 精确 | server.py:4022 |
| POST | `/api/autosign/trigger` | 精确 | server.py:4055 |
| POST | `/api/autosign/test_webhook` | 精确 | server.py:4061 |
| POST | `/api/autosign/test_notify` | 精确 | server.py:4067 |
| POST | `/api/autosign/clear` | 精确 | server.py:4073 |
| POST | `/api/autosign/report/save` | 精确 | server.py:4078 |
| POST | `/api/live/ppt/stop` | 精确 | server.py:4131 |
| POST | `/api/live/stop` | 精确 | server.py:4139 |
| POST | `/api/live/qr_frame` | 精确 | server.py:4149 |
| POST | `/api/live/ppt/start` | 精确 | server.py:4198 |
| POST | `/api/client_log` | 精确 | server.py:4256 |
| POST | `/api/diagnose` | 精确 | server.py:4264 |
| POST | `/api/refresh` | 精确 | server.py:4275 |
| POST | `/api/relogin` | 精确 | server.py:4282 |
| POST | `/api/login` | 精确 | server.py:4287 |
| POST | `/api/streams` | 精确 | server.py:4322 |
| POST | `/api/play` | 精确 | server.py:4334 |
| POST | `/api/close_players` | 精确 | server.py:4411 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | routes/ykt.py:25 |
| GET | `/api/ykt/applogin/page` | 精确 | routes/ykt.py:33 |
| GET | `/api/ykt/applogin/state` | 精确 | routes/ykt.py:44 |
| GET | `/api/ykt/state` | 精确 | routes/ykt.py:48 |
| GET | `/api/ykt/qrframe` | 精确 | routes/ykt.py:56 |
| GET | `/api/ykt/live_qr` | 精确 | routes/ykt.py:61 |
| GET | `/api/ykt/img` | 精确 | routes/ykt.py:142 |
| GET | `/api/ykt/profile` | 精确 | routes/ykt.py:166 |
| GET | `/api/ykt/lessons` | 精确 | routes/ykt.py:175 |
| GET | `/api/ykt/pres` | 精确 | routes/ykt.py:184 |
| GET | `/api/ykt/preslist` | 精确 | routes/ykt.py:208 |
| GET | `/api/ykt/questions` | 精确 | routes/ykt.py:217 |
| POST | `/api/ykt/applogin/start` | 精确 | routes/ykt.py:250 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | routes/ykt.py:269 |
| POST | `/api/ykt/applogin/callback` | 精确 | routes/ykt.py:285 |
| POST | `/api/ykt/qrlogin/start` | 精确 | routes/ykt.py:400 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | routes/ykt.py:415 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | routes/ykt.py:470 |
| POST | `/api/ykt/applogin/state` | 精确 | routes/ykt.py:475 |
| POST | `/api/ykt/applogin/cancel` | 精确 | routes/ykt.py:479 |
| POST | `/api/ykt/logout` | 精确 | routes/ykt.py:487 |
| POST | `/api/ykt/refresh` | 精确 | routes/ykt.py:503 |
| POST | `/api/ykt/checkin` | 精确 | routes/ykt.py:508 |
| POST | `/api/ykt/checkin_all` | 精确 | routes/ykt.py:579 |
| POST | `/api/ykt/accounts` | 精确 | routes/ykt.py:653 |
| POST | `/api/ykt/accounts/rename` | 精确 | routes/ykt.py:666 |
| POST | `/api/ykt/accounts/remove` | 精确 | routes/ykt.py:678 |
| POST | `/api/ykt/fanout` | 精确 | routes/ykt.py:689 |
| POST | `/api/ykt/scan_signin` | 精确 | routes/ykt.py:828 |
| POST | `/api/ykt/mark` | 精确 | routes/ykt.py:886 |
| POST | `/api/ykt/probe_now` | 精确 | routes/ykt.py:918 |
| POST | `/api/ykt/answer` | 精确 | routes/ykt.py:983 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | routes/cx.py:27 |
| GET | `/api/cx/pick` | 精确 | routes/cx.py:35 |
| GET | `/api/cx/interaction/detail` | 精确 | routes/cx.py:44 |
| GET | `/api/cx/captcha/start` | 精确 | routes/cx.py:66 |
| GET | `/api/cx/captcha/img` | 精确 | routes/cx.py:85 |
| GET | `/api/cx/im/session` | 精确 | routes/cx.py:102 |
| GET | `/api/cx/im/status` | 精确 | routes/cx.py:106 |
| GET | `/api/cx/state` | 精确 | routes/cx.py:110 |
| GET | `/api/cx/accounts` | 精确 | routes/cx.py:124 |
| GET | `/api/cx/qr/new` | 精确 | routes/cx.py:128 |
| GET | `/api/cx/qr` | 精确 | routes/cx.py:163 |
| GET | `/api/cx/qr/img` | 精确 | routes/cx.py:194 |
| GET | `/api/cx/qr/poll` | 精确 | routes/cx.py:221 |
| GET | `/api/cx/courses` | 精确 | routes/cx.py:295 |
| GET | `/api/cx/face` | 精确 | routes/cx.py:391 |
| GET | `/api/cx/place/search` | 精确 | routes/cx.py:416 |
| GET | `/api/cx/place/suggest` | 精确 | routes/cx.py:435 |
| GET | `/api/cx/scan` | 精确 | routes/cx.py:454 |
| POST | `/api/cx/interaction/submit` | 精确 | routes/cx.py:467 |
| POST | `/api/cx/accounts` | 精确 | routes/cx.py:508 |
| POST | `/api/cx/accounts/refresh` | 精确 | routes/cx.py:587 |
| POST | `/api/cx/login` | 精确 | routes/cx.py:602 |
| POST | `/api/cx/logout` | 精确 | routes/cx.py:638 |
| POST | `/api/cx/im/reconnect` | 精确 | routes/cx.py:654 |
| POST | `/api/cx/scan` | 精确 | routes/cx.py:659 |
| POST | `/api/cx/sign` | 精确 | routes/cx.py:674 |
| POST | `/api/cx/face` | 精确 | routes/cx.py:859 |
| POST | `/api/cx/sign_all` | 精确 | routes/cx.py:882 |
| POST | `/api/cx/im/events` | 精确 | routes/cx.py:904 |
| POST | `/api/cx/captcha/verify` | 精确 | routes/cx.py:923 |
| POST | `/api/cx/chat/scan` | 精确 | routes/cx.py:940 |
| POST | `/api/cx/qr_image` | 精确 | routes/cx.py:972 |
| POST | `/api/cx/qr_parse` | 精确 | routes/cx.py:1011 |

## 教务（13 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/jw/state` | 精确 | routes/jw.py:30 |
| GET | `/api/jw/ahu_qr/poll` | 精确 | routes/jw.py:37 |
| GET | `/api/jw/news` | 精确 | routes/jw.py:40 |
| POST | `/api/jw/school` | 精确 | routes/jw.py:58 |
| POST | `/api/jw/ahu_qr/start` | 精确 | routes/jw.py:68 |
| POST | `/api/jw/ahu_qr/cancel` | 精确 | routes/jw.py:73 |
| POST | `/api/jw/login` | 精确 | routes/jw.py:76 |
| POST | `/api/jw/timetable` | 精确 | routes/jw.py:96 |
| POST | `/api/jw/exams` | 精确 | routes/jw.py:106 |
| POST | `/api/jw/profile` | 精确 | routes/jw.py:110 |
| POST | `/api/jw/program` | 精确 | routes/jw.py:114 |
| POST | `/api/jw/program/module` | 精确 | routes/jw.py:118 |
| POST | `/api/jw/webvpn` | 精确 | routes/jw.py:122 |

## 校园卡（6 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/card/state` | 精确 | routes/card.py:45 |
| GET | `/api/card/overview` | 精确 | routes/card.py:55 |
| GET | `/api/card/records` | 精确 | routes/card.py:61 |
| GET | `/api/card/paycode` | 精确 | routes/card.py:79 |
| POST | `/api/card/logout` | 精确 | routes/card.py:103 |
| POST | `/api/card/login` | 精确 | routes/card.py:112 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的路由模块（`web/routes/*.py`）或 `server.py` 分发函数里加一条 `if path == ...:` + `_json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
