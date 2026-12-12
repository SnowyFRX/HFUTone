# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 96 条：GET 41 / POST 55；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（50 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3394 |
| GET | `/api/ykt/*` | 前缀 | 3401 |
| GET | `/api/cx/*` | 前缀 | 3404 |
| GET | `/api/jw/*` | 前缀 | 3407 |
| GET | `/api/settings` | 精确 | 3410 |
| GET | `/api/settings/export` | 精确 | 3415 |
| GET | `/api/update/check` | 精确 | 3420 |
| GET | `/api/update/status` | 精确 | 3425 |
| GET | `/api/diag/text` | 精确 | 3428 |
| GET | `/api/diag/export` | 精确 | 3442 |
| GET | `/api/autosign/state` | 精确 | 3456 |
| GET | `/api/autosign/report` | 精确 | 3460 |
| GET | `/api/live/campus` | 精确 | 3463 |
| GET | `/api/live/state` | 精确 | 3472 |
| GET | `/api/live/flv` | 精确 | 3483 |
| GET | `/api/live/hls` | 精确 | 3486 |
| GET | `/api/live/ppt/ws` | 精确 | 3489 |
| GET | `/api/*` | 前缀 | 3492 |
| POST | `/api/ykt/*` | 前缀 | 3631 |
| POST | `/api/cx/*` | 前缀 | 3634 |
| POST | `/api/jw/*` | 前缀 | 3637 |
| POST | `/api/settings` | 精确 | 3642 |
| POST | `/api/settings/import` | 精确 | 3659 |
| POST | `/api/app/lifecycle` | 精确 | 3672 |
| POST | `/api/ai/cache` | 精确 | 3682 |
| POST | `/api/ai/models` | 精确 | 3706 |
| POST | `/api/ai/test` | 精确 | 3715 |
| POST | `/api/ai/explain` | 精确 | 3724 |
| POST | `/api/ai/explain_stream` | 精确 | 3733 |
| POST | `/api/update/download` | 精确 | 3765 |
| POST | `/api/update/cancel` | 精确 | 3770 |
| POST | `/api/update/open` | 精确 | 3774 |
| POST | `/api/autosign/backfill` | 精确 | 3778 |
| POST | `/api/autosign/trigger` | 精确 | 3811 |
| POST | `/api/autosign/test_webhook` | 精确 | 3817 |
| POST | `/api/autosign/test_notify` | 精确 | 3823 |
| POST | `/api/autosign/clear` | 精确 | 3829 |
| POST | `/api/autosign/report/save` | 精确 | 3834 |
| POST | `/api/live/ppt/stop` | 精确 | 3887 |
| POST | `/api/live/stop` | 精确 | 3895 |
| POST | `/api/live/qr_frame` | 精确 | 3905 |
| POST | `/api/live/ppt/start` | 精确 | 3923 |
| POST | `/api/client_log` | 精确 | 3981 |
| POST | `/api/diagnose` | 精确 | 3989 |
| POST | `/api/refresh` | 精确 | 4000 |
| POST | `/api/relogin` | 精确 | 4007 |
| POST | `/api/login` | 精确 | 4012 |
| POST | `/api/streams` | 精确 | 4044 |
| POST | `/api/play` | 精确 | 4053 |
| POST | `/api/close_players` | 精确 | 4127 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2906 |
| GET | `/api/ykt/applogin/state` | 精确 | 2917 |
| GET | `/api/ykt/state` | 精确 | 2921 |
| GET | `/api/ykt/qrframe` | 精确 | 2929 |
| GET | `/api/ykt/img` | 精确 | 2934 |
| GET | `/api/ykt/profile` | 精确 | 2958 |
| GET | `/api/ykt/lessons` | 精确 | 2967 |
| GET | `/api/ykt/pres` | 精确 | 2976 |
| GET | `/api/ykt/preslist` | 精确 | 3000 |
| GET | `/api/ykt/questions` | 精确 | 3009 |
| POST | `/api/ykt/applogin/start` | 精确 | 3036 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3049 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3061 |
| POST | `/api/ykt/applogin/state` | 精确 | 3148 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3152 |
| POST | `/api/ykt/logout` | 精确 | 3160 |
| POST | `/api/ykt/refresh` | 精确 | 3170 |
| POST | `/api/ykt/checkin` | 精确 | 3175 |
| POST | `/api/ykt/checkin_all` | 精确 | 3239 |
| POST | `/api/ykt/mark` | 精确 | 3305 |
| POST | `/api/ykt/answer` | 精确 | 3336 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2220 |
| GET | `/api/cx/captcha/img` | 精确 | 2238 |
| GET | `/api/cx/im/session` | 精确 | 2255 |
| GET | `/api/cx/im/status` | 精确 | 2259 |
| GET | `/api/cx/state` | 精确 | 2263 |
| GET | `/api/cx/qr` | 精确 | 2277 |
| GET | `/api/cx/qr/img` | 精确 | 2301 |
| GET | `/api/cx/qr/poll` | 精确 | 2323 |
| GET | `/api/cx/courses` | 精确 | 2348 |
| GET | `/api/cx/face` | 精确 | 2444 |
| GET | `/api/cx/place/search` | 精确 | 2468 |
| GET | `/api/cx/place/suggest` | 精确 | 2487 |
| GET | `/api/cx/scan` | 精确 | 2506 |
| POST | `/api/cx/login` | 精确 | 2518 |
| POST | `/api/cx/logout` | 精确 | 2537 |
| POST | `/api/cx/im/reconnect` | 精确 | 2549 |
| POST | `/api/cx/scan` | 精确 | 2554 |
| POST | `/api/cx/sign` | 精确 | 2569 |
| POST | `/api/cx/face` | 精确 | 2735 |
| POST | `/api/cx/sign_all` | 精确 | 2757 |
| POST | `/api/cx/im/events` | 精确 | 2779 |
| POST | `/api/cx/captcha/verify` | 精确 | 2796 |
| POST | `/api/cx/chat/scan` | 精确 | 2813 |
| POST | `/api/cx/qr_image` | 精确 | 2845 |
| POST | `/api/cx/qr_parse` | 精确 | 2884 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
