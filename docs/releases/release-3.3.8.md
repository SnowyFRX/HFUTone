# HFUTone 3.3.8

## 教室直播老师流有声播放修复

- **自动播放被拦截不再误静音**：`web/ppt.js` 仅在浏览器明确返回 `NotAllowedError` 时临时静音兜底；`AbortError`、切流、换播放器以及同流二次起播的迟到拒绝均被播放代次 `NV.playGen`、流地址与播放器身份三重守卫拦截，不再把正在有声播放的老师流误设回静音。
- **点击/按键恢复声音更可靠**：手势监听改为 `click` + `keydown`（移除会提前拆掉 `click` 的 `pointerdown`），恢复时统一走 `playNativeVideo`，再次被拦截会自动重新挂钩；`teardownNativeVideo` 主动解绑监听，避免残留。
- **切流不再闪跳**：`teardown(keepChannels)` 仅在真正停止（`!keepChannels`）时才把直播卡移回列表下方，切换老师流时不再出现先移走、首帧再移回的 DOM 闪跳与脱离手势后的重新 `play()`。
- **晚到 AAC 音轨不再丢失**：`src/rtmp2flv.py` 在有音轨流首个视频关键帧先于 AAC AudioSpecificConfig 到达时短暂缓存（最多 0.6s / 48 个媒体包），等音频 Sequence Header 到齐后优先发出再冲刷关键帧；非 AAC 音轨立即释放，超时自动兜底不卡首帧。
- **ffmpeg 探测窗口对齐高码率老师流**：`src/streamhub.py` 对有音轨老师流使用 `probesize=512KB`、`analyzeduration=1s`（PPT/学生流保持 64KB/0.3s），避免 1080p 关键帧撑满探测窗口导致漏探测音轨、首次打开无声。
- **桌面壳自动播放策略**：`app_webview.pyw`（Edge WebView2 主桌面壳）在启动前追加 `--autoplay-policy=no-user-gesture-required`（已存在其它 `--autoplay-policy=` 配置时尊重用户设置）；`app_qt.pyw` 同步关闭 QtWebEngine 的自动播放手势限制。

## 模块拆分回归修复

- **直接运行 `python web/server.py` 不再崩溃**：`web/server.py` 在导入 `server_state` 前注册 `server` 模块别名，`server_state._sv()` 增加兜底，修复拆分后以非 `server` 模块名执行时 `KeyError: 'server'` 的问题。
- **常量恢复单真源**：删除 `src/autosign.py`、`src/jwapi.py` 中拆分后残留的重复常量定义，统一从 `autosign_ai` / `autosign_liveqr` / `jw_ahu` / `jw_parsers` 导入并保留原模块兼容导出，消除 monkeypatch 与外部引用不同步隐患。
- **移除陈旧快照导出**：`web/server.py` 不再导出会被重新赋值的 `_LAST_NET_PROBE` 标量拷贝。

## 测试与回归

- `tests/test_rtmp2flv.py` 新增晚到 AAC Sequence Header、0.6s 超时释放关键帧、非 AAC 音轨立即释放 3 条用例。
- `tests/test_streamhub.py` 新增有音轨流探测窗口参数断言。
- `tests/test_web.mjs` 新增 `ppt.js` 静态回归与 `vm` 行为测试（AbortError 不静音、NotAllowedError 静音兜底与 `click`/`keydown` 恢复、切流/换播放器/同流二次起播迟到拒绝、teardown 解绑监听、无 `pointerdown` 绑定）。
- `tests/test_routes_smoke.py` 新增直跑 `web/server.py`、拆分常量单真源、`_LAST_NET_PROBE` 移除及 WebView2 自动播放配置断言。
- `check_all.py` 42/42、`node --test` 15/15、路由表 137 条、命名检查 105 文件、前端静态自检与隐私检查全部通过。

## 产物清单

- **Android APK**：`HFUTone-3.3.8.apk`（V2 签名）
- **Windows 桌面端**：`HFUTone-3.3.8-win64.zip`（免安装绿色包，不含任何配置与凭据）
- **校验清单**：`SHA256SUMS.txt`（各产物 SHA-256 摘要）
