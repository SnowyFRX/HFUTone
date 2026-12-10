# HFUTone 安卓端 UI 优化方案（代码层面）

> 评审范围：`android/app/src/main/**`（原生层）+ `web/mobile.css`、`web/mobile.js`、`web/index.html` 的安卓分支（WebView 层）。
> 方法：读代码定位到文件行号，再用安卓 UA 把页面真跑起来截图复核（390×844、360×780、844×390 横屏、1024×768 平板）。
> 说明：headless Chrome 窗口宽度下限是 500px，390/360 是用 iframe 精确模拟的视口；**竖屏没有横向溢出**（我最初怀疑的"右侧被裁"是截图假象，已排除）。

## 一、总体判断

竖屏手机（360–412px）下安卓端**做得不错**：单列文档流、课程行升级成暖白卡片、弹层贴边、设置面板干净。真正的问题集中在三处：

1. **只有竖屏能用**——横屏、平板、折叠屏展开态布局直接失效，主功能（签到）看不见。
2. **最关键的"未签到"信号在安卓端被 CSS 隐藏了**。
3. **原生层（通知/悬浮窗/启动页）还是"能用就行"的阶段**：系统图标当小图标、展开态复用折叠布局、颜色硬编码三处、导航栏图标看不清。

## 二、问题清单

### P0 · 阻断级

| # | 问题 | 位置 | 实测 |
| --- | --- | --- | --- |
| 1 | **横屏/平板布局失效**。全部窄屏骨架挂在 `@media (max-width: 820px)` 上，而 `.is-android` 又把 workspace、notice 隐藏；宽度 >820px 的安卓设备走桌面骨架，侧栏保持收起浮层、首屏只剩今日课表/考试，鲨鱼层还在画 | `web/mobile.css:17`、`477-481`、`491-498`；`web/mobile.js:19` | 844×390、1024×768 均复现：雨课堂/学习通面板完全不可见 |
| 2 | **未签到红点不可见**。`#yktBadge` 在 `#btnYkt` 里，而安卓把 `#btnYkt` 整块 `display:none`；`mobile.js` 还在给它绑事件（死代码），注释仍写着"红点挂在这个按钮上" | `web/index.html:65-67`；`web/mobile.css:515`；`web/mobile.js:58-80` | 390 竖屏顶栏无任何未签到提示 |
| 3 | **课程行四个按钮等权**。"签到"这个主动作和"看课件/题目/标记已签"一样重；已签状态用禁用按钮表达，360 宽下换行成 3+1，禁用按钮独占一行 | `web/mobile.css:299-311` | 390/360 截图 |

### P1 · 明显影响体验

| # | 问题 | 位置 |
| --- | --- | --- |
| 4 | 顶栏「课表」「教务」都指向 `viewJw`（语义重复）；图标混用 Unicode 字符（◫▦⊞☰◉↻）与 SVG | `web/index.html:68-73`、`78-98` |
| 5 | 首屏被品牌区占用：标题 24px + 副标题 + 黄历三行 ≈ 90px，再加按钮行，签到面板要往下滚 | `web/mobile.css:46-67` |
| 6 | 字号低于无障碍下限：`.eyebrow` 9px、`.card-sub` 9px、`.deck-counter` 10px、`.bar .count` 11px、`.q-ai-btn` 11px | `web/mobile.css:112,113,152,76,698` |
| 7 | 触控热区偏小：侧栏 tab 38px、课程行按钮 38px、`.q-ai-act` 30px、`.btn-link` 36px、刷脸关闭键 36px（Android 推荐 48dp） | `web/mobile.css:206,305,701,550,644` |
| 8 | 签到守护条在 360 宽下挤压重叠（状态 + 待处理 + 手动签到 + 记录▾ 四项挤一行） | 390/360 截图 |
| 9 | 弹层嵌套滚动：页面整页滚动（`mobile.css:19-26`）+ `.sheet` 内部 `overflow-y:auto`（`app.css:1091`），且没有 `overscroll-behavior: contain` | `web/app.css:1091`、`web/mobile.css:353` |
| 10 | 竖屏直播强制旋转 90°：把 `100vh×100vw` 的视频 rotate 塞进 16:9 容器（`overflow:hidden`），竖持时画面横躺且可能被裁 | `web/mobile.css:431-463` |
| 11 | `.is-android` 靠 UA 嗅探，且脚本在 body 末尾 → 页面先按桌面布局渲染再跳成安卓布局（FOUC）；WebView UA 被定制时会误判 | `web/mobile.js:19`、`web/index.html:1321`（桥在 `MainActivity.java:444`） |

### P2 · 原生层

| # | 问题 | 位置 |
| --- | --- | --- |
| 12 | 通知小图标用系统图标 `android.R.drawable.stat_notify_sync`，状态栏不是自家图标 | `KeepAliveService.java:309,336,568` |
| 13 | 展开态复用折叠布局（`setCustomBigContentView(v)` 用同一个 RemoteViews），展开后没有任何额外信息 | `KeepAliveService.java:359-360,604-605` |
| 14 | 颜色硬编码三处：通知布局、KeepAliveService、OverlayAlert 各写一遍 `#F0927A/#F3C978/#FCFBF8`；`colors.xml` 只有图标底色 | `notify_island.xml`、`notify_alert.xml`、`KeepAliveService.java:594-598`、`OverlayAlert.java:168-174` |
| 15 | 通知副行 11sp 偏小 | `notify_island.xml:56,68`、`notify_alert.xml:52,63` |
| 16 | **导航栏浅底但没开深色图标**：`navigationBarColor` 是米色，却没有 `windowLightNavigationBar`（API 27+），三键导航的白色按钮压在米色上几乎看不见；`MainActivity` 只处理了状态栏 | `values/themes.xml:9`、`MainActivity.java:262-269` |
| 17 | 启动页只有两行文字（22sp 粗体 + 13sp 灰字），无图标无进度；启动失败页是硬编码 HTML 字符串，样式与 `app.css` 不共享 | `MainActivity.java:479-510`、`552-559` |
| 18 | 悬浮横幅：点击阈值 10dp 偏小（抖动会被当成点击）；整条只能"打开 App"，紧急事件没有"去签到"动作；无朗读文本；用 RemoteViews 布局当普通 View inflate（耦合）；队列满 6 条后静默丢弃 | `OverlayAlert.java:207-208,250-255,161,136-145` |
| 19 | 权限入口是四个一模一样的链接按钮 + 一行文字摘要，状态不可视化 | `web/index.html:975-985` |

## 三、方案

### 1. 骨架：把"设备类型"和"视口宽度"解耦（P0-1）

现在窄屏骨架的入口是 `@media (max-width: 820px)`，应该改成 **`.is-android` 也命中**：

- 把 `mobile.css` 里的骨架规则（`html/body` 滚动、`.app` 单列、`.split` 堆叠、`.side` 静态化、卡片去层叠）抽成一份，选择器写成 `body.is-android .app, .app` 这类并集，或直接把媒体查询条件改成 `@media (max-width: 820px)` **或** `body.is-android`（用 `:where()` 降权，避免再堆 `!important`）。
- 窄屏媒体查询只保留字号、间距、按钮换行这些微调。
- 横屏/平板另开一套：`@media (orientation: landscape) and (max-height: 480px)`（手机横屏）与 `@media (min-width: 840px)`（平板/折叠屏）→ 左右双栏：左栏「今日课表 + 考试 + 守护条」，右栏「雨课堂 / 学习通」常驻。
- 顺带把 `mobile.css` 里几十处 `!important` 收敛：桌面规则用低特异性（`:where()`），移动端自然覆盖，不再需要 `!important`。

### 2. 未签到信号（P0-2）

- 红点从 `#btnYkt` 移到侧栏两个 tab 上，各自显示未签到数（雨课堂 / 学习通分开计）。
- 顶栏保留一个聚合徽标（挂在「设置」旁边或品牌区右侧），数字 >0 时显示。
- 删掉 `mobile.js:58-80` 里给已隐藏按钮绑事件的死代码。

### 3. 课程行：主次分明（P0-3）

- 「签到」做主按钮（炭黑实底、整行或右侧固定宽），其余（看课件 / 题目 / 标记已签）收进次级图标按钮或「⋯」菜单。
- 已签状态用状态标签（绿色胶囊）放在标题行，不再用禁用按钮占位。
- 按钮高度 38 → 44px。

### 4. 顶栏与首屏（P1-4/5）

- 安卓端顶栏只留：教务（课表为其首屏）· 设置 · 说明 · 战报；全部换成同一套 SVG 线性图标。
- 品牌区压成一行：`HFUTone` + 右侧状态胶囊（守护是否开启）；副标题与黄历收进「说明」或战报页。
- 首屏第一块改成「下一节课 / 待签到」摘要卡，签到面板紧随其后。

### 5. 排版与触控（P1-6/7）

- 最小字号 9/10/11px 统一抬到 12px（标签类可 11px + 字距），正文 14px。
- 所有可点击元素最小高度 44px（主按钮 48px），图标按钮 44×44。

### 6. 守护条与弹层（P1-8/9）

- 守护条改两行：第一行「● 签到守护 · 已开启 · 1 待处理」，第二行操作（手动签到 / 记录）；360 宽下不再挤压。
- 安卓端弹层改成 bottom sheet：贴底、圆角 20px、上滑展开、打开时锁定 body 滚动；内部 `overflow-y:auto` + `overscroll-behavior: contain`。

### 7. 直播（P1-10）

- 竖屏不再强制旋转：默认 16:9 `object-fit: contain`，加「横屏全屏」按钮（`requestFullscreen` + 尝试 `screen.orientation.lock('landscape')`，失败则提示用户横持）。
- 若决定安卓端不做直播：把折叠条整条撤掉，而不是留一个"展开后横躺"的入口。

### 8. 判定方式（P1-11）

- 由原生桥判定：页面读 `window.HFUTAndroid`（`MainActivity.java:444` 已注入）决定是否加 `.is-android`，UA 只作兜底。
- 把加类逻辑提到 `index.html:11` 的内联脚本里（head 阶段），消除布局跳变。

### 9. 原生通知（P2-12/13/14/15）

- 提供单色 silhouette 小图标 `ic_stat_notify`（白底透明），替换系统同步图标。
- 新增 `notify_island_big.xml` / `notify_alert_big.xml`：展开态显示最近 3 条事件 + 时间线，折叠态保持一行。
- 把 `#1C1C1C / #FCFBF8 / #A8A5A0 / #7A7873 / #5FBF7F / #E5A94C / #E87058` 抽进 `colors.xml`，三处引用统一。
- 副行字号 11sp → 12sp；标题 14sp 保持。

### 10. 原生主题与启动（P2-16/17）

- 新增 `values-v27/themes.xml`：`android:windowLightNavigationBar = true`；`values-v29` 再加 `android:enforceNavigationBarContrast = false`。
- 启动页：加应用图标（复用 `ic_launcher_foreground`）+ 细进度条；失败页抽成 `assets/boot-error.html`，与 `app.css` 共用 token。

### 11. 悬浮横幅（P2-18）

- 点击阈值 10dp → 16dp，改用 `GestureDetector`（fling 关闭）。
- 紧急事件在横幅里加「去签到」动作（通知侧用 `addAction`，悬浮窗侧加一个次级按钮）。
- 加无障碍：整卡 `contentDescription` = "签到提醒：{课程} {类型}，双击打开应用"；紧急级别加 `announceForAccessibility`。
- 队列满时合并成「还有 N 条提醒」，不再静默丢弃。

### 12. 权限入口（P2-19）

- 四个链接按钮改成四行状态列表：状态点（绿/红）+ 名称 + 「去开启」；摘要只保留一行。

## 四、落地批次

| 批次 | 内容 | 涉及文件 | 风险 |
| --- | --- | --- | --- |
| 批 0 · 阻断级 | P0-1 骨架解耦、P0-2 红点、P0-3 按钮层级 | `mobile.css`、`mobile.js`、`index.html`、`ykt.js` | 中，动骨架 |
| 批 1 · 观感 | 顶栏/首屏/字号/热区/守护条/bottom sheet | `mobile.css`、`index.html`、`app.css` | 低 |
| 批 2 · 原生 | 小图标、big 布局、colors.xml、导航栏图标、启动页与失败页 | `res/**`、`KeepAliveService.java`、`MainActivity.java` | 低 |
| 批 3 · 增强 | 横屏双栏、直播全屏、桥判定、无障碍、悬浮窗动作 | 全部 | 中 |

## 五、验收清单

- [ ] 844×390 横屏、1024×768 平板能直接看到雨课堂/学习通面板
- [ ] 未签到时安卓端有可见提示（tab 徽标或顶栏徽标）
- [ ] 课程行只有一个主按钮，已签状态不再用禁用按钮占位
- [ ] 全局无小于 12px 的正文（标签类不小于 11px）
- [ ] 所有可点击元素 ≥ 44px
- [ ] 弹层打开时页面不滚动，弹层滚到头不带动页面
- [ ] 状态栏是自家单色图标；展开通知能看到最近事件
- [ ] 三键导航下导航栏图标清晰可见
- [ ] 启动页有图标与进度，失败页样式与主应用一致
- [ ] 悬浮横幅点击不误触，紧急事件有"去签到"

## 六、需要你拍板

1. **横屏/平板支持到什么程度**：只保证"横屏可用"（单列 + 侧栏常驻），还是做双栏（我建议后者，平板体验差别很大）。
2. **安卓端直播**：保留折叠入口但改成横屏全屏，还是整条撤掉。
3. **锁屏是否显示课程名**：现在通知是 `VISIBILITY_PUBLIC`，锁屏会直接显示签到课程名；要隐私就改成 `PRIVATE`（锁屏只显示"签到提醒"）。
