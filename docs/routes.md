# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 96 条：GET 41 / POST 55；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（50 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3374 |
| GET | `/api/ykt/*` | 前缀 | 3381 |
| GET | `/api/cx/*` | 前缀 | 3384 |
| GET | `/api/jw/*` | 前缀 | 3387 |
| GET | `/api/settings` | 精确 | 3390 |
| GET | `/api/settings/export` | 精确 | 3395 |
| GET | `/api/update/check` | 精确 | 3400 |
| GET | `/api/update/status` | 精确 | 3405 |
| GET | `/api/diag/text` | 精确 | 3408 |
| GET | `/api/diag/export` | 精确 | 3422 |
| GET | `/api/autosign/state` | 精确 | 3436 |
| GET | `/api/autosign/report` | 精确 | 3440 |
| GET | `/api/live/campus` | 精确 | 3443 |
| GET | `/api/live/state` | 精确 | 3452 |
| GET | `/api/live/flv` | 精确 | 3463 |
| GET | `/api/live/hls` | 精确 | 3466 |
| GET | `/api/live/ppt/ws` | 精确 | 3469 |
| GET | `/api/*` | 前缀 | 3472 |
| POST | `/api/ykt/*` | 前缀 | 3611 |
| POST | `/api/cx/*` | 前缀 | 3614 |
| POST | `/api/jw/*` | 前缀 | 3617 |
| POST | `/api/settings` | 精确 | 3622 |
| POST | `/api/settings/import` | 精确 | 3637 |
| POST | `/api/app/lifecycle` | 精确 | 3650 |
| POST | `/api/ai/cache` | 精确 | 3660 |
| POST | `/api/ai/models` | 精确 | 3684 |
| POST | `/api/ai/test` | 精确 | 3693 |
| POST | `/api/ai/explain` | 精确 | 3702 |
| POST | `/api/ai/explain_stream` | 精确 | 3711 |
| POST | `/api/update/download` | 精确 | 3743 |
| POST | `/api/update/cancel` | 精确 | 3748 |
| POST | `/api/update/open` | 精确 | 3752 |
| POST | `/api/autosign/backfill` | 精确 | 3756 |
| POST | `/api/autosign/trigger` | 精确 | 3789 |
| POST | `/api/autosign/test_webhook` | 精确 | 3795 |
| POST | `/api/autosign/test_notify` | 精确 | 3801 |
| POST | `/api/autosign/clear` | 精确 | 3807 |
| POST | `/api/autosign/report/save` | 精确 | 3812 |
| POST | `/api/live/ppt/stop` | 精确 | 3865 |
| POST | `/api/live/stop` | 精确 | 3873 |
| POST | `/api/live/qr_frame` | 精确 | 3883 |
| POST | `/api/live/ppt/start` | 精确 | 3901 |
| POST | `/api/client_log` | 精确 | 3959 |
| POST | `/api/diagnose` | 精确 | 3967 |
| POST | `/api/refresh` | 精确 | 3978 |
| POST | `/api/relogin` | 精确 | 3985 |
| POST | `/api/login` | 精确 | 3990 |
| POST | `/api/streams` | 精确 | 4022 |
| POST | `/api/play` | 精确 | 4031 |
| POST | `/api/close_players` | 精确 | 4105 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2905 |
| GET | `/api/ykt/applogin/state` | 精确 | 2916 |
| GET | `/api/ykt/state` | 精确 | 2920 |
| GET | `/api/ykt/qrframe` | 精确 | 2928 |
| GET | `/api/ykt/img` | 精确 | 2933 |
| GET | `/api/ykt/profile` | 精确 | 2957 |
| GET | `/api/ykt/lessons` | 精确 | 2966 |
| GET | `/api/ykt/pres` | 精确 | 2975 |
| GET | `/api/ykt/preslist` | 精确 | 2999 |
| GET | `/api/ykt/questions` | 精确 | 3008 |
| POST | `/api/ykt/applogin/start` | 精确 | 3035 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3048 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3060 |
| POST | `/api/ykt/applogin/state` | 精确 | 3147 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3151 |
| POST | `/api/ykt/logout` | 精确 | 3159 |
| POST | `/api/ykt/refresh` | 精确 | 3169 |
| POST | `/api/ykt/checkin` | 精确 | 3174 |
| POST | `/api/ykt/checkin_all` | 精确 | 3236 |
| POST | `/api/ykt/mark` | 精确 | 3300 |
| POST | `/api/ykt/answer` | 精确 | 3316 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2239 |
| GET | `/api/cx/captcha/img` | 精确 | 2257 |
| GET | `/api/cx/im/session` | 精确 | 2274 |
| GET | `/api/cx/im/status` | 精确 | 2278 |
| GET | `/api/cx/state` | 精确 | 2282 |
| GET | `/api/cx/qr` | 精确 | 2286 |
| GET | `/api/cx/qr/img` | 精确 | 2310 |
| GET | `/api/cx/qr/poll` | 精确 | 2332 |
| GET | `/api/cx/courses` | 精确 | 2357 |
| GET | `/api/cx/face` | 精确 | 2453 |
| GET | `/api/cx/place/search` | 精确 | 2477 |
| GET | `/api/cx/place/suggest` | 精确 | 2496 |
| GET | `/api/cx/scan` | 精确 | 2515 |
| POST | `/api/cx/login` | 精确 | 2527 |
| POST | `/api/cx/logout` | 精确 | 2546 |
| POST | `/api/cx/im/reconnect` | 精确 | 2558 |
| POST | `/api/cx/scan` | 精确 | 2563 |
| POST | `/api/cx/sign` | 精确 | 2568 |
| POST | `/api/cx/face` | 精确 | 2734 |
| POST | `/api/cx/sign_all` | 精确 | 2756 |
| POST | `/api/cx/im/events` | 精确 | 2778 |
| POST | `/api/cx/captcha/verify` | 精确 | 2795 |
| POST | `/api/cx/chat/scan` | 精确 | 2812 |
| POST | `/api/cx/qr_image` | 精确 | 2844 |
| POST | `/api/cx/qr_parse` | 精确 | 2883 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
