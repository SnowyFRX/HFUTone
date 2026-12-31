# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 与 `web/routes/*.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 141 条：GET 57 / POST 84；
顶层是 `do_GET` / `do_POST`，其余分组位于 `web/routes/*.py` 或 `server.py` 对应分发函数。

## 顶层（12 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/ykt/*` | 前缀 | server.py:417 |
| GET | `/api/cx/*` | 前缀 | server.py:420 |
| GET | `/api/jw/*` | 前缀 | server.py:423 |
| GET | `/api/card/*` | 前缀 | server.py:426 |
| GET | `/api/autosign/*` | 前缀 | server.py:429 |
| GET | `/api/*` | 前缀 | server.py:436 |
| POST | `/api/ykt/*` | 前缀 | server.py:498 |
| POST | `/api/cx/*` | 前缀 | server.py:501 |
| POST | `/api/jw/*` | 前缀 | server.py:504 |
| POST | `/api/card/*` | 前缀 | server.py:507 |
| POST | `/api/ai/*` | 前缀 | server.py:510 |
| POST | `/api/autosign/*` | 前缀 | server.py:513 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | routes/ykt.py:28 |
| GET | `/api/ykt/applogin/page` | 精确 | routes/ykt.py:36 |
| GET | `/api/ykt/applogin/state` | 精确 | routes/ykt.py:47 |
| GET | `/api/ykt/state` | 精确 | routes/ykt.py:51 |
| GET | `/api/ykt/qrframe` | 精确 | routes/ykt.py:59 |
| GET | `/api/ykt/live_qr` | 精确 | routes/ykt.py:64 |
| GET | `/api/ykt/img` | 精确 | routes/ykt.py:145 |
| GET | `/api/ykt/profile` | 精确 | routes/ykt.py:172 |
| GET | `/api/ykt/lessons` | 精确 | routes/ykt.py:181 |
| GET | `/api/ykt/pres` | 精确 | routes/ykt.py:190 |
| GET | `/api/ykt/preslist` | 精确 | routes/ykt.py:214 |
| GET | `/api/ykt/questions` | 精确 | routes/ykt.py:223 |
| POST | `/api/ykt/applogin/start` | 精确 | routes/ykt.py:256 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | routes/ykt.py:278 |
| POST | `/api/ykt/applogin/callback` | 精确 | routes/ykt.py:297 |
| POST | `/api/ykt/qrlogin/start` | 精确 | routes/ykt.py:418 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | routes/ykt.py:436 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | routes/ykt.py:495 |
| POST | `/api/ykt/applogin/state` | 精确 | routes/ykt.py:500 |
| POST | `/api/ykt/applogin/cancel` | 精确 | routes/ykt.py:504 |
| POST | `/api/ykt/logout` | 精确 | routes/ykt.py:512 |
| POST | `/api/ykt/refresh` | 精确 | routes/ykt.py:528 |
| POST | `/api/ykt/checkin` | 精确 | routes/ykt.py:533 |
| POST | `/api/ykt/checkin_all` | 精确 | routes/ykt.py:604 |
| POST | `/api/ykt/accounts` | 精确 | routes/ykt.py:678 |
| POST | `/api/ykt/accounts/rename` | 精确 | routes/ykt.py:691 |
| POST | `/api/ykt/accounts/remove` | 精确 | routes/ykt.py:703 |
| POST | `/api/ykt/fanout` | 精确 | routes/ykt.py:714 |
| POST | `/api/ykt/scan_signin` | 精确 | routes/ykt.py:853 |
| POST | `/api/ykt/mark` | 精确 | routes/ykt.py:911 |
| POST | `/api/ykt/probe_now` | 精确 | routes/ykt.py:943 |
| POST | `/api/ykt/answer` | 精确 | routes/ykt.py:1008 |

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
| POST | `/api/cx/im/reconnect` | 精确 | routes/cx.py:658 |
| POST | `/api/cx/scan` | 精确 | routes/cx.py:663 |
| POST | `/api/cx/sign` | 精确 | routes/cx.py:678 |
| POST | `/api/cx/face` | 精确 | routes/cx.py:863 |
| POST | `/api/cx/sign_all` | 精确 | routes/cx.py:886 |
| POST | `/api/cx/im/events` | 精确 | routes/cx.py:908 |
| POST | `/api/cx/captcha/verify` | 精确 | routes/cx.py:927 |
| POST | `/api/cx/chat/scan` | 精确 | routes/cx.py:944 |
| POST | `/api/cx/qr_image` | 精确 | routes/cx.py:976 |
| POST | `/api/cx/qr_parse` | 精确 | routes/cx.py:1016 |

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

## 直播（17 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/state` | 精确 | routes/live.py:170 |
| GET | `/api/live/campus` | 精确 | routes/live.py:178 |
| GET | `/api/live/state` | 精确 | routes/live.py:187 |
| GET | `/api/live/flv` | 精确 | routes/live.py:199 |
| GET | `/api/live/hls` | 精确 | routes/live.py:203 |
| GET | `/api/live/ppt/ws` | 精确 | routes/live.py:207 |
| POST | `/api/live/ppt/stop` | 精确 | routes/live.py:216 |
| POST | `/api/live/stop` | 精确 | routes/live.py:224 |
| POST | `/api/live/qr_frame` | 精确 | routes/live.py:234 |
| POST | `/api/live/ppt/start` | 精确 | routes/live.py:283 |
| POST | `/api/diagnose` | 精确 | routes/live.py:344 |
| POST | `/api/refresh` | 精确 | routes/live.py:355 |
| POST | `/api/relogin` | 精确 | routes/live.py:362 |
| POST | `/api/login` | 精确 | routes/live.py:367 |
| POST | `/api/streams` | 精确 | routes/live.py:402 |
| POST | `/api/play` | 精确 | routes/live.py:414 |
| POST | `/api/close_players` | 精确 | routes/live.py:491 |

## 自动签到（8 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/autosign/state` | 精确 | routes/autosign.py:16 |
| GET | `/api/autosign/report` | 精确 | routes/autosign.py:19 |
| POST | `/api/autosign/backfill` | 精确 | routes/autosign.py:31 |
| POST | `/api/autosign/trigger` | 精确 | routes/autosign.py:64 |
| POST | `/api/autosign/test_webhook` | 精确 | routes/autosign.py:70 |
| POST | `/api/autosign/test_notify` | 精确 | routes/autosign.py:76 |
| POST | `/api/autosign/clear` | 精确 | routes/autosign.py:82 |
| POST | `/api/autosign/report/save` | 精确 | routes/autosign.py:87 |

## AI（5 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| POST | `/api/ai/cache` | 精确 | routes/ai.py:123 |
| POST | `/api/ai/models` | 精确 | routes/ai.py:166 |
| POST | `/api/ai/test` | 精确 | routes/ai.py:174 |
| POST | `/api/ai/explain` | 精确 | routes/ai.py:182 |
| POST | `/api/ai/explain_stream` | 精确 | routes/ai.py:191 |

## 系统（15 条）

| 方法 | 路径 | 匹配 | 位置 |
|---|---|---|---|
| GET | `/api/settings` | 精确 | routes/system.py:108 |
| GET | `/api/settings/export` | 精确 | routes/system.py:119 |
| GET | `/api/update/check` | 精确 | routes/system.py:125 |
| GET | `/api/update/status` | 精确 | routes/system.py:131 |
| GET | `/api/diag/text` | 精确 | routes/system.py:135 |
| GET | `/api/diag/export` | 精确 | routes/system.py:149 |
| POST | `/api/settings` | 精确 | routes/system.py:169 |
| POST | `/api/settings/import` | 精确 | routes/system.py:186 |
| POST | `/api/app/lifecycle` | 精确 | routes/system.py:199 |
| POST | `/api/update/download` | 精确 | routes/system.py:213 |
| POST | `/api/update/cancel` | 精确 | routes/system.py:220 |
| POST | `/api/update/reset` | 精确 | routes/system.py:224 |
| POST | `/api/update/open` | 精确 | routes/system.py:229 |
| POST | `/api/client_log` | 精确 | routes/system.py:233 |
| POST | `/api/frontend/error` | 精确 | routes/system.py:241 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的路由模块（`web/routes/*.py`）或 `server.py` 分发函数里加一条 `if path == ...:` + `_json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
