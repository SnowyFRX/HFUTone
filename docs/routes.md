# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 121 条：GET 50 / POST 71；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（56 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5717 |
| GET | `/api/ykt/*` | 前缀 | 5724 |
| GET | `/api/cx/*` | 前缀 | 5727 |
| GET | `/api/jw/*` | 前缀 | 5730 |
| GET | `/api/card/*` | 前缀 | 5733 |
| GET | `/api/settings` | 精确 | 5736 |
| GET | `/api/settings/export` | 精确 | 5746 |
| GET | `/api/cloud/notices` | 精确 | 5751 |
| GET | `/api/update/check` | 精确 | 5757 |
| GET | `/api/update/status` | 精确 | 5762 |
| GET | `/api/diag/text` | 精确 | 5765 |
| GET | `/api/diag/export` | 精确 | 5779 |
| GET | `/api/autosign/state` | 精确 | 5793 |
| GET | `/api/autosign/report` | 精确 | 5797 |
| GET | `/api/live/campus` | 精确 | 5800 |
| GET | `/api/live/state` | 精确 | 5809 |
| GET | `/api/live/flv` | 精确 | 5820 |
| GET | `/api/live/hls` | 精确 | 5823 |
| GET | `/api/live/ppt/ws` | 精确 | 5826 |
| GET | `/api/*` | 前缀 | 5829 |
| POST | `/api/ykt/*` | 前缀 | 6018 |
| POST | `/api/cx/*` | 前缀 | 6021 |
| POST | `/api/jw/*` | 前缀 | 6024 |
| POST | `/api/card/*` | 前缀 | 6027 |
| POST | `/api/cloud/notices` | 精确 | 6034 |
| POST | `/api/cloud/read` | 精确 | 6038 |
| POST | `/api/cloud/telemetry` | 精确 | 6052 |
| POST | `/api/settings` | 精确 | 6059 |
| POST | `/api/settings/import` | 精确 | 6076 |
| POST | `/api/app/lifecycle` | 精确 | 6089 |
| POST | `/api/ai/cache` | 精确 | 6099 |
| POST | `/api/ai/models` | 精确 | 6123 |
| POST | `/api/ai/test` | 精确 | 6132 |
| POST | `/api/ai/explain` | 精确 | 6141 |
| POST | `/api/ai/explain_stream` | 精确 | 6150 |
| POST | `/api/update/download` | 精确 | 6182 |
| POST | `/api/update/cancel` | 精确 | 6187 |
| POST | `/api/update/open` | 精确 | 6191 |
| POST | `/api/autosign/backfill` | 精确 | 6195 |
| POST | `/api/autosign/trigger` | 精确 | 6228 |
| POST | `/api/autosign/test_webhook` | 精确 | 6234 |
| POST | `/api/autosign/test_notify` | 精确 | 6240 |
| POST | `/api/autosign/clear` | 精确 | 6246 |
| POST | `/api/autosign/report/save` | 精确 | 6251 |
| POST | `/api/live/ppt/stop` | 精确 | 6304 |
| POST | `/api/live/stop` | 精确 | 6312 |
| POST | `/api/live/qr_frame` | 精确 | 6322 |
| POST | `/api/live/ppt/start` | 精确 | 6371 |
| POST | `/api/client_log` | 精确 | 6429 |
| POST | `/api/diagnose` | 精确 | 6437 |
| POST | `/api/refresh` | 精确 | 6448 |
| POST | `/api/relogin` | 精确 | 6455 |
| POST | `/api/login` | 精确 | 6460 |
| POST | `/api/streams` | 精确 | 6495 |
| POST | `/api/play` | 精确 | 6507 |
| POST | `/api/close_players` | 精确 | 6584 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4706 |
| GET | `/api/ykt/applogin/page` | 精确 | 4714 |
| GET | `/api/ykt/applogin/state` | 精确 | 4725 |
| GET | `/api/ykt/state` | 精确 | 4729 |
| GET | `/api/ykt/qrframe` | 精确 | 4737 |
| GET | `/api/ykt/live_qr` | 精确 | 4742 |
| GET | `/api/ykt/img` | 精确 | 4823 |
| GET | `/api/ykt/profile` | 精确 | 4847 |
| GET | `/api/ykt/lessons` | 精确 | 4856 |
| GET | `/api/ykt/pres` | 精确 | 4865 |
| GET | `/api/ykt/preslist` | 精确 | 4889 |
| GET | `/api/ykt/questions` | 精确 | 4898 |
| POST | `/api/ykt/applogin/start` | 精确 | 4931 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4950 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4966 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 5081 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 5096 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 5151 |
| POST | `/api/ykt/applogin/state` | 精确 | 5156 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 5160 |
| POST | `/api/ykt/logout` | 精确 | 5168 |
| POST | `/api/ykt/refresh` | 精确 | 5184 |
| POST | `/api/ykt/checkin` | 精确 | 5189 |
| POST | `/api/ykt/checkin_all` | 精确 | 5260 |
| POST | `/api/ykt/accounts` | 精确 | 5334 |
| POST | `/api/ykt/accounts/rename` | 精确 | 5347 |
| POST | `/api/ykt/accounts/remove` | 精确 | 5359 |
| POST | `/api/ykt/fanout` | 精确 | 5370 |
| POST | `/api/ykt/scan_signin` | 精确 | 5508 |
| POST | `/api/ykt/mark` | 精确 | 5565 |
| POST | `/api/ykt/probe_now` | 精确 | 5596 |
| POST | `/api/ykt/answer` | 精确 | 5659 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3702 |
| GET | `/api/cx/pick` | 精确 | 3710 |
| GET | `/api/cx/interaction/detail` | 精确 | 3719 |
| GET | `/api/cx/captcha/start` | 精确 | 3741 |
| GET | `/api/cx/captcha/img` | 精确 | 3759 |
| GET | `/api/cx/im/session` | 精确 | 3776 |
| GET | `/api/cx/im/status` | 精确 | 3780 |
| GET | `/api/cx/state` | 精确 | 3784 |
| GET | `/api/cx/accounts` | 精确 | 3798 |
| GET | `/api/cx/qr/new` | 精确 | 3802 |
| GET | `/api/cx/qr` | 精确 | 3837 |
| GET | `/api/cx/qr/img` | 精确 | 3868 |
| GET | `/api/cx/qr/poll` | 精确 | 3895 |
| GET | `/api/cx/courses` | 精确 | 3969 |
| GET | `/api/cx/face` | 精确 | 4065 |
| GET | `/api/cx/place/search` | 精确 | 4090 |
| GET | `/api/cx/place/suggest` | 精确 | 4109 |
| GET | `/api/cx/scan` | 精确 | 4128 |
| POST | `/api/cx/interaction/submit` | 精确 | 4140 |
| POST | `/api/cx/accounts` | 精确 | 4181 |
| POST | `/api/cx/accounts/refresh` | 精确 | 4260 |
| POST | `/api/cx/login` | 精确 | 4275 |
| POST | `/api/cx/logout` | 精确 | 4311 |
| POST | `/api/cx/im/reconnect` | 精确 | 4327 |
| POST | `/api/cx/scan` | 精确 | 4332 |
| POST | `/api/cx/sign` | 精确 | 4347 |
| POST | `/api/cx/face` | 精确 | 4532 |
| POST | `/api/cx/sign_all` | 精确 | 4555 |
| POST | `/api/cx/im/events` | 精确 | 4577 |
| POST | `/api/cx/captcha/verify` | 精确 | 4596 |
| POST | `/api/cx/chat/scan` | 精确 | 4613 |
| POST | `/api/cx/qr_image` | 精确 | 4645 |
| POST | `/api/cx/qr_parse` | 精确 | 4684 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
