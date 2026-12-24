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

print('--- 9. 远端 mirrors.json 解析与安全校验 ---')
_tpl0 = updater.DOWNLOAD_MIRRORS[0][1]
_tpl1 = updater.DOWNLOAD_MIRRORS[1][1]
raw_mirrors = json.dumps({
    'mirrors': [
        {'name': 'fast-a', 'template': _tpl0},
        {'name': 'bad-http', 'template': _tpl0.replace('https:', 'http:')},
        {'name': 'bad-no-var', 'template': _tpl0.replace('{url}', 'file')},
        {'name': 'bad name!', 'template': _tpl1},
        {'name': 'fast-b', 'template': _tpl1},
    ]
})
parsed_m = updater._parse_mirrors_json(raw_mirrors)
check([m for m, _ in parsed_m] == ['fast-a', 'fast-b', 'github'],
      f'过滤非 https/非法模板并自动补齐 github 兜底（实际 {[m for m, _ in parsed_m]}）')

print('--- 10. 稳态测速与 Range 探测 ---')
pkg_tmp = _mktmp('updater-chunk')
sample_apk = pkg_tmp / 'sample.apk'
with zipfile.ZipFile(sample_apk, 'w', compression=zipfile.ZIP_STORED) as zf:
    zf.writestr('AndroidManifest.xml', b'<manifest/>')
    zf.writestr('classes.dex', bytes(i % 251 for i in range(680 * 1024)))
pkg_bytes = sample_apk.read_bytes()
pkg_sha = updater._sha256_file(sample_apk)
_cand_urls = updater.download_candidates(NEXT, 'android')
_u_range = _cand_urls[0][1]
_u_200 = _cand_urls[1][1]
_u_html = _cand_urls[2][1]


class _FakeHTTPResp:
    def __init__(self, status: int, data: bytes, headers: dict):
        self.status = status
        self._data = data
        self._pos = 0
        self.headers = headers

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            out = self._data[self._pos:]
            self._pos = len(self._data)
            return out
        out = self._data[self._pos:self._pos + n]
        self._pos += len(out)
        return out

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_orig_urlopen = updater.urllib.request.urlopen


def _parse_range_hdr(req) -> tuple[int, int] | None:
    rng = req.get_header('Range') or ''
    if not rng.startswith('bytes='):
        return None
    s, _, e = rng[6:].partition('-')
    start = int(s) if s.isdigit() else 0
    end = int(e) if e.isdigit() else (len(pkg_bytes) - 1)
    return start, min(end, len(pkg_bytes) - 1)


def _fake_probe_open(req, timeout=15):
    u = req.full_url
    if u == _u_range:
        se = _parse_range_hdr(req) or (0, len(pkg_bytes) - 1)
        s, e = se
        slice_b = pkg_bytes[s:e + 1]
        return _FakeHTTPResp(206, slice_b, {
            'Content-Range': f'bytes {s}-{e}/{len(pkg_bytes)}',
            'Content-Length': str(len(slice_b)),
        })
    if u == _u_200:
        return _FakeHTTPResp(200, pkg_bytes, {
            'Content-Length': str(len(pkg_bytes)),
        })
    return _FakeHTTPResp(200, b'<html>error</html>', {'Content-Length': '18'})


updater.urllib.request.urlopen = _fake_probe_open
try:
    pr1 = updater._probe_mirror_detail(('m-range', _u_range))
    pr2 = updater._probe_mirror_detail(('m-200', _u_200))
    pr3 = updater._probe_mirror_detail(('m-html', _u_html))
    check(pr1['supports_range'] is True and pr1['total'] == len(pkg_bytes) and pr1['speed'] > 0,
          '206 Range 镜像正确识别 supports_range、总大小与稳态速度')
    check(pr2['supports_range'] is False and pr2['total'] == len(pkg_bytes) and pr2['speed'] > 0,
          '仅支持 200 的镜像正确标记 supports_range=False')
    check(pr3['speed'] == 0.0 and bool(pr3['error']),
          '返回 HTML 错误页的镜像被测速直接淘汰')
finally:
    updater.urllib.request.urlopen = _orig_urlopen

print('--- 11. 多源并发分片下载、跨源故障转移与分片级断点续传 ---')
_orig_chunk_min = updater._CHUNK_MIN_TOTAL
_orig_chunk_small = updater._CHUNK_SIZE_SMALL
updater._CHUNK_MIN_TOTAL = 256 * 1024
updater._CHUNK_SIZE_SMALL = 128 * 1024
updater._dl_cancel.clear()

req_log: list[tuple[str, int, int]] = []
m1_failed_once = {'hit': False}


def _fake_chunk_open(req, timeout=15):
    u = req.full_url
    s, e = _parse_range_hdr(req) or (0, len(pkg_bytes) - 1)
    tag = 'm1' if u == _u_range else 'm2'
    req_log.append((tag, s, e))
    # 让 m1 在第 2 片（offset=256KB）模拟一次 502 故障，验证自动切到 m2 补齐
    if tag == 'm1' and s == 256 * 1024 and not m1_failed_once['hit']:
        m1_failed_once['hit'] = True
        raise updater.urllib.error.HTTPError(u, 502, 'Bad Gateway', {}, None)
    slice_b = pkg_bytes[s:e + 1]
    return _FakeHTTPResp(206, slice_b, {
        'Content-Range': f'bytes {s}-{e}/{len(pkg_bytes)}',
        'Content-Length': str(len(slice_b)),
    })


updater.urllib.request.urlopen = _fake_chunk_open
try:
    part_file = pkg_tmp / 'out.apk.part'
    meta_file = pkg_tmp / 'out.apk.part.meta'
    mirrors_arg = [
        {'mirror': 'm1', 'url': _u_range, 'speed': 800 * 1024.0,
         'supports_range': True, 'total': len(pkg_bytes)},
        {'mirror': 'm2', 'url': _u_200, 'speed': 600 * 1024.0,
         'supports_range': True, 'total': len(pkg_bytes)},
    ]
    ok_c, err_c, _ = updater._download_chunked(
        NEXT, part_file, len(pkg_bytes), mirrors_arg, expected_sha256=pkg_sha)
    check(ok_c is True and not err_c, f'多源并发分片下载成功并自动容错切换（err={err_c}）')
    check(updater._sha256_file(part_file) == pkg_sha, '拼装后的安装包 SHA-256 与原包逐字节一致')
    check(not meta_file.exists(), '下载完成后自动清理 .part.meta')

    # 分片级断点续传：预先写入第 0、1 片和 meta，验证只下载剩余分片
    resume_part = pkg_tmp / 'resume.apk.part'
    resume_meta = pkg_tmp / 'resume.apk.part.meta'
    with resume_part.open('wb') as f:
        f.truncate(len(pkg_bytes))
        f.seek(0)
        f.write(pkg_bytes[:256 * 1024])
    resume_meta.write_text(json.dumps({
        'version': NEXT,
        'total': len(pkg_bytes),
        'chunk_size': 128 * 1024,
        'done': [0, 1],
    }), 'utf-8')
    req_log.clear()
    ok_r, err_r, _ = updater._download_chunked(
        NEXT, resume_part, len(pkg_bytes), mirrors_arg, expected_sha256=pkg_sha)
    check(ok_r is True and not err_r, f'分片级断点续传成功（err={err_r}）')
    check(all(s >= 256 * 1024 for _, s, _ in req_log),
          '已完成的前两片未被重复下载')
    check(updater._sha256_file(resume_part) == pkg_sha, '断点续传拼装结果 SHA-256 一致')
finally:
    updater.urllib.request.urlopen = _orig_urlopen
    updater._CHUNK_MIN_TOTAL = _orig_chunk_min
    updater._CHUNK_SIZE_SMALL = _orig_chunk_small

# 7) SHA256SUMS.txt 解析 + 镜像失败冷却缓存
sums_sample = (
    f'{pkg_sha}  HFUTone-{NEXT}.apk\n'
    f'{"0" * 64} *HFUTone-{NEXT}-win64.zip\n'
    'not-a-sha  HFUTone-bad.apk\n'
)
check(updater._parse_sha256sums(sums_sample, f'HFUTone-{NEXT}.apk') == pkg_sha,
      'SHA256SUMS.txt 正确提取目标 APK 校验和')
check(updater._parse_sha256sums(sums_sample, f'HFUTone-{NEXT}-win64.zip') == '0' * 64,
      'SHA256SUMS.txt 兼容二进制前缀 *')
check(updater._parse_sha256sums(sums_sample, 'HFUTone-bad.apk') == '',
      'SHA256SUMS.txt 拒绝非法长度哈希')

_orig_req_m = updater.core.request
_mirror_hits = {'n': 0}
def _fail_mirror_req(*_a, **_kw):
    _mirror_hits['n'] += 1
    raise RuntimeError('offline')
updater._mirror_cache = None
updater._mirror_fail_until = 0.0
updater.core.request = _fail_mirror_req
try:
    m1 = updater._load_remote_mirrors()
    hits_after_1 = _mirror_hits['n']
    m2 = updater._load_remote_mirrors()
    check(bool(m1) and m1 == m2, '远端镜像配置拉取失败时平滑回退内置列表')
    check(hits_after_1 == len(updater._MIRROR_CONFIG_URLS) and _mirror_hits['n'] == hits_after_1,
          '远端镜像拉取失败写入冷却缓存，短时间不重复阻塞重试')
finally:
    updater.core.request = _orig_req_m
    updater._mirror_cache = None
    updater._mirror_fail_until = 0.0

print('--- 12. 灵活更新：发现新版自动解除旧版 ready 锁死、单镜像 404 不误杀、reset/force 与分片回落单流 ---')
# 12a) 检测到 3.3.3 且已下载 ready，未安装；随后 3.3.4 发布并重检 -> 旧 ready 自动复位为 idle
flex_tmp = _mktmp('updater-flex')
updater.core.CONFIG_DIR = flex_tmp
old_apk = flex_tmp / 'updates' / f'HFUTone-{NEXT}.apk'
old_apk.parent.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(old_apk, 'w', compression=zipfile.ZIP_STORED) as zf:
    zf.writestr('AndroidManifest.xml', b'<manifest/>')
    zf.writestr('classes.dex', b'\x55' * (600 * 1024))

st_old_ready = updater.start_download(NEXT, platform='android')
check(st_old_ready.get('state') == 'ready' and st_old_ready.get('version') == NEXT,
      f'旧版 {NEXT} 已下载未安装处于 ready 状态')

_orig_req12 = updater.core.request
_orig_probe12 = updater._probe_release_asset
_orig_plat12 = updater.current_platform
updater.current_platform = lambda: 'android'
updater._probe_release_asset = lambda ver, plat: True
updater.core.request = lambda m, u, **kw: (
    Resp(200, json.dumps({'version': NEXT2, 'notes': '新版修复', 'release': f'https://x/v{NEXT2}'}))
    if 'version.json' in u else Resp(404, '')
)
try:
    res_new = updater.check(WEB, force=True)
    check(res_new.get('ok') is True and res_new.get('latest') == NEXT2,
          f'重检发现更新版本 {NEXT2}（实际 {res_new.get("latest")}）')
    check((res_new.get('download') or {}).get('state') == 'idle',
          f'发现 {NEXT2} 后旧版 {NEXT} 的 ready 状态自动清零不再锁死（实际 {res_new.get("download")}）')
    check(not old_apk.exists(), '安卓端自动清理旧版本未安装缓存包')
    check(bool(res_new.get('mirrorUrl')) and bool(res_new.get('mirrors')),
          'check() 返回 mirrorUrl 与可选镜像线路列表')
finally:
    updater.core.request = _orig_req12
    updater._probe_release_asset = _orig_probe12
    updater.current_platform = _orig_plat12

# 12b) reset_download 可显式丢弃本地已下载包并恢复 idle
with zipfile.ZipFile(old_apk, 'w', compression=zipfile.ZIP_STORED) as zf:
    zf.writestr('AndroidManifest.xml', b'<manifest/>')
    zf.writestr('classes.dex', b'\x55' * (600 * 1024))
updater.start_download(NEXT, platform='android')
rst = updater.reset_download(delete_file=True)
check(rst.get('ok') is True and rst.get('state') == 'idle' and not old_apk.exists(),
      'reset_download 清理本地残包并复位为 idle')

# 12c) _probe_release_asset：单个镜像 404 且源站超时时，不误杀刚发布的新版
_orig_req_p = updater.core.request
_orig_pm = updater._probe_asset_mirror
updater.core.request = lambda *a, **kw: Resp(28, '')   # GitHub 直连超时 -> None
_mirror_404_cnt = {'n': 0}
def _one_mirror_404(u):
    _mirror_404_cnt['n'] += 1
    return False if _mirror_404_cnt['n'] == 1 else None
updater._probe_asset_mirror = _one_mirror_404
try:
    check(updater._probe_release_asset(NEXT2, 'android') is None,
          '仅单个镜像 404 且直连超时时返回 None，不误判新版未发布')
    updater._probe_asset_mirror = lambda u: False
    check(updater._probe_release_asset(NEXT2, 'android') is False,
          '两个独立镜像一致返回 404 时才判定尚未发布')
finally:
    updater.core.request = _orig_req_p
    updater._probe_asset_mirror = _orig_pm

# 12d) _download_worker：分片中途失败（即使 had_chunks=True）自动清理并无缝回落单流下载成功
_orig_rank12 = updater._rank_mirrors_detailed
_orig_sha12 = updater._fetch_expected_sha256
_orig_chunk12 = updater._download_chunked
_orig_stream12 = updater._stream_urllib
_orig_cmin12 = updater._CHUNK_MIN_TOTAL
stream_called = {'n': 0}
updater._CHUNK_MIN_TOTAL = 1024
updater._rank_mirrors_detailed = lambda v, p, use_remote=True: [
    {'mirror': 'gh-proxy', 'url': _u_range, 'speed': 500 * 1024.0,
     'supports_range': True, 'total': len(pkg_bytes), 'error': ''},
]
updater._fetch_expected_sha256 = lambda *a, **kw: pkg_sha
def _fail_chunk_halfway(ver, part, total, mirrors, expected_sha256='', **kw):
    part.write_bytes(b'partial')
    part.with_suffix(part.suffix + '.meta').write_text('{}', 'utf-8')
    return False, 'Range 代理中途断开', True
def _ok_single_stream(url, part, mirror, resume=0, **kw):
    stream_called['n'] += 1
    part.write_bytes(pkg_bytes)
    return True, ''
updater._download_chunked = _fail_chunk_halfway
updater._stream_urllib = _ok_single_stream
try:
    dest12 = flex_tmp / 'updates' / f'HFUTone-{NEXT2}.apk'
    dest12.parent.mkdir(parents=True, exist_ok=True)
    updater._dl_cancel.clear()
    updater._dl_gen += 1
    updater._download_worker(NEXT2, 'android', dest12, gen=updater._dl_gen, cancel_ev=updater.threading.Event())
    st12 = updater.download_status()
    check(stream_called['n'] == 1 and st12.get('state') == 'ready' and dest12.is_file(),
          f'分片下载中途失败后自动切回单流并完成下载（state={st12.get("state")}）')
finally:
    updater._rank_mirrors_detailed = _orig_rank12
    updater._fetch_expected_sha256 = _orig_sha12
    updater._download_chunked = _orig_chunk12
    updater._stream_urllib = _orig_stream12
    updater._CHUNK_MIN_TOTAL = _orig_cmin12

print()
if fails:
    print(f'{len(fails)} 条不通过')
    sys.exit(1)
print('updater 自检全部通过')