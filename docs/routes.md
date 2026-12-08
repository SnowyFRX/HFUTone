# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 96 条：GET 41 / POST 55；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（50 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3326 |
| GET | `/api/ykt/*` | 前缀 | 3333 |
| GET | `/api/cx/*` | 前缀 | 3336 |
| GET | `/api/jw/*` | 前缀 | 3339 |
| GET | `/api/settings` | 精确 | 3342 |
| GET | `/api/settings/export` | 精确 | 3347 |
| GET | `/api/update/check` | 精确 | 3352 |
| GET | `/api/update/status` | 精确 | 3357 |
| GET | `/api/diag/text` | 精确 | 3360 |
| GET | `/api/diag/export` | 精确 | 3374 |
| GET | `/api/autosign/state` | 精确 | 3388 |
| GET | `/api/autosign/report` | 精确 | 3392 |
| GET | `/api/live/campus` | 精确 | 3395 |
| GET | `/api/live/state` | 精确 | 3404 |
| GET | `/api/live/flv` | 精确 | 3415 |
| GET | `/api/live/hls` | 精确 | 3418 |
| GET | `/api/live/ppt/ws` | 精确 | 3421 |
| GET | `/api/*` | 前缀 | 3424 |
| POST | `/api/ykt/*` | 前缀 | 3563 |
| POST | `/api/cx/*` | 前缀 | 3566 |
| POST | `/api/jw/*` | 前缀 | 3569 |
| POST | `/api/settings` | 精确 | 3574 |
| POST | `/api/settings/import` | 精确 | 3585 |
| POST | `/api/app/lifecycle` | 精确 | 3598 |
| POST | `/api/ai/cache` | 精确 | 3608 |
| POST | `/api/ai/models` | 精确 | 3632 |
| POST | `/api/ai/test` | 精确 | 3641 |
| POST | `/api/ai/explain` | 精确 | 3650 |
| POST | `/api/ai/explain_stream` | 精确 | 3659 |
| POST | `/api/update/download` | 精确 | 3691 |
| POST | `/api/update/cancel` | 精确 | 3696 |
| POST | `/api/update/open` | 精确 | 3700 |
| POST | `/api/autosign/backfill` | 精确 | 3704 |
| POST | `/api/autosign/trigger` | 精确 | 3737 |
| POST | `/api/autosign/test_webhook` | 精确 | 3743 |
| POST | `/api/autosign/test_notify` | 精确 | 3749 |
| POST | `/api/autosign/clear` | 精确 | 3755 |
| POST | `/api/autosign/report/save` | 精确 | 3760 |
| POST | `/api/live/ppt/stop` | 精确 | 3813 |
| POST | `/api/live/stop` | 精确 | 3821 |
| POST | `/api/live/qr_frame` | 精确 | 3831 |
| POST | `/api/live/ppt/start` | 精确 | 3849 |
| POST | `/api/client_log` | 精确 | 3907 |
| POST | `/api/diagnose` | 精确 | 3915 |
| POST | `/api/refresh` | 精确 | 3926 |
| POST | `/api/relogin` | 精确 | 3933 |
| POST | `/api/login` | 精确 | 3938 |
| POST | `/api/streams` | 精确 | 3970 |
| POST | `/api/play` | 精确 | 3979 |
| POST | `/api/close_players` | 精确 | 4053 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2862 |
| GET | `/api/ykt/applogin/state` | 精确 | 2873 |
| GET | `/api/ykt/state` | 精确 | 2877 |
| GET | `/api/ykt/qrframe` | 精确 | 2885 |
| GET | `/api/ykt/img` | 精确 | 2890 |
| GET | `/api/ykt/profile` | 精确 | 2914 |
| GET | `/api/ykt/lessons` | 精确 | 2923 |
| GET | `/api/ykt/pres` | 精确 | 2932 |
| GET | `/api/ykt/preslist` | 精确 | 2955 |
| GET | `/api/ykt/questions` | 精确 | 2964 |
| POST | `/api/ykt/applogin/start` | 精确 | 2988 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3001 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3013 |
| POST | `/api/ykt/applogin/state` | 精确 | 3100 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3104 |
| POST | `/api/ykt/logout` | 精确 | 3112 |
| POST | `/api/ykt/refresh` | 精确 | 3122 |
| POST | `/api/ykt/checkin` | 精确 | 3127 |
| POST | `/api/ykt/checkin_all` | 精确 | 3189 |
| POST | `/api/ykt/mark` | 精确 | 3253 |
| POST | `/api/ykt/answer` | 精确 | 3269 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2196 |
| GET | `/api/cx/captcha/img` | 精确 | 2214 |
| GET | `/api/cx/im/session` | 精确 | 2231 |
| GET | `/api/cx/im/status` | 精确 | 2235 |
| GET | `/api/cx/state` | 精确 | 2239 |
| GET | `/api/cx/qr` | 精确 | 2243 |
| GET | `/api/cx/qr/img` | 精确 | 2267 |
| GET | `/api/cx/qr/poll` | 精确 | 2289 |
| GET | `/api/cx/courses` | 精确 | 2314 |
| GET | `/api/cx/face` | 精确 | 2410 |
| GET | `/api/cx/place/search` | 精确 | 2434 |
| GET | `/api/cx/place/suggest` | 精确 | 2453 |
| GET | `/api/cx/scan` | 精确 | 2472 |
| POST | `/api/cx/login` | 精确 | 2484 |
| POST | `/api/cx/logout` | 精确 | 2503 |
| POST | `/api/cx/im/reconnect` | 精确 | 2515 |
| POST | `/api/cx/scan` | 精确 | 2520 |
| POST | `/api/cx/sign` | 精确 | 2525 |
| POST | `/api/cx/face` | 精确 | 2691 |
| POST | `/api/cx/sign_all` | 精确 | 2713 |
| POST | `/api/cx/im/events` | 精确 | 2735 |
| POST | `/api/cx/captcha/verify` | 精确 | 2752 |
| POST | `/api/cx/chat/scan` | 精确 | 2769 |
| POST | `/api/cx/qr_image` | 精确 | 2801 |
| POST | `/api/cx/qr_parse` | 精确 | 2840 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
