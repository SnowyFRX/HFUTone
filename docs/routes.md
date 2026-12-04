# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 88 条：GET 37 / POST 51；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（42 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2882 |
| GET | `/api/ykt/*` | 前缀 | 2889 |
| GET | `/api/cx/*` | 前缀 | 2892 |
| GET | `/api/jw/*` | 前缀 | 2895 |
| GET | `/api/settings` | 精确 | 2898 |
| GET | `/api/update/check` | 精确 | 2903 |
| GET | `/api/update/status` | 精确 | 2908 |
| GET | `/api/diag/text` | 精确 | 2911 |
| GET | `/api/diag/export` | 精确 | 2925 |
| GET | `/api/autosign/state` | 精确 | 2939 |
| GET | `/api/autosign/report` | 精确 | 2943 |
| GET | `/api/live/state` | 精确 | 2946 |
| GET | `/api/live/ppt/ws` | 精确 | 2955 |
| GET | `/api/*` | 前缀 | 2958 |
| POST | `/api/ykt/*` | 前缀 | 3015 |
| POST | `/api/cx/*` | 前缀 | 3018 |
| POST | `/api/jw/*` | 前缀 | 3021 |
| POST | `/api/settings` | 精确 | 3026 |
| POST | `/api/app/lifecycle` | 精确 | 3037 |
| POST | `/api/ai/cache` | 精确 | 3047 |
| POST | `/api/ai/models` | 精确 | 3071 |
| POST | `/api/ai/test` | 精确 | 3080 |
| POST | `/api/ai/explain` | 精确 | 3089 |
| POST | `/api/ai/explain_stream` | 精确 | 3098 |
| POST | `/api/update/download` | 精确 | 3130 |
| POST | `/api/update/cancel` | 精确 | 3135 |
| POST | `/api/update/open` | 精确 | 3139 |
| POST | `/api/autosign/backfill` | 精确 | 3143 |
| POST | `/api/autosign/trigger` | 精确 | 3176 |
| POST | `/api/autosign/test_webhook` | 精确 | 3182 |
| POST | `/api/autosign/clear` | 精确 | 3188 |
| POST | `/api/autosign/report/save` | 精确 | 3193 |
| POST | `/api/live/ppt/stop` | 精确 | 3246 |
| POST | `/api/live/ppt/start` | 精确 | 3253 |
| POST | `/api/client_log` | 精确 | 3291 |
| POST | `/api/diagnose` | 精确 | 3299 |
| POST | `/api/refresh` | 精确 | 3310 |
| POST | `/api/relogin` | 精确 | 3317 |
| POST | `/api/login` | 精确 | 3322 |
| POST | `/api/streams` | 精确 | 3351 |
| POST | `/api/play` | 精确 | 3360 |
| POST | `/api/close_players` | 精确 | 3434 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2418 |
| GET | `/api/ykt/applogin/state` | 精确 | 2429 |
| GET | `/api/ykt/state` | 精确 | 2433 |
| GET | `/api/ykt/qrframe` | 精确 | 2441 |
| GET | `/api/ykt/img` | 精确 | 2446 |
| GET | `/api/ykt/profile` | 精确 | 2470 |
| GET | `/api/ykt/lessons` | 精确 | 2479 |
| GET | `/api/ykt/pres` | 精确 | 2488 |
| GET | `/api/ykt/preslist` | 精确 | 2511 |
| GET | `/api/ykt/questions` | 精确 | 2520 |
| POST | `/api/ykt/applogin/start` | 精确 | 2544 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2557 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2569 |
| POST | `/api/ykt/applogin/state` | 精确 | 2656 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2660 |
| POST | `/api/ykt/logout` | 精确 | 2668 |
| POST | `/api/ykt/refresh` | 精确 | 2678 |
| POST | `/api/ykt/checkin` | 精确 | 2683 |
| POST | `/api/ykt/checkin_all` | 精确 | 2745 |
| POST | `/api/ykt/mark` | 精确 | 2809 |
| POST | `/api/ykt/answer` | 精确 | 2825 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1784 |
| GET | `/api/cx/captcha/img` | 精确 | 1802 |
| GET | `/api/cx/im/session` | 精确 | 1819 |
| GET | `/api/cx/im/status` | 精确 | 1823 |
| GET | `/api/cx/state` | 精确 | 1827 |
| GET | `/api/cx/qr` | 精确 | 1831 |
| GET | `/api/cx/qr/img` | 精确 | 1855 |
| GET | `/api/cx/qr/poll` | 精确 | 1877 |
| GET | `/api/cx/courses` | 精确 | 1902 |
| GET | `/api/cx/face` | 精确 | 1966 |
| GET | `/api/cx/place/search` | 精确 | 1990 |
| GET | `/api/cx/place/suggest` | 精确 | 2009 |
| GET | `/api/cx/scan` | 精确 | 2028 |
| POST | `/api/cx/login` | 精确 | 2040 |
| POST | `/api/cx/logout` | 精确 | 2059 |
| POST | `/api/cx/im/reconnect` | 精确 | 2071 |
| POST | `/api/cx/scan` | 精确 | 2076 |
| POST | `/api/cx/sign` | 精确 | 2081 |
| POST | `/api/cx/face` | 精确 | 2247 |
| POST | `/api/cx/sign_all` | 精确 | 2269 |
| POST | `/api/cx/im/events` | 精确 | 2291 |
| POST | `/api/cx/captcha/verify` | 精确 | 2308 |
| POST | `/api/cx/chat/scan` | 精确 | 2325 |
| POST | `/api/cx/qr_image` | 精确 | 2357 |
| POST | `/api/cx/qr_parse` | 精确 | 2396 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
