# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 78 条：GET 35 / POST 43；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（33 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2373 |
| GET | `/api/ykt/*` | 前缀 | 2380 |
| GET | `/api/cx/*` | 前缀 | 2383 |
| GET | `/api/settings` | 精确 | 2386 |
| GET | `/api/update/check` | 精确 | 2391 |
| GET | `/api/update/status` | 精确 | 2396 |
| GET | `/api/diag/text` | 精确 | 2399 |
| GET | `/api/diag/export` | 精确 | 2413 |
| GET | `/api/autosign/state` | 精确 | 2427 |
| GET | `/api/autosign/report` | 精确 | 2430 |
| GET | `/api/live/state` | 精确 | 2433 |
| GET | `/api/live/ppt/ws` | 精确 | 2442 |
| GET | `/api/*` | 前缀 | 2445 |
| POST | `/api/ykt/*` | 前缀 | 2502 |
| POST | `/api/cx/*` | 前缀 | 2505 |
| POST | `/api/settings` | 精确 | 2510 |
| POST | `/api/update/download` | 精确 | 2517 |
| POST | `/api/update/cancel` | 精确 | 2522 |
| POST | `/api/update/open` | 精确 | 2526 |
| POST | `/api/autosign/trigger` | 精确 | 2530 |
| POST | `/api/autosign/test_webhook` | 精确 | 2536 |
| POST | `/api/autosign/clear` | 精确 | 2542 |
| POST | `/api/autosign/report/save` | 精确 | 2547 |
| POST | `/api/live/ppt/stop` | 精确 | 2600 |
| POST | `/api/live/ppt/start` | 精确 | 2607 |
| POST | `/api/client_log` | 精确 | 2645 |
| POST | `/api/diagnose` | 精确 | 2653 |
| POST | `/api/refresh` | 精确 | 2664 |
| POST | `/api/relogin` | 精确 | 2671 |
| POST | `/api/login` | 精确 | 2676 |
| POST | `/api/streams` | 精确 | 2705 |
| POST | `/api/play` | 精确 | 2714 |
| POST | `/api/close_players` | 精确 | 2788 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 1928 |
| GET | `/api/ykt/applogin/state` | 精确 | 1939 |
| GET | `/api/ykt/state` | 精确 | 1943 |
| GET | `/api/ykt/qrframe` | 精确 | 1951 |
| GET | `/api/ykt/img` | 精确 | 1956 |
| GET | `/api/ykt/profile` | 精确 | 1980 |
| GET | `/api/ykt/lessons` | 精确 | 1989 |
| GET | `/api/ykt/pres` | 精确 | 1998 |
| GET | `/api/ykt/preslist` | 精确 | 2021 |
| GET | `/api/ykt/questions` | 精确 | 2030 |
| POST | `/api/ykt/applogin/start` | 精确 | 2054 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2067 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2079 |
| POST | `/api/ykt/applogin/state` | 精确 | 2166 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2170 |
| POST | `/api/ykt/logout` | 精确 | 2178 |
| POST | `/api/ykt/refresh` | 精确 | 2188 |
| POST | `/api/ykt/checkin` | 精确 | 2193 |
| POST | `/api/ykt/checkin_all` | 精确 | 2247 |
| POST | `/api/ykt/mark` | 精确 | 2301 |
| POST | `/api/ykt/answer` | 精确 | 2317 |

## 学习通（24 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1376 |
| GET | `/api/cx/captcha/img` | 精确 | 1394 |
| GET | `/api/cx/im/session` | 精确 | 1411 |
| GET | `/api/cx/im/status` | 精确 | 1415 |
| GET | `/api/cx/state` | 精确 | 1419 |
| GET | `/api/cx/qr` | 精确 | 1423 |
| GET | `/api/cx/qr/img` | 精确 | 1447 |
| GET | `/api/cx/qr/poll` | 精确 | 1469 |
| GET | `/api/cx/face` | 精确 | 1494 |
| GET | `/api/cx/place/search` | 精确 | 1518 |
| GET | `/api/cx/place/suggest` | 精确 | 1537 |
| GET | `/api/cx/scan` | 精确 | 1556 |
| POST | `/api/cx/login` | 精确 | 1568 |
| POST | `/api/cx/logout` | 精确 | 1587 |
| POST | `/api/cx/im/reconnect` | 精确 | 1599 |
| POST | `/api/cx/scan` | 精确 | 1604 |
| POST | `/api/cx/sign` | 精确 | 1609 |
| POST | `/api/cx/face` | 精确 | 1767 |
| POST | `/api/cx/sign_all` | 精确 | 1789 |
| POST | `/api/cx/im/events` | 精确 | 1801 |
| POST | `/api/cx/captcha/verify` | 精确 | 1818 |
| POST | `/api/cx/chat/scan` | 精确 | 1835 |
| POST | `/api/cx/qr_image` | 精确 | 1867 |
| POST | `/api/cx/qr_parse` | 精确 | 1906 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
