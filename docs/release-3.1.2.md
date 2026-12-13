# HFUTone v3.1.2 发布说明（versionCode 57）

> 这一版新增**联网公告**与**匿名使用统计**。公告让服务端可以远程下发通知（不用发版），统计用来了解版本分布与活跃度。

---

## 一、联网公告

### 服务端

公告是一个静态 JSON，由 Nginx 直接托管：

```
https://47.122.109.83/hfutone/notices.json
```

支持 **ETag / If-None-Match**：内容没变时返回 **304**，客户端不下载 body（0 字节），1C1G 的 ECS 也能扛住高频轮询。

### 客户端

- **冷启动**拉一次，之后按服务端下发的 `poll_interval_sec` 轮询（默认 300 秒）
- **失败静默降级**：用本地缓存；缓存也没有就当作没有公告，绝不阻塞签到 / 教务 / 直播
- 公告按 **平台**（windows / android）、**版本区间**（`min_version` / `max_version`）、**有效期**（`start_at` / `expire_at`）过滤
- **已读记录**存本地，同一公告不重复打扰

### 展示

| 级别 | 样式 |
|---|---|
| `info` | 蓝色横幅（常驻，可关闭） |
| `warning` | 琥珀色横幅 |
| `urgent` | 朱砂色横幅 |

点横幅展开详情弹层；关闭即标记已读。

### 公告里可以带动作

```json
"action": { "label": "检查更新", "type": "check_update", "url": "" }
```

- `check_update`：触发应用内更新检查
- `open_url`：用系统浏览器打开（**只放行 `https://`**）
- `none`：纯文本

---

## 二、匿名使用统计

### 上报什么

```json
{
  "schema": 1,
  "install_id": "<UUIDv4，设备随机，与账号无关>",
  "ykt_hash": "<PBKDF2 哈希后的雨课堂 userId>",
  "cx_hash": "<PBKDF2 哈希后的学习通 uid>",
  "jw_logged_in": true,
  "app_version": "3.1.2",
  "platform": "windows_webview",
  "os": "Windows 11",
  "daily_counts": { "ykt_sign": 2, "cx_sign": 1, "ai_ask": 0 }
}
```

### 不上传什么

**学号、手机号、姓名、Cookie、原始平台 ID、课表内容——一律不出本机。**

账号指纹用 **PBKDF2-HMAC-SHA256**（固定盐 + 100,000 次迭代，截 16 字节转 32 位十六进制）后再上传，服务端拿到的是不可逆的哈希，无法还原成账号。

### 频率

- **每日 1 次**
- 登录态变化（切换账号、登录教务）时补报一次
- 同一天同一登录态**只报一次**（客户端本地去重）

### ⚠️ 隐私说明已变更

3.1.1 及更早版本的 README 写着「不向任何开发者或第三方后端上传」。**从 3.1.2 起这句话不再成立**——多了一项匿名统计上报。README 与软件内说明已同步更新。

---

## 三、管理后台

```
https://47.122.109.83/admin/<路径密钥>
```

**路径密钥本身就是钥匙**，浏览器直开，不用输 token；别人访问任意错误路径都是 **404**（不暴露后台存在）。

**并且绑定首次访问的设备指纹**（User-Agent + Accept-Language + Accept-Encoding 三者严格一致）。换浏览器或换设备会 404，需要服务器上删掉 `device.json` 重新登记。IP 只记录、不拦截（家宽会变）。

后台能看到：

```
总用户数、版本分布、每日活跃、各平台用户数、签到次数、AI 提问次数
```

---

## 四、服务端部署（交接信息）

```
主机  47.122.109.83   阿里云 ECS / Ubuntu 26.04 / 2G 内存

/opt/hfutone-hub/
  app.py             FastAPI（统计 + 后台 + 公告写入）
  .env               ADMIN_TOKEN / ADMIN_PATH
  data/telemetry.db  SQLite（WAL）
  data/device.json   设备指纹登记
  venv/              Python 3.14 + FastAPI 0.168 + uvicorn 0.56

/var/www/hfutone/
  notices.json       公告（改完立即生效，不用重启）
```

**服务**：`hfutone-hub.service`，监听 `127.0.0.1:8788`，systemd 自启 + 崩溃重启。

**HTTPS**：复用服务器上已有的 Let's Encrypt **裸 IP 证书**（`dsh-relay`，6 天有效，certbot 自动续）。项目自带的 `vendor/curl`（LibreSSL + 内置 CA）验证通过，不需要 `-k`。

**Nginx**：`dsh-relay` 站点的 443 块里加了三段 `location ^~`：

```
/hfutone/          → root /var/www
/api/v1/telemetry/ → proxy_pass 127.0.0.1:8788
/admin             → proxy_pass 127.0.0.1:8788
```

**原有服务未受影响**：`/`（relay）和 `/vpp/` 都正常。

---

## 五、测试

```
check_all      28/28
test_web       8/8
check_web      通过
dump_routes    101 条路由（新增 3 条 /api/cloud/*）
namecheck      通过
flex-gap 兜底  已重新生成
```

**端到端实测**：

```
公告拉取     ok=True, poll_interval=300
统计上报     第一次 {ok: True}
             第二次 {ok: True, skipped: 'already_pinged'}
服务端数据   总用户 1 / 版本 3.1.1 → 3.1.2 / 日活跃 1 / 签到 2 次
管理后台     正确密钥 200，错误密钥 404
```

---

## 六、升级建议

- **桌面端 / 安卓端**：覆盖安装，登录态与 `device_uuid` 保留
- **公告**：无需操作，有新公告会自动出现横幅
- **统计**：默认开启，同一天只报一次；如需完全停止，需要在服务端处理（客户端暂无开关）
