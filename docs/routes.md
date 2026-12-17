# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 119 条：GET 49 / POST 70；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5214 |
| GET | `/api/ykt/*` | 前缀 | 5221 |
| GET | `/api/cx/*` | 前缀 | 5224 |
| GET | `/api/jw/*` | 前缀 | 5227 |
| GET | `/api/settings` | 精确 | 5230 |
| GET | `/api/settings/export` | 精确 | 5235 |
| GET | `/api/cloud/notices` | 精确 | 5240 |
| GET | `/api/update/check` | 精确 | 5246 |
| GET | `/api/update/status` | 精确 | 5251 |
| GET | `/api/diag/text` | 精确 | 5254 |
| GET | `/api/diag/export` | 精确 | 5268 |
| GET | `/api/autosign/state` | 精确 | 5282 |
| GET | `/api/autosign/report` | 精确 | 5286 |
| GET | `/api/live/campus` | 精确 | 5289 |
| GET | `/api/live/state` | 精确 | 5298 |
| GET | `/api/live/flv` | 精确 | 5309 |
| GET | `/api/live/hls` | 精确 | 5312 |
| GET | `/api/live/ppt/ws` | 精确 | 5315 |
| GET | `/api/*` | 前缀 | 5318 |
| POST | `/api/ykt/*` | 前缀 | 5503 |
| POST | `/api/cx/*` | 前缀 | 5506 |
| POST | `/api/jw/*` | 前缀 | 5509 |
| POST | `/api/cloud/notices` | 精确 | 5516 |
| POST | `/api/cloud/read` | 精确 | 5520 |
| POST | `/api/cloud/telemetry` | 精确 | 5534 |
| POST | `/api/settings` | 精确 | 5541 |
| POST | `/api/settings/import` | 精确 | 5558 |
| POST | `/api/app/lifecycle` | 精确 | 5571 |
| POST | `/api/ai/cache` | 精确 | 5581 |
| POST | `/api/ai/models` | 精确 | 5605 |
| POST | `/api/ai/test` | 精确 | 5614 |
| POST | `/api/ai/explain` | 精确 | 5623 |
| POST | `/api/ai/explain_stream` | 精确 | 5632 |
| POST | `/api/update/download` | 精确 | 5664 |
| POST | `/api/update/cancel` | 精确 | 5669 |
| POST | `/api/update/open` | 精确 | 5673 |
| POST | `/api/autosign/backfill` | 精确 | 5677 |
| POST | `/api/autosign/trigger` | 精确 | 5710 |
| POST | `/api/autosign/test_webhook` | 精确 | 5716 |
| POST | `/api/autosign/test_notify` | 精确 | 5722 |
| POST | `/api/autosign/clear` | 精确 | 5728 |
| POST | `/api/autosign/report/save` | 精确 | 5733 |
| POST | `/api/live/ppt/stop` | 精确 | 5786 |
| POST | `/api/live/stop` | 精确 | 5794 |
| POST | `/api/live/qr_frame` | 精确 | 5804 |
| POST | `/api/live/ppt/start` | 精确 | 5853 |
| POST | `/api/client_log` | 精确 | 5911 |
| POST | `/api/diagnose` | 精确 | 5919 |
| POST | `/api/refresh` | 精确 | 5930 |
| POST | `/api/relogin` | 精确 | 5937 |
| POST | `/api/login` | 精确 | 5942 |
| POST | `/api/streams` | 精确 | 5974 |
| POST | `/api/play` | 精确 | 5983 |
| POST | `/api/close_players` | 精确 | 6057 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4203 |
| GET | `/api/ykt/applogin/page` | 精确 | 4211 |
| GET | `/api/ykt/applogin/state` | 精确 | 4222 |
| GET | `/api/ykt/state` | 精确 | 4226 |
| GET | `/api/ykt/qrframe` | 精确 | 4234 |
| GET | `/api/ykt/live_qr` | 精确 | 4239 |
| GET | `/api/ykt/img` | 精确 | 4320 |
| GET | `/api/ykt/profile` | 精确 | 4344 |
| GET | `/api/ykt/lessons` | 精确 | 4353 |
| GET | `/api/ykt/pres` | 精确 | 4362 |
| GET | `/api/ykt/preslist` | 精确 | 4386 |
| GET | `/api/ykt/questions` | 精确 | 4395 |
| POST | `/api/ykt/applogin/start` | 精确 | 4428 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4447 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4463 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 4578 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 4593 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 4648 |
| POST | `/api/ykt/applogin/state` | 精确 | 4653 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 4657 |
| POST | `/api/ykt/logout` | 精确 | 4665 |
| POST | `/api/ykt/refresh` | 精确 | 4681 |
| POST | `/api/ykt/checkin` | 精确 | 4686 |
| POST | `/api/ykt/checkin_all` | 精确 | 4757 |
| POST | `/api/ykt/accounts` | 精确 | 4831 |
| POST | `/api/ykt/accounts/rename` | 精确 | 4844 |
| POST | `/api/ykt/accounts/remove` | 精确 | 4856 |
| POST | `/api/ykt/fanout` | 精确 | 4867 |
| POST | `/api/ykt/scan_signin` | 精确 | 5005 |
| POST | `/api/ykt/mark` | 精确 | 5062 |
| POST | `/api/ykt/probe_now` | 精确 | 5093 |
| POST | `/api/ykt/answer` | 精确 | 5156 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3199 |
| GET | `/api/cx/pick` | 精确 | 3207 |
| GET | `/api/cx/interaction/detail` | 精确 | 3216 |
| GET | `/api/cx/captcha/start` | 精确 | 3238 |
| GET | `/api/cx/captcha/img` | 精确 | 3256 |
| GET | `/api/cx/im/session` | 精确 | 3273 |
| GET | `/api/cx/im/status` | 精确 | 3277 |
| GET | `/api/cx/state` | 精确 | 3281 |
| GET | `/api/cx/accounts` | 精确 | 3295 |
| GET | `/api/cx/qr/new` | 精确 | 3299 |
| GET | `/api/cx/qr` | 精确 | 3334 |
| GET | `/api/cx/qr/img` | 精确 | 3365 |
| GET | `/api/cx/qr/poll` | 精确 | 3392 |
| GET | `/api/cx/courses` | 精确 | 3466 |
| GET | `/api/cx/face` | 精确 | 3562 |
| GET | `/api/cx/place/search` | 精确 | 3587 |
| GET | `/api/cx/place/suggest` | 精确 | 3606 |
| GET | `/api/cx/scan` | 精确 | 3625 |
| POST | `/api/cx/interaction/submit` | 精确 | 3637 |
| POST | `/api/cx/accounts` | 精确 | 3678 |
| POST | `/api/cx/accounts/refresh` | 精确 | 3757 |
| POST | `/api/cx/login` | 精确 | 3772 |
| POST | `/api/cx/logout` | 精确 | 3808 |
| POST | `/api/cx/im/reconnect` | 精确 | 3824 |
| POST | `/api/cx/scan` | 精确 | 3829 |
| POST | `/api/cx/sign` | 精确 | 3844 |
| POST | `/api/cx/face` | 精确 | 4029 |
| POST | `/api/cx/sign_all` | 精确 | 4052 |
| POST | `/api/cx/im/events` | 精确 | 4074 |
| POST | `/api/cx/captcha/verify` | 精确 | 4093 |
| POST | `/api/cx/chat/scan` | 精确 | 4110 |
| POST | `/api/cx/qr_image` | 精确 | 4142 |
| POST | `/api/cx/qr_parse` | 精确 | 4181 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
