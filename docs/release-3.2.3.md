# HFUTone 3.2.3

## 核心修复与升级

### 1. 教室直播低延迟 FLV 稳定性与双端体验
- **修复安卓切换通道误降级 HLS**：`requestStartLive()` 持久化 `hub / canFlv`，解决安卓端切换「PPT / 老师」通道时因 `S.st` 为空误判 `canFlv=false` 导致掉回 HLS 的问题。
- **修复顶条与底栏状态同步**：安卓直播顶条支持四态实时同步（`FLV 低延迟` / `HLS 兜底` / `画面未就绪` / `正在连接`），并对 `timeupdate` 同模式去重，消除播放期 4 次/秒无效 DOM 抖动。
- **修复桌面端 HLS 90 秒打断循环**：已在播放当前流 HLS 兜底时，后台 3 秒轮询不再因冷却到期强行断流重连；同时加固 `mpegts.Events.ERROR` 旧播放器防劫持守卫与 4 路运行时降级诊断上报。
- **加固流转发并发容量**：`StreamHub.open_flv()` 在关旧会话后留 150ms 源端释放窗口，并在二次入表时严格复核 `max_streams` 上限。

### 2. 「截帧识码」升级为雨课堂 + 学习通双平台统一识别
- **后端 `/api/live/qr_frame` 自动分流**：默认 `platform='auto'` 一次本地解码同时识别雨课堂动态码与学习通签到码，并同步解析学习通 `enc`/`activeId`/`code`。
- **统一入口与热态联动**：安卓底部「截帧识码」与横屏全屏「截帧识码」统一走 `HFUTLivePlayer.grabQrNow()`，学习通或雨课堂任意登录其一即可使用；双平台有待签课堂时同步亮起「截帧签到」热态。
- **防误签与并发加固**：学习通截帧严格拦截已签/已截止活动、等待 `signOne` 完成后再解锁防连点、修正无 `c=` 时误传整条 URL 的问题，并为 `doScan` 增加 `scanSeq` 防止旧快照覆盖；雨课堂截帧仅携带未签课号，支持 51203 过期精准重按提醒，并同步刷新守护状态与吐司原地去重。

### 3. 雨课堂动态码 51203 语义修正与后台截码可靠性
- **修正 `51203` 语义**：确认雨课堂 `51203` 为动态码过期（`qr_expired=True`），不再误置 `verify_blocked` 熔断后台截帧，确保 5 秒动态码持续追帧提交。
- **修复静态 PPT 长 GOP 误判断流**：`rtmp2flv.iter_h264_keyframes` 同帧跳过上限从 15 秒调整为 8 秒，避免 6~8 秒长 GOP 触发 `LiveQrWatcher` 20 秒断流看门狗。
- **修复离线缓存与状态死锁**：`State.load()` 外围统一 `try/finally` 防 `loading` 泄漏，`_read_courses_cache()` 严格校验字典结构，`_fresh_live_courses()` 与 `autopilot_tick()` 同步刷新就绪状态；诊断面板默认勾选前端错误区段（`client`），且 `diag.export()` 不再重复输出。
- **国内多源并发检查更新**：`updater.py` 检查更新与拉取更新日志新增 `fastly.jsdelivr.net` 及 `gh-proxy.com` / `ghfast.top` 反代 `raw.githubusercontent.com` 国内加速源并发竞速，并细化失败原因提示（超时/网络不可达/HTTP 状态码），解决校园网/国内直连 `cdn.jsdelivr.net` 失败导致无法检出新版的问题。

## 产物清单
- **Android APK**：`HFUTone-3.2.3.apk`（支持 arm64-v8a / x86_64，V2 签名）
- **Windows 桌面端**：`HFUTone-3.2.3-win64.zip`（免安装绿色包，不含任何配置与凭据）
