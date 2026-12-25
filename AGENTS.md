# 工作约定

## 改 HFUTone 之前先读 git

任何升级、改动、修 bug 之前，先看历史再动手：

```bash
cd D:/DSHSYBA/HFUTone
git log --oneline -20              # 最近改了什么
git log -p -- src/<改动的文件>      # 这个文件一路怎么演变
git diff HEAD                      # 有没有未提交的改动
git show <commit>                  # 某个决定的完整上下文
```

为什么：这个项目里很多结论是**实测出来的**（哪些接口能通、哪条路被证伪），
提交信息里记着"为什么这么做"。重写之前不读，就会把已经排除的死路又走一遍。

典型例子（都在提交历史里）：
- 扫码登录被证伪：扫码只能拿 web 凭据，配 App 头一律 `50000`
- App 端没有取码接口：`/api/v3/user/login/app/pre-info` 等 10 个候选全 404
- 只有 `x-client: app` 这一个头触发 App 鉴权分支，其它头都不影响
- App 凭据通吃：`on-lesson` 在 App 头和 web 头下都 200

## 发布物里不许有登录态

`dist/HFUTone/.config/` 是程序自己生成的运行目录，里面是使用者本人的东西：
`ykt.json`（App cookie）、`ykt-cookie.txt`（sessionid）、`session.json`（网页 token）、
`cx.json`、`courses.json`（课表）、`logs/`。这些**任何情况下都不能进发布物**。

2026-11-24 出过一次事故：手工把 `dist/HFUTone` 整个压成 zip 挂到 Release，
`.config` 一起发了出去 —— 公开附件等于把登录态发给全世界，只能靠本人重新登录轮换。

所以发布只走两条，别手工压包：

```bash
python tools/make_release_zip.py                       # 白名单排除 + 收尾复检
python tools/release_check.py --zip HFUTone-*.zip      # 独立自检（产物层面）
python tools/release_check.py --dir <任意目录>          # 打包前预检
```

`tools/release_check.py` 独立于打包脚本：它只看产物里有什么，三层判据是
路径（`.config/`、`logs/`、`*.log`）、标记（`.config/.do-not-ship`，yktcore
每次启动会写，目录被改名复制也认得出）、内容（小文本里的 `sessionid=`、
`app_cookie`、`"token": "..."`）。命中即退出码 1，别赌。

## 提交前的闸（已装，新 clone 要手动启一次）

```bash
git config core.hooksPath .githooks     # 指向仓库里的 .githooks/pre-commit
```

`.githooks/pre-commit` 调 `python tools/release_check.py --git`：暂存区里只要有
凭据文件名、`.config/`、`*.log`，或者文本里出现 `sessionid=` 这类真凭据形态，
提交就被拒。GitHub 侧还有 `.github/workflows/privacy.yml` 用同一脚本兜一遍
（本地 hook 没装、或有人 `--no-verify`，CI 仍会红）。

误报的处理方式：把那个词加进 `tools/release_check.py` 的 `PLACEHOLDER_HINTS`
（`replay`、`{token}`、`<32HEX>` 这些已经在里面了），而不是给提交加 `--no-verify`。

## 发版前的闸

发布包只能由脚本产出，别手工压。打包前先过一遍自检：

```bash
python tools/check_all.py            # tests/ 下全部自检，任一红就停
python tools/dump_routes.py --check  # 路由表是否跟 server.py 对得上
python tools/namecheck.py
```

`tools/make_release_zip.py` 会自己跑第一条，红了直接退出——绕过去要显式加
`--skip-checks`，发版时别加。人的部分（真机四个动作）见 `docs/release-checklist.md`。

## 发布节奏

- 发版一条命令：`python tools/release.py`。它先校验 `build.gradle`/`web/version.json`
  四项一致、版本文件已提交、本地 HEAD 已推送 `origin/main` 且既有远端 tag 指向正确，
  再建/更新 Release、传 `HFUTone-<版本>.apk` 与 `-win64.zip`（逐件校验 HTTP 2xx 与
  `uploaded` 并回读核对附件大小后才执行 purge）、purge 三条 jsDelivr（含 `mirrors.json`），
  最后回读校验 `cdn.jsdelivr.net` 的 `@latest`/`@main` `version.json`（裸 URL）已等于
  目标 version 与 code（90 秒内轮询重试，不一致非零退出；`--skip-cdn-verify` 可手动跳过）。
  token 不在仓库里，读 `<本机秘密目录>/hfutone-gh-token`（或环境变量
  `HFUTONE_GH_TOKEN`），别把这个目录同步到任何公开位置。`--dry-run` 先看要做什么。

- **发版前必须先提交 `version.json`，再打 tag / 跑 release.py。**
  `web/version.json` 与 `android/app/build.gradle` 的版本号改完后，先
  `git add -A && git commit && git push`，**确认远端默认分支已含新版本号**，
  再执行 `tools/release.py`。原因：release 的 tag 由 GitHub 按「当时的默认分支
  HEAD」创建；版本文件还没提交，tag 就指到旧 commit，`@latest` 会一直读到旧版本。
  更麻烦的是 jsDelivr 对 **tag 名**做「不可变」强缓存——**移动 tag 也刷不掉**，
  `@latest` 会长期停在旧版本（约 7 天）。2026-12-04 的 2.2.2 就踩过这个坑。
  现在的补救：更新检查主路已改成 `@main`（分支内容，purge 可刷新），旧客户端靠
  三路降级兜底；但发版流程仍必须遵守「先提交版本号，再打 tag」。发版后照常
  purge `@latest` 与 `@main` 两条 `version.json`。

- 每次新版本号发版均**新建**一个独立 Release 和 Tag（同版本号补传附件时沿用该页覆盖更新）。

- 历史版本补传附件用 `python tools/release.py --backfill --tag v3.3.5 --asset <文件>`
  （可多次 `--asset`）：必须显式给 `--tag` 与 `--asset`，远端 tag 必须已存在且其
  `web/version.json` 与 tag 版本一致、对应 Release 页面已存在；只删旧同名附件并重新上传
  （不改标题/正文/`latest`，不 purge，不回读 CDN），`SHA256SUMS.txt` 按本次传入附件重算。

- **保留最近 5 个 Release 和 Tag**（2026-12-17 起调整，取代原先只留 1 个的规矩）。
  发版成功、附件回读验证通过后，跑清理脚本保留最近 5 个版本、删掉更早的旧 Release 和 Tag：

  ```bash
  python tools/prune_releases.py --dry-run   # 先看保留清单与待删项
  python tools/prune_releases.py             # 默认保留最近 5 个（可用 --keep-count N 调整）
  ```

  理由：
  1. 保留最近 5 个历史版本方便用户在新版遇到兼容问题时回退。
  2. 超出 5 个的更早版本继续清理，避免 Releases 页过长和早期历史包堆积。
  3. 更新检查主路读 `@main`，兜底读 `@latest`；发版后照常 purge 两条 jsDelivr 路径即可。
- 发版后**立刻 purge 两条 jsDelivr 路径**（`@latest` 是主路，`@main` 是兜底），
  否则「检查更新」会读到旧版本。实测 purge 后 12 秒即读到新版本号：

  ```bash
  curl -sS "https://purge.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json"
  curl -sS "https://purge.jsdelivr.net/gh/SnowyFRX/HFUTone@main/web/version.json"
  ```
  返回 `"status": "finished"` 即生效。

## 提交习惯

- **提交、推送、移动 tag 之前必须先问过用户**，得到明确同意再执行。不要自己
  commit / push / `git tag -f`。
- **提交信息使用 Conventional Commits 简洁中文格式**：`<type>: <摘要>`，如 `feat:`、`fix:`、`refactor:`、`docs:`、`test:`、`chore:`，一两句话说清改动目的。
- 入库前确认没有 `.config/`（含 cookie、登录日志）、`dist/`、`vendor/ffmpeg/`。
- 常用：`git add -A && git commit -m "fix: ..."`，不要 `--amend` 已经推送过的提交。

## 教务与 CI 实测避坑

- **测试时间必须时区无关**：`tests/` 中涉及本地时间窗（如深夜休眠 23:30–07:00）的断言必须用 `time.mktime(...)` 按本地时区构造，禁止写死 CST 时间戳（GitHub Actions 为 UTC，直接写死会导致 CI 红）。
- **HFUT eams5 教务实测结论**：
  - `POST /ws/schedule-table/datum` 必须提交对象 `{"lessonIds": [...], "studentId": ..., "weekIndex": ""}`，不能只传裸数组（会 500）。
  - 节次定位以真实 `startTime / endTime` 为准，不要直接信任 eams5 返回的 `startUnit`（实测多门课恒为 `1`）。
  - 直连换 ticket 必须用干净 Cookie 罐隔离 `cas.hfut.edu.cn`，并保留 `jxglstu.hfut.edu.cn` 全部 Cookie（含 `SESSION` 与负载均衡粘性 `SRVID`）。
  - 本校教务处（`jwc.hfut.edu.cn`）通知列表结构为 `<a class="l3-news--item">`，日期拆在 `.l3-news--month` 与 `.l3-news--day`。
