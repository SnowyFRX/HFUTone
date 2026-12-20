# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 121 条：GET 50 / POST 71；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（56 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 5736 |
| GET | `/api/ykt/*` | 前缀 | 5743 |
| GET | `/api/cx/*` | 前缀 | 5746 |
| GET | `/api/jw/*` | 前缀 | 5749 |
| GET | `/api/card/*` | 前缀 | 5752 |
| GET | `/api/settings` | 精确 | 5755 |
| GET | `/api/settings/export` | 精确 | 5765 |
| GET | `/api/cloud/notices` | 精确 | 5770 |
| GET | `/api/update/check` | 精确 | 5776 |
| GET | `/api/update/status` | 精确 | 5781 |
| GET | `/api/diag/text` | 精确 | 5784 |
| GET | `/api/diag/export` | 精确 | 5798 |
| GET | `/api/autosign/state` | 精确 | 5812 |
| GET | `/api/autosign/report` | 精确 | 5816 |
| GET | `/api/live/campus` | 精确 | 5819 |
| GET | `/api/live/state` | 精确 | 5828 |
| GET | `/api/live/flv` | 精确 | 5839 |
| GET | `/api/live/hls` | 精确 | 5842 |
| GET | `/api/live/ppt/ws` | 精确 | 5845 |
| GET | `/api/*` | 前缀 | 5848 |
| POST | `/api/ykt/*` | 前缀 | 6037 |
| POST | `/api/cx/*` | 前缀 | 6040 |
| POST | `/api/jw/*` | 前缀 | 6043 |
| POST | `/api/card/*` | 前缀 | 6046 |
| POST | `/api/cloud/notices` | 精确 | 6053 |
| POST | `/api/cloud/read` | 精确 | 6057 |
| POST | `/api/cloud/telemetry` | 精确 | 6071 |
| POST | `/api/settings` | 精确 | 6078 |
| POST | `/api/settings/import` | 精确 | 6095 |
| POST | `/api/app/lifecycle` | 精确 | 6108 |
| POST | `/api/ai/cache` | 精确 | 6118 |
| POST | `/api/ai/models` | 精确 | 6142 |
| POST | `/api/ai/test` | 精确 | 6151 |
| POST | `/api/ai/explain` | 精确 | 6160 |
| POST | `/api/ai/explain_stream` | 精确 | 6169 |
| POST | `/api/update/download` | 精确 | 6201 |
| POST | `/api/update/cancel` | 精确 | 6206 |
| POST | `/api/update/open` | 精确 | 6210 |
| POST | `/api/autosign/backfill` | 精确 | 6214 |
| POST | `/api/autosign/trigger` | 精确 | 6247 |
| POST | `/api/autosign/test_webhook` | 精确 | 6253 |
| POST | `/api/autosign/test_notify` | 精确 | 6259 |
| POST | `/api/autosign/clear` | 精确 | 6265 |
| POST | `/api/autosign/report/save` | 精确 | 6270 |
| POST | `/api/live/ppt/stop` | 精确 | 6323 |
| POST | `/api/live/stop` | 精确 | 6331 |
| POST | `/api/live/qr_frame` | 精确 | 6341 |
| POST | `/api/live/ppt/start` | 精确 | 6390 |
| POST | `/api/client_log` | 精确 | 6448 |
| POST | `/api/diagnose` | 精确 | 6456 |
| POST | `/api/refresh` | 精确 | 6467 |
| POST | `/api/relogin` | 精确 | 6474 |
| POST | `/api/login` | 精确 | 6479 |
| POST | `/api/streams` | 精确 | 6514 |
| POST | `/api/play` | 精确 | 6526 |
| POST | `/api/close_players` | 精确 | 6603 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 4725 |
| GET | `/api/ykt/applogin/page` | 精确 | 4733 |
| GET | `/api/ykt/applogin/state` | 精确 | 4744 |
| GET | `/api/ykt/state` | 精确 | 4748 |
| GET | `/api/ykt/qrframe` | 精确 | 4756 |
| GET | `/api/ykt/live_qr` | 精确 | 4761 |
| GET | `/api/ykt/img` | 精确 | 4842 |
| GET | `/api/ykt/profile` | 精确 | 4866 |
| GET | `/api/ykt/lessons` | 精确 | 4875 |
| GET | `/api/ykt/pres` | 精确 | 4884 |
| GET | `/api/ykt/preslist` | 精确 | 4908 |
| GET | `/api/ykt/questions` | 精确 | 4917 |
| POST | `/api/ykt/applogin/start` | 精确 | 4950 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4969 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4985 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 5100 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 5115 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 5170 |
| POST | `/api/ykt/applogin/state` | 精确 | 5175 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 5179 |
| POST | `/api/ykt/logout` | 精确 | 5187 |
| POST | `/api/ykt/refresh` | 精确 | 5203 |
| POST | `/api/ykt/checkin` | 精确 | 5208 |
| POST | `/api/ykt/checkin_all` | 精确 | 5279 |
| POST | `/api/ykt/accounts` | 精确 | 5353 |
| POST | `/api/ykt/accounts/rename` | 精确 | 5366 |
| POST | `/api/ykt/accounts/remove` | 精确 | 5378 |
| POST | `/api/ykt/fanout` | 精确 | 5389 |
| POST | `/api/ykt/scan_signin` | 精确 | 5527 |
| POST | `/api/ykt/mark` | 精确 | 5584 |
| POST | `/api/ykt/probe_now` | 精确 | 5615 |
| POST | `/api/ykt/answer` | 精确 | 5678 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 3721 |
| GET | `/api/cx/pick` | 精确 | 3729 |
| GET | `/api/cx/interaction/detail` | 精确 | 3738 |
| GET | `/api/cx/captcha/start` | 精确 | 3760 |
| GET | `/api/cx/captcha/img` | 精确 | 3778 |
| GET | `/api/cx/im/session` | 精确 | 3795 |
| GET | `/api/cx/im/status` | 精确 | 3799 |
| GET | `/api/cx/state` | 精确 | 3803 |
| GET | `/api/cx/accounts` | 精确 | 3817 |
| GET | `/api/cx/qr/new` | 精确 | 3821 |
| GET | `/api/cx/qr` | 精确 | 3856 |
| GET | `/api/cx/qr/img` | 精确 | 3887 |
| GET | `/api/cx/qr/poll` | 精确 | 3914 |
| GET | `/api/cx/courses` | 精确 | 3988 |
| GET | `/api/cx/face` | 精确 | 4084 |
| GET | `/api/cx/place/search` | 精确 | 4109 |
| GET | `/api/cx/place/suggest` | 精确 | 4128 |
| GET | `/api/cx/scan` | 精确 | 4147 |
| POST | `/api/cx/interaction/submit` | 精确 | 4159 |
| POST | `/api/cx/accounts` | 精确 | 4200 |
| POST | `/api/cx/accounts/refresh` | 精确 | 4279 |
| POST | `/api/cx/login` | 精确 | 4294 |
| POST | `/api/cx/logout` | 精确 | 4330 |
| POST | `/api/cx/im/reconnect` | 精确 | 4346 |
| POST | `/api/cx/scan` | 精确 | 4351 |
| POST | `/api/cx/sign` | 精确 | 4366 |
| POST | `/api/cx/face` | 精确 | 4551 |
| POST | `/api/cx/sign_all` | 精确 | 4574 |
| POST | `/api/cx/im/events` | 精确 | 4596 |
| POST | `/api/cx/captcha/verify` | 精确 | 4615 |
| POST | `/api/cx/chat/scan` | 精确 | 4632 |
| POST | `/api/cx/qr_image` | 精确 | 4664 |
| POST | `/api/cx/qr_parse` | 精确 | 4703 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
