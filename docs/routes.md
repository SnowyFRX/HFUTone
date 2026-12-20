# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 121 条：GET 50 / POST 71；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（56 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5704 |
| GET | `/api/ykt/*` | 前缀 | 5711 |
| GET | `/api/cx/*` | 前缀 | 5714 |
| GET | `/api/jw/*` | 前缀 | 5717 |
| GET | `/api/card/*` | 前缀 | 5720 |
| GET | `/api/settings` | 精确 | 5723 |
| GET | `/api/settings/export` | 精确 | 5733 |
| GET | `/api/cloud/notices` | 精确 | 5738 |
| GET | `/api/update/check` | 精确 | 5744 |
| GET | `/api/update/status` | 精确 | 5749 |
| GET | `/api/diag/text` | 精确 | 5752 |
| GET | `/api/diag/export` | 精确 | 5766 |
| GET | `/api/autosign/state` | 精确 | 5780 |
| GET | `/api/autosign/report` | 精确 | 5784 |
| GET | `/api/live/campus` | 精确 | 5787 |
| GET | `/api/live/state` | 精确 | 5796 |
| GET | `/api/live/flv` | 精确 | 5807 |
| GET | `/api/live/hls` | 精确 | 5810 |
| GET | `/api/live/ppt/ws` | 精确 | 5813 |
| GET | `/api/*` | 前缀 | 5816 |
| POST | `/api/ykt/*` | 前缀 | 6005 |
| POST | `/api/cx/*` | 前缀 | 6008 |
| POST | `/api/jw/*` | 前缀 | 6011 |
| POST | `/api/card/*` | 前缀 | 6014 |
| POST | `/api/cloud/notices` | 精确 | 6021 |
| POST | `/api/cloud/read` | 精确 | 6025 |
| POST | `/api/cloud/telemetry` | 精确 | 6039 |
| POST | `/api/settings` | 精确 | 6046 |
| POST | `/api/settings/import` | 精确 | 6063 |
| POST | `/api/app/lifecycle` | 精确 | 6076 |
| POST | `/api/ai/cache` | 精确 | 6086 |
| POST | `/api/ai/models` | 精确 | 6110 |
| POST | `/api/ai/test` | 精确 | 6119 |
| POST | `/api/ai/explain` | 精确 | 6128 |
| POST | `/api/ai/explain_stream` | 精确 | 6137 |
| POST | `/api/update/download` | 精确 | 6169 |
| POST | `/api/update/cancel` | 精确 | 6174 |
| POST | `/api/update/open` | 精确 | 6178 |
| POST | `/api/autosign/backfill` | 精确 | 6182 |
| POST | `/api/autosign/trigger` | 精确 | 6215 |
| POST | `/api/autosign/test_webhook` | 精确 | 6221 |
| POST | `/api/autosign/test_notify` | 精确 | 6227 |
| POST | `/api/autosign/clear` | 精确 | 6233 |
| POST | `/api/autosign/report/save` | 精确 | 6238 |
| POST | `/api/live/ppt/stop` | 精确 | 6291 |
| POST | `/api/live/stop` | 精确 | 6299 |
| POST | `/api/live/qr_frame` | 精确 | 6309 |
| POST | `/api/live/ppt/start` | 精确 | 6358 |
| POST | `/api/client_log` | 精确 | 6416 |
| POST | `/api/diagnose` | 精确 | 6424 |
| POST | `/api/refresh` | 精确 | 6435 |
| POST | `/api/relogin` | 精确 | 6442 |
| POST | `/api/login` | 精确 | 6447 |
| POST | `/api/streams` | 精确 | 6482 |
| POST | `/api/play` | 精确 | 6494 |
| POST | `/api/close_players` | 精确 | 6571 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4693 |
| GET | `/api/ykt/applogin/page` | 精确 | 4701 |
| GET | `/api/ykt/applogin/state` | 精确 | 4712 |
| GET | `/api/ykt/state` | 精确 | 4716 |
| GET | `/api/ykt/qrframe` | 精确 | 4724 |
| GET | `/api/ykt/live_qr` | 精确 | 4729 |
| GET | `/api/ykt/img` | 精确 | 4810 |
| GET | `/api/ykt/profile` | 精确 | 4834 |
| GET | `/api/ykt/lessons` | 精确 | 4843 |
| GET | `/api/ykt/pres` | 精确 | 4852 |
| GET | `/api/ykt/preslist` | 精确 | 4876 |
| GET | `/api/ykt/questions` | 精确 | 4885 |
| POST | `/api/ykt/applogin/start` | 精确 | 4918 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4937 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4953 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 5068 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 5083 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 5138 |
| POST | `/api/ykt/applogin/state` | 精确 | 5143 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 5147 |
| POST | `/api/ykt/logout` | 精确 | 5155 |
| POST | `/api/ykt/refresh` | 精确 | 5171 |
| POST | `/api/ykt/checkin` | 精确 | 5176 |
| POST | `/api/ykt/checkin_all` | 精确 | 5247 |
| POST | `/api/ykt/accounts` | 精确 | 5321 |
| POST | `/api/ykt/accounts/rename` | 精确 | 5334 |
| POST | `/api/ykt/accounts/remove` | 精确 | 5346 |
| POST | `/api/ykt/fanout` | 精确 | 5357 |
| POST | `/api/ykt/scan_signin` | 精确 | 5495 |
| POST | `/api/ykt/mark` | 精确 | 5552 |
| POST | `/api/ykt/probe_now` | 精确 | 5583 |
| POST | `/api/ykt/answer` | 精确 | 5646 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3689 |
| GET | `/api/cx/pick` | 精确 | 3697 |
| GET | `/api/cx/interaction/detail` | 精确 | 3706 |
| GET | `/api/cx/captcha/start` | 精确 | 3728 |
| GET | `/api/cx/captcha/img` | 精确 | 3746 |
| GET | `/api/cx/im/session` | 精确 | 3763 |
| GET | `/api/cx/im/status` | 精确 | 3767 |
| GET | `/api/cx/state` | 精确 | 3771 |
| GET | `/api/cx/accounts` | 精确 | 3785 |
| GET | `/api/cx/qr/new` | 精确 | 3789 |
| GET | `/api/cx/qr` | 精确 | 3824 |
| GET | `/api/cx/qr/img` | 精确 | 3855 |
| GET | `/api/cx/qr/poll` | 精确 | 3882 |
| GET | `/api/cx/courses` | 精确 | 3956 |
| GET | `/api/cx/face` | 精确 | 4052 |
| GET | `/api/cx/place/search` | 精确 | 4077 |
| GET | `/api/cx/place/suggest` | 精确 | 4096 |
| GET | `/api/cx/scan` | 精确 | 4115 |
| POST | `/api/cx/interaction/submit` | 精确 | 4127 |
| POST | `/api/cx/accounts` | 精确 | 4168 |
| POST | `/api/cx/accounts/refresh` | 精确 | 4247 |
| POST | `/api/cx/login` | 精确 | 4262 |
| POST | `/api/cx/logout` | 精确 | 4298 |
| POST | `/api/cx/im/reconnect` | 精确 | 4314 |
| POST | `/api/cx/scan` | 精确 | 4319 |
| POST | `/api/cx/sign` | 精确 | 4334 |
| POST | `/api/cx/face` | 精确 | 4519 |
| POST | `/api/cx/sign_all` | 精确 | 4542 |
| POST | `/api/cx/im/events` | 精确 | 4564 |
| POST | `/api/cx/captcha/verify` | 精确 | 4583 |
| POST | `/api/cx/chat/scan` | 精确 | 4600 |
| POST | `/api/cx/qr_image` | 精确 | 4632 |
| POST | `/api/cx/qr_parse` | 精确 | 4671 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
