# HFUTone 3.3.1

## 双校模式（合工大 / 安徽大学 / 免教务）

- **学校切换与能力隔离**：设置页「通用」新增所属学校选择（合肥工业大学 / 安徽大学 / 免教务模式），也可在教务空态卡直接切换；`/api/jw/school` 即时生效，两校教务凭据（`jw-creds.json` / `jw-creds-ahu.json`）、课表缓存（`jw-cache.json` / `jw-cache-ahu.json`）与培养方案缓存完全隔离，切换学校时重置内存状态，避免跨校串号。
- **按校能力开关**：合工大保留教室直播、直播截码、教务通知、WebVPN 与 UniApp 兜底；安大开放教务（课表/考试/培养方案/学籍）与校园卡板块，隐藏直播与通知；免教务模式仅保留雨课堂 / 学习通课堂签到与守护。前端统一读取 `/api/jw/state` 的 `capabilities` 驱动按钮、底部导航与空态文案。
- **后台保活按校短路**：`autosign.py` 非合工大模式不再匹配直播教室，免教务模式教务保活直接跳过，仅合工大使用 CAS TGC / UniApp 兜底；WebVPN 探测与切换在非合工大模式恒为直连。

## 安大教务（jw.ahu.edu.cn）

- **本站账号登录**：`/student/login` 建会话 → `/student/login-salt` 取盐 → `SHA1(salt-password)` 提交 → `/student/home` 复核会话；登录前若教务要求滑块，本地识别后自动重试，识别不可信则不硬提交并提示人工处理。
- **本地滑块识别**（`src/jwcaptcha.py`）：纯标准库 PNG 解码（严格 CRC 与 IEND 校验、尺寸与解压上限防 OOM），以 α 混白模型做逐像素拟合 + 缺口白色描边双线索交叉验证，numpy / 纯 Python 双实现，残差或分离度不足直接换图。
- **课表 / 考试 / 学籍**：解析 EAMS `get-data` 的排课文本为统一课程块，支持 `1~8周(单)`、`1~8双周`、`2~6(单)周` 等单双周写法；解析无表头考试表与学籍页；学期列表与开学日从课表页内嵌变量还原，缺失时用 `currentWeek` 反推第 1 周周一。

## 安大校园卡（一卡通）

- **独立校园卡板块**：新增 `/api/card/state|overview|records|login|logout`，仅安大模式开放；`src/ycard.py` 走智慧安大 CAS（金智 `strEnc` DES）→ oauth token → `Synjones-Auth: bearer`，支持余额、多账户、本月收支汇总、账单流水分页与支出/入账筛选。
- **凭据与令牌管理**：校园卡密码单独保存为 `card-creds.json`（DPAPI），token 缓存 `ycard.json`；token 过期自动用本地凭据重登并重试一次；切换学号时不会复用旧学号密码。

## 安卓首次启动引导与权限桥

- **7 步全屏引导**（仅 Android，桌面端零执行）：选校 → 教务/校园卡绑定 → 课堂绑定 → 提醒与通知设置 → 权限与保活 → AI 与 Webhook → 完成；老用户（`hasExistingData` 或 `onboarding.done`）自动跳过，设置页「通用」提供「重新运行首次启动引导」。
- **原生权限桥**：`HFUTAndroid.getPermissionState()` / `maybePromptBatteryWhitelist()` 对接电池优化、自启动、悬浮窗与通知权限；电池白名单弹窗改由引导流程按需触发，避免启动即弹。
- **全新安装判定修复**：`_has_existing_user_data()` 不再把只有 `device_uuid` 的 `ykt.json` 当作老用户数据，保证新装首次进入引导。

## 公告与统计（服务端控制台）

- **双校遥测**：`/api/v1/telemetry/ping` 新增 `jw_school` 字段，`login_sig` 纳入学校模式，切校后自动补报一次；服务端 `users/devices/daily_active/daily_devices` 幂等补列 `jw_school`，看板新增学校模式分布、合工大/安大教务模块绑定率、每日明细与 CSV 列。
- **公告定向**：公告 `schools` 字段支持按学校筛选（`hfut` / `ahu` / `none`，空列表表示全校），客户端按当前学校过滤；控制台公告表单新增「目标学校」多选与预计触达估算。
- **控制台自动刷新**：开发者控制台每 30 秒静默刷新公告与统计，切回标签页即时刷新，公告表单编辑中不打断输入。

## 产物清单
- **Android APK**：`HFUTone-3.3.1.apk`（V2 签名）
- **Windows 桌面端**：`HFUTone-3.3.1-win64.zip`（免安装绿色包，不含任何配置与凭据）
- **校验清单**：`SHA256SUMS.txt`（各产物 SHA-256 摘要）
