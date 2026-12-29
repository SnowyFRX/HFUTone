# 更新日志（CHANGELOG）

本文件汇总 HFUTone 近期主要版本的演进摘要。各版本完整发布说明已归档至 [`docs/releases/`](docs/releases/) 目录。

## 3.3 系列 — 双校体系、课堂互动与稳定性加固

- **[3.3.8](docs/releases/release-3.3.8.md)**：修复教室直播老师流有声自动播放与晚到 AAC 音轨丢失；拆解核心模块并同步打包配置与路由表。
- **[3.3.7](docs/releases/release-3.3.7.md)**：课堂互动提交错误码结构化、二次核实防误标已提交、已结束状态过期恢复，发版脚本支持历史附件补传。
- **[3.3.6](docs/releases/release-3.3.6.md)**：全面安全与稳定性加固（图片代理与 SSRF 防护、诊断历史恢复与脱敏补全、轻量桌面壳修复），精简软件内说明。
- **[3.3.5](docs/releases/release-3.3.5.md)**：学习通随堂练习支持题干图片/公式识别与 AI 填空/简答、更新线路选择并移除云公告统计。
- **[3.3.4](docs/releases/release-3.3.4.md)**：安卓端按需后台保活、精准闹钟兜底、环信 IM 建连自愈与 token 缓存失效处理。
- **[3.3.3](docs/releases/release-3.3.3.md)**：安卓端新增安大校园卡付款码（自动轮换倒计时、切回前台即时跳码、账户脱敏）。
- **[3.3.2](docs/releases/release-3.3.2.md)**：安大教务与校园卡双通道扫码登录（智慧安大一码双登 + 教务微信直扫），新增纯标准库 QR 编码器与跨账号缓存隔离。
- **[3.3.1](docs/releases/release-3.3.1.md)**：引入双校模式（合工大 / 安徽大学 / 免教务）、安大教务接入与纯标准库滑块识别。

## 3.2 系列 — 低延迟直播、课前预盯流与交互重塑

- **[3.2.7](docs/releases/release-3.2.7.md)**：学习通 IM 签到免刷新直出、并发切号隔离、紧急通知与悬浮横幅点击直达对应平台。
- **[3.2.6](docs/releases/release-3.2.6.md)**：学习通后置摄像头扫码签到、动态码风控熔断与课堂互动地址保留修复。
- **[3.2.5](docs/releases/release-3.2.5.md)**：雨课堂课前预盯流、课间补盯、实验性免扫码通道（`source=91`）与直播首帧/停滞恢复。
- **[3.2.4](docs/releases/release-3.2.4.md)**：设置页视觉与交互重塑（右置胶囊拨动开关、平台独立拆卡、父子层级视觉）。
- **[3.2.3](docs/releases/release-3.2.3.md)**：教室直播低延迟 FLV 双端稳定性修复与状态四态同步。
- **[3.2.2](docs/releases/release-3.2.2.md)**：纯标准库 RTMP → HTTP-FLV 转发（安卓端延迟降至 1~2 秒）与安卓 `MediaCodec` 硬件关键帧识码。
- **[3.2.1](docs/releases/release-3.2.1.md)**：雨课堂动态码跟课扫码入口、暖纸光学取景框与微信扫码登录。

## 历史版本归档

更早版本的发布说明可直接在 `docs/releases/` 中查阅：

- **3.1 系列**：[3.1.2](docs/releases/release-3.1.2.md) · [3.1.1](docs/releases/release-3.1.1.md)
- **2.3 系列**：[2.3.7](docs/releases/release-2.3.7.md) · [2.3.6](docs/releases/release-2.3.6.md) · [2.3.5](docs/releases/release-2.3.5.md) · [2.3.4](docs/releases/release-2.3.4.md) · [2.3.3](docs/releases/release-2.3.3.md) · [2.3.2](docs/releases/release-2.3.2.md) · [2.3.1](docs/releases/release-2.3.1.md)
- **2.2 / 2.1 系列**：[2.2.6](docs/releases/release-2.2.6.md) · [2.2.5](docs/releases/release-2.2.5.md) · [2.2.3](docs/releases/release-2.2.3.md) · [2.2.2](docs/releases/release-2.2.2.md) · [2.2.1](docs/releases/release-2.2.1.md) · [2.1.2](docs/releases/release-2.1.2.md)
- **1.x 系列**：[1.6.5](docs/releases/release-1.6.5.md) · [1.6.4](docs/releases/release-1.6.4.md) · [1.6.3](docs/releases/release-1.6.3.md) · [1.6.1](docs/releases/release-1.6.1.md) · [1.5.2](docs/releases/release-1.5.2.md) · [1.5.1](docs/releases/release-1.5.1.md) · [1.4.10](docs/releases/release-1.4.10.md) · [1.4.9](docs/releases/release-1.4.9.md) · [1.4.8](docs/releases/release-1.4.8.md) · [1.4.7](docs/releases/release-1.4.7.md) · [1.4.6](docs/releases/release-1.4.6.md) · [1.4.5](docs/releases/release-1.4.5.md) · [1.4.4](docs/releases/release-1.4.4.md) · [1.4.3](docs/releases/release-1.4.3.md)
