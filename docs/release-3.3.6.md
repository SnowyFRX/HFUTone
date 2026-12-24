# HFUTone 3.3.6

## 核心缺陷修复

- **学习通多账号帮签通知恢复**：修复 `web/server.py` 帮签工作线程调用未定义 `core.log` 导致的 `NameError`，帮签摘要日志与成功/失败/熔断守护通知恢复正常触发。
- **一键诊断报告签到历史恢复与脱敏补全**：修复 `src/diag.py` 读取 `cx-events.jsonl` 时的 `NameError` 与默认 160 字符行截断破坏 JSON 的问题（现可完整输出近 20 条签到记录），并将 `ykt-accounts.json` 纳入姓名脱敏名单。
- **配置导入与跨站拦截报错修复**：修复 `Handler._json(..., status=...)` 参数名错误，配置导入失败（400）与跨站拦截（403）正常返回 JSON 提示而不再异常断连。
- **轻量桌面壳修复与托盘对齐**：修复 `app_webview.pyw` 启动调用不存在 `yktcore.config_dir()` 的崩溃（改用 `yktcore.CONFIG_DIR`）；`app_qt.pyw` 与 `app_webview.pyw` 托盘守护判定同步纳入 `cxAutoQuiz`（仅开自动交随堂练习时同样最小化托盘保活）。

## 安全与边界加固

- **图片代理与 SSRF 防护**：`yktcore.fetch_bytes` 强制校验 `http(s)` 协议、限制单次读取上限（20MB），curl 路径补充 `--proto` / `--proto-redir` / `--max-filesize` 与 `--` 防参数注入；`/api/ykt/img` 与 `/api/ai/explain*` 统一接入图床白名单与严格 ICANN TLD 校验，封堵 `file://` 本地文件读取、十六进制 IPv4 与内网探测。
- **本地服务跨站与路径穿越防护**：`_origin_ok()` 拒绝 `Origin: null` 与 `Sec-Fetch-Site: cross-site` 并覆盖 `/api/live/ppt/ws` WebSocket 握手；`do_POST` 限制请求体上限（24MB，超限返回 413）；移除 `/api/cx/sign` 与 `/api/cx/qr_image` 的任意本机路径直读参数；雨课堂帮签 `accountId` 强制格式与槽位存在校验，损坏配置启动自动过滤。
- **Android WebView 来源校验**：`MainActivity.isLocalAppUrl` 改用 `Uri.parse` 严格校验 `scheme`、`host` 与 `authority`，拒绝反斜杠与 `userInfo` 绕过；`onPermissionRequest` 摄像头权限对非本地或空来源采用 fail-closed 拒绝。

## 使用体验与文档

- **精简软件内说明**：重构「说明」弹层，去除冗长底层实现细节，收敛为「核心板块 / 签到、随堂题与能力边界 / 后台保活与隐私」三段简洁易读的说明。
- **更新 README**：同步最新随堂练习 AI 作答、漫游 2 小时过滤、更新线路选择与桌面启动方式说明。

## 测试与回归

- `tests/test_routes_smoke.py`、`tests/test_diag.py`、`tests/test_yktpool.py` 新增全套安全与功能回归用例（CSRF / 413 / `file://` 与十六进制 IPv4 SSRF / WS Origin / 路径穿越 / 多账号帮签通知 / 完整 9 字段 JSONL 诊断解析与室友姓名脱敏）。
- `check_all.py` 41/41、`node --test` 12/12、路由表 137 条、命名检查 99 文件、前端静态自检与隐私发布检查全部通过。

## 产物清单

- **Android APK**：`HFUTone-3.3.6.apk`（V2 签名）
- **Windows 桌面端**：`HFUTone-3.3.6-win64.zip`（免安装绿色包，不含任何配置与凭据）
- **校验清单**：`SHA256SUMS.txt`（各产物 SHA-256 摘要）
