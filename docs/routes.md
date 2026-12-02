# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 72 条：GET 33 / POST 39；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（27 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2320 |
| GET | `/api/ykt/*` | 前缀 | 2327 |
| GET | `/api/cx/*` | 前缀 | 2330 |
| GET | `/api/settings` | 精确 | 2333 |
| GET | `/api/update/check` | 精确 | 2336 |
| GET | `/api/diag/text` | 精确 | 2341 |
| GET | `/api/diag/export` | 精确 | 2354 |
| GET | `/api/autosign/state` | 精确 | 2368 |
| GET | `/api/live/state` | 精确 | 2371 |
| GET | `/api/live/ppt/ws` | 精确 | 2380 |
| GET | `/api/*` | 前缀 | 2383 |
| POST | `/api/ykt/*` | 前缀 | 2440 |
| POST | `/api/cx/*` | 前缀 | 2443 |
| POST | `/api/settings` | 精确 | 2448 |
| POST | `/api/autosign/trigger` | 精确 | 2455 |
| POST | `/api/autosign/test_webhook` | 精确 | 2461 |
| POST | `/api/autosign/clear` | 精确 | 2467 |
| POST | `/api/live/ppt/stop` | 精确 | 2472 |
| POST | `/api/live/ppt/start` | 精确 | 2479 |
| POST | `/api/client_log` | 精确 | 2517 |
| POST | `/api/diagnose` | 精确 | 2525 |
| POST | `/api/refresh` | 精确 | 2536 |
| POST | `/api/relogin` | 精确 | 2543 |
| POST | `/api/login` | 精确 | 2548 |
| POST | `/api/streams` | 精确 | 2577 |
| POST | `/api/play` | 精确 | 2586 |
| POST | `/api/close_players` | 精确 | 2660 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 1875 |
| GET | `/api/ykt/applogin/state` | 精确 | 1886 |
| GET | `/api/ykt/state` | 精确 | 1890 |
| GET | `/api/ykt/qrframe` | 精确 | 1898 |
| GET | `/api/ykt/img` | 精确 | 1903 |
| GET | `/api/ykt/profile` | 精确 | 1927 |
| GET | `/api/ykt/lessons` | 精确 | 1936 |
| GET | `/api/ykt/pres` | 精确 | 1945 |
| GET | `/api/ykt/preslist` | 精确 | 1968 |
| GET | `/api/ykt/questions` | 精确 | 1977 |
| POST | `/api/ykt/applogin/start` | 精确 | 2001 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2014 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2026 |
| POST | `/api/ykt/applogin/state` | 精确 | 2113 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2117 |
| POST | `/api/ykt/logout` | 精确 | 2125 |
| POST | `/api/ykt/refresh` | 精确 | 2135 |
| POST | `/api/ykt/checkin` | 精确 | 2140 |
| POST | `/api/ykt/checkin_all` | 精确 | 2194 |
| POST | `/api/ykt/mark` | 精确 | 2248 |
| POST | `/api/ykt/answer` | 精确 | 2264 |

## 学习通（24 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1327 |
| GET | `/api/cx/captcha/img` | 精确 | 1345 |
| GET | `/api/cx/im/session` | 精确 | 1362 |
| GET | `/api/cx/im/status` | 精确 | 1366 |
| GET | `/api/cx/state` | 精确 | 1370 |
| GET | `/api/cx/qr` | 精确 | 1374 |
| GET | `/api/cx/qr/img` | 精确 | 1398 |
| GET | `/api/cx/qr/poll` | 精确 | 1420 |
| GET | `/api/cx/face` | 精确 | 1445 |
| GET | `/api/cx/place/search` | 精确 | 1469 |
| GET | `/api/cx/place/suggest` | 精确 | 1486 |
| GET | `/api/cx/scan` | 精确 | 1504 |
| POST | `/api/cx/login` | 精确 | 1516 |
| POST | `/api/cx/logout` | 精确 | 1535 |
| POST | `/api/cx/im/reconnect` | 精确 | 1547 |
| POST | `/api/cx/scan` | 精确 | 1552 |
| POST | `/api/cx/sign` | 精确 | 1556 |
| POST | `/api/cx/face` | 精确 | 1714 |
| POST | `/api/cx/sign_all` | 精确 | 1736 |
| POST | `/api/cx/im/events` | 精确 | 1748 |
| POST | `/api/cx/captcha/verify` | 精确 | 1765 |
| POST | `/api/cx/chat/scan` | 精确 | 1782 |
| POST | `/api/cx/qr_image` | 精确 | 1814 |
| POST | `/api/cx/qr_parse` | 精确 | 1853 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
