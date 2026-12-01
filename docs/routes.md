# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 72 条：GET 33 / POST 39；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（27 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2312 |
| GET | `/api/ykt/*` | 前缀 | 2319 |
| GET | `/api/cx/*` | 前缀 | 2322 |
| GET | `/api/settings` | 精确 | 2325 |
| GET | `/api/update/check` | 精确 | 2328 |
| GET | `/api/diag/text` | 精确 | 2333 |
| GET | `/api/diag/export` | 精确 | 2344 |
| GET | `/api/autosign/state` | 精确 | 2358 |
| GET | `/api/live/state` | 精确 | 2361 |
| GET | `/api/live/ppt/ws` | 精确 | 2370 |
| GET | `/api/*` | 前缀 | 2373 |
| POST | `/api/ykt/*` | 前缀 | 2430 |
| POST | `/api/cx/*` | 前缀 | 2433 |
| POST | `/api/settings` | 精确 | 2438 |
| POST | `/api/autosign/trigger` | 精确 | 2445 |
| POST | `/api/autosign/test_webhook` | 精确 | 2451 |
| POST | `/api/autosign/clear` | 精确 | 2457 |
| POST | `/api/live/ppt/stop` | 精确 | 2462 |
| POST | `/api/live/ppt/start` | 精确 | 2469 |
| POST | `/api/client_log` | 精确 | 2507 |
| POST | `/api/diagnose` | 精确 | 2515 |
| POST | `/api/refresh` | 精确 | 2526 |
| POST | `/api/relogin` | 精确 | 2533 |
| POST | `/api/login` | 精确 | 2538 |
| POST | `/api/streams` | 精确 | 2567 |
| POST | `/api/play` | 精确 | 2576 |
| POST | `/api/close_players` | 精确 | 2650 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 1867 |
| GET | `/api/ykt/applogin/state` | 精确 | 1878 |
| GET | `/api/ykt/state` | 精确 | 1882 |
| GET | `/api/ykt/qrframe` | 精确 | 1890 |
| GET | `/api/ykt/img` | 精确 | 1895 |
| GET | `/api/ykt/profile` | 精确 | 1919 |
| GET | `/api/ykt/lessons` | 精确 | 1928 |
| GET | `/api/ykt/pres` | 精确 | 1937 |
| GET | `/api/ykt/preslist` | 精确 | 1960 |
| GET | `/api/ykt/questions` | 精确 | 1969 |
| POST | `/api/ykt/applogin/start` | 精确 | 1993 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2006 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2018 |
| POST | `/api/ykt/applogin/state` | 精确 | 2105 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2109 |
| POST | `/api/ykt/logout` | 精确 | 2117 |
| POST | `/api/ykt/refresh` | 精确 | 2127 |
| POST | `/api/ykt/checkin` | 精确 | 2132 |
| POST | `/api/ykt/checkin_all` | 精确 | 2186 |
| POST | `/api/ykt/mark` | 精确 | 2240 |
| POST | `/api/ykt/answer` | 精确 | 2256 |

## 学习通（24 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1320 |
| GET | `/api/cx/captcha/img` | 精确 | 1338 |
| GET | `/api/cx/im/session` | 精确 | 1355 |
| GET | `/api/cx/im/status` | 精确 | 1359 |
| GET | `/api/cx/state` | 精确 | 1363 |
| GET | `/api/cx/qr` | 精确 | 1367 |
| GET | `/api/cx/qr/img` | 精确 | 1391 |
| GET | `/api/cx/qr/poll` | 精确 | 1413 |
| GET | `/api/cx/face` | 精确 | 1438 |
| GET | `/api/cx/place/search` | 精确 | 1462 |
| GET | `/api/cx/place/suggest` | 精确 | 1482 |
| GET | `/api/cx/scan` | 精确 | 1500 |
| POST | `/api/cx/login` | 精确 | 1510 |
| POST | `/api/cx/logout` | 精确 | 1529 |
| POST | `/api/cx/im/reconnect` | 精确 | 1541 |
| POST | `/api/cx/scan` | 精确 | 1546 |
| POST | `/api/cx/sign` | 精确 | 1550 |
| POST | `/api/cx/face` | 精确 | 1706 |
| POST | `/api/cx/sign_all` | 精确 | 1728 |
| POST | `/api/cx/im/events` | 精确 | 1740 |
| POST | `/api/cx/captcha/verify` | 精确 | 1757 |
| POST | `/api/cx/chat/scan` | 精确 | 1774 |
| POST | `/api/cx/qr_image` | 精确 | 1806 |
| POST | `/api/cx/qr_parse` | 精确 | 1845 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
