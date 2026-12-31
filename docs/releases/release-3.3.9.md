# HFUTone 3.3.9

## AI 解析与预生成体验

- **流式解析保活**：`web/ykt.js` 在 15 秒题目轮询触发重绘后，仍保留流式已输出文本、`AI 解析中…` 按钮禁用态与当前解析盒子；`onDelta` 每次动态查找当前 DOM 节点，不再写入已脱离文档的旧引用。
- **后台预生成进度展示**：`/api/ai/cache` 新增 `progress` 字段（`preparing` / `queued`），前端在题目卡片上显示「后台预解析中… / 排队预解析中…」并在有任务时每 3.5 秒自动轮询；命中缓存或流式完成后自动替换为正式解析。
- **预解析状态清理**：切课、关闭题目弹层时清空 `AI_PREP_STATUS` 并停止轮询；轮询只统计当前题目列表的状态，修复旧课残留导致跨课无限请求的问题。
- **预生成队列并发修复**：`src/autosign_ai.py` 的 `_prepare_loop` 出队与登记 `preparing` 改为在同一把锁内完成，避免与 `ai_prepare_status()` 持锁遍历队列并发时触发 `deque mutated during iteration`。
- **预计耗时清洗增强**：`src/aihelper.py` 兼容 Markdown 加粗的 `**预计耗时**`、`约 N 分钟` 等形态，解析正文不再残留耗时行。

## 移动端课件灯箱手势

- `web/ykt.js` 为课件灯箱新增触摸手势：左右滑动翻页、双指捏合缩放（1x–4x）、放大后单指拖动、双击快速 2.2x 放大/复原。
- `web/ykt.css` 为灯箱补充 `touch-action: none`、`overscroll-behavior: contain` 与 `user-select: none`，避免手势被页面滚动/选中打断；手势结束后的合成点击做抑制，防止误关灯箱。

## 全站交互与设置

- **统一提示条**：`web/app.js` 暴露全局 `HFUTToast`，各模块（`cx.js`、`ykt.js`、`ppt.js`、`ppt-guard.js`、`mobile.js`）统一走同一套去重/复用/计时逻辑，并修复移动端提示条错误使用 `is-ok` 类名导致样式缺失的问题。
- **Esc 层级守卫**：确认框、诊断/人脸/规则/关于/战报弹层、设置弹层与页内子页按层级依次关闭，`jw.js` / `ykt.js` 增加 `defaultPrevented` 检查，避免一次 Esc 连关多层。
- **快捷键防误触**：主页面 Enter / 空格 / Ctrl+C 快捷键在设置、弹层、灯箱、教务页与校园卡页打开时不再误触发。
- **AI 配置未保存提醒**：`web/ppt.js` 对 AI 接口配置做脏检查，关闭设置时若有未保存改动弹出确认框；放弃修改或强制关闭后同步清理提示，重新打开设置不再残留「有未保存的改动」。
- **其他细节**：智谱 GLM 预设更新为 `glm-z1-flash`；顶栏「教务」图标改为学士帽以区分「课表」；桌面端设置中开放「重新运行首次启动引导」入口；安卓端「查看安卓使用说明与边界提示」按钮移出仅安卓容器，保持桌面/安卓布局正确。

## 测试与回归

- `tests/test_api_contracts.py` 新增 `_prepare_loop` 出队/`preparing` 状态与并发锁行为用例。
- `tests/test_web.mjs` 新增流式保活/预解析进度渲染、`abortAiStreams` 清理预解析状态与设置提示回归断言，共 18 条。
- `check_all.py` 45/45、`node --test` 18/18、路由表 141 条、命名检查 117 文件、前端静态自检与隐私检查全部通过。

## 产物清单

- **Android APK**：`HFUTone-3.3.9.apk`（V2 签名）
- **Windows 桌面端**：`HFUTone-3.3.9-win64.zip`（免安装绿色包，不含任何配置与凭据）
- **校验清单**：`SHA256SUMS.txt`（各产物 SHA-256 摘要）
