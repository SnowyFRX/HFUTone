# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 72 条：GET 33 / POST 39；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（27 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2269 |
| GET | `/api/ykt/*` | 前缀 | 2276 |
| GET | `/api/cx/*` | 前缀 | 2279 |
| GET | `/api/settings` | 精确 | 2282 |
| GET | `/api/update/check` | 精确 | 2285 |
| GET | `/api/diag/text` | 精确 | 2290 |
| GET | `/api/diag/export` | 精确 | 2301 |
| GET | `/api/autosign/state` | 精确 | 2315 |
| GET | `/api/live/state` | 精确 | 2318 |
| GET | `/api/live/ppt/ws` | 精确 | 2327 |
| GET | `/api/*` | 前缀 | 2330 |
| POST | `/api/ykt/*` | 前缀 | 2387 |
| POST | `/api/cx/*` | 前缀 | 2390 |
| POST | `/api/settings` | 精确 | 2395 |
| POST | `/api/autosign/trigger` | 精确 | 2400 |
| POST | `/api/autosign/test_webhook` | 精确 | 2406 |
| POST | `/api/autosign/clear` | 精确 | 2412 |
| POST | `/api/live/ppt/stop` | 精确 | 2417 |
| POST | `/api/live/ppt/start` | 精确 | 2424 |
| POST | `/api/client_log` | 精确 | 2462 |
| POST | `/api/diagnose` | 精确 | 2470 |
| POST | `/api/refresh` | 精确 | 2481 |
| POST | `/api/relogin` | 精确 | 2488 |
| POST | `/api/login` | 精确 | 2493 |
| POST | `/api/streams` | 精确 | 2522 |
| POST | `/api/play` | 精确 | 2531 |
| POST | `/api/close_players` | 精确 | 2605 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 1824 |
| GET | `/api/ykt/applogin/state` | 精确 | 1835 |
| GET | `/api/ykt/state` | 精确 | 1839 |
| GET | `/api/ykt/qrframe` | 精确 | 1847 |
| GET | `/api/ykt/img` | 精确 | 1852 |
| GET | `/api/ykt/profile` | 精确 | 1876 |
| GET | `/api/ykt/lessons` | 精确 | 1885 |
| GET | `/api/ykt/pres` | 精确 | 1894 |
| GET | `/api/ykt/preslist` | 精确 | 1917 |
| GET | `/api/ykt/questions` | 精确 | 1926 |
| POST | `/api/ykt/applogin/start` | 精确 | 1950 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 1963 |
| POST | `/api/ykt/applogin/callback` | 精确 | 1975 |
| POST | `/api/ykt/applogin/state` | 精确 | 2062 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2066 |
| POST | `/api/ykt/logout` | 精确 | 2074 |
| POST | `/api/ykt/refresh` | 精确 | 2084 |
| POST | `/api/ykt/checkin` | 精确 | 2089 |
| POST | `/api/ykt/checkin_all` | 精确 | 2143 |
| POST | `/api/ykt/mark` | 精确 | 2197 |
| POST | `/api/ykt/answer` | 精确 | 2213 |

## 学习通（24 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1277 |
| GET | `/api/cx/captcha/img` | 精确 | 1295 |
| GET | `/api/cx/im/session` | 精确 | 1312 |
| GET | `/api/cx/im/status` | 精确 | 1316 |
| GET | `/api/cx/state` | 精确 | 1320 |
| GET | `/api/cx/qr` | 精确 | 1324 |
| GET | `/api/cx/qr/img` | 精确 | 1348 |
| GET | `/api/cx/qr/poll` | 精确 | 1370 |
| GET | `/api/cx/face` | 精确 | 1395 |
| GET | `/api/cx/place/search` | 精确 | 1419 |
| GET | `/api/cx/place/suggest` | 精确 | 1439 |
| GET | `/api/cx/scan` | 精确 | 1457 |
| POST | `/api/cx/login` | 精确 | 1467 |
| POST | `/api/cx/logout` | 精确 | 1486 |
| POST | `/api/cx/im/reconnect` | 精确 | 1498 |
| POST | `/api/cx/scan` | 精确 | 1503 |
| POST | `/api/cx/sign` | 精确 | 1507 |
| POST | `/api/cx/face` | 精确 | 1663 |
| POST | `/api/cx/sign_all` | 精确 | 1685 |
| POST | `/api/cx/im/events` | 精确 | 1697 |
| POST | `/api/cx/captcha/verify` | 精确 | 1714 |
| POST | `/api/cx/chat/scan` | 精确 | 1731 |
| POST | `/api/cx/qr_image` | 精确 | 1763 |
| POST | `/api/cx/qr_parse` | 精确 | 1802 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
