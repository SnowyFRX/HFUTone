# 发版前清单

给自己看的，十分钟一遍。**机械项已经进脚本，人的项只能自己点。**

## 0. 版本号

- [ ] `android/app/build.gradle`：`versionName` / `versionCode` 都加了
- [ ] `web/version.json` 与 `build.py` 会同步（跑一次 `python build.py` 就会写）
- [ ] `docs/releases/release-<版本>.md` 与 `CHANGELOG.md` 写了（一句话说清改了什么）
- [ ] README 顶部的版本号

## 1. 自动闸（一条命令）

```bash
cd /d/DSHSYBA/HFUTone
python tools/check_all.py            # 10 个以上自检，任一红就停
python tools/dump_routes.py --check  # 路由表是否跟 server.py 对得上
python tools/namecheck.py            # 有没有调用未定义的名字
```

三条全绿再往下。`make_release_zip.py` 会自己跑第一条，但发版前手动跑一遍心里有数。

> 别拿 `release_check.py --dir dist/HFUTone` 当预检：本机跑过的 `dist` 里有 `.config/`，
> 它一定会红——红了才是对的，说明那个目录不能直接压包。产物层用第 4 节的 `--zip` 复检。

## 2. 安卓手测（真机，四个动作）

- [ ] **锁屏 3 分钟**：常驻通知里的状态不应变红（`IM 重连`）；亮屏后 5 秒内回到「IM 在线」
- [ ] **切后台再回来**：页面状态没丢，签到列表还在，没有白屏
- [ ] **点常驻通知**：回到 App 且不崩；再点一次也不崩
- [ ] **设置四个档各点一遍**（登录 / 签到 / 直播 / 其他），每档来回切两次

## 3. 桌面手测（四个动作）

- [ ] 启动到首页，版本号显示对
- [ ] 已登录状态还在（没有被迫重登）
- [ ] 看课件：打开、翻页、关掉再开（第二次应走缓存，不再重新拉）
- [ ] 点一次「检查更新」，文案不是「检查失败」

## 4. 打包

```bash
python build.py                      # 桌面
# 安卓：android/ 下 gradlew assembleRelease
python tools/make_release_zip.py     # 自动跑 check_all；产物名跟版本走
python tools/release_check.py --zip HFUTone-*-win64.zip
```

- [ ] zip 里没有 `.config/`、`logs/`、`*.log`
- [ ] APK 与 zip 体积和上一版相差不超过 1MB（异常膨胀通常是误带文件）

## 5. 发布

- [ ] 新版本号新建独立 Release（同版本号补传则覆盖更新该页）；发版后跑 `python tools/prune_releases.py` 保留最近 5 个 Release 和 Tag
- [ ] 附件名与版本号一致（`HFUTone-<版本>-win64.zip` / `HFUTone-<版本>.apk`）
- [ ] purge 两条 jsDelivr 路径：

```bash
curl -sS "https://purge.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json"
curl -sS "https://purge.jsdelivr.net/gh/SnowyFRX/HFUTone@main/web/version.json"
```

- [ ] 12 秒后打开 `@latest` 的 `version.json`，读到的是新版本
- [ ] 在旧版客户端上点一次「检查更新」，能提示新版本（这是最终验收）

## 6. 回滚

出事了别慌，Release 页换成上一个 tag 的附件，再 purge 两条路径即可；
本地 `git tag -f` 只在确认没人拉过新 tag 时用。