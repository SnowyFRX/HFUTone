# HFUTone v2.3.3 发布说明（versionCode 51）

## 本版重点

### 1. 雨课堂随堂题：答题提交全面修复（本版核心）

对着 2026-12-10 官方网页版抓包（HAR）逐字段对齐，修掉了三处必错点：

- **`result` 必须是 JSON 数组**：以前单选题返回裸字符串 `"B"`，服务端抛
  `class java.lang.String cannot be cast to io.vertx.core.json.JsonArray`
  直接 500。现在单选 / 多选 / 判断 / 填空统一返回数组。
- **`dt` 必须是毫秒时间戳**：以前把毫秒 `//= 1000` 折成秒，服务端格式校验不过
  必 400；现在取提交时刻的 13 位毫秒。
- **题型必须从课件取**：WS timeline 的 `problem` 事件只有
  `{"type":"problem","prob":"..","si":40,"dt":..,"limit":45}`，**没有
  `problemType`**；以前缺字段就默认单选，多选题被按单选渲染、按单选提交。
  现在从 `presentation/fetch` 的 `slide.problem.type` 合并真实题型。
- **`Referer` 补 `/exercise`**：两次成功抓包都是
  `.../lesson/fullscreen/v3/<lessonId>/exercise`。
- **`50026` 语义修正**：实测是 `LESSON_PROBLEM_FINISHED`（题目已结束），
  不再误当「登录失效」踢会话。

### 2. 题目列表稳定可见

- **只增不删**：一旦老师发布过，这道题就留在列表里——翻页、刷新、切后台都不消失；
  已收题的显示「已收题」，已作答的显示「已作答」。
- **按课次隔离**：`Q_CACHE` 与 localStorage 都按 `lessonId` 存，上次课的历史题
  不会串到本节；缓存 12 小时自动过期。
- **未发布预埋题不显示**：老师备课时插在 PPT 里但还没点「发布」的题，学生端
  不再占屏。
- **已作答状态以课件为准**：`presentation/fetch` 的 `problem.result` 是服务端
  权威记录，答题后 15 秒轮询不会把题目翻回「未作答」。
- **超时后缓冲期继续提交**：服务端在老师点「结束作答」前一直收答案，截止后
  120 秒内仍会重试，不再到点即弃。

### 3. 答题草稿本地持久化

输入框每次键入实时写入 `localStorage`（按 `problemId`），误切后台、WebView
被回收、重开弹层都能恢复；提交成功后自动清除；24 小时过期。

### 4. 桌面端 Chromium 83 兼容（flex gap 兜底）

桌面端 QtWebEngine 5.15.2 内核是 **Chromium 83.0.4103.122**（从
`Qt5WebEngineCore.dll` 实测），flex 布局的 `gap` 从 84 才支持——项目里
170 处 `display:flex + gap` 在桌面端全部失效。新增
`flex-gap-fallback.css`（174 条子元素 margin 兜底），**只在 Chromium < 84
时加载**，安卓 WebView / WebView2 完全不受影响。

### 5. 前端体验与工程加固

- **重绘不再打断输入**：有输入框聚焦时挂起轮询重绘，失焦后补；重绘前记录滚动
  位置与展开的折叠项，画完恢复。
- **提示不再叠层**：截帧识码多步流程共用一条 toast 原地更新。
- **定时器统一调度**：新增 `timer-hub.js`，18 个分散的 `setInterval` 收敛为
  TimerHub 统一管理（后台暂停 / 断网跳过 / 按前缀批量停止），只保留 3 个精确
  短时任务。
- **返回键覆盖补齐**：从 10 个弹层补到 17 个，App 登录弹层走自己的取消逻辑。
- **`ppt.js` 拆分**：签到守护 233 行独立为 `ppt-guard.js`，主文件从 100.8KB
  降到 89.3KB。
- **安卓资源指纹自动化**：`copyWebAssets` 按打包内容算 SHA-256 写回
  `index.html` 的 `?v=`，不再出现「新页面配旧样式」。
- **innerHTML 转义检查**：`check_web.py` 新增规则，裸拼接 `+ obj.prop +`
  会被 CI 拦下。

## 升级提示

- Windows 端：解压覆盖即可，`.config` 不受影响。
- 安卓端：覆盖安装（versionCode 51）。桌面端若曾手动改过 `index.html`
  的 `?v=`，请以本版为准。
