# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 80 条：GET 36 / POST 44；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（34 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2525 |
| GET | `/api/ykt/*` | 前缀 | 2532 |
| GET | `/api/cx/*` | 前缀 | 2535 |
| GET | `/api/settings` | 精确 | 2538 |
| GET | `/api/update/check` | 精确 | 2543 |
| GET | `/api/update/status` | 精确 | 2548 |
| GET | `/api/diag/text` | 精确 | 2551 |
| GET | `/api/diag/export` | 精确 | 2565 |
| GET | `/api/autosign/state` | 精确 | 2579 |
| GET | `/api/autosign/report` | 精确 | 2582 |
| GET | `/api/live/state` | 精确 | 2585 |
| GET | `/api/live/ppt/ws` | 精确 | 2594 |
| GET | `/api/*` | 前缀 | 2597 |
| POST | `/api/ykt/*` | 前缀 | 2654 |
| POST | `/api/cx/*` | 前缀 | 2657 |
| POST | `/api/settings` | 精确 | 2662 |
| POST | `/api/app/lifecycle` | 精确 | 2673 |
| POST | `/api/update/download` | 精确 | 2683 |
| POST | `/api/update/cancel` | 精确 | 2688 |
| POST | `/api/update/open` | 精确 | 2692 |
| POST | `/api/autosign/trigger` | 精确 | 2696 |
| POST | `/api/autosign/test_webhook` | 精确 | 2702 |
| POST | `/api/autosign/clear` | 精确 | 2708 |
| POST | `/api/autosign/report/save` | 精确 | 2713 |
| POST | `/api/live/ppt/stop` | 精确 | 2766 |
| POST | `/api/live/ppt/start` | 精确 | 2773 |
| POST | `/api/client_log` | 精确 | 2811 |
| POST | `/api/diagnose` | 精确 | 2819 |
| POST | `/api/refresh` | 精确 | 2830 |
| POST | `/api/relogin` | 精确 | 2837 |
| POST | `/api/login` | 精确 | 2842 |
| POST | `/api/streams` | 精确 | 2871 |
| POST | `/api/play` | 精确 | 2880 |
| POST | `/api/close_players` | 精确 | 2954 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2080 |
| GET | `/api/ykt/applogin/state` | 精确 | 2091 |
| GET | `/api/ykt/state` | 精确 | 2095 |
| GET | `/api/ykt/qrframe` | 精确 | 2103 |
| GET | `/api/ykt/img` | 精确 | 2108 |
| GET | `/api/ykt/profile` | 精确 | 2132 |
| GET | `/api/ykt/lessons` | 精确 | 2141 |
| GET | `/api/ykt/pres` | 精确 | 2150 |
| GET | `/api/ykt/preslist` | 精确 | 2173 |
| GET | `/api/ykt/questions` | 精确 | 2182 |
| POST | `/api/ykt/applogin/start` | 精确 | 2206 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2219 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2231 |
| POST | `/api/ykt/applogin/state` | 精确 | 2318 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2322 |
| POST | `/api/ykt/logout` | 精确 | 2330 |
| POST | `/api/ykt/refresh` | 精确 | 2340 |
| POST | `/api/ykt/checkin` | 精确 | 2345 |
| POST | `/api/ykt/checkin_all` | 精确 | 2399 |
| POST | `/api/ykt/mark` | 精确 | 2453 |
| POST | `/api/ykt/answer` | 精确 | 2469 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1497 |
| GET | `/api/cx/captcha/img` | 精确 | 1515 |
| GET | `/api/cx/im/session` | 精确 | 1532 |
| GET | `/api/cx/im/status` | 精确 | 1536 |
| GET | `/api/cx/state` | 精确 | 1540 |
| GET | `/api/cx/qr` | 精确 | 1544 |
| GET | `/api/cx/qr/img` | 精确 | 1568 |
| GET | `/api/cx/qr/poll` | 精确 | 1590 |
| GET | `/api/cx/courses` | 精确 | 1615 |
| GET | `/api/cx/face` | 精确 | 1646 |
| GET | `/api/cx/place/search` | 精确 | 1670 |
| GET | `/api/cx/place/suggest` | 精确 | 1689 |
| GET | `/api/cx/scan` | 精确 | 1708 |
| POST | `/api/cx/login` | 精确 | 1720 |
| POST | `/api/cx/logout` | 精确 | 1739 |
| POST | `/api/cx/im/reconnect` | 精确 | 1751 |
| POST | `/api/cx/scan` | 精确 | 1756 |
| POST | `/api/cx/sign` | 精确 | 1761 |
| POST | `/api/cx/face` | 精确 | 1919 |
| POST | `/api/cx/sign_all` | 精确 | 1941 |
| POST | `/api/cx/im/events` | 精确 | 1953 |
| POST | `/api/cx/captcha/verify` | 精确 | 1970 |
| POST | `/api/cx/chat/scan` | 精确 | 1987 |
| POST | `/api/cx/qr_image` | 精确 | 2019 |
| POST | `/api/cx/qr_parse` | 精确 | 2058 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
