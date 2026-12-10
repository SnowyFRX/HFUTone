# HFUTone v2.3.5 发布说明（versionCode 53）

## 修复

1. **AI 配置无法保存**：第三方中转的模型名（如 `Share/DeepSeek V4.1 Flash`）不在内置「支持深度思考」白名单里，保存时被硬拦。现在改为：后端返回 `needConfirm`，前端弹一次确认，用户点「确定」后带 `forceThinking` 强制保存；点「取消」则不保存。
2. **错误提示不透传**：`/api/settings` 返回 400 时参数名写错（`status` 应为 `code`），导致前端只显示默认的「没能写入配置」。已修正，现在会显示后端返回的具体原因。
