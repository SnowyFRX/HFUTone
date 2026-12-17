# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 119 条：GET 49 / POST 70；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（54 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 4813 |
| GET | `/api/ykt/*` | 前缀 | 4820 |
| GET | `/api/cx/*` | 前缀 | 4823 |
| GET | `/api/jw/*` | 前缀 | 4826 |
| GET | `/api/settings` | 精确 | 4829 |
| GET | `/api/settings/export` | 精确 | 4834 |
| GET | `/api/cloud/notices` | 精确 | 4839 |
| GET | `/api/update/check` | 精确 | 4845 |
| GET | `/api/update/status` | 精确 | 4850 |
| GET | `/api/diag/text` | 精确 | 4853 |
| GET | `/api/diag/export` | 精确 | 4867 |
| GET | `/api/autosign/state` | 精确 | 4881 |
| GET | `/api/autosign/report` | 精确 | 4885 |
| GET | `/api/live/campus` | 精确 | 4888 |
| GET | `/api/live/state` | 精确 | 4897 |
| GET | `/api/live/flv` | 精确 | 4908 |
| GET | `/api/live/hls` | 精确 | 4911 |
| GET | `/api/live/ppt/ws` | 精确 | 4914 |
| GET | `/api/*` | 前缀 | 4917 |
| POST | `/api/ykt/*` | 前缀 | 5102 |
| POST | `/api/cx/*` | 前缀 | 5105 |
| POST | `/api/jw/*` | 前缀 | 5108 |
| POST | `/api/cloud/notices` | 精确 | 5115 |
| POST | `/api/cloud/read` | 精确 | 5119 |
| POST | `/api/cloud/telemetry` | 精确 | 5133 |
| POST | `/api/settings` | 精确 | 5168 |
| POST | `/api/settings/import` | 精确 | 5185 |
| POST | `/api/app/lifecycle` | 精确 | 5198 |
| POST | `/api/ai/cache` | 精确 | 5208 |
| POST | `/api/ai/models` | 精确 | 5232 |
| POST | `/api/ai/test` | 精确 | 5241 |
| POST | `/api/ai/explain` | 精确 | 5250 |
| POST | `/api/ai/explain_stream` | 精确 | 5259 |
| POST | `/api/update/download` | 精确 | 5291 |
| POST | `/api/update/cancel` | 精确 | 5296 |
| POST | `/api/update/open` | 精确 | 5300 |
| POST | `/api/autosign/backfill` | 精确 | 5304 |
| POST | `/api/autosign/trigger` | 精确 | 5337 |
| POST | `/api/autosign/test_webhook` | 精确 | 5343 |
| POST | `/api/autosign/test_notify` | 精确 | 5349 |
| POST | `/api/autosign/clear` | 精确 | 5355 |
| POST | `/api/autosign/report/save` | 精确 | 5360 |
| POST | `/api/live/ppt/stop` | 精确 | 5413 |
| POST | `/api/live/stop` | 精确 | 5421 |
| POST | `/api/live/qr_frame` | 精确 | 5431 |
| POST | `/api/live/ppt/start` | 精确 | 5480 |
| POST | `/api/client_log` | 精确 | 5538 |
| POST | `/api/diagnose` | 精确 | 5546 |
| POST | `/api/refresh` | 精确 | 5557 |
| POST | `/api/relogin` | 精确 | 5564 |
| POST | `/api/login` | 精确 | 5569 |
| POST | `/api/streams` | 精确 | 5601 |
| POST | `/api/play` | 精确 | 5610 |
| POST | `/api/close_players` | 精确 | 5684 |

## 雨课堂（32 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/accounts` | 精确 | 3824 |
| GET | `/api/ykt/applogin/page` | 精确 | 3832 |
| GET | `/api/ykt/applogin/state` | 精确 | 3843 |
| GET | `/api/ykt/state` | 精确 | 3847 |
| GET | `/api/ykt/qrframe` | 精确 | 3855 |
| GET | `/api/ykt/live_qr` | 精确 | 3860 |
| GET | `/api/ykt/img` | 精确 | 3941 |
| GET | `/api/ykt/profile` | 精确 | 3965 |
| GET | `/api/ykt/lessons` | 精确 | 3974 |
| GET | `/api/ykt/pres` | 精确 | 3983 |
| GET | `/api/ykt/preslist` | 精确 | 4007 |
| GET | `/api/ykt/questions` | 精确 | 4016 |
| POST | `/api/ykt/applogin/start` | 精确 | 4049 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 4068 |
| POST | `/api/ykt/applogin/callback` | 精确 | 4084 |
| POST | `/api/ykt/qrlogin/start` | 精确 | 4199 |
| POST | `/api/ykt/qrlogin/poll` | 精确 | 4214 |
| POST | `/api/ykt/qrlogin/cancel` | 精确 | 4269 |
| POST | `/api/ykt/applogin/state` | 精确 | 4274 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 4278 |
| POST | `/api/ykt/logout` | 精确 | 4286 |
| POST | `/api/ykt/refresh` | 精确 | 4302 |
| POST | `/api/ykt/checkin` | 精确 | 4307 |
| POST | `/api/ykt/checkin_all` | 精确 | 4378 |
| POST | `/api/ykt/accounts` | 精确 | 4452 |
| POST | `/api/ykt/accounts/rename` | 精确 | 4465 |
| POST | `/api/ykt/accounts/remove` | 精确 | 4477 |
| POST | `/api/ykt/fanout` | 精确 | 4488 |
| POST | `/api/ykt/scan_signin` | 精确 | 4610 |
| POST | `/api/ykt/mark` | 精确 | 4661 |
| POST | `/api/ykt/probe_now` | 精确 | 4692 |
| POST | `/api/ykt/answer` | 精确 | 4755 |

## 学习通（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/interactions` | 精确 | 2866 |
| GET | `/api/cx/pick` | 精确 | 2873 |
| GET | `/api/cx/interaction/detail` | 精确 | 2882 |
| GET | `/api/cx/captcha/start` | 精确 | 2901 |
| GET | `/api/cx/captcha/img` | 精确 | 2919 |
| GET | `/api/cx/im/session` | 精确 | 2936 |
| GET | `/api/cx/im/status` | 精确 | 2940 |
| GET | `/api/cx/state` | 精确 | 2944 |
| GET | `/api/cx/accounts` | 精确 | 2958 |
| GET | `/api/cx/qr/new` | 精确 | 2962 |
| GET | `/api/cx/qr` | 精确 | 2995 |
| GET | `/api/cx/qr/img` | 精确 | 3026 |
| GET | `/api/cx/qr/poll` | 精确 | 3053 |
| GET | `/api/cx/courses` | 精确 | 3123 |
| GET | `/api/cx/face` | 精确 | 3219 |
| GET | `/api/cx/place/search` | 精确 | 3244 |
| GET | `/api/cx/place/suggest` | 精确 | 3263 |
| GET | `/api/cx/scan` | 精确 | 3282 |
| POST | `/api/cx/interaction/submit` | 精确 | 3294 |
| POST | `/api/cx/accounts` | 精确 | 3327 |
| POST | `/api/cx/accounts/refresh` | 精确 | 3398 |
| POST | `/api/cx/login` | 精确 | 3413 |
| POST | `/api/cx/logout` | 精确 | 3449 |
| POST | `/api/cx/im/reconnect` | 精确 | 3464 |
| POST | `/api/cx/scan` | 精确 | 3469 |
| POST | `/api/cx/sign` | 精确 | 3484 |
| POST | `/api/cx/face` | 精确 | 3650 |
| POST | `/api/cx/sign_all` | 精确 | 3673 |
| POST | `/api/cx/im/events` | 精确 | 3695 |
| POST | `/api/cx/captcha/verify` | 精确 | 3714 |
| POST | `/api/cx/chat/scan` | 精确 | 3731 |
| POST | `/api/cx/qr_image` | 精确 | 3763 |
| POST | `/api/cx/qr_parse` | 精确 | 3802 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
