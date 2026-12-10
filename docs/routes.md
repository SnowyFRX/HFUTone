# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 96 条：GET 41 / POST 55；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（50 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3338 |
| GET | `/api/ykt/*` | 前缀 | 3345 |
| GET | `/api/cx/*` | 前缀 | 3348 |
| GET | `/api/jw/*` | 前缀 | 3351 |
| GET | `/api/settings` | 精确 | 3354 |
| GET | `/api/settings/export` | 精确 | 3359 |
| GET | `/api/update/check` | 精确 | 3364 |
| GET | `/api/update/status` | 精确 | 3369 |
| GET | `/api/diag/text` | 精确 | 3372 |
| GET | `/api/diag/export` | 精确 | 3386 |
| GET | `/api/autosign/state` | 精确 | 3400 |
| GET | `/api/autosign/report` | 精确 | 3404 |
| GET | `/api/live/campus` | 精确 | 3407 |
| GET | `/api/live/state` | 精确 | 3416 |
| GET | `/api/live/flv` | 精确 | 3427 |
| GET | `/api/live/hls` | 精确 | 3430 |
| GET | `/api/live/ppt/ws` | 精确 | 3433 |
| GET | `/api/*` | 前缀 | 3436 |
| POST | `/api/ykt/*` | 前缀 | 3575 |
| POST | `/api/cx/*` | 前缀 | 3578 |
| POST | `/api/jw/*` | 前缀 | 3581 |
| POST | `/api/settings` | 精确 | 3586 |
| POST | `/api/settings/import` | 精确 | 3597 |
| POST | `/api/app/lifecycle` | 精确 | 3610 |
| POST | `/api/ai/cache` | 精确 | 3620 |
| POST | `/api/ai/models` | 精确 | 3644 |
| POST | `/api/ai/test` | 精确 | 3653 |
| POST | `/api/ai/explain` | 精确 | 3662 |
| POST | `/api/ai/explain_stream` | 精确 | 3671 |
| POST | `/api/update/download` | 精确 | 3703 |
| POST | `/api/update/cancel` | 精确 | 3708 |
| POST | `/api/update/open` | 精确 | 3712 |
| POST | `/api/autosign/backfill` | 精确 | 3716 |
| POST | `/api/autosign/trigger` | 精确 | 3749 |
| POST | `/api/autosign/test_webhook` | 精确 | 3755 |
| POST | `/api/autosign/test_notify` | 精确 | 3761 |
| POST | `/api/autosign/clear` | 精确 | 3767 |
| POST | `/api/autosign/report/save` | 精确 | 3772 |
| POST | `/api/live/ppt/stop` | 精确 | 3825 |
| POST | `/api/live/stop` | 精确 | 3833 |
| POST | `/api/live/qr_frame` | 精确 | 3843 |
| POST | `/api/live/ppt/start` | 精确 | 3861 |
| POST | `/api/client_log` | 精确 | 3919 |
| POST | `/api/diagnose` | 精确 | 3927 |
| POST | `/api/refresh` | 精确 | 3938 |
| POST | `/api/relogin` | 精确 | 3945 |
| POST | `/api/login` | 精确 | 3950 |
| POST | `/api/streams` | 精确 | 3982 |
| POST | `/api/play` | 精确 | 3991 |
| POST | `/api/close_players` | 精确 | 4065 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2869 |
| GET | `/api/ykt/applogin/state` | 精确 | 2880 |
| GET | `/api/ykt/state` | 精确 | 2884 |
| GET | `/api/ykt/qrframe` | 精确 | 2892 |
| GET | `/api/ykt/img` | 精确 | 2897 |
| GET | `/api/ykt/profile` | 精确 | 2921 |
| GET | `/api/ykt/lessons` | 精确 | 2930 |
| GET | `/api/ykt/pres` | 精确 | 2939 |
| GET | `/api/ykt/preslist` | 精确 | 2963 |
| GET | `/api/ykt/questions` | 精确 | 2972 |
| POST | `/api/ykt/applogin/start` | 精确 | 2999 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3012 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3024 |
| POST | `/api/ykt/applogin/state` | 精确 | 3111 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3115 |
| POST | `/api/ykt/logout` | 精确 | 3123 |
| POST | `/api/ykt/refresh` | 精确 | 3133 |
| POST | `/api/ykt/checkin` | 精确 | 3138 |
| POST | `/api/ykt/checkin_all` | 精确 | 3200 |
| POST | `/api/ykt/mark` | 精确 | 3264 |
| POST | `/api/ykt/answer` | 精确 | 3280 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2203 |
| GET | `/api/cx/captcha/img` | 精确 | 2221 |
| GET | `/api/cx/im/session` | 精确 | 2238 |
| GET | `/api/cx/im/status` | 精确 | 2242 |
| GET | `/api/cx/state` | 精确 | 2246 |
| GET | `/api/cx/qr` | 精确 | 2250 |
| GET | `/api/cx/qr/img` | 精确 | 2274 |
| GET | `/api/cx/qr/poll` | 精确 | 2296 |
| GET | `/api/cx/courses` | 精确 | 2321 |
| GET | `/api/cx/face` | 精确 | 2417 |
| GET | `/api/cx/place/search` | 精确 | 2441 |
| GET | `/api/cx/place/suggest` | 精确 | 2460 |
| GET | `/api/cx/scan` | 精确 | 2479 |
| POST | `/api/cx/login` | 精确 | 2491 |
| POST | `/api/cx/logout` | 精确 | 2510 |
| POST | `/api/cx/im/reconnect` | 精确 | 2522 |
| POST | `/api/cx/scan` | 精确 | 2527 |
| POST | `/api/cx/sign` | 精确 | 2532 |
| POST | `/api/cx/face` | 精确 | 2698 |
| POST | `/api/cx/sign_all` | 精确 | 2720 |
| POST | `/api/cx/im/events` | 精确 | 2742 |
| POST | `/api/cx/captcha/verify` | 精确 | 2759 |
| POST | `/api/cx/chat/scan` | 精确 | 2776 |
| POST | `/api/cx/qr_image` | 精确 | 2808 |
| POST | `/api/cx/qr_parse` | 精确 | 2847 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
