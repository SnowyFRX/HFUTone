# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 119 条：GET 49 / POST 70；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 4798 |
| GET | `/api/ykt/*` | 前缀 | 4805 |
| GET | `/api/cx/*` | 前缀 | 4808 |
| GET | `/api/jw/*` | 前缀 | 4811 |
| GET | `/api/settings` | 精确 | 4814 |
| GET | `/api/settings/export` | 精确 | 4819 |
| GET | `/api/cloud/notices` | 精确 | 4824 |
| GET | `/api/update/check` | 精确 | 4830 |
| GET | `/api/update/status` | 精确 | 4835 |
| GET | `/api/diag/text` | 精确 | 4838 |
| GET | `/api/diag/export` | 精确 | 4852 |
| GET | `/api/autosign/state` | 精确 | 4866 |
| GET | `/api/autosign/report` | 精确 | 4870 |
| GET | `/api/live/campus` | 精确 | 4873 |
| GET | `/api/live/state` | 精确 | 4882 |
| GET | `/api/live/flv` | 精确 | 4893 |
| GET | `/api/live/hls` | 精确 | 4896 |
| GET | `/api/live/ppt/ws` | 精确 | 4899 |
| GET | `/api/*` | 前缀 | 4902 |
| POST | `/api/ykt/*` | 前缀 | 5087 |
| POST | `/api/cx/*` | 前缀 | 5090 |
| POST | `/api/jw/*` | 前缀 | 5093 |
| POST | `/api/cloud/notices` | 精确 | 5100 |
| POST | `/api/cloud/read` | 精确 | 5104 |
| POST | `/api/cloud/telemetry` | 精确 | 5118 |
| POST | `/api/settings` | 精确 | 5153 |
| POST | `/api/settings/import` | 精确 | 5170 |
| POST | `/api/app/lifecycle` | 精确 | 5183 |
| POST | `/api/ai/cache` | 精确 | 5193 |
| POST | `/api/ai/models` | 精确 | 5217 |
| POST | `/api/ai/test` | 精确 | 5226 |
| POST | `/api/ai/explain` | 精确 | 5235 |
| POST | `/api/ai/explain_stream` | 精确 | 5244 |
| POST | `/api/update/download` | 精确 | 5276 |
| POST | `/api/update/cancel` | 精确 | 5281 |
| POST | `/api/update/open` | 精确 | 5285 |
| POST | `/api/autosign/backfill` | 精确 | 5289 |
| POST | `/api/autosign/trigger` | 精确 | 5322 |
| POST | `/api/autosign/test_webhook` | 精确 | 5328 |
| POST | `/api/autosign/test_notify` | 精确 | 5334 |
| POST | `/api/autosign/clear` | 精确 | 5340 |
| POST | `/api/autosign/report/save` | 精确 | 5345 |
| POST | `/api/live/ppt/stop` | 精确 | 5398 |
| POST | `/api/live/stop` | 精确 | 5406 |
| POST | `/api/live/qr_frame` | 精确 | 5416 |
| POST | `/api/live/ppt/start` | 精确 | 5465 |
| POST | `/api/client_log` | 精确 | 5523 |
| POST | `/api/diagnose` | 精确 | 5531 |
| POST | `/api/refresh` | 精确 | 5542 |
| POST | `/api/relogin` | 精确 | 5549 |
| POST | `/api/login` | 精确 | 5554 |
| POST | `/api/streams` | 精确 | 5586 |
| POST | `/api/play` | 精确 | 5595 |
| POST | `/api/close_players` | 精确 | 5669 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 3817 |
| GET | `/api/ykt/applogin/page` | 精确 | 3825 |
| GET | `/api/ykt/applogin/state` | 精确 | 3836 |
| GET | `/api/ykt/state` | 精确 | 3840 |
| GET | `/api/ykt/qrframe` | 精确 | 3848 |
| GET | `/api/ykt/live_qr` | 精确 | 3853 |
| GET | `/api/ykt/img` | 精确 | 3934 |
| GET | `/api/ykt/profile` | 精确 | 3958 |
| GET | `/api/ykt/lessons` | 精确 | 3967 |
| GET | `/api/ykt/pres` | 精确 | 3976 |
| GET | `/api/ykt/preslist` | 精确 | 4000 |
| GET | `/api/ykt/questions` | 精确 | 4009 |
| POST | `/api/ykt/applogin/start` | 精确 | 4042 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4061 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4077 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 4192 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 4207 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 4262 |
| POST | `/api/ykt/applogin/state` | 精确 | 4267 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 4271 |
| POST | `/api/ykt/logout` | 精确 | 4279 |
| POST | `/api/ykt/refresh` | 精确 | 4295 |
| POST | `/api/ykt/checkin` | 精确 | 4300 |
| POST | `/api/ykt/checkin_all` | 精确 | 4370 |
| POST | `/api/ykt/accounts` | 精确 | 4442 |
| POST | `/api/ykt/accounts/rename` | 精确 | 4455 |
| POST | `/api/ykt/accounts/remove` | 精确 | 4467 |
| POST | `/api/ykt/fanout` | 精确 | 4478 |
| POST | `/api/ykt/scan_signin` | 精确 | 4597 |
| POST | `/api/ykt/mark` | 精确 | 4646 |
| POST | `/api/ykt/probe_now` | 精确 | 4677 |
| POST | `/api/ykt/answer` | 精确 | 4740 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 2859 |
| GET | `/api/cx/pick` | 精确 | 2866 |
| GET | `/api/cx/interaction/detail` | 精确 | 2875 |
| GET | `/api/cx/captcha/start` | 精确 | 2894 |
| GET | `/api/cx/captcha/img` | 精确 | 2912 |
| GET | `/api/cx/im/session` | 精确 | 2929 |
| GET | `/api/cx/im/status` | 精确 | 2933 |
| GET | `/api/cx/state` | 精确 | 2937 |
| GET | `/api/cx/accounts` | 精确 | 2951 |
| GET | `/api/cx/qr/new` | 精确 | 2955 |
| GET | `/api/cx/qr` | 精确 | 2988 |
| GET | `/api/cx/qr/img` | 精确 | 3019 |
| GET | `/api/cx/qr/poll` | 精确 | 3046 |
| GET | `/api/cx/courses` | 精确 | 3116 |
| GET | `/api/cx/face` | 精确 | 3212 |
| GET | `/api/cx/place/search` | 精确 | 3237 |
| GET | `/api/cx/place/suggest` | 精确 | 3256 |
| GET | `/api/cx/scan` | 精确 | 3275 |
| POST | `/api/cx/interaction/submit` | 精确 | 3287 |
| POST | `/api/cx/accounts` | 精确 | 3320 |
| POST | `/api/cx/accounts/refresh` | 精确 | 3391 |
| POST | `/api/cx/login` | 精确 | 3406 |
| POST | `/api/cx/logout` | 精确 | 3442 |
| POST | `/api/cx/im/reconnect` | 精确 | 3457 |
| POST | `/api/cx/scan` | 精确 | 3462 |
| POST | `/api/cx/sign` | 精确 | 3477 |
| POST | `/api/cx/face` | 精确 | 3643 |
| POST | `/api/cx/sign_all` | 精确 | 3666 |
| POST | `/api/cx/im/events` | 精确 | 3688 |
| POST | `/api/cx/captcha/verify` | 精确 | 3707 |
| POST | `/api/cx/chat/scan` | 精确 | 3724 |
| POST | `/api/cx/qr_image` | 精确 | 3756 |
| POST | `/api/cx/qr_parse` | 精确 | 3795 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
