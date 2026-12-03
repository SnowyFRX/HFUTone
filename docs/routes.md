# 路由表

> 由 `python tools/dump_routes.py` 从 `web/server.py` 扫出来，别手改。
> 改完接口重跑一次；`--check` 会在表过期时退出 1。

共 82 条：GET 37 / POST 45；
顶层是 `do_GET` / `do_POST`，另两组是转发到 `_ykt_*` / `_cx_*` 的子路由。

## 顶层（36 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/state` | 精确 | 2641 |
| GET | `/api/ykt/*` | 前缀 | 2648 |
| GET | `/api/cx/*` | 前缀 | 2651 |
| GET | `/api/jw/*` | 前缀 | 2654 |
| GET | `/api/settings` | 精确 | 2657 |
| GET | `/api/update/check` | 精确 | 2662 |
| GET | `/api/update/status` | 精确 | 2667 |
| GET | `/api/diag/text` | 精确 | 2670 |
| GET | `/api/diag/export` | 精确 | 2684 |
| GET | `/api/autosign/state` | 精确 | 2698 |
| GET | `/api/autosign/report` | 精确 | 2701 |
| GET | `/api/live/state` | 精确 | 2704 |
| GET | `/api/live/ppt/ws` | 精确 | 2713 |
| GET | `/api/*` | 前缀 | 2716 |
| POST | `/api/ykt/*` | 前缀 | 2773 |
| POST | `/api/cx/*` | 前缀 | 2776 |
| POST | `/api/jw/*` | 前缀 | 2779 |
| POST | `/api/settings` | 精确 | 2784 |
| POST | `/api/app/lifecycle` | 精确 | 2795 |
| POST | `/api/update/download` | 精确 | 2805 |
| POST | `/api/update/cancel` | 精确 | 2810 |
| POST | `/api/update/open` | 精确 | 2814 |
| POST | `/api/autosign/trigger` | 精确 | 2818 |
| POST | `/api/autosign/test_webhook` | 精确 | 2824 |
| POST | `/api/autosign/clear` | 精确 | 2830 |
| POST | `/api/autosign/report/save` | 精确 | 2835 |
| POST | `/api/live/ppt/stop` | 精确 | 2888 |
| POST | `/api/live/ppt/start` | 精确 | 2895 |
| POST | `/api/client_log` | 精确 | 2933 |
| POST | `/api/diagnose` | 精确 | 2941 |
| POST | `/api/refresh` | 精确 | 2952 |
| POST | `/api/relogin` | 精确 | 2959 |
| POST | `/api/login` | 精确 | 2964 |
| POST | `/api/streams` | 精确 | 2993 |
| POST | `/api/play` | 精确 | 3002 |
| POST | `/api/close_players` | 精确 | 3076 |

## 雨课堂（21 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/ykt/applogin/page` | 精确 | 2196 |
| GET | `/api/ykt/applogin/state` | 精确 | 2207 |
| GET | `/api/ykt/state` | 精确 | 2211 |
| GET | `/api/ykt/qrframe` | 精确 | 2219 |
| GET | `/api/ykt/img` | 精确 | 2224 |
| GET | `/api/ykt/profile` | 精确 | 2248 |
| GET | `/api/ykt/lessons` | 精确 | 2257 |
| GET | `/api/ykt/pres` | 精确 | 2266 |
| GET | `/api/ykt/preslist` | 精确 | 2289 |
| GET | `/api/ykt/questions` | 精确 | 2298 |
| POST | `/api/ykt/applogin/start` | 精确 | 2322 |
| POST | `/api/ykt/applogin/sendsms` | 精确 | 2335 |
| POST | `/api/ykt/applogin/callback` | 精确 | 2347 |
| POST | `/api/ykt/applogin/state` | 精确 | 2434 |
| POST | `/api/ykt/applogin/cancel` | 精确 | 2438 |
| POST | `/api/ykt/logout` | 精确 | 2446 |
| POST | `/api/ykt/refresh` | 精确 | 2456 |
| POST | `/api/ykt/checkin` | 精确 | 2461 |
| POST | `/api/ykt/checkin_all` | 精确 | 2515 |
| POST | `/api/ykt/mark` | 精确 | 2569 |
| POST | `/api/ykt/answer` | 精确 | 2585 |

## 学习通（25 条）

| 方法 | 路径 | 匹配 | server.py 行号 |
|---|---|---|---|
| GET | `/api/cx/captcha/start` | 精确 | 1613 |
| GET | `/api/cx/captcha/img` | 精确 | 1631 |
| GET | `/api/cx/im/session` | 精确 | 1648 |
| GET | `/api/cx/im/status` | 精确 | 1652 |
| GET | `/api/cx/state` | 精确 | 1656 |
| GET | `/api/cx/qr` | 精确 | 1660 |
| GET | `/api/cx/qr/img` | 精确 | 1684 |
| GET | `/api/cx/qr/poll` | 精确 | 1706 |
| GET | `/api/cx/courses` | 精确 | 1731 |
| GET | `/api/cx/face` | 精确 | 1762 |
| GET | `/api/cx/place/search` | 精确 | 1786 |
| GET | `/api/cx/place/suggest` | 精确 | 1805 |
| GET | `/api/cx/scan` | 精确 | 1824 |
| POST | `/api/cx/login` | 精确 | 1836 |
| POST | `/api/cx/logout` | 精确 | 1855 |
| POST | `/api/cx/im/reconnect` | 精确 | 1867 |
| POST | `/api/cx/scan` | 精确 | 1872 |
| POST | `/api/cx/sign` | 精确 | 1877 |
| POST | `/api/cx/face` | 精确 | 2035 |
| POST | `/api/cx/sign_all` | 精确 | 2057 |
| POST | `/api/cx/im/events` | 精确 | 2069 |
| POST | `/api/cx/captcha/verify` | 精确 | 2086 |
| POST | `/api/cx/chat/scan` | 精确 | 2103 |
| POST | `/api/cx/qr_image` | 精确 | 2135 |
| POST | `/api/cx/qr_parse` | 精确 | 2174 |

## 加接口的顺序

1. 业务逻辑放 `src/` 对应模块（`yktapi` / `cxapi` / `cxsign` / `autosign` …）；
2. 在正确的分发函数里加一条 `if path == ...:` + `self._json(...)`，
   **别写在 `/api/` 兜底分支后面**——那条会把后面的全部吃掉；
3. 前端在 `web/*.js` 里 `fetch`；
4. 重跑本脚本更新这张表。
