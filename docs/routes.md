# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 96 条：GET 41 / POST 55；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（50 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3398 |
| GET | `/api/ykt/*` | 前缀 | 3405 |
| GET | `/api/cx/*` | 前缀 | 3408 |
| GET | `/api/jw/*` | 前缀 | 3411 |
| GET | `/api/settings` | 精确 | 3414 |
| GET | `/api/settings/export` | 精确 | 3419 |
| GET | `/api/update/check` | 精确 | 3424 |
| GET | `/api/update/status` | 精确 | 3429 |
| GET | `/api/diag/text` | 精确 | 3432 |
| GET | `/api/diag/export` | 精确 | 3446 |
| GET | `/api/autosign/state` | 精确 | 3460 |
| GET | `/api/autosign/report` | 精确 | 3464 |
| GET | `/api/live/campus` | 精确 | 3467 |
| GET | `/api/live/state` | 精确 | 3476 |
| GET | `/api/live/flv` | 精确 | 3487 |
| GET | `/api/live/hls` | 精确 | 3490 |
| GET | `/api/live/ppt/ws` | 精确 | 3493 |
| GET | `/api/*` | 前缀 | 3496 |
| POST | `/api/ykt/*` | 前缀 | 3635 |
| POST | `/api/cx/*` | 前缀 | 3638 |
| POST | `/api/jw/*` | 前缀 | 3641 |
| POST | `/api/settings` | 精确 | 3646 |
| POST | `/api/settings/import` | 精确 | 3663 |
| POST | `/api/app/lifecycle` | 精确 | 3676 |
| POST | `/api/ai/cache` | 精确 | 3686 |
| POST | `/api/ai/models` | 精确 | 3710 |
| POST | `/api/ai/test` | 精确 | 3719 |
| POST | `/api/ai/explain` | 精确 | 3728 |
| POST | `/api/ai/explain_stream` | 精确 | 3737 |
| POST | `/api/update/download` | 精确 | 3769 |
| POST | `/api/update/cancel` | 精确 | 3774 |
| POST | `/api/update/open` | 精确 | 3778 |
| POST | `/api/autosign/backfill` | 精确 | 3782 |
| POST | `/api/autosign/trigger` | 精确 | 3815 |
| POST | `/api/autosign/test_webhook` | 精确 | 3821 |
| POST | `/api/autosign/test_notify` | 精确 | 3827 |
| POST | `/api/autosign/clear` | 精确 | 3833 |
| POST | `/api/autosign/report/save` | 精确 | 3838 |
| POST | `/api/live/ppt/stop` | 精确 | 3891 |
| POST | `/api/live/stop` | 精确 | 3899 |
| POST | `/api/live/qr_frame` | 精确 | 3909 |
| POST | `/api/live/ppt/start` | 精确 | 3927 |
| POST | `/api/client_log` | 精确 | 3985 |
| POST | `/api/diagnose` | 精确 | 3993 |
| POST | `/api/refresh` | 精确 | 4004 |
| POST | `/api/relogin` | 精确 | 4011 |
| POST | `/api/login` | 精确 | 4016 |
| POST | `/api/streams` | 精确 | 4048 |
| POST | `/api/play` | 精确 | 4057 |
| POST | `/api/close_players` | 精确 | 4131 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2929 |
| GET | `/api/ykt/applogin/state` | 精确 | 2940 |
| GET | `/api/ykt/state` | 精确 | 2944 |
| GET | `/api/ykt/qrframe` | 精确 | 2952 |
| GET | `/api/ykt/img` | 精确 | 2957 |
| GET | `/api/ykt/profile` | 精确 | 2981 |
| GET | `/api/ykt/lessons` | 精确 | 2990 |
| GET | `/api/ykt/pres` | 精确 | 2999 |
| GET | `/api/ykt/preslist` | 精确 | 3023 |
| GET | `/api/ykt/questions` | 精确 | 3032 |
| POST | `/api/ykt/applogin/start` | 精确 | 3059 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3072 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3084 |
| POST | `/api/ykt/applogin/state` | 精确 | 3171 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3175 |
| POST | `/api/ykt/logout` | 精确 | 3183 |
| POST | `/api/ykt/refresh` | 精确 | 3193 |
| POST | `/api/ykt/checkin` | 精确 | 3198 |
| POST | `/api/ykt/checkin_all` | 精确 | 3260 |
| POST | `/api/ykt/mark` | 精确 | 3324 |
| POST | `/api/ykt/answer` | 精确 | 3340 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2243 |
| GET | `/api/cx/captcha/img` | 精确 | 2261 |
| GET | `/api/cx/im/session` | 精确 | 2278 |
| GET | `/api/cx/im/status` | 精确 | 2282 |
| GET | `/api/cx/state` | 精确 | 2286 |
| GET | `/api/cx/qr` | 精确 | 2300 |
| GET | `/api/cx/qr/img` | 精确 | 2324 |
| GET | `/api/cx/qr/poll` | 精确 | 2346 |
| GET | `/api/cx/courses` | 精确 | 2371 |
| GET | `/api/cx/face` | 精确 | 2467 |
| GET | `/api/cx/place/search` | 精确 | 2491 |
| GET | `/api/cx/place/suggest` | 精确 | 2510 |
| GET | `/api/cx/scan` | 精确 | 2529 |
| POST | `/api/cx/login` | 精确 | 2541 |
| POST | `/api/cx/logout` | 精确 | 2560 |
| POST | `/api/cx/im/reconnect` | 精确 | 2572 |
| POST | `/api/cx/scan` | 精确 | 2577 |
| POST | `/api/cx/sign` | 精确 | 2592 |
| POST | `/api/cx/face` | 精确 | 2758 |
| POST | `/api/cx/sign_all` | 精确 | 2780 |
| POST | `/api/cx/im/events` | 精确 | 2802 |
| POST | `/api/cx/captcha/verify` | 精确 | 2819 |
| POST | `/api/cx/chat/scan` | 精确 | 2836 |
| POST | `/api/cx/qr_image` | 精确 | 2868 |
| POST | `/api/cx/qr_parse` | 精确 | 2907 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
