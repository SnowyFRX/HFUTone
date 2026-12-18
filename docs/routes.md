# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 119 条：GET 49 / POST 70；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5252 |
| GET | `/api/ykt/*` | 前缀 | 5259 |
| GET | `/api/cx/*` | 前缀 | 5262 |
| GET | `/api/jw/*` | 前缀 | 5265 |
| GET | `/api/settings` | 精确 | 5268 |
| GET | `/api/settings/export` | 精确 | 5273 |
| GET | `/api/cloud/notices` | 精确 | 5278 |
| GET | `/api/update/check` | 精确 | 5284 |
| GET | `/api/update/status` | 精确 | 5289 |
| GET | `/api/diag/text` | 精确 | 5292 |
| GET | `/api/diag/export` | 精确 | 5306 |
| GET | `/api/autosign/state` | 精确 | 5320 |
| GET | `/api/autosign/report` | 精确 | 5324 |
| GET | `/api/live/campus` | 精确 | 5327 |
| GET | `/api/live/state` | 精确 | 5336 |
| GET | `/api/live/flv` | 精确 | 5347 |
| GET | `/api/live/hls` | 精确 | 5350 |
| GET | `/api/live/ppt/ws` | 精确 | 5353 |
| GET | `/api/*` | 前缀 | 5356 |
| POST | `/api/ykt/*` | 前缀 | 5541 |
| POST | `/api/cx/*` | 前缀 | 5544 |
| POST | `/api/jw/*` | 前缀 | 5547 |
| POST | `/api/cloud/notices` | 精确 | 5554 |
| POST | `/api/cloud/read` | 精确 | 5558 |
| POST | `/api/cloud/telemetry` | 精确 | 5572 |
| POST | `/api/settings` | 精确 | 5579 |
| POST | `/api/settings/import` | 精确 | 5596 |
| POST | `/api/app/lifecycle` | 精确 | 5609 |
| POST | `/api/ai/cache` | 精确 | 5619 |
| POST | `/api/ai/models` | 精确 | 5643 |
| POST | `/api/ai/test` | 精确 | 5652 |
| POST | `/api/ai/explain` | 精确 | 5661 |
| POST | `/api/ai/explain_stream` | 精确 | 5670 |
| POST | `/api/update/download` | 精确 | 5702 |
| POST | `/api/update/cancel` | 精确 | 5707 |
| POST | `/api/update/open` | 精确 | 5711 |
| POST | `/api/autosign/backfill` | 精确 | 5715 |
| POST | `/api/autosign/trigger` | 精确 | 5748 |
| POST | `/api/autosign/test_webhook` | 精确 | 5754 |
| POST | `/api/autosign/test_notify` | 精确 | 5760 |
| POST | `/api/autosign/clear` | 精确 | 5766 |
| POST | `/api/autosign/report/save` | 精确 | 5771 |
| POST | `/api/live/ppt/stop` | 精确 | 5824 |
| POST | `/api/live/stop` | 精确 | 5832 |
| POST | `/api/live/qr_frame` | 精确 | 5842 |
| POST | `/api/live/ppt/start` | 精确 | 5891 |
| POST | `/api/client_log` | 精确 | 5949 |
| POST | `/api/diagnose` | 精确 | 5957 |
| POST | `/api/refresh` | 精确 | 5968 |
| POST | `/api/relogin` | 精确 | 5975 |
| POST | `/api/login` | 精确 | 5980 |
| POST | `/api/streams` | 精确 | 6012 |
| POST | `/api/play` | 精确 | 6021 |
| POST | `/api/close_players` | 精确 | 6095 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4241 |
| GET | `/api/ykt/applogin/page` | 精确 | 4249 |
| GET | `/api/ykt/applogin/state` | 精确 | 4260 |
| GET | `/api/ykt/state` | 精确 | 4264 |
| GET | `/api/ykt/qrframe` | 精确 | 4272 |
| GET | `/api/ykt/live_qr` | 精确 | 4277 |
| GET | `/api/ykt/img` | 精确 | 4358 |
| GET | `/api/ykt/profile` | 精确 | 4382 |
| GET | `/api/ykt/lessons` | 精确 | 4391 |
| GET | `/api/ykt/pres` | 精确 | 4400 |
| GET | `/api/ykt/preslist` | 精确 | 4424 |
| GET | `/api/ykt/questions` | 精确 | 4433 |
| POST | `/api/ykt/applogin/start` | 精确 | 4466 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4485 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4501 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 4616 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 4631 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 4686 |
| POST | `/api/ykt/applogin/state` | 精确 | 4691 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 4695 |
| POST | `/api/ykt/logout` | 精确 | 4703 |
| POST | `/api/ykt/refresh` | 精确 | 4719 |
| POST | `/api/ykt/checkin` | 精确 | 4724 |
| POST | `/api/ykt/checkin_all` | 精确 | 4795 |
| POST | `/api/ykt/accounts` | 精确 | 4869 |
| POST | `/api/ykt/accounts/rename` | 精确 | 4882 |
| POST | `/api/ykt/accounts/remove` | 精确 | 4894 |
| POST | `/api/ykt/fanout` | 精确 | 4905 |
| POST | `/api/ykt/scan_signin` | 精确 | 5043 |
| POST | `/api/ykt/mark` | 精确 | 5100 |
| POST | `/api/ykt/probe_now` | 精确 | 5131 |
| POST | `/api/ykt/answer` | 精确 | 5194 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3237 |
| GET | `/api/cx/pick` | 精确 | 3245 |
| GET | `/api/cx/interaction/detail` | 精确 | 3254 |
| GET | `/api/cx/captcha/start` | 精确 | 3276 |
| GET | `/api/cx/captcha/img` | 精确 | 3294 |
| GET | `/api/cx/im/session` | 精确 | 3311 |
| GET | `/api/cx/im/status` | 精确 | 3315 |
| GET | `/api/cx/state` | 精确 | 3319 |
| GET | `/api/cx/accounts` | 精确 | 3333 |
| GET | `/api/cx/qr/new` | 精确 | 3337 |
| GET | `/api/cx/qr` | 精确 | 3372 |
| GET | `/api/cx/qr/img` | 精确 | 3403 |
| GET | `/api/cx/qr/poll` | 精确 | 3430 |
| GET | `/api/cx/courses` | 精确 | 3504 |
| GET | `/api/cx/face` | 精确 | 3600 |
| GET | `/api/cx/place/search` | 精确 | 3625 |
| GET | `/api/cx/place/suggest` | 精确 | 3644 |
| GET | `/api/cx/scan` | 精确 | 3663 |
| POST | `/api/cx/interaction/submit` | 精确 | 3675 |
| POST | `/api/cx/accounts` | 精确 | 3716 |
| POST | `/api/cx/accounts/refresh` | 精确 | 3795 |
| POST | `/api/cx/login` | 精确 | 3810 |
| POST | `/api/cx/logout` | 精确 | 3846 |
| POST | `/api/cx/im/reconnect` | 精确 | 3862 |
| POST | `/api/cx/scan` | 精确 | 3867 |
| POST | `/api/cx/sign` | 精确 | 3882 |
| POST | `/api/cx/face` | 精确 | 4067 |
| POST | `/api/cx/sign_all` | 精确 | 4090 |
| POST | `/api/cx/im/events` | 精确 | 4112 |
| POST | `/api/cx/captcha/verify` | 精确 | 4131 |
| POST | `/api/cx/chat/scan` | 精确 | 4148 |
| POST | `/api/cx/qr_image` | 精确 | 4180 |
| POST | `/api/cx/qr_parse` | 精确 | 4219 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
