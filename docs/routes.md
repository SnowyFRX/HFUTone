# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 88 条：GET 37 / POST 51；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（42 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2848 |
| GET | `/api/ykt/*` | 前缀 | 2855 |
| GET | `/api/cx/*` | 前缀 | 2858 |
| GET | `/api/jw/*` | 前缀 | 2861 |
| GET | `/api/settings` | 精确 | 2864 |
| GET | `/api/update/check` | 精确 | 2869 |
| GET | `/api/update/status` | 精确 | 2874 |
| GET | `/api/diag/text` | 精确 | 2877 |
| GET | `/api/diag/export` | 精确 | 2891 |
| GET | `/api/autosign/state` | 精确 | 2905 |
| GET | `/api/autosign/report` | 精确 | 2909 |
| GET | `/api/live/state` | 精确 | 2912 |
| GET | `/api/live/ppt/ws` | 精确 | 2921 |
| GET | `/api/*` | 前缀 | 2924 |
| POST | `/api/ykt/*` | 前缀 | 2981 |
| POST | `/api/cx/*` | 前缀 | 2984 |
| POST | `/api/jw/*` | 前缀 | 2987 |
| POST | `/api/settings` | 精确 | 2992 |
| POST | `/api/app/lifecycle` | 精确 | 3003 |
| POST | `/api/ai/cache` | 精确 | 3013 |
| POST | `/api/ai/models` | 精确 | 3037 |
| POST | `/api/ai/test` | 精确 | 3046 |
| POST | `/api/ai/explain` | 精确 | 3055 |
| POST | `/api/ai/explain_stream` | 精确 | 3064 |
| POST | `/api/update/download` | 精确 | 3096 |
| POST | `/api/update/cancel` | 精确 | 3101 |
| POST | `/api/update/open` | 精确 | 3105 |
| POST | `/api/autosign/backfill` | 精确 | 3109 |
| POST | `/api/autosign/trigger` | 精确 | 3142 |
| POST | `/api/autosign/test_webhook` | 精确 | 3148 |
| POST | `/api/autosign/clear` | 精确 | 3154 |
| POST | `/api/autosign/report/save` | 精确 | 3159 |
| POST | `/api/live/ppt/stop` | 精确 | 3212 |
| POST | `/api/live/ppt/start` | 精确 | 3219 |
| POST | `/api/client_log` | 精确 | 3257 |
| POST | `/api/diagnose` | 精确 | 3265 |
| POST | `/api/refresh` | 精确 | 3276 |
| POST | `/api/relogin` | 精确 | 3283 |
| POST | `/api/login` | 精确 | 3288 |
| POST | `/api/streams` | 精确 | 3317 |
| POST | `/api/play` | 精确 | 3326 |
| POST | `/api/close_players` | 精确 | 3400 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2385 |
| GET | `/api/ykt/applogin/state` | 精确 | 2396 |
| GET | `/api/ykt/state` | 精确 | 2400 |
| GET | `/api/ykt/qrframe` | 精确 | 2408 |
| GET | `/api/ykt/img` | 精确 | 2413 |
| GET | `/api/ykt/profile` | 精确 | 2437 |
| GET | `/api/ykt/lessons` | 精确 | 2446 |
| GET | `/api/ykt/pres` | 精确 | 2455 |
| GET | `/api/ykt/preslist` | 精确 | 2478 |
| GET | `/api/ykt/questions` | 精确 | 2487 |
| POST | `/api/ykt/applogin/start` | 精确 | 2511 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2524 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2536 |
| POST | `/api/ykt/applogin/state` | 精确 | 2623 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2627 |
| POST | `/api/ykt/logout` | 精确 | 2635 |
| POST | `/api/ykt/refresh` | 精确 | 2645 |
| POST | `/api/ykt/checkin` | 精确 | 2650 |
| POST | `/api/ykt/checkin_all` | 精确 | 2712 |
| POST | `/api/ykt/mark` | 精确 | 2776 |
| POST | `/api/ykt/answer` | 精确 | 2792 |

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
| GET | `/api/cx/face` | 精确 | 1933 |
| GET | `/api/cx/place/search` | 精确 | 1957 |
| GET | `/api/cx/place/suggest` | 精确 | 1976 |
| GET | `/api/cx/scan` | 精确 | 1995 |
| POST | `/api/cx/login` | 精确 | 2007 |
| POST | `/api/cx/logout` | 精确 | 2026 |
| POST | `/api/cx/im/reconnect` | 精确 | 2038 |
| POST | `/api/cx/scan` | 精确 | 2043 |
| POST | `/api/cx/sign` | 精确 | 2048 |
| POST | `/api/cx/face` | 精确 | 2214 |
| POST | `/api/cx/sign_all` | 精确 | 2236 |
| POST | `/api/cx/im/events` | 精确 | 2258 |
| POST | `/api/cx/captcha/verify` | 精确 | 2275 |
| POST | `/api/cx/chat/scan` | 精确 | 2292 |
| POST | `/api/cx/qr_image` | 精确 | 2324 |
| POST | `/api/cx/qr_parse` | 精确 | 2363 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
