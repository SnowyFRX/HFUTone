# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 119 条：GET 49 / POST 70；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 4756 |
| GET | `/api/ykt/*` | 前缀 | 4763 |
| GET | `/api/cx/*` | 前缀 | 4766 |
| GET | `/api/jw/*` | 前缀 | 4769 |
| GET | `/api/settings` | 精确 | 4772 |
| GET | `/api/settings/export` | 精确 | 4777 |
| GET | `/api/cloud/notices` | 精确 | 4782 |
| GET | `/api/update/check` | 精确 | 4788 |
| GET | `/api/update/status` | 精确 | 4793 |
| GET | `/api/diag/text` | 精确 | 4796 |
| GET | `/api/diag/export` | 精确 | 4810 |
| GET | `/api/autosign/state` | 精确 | 4824 |
| GET | `/api/autosign/report` | 精确 | 4828 |
| GET | `/api/live/campus` | 精确 | 4831 |
| GET | `/api/live/state` | 精确 | 4840 |
| GET | `/api/live/flv` | 精确 | 4851 |
| GET | `/api/live/hls` | 精确 | 4854 |
| GET | `/api/live/ppt/ws` | 精确 | 4857 |
| GET | `/api/*` | 前缀 | 4860 |
| POST | `/api/ykt/*` | 前缀 | 5045 |
| POST | `/api/cx/*` | 前缀 | 5048 |
| POST | `/api/jw/*` | 前缀 | 5051 |
| POST | `/api/cloud/notices` | 精确 | 5058 |
| POST | `/api/cloud/read` | 精确 | 5062 |
| POST | `/api/cloud/telemetry` | 精确 | 5076 |
| POST | `/api/settings` | 精确 | 5111 |
| POST | `/api/settings/import` | 精确 | 5128 |
| POST | `/api/app/lifecycle` | 精确 | 5141 |
| POST | `/api/ai/cache` | 精确 | 5151 |
| POST | `/api/ai/models` | 精确 | 5175 |
| POST | `/api/ai/test` | 精确 | 5184 |
| POST | `/api/ai/explain` | 精确 | 5193 |
| POST | `/api/ai/explain_stream` | 精确 | 5202 |
| POST | `/api/update/download` | 精确 | 5234 |
| POST | `/api/update/cancel` | 精确 | 5239 |
| POST | `/api/update/open` | 精确 | 5243 |
| POST | `/api/autosign/backfill` | 精确 | 5247 |
| POST | `/api/autosign/trigger` | 精确 | 5280 |
| POST | `/api/autosign/test_webhook` | 精确 | 5286 |
| POST | `/api/autosign/test_notify` | 精确 | 5292 |
| POST | `/api/autosign/clear` | 精确 | 5298 |
| POST | `/api/autosign/report/save` | 精确 | 5303 |
| POST | `/api/live/ppt/stop` | 精确 | 5356 |
| POST | `/api/live/stop` | 精确 | 5364 |
| POST | `/api/live/qr_frame` | 精确 | 5374 |
| POST | `/api/live/ppt/start` | 精确 | 5423 |
| POST | `/api/client_log` | 精确 | 5481 |
| POST | `/api/diagnose` | 精确 | 5489 |
| POST | `/api/refresh` | 精确 | 5500 |
| POST | `/api/relogin` | 精确 | 5507 |
| POST | `/api/login` | 精确 | 5512 |
| POST | `/api/streams` | 精确 | 5544 |
| POST | `/api/play` | 精确 | 5553 |
| POST | `/api/close_players` | 精确 | 5627 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 3775 |
| GET | `/api/ykt/applogin/page` | 精确 | 3783 |
| GET | `/api/ykt/applogin/state` | 精确 | 3794 |
| GET | `/api/ykt/state` | 精确 | 3798 |
| GET | `/api/ykt/qrframe` | 精确 | 3806 |
| GET | `/api/ykt/live_qr` | 精确 | 3811 |
| GET | `/api/ykt/img` | 精确 | 3892 |
| GET | `/api/ykt/profile` | 精确 | 3916 |
| GET | `/api/ykt/lessons` | 精确 | 3925 |
| GET | `/api/ykt/pres` | 精确 | 3934 |
| GET | `/api/ykt/preslist` | 精确 | 3958 |
| GET | `/api/ykt/questions` | 精确 | 3967 |
| POST | `/api/ykt/applogin/start` | 精确 | 4000 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4019 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4035 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 4150 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 4165 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 4220 |
| POST | `/api/ykt/applogin/state` | 精确 | 4225 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 4229 |
| POST | `/api/ykt/logout` | 精确 | 4237 |
| POST | `/api/ykt/refresh` | 精确 | 4253 |
| POST | `/api/ykt/checkin` | 精确 | 4258 |
| POST | `/api/ykt/checkin_all` | 精确 | 4328 |
| POST | `/api/ykt/accounts` | 精确 | 4400 |
| POST | `/api/ykt/accounts/rename` | 精确 | 4413 |
| POST | `/api/ykt/accounts/remove` | 精确 | 4425 |
| POST | `/api/ykt/fanout` | 精确 | 4436 |
| POST | `/api/ykt/scan_signin` | 精确 | 4555 |
| POST | `/api/ykt/mark` | 精确 | 4604 |
| POST | `/api/ykt/probe_now` | 精确 | 4635 |
| POST | `/api/ykt/answer` | 精确 | 4698 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 2817 |
| GET | `/api/cx/pick` | 精确 | 2824 |
| GET | `/api/cx/interaction/detail` | 精确 | 2833 |
| GET | `/api/cx/captcha/start` | 精确 | 2852 |
| GET | `/api/cx/captcha/img` | 精确 | 2870 |
| GET | `/api/cx/im/session` | 精确 | 2887 |
| GET | `/api/cx/im/status` | 精确 | 2891 |
| GET | `/api/cx/state` | 精确 | 2895 |
| GET | `/api/cx/accounts` | 精确 | 2909 |
| GET | `/api/cx/qr/new` | 精确 | 2913 |
| GET | `/api/cx/qr` | 精确 | 2946 |
| GET | `/api/cx/qr/img` | 精确 | 2977 |
| GET | `/api/cx/qr/poll` | 精确 | 3004 |
| GET | `/api/cx/courses` | 精确 | 3074 |
| GET | `/api/cx/face` | 精确 | 3170 |
| GET | `/api/cx/place/search` | 精确 | 3195 |
| GET | `/api/cx/place/suggest` | 精确 | 3214 |
| GET | `/api/cx/scan` | 精确 | 3233 |
| POST | `/api/cx/interaction/submit` | 精确 | 3245 |
| POST | `/api/cx/accounts` | 精确 | 3278 |
| POST | `/api/cx/accounts/refresh` | 精确 | 3349 |
| POST | `/api/cx/login` | 精确 | 3364 |
| POST | `/api/cx/logout` | 精确 | 3400 |
| POST | `/api/cx/im/reconnect` | 精确 | 3415 |
| POST | `/api/cx/scan` | 精确 | 3420 |
| POST | `/api/cx/sign` | 精确 | 3435 |
| POST | `/api/cx/face` | 精确 | 3601 |
| POST | `/api/cx/sign_all` | 精确 | 3624 |
| POST | `/api/cx/im/events` | 精确 | 3646 |
| POST | `/api/cx/captcha/verify` | 精确 | 3665 |
| POST | `/api/cx/chat/scan` | 精确 | 3682 |
| POST | `/api/cx/qr_image` | 精确 | 3714 |
| POST | `/api/cx/qr_parse` | 精确 | 3753 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
