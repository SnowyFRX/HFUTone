# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 122 条：GET 51 / POST 71；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（57 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5844 |
| GET | `/api/ykt/*` | 前缀 | 5851 |
| GET | `/api/cx/*` | 前缀 | 5854 |
| GET | `/api/jw/*` | 前缀 | 5857 |
| GET | `/api/card/*` | 前缀 | 5860 |
| GET | `/api/settings` | 精确 | 5863 |
| GET | `/api/settings/export` | 精确 | 5873 |
| GET | `/api/cloud/notices` | 精确 | 5878 |
| GET | `/api/update/check` | 精确 | 5884 |
| GET | `/api/update/status` | 精确 | 5889 |
| GET | `/api/diag/text` | 精确 | 5892 |
| GET | `/api/logs` | 精确 | 5906 |
| GET | `/api/diag/export` | 精确 | 5920 |
| GET | `/api/autosign/state` | 精确 | 5934 |
| GET | `/api/autosign/report` | 精确 | 5938 |
| GET | `/api/live/campus` | 精确 | 5941 |
| GET | `/api/live/state` | 精确 | 5950 |
| GET | `/api/live/flv` | 精确 | 5961 |
| GET | `/api/live/hls` | 精确 | 5964 |
| GET | `/api/live/ppt/ws` | 精确 | 5967 |
| GET | `/api/*` | 前缀 | 5970 |
| POST | `/api/ykt/*` | 前缀 | 6164 |
| POST | `/api/cx/*` | 前缀 | 6167 |
| POST | `/api/jw/*` | 前缀 | 6170 |
| POST | `/api/card/*` | 前缀 | 6173 |
| POST | `/api/cloud/notices` | 精确 | 6180 |
| POST | `/api/cloud/read` | 精确 | 6184 |
| POST | `/api/cloud/telemetry` | 精确 | 6198 |
| POST | `/api/settings` | 精确 | 6205 |
| POST | `/api/settings/import` | 精确 | 6222 |
| POST | `/api/app/lifecycle` | 精确 | 6235 |
| POST | `/api/ai/cache` | 精确 | 6245 |
| POST | `/api/ai/models` | 精确 | 6269 |
| POST | `/api/ai/test` | 精确 | 6278 |
| POST | `/api/ai/explain` | 精确 | 6287 |
| POST | `/api/ai/explain_stream` | 精确 | 6296 |
| POST | `/api/update/download` | 精确 | 6328 |
| POST | `/api/update/cancel` | 精确 | 6333 |
| POST | `/api/update/open` | 精确 | 6337 |
| POST | `/api/autosign/backfill` | 精确 | 6341 |
| POST | `/api/autosign/trigger` | 精确 | 6374 |
| POST | `/api/autosign/test_webhook` | 精确 | 6380 |
| POST | `/api/autosign/test_notify` | 精确 | 6386 |
| POST | `/api/autosign/clear` | 精确 | 6392 |
| POST | `/api/autosign/report/save` | 精确 | 6397 |
| POST | `/api/live/ppt/stop` | 精确 | 6450 |
| POST | `/api/live/stop` | 精确 | 6458 |
| POST | `/api/live/qr_frame` | 精确 | 6468 |
| POST | `/api/live/ppt/start` | 精确 | 6517 |
| POST | `/api/client_log` | 精确 | 6575 |
| POST | `/api/diagnose` | 精确 | 6583 |
| POST | `/api/refresh` | 精确 | 6594 |
| POST | `/api/relogin` | 精确 | 6601 |
| POST | `/api/login` | 精确 | 6606 |
| POST | `/api/streams` | 精确 | 6641 |
| POST | `/api/play` | 精确 | 6653 |
| POST | `/api/close_players` | 精确 | 6730 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4831 |
| GET | `/api/ykt/applogin/page` | 精确 | 4839 |
| GET | `/api/ykt/applogin/state` | 精确 | 4850 |
| GET | `/api/ykt/state` | 精确 | 4854 |
| GET | `/api/ykt/qrframe` | 精确 | 4862 |
| GET | `/api/ykt/live_qr` | 精确 | 4867 |
| GET | `/api/ykt/img` | 精确 | 4948 |
| GET | `/api/ykt/profile` | 精确 | 4972 |
| GET | `/api/ykt/lessons` | 精确 | 4981 |
| GET | `/api/ykt/pres` | 精确 | 4990 |
| GET | `/api/ykt/preslist` | 精确 | 5014 |
| GET | `/api/ykt/questions` | 精确 | 5023 |
| POST | `/api/ykt/applogin/start` | 精确 | 5056 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 5075 |
| POST | `/api/ykt/applogin/callback` | 精确 | 5091 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 5206 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 5221 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 5276 |
| POST | `/api/ykt/applogin/state` | 精确 | 5281 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 5285 |
| POST | `/api/ykt/logout` | 精确 | 5293 |
| POST | `/api/ykt/refresh` | 精确 | 5309 |
| POST | `/api/ykt/checkin` | 精确 | 5314 |
| POST | `/api/ykt/checkin_all` | 精确 | 5386 |
| POST | `/api/ykt/accounts` | 精确 | 5461 |
| POST | `/api/ykt/accounts/rename` | 精确 | 5474 |
| POST | `/api/ykt/accounts/remove` | 精确 | 5486 |
| POST | `/api/ykt/fanout` | 精确 | 5497 |
| POST | `/api/ykt/scan_signin` | 精确 | 5634 |
| POST | `/api/ykt/mark` | 精确 | 5691 |
| POST | `/api/ykt/probe_now` | 精确 | 5722 |
| POST | `/api/ykt/answer` | 精确 | 5785 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3815 |
| GET | `/api/cx/pick` | 精确 | 3823 |
| GET | `/api/cx/interaction/detail` | 精确 | 3832 |
| GET | `/api/cx/captcha/start` | 精确 | 3854 |
| GET | `/api/cx/captcha/img` | 精确 | 3872 |
| GET | `/api/cx/im/session` | 精确 | 3889 |
| GET | `/api/cx/im/status` | 精确 | 3893 |
| GET | `/api/cx/state` | 精确 | 3897 |
| GET | `/api/cx/accounts` | 精确 | 3911 |
| GET | `/api/cx/qr/new` | 精确 | 3915 |
| GET | `/api/cx/qr` | 精确 | 3950 |
| GET | `/api/cx/qr/img` | 精确 | 3981 |
| GET | `/api/cx/qr/poll` | 精确 | 4008 |
| GET | `/api/cx/courses` | 精确 | 4082 |
| GET | `/api/cx/face` | 精确 | 4178 |
| GET | `/api/cx/place/search` | 精确 | 4203 |
| GET | `/api/cx/place/suggest` | 精确 | 4222 |
| GET | `/api/cx/scan` | 精确 | 4241 |
| POST | `/api/cx/interaction/submit` | 精确 | 4253 |
| POST | `/api/cx/accounts` | 精确 | 4294 |
| POST | `/api/cx/accounts/refresh` | 精确 | 4373 |
| POST | `/api/cx/login` | 精确 | 4388 |
| POST | `/api/cx/logout` | 精确 | 4431 |
| POST | `/api/cx/im/reconnect` | 精确 | 4452 |
| POST | `/api/cx/scan` | 精确 | 4457 |
| POST | `/api/cx/sign` | 精确 | 4472 |
| POST | `/api/cx/face` | 精确 | 4657 |
| POST | `/api/cx/sign_all` | 精确 | 4680 |
| POST | `/api/cx/im/events` | 精确 | 4702 |
| POST | `/api/cx/captcha/verify` | 精确 | 4721 |
| POST | `/api/cx/chat/scan` | 精确 | 4738 |
| POST | `/api/cx/qr_image` | 精确 | 4770 |
| POST | `/api/cx/qr_parse` | 精确 | 4809 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
