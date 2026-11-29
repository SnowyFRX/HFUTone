"""把最新构建产物同步到桌面，并且只保留这一版。

以前每构建一次就往桌面丢一对 apk/zip，几天下来桌面躺着一堆同版本不同后缀的
包，最容易装错。这里统一成一条规则：**桌面上只留当前这一对**。

用法：
    python tools/sync_desktop.py              # 后缀用当天日期
    python tools/sync_desktop.py --tag geo3   # 自定义后缀，如 1.5.2-geo3-20261129
    python tools/sync_desktop.py --dry-run    # 只说要删谁、复制谁

删的范围严格限定：`HFUTone-*.apk` 与 `HFUTone-*-win64.zip`；
`HFUTone-说明.txt` 这类其它文件不碰。
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
APK = HERE / 'android' / 'app' / 'build' / 'outputs' / 'apk' / 'release' / 'app-release.apk'
KEEP_NAME = 'HFUTone-说明.txt'


def version() -> str:
    gradle = HERE / 'android' / 'app' / 'build.gradle'
    try:
        m = re.search(r"versionName\s+'([^']+)'", gradle.read_text('utf-8'))
        if m:
            return m.group(1).strip()
    except OSError:
        pass
    return 'dev'


def latest_zip() -> Path | None:
    found = sorted(HERE.glob('HFUTone-*-win64.zip'), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def desktop() -> Path:
    for name in ('Desktop', 'Downloads'):
        p = Path.home() / name
        if p.is_dir():
            return p
    raise SystemExit('找不到桌面或下载目录')


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()[:16]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--tag', default='')
    ap.add_argument('--dry-run', action='store_true')
    args = ap.parse_args()

    if not APK.exists():
        print(f'没有 APK：{APK}，先跑一次安卓构建', file=sys.stderr)
        return 1
    zp = latest_zip()
    if zp is None:
        print('没有 win64 zip，先跑 python tools/make_release_zip.py', file=sys.stderr)
        return 1

    target = desktop()
    ver = version()
    tag = args.tag.strip() or date.today().strftime('%Y%m%d')
    apk_name = f'HFUTone-{ver}-{tag}.apk'
    zip_name = f'HFUTone-{ver}-{tag}-win64.zip'

    olds = [p for p in target.glob('HFUTone-*.apk')]
    olds += [p for p in target.glob('HFUTone-*-win64.zip')]
    olds = [p for p in olds if p.name not in (apk_name, zip_name)]

    print(f'目标目录：{target}')
    for p in olds:
        print(f'  删除 {p.name}')
    if not args.dry_run:
        for p in olds:
            try:
                p.unlink()
            except OSError as exc:
                print(f'  删不掉 {p.name}：{exc}', file=sys.stderr)

    for src, name in ((APK, apk_name), (zp, zip_name)):
        print(f'  复制 {name}  {src.stat().st_size:,} B')
        if not args.dry_run:
            shutil.copy2(src, target / name)

    if not args.dry_run:
        for name in (apk_name, zip_name):
            dst = target / name
            print(f'  {name}  {dst.stat().st_size:,} B  sha256 {sha(dst)}')
    print('完成：桌面上只保留这一版' if not args.dry_run else '（dry-run，没动文件）')
    return 0


if __name__ == '__main__':
    sys.exit(main())