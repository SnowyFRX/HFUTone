"""跑一遍 tests/ 下的全部自检脚本，给发布闸门和 CI 用。

为什么要有这个：tests/ 里 11 个脚本是 print + fails 列表的老式自检，
不依赖 pytest，也从来没进过任何自动流程 —— test_updater 里那条「1.5.0
比本地新」就这样恒假了两个版本没人发现。这里给它们一个统一入口，
退出码就是结论，谁调用都只看 0 还是 1。

用法：
    python tools/check_all.py             # 全跑，任何一条红就退出 1
    python tools/check_all.py --list      # 只列出会跑哪些
    python tools/check_all.py --quiet     # 只在失败时打详情（给打包脚本用）
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
TESTS = HERE / 'tests'
TIMEOUT = 180


def scripts() -> list[Path]:
    return sorted(TESTS.glob('test_*.py'))


def run_one(path: Path) -> tuple[int, str, float]:
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONPATH'] = os.pathsep.join([str(HERE / 'src'), str(HERE / 'web')])
    t0 = time.time()
    try:
        p = subprocess.run(
            [sys.executable, str(path)],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=TIMEOUT, env=env, cwd=str(HERE),
        )
        return p.returncode, (p.stdout or '') + (p.stderr or ''), time.time() - t0
    except subprocess.TimeoutExpired:
        return 124, f'超时（{TIMEOUT}s 没跑完）', time.time() - t0
    except OSError as exc:
        return 125, f'起不来：{exc}', time.time() - t0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--quiet', action='store_true', help='只在失败时打印详情')
    ap.add_argument('--list', action='store_true', help='只列出脚本名，不执行')
    args = ap.parse_args()

    files = scripts()
    if not files:
        print('tests/ 下没有 test_*.py —— 这道闸等于没有', file=sys.stderr)
        return 1
    if args.list:
        for f in files:
            print(f.name)
        return 0

    bad: list[tuple[str, str]] = []
    for f in files:
        rc, out, dt = run_one(f)
        if rc != 0:
            bad.append((f.name, out))
        if not args.quiet:
            print(f'[{"PASS" if rc == 0 else "FAIL"}] {f.name:<24} {dt:5.1f}s')

    print()
    if bad:
        for name, out in bad:
            print(f'===== {name} =====')
            print('\n'.join(out.strip().splitlines()[-20:]))
            print()
        print(f'{len(files) - len(bad)}/{len(files)} 通过，{len(bad)} 个失败')
        return 1

    print(f'{len(files)}/{len(files)} 全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())