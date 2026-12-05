# HFUTone v2.2.5 发布说明（versionCode 47）

## 本版重点

1. **修复安卓端按返回键卡在启动提示页问题**
   - 将启动阶段的「正在启动本地服务与界面…」改为原生 `FrameLayout` + 暖纸色遮罩层（`splashView`），不再通过 `web.loadDataWithBaseURL("about:blank", ...)` 往 `WebView` 历史栈写入启动页。
   - 本地页面首次加载完成及从错误页恢复时自动调用 `clearHistory()` 清理历史栈；`showBootErrorPage` 改用 `hfutone://boot-error/` 基地址以与本地应用页面彻底隔离。
   - `MainActivity.onBackPressed()` 新增 `canGoBackToLocalPage` 校验，仅允许回退本地 HTTP 服务页面；在主界面按系统返回键时直接调用 `moveTaskToBack(true)` 切入后台保活。

2. **修复安卓端冷启动/升级后偶现白屏问题（继承 2.2.4）**
   - 修复 `MainActivity.onResume()` 与授权回调在首屏加载完成前提前调用 `evaluateJavascript`、以及缺少 `127.0.0.1` 显式放行导致的竞态与渲染异常。
   - 升级异常处理为带完整堆栈与「重新加载」按钮的可视化错误页，并将异常自动写入 `crash.log`。
   - 加固 `KeepAliveService` 前台启动兜底；`copyWebAssets` 改用 `Sync` 彻底剔除旧构建残留临时文件。
   - 修复移动端 `app.js` 提前空打 `/api/state` 竞态及 `motion.js` 在老版本 WebView 上的 `:scope` 选择器与 `MutationObserver` 自触发问题。

3. **更新器、外校免教务与全链路通知（继承并完善 2.2.3）**
   - 自动更新检查在 `@main` 领先于 Release 附件（404）时自动探测并回退到已发布版本，避免报 `github: Not Found`。
   - 外校同学免登录合工大账号与教务即可直接畅用学习通/雨课堂/AI 随堂题。
   - Android 常驻胶囊、队列化上滑悬浮窗、高优系统横幅、权限诊断与一键测试完整就绪。
