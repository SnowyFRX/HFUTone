# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 121 条：GET 50 / POST 71；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（56 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5666 |
| GET | `/api/ykt/*` | 前缀 | 5673 |
| GET | `/api/cx/*` | 前缀 | 5676 |
| GET | `/api/jw/*` | 前缀 | 5679 |
| GET | `/api/card/*` | 前缀 | 5682 |
| GET | `/api/settings` | 精确 | 5685 |
| GET | `/api/settings/export` | 精确 | 5695 |
| GET | `/api/cloud/notices` | 精确 | 5700 |
| GET | `/api/update/check` | 精确 | 5706 |
| GET | `/api/update/status` | 精确 | 5711 |
| GET | `/api/diag/text` | 精确 | 5714 |
| GET | `/api/diag/export` | 精确 | 5728 |
| GET | `/api/autosign/state` | 精确 | 5742 |
| GET | `/api/autosign/report` | 精确 | 5746 |
| GET | `/api/live/campus` | 精确 | 5749 |
| GET | `/api/live/state` | 精确 | 5758 |
| GET | `/api/live/flv` | 精确 | 5769 |
| GET | `/api/live/hls` | 精确 | 5772 |
| GET | `/api/live/ppt/ws` | 精确 | 5775 |
| GET | `/api/*` | 前缀 | 5778 |
| POST | `/api/ykt/*` | 前缀 | 5967 |
| POST | `/api/cx/*` | 前缀 | 5970 |
| POST | `/api/jw/*` | 前缀 | 5973 |
| POST | `/api/card/*` | 前缀 | 5976 |
| POST | `/api/cloud/notices` | 精确 | 5983 |
| POST | `/api/cloud/read` | 精确 | 5987 |
| POST | `/api/cloud/telemetry` | 精确 | 6001 |
| POST | `/api/settings` | 精确 | 6008 |
| POST | `/api/settings/import` | 精确 | 6025 |
| POST | `/api/app/lifecycle` | 精确 | 6038 |
| POST | `/api/ai/cache` | 精确 | 6048 |
| POST | `/api/ai/models` | 精确 | 6072 |
| POST | `/api/ai/test` | 精确 | 6081 |
| POST | `/api/ai/explain` | 精确 | 6090 |
| POST | `/api/ai/explain_stream` | 精确 | 6099 |
| POST | `/api/update/download` | 精确 | 6131 |
| POST | `/api/update/cancel` | 精确 | 6136 |
| POST | `/api/update/open` | 精确 | 6140 |
| POST | `/api/autosign/backfill` | 精确 | 6144 |
| POST | `/api/autosign/trigger` | 精确 | 6177 |
| POST | `/api/autosign/test_webhook` | 精确 | 6183 |
| POST | `/api/autosign/test_notify` | 精确 | 6189 |
| POST | `/api/autosign/clear` | 精确 | 6195 |
| POST | `/api/autosign/report/save` | 精确 | 6200 |
| POST | `/api/live/ppt/stop` | 精确 | 6253 |
| POST | `/api/live/stop` | 精确 | 6261 |
| POST | `/api/live/qr_frame` | 精确 | 6271 |
| POST | `/api/live/ppt/start` | 精确 | 6320 |
| POST | `/api/client_log` | 精确 | 6378 |
| POST | `/api/diagnose` | 精确 | 6386 |
| POST | `/api/refresh` | 精确 | 6397 |
| POST | `/api/relogin` | 精确 | 6404 |
| POST | `/api/login` | 精确 | 6409 |
| POST | `/api/streams` | 精确 | 6444 |
| POST | `/api/play` | 精确 | 6456 |
| POST | `/api/close_players` | 精确 | 6533 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4655 |
| GET | `/api/ykt/applogin/page` | 精确 | 4663 |
| GET | `/api/ykt/applogin/state` | 精确 | 4674 |
| GET | `/api/ykt/state` | 精确 | 4678 |
| GET | `/api/ykt/qrframe` | 精确 | 4686 |
| GET | `/api/ykt/live_qr` | 精确 | 4691 |
| GET | `/api/ykt/img` | 精确 | 4772 |
| GET | `/api/ykt/profile` | 精确 | 4796 |
| GET | `/api/ykt/lessons` | 精确 | 4805 |
| GET | `/api/ykt/pres` | 精确 | 4814 |
| GET | `/api/ykt/preslist` | 精确 | 4838 |
| GET | `/api/ykt/questions` | 精确 | 4847 |
| POST | `/api/ykt/applogin/start` | 精确 | 4880 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4899 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4915 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 5030 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 5045 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 5100 |
| POST | `/api/ykt/applogin/state` | 精确 | 5105 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 5109 |
| POST | `/api/ykt/logout` | 精确 | 5117 |
| POST | `/api/ykt/refresh` | 精确 | 5133 |
| POST | `/api/ykt/checkin` | 精确 | 5138 |
| POST | `/api/ykt/checkin_all` | 精确 | 5209 |
| POST | `/api/ykt/accounts` | 精确 | 5283 |
| POST | `/api/ykt/accounts/rename` | 精确 | 5296 |
| POST | `/api/ykt/accounts/remove` | 精确 | 5308 |
| POST | `/api/ykt/fanout` | 精确 | 5319 |
| POST | `/api/ykt/scan_signin` | 精确 | 5457 |
| POST | `/api/ykt/mark` | 精确 | 5514 |
| POST | `/api/ykt/probe_now` | 精确 | 5545 |
| POST | `/api/ykt/answer` | 精确 | 5608 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3651 |
| GET | `/api/cx/pick` | 精确 | 3659 |
| GET | `/api/cx/interaction/detail` | 精确 | 3668 |
| GET | `/api/cx/captcha/start` | 精确 | 3690 |
| GET | `/api/cx/captcha/img` | 精确 | 3708 |
| GET | `/api/cx/im/session` | 精确 | 3725 |
| GET | `/api/cx/im/status` | 精确 | 3729 |
| GET | `/api/cx/state` | 精确 | 3733 |
| GET | `/api/cx/accounts` | 精确 | 3747 |
| GET | `/api/cx/qr/new` | 精确 | 3751 |
| GET | `/api/cx/qr` | 精确 | 3786 |
| GET | `/api/cx/qr/img` | 精确 | 3817 |
| GET | `/api/cx/qr/poll` | 精确 | 3844 |
| GET | `/api/cx/courses` | 精确 | 3918 |
| GET | `/api/cx/face` | 精确 | 4014 |
| GET | `/api/cx/place/search` | 精确 | 4039 |
| GET | `/api/cx/place/suggest` | 精确 | 4058 |
| GET | `/api/cx/scan` | 精确 | 4077 |
| POST | `/api/cx/interaction/submit` | 精确 | 4089 |
| POST | `/api/cx/accounts` | 精确 | 4130 |
| POST | `/api/cx/accounts/refresh` | 精确 | 4209 |
| POST | `/api/cx/login` | 精确 | 4224 |
| POST | `/api/cx/logout` | 精确 | 4260 |
| POST | `/api/cx/im/reconnect` | 精确 | 4276 |
| POST | `/api/cx/scan` | 精确 | 4281 |
| POST | `/api/cx/sign` | 精确 | 4296 |
| POST | `/api/cx/face` | 精确 | 4481 |
| POST | `/api/cx/sign_all` | 精确 | 4504 |
| POST | `/api/cx/im/events` | 精确 | 4526 |
| POST | `/api/cx/captcha/verify` | 精确 | 4545 |
| POST | `/api/cx/chat/scan` | 精确 | 4562 |
| POST | `/api/cx/qr_image` | 精确 | 4594 |
| POST | `/api/cx/qr_parse` | 精确 | 4633 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
