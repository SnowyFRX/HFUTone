"""tests/test_ai_image.py —— AI 识图入参预处理（魔数 / 压缩 / 大小守卫）离线自检。

不联网：只调用 server.py 里的纯函数，验证图片格式识别与 4MB 守卫。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'web'))

import server as sv  # noqa: E402

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


print('--- 1. 魔数识别 ---')
check(sv._image_mime_from_magic(b'\xff\xd8\xff\xe0' + b'0' * 20) == 'image/jpeg', 'JPEG 魔数')
check(sv._image_mime_from_magic(b'\x89PNG\r\n\x1a\n' + b'0' * 20) == 'image/png', 'PNG 魔数')
check(sv._image_mime_from_magic(b'RIFF\x00\x00\x00\x00WEBP' + b'0' * 20) == 'image/webp', 'WEBP 魔数')
check(sv._image_mime_from_magic(b'GIF89a' + b'0' * 20) == 'image/gif', 'GIF 魔数')
check(sv._image_mime_from_magic(b'BM' + b'0' * 20) == 'image/bmp', 'BMP 魔数')
check(sv._image_mime_from_magic(b'not-an-image') == '', '未知格式返回空')

print('--- 2. 小图放行 ---')
small, mime, err = sv._prepare_ai_image(b'\xff\xd8\xff' + b'0' * 100)
check(small is not None and mime == 'image/jpeg' and err == '', '小 JPEG 原样放行')

print('--- 3. 空图 ---')
empty, mime2, err2 = sv._prepare_ai_image(b'')
check(empty is None and err2 == '', '空输入返回 None 且不报错')

print('--- 4. 4MB 守卫 ---')
big = b'\xff\xd8\xff' + b'0' * (5 * 1024 * 1024)
out, mime3, err3 = sv._prepare_ai_image(big)
check(out is None, '超过 4MB 返回 None')
check('4MB' in err3 or '过大' in err3, f'给出大小提示（{err3!r}）')

print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for m in fails:
        print('  -', m)
    sys.exit(1)
print('AI 识图预处理自检全部通过')