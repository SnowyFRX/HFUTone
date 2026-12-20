# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 122 条：GET 51 / POST 71；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（57 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5868 |
| GET | `/api/ykt/*` | 前缀 | 5875 |
| GET | `/api/cx/*` | 前缀 | 5878 |
| GET | `/api/jw/*` | 前缀 | 5881 |
| GET | `/api/card/*` | 前缀 | 5884 |
| GET | `/api/settings` | 精确 | 5887 |
| GET | `/api/settings/export` | 精确 | 5897 |
| GET | `/api/cloud/notices` | 精确 | 5902 |
| GET | `/api/update/check` | 精确 | 5908 |
| GET | `/api/update/status` | 精确 | 5913 |
| GET | `/api/diag/text` | 精确 | 5916 |
| GET | `/api/logs` | 精确 | 5930 |
| GET | `/api/diag/export` | 精确 | 5944 |
| GET | `/api/autosign/state` | 精确 | 5958 |
| GET | `/api/autosign/report` | 精确 | 5962 |
| GET | `/api/live/campus` | 精确 | 5965 |
| GET | `/api/live/state` | 精确 | 5974 |
| GET | `/api/live/flv` | 精确 | 5985 |
| GET | `/api/live/hls` | 精确 | 5988 |
| GET | `/api/live/ppt/ws` | 精确 | 5991 |
| GET | `/api/*` | 前缀 | 5994 |
| POST | `/api/ykt/*` | 前缀 | 6188 |
| POST | `/api/cx/*` | 前缀 | 6191 |
| POST | `/api/jw/*` | 前缀 | 6194 |
| POST | `/api/card/*` | 前缀 | 6197 |
| POST | `/api/cloud/notices` | 精确 | 6204 |
| POST | `/api/cloud/read` | 精确 | 6208 |
| POST | `/api/cloud/telemetry` | 精确 | 6222 |
| POST | `/api/settings` | 精确 | 6229 |
| POST | `/api/settings/import` | 精确 | 6246 |
| POST | `/api/app/lifecycle` | 精确 | 6259 |
| POST | `/api/ai/cache` | 精确 | 6269 |
| POST | `/api/ai/models` | 精确 | 6293 |
| POST | `/api/ai/test` | 精确 | 6302 |
| POST | `/api/ai/explain` | 精确 | 6311 |
| POST | `/api/ai/explain_stream` | 精确 | 6320 |
| POST | `/api/update/download` | 精确 | 6352 |
| POST | `/api/update/cancel` | 精确 | 6357 |
| POST | `/api/update/open` | 精确 | 6361 |
| POST | `/api/autosign/backfill` | 精确 | 6365 |
| POST | `/api/autosign/trigger` | 精确 | 6398 |
| POST | `/api/autosign/test_webhook` | 精确 | 6404 |
| POST | `/api/autosign/test_notify` | 精确 | 6410 |
| POST | `/api/autosign/clear` | 精确 | 6416 |
| POST | `/api/autosign/report/save` | 精确 | 6421 |
| POST | `/api/live/ppt/stop` | 精确 | 6474 |
| POST | `/api/live/stop` | 精确 | 6482 |
| POST | `/api/live/qr_frame` | 精确 | 6492 |
| POST | `/api/live/ppt/start` | 精确 | 6541 |
| POST | `/api/client_log` | 精确 | 6599 |
| POST | `/api/diagnose` | 精确 | 6607 |
| POST | `/api/refresh` | 精确 | 6618 |
| POST | `/api/relogin` | 精确 | 6625 |
| POST | `/api/login` | 精确 | 6630 |
| POST | `/api/streams` | 精确 | 6665 |
| POST | `/api/play` | 精确 | 6677 |
| POST | `/api/close_players` | 精确 | 6754 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4855 |
| GET | `/api/ykt/applogin/page` | 精确 | 4863 |
| GET | `/api/ykt/applogin/state` | 精确 | 4874 |
| GET | `/api/ykt/state` | 精确 | 4878 |
| GET | `/api/ykt/qrframe` | 精确 | 4886 |
| GET | `/api/ykt/live_qr` | 精确 | 4891 |
| GET | `/api/ykt/img` | 精确 | 4972 |
| GET | `/api/ykt/profile` | 精确 | 4996 |
| GET | `/api/ykt/lessons` | 精确 | 5005 |
| GET | `/api/ykt/pres` | 精确 | 5014 |
| GET | `/api/ykt/preslist` | 精确 | 5038 |
| GET | `/api/ykt/questions` | 精确 | 5047 |
| POST | `/api/ykt/applogin/start` | 精确 | 5080 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 5099 |
| POST | `/api/ykt/applogin/callback` | 精确 | 5115 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 5230 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 5245 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 5300 |
| POST | `/api/ykt/applogin/state` | 精确 | 5305 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 5309 |
| POST | `/api/ykt/logout` | 精确 | 5317 |
| POST | `/api/ykt/refresh` | 精确 | 5333 |
| POST | `/api/ykt/checkin` | 精确 | 5338 |
| POST | `/api/ykt/checkin_all` | 精确 | 5410 |
| POST | `/api/ykt/accounts` | 精确 | 5485 |
| POST | `/api/ykt/accounts/rename` | 精确 | 5498 |
| POST | `/api/ykt/accounts/remove` | 精确 | 5510 |
| POST | `/api/ykt/fanout` | 精确 | 5521 |
| POST | `/api/ykt/scan_signin` | 精确 | 5658 |
| POST | `/api/ykt/mark` | 精确 | 5715 |
| POST | `/api/ykt/probe_now` | 精确 | 5746 |
| POST | `/api/ykt/answer` | 精确 | 5809 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3839 |
| GET | `/api/cx/pick` | 精确 | 3847 |
| GET | `/api/cx/interaction/detail` | 精确 | 3856 |
| GET | `/api/cx/captcha/start` | 精确 | 3878 |
| GET | `/api/cx/captcha/img` | 精确 | 3896 |
| GET | `/api/cx/im/session` | 精确 | 3913 |
| GET | `/api/cx/im/status` | 精确 | 3917 |
| GET | `/api/cx/state` | 精确 | 3921 |
| GET | `/api/cx/accounts` | 精确 | 3935 |
| GET | `/api/cx/qr/new` | 精确 | 3939 |
| GET | `/api/cx/qr` | 精确 | 3974 |
| GET | `/api/cx/qr/img` | 精确 | 4005 |
| GET | `/api/cx/qr/poll` | 精确 | 4032 |
| GET | `/api/cx/courses` | 精确 | 4106 |
| GET | `/api/cx/face` | 精确 | 4202 |
| GET | `/api/cx/place/search` | 精确 | 4227 |
| GET | `/api/cx/place/suggest` | 精确 | 4246 |
| GET | `/api/cx/scan` | 精确 | 4265 |
| POST | `/api/cx/interaction/submit` | 精确 | 4277 |
| POST | `/api/cx/accounts` | 精确 | 4318 |
| POST | `/api/cx/accounts/refresh` | 精确 | 4397 |
| POST | `/api/cx/login` | 精确 | 4412 |
| POST | `/api/cx/logout` | 精确 | 4455 |
| POST | `/api/cx/im/reconnect` | 精确 | 4476 |
| POST | `/api/cx/scan` | 精确 | 4481 |
| POST | `/api/cx/sign` | 精确 | 4496 |
| POST | `/api/cx/face` | 精确 | 4681 |
| POST | `/api/cx/sign_all` | 精确 | 4704 |
| POST | `/api/cx/im/events` | 精确 | 4726 |
| POST | `/api/cx/captcha/verify` | 精确 | 4745 |
| POST | `/api/cx/chat/scan` | 精确 | 4762 |
| POST | `/api/cx/qr_image` | 精确 | 4794 |
| POST | `/api/cx/qr_parse` | 精确 | 4833 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
