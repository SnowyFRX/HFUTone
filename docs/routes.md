# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 91 条：GET 38 / POST 53；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（45 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 3003 |
| GET | `/api/ykt/*` | 前缀 | 3010 |
| GET | `/api/cx/*` | 前缀 | 3013 |
| GET | `/api/jw/*` | 前缀 | 3016 |
| GET | `/api/settings` | 精确 | 3019 |
| GET | `/api/settings/export` | 精确 | 3024 |
| GET | `/api/update/check` | 精确 | 3029 |
| GET | `/api/update/status` | 精确 | 3034 |
| GET | `/api/diag/text` | 精确 | 3037 |
| GET | `/api/diag/export` | 精确 | 3051 |
| GET | `/api/autosign/state` | 精确 | 3065 |
| GET | `/api/autosign/report` | 精确 | 3069 |
| GET | `/api/live/state` | 精确 | 3072 |
| GET | `/api/live/ppt/ws` | 精确 | 3081 |
| GET | `/api/*` | 前缀 | 3084 |
| POST | `/api/ykt/*` | 前缀 | 3141 |
| POST | `/api/cx/*` | 前缀 | 3144 |
| POST | `/api/jw/*` | 前缀 | 3147 |
| POST | `/api/settings` | 精确 | 3152 |
| POST | `/api/settings/import` | 精确 | 3163 |
| POST | `/api/app/lifecycle` | 精确 | 3176 |
| POST | `/api/ai/cache` | 精确 | 3186 |
| POST | `/api/ai/models` | 精确 | 3210 |
| POST | `/api/ai/test` | 精确 | 3219 |
| POST | `/api/ai/explain` | 精确 | 3228 |
| POST | `/api/ai/explain_stream` | 精确 | 3237 |
| POST | `/api/update/download` | 精确 | 3269 |
| POST | `/api/update/cancel` | 精确 | 3274 |
| POST | `/api/update/open` | 精确 | 3278 |
| POST | `/api/autosign/backfill` | 精确 | 3282 |
| POST | `/api/autosign/trigger` | 精确 | 3315 |
| POST | `/api/autosign/test_webhook` | 精确 | 3321 |
| POST | `/api/autosign/test_notify` | 精确 | 3327 |
| POST | `/api/autosign/clear` | 精确 | 3333 |
| POST | `/api/autosign/report/save` | 精确 | 3338 |
| POST | `/api/live/ppt/stop` | 精确 | 3391 |
| POST | `/api/live/ppt/start` | 精确 | 3398 |
| POST | `/api/client_log` | 精确 | 3436 |
| POST | `/api/diagnose` | 精确 | 3444 |
| POST | `/api/refresh` | 精确 | 3455 |
| POST | `/api/relogin` | 精确 | 3462 |
| POST | `/api/login` | 精确 | 3467 |
| POST | `/api/streams` | 精确 | 3498 |
| POST | `/api/play` | 精确 | 3507 |
| POST | `/api/close_players` | 精确 | 3581 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2539 |
| GET | `/api/ykt/applogin/state` | 精确 | 2550 |
| GET | `/api/ykt/state` | 精确 | 2554 |
| GET | `/api/ykt/qrframe` | 精确 | 2562 |
| GET | `/api/ykt/img` | 精确 | 2567 |
| GET | `/api/ykt/profile` | 精确 | 2591 |
| GET | `/api/ykt/lessons` | 精确 | 2600 |
| GET | `/api/ykt/pres` | 精确 | 2609 |
| GET | `/api/ykt/preslist` | 精确 | 2632 |
| GET | `/api/ykt/questions` | 精确 | 2641 |
| POST | `/api/ykt/applogin/start` | 精确 | 2665 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2678 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2690 |
| POST | `/api/ykt/applogin/state` | 精确 | 2777 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2781 |
| POST | `/api/ykt/logout` | 精确 | 2789 |
| POST | `/api/ykt/refresh` | 精确 | 2799 |
| POST | `/api/ykt/checkin` | 精确 | 2804 |
| POST | `/api/ykt/checkin_all` | 精确 | 2866 |
| POST | `/api/ykt/mark` | 精确 | 2930 |
| POST | `/api/ykt/answer` | 精确 | 2946 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1873 |
| GET | `/api/cx/captcha/img` | 精确 | 1891 |
| GET | `/api/cx/im/session` | 精确 | 1908 |
| GET | `/api/cx/im/status` | 精确 | 1912 |
| GET | `/api/cx/state` | 精确 | 1916 |
| GET | `/api/cx/qr` | 精确 | 1920 |
| GET | `/api/cx/qr/img` | 精确 | 1944 |
| GET | `/api/cx/qr/poll` | 精确 | 1966 |
| GET | `/api/cx/courses` | 精确 | 1991 |
| GET | `/api/cx/face` | 精确 | 2087 |
| GET | `/api/cx/place/search` | 精确 | 2111 |
| GET | `/api/cx/place/suggest` | 精确 | 2130 |
| GET | `/api/cx/scan` | 精确 | 2149 |
| POST | `/api/cx/login` | 精确 | 2161 |
| POST | `/api/cx/logout` | 精确 | 2180 |
| POST | `/api/cx/im/reconnect` | 精确 | 2192 |
| POST | `/api/cx/scan` | 精确 | 2197 |
| POST | `/api/cx/sign` | 精确 | 2202 |
| POST | `/api/cx/face` | 精确 | 2368 |
| POST | `/api/cx/sign_all` | 精确 | 2390 |
| POST | `/api/cx/im/events` | 精确 | 2412 |
| POST | `/api/cx/captcha/verify` | 精确 | 2429 |
| POST | `/api/cx/chat/scan` | 精确 | 2446 |
| POST | `/api/cx/qr_image` | 精确 | 2478 |
| POST | `/api/cx/qr_parse` | 精确 | 2517 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
