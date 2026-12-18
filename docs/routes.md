# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 122 条：GET 51 / POST 71；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（57 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5546 |
| GET | `/api/ykt/*` | 前缀 | 5553 |
| GET | `/api/cx/*` | 前缀 | 5556 |
| GET | `/api/jw/*` | 前缀 | 5559 |
| GET | `/api/card/*` | 前缀 | 5562 |
| GET | `/api/settings` | 精确 | 5565 |
| GET | `/api/settings/export` | 精确 | 5570 |
| GET | `/api/cloud/notices` | 精确 | 5575 |
| GET | `/api/update/check` | 精确 | 5581 |
| GET | `/api/update/status` | 精确 | 5586 |
| GET | `/api/diag/text` | 精确 | 5589 |
| GET | `/api/logs` | 精确 | 5603 |
| GET | `/api/diag/export` | 精确 | 5617 |
| GET | `/api/autosign/state` | 精确 | 5631 |
| GET | `/api/autosign/report` | 精确 | 5635 |
| GET | `/api/live/campus` | 精确 | 5638 |
| GET | `/api/live/state` | 精确 | 5647 |
| GET | `/api/live/flv` | 精确 | 5658 |
| GET | `/api/live/hls` | 精确 | 5661 |
| GET | `/api/live/ppt/ws` | 精确 | 5664 |
| GET | `/api/*` | 前缀 | 5667 |
| POST | `/api/ykt/*` | 前缀 | 5857 |
| POST | `/api/cx/*` | 前缀 | 5860 |
| POST | `/api/jw/*` | 前缀 | 5863 |
| POST | `/api/card/*` | 前缀 | 5866 |
| POST | `/api/cloud/notices` | 精确 | 5873 |
| POST | `/api/cloud/read` | 精确 | 5877 |
| POST | `/api/cloud/telemetry` | 精确 | 5891 |
| POST | `/api/settings` | 精确 | 5898 |
| POST | `/api/settings/import` | 精确 | 5915 |
| POST | `/api/app/lifecycle` | 精确 | 5928 |
| POST | `/api/ai/cache` | 精确 | 5938 |
| POST | `/api/ai/models` | 精确 | 5962 |
| POST | `/api/ai/test` | 精确 | 5971 |
| POST | `/api/ai/explain` | 精确 | 5980 |
| POST | `/api/ai/explain_stream` | 精确 | 5989 |
| POST | `/api/update/download` | 精确 | 6021 |
| POST | `/api/update/cancel` | 精确 | 6026 |
| POST | `/api/update/open` | 精确 | 6030 |
| POST | `/api/autosign/backfill` | 精确 | 6034 |
| POST | `/api/autosign/trigger` | 精确 | 6067 |
| POST | `/api/autosign/test_webhook` | 精确 | 6073 |
| POST | `/api/autosign/test_notify` | 精确 | 6079 |
| POST | `/api/autosign/clear` | 精确 | 6085 |
| POST | `/api/autosign/report/save` | 精确 | 6090 |
| POST | `/api/live/ppt/stop` | 精确 | 6143 |
| POST | `/api/live/stop` | 精确 | 6151 |
| POST | `/api/live/qr_frame` | 精确 | 6161 |
| POST | `/api/live/ppt/start` | 精确 | 6210 |
| POST | `/api/client_log` | 精确 | 6268 |
| POST | `/api/diagnose` | 精确 | 6276 |
| POST | `/api/refresh` | 精确 | 6287 |
| POST | `/api/relogin` | 精确 | 6294 |
| POST | `/api/login` | 精确 | 6299 |
| POST | `/api/streams` | 精确 | 6331 |
| POST | `/api/play` | 精确 | 6340 |
| POST | `/api/close_players` | 精确 | 6414 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4534 |
| GET | `/api/ykt/applogin/page` | 精确 | 4542 |
| GET | `/api/ykt/applogin/state` | 精确 | 4553 |
| GET | `/api/ykt/state` | 精确 | 4557 |
| GET | `/api/ykt/qrframe` | 精确 | 4565 |
| GET | `/api/ykt/live_qr` | 精确 | 4570 |
| GET | `/api/ykt/img` | 精确 | 4651 |
| GET | `/api/ykt/profile` | 精确 | 4675 |
| GET | `/api/ykt/lessons` | 精确 | 4684 |
| GET | `/api/ykt/pres` | 精确 | 4693 |
| GET | `/api/ykt/preslist` | 精确 | 4717 |
| GET | `/api/ykt/questions` | 精确 | 4726 |
| POST | `/api/ykt/applogin/start` | 精确 | 4759 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4778 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4794 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 4909 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 4924 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 4979 |
| POST | `/api/ykt/applogin/state` | 精确 | 4984 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 4988 |
| POST | `/api/ykt/logout` | 精确 | 4996 |
| POST | `/api/ykt/refresh` | 精确 | 5012 |
| POST | `/api/ykt/checkin` | 精确 | 5017 |
| POST | `/api/ykt/checkin_all` | 精确 | 5088 |
| POST | `/api/ykt/accounts` | 精确 | 5162 |
| POST | `/api/ykt/accounts/rename` | 精确 | 5175 |
| POST | `/api/ykt/accounts/remove` | 精确 | 5187 |
| POST | `/api/ykt/fanout` | 精确 | 5198 |
| POST | `/api/ykt/scan_signin` | 精确 | 5336 |
| POST | `/api/ykt/mark` | 精确 | 5393 |
| POST | `/api/ykt/probe_now` | 精确 | 5424 |
| POST | `/api/ykt/answer` | 精确 | 5487 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3518 |
| GET | `/api/cx/pick` | 精确 | 3526 |
| GET | `/api/cx/interaction/detail` | 精确 | 3535 |
| GET | `/api/cx/captcha/start` | 精确 | 3557 |
| GET | `/api/cx/captcha/img` | 精确 | 3575 |
| GET | `/api/cx/im/session` | 精确 | 3592 |
| GET | `/api/cx/im/status` | 精确 | 3596 |
| GET | `/api/cx/state` | 精确 | 3600 |
| GET | `/api/cx/accounts` | 精确 | 3614 |
| GET | `/api/cx/qr/new` | 精确 | 3618 |
| GET | `/api/cx/qr` | 精确 | 3653 |
| GET | `/api/cx/qr/img` | 精确 | 3684 |
| GET | `/api/cx/qr/poll` | 精确 | 3711 |
| GET | `/api/cx/courses` | 精确 | 3785 |
| GET | `/api/cx/face` | 精确 | 3881 |
| GET | `/api/cx/place/search` | 精确 | 3906 |
| GET | `/api/cx/place/suggest` | 精确 | 3925 |
| GET | `/api/cx/scan` | 精确 | 3944 |
| POST | `/api/cx/interaction/submit` | 精确 | 3956 |
| POST | `/api/cx/accounts` | 精确 | 3997 |
| POST | `/api/cx/accounts/refresh` | 精确 | 4076 |
| POST | `/api/cx/login` | 精确 | 4091 |
| POST | `/api/cx/logout` | 精确 | 4134 |
| POST | `/api/cx/im/reconnect` | 精确 | 4155 |
| POST | `/api/cx/scan` | 精确 | 4160 |
| POST | `/api/cx/sign` | 精确 | 4175 |
| POST | `/api/cx/face` | 精确 | 4360 |
| POST | `/api/cx/sign_all` | 精确 | 4383 |
| POST | `/api/cx/im/events` | 精确 | 4405 |
| POST | `/api/cx/captcha/verify` | 精确 | 4424 |
| POST | `/api/cx/chat/scan` | 精确 | 4441 |
| POST | `/api/cx/qr_image` | 精确 | 4473 |
| POST | `/api/cx/qr_parse` | 精确 | 4512 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
