# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 70 条：GET 32 / POST 38；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（27 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2147 |
| GET | `/api/ykt/*` | 前缀 | 2154 |
| GET | `/api/cx/*` | 前缀 | 2157 |
| GET | `/api/settings` | 精确 | 2160 |
| GET | `/api/update/check` | 精确 | 2163 |
| GET | `/api/diag/text` | 精确 | 2168 |
| GET | `/api/diag/export` | 精确 | 2179 |
| GET | `/api/autosign/state` | 精确 | 2193 |
| GET | `/api/live/state` | 精确 | 2196 |
| GET | `/api/live/ppt/ws` | 精确 | 2205 |
| GET | `/api/*` | 前缀 | 2208 |
| POST | `/api/ykt/*` | 前缀 | 2253 |
| POST | `/api/cx/*` | 前缀 | 2256 |
| POST | `/api/settings` | 精确 | 2261 |
| POST | `/api/autosign/trigger` | 精确 | 2266 |
| POST | `/api/autosign/test_webhook` | 精确 | 2272 |
| POST | `/api/autosign/clear` | 精确 | 2278 |
| POST | `/api/live/ppt/stop` | 精确 | 2283 |
| POST | `/api/live/ppt/start` | 精确 | 2290 |
| POST | `/api/client_log` | 精确 | 2328 |
| POST | `/api/diagnose` | 精确 | 2336 |
| POST | `/api/refresh` | 精确 | 2347 |
| POST | `/api/relogin` | 精确 | 2354 |
| POST | `/api/login` | 精确 | 2359 |
| POST | `/api/streams` | 精确 | 2388 |
| POST | `/api/play` | 精确 | 2397 |
| POST | `/api/close_players` | 精确 | 2471 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 1702 |
| GET | `/api/ykt/applogin/state` | 精确 | 1713 |
| GET | `/api/ykt/state` | 精确 | 1717 |
| GET | `/api/ykt/qrframe` | 精确 | 1725 |
| GET | `/api/ykt/img` | 精确 | 1730 |
| GET | `/api/ykt/profile` | 精确 | 1754 |
| GET | `/api/ykt/lessons` | 精确 | 1763 |
| GET | `/api/ykt/pres` | 精确 | 1772 |
| GET | `/api/ykt/preslist` | 精确 | 1795 |
| GET | `/api/ykt/questions` | 精确 | 1804 |
| POST | `/api/ykt/applogin/start` | 精确 | 1828 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 1841 |
| POST | `/api/ykt/applogin/callback` | 精确 | 1853 |
| POST | `/api/ykt/applogin/state` | 精确 | 1940 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 1944 |
| POST | `/api/ykt/logout` | 精确 | 1952 |
| POST | `/api/ykt/refresh` | 精确 | 1962 |
| POST | `/api/ykt/checkin` | 精确 | 1967 |
| POST | `/api/ykt/checkin_all` | 精确 | 2021 |
| POST | `/api/ykt/mark` | 精确 | 2075 |
| POST | `/api/ykt/answer` | 精确 | 2091 |

## 学习通（22 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1255 |
| GET | `/api/cx/captcha/img` | 精确 | 1273 |
| GET | `/api/cx/im/session` | 精确 | 1290 |
| GET | `/api/cx/im/status` | 精确 | 1294 |
| GET | `/api/cx/state` | 精确 | 1298 |
| GET | `/api/cx/qr` | 精确 | 1302 |
| GET | `/api/cx/qr/img` | 精确 | 1326 |
| GET | `/api/cx/qr/poll` | 精确 | 1348 |
| GET | `/api/cx/place/search` | 精确 | 1373 |
| GET | `/api/cx/place/suggest` | 精确 | 1393 |
| GET | `/api/cx/scan` | 精确 | 1411 |
| POST | `/api/cx/login` | 精确 | 1421 |
| POST | `/api/cx/logout` | 精确 | 1440 |
| POST | `/api/cx/im/reconnect` | 精确 | 1452 |
| POST | `/api/cx/scan` | 精确 | 1457 |
| POST | `/api/cx/sign` | 精确 | 1461 |
| POST | `/api/cx/sign_all` | 精确 | 1563 |
| POST | `/api/cx/im/events` | 精确 | 1575 |
| POST | `/api/cx/captcha/verify` | 精确 | 1592 |
| POST | `/api/cx/chat/scan` | 精确 | 1609 |
| POST | `/api/cx/qr_image` | 精确 | 1641 |
| POST | `/api/cx/qr_parse` | 精确 | 1680 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
