# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 119 条：GET 49 / POST 70；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 4828 |
| GET | `/api/ykt/*` | 前缀 | 4835 |
| GET | `/api/cx/*` | 前缀 | 4838 |
| GET | `/api/jw/*` | 前缀 | 4841 |
| GET | `/api/settings` | 精确 | 4844 |
| GET | `/api/settings/export` | 精确 | 4849 |
| GET | `/api/cloud/notices` | 精确 | 4854 |
| GET | `/api/update/check` | 精确 | 4860 |
| GET | `/api/update/status` | 精确 | 4865 |
| GET | `/api/diag/text` | 精确 | 4868 |
| GET | `/api/diag/export` | 精确 | 4882 |
| GET | `/api/autosign/state` | 精确 | 4896 |
| GET | `/api/autosign/report` | 精确 | 4900 |
| GET | `/api/live/campus` | 精确 | 4903 |
| GET | `/api/live/state` | 精确 | 4912 |
| GET | `/api/live/flv` | 精确 | 4923 |
| GET | `/api/live/hls` | 精确 | 4926 |
| GET | `/api/live/ppt/ws` | 精确 | 4929 |
| GET | `/api/*` | 前缀 | 4932 |
| POST | `/api/ykt/*` | 前缀 | 5117 |
| POST | `/api/cx/*` | 前缀 | 5120 |
| POST | `/api/jw/*` | 前缀 | 5123 |
| POST | `/api/cloud/notices` | 精确 | 5130 |
| POST | `/api/cloud/read` | 精确 | 5134 |
| POST | `/api/cloud/telemetry` | 精确 | 5148 |
| POST | `/api/settings` | 精确 | 5183 |
| POST | `/api/settings/import` | 精确 | 5200 |
| POST | `/api/app/lifecycle` | 精确 | 5213 |
| POST | `/api/ai/cache` | 精确 | 5223 |
| POST | `/api/ai/models` | 精确 | 5247 |
| POST | `/api/ai/test` | 精确 | 5256 |
| POST | `/api/ai/explain` | 精确 | 5265 |
| POST | `/api/ai/explain_stream` | 精确 | 5274 |
| POST | `/api/update/download` | 精确 | 5306 |
| POST | `/api/update/cancel` | 精确 | 5311 |
| POST | `/api/update/open` | 精确 | 5315 |
| POST | `/api/autosign/backfill` | 精确 | 5319 |
| POST | `/api/autosign/trigger` | 精确 | 5352 |
| POST | `/api/autosign/test_webhook` | 精确 | 5358 |
| POST | `/api/autosign/test_notify` | 精确 | 5364 |
| POST | `/api/autosign/clear` | 精确 | 5370 |
| POST | `/api/autosign/report/save` | 精确 | 5375 |
| POST | `/api/live/ppt/stop` | 精确 | 5428 |
| POST | `/api/live/stop` | 精确 | 5436 |
| POST | `/api/live/qr_frame` | 精确 | 5446 |
| POST | `/api/live/ppt/start` | 精确 | 5495 |
| POST | `/api/client_log` | 精确 | 5553 |
| POST | `/api/diagnose` | 精确 | 5561 |
| POST | `/api/refresh` | 精确 | 5572 |
| POST | `/api/relogin` | 精确 | 5579 |
| POST | `/api/login` | 精确 | 5584 |
| POST | `/api/streams` | 精确 | 5616 |
| POST | `/api/play` | 精确 | 5625 |
| POST | `/api/close_players` | 精确 | 5699 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 3839 |
| GET | `/api/ykt/applogin/page` | 精确 | 3847 |
| GET | `/api/ykt/applogin/state` | 精确 | 3858 |
| GET | `/api/ykt/state` | 精确 | 3862 |
| GET | `/api/ykt/qrframe` | 精确 | 3870 |
| GET | `/api/ykt/live_qr` | 精确 | 3875 |
| GET | `/api/ykt/img` | 精确 | 3956 |
| GET | `/api/ykt/profile` | 精确 | 3980 |
| GET | `/api/ykt/lessons` | 精确 | 3989 |
| GET | `/api/ykt/pres` | 精确 | 3998 |
| GET | `/api/ykt/preslist` | 精确 | 4022 |
| GET | `/api/ykt/questions` | 精确 | 4031 |
| POST | `/api/ykt/applogin/start` | 精确 | 4064 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4083 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4099 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 4214 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 4229 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 4284 |
| POST | `/api/ykt/applogin/state` | 精确 | 4289 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 4293 |
| POST | `/api/ykt/logout` | 精确 | 4301 |
| POST | `/api/ykt/refresh` | 精确 | 4317 |
| POST | `/api/ykt/checkin` | 精确 | 4322 |
| POST | `/api/ykt/checkin_all` | 精确 | 4393 |
| POST | `/api/ykt/accounts` | 精确 | 4467 |
| POST | `/api/ykt/accounts/rename` | 精确 | 4480 |
| POST | `/api/ykt/accounts/remove` | 精确 | 4492 |
| POST | `/api/ykt/fanout` | 精确 | 4503 |
| POST | `/api/ykt/scan_signin` | 精确 | 4625 |
| POST | `/api/ykt/mark` | 精确 | 4676 |
| POST | `/api/ykt/probe_now` | 精确 | 4707 |
| POST | `/api/ykt/answer` | 精确 | 4770 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 2868 |
| GET | `/api/cx/pick` | 精确 | 2875 |
| GET | `/api/cx/interaction/detail` | 精确 | 2884 |
| GET | `/api/cx/captcha/start` | 精确 | 2903 |
| GET | `/api/cx/captcha/img` | 精确 | 2921 |
| GET | `/api/cx/im/session` | 精确 | 2938 |
| GET | `/api/cx/im/status` | 精确 | 2942 |
| GET | `/api/cx/state` | 精确 | 2946 |
| GET | `/api/cx/accounts` | 精确 | 2960 |
| GET | `/api/cx/qr/new` | 精确 | 2964 |
| GET | `/api/cx/qr` | 精确 | 2999 |
| GET | `/api/cx/qr/img` | 精确 | 3030 |
| GET | `/api/cx/qr/poll` | 精确 | 3057 |
| GET | `/api/cx/courses` | 精确 | 3131 |
| GET | `/api/cx/face` | 精确 | 3227 |
| GET | `/api/cx/place/search` | 精确 | 3252 |
| GET | `/api/cx/place/suggest` | 精确 | 3271 |
| GET | `/api/cx/scan` | 精确 | 3290 |
| POST | `/api/cx/interaction/submit` | 精确 | 3302 |
| POST | `/api/cx/accounts` | 精确 | 3335 |
| POST | `/api/cx/accounts/refresh` | 精确 | 3413 |
| POST | `/api/cx/login` | 精确 | 3428 |
| POST | `/api/cx/logout` | 精确 | 3464 |
| POST | `/api/cx/im/reconnect` | 精确 | 3479 |
| POST | `/api/cx/scan` | 精确 | 3484 |
| POST | `/api/cx/sign` | 精确 | 3499 |
| POST | `/api/cx/face` | 精确 | 3665 |
| POST | `/api/cx/sign_all` | 精确 | 3688 |
| POST | `/api/cx/im/events` | 精确 | 3710 |
| POST | `/api/cx/captcha/verify` | 精确 | 3729 |
| POST | `/api/cx/chat/scan` | 精确 | 3746 |
| POST | `/api/cx/qr_image` | 精确 | 3778 |
| POST | `/api/cx/qr_parse` | 精确 | 3817 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
