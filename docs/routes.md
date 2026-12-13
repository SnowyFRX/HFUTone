# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 98 条：GET 42 / POST 56；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（50 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3543 |
| GET | `/api/ykt/*` | 前缀 | 3550 |
| GET | `/api/cx/*` | 前缀 | 3553 |
| GET | `/api/jw/*` | 前缀 | 3556 |
| GET | `/api/settings` | 精确 | 3559 |
| GET | `/api/settings/export` | 精确 | 3564 |
| GET | `/api/update/check` | 精确 | 3569 |
| GET | `/api/update/status` | 精确 | 3574 |
| GET | `/api/diag/text` | 精确 | 3577 |
| GET | `/api/diag/export` | 精确 | 3591 |
| GET | `/api/autosign/state` | 精确 | 3605 |
| GET | `/api/autosign/report` | 精确 | 3609 |
| GET | `/api/live/campus` | 精确 | 3612 |
| GET | `/api/live/state` | 精确 | 3621 |
| GET | `/api/live/flv` | 精确 | 3632 |
| GET | `/api/live/hls` | 精确 | 3635 |
| GET | `/api/live/ppt/ws` | 精确 | 3638 |
| GET | `/api/*` | 前缀 | 3641 |
| POST | `/api/ykt/*` | 前缀 | 3780 |
| POST | `/api/cx/*` | 前缀 | 3783 |
| POST | `/api/jw/*` | 前缀 | 3786 |
| POST | `/api/settings` | 精确 | 3791 |
| POST | `/api/settings/import` | 精确 | 3808 |
| POST | `/api/app/lifecycle` | 精确 | 3821 |
| POST | `/api/ai/cache` | 精确 | 3831 |
| POST | `/api/ai/models` | 精确 | 3855 |
| POST | `/api/ai/test` | 精确 | 3864 |
| POST | `/api/ai/explain` | 精确 | 3873 |
| POST | `/api/ai/explain_stream` | 精确 | 3882 |
| POST | `/api/update/download` | 精确 | 3914 |
| POST | `/api/update/cancel` | 精确 | 3919 |
| POST | `/api/update/open` | 精确 | 3923 |
| POST | `/api/autosign/backfill` | 精确 | 3927 |
| POST | `/api/autosign/trigger` | 精确 | 3960 |
| POST | `/api/autosign/test_webhook` | 精确 | 3966 |
| POST | `/api/autosign/test_notify` | 精确 | 3972 |
| POST | `/api/autosign/clear` | 精确 | 3978 |
| POST | `/api/autosign/report/save` | 精确 | 3983 |
| POST | `/api/live/ppt/stop` | 精确 | 4036 |
| POST | `/api/live/stop` | 精确 | 4044 |
| POST | `/api/live/qr_frame` | 精确 | 4054 |
| POST | `/api/live/ppt/start` | 精确 | 4072 |
| POST | `/api/client_log` | 精确 | 4130 |
| POST | `/api/diagnose` | 精确 | 4138 |
| POST | `/api/refresh` | 精确 | 4149 |
| POST | `/api/relogin` | 精确 | 4156 |
| POST | `/api/login` | 精确 | 4161 |
| POST | `/api/streams` | 精确 | 4193 |
| POST | `/api/play` | 精确 | 4202 |
| POST | `/api/close_players` | 精确 | 4276 |

## 雨课堂（23 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2933 |
| GET | `/api/ykt/applogin/state` | 精确 | 2944 |
| GET | `/api/ykt/state` | 精确 | 2948 |
| GET | `/api/ykt/qrframe` | 精确 | 2956 |
| GET | `/api/ykt/live_qr` | 精确 | 2961 |
| GET | `/api/ykt/img` | 精确 | 3008 |
| GET | `/api/ykt/profile` | 精确 | 3032 |
| GET | `/api/ykt/lessons` | 精确 | 3041 |
| GET | `/api/ykt/pres` | 精确 | 3050 |
| GET | `/api/ykt/preslist` | 精确 | 3074 |
| GET | `/api/ykt/questions` | 精确 | 3083 |
| POST | `/api/ykt/applogin/start` | 精确 | 3110 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 3123 |
| POST | `/api/ykt/applogin/callback` | 精确 | 3135 |
| POST | `/api/ykt/applogin/state` | 精确 | 3222 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 3226 |
| POST | `/api/ykt/logout` | 精确 | 3234 |
| POST | `/api/ykt/refresh` | 精确 | 3244 |
| POST | `/api/ykt/checkin` | 精确 | 3249 |
| POST | `/api/ykt/checkin_all` | 精确 | 3319 |
| POST | `/api/ykt/mark` | 精确 | 3391 |
| POST | `/api/ykt/probe_now` | 精确 | 3422 |
| POST | `/api/ykt/answer` | 精确 | 3485 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 2247 |
| GET | `/api/cx/captcha/img` | 精确 | 2265 |
| GET | `/api/cx/im/session` | 精确 | 2282 |
| GET | `/api/cx/im/status` | 精确 | 2286 |
| GET | `/api/cx/state` | 精确 | 2290 |
| GET | `/api/cx/qr` | 精确 | 2304 |
| GET | `/api/cx/qr/img` | 精确 | 2328 |
| GET | `/api/cx/qr/poll` | 精确 | 2350 |
| GET | `/api/cx/courses` | 精确 | 2375 |
| GET | `/api/cx/face` | 精确 | 2471 |
| GET | `/api/cx/place/search` | 精确 | 2495 |
| GET | `/api/cx/place/suggest` | 精确 | 2514 |
| GET | `/api/cx/scan` | 精确 | 2533 |
| POST | `/api/cx/login` | 精确 | 2545 |
| POST | `/api/cx/logout` | 精确 | 2564 |
| POST | `/api/cx/im/reconnect` | 精确 | 2576 |
| POST | `/api/cx/scan` | 精确 | 2581 |
| POST | `/api/cx/sign` | 精确 | 2596 |
| POST | `/api/cx/face` | 精确 | 2762 |
| POST | `/api/cx/sign_all` | 精确 | 2784 |
| POST | `/api/cx/im/events` | 精确 | 2806 |
| POST | `/api/cx/captcha/verify` | 精确 | 2823 |
| POST | `/api/cx/chat/scan` | 精确 | 2840 |
| POST | `/api/cx/qr_image` | 精确 | 2872 |
| POST | `/api/cx/qr_parse` | 精确 | 2911 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
