# `.config/` 里有什么

程序自己生成的运行目录，默认在安装目录旁的 `.config/`（安卓在应用私有目录）。
**这里全是使用者本人的东西，发布物里绝不许出现。**

| 文件 | 谁在写 | 内容 | 敏感度 | 删了会怎样 |
|---|---|---|---|---|
| `ykt.json` | `yktcore.Store` | 登录态 + 用户 + 签到标记（见下） | 高 | 相当于退出登录，要重新登 |
| `ykt-cookie.txt` | `Store.save_cookie` | web 身份的 `sessionid` 明文（旧版兼容读取） | **最高** | `ykt.json` 里同一份还在；两个都删才真退出 |
| `cx.json` | `cxapi`（旧版） | 老版本单账号学习通 cookie 与用户标识；升级后改名为 `cx.json.bak` | 高 | 已迁到 `cx-acc-<uid>.json`，可删备份 |
| `cx-accounts.json` | `cxpool` | 学习通多账号清单：uid、姓名、备注、主号/当前号 | 高 | 账号池丢失，要重新逐个登录 |
| `cx-device.json` | `cxpool` | 所有学习通账号共用的 `uniqueId` 设备指纹 | 高 | 设备指纹变化可能触发风控 |
| `cx-acc-<uid>.json` | `cxapi.CxStore` | 每个学习通账号独立的 cookie、用户与设备信息 | 高 | 对应账号要重新登录 |
| `cx-signed-<uid>.json` | `cxsign` | 每个账号独立的本地已签记录 | 中 | 可能重复显示已签活动 |
| `cx-block-<uid>.json` | `cxapi` | 每个账号独立的风控冷却截止时间戳 | 中 | 可能立刻撞回风控墙 |
| `cx-face-<uid>.jpg` | `cxapi.save_local_face` | 每个账号独立的人脸底图（读时兼容旧 `cx-face.jpg`） | 高 | 下次人脸签到重新现场拍一张 |
| `jw-creds.json` | `server.write_creds` | 合工大统一身份认证学号与 DPAPI 加密密码 | **最高** | 教务与直播需重新登录 |
| `jw-creds-ahu.json` | `server.write_ahu_creds` | 安大教务学号与 DPAPI 加密密码 | **最高** | 安大教务需重新登录 |
| `card-creds.json` | `server.write_card_creds` | 智慧安大校园卡学号与 DPAPI 加密密码 | **最高** | 校园卡需重新绑定 |
| `ycard.json` | `ycard.YcardClient` | 安大校园卡登录 token 与基础档案缓存 | 高 | 下次查询自动重登换取 token |
| `jw-cache.json` / `jw-cache-ahu.json` | `jwapi` | 合工大 / 安大教务课表、考试与会话缓存 | 中 | 重新同步教务恢复 |
| `jw-program.json` / `jw-program-ahu.json` | `jwapi` | 合工大 / 安大培养方案缓存 | 低 | 重新同步培养方案恢复 |
| `session.json` | `hfutlive` | 校园直播会话缓存 | 中 | 下次看直播重新握手 |
| `courses.json` | `server` | 课表缓存 | 中（含课程名、教师） | 重新拉一次 |
| `settings.json` | `server.read/write_settings` | 界面设置（见下） | 低（含坐标，会暴露位置） | 回默认值 |
| `ykt-lessons.json` | `yktapi.on_lesson` | lessonId → 课程名缓存（战报补录用，最多 500 条） | 低 | 刷新课程后重建 |
| `ai-answers.json` | `aicache` | AI 解析结果共享缓存（前端手动解析 + 后端预生成共用，24 小时 / 500 条） | 低（题目与答案） | 重新解析后重建 |
| `update.json` | `updater` | 上次检查更新的时间与结果（TTL 30 分钟） | 低 | 下次重新查 |
| `logs/ykt-YYYYMMDD.log` | `yktcore.log` | 每天一个文件，接口路径与截断后的响应 | 中 | 7 天后自动清理 |
| `bin/` | `yktcore` | 解压出来的 curl | 低 | 自动重建 |
| `.do-not-ship` | `yktcore` | 打包守卫的标记文件 | — | **别删**：`release_check.py` 见到它直接判非法 |

## `ykt.json` 字段

| 键 | 类型 | 说明 |
|---|---|---|
| `cookie` | string | **web 身份**凭据；`enc:` 前缀 = DPAPI 加密后的 base64 |
| `app_cookie` | string | **App 身份**凭据，同样 `enc:` |
| `app_identity` | bool | 是否按 App 身份发请求（决定 `x-client` 头） |
| `user` | object | `{userId, name, school, avatar}`，明文，只用于界面显示 |
| `checked` | object | 手动标记的已签到：`{lessonId: "MM-DD HH:MM"}` |

两套凭据分开存是硬规则：早先 App 登录覆盖了 web 身份，`on-lesson` 连浏览器头都回 `50000`。
**合并这两个键会复现已修过的 bug。**

## `settings.json` 字段

结构由 `web/server.py` 的 `DEFAULT_SETTINGS` 决定；前端没给的键一律回默认。

```
autoPlay: bool                         打开就播
streams: {teacher, student, ppt}       三路直播各开不开（安卓端忽略）
ppt: {fps: 20, quality: 4}             课件推流参数
ykt: {signMode: app|scan|both,         app = 只走 App 头（主形态）
      autoSign: bool,                  scan = 交给 /api/v3/app/scan 解析二维码
      scanFreeFirst: bool,             实验性：签到时优先尝试免扫码通道（source=91），
                                       失败自动回退原有流程；默认关，手动/自动签到都生效
      aiAutoAnswer: bool}              限时客观题按时限自动提交（默认关）
cx: {location: {address, lat, lng},    位置签到的「当前地点」（旧字段，仍双写）
     locations: [{id, name, address, lat, lng}],  地点档案，最多 20 条
     locationId: '...',                 当前默认地点 id（指向 locations）
     locationMemory: {courseId: {...}}, 课程记忆，最多 200 条，签到成功自动积累
     probeWarnKm: 5,                   三角定位提示线（公里）：超过只提醒，不禁止探测
     mapKey: '',                       腾讯地图 WebService key（用户自配）
     mapCity: '合肥',                  地名搜索的城市（腾讯 boundary 必填）
     primaryId: '',                    主地点（指向 locations 的 id）
     secondaryId: '',                  次地点；定位点离主地点超过 placeSwitchKm 才用
     placeSwitchKm: 10,                切次地点的距离阈值（公里）
     extraCourses: [{courseId, classId, cpi, name}],
     autoScan: bool,                  开着时定时刷新签到列表
     autoSign: bool}                  后端守护自动提交（默认关）
ai: {provider, protocol, baseUrl, model, apiKey}   AI 随堂题辅助（BYOK）
                                     protocol 为 openai / anthropic / gemini / openai-responses；
                                     apiKey 明文存本机，仅发往所填接口
autoSign: {pollIntervalSec, webhookUrl} 兜底轮询间隔与推送地址
jw: {school: hfut|ahu|none, webVpn: bool} 所属学校模式（hfut 合工大 / ahu 安大 / none 免教务）与校外 WebVPN
onboarding: {done: bool, skipped: bool, version: int} 安卓首次启动引导状态（done/skipped 由引导结束时写入）
```

契约提醒：
- `cx.location.address` 是**老师看到的那行字**，写什么就显示什么。
- `pollIntervalSec` 最小 60，IM 离线时会被压到 45（`autosign.IM_OFFLINE_FALLBACK_SEC`）。
- 加字段时同步三处：`DEFAULT_SETTINGS`、`read_settings` 的校验、前端 `web/ppt.js` 的读写。

## 备份与迁移

只迁 `settings.json` 与 `ykt.json`；学习通整组 `cx-*.json` / `cx-face-*.jpg` 都绑设备且含登录态，换机建议重新登录。
`logs/`、`bin/`、`update.json` 都不用带。

## 检查有没有把这些带进发布物

```bash
python tools/release_check.py --dir dist/HFUTone      # 打包前预检
python tools/release_check.py --zip HFUTone-*.zip     # 产物层复检
```

判据是三层：路径（`.config/`、`logs/`、`*.log`）、标记（`.do-not-ship`）、
内容（`sessionid=`、`app_cookie`、`"token": "..."`）。命中即退出码 1，别赌。