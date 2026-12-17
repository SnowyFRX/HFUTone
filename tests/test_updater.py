"""updater 的自检：版本比较、三路降级、缓存命中、不误报。

不联网：所有请求都替换成假响应。真实可达性靠 build 后的手动检查，
这里只保证逻辑正确。

远端版本一律从本地 web/version.json 推出来（patch+1 / patch-1），不写死：
以前写死过 1.5.0，本地升到 1.5.2 之后这条断言就恒假，而没人跑，烂了两版。
"""
import json
import sys
import atexit
import shutil
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import updater


def _mktmp(tag: str = 't') -> Path:
    """建一个跑完自动删的临时目录。

    以前直接 mkdtemp() 不清理，一次 check_all 留几个，
    十天堆出 2000 多个目录（2026-12-15 清理）。
    prefix 带 hfutone- 是为了让 .gitignore 的 hfutone-*/ 兜住漏网的情况。
    """
    p = Path(tempfile.mkdtemp(prefix='hfutone-%s-' % tag))
    atexit.register(shutil.rmtree, p, True)
    return p

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


def bump(ver, delta=1):
    """只动 patch 一位：1.5.2 +1 -> 1.5.3。不足三位补 0。"""
    t = list(updater.ver_tuple(ver))
    while len(t) < 3:
        t.append(0)
    t[2] = max(0, t[2] + delta)
    return '.'.join(str(x) for x in t)


def older_of(ver):
    """造一个确定比 ver 小的版本，用来测 cdn 缓存滞后。"""
    t = list(updater.ver_tuple(ver))
    while len(t) < 3:
        t.append(0)
    if t[2] > 0:
        t[2] -= 1
    elif t[1] > 0:
        t[1] -= 1
        t[2] = 9
    elif t[0] > 0:
        t[0] -= 1
        t[1] = 9
        t[2] = 9
    else:
        return '0.0.0'
    return '.'.join(str(x) for x in t)


class Resp:
    def __init__(self, status=200, body=''):
        self.status = status
        self.body = body


WEB = Path('web')
version_file = WEB / 'version.json'
LOCAL = ''
try:
    LOCAL = str(json.loads(version_file.read_text('utf-8')).get('version') or '')
except (OSError, ValueError):
    pass
NEXT = bump(LOCAL, +1)
OLDER = older_of(LOCAL)

print('--- 0. 本地版本可读，且能造出上下两个版本 ---')
check(bool(LOCAL), 'web/version.json 里有版本号（%s）' % (LOCAL or '空'))
check(updater.ver_tuple(NEXT) > updater.ver_tuple(LOCAL),
      '构造的下一版 %s 比本地新' % NEXT)
check(updater.ver_tuple(OLDER) < updater.ver_tuple(LOCAL),
      '构造的旧版 %s 比本地旧' % OLDER)

print('--- 1. 版本比较按数字段，不按字符串 ---')
check(updater.ver_tuple('v1.4.10') > updater.ver_tuple('1.4.4'), '1.4.10 > 1.4.4')
check(updater.ver_tuple('1.4.4') == updater.ver_tuple('v1.4.4'), 'v 前缀只剥一次')
check(updater.ver_tuple('1.4') < updater.ver_tuple('1.4.1'), '缺位补 0')
check(updater.ver_tuple('') == (0,), '空串不炸')

print('--- 2. 降级：jsdelivr 挂了走 atom ---')
tmp = _mktmp('updater')
updater.core.CONFIG_DIR = tmp

calls = []


def fake(method, url, **kw):
    calls.append(url)
    if 'jsdelivr' in url:
        return Resp(0, '')                      # 主路挂掉
    if 'releases.atom' in url:                  # 备用路：atom feed
        return Resp(200, '<feed><entry><link href="https://github.com/SnowyFRX/'
                         'HFUTone/releases/tag/v%s"/></entry></feed>' % NEXT)
    return Resp(0, '')


updater.core.request = fake
out = updater.check(WEB, force=True)
check(out.get('ok') is True, '整体 ok')
check(out.get('source') == 'atom', '降级到 atom（实际 %s）' % out.get('source'))
check(out.get('hasNew') is True, '远端 %s 比本地 %s 新' % (NEXT, LOCAL))
check(out.get('latest') == NEXT, 'latest 报的是远端那个版本')
check('jsdelivr' in calls[0] and any('atom' in c for c in calls), '按顺序尝试')

print('--- 2b. 远端与本地同版本：不提示更新 ---')


def same(*a, **k):
    return Resp(200, '<feed><entry><link href="https://github.com/SnowyFRX/'
                     'HFUTone/releases/tag/v%s"/></entry></feed>' % LOCAL)


updater.core.request = same
out = updater.check(WEB, force=True)
check(out.get('ok') is True, '仍然 ok')
check(out.get('hasNew') is False, '同版本不提示更新')
check(out.get('latest') == LOCAL, 'latest 与本地一致')
check(out.get('stale') is False, '不算 stale')

print('--- 2c. 远端比本地旧（cdn 滞后）：不提示、也不倒退 ---')


def older_src(*a, **k):
    return Resp(200, json.dumps({'version': OLDER, 'release': 'https://x'}))


updater.core.request = older_src
out = updater.check(WEB, force=True)
check(out.get('ok') is True, '仍然 ok')
check(out.get('hasNew') is False, '旧版本不提示更新')
check(out.get('latest') == LOCAL, 'latest 回落到本地 %s' % LOCAL)
check(out.get('stale') is True, '标了 stale')

print('--- 2d. 本地版本文件缺失：不误报 ---')
empty = _mktmp('updater')
out = updater.check(empty, force=True)
check(out.get('ok') is False, '不给 ok')
check(out.get('error') == '本地版本缺失', '错误文案可展示')
check(out.get('hasNew') is not True, '不会报「有新版本」')

print('--- 3. 缓存：TTL 内不再请求 ---')
calls.clear()
updater.core.request = fake
updater.check(WEB, force=True)                  # 先写一份缓存
calls.clear()
again = updater.check(WEB, force=False)
check(again.get('cached') is True, '第二次命中缓存')
check(not calls, '缓存命中时没有发请求')
forced = updater.check(WEB, force=True)
check(forced.get('cached') is False, 'force=True 绕过缓存')

print('--- 3b. 装上新版后，旧缓存必须失效 ---')
fake_dir = _mktmp('updater')
(fake_dir / 'version.json').write_text(
    json.dumps({'version': '1.4.4', 'code': 0}), 'utf-8')


def _src(*a, **k):
    return Resp(200, json.dumps({'version': '1.4.5', 'release': 'https://x'}))


updater.core.request = _src
old = updater.check(fake_dir, force=False)
check(old.get('hasNew') is True, '本地 1.4.4 时判定有新版本')
(fake_dir / 'version.json').write_text(
    json.dumps({'version': '1.4.6', 'code': 0}), 'utf-8')
newer = updater.check(fake_dir, force=False)
check(newer.get('cached') is False, '当前版本变了，缓存不命中')
check(newer.get('hasNew') is False, '本地 1.4.6 不再提示 1.4.5')
check(newer.get('latest') == '1.4.6', 'latest 不倒退到 1.4.5')

print('--- 4. 三路全挂：返回 ok=False 而不是抛异常 ---')
updater.core.request = lambda *a, **k: Resp(0, '')


def boom(*a, **k):
    raise OSError('no network')


updater.core.request = boom
bad = updater.check(WEB, force=True)
check(bad.get('ok') is False, '全挂时 ok=False')
check(bad.get('error') == '检查失败', '给出可展示的错误文案')

print('--- 5. 有新版本时自动拉取 docs/release-<ver>.md 更新内容 ---')


def with_changelog(method, url, **kw):
    if 'version.json' in url:
        return Resp(200, json.dumps({
            'version': NEXT,
            'notes': '简短摘要',
            'release': f'https://github.com/SnowyFRX/HFUTone/releases/tag/v{NEXT}',
        }))
    if f'release-{NEXT}.md' in url:
        return Resp(200, f'# HFUTone {NEXT}\n\n## 新功能\n- 支持应用内更新\n')
    return Resp(404, '')


updater.core.request = with_changelog
out_cl = updater.check(WEB, force=True)
check(out_cl.get('ok') is True and out_cl.get('hasNew') is True, '拉取更新日志时仍判定有新版本')
check('支持应用内更新' in (out_cl.get('changelog') or ''), '返回了完整的 markdown 更新日志')
check(out_cl.get('assetName') in (f'HFUTone-{NEXT}.apk', f'HFUTone-{NEXT}-win64.zip'),
      '返回了对应平台的附件名（%s）' % out_cl.get('assetName'))

print('--- 6. 镜像列表、ZIP/APK 魔数校验、已下载安装包直接 ready ---')
cands_and = updater.download_candidates(NEXT, 'android')
cands_win = updater.download_candidates(NEXT, 'windows')
check(len(cands_and) >= 2 and cands_and[0][1].endswith(f'HFUTone-{NEXT}.apk'),
      '安卓下载源包含国内镜像与 APK 附件')
check(len(cands_win) >= 2 and cands_win[-1][0] == 'github'
      and cands_win[-1][1].endswith(f'HFUTone-{NEXT}-win64.zip'),
      '桌面下载源以 GitHub 直连兜底且对应 win64.zip')

dl_tmp = _mktmp('updater')
updater.core.CONFIG_DIR = dl_tmp
bad_pkg = dl_tmp / 'updates' / f'HFUTone-{NEXT}.apk'
bad_pkg.parent.mkdir(parents=True, exist_ok=True)
bad_pkg.write_bytes(b'<html>502 Bad Gateway</html>' * 30000)
check(not updater._is_valid_package(bad_pkg), '拒绝 HTML 错误页伪装的安装包')

trunc_pkg = dl_tmp / 'updates' / f'HFUTone-{NEXT}.apk'
trunc_pkg.write_bytes(b'PK\x03\x04' + b'\x00' * (600 * 1024))
check(not updater._is_valid_package(trunc_pkg), '拒绝中途断流的半截残损 APK（防 packageInfo is null）')

no_manifest_pkg = dl_tmp / 'updates' / f'HFUTone-{NEXT}.apk'
with zipfile.ZipFile(no_manifest_pkg, 'w', compression=zipfile.ZIP_STORED) as zf:
    zf.writestr('dummy.bin', b'\x55' * (600 * 1024))
check(not updater._is_valid_package(no_manifest_pkg), '拒绝缺失 AndroidManifest.xml 的非法 APK')

good_pkg = dl_tmp / 'updates' / f'HFUTone-{NEXT}.apk'
with zipfile.ZipFile(good_pkg, 'w', compression=zipfile.ZIP_STORED) as zf:
    zf.writestr('AndroidManifest.xml', b'<manifest/>')
    zf.writestr('classes.dex', b'\x64' * (600 * 1024))
check(updater._is_valid_package(good_pkg), '合法完整 APK（中央目录 + AndroidManifest.xml + 体积）通过校验')

st_ready = updater.start_download(NEXT, platform='android')
check(st_ready.get('ok') is True and st_ready.get('state') == 'ready',
      '本地已有有效 APK 时直接返回 ready 不重复下载')
opened = updater.open_downloaded()
check(opened.get('ok') is True
      and opened.get('scheme') == f'hfutone://install-apk?file=HFUTone-{NEXT}.apk',
      '安卓 open_downloaded 返回安装 scheme')

print('--- 7. @main 领先于已发布 Release 且附件 404 时自动回退到已发布版本 ---')
NEXT2 = bump(LOCAL, +2)
_orig_probe_asset = updater._probe_release_asset


def _main_ahead_req(method, url, **kw):
    if '@main/web/version.json' in url:
        return Resp(200, json.dumps({'version': NEXT2, 'release': f'https://x/v{NEXT2}'}))
    if '@latest/web/version.json' in url:
        return Resp(200, json.dumps({'version': NEXT, 'release': f'https://x/v{NEXT}'}))
    if 'releases.atom' in url:
        return Resp(200, f'<feed><entry><link href="https://github.com/SnowyFRX/HFUTone/releases/tag/v{NEXT}"/></entry></feed>')
    return Resp(404, '')


updater.core.request = _main_ahead_req
updater._probe_release_asset = lambda ver, plat: (False if ver == NEXT2 else True)
try:
    fb = updater.check(WEB, force=True)
    check(fb.get('ok') is True and fb.get('latest') == NEXT,
          f'@main 的 {NEXT2} 尚未上传附件(404)时应回退到已发布的 {NEXT}，实际 {fb.get("latest")}')
    updater._probe_release_asset = lambda ver, plat: True
    ok_new = updater.check(WEB, force=True)
    check(ok_new.get('ok') is True and ok_new.get('latest') == NEXT2,
          f'{NEXT2} 附件已就绪时应正常提示 {NEXT2}，实际 {ok_new.get("latest")}')
finally:
    updater._probe_release_asset = _orig_probe_asset

print('--- 8. 国内加速镜像兜底与具体失败原因透出 ---')


def _domestic_only(method, url, **kw):
    if 'gh-proxy.com' in url and 'version.json' in url:
        return Resp(200, json.dumps({
            'version': NEXT, 'notes': '国内镜像返回',
            'release': f'https://github.com/SnowyFRX/HFUTone/releases/tag/v{NEXT}',
        }))
    if 'gh-proxy.com' in url and f'release-{NEXT}.md' in url:
        return Resp(200, f'# HFUTone {NEXT}\n- 国内镜像更新日志\n')
    return Resp(0, '')


updater.core.request = _domestic_only
updater._probe_release_asset = lambda ver, plat: True
try:
    dom = updater.check(WEB, force=True)
    check(dom.get('ok') is True and dom.get('latest') == NEXT,
          'jsdelivr 与 atom 全挂时可通过国内 gh-proxy 镜像拿到新版')
    check(dom.get('source') == 'gh-proxy-main',
          f'命中来源为 gh-proxy-main（实际 {dom.get("source")}）')
    check('国内镜像更新日志' in (dom.get('changelog') or ''),
          '更新日志也能通过国内镜像拉取')
finally:
    updater._probe_release_asset = _orig_probe_asset

updater.core.request = lambda *a, **k: Resp(0, '')
bad_net = updater.check(WEB, force=True)
check(bad_net.get('ok') is False and '网络不可达' in (bad_net.get('detail') or ''),
      f'网络全断时返回具体原因而非笼统无数据（实际 {bad_net.get("detail")}）')

print()
if fails:
    print(f'{len(fails)} 条不通过')
    sys.exit(1)
print('updater 自检全部通过')