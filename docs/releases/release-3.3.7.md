# HFUTone 3.3.7

## 课堂互动提交错误码结构化

- **前后端契约化**：随堂练习 / 投票 / 问卷 / 主题讨论提交失败统一返回 `{"ok": false, "msg": 原文, "code": 机器码}`（`already_submitted`、`maybe_submitted`、`ended`、`not_started`、`invalid_param`、`unsupported`、`network`、`upstream_error`）；`web/cxinteract.js` 只按 `code` 分支，不再靠中文 `msg` 猜测是否锁定按钮。
- **推测性「已提交」不再直接写本地状态**：上游文案疑似已提交时先归为 `maybe_submitted`，经服务端详情接口确认 `active.answered is True` 后才升级为 `already_submitted` 并写入本地 `_submitted`；核实失败保持可重试并提示用户核实。网络超时、疑问句、处理中/频繁等文案不会误判为已提交。
- **提交锁外做二次核实**：`quiz_submit` 释放同活动提交锁后再请求详情核实，缩短锁持有时间。
- **已结束标记支持过期恢复**：本地 `_ended` 标记仅保留 30 分钟，避免上游文案误判或教师重新开放活动后永久压成已结束；写入时自动清理过期项。
- **状态接口严格校验**：`checkActiveStatus` 缺 `status`、非法 `status`、明确 `result == 0` 返回 `upstream_error`，不再把业务失败当已结束；未知 `result` 取值不拦截，由 `status` 字段决定状态。
- **自动交题与路由联动**：手动提交拿到 `already_submitted` / `ended` 时取消后台定时器；后台 worker 遇到 `already_submitted` 与 `ended` 静默跳过，不再误报自动交题失败。

## 发版脚本加固

- **版本与远端预检**：`tools/release.py` 校验 `build.gradle` / `web/version.json` 四项一致、版本文件已提交、本地 `HEAD` 已推送 `origin/main`、既有远端 tag 内 `version.json` 与目标版本一致；`--tag` 与当前版本不一致直接拒绝。
- **附件上传与 CDN 回读硬断言**：上传逐件校验 HTTP 2xx 与 `state == uploaded`，中断时清点残缺附件且不 purge；附件齐全后才 purge，并回读 `cdn.jsdelivr.net` 的 `@latest` / `@main` 裸 URL `version.json` 确认 version 与 code 一致（90 秒硬上限）。
- **历史版本补传模式**：新增 `--backfill --tag v旧版 --asset <文件>`，仅更新已有 Release 的附件，不改标题/正文/`latest`，不 purge、不回读 CDN；要求远端 tag 已存在且对应 Release 页面已存在。

## 测试与回归

- 新增 `tests/test_release.py`（14 个用例），覆盖 CDN 回读超时硬上限/逐请求预算/双 URL 必达、附件校验、上传状态校验、curl 兜底、版本一致性与 `--backfill` 参数校验。
- 扩充 `tests/test_cxinteract.py`、`tests/test_web.mjs`、`tests/test_routes_smoke.py`，覆盖错误码分类边界、`maybe_submitted` 核实升级、提交锁外核实、`_ended` TTL 过期恢复、`checkActiveStatus` 状态分支及前端按 `code` 锁定/恢复/竞态。
- `check_all.py` 42/42、`node --test` 13/13、路由表 137 条、命名检查 100 文件、前端静态自检全部通过。

## 产物清单

- **Android APK**：`HFUTone-3.3.7.apk`（V2 签名）
- **Windows 桌面端**：`HFUTone-3.3.7-win64.zip`（免安装绿色包，不含任何配置与凭据）
- **校验清单**：`SHA256SUMS.txt`（各产物 SHA-256 摘要）
