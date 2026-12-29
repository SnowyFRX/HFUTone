"""server_creds.py —— 本地凭据加密存储与跨校凭据隔离。

通过 `_sv()` 延迟读取 `server` 模块的路径与状态对象，保持单测对
`server.CRED_DIR`、`server.CRED_FILE`、`server.AHU_CRED_FILE`、
`server.CARD_CRED_FILE` 等的 monkeypatch 行为与拆分前一致。
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sys
from pathlib import Path

import jwapi
import yktcore


def _sv():
    mod = sys.modules.get('server')
    return mod if mod is not None else sys.modules['__main__']


def _enc_secret(plain: str) -> str:
    if not plain:
        return ''
    enc = yktcore._dpapi(plain.encode('utf-8'), False)
    if enc:
        return 'enc:' + base64.b64encode(enc).decode('ascii')
    return plain


def _dec_secret(raw: str) -> str:
    if not raw:
        return ''
    if isinstance(raw, str) and raw.startswith('enc:'):
        try:
            plain = yktcore._dpapi(base64.b64decode(raw[4:]), True)
            return plain.decode('utf-8', 'replace') if plain else ''
        except (ValueError, OSError):
            return ''
    return str(raw)


def _migrate_legacy_creds() -> None:
    """旧凭据迁移：web 相邻 .config/creds.json → 持久配置目录 jw-creds.json。

    安卓每次升级解压 assets 时旧位置不可靠（凭据丢失 → 教务失活后被迫重输
    账号密码）；yktcore.CONFIG_DIR 与 ykt.json 同目录，跨版本持久。
    只迁移一次：新文件存在即跳过，不覆盖。
    """
    sv = _sv()
    try:
        if sv.CRED_FILE.exists() or not sv.LEGACY_CRED_FILE.exists():
            return
        sv.CRED_DIR.mkdir(parents=True, exist_ok=True)
        shutil.copy2(sv.LEGACY_CRED_FILE, sv.CRED_FILE)
        yktcore.log('[教务] 旧凭据已迁移到持久配置目录')
    except OSError:
        pass


def read_creds() -> tuple[str, str]:
    """读取凭据：先看自己的配置文件（兼容 enc: 密文与旧版明文），再回落到原程序的注册表项。

    首次调用时把旧位置（web 相邻 .config/creds.json，安卓升级解压不可靠）
    的凭据迁移到持久配置目录，之后教务失活就能用保存的凭据自动重登。
    """
    sv = _sv()
    _migrate_legacy_creds()
    try:
        if sv.CRED_FILE.exists():
            blob = json.loads(sv.CRED_FILE.read_text('utf-8'))
            u = str(blob.get('username') or '')
            p = _dec_secret(blob.get('password') or '')
            if u and p:
                return u, p
    except (OSError, ValueError):
        pass
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, sv.REG_PATH) as k:
            u = winreg.QueryValueEx(k, 'Username')[0]
            p = _dec_secret(winreg.QueryValueEx(k, 'Password')[0])
            return str(u), str(p)
    except Exception:
        return os.environ.get('HFUT_USER', ''), os.environ.get('HFUT_PASS', '')


def write_creds(username: str, password: str) -> str:
    """保存凭据：使用 DPAPI 加密密码写入配置文件，不再把明文同步进注册表。

    返回实际使用的存储位置，便于前端提示。
    """
    sv = _sv()
    enc_pw = _enc_secret(password)
    try:
        _atomic_write_secret_json(sv.CRED_FILE, {
            'username': username, 'password': enc_pw,
        })
        return 'file'
    except OSError:
        pass
    # 配置文件不可写时才退回注册表（同样写密文）
    try:
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, sv.REG_PATH, 0, winreg.KEY_WRITE) as k:
            winreg.SetValueEx(k, 'Username', 0, winreg.REG_SZ, username)
            winreg.SetValueEx(k, 'Password', 0, winreg.REG_SZ, enc_pw)
        return 'registry'
    except Exception:
        return 'none'


def read_ahu_creds() -> tuple[str, str]:
    """读取安大教务独立凭据（.config/jw-creds-ahu.json），与合工大及校园卡完全隔离。"""
    sv = _sv()
    try:
        if sv.AHU_CRED_FILE.exists():
            blob = json.loads(sv.AHU_CRED_FILE.read_text('utf-8'))
            u = str(blob.get('username') or '')
            p = _dec_secret(blob.get('password') or '')
            if u and p:
                return u, p
    except (OSError, ValueError):
        pass
    return '', ''


def _atomic_write_secret_json(path: Path, payload: dict) -> None:
    """原子写入凭据 JSON，并在 POSIX/Android 下收紧为 0600 权限。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False), 'utf-8')
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def write_ahu_creds(username: str, password: str) -> None:
    sv = _sv()
    try:
        _atomic_write_secret_json(sv.AHU_CRED_FILE, {
            'username': username, 'password': _enc_secret(password),
        })
    except OSError as exc:
        yktcore.log(f'[教务] 安大凭据保存失败：{exc}')


def clear_ahu_creds() -> None:
    """扫码切换到不同/未知安大账号时清除本机保存的旧教务密码，防会话过期后静默切回旧账号。"""
    sv = _sv()
    try:
        if sv.AHU_CRED_FILE.exists():
            sv.AHU_CRED_FILE.unlink()
    except OSError as exc:
        yktcore.log(f'[教务] 安大凭据清理失败：{exc}')


def read_active_jw_creds() -> tuple[str, str]:
    """按当前生效学校返回对应教务凭据，杜绝跨校串用。"""
    sv = _sv()
    jw_obj = getattr(sv, 'JW', None)
    if jw_obj is not None:
        sc = getattr(jw_obj, 'school', 'hfut')
    else:
        sc = jwapi.normalize_school((sv.read_settings().get('jw') or {}).get('school'))
    if sc == 'ahu':
        return sv.read_ahu_creds()
    if sc == 'none':
        return '', ''
    return sv.read_creds()


def read_card_creds() -> tuple[str, str]:
    """安大校园卡凭据：密码为「智慧安大」CAS 密码，学号缺省仅沿用安大教务学号。"""
    sv = _sv()
    user, pwd = '', ''
    try:
        if sv.CARD_CRED_FILE.exists():
            blob = json.loads(sv.CARD_CRED_FILE.read_text('utf-8'))
            user = str(blob.get('username') or '')
            pwd = _dec_secret(blob.get('password') or '')
    except (OSError, ValueError):
        pass
    if not user:
        user = sv.read_ahu_creds()[0]
    return user, pwd


def write_card_creds(username: str, password: str) -> None:
    sv = _sv()
    try:
        _atomic_write_secret_json(sv.CARD_CRED_FILE, {
            'username': username, 'password': _enc_secret(password),
        })
    except OSError as exc:
        yktcore.log(f'[校园卡] 凭据保存失败：{exc}')


def clear_card_creds() -> None:
    """退出校园卡时清除本机保存的智慧安大密码，防止下次进入又静默自动重登。"""
    sv = _sv()
    try:
        if sv.CARD_CRED_FILE.exists():
            sv.CARD_CRED_FILE.unlink()
    except OSError as exc:
        yktcore.log(f'[校园卡] 凭据清理失败：{exc}')


def _has_existing_user_data() -> bool:
    """检测是否已有真实账号或课表缓存（不看 settings.json，避免引导中途杀后台被误判老用户）。

    注意 ykt.json 在全新安装首次启动就会被写入 device_uuid（仅此一项不是用户数据），
    所以不能只看文件存在/大小，必须确认里面有登录态或已签记录，否则首次启动引导
    永远会被误判成老用户而跳过。
    """
    cred_dir = _sv().CRED_DIR
    try:
        ykt_path = cred_dir / 'ykt.json'
        if ykt_path.exists():
            raw = json.loads(ykt_path.read_text('utf-8'))
            if isinstance(raw, dict):
                user = raw.get('user')
                checked = raw.get('checked')
                if (str(raw.get('cookie') or '').strip()
                        or str(raw.get('app_cookie') or '').strip()
                        or (isinstance(user, dict) and bool(user))
                        or (isinstance(checked, dict) and bool(checked))):
                    return True
    except (OSError, ValueError):
        pass
    for p in (cred_dir / 'jw-creds.json', cred_dir / 'jw-creds-ahu.json',
              cred_dir / 'card-creds.json', cred_dir / 'cx.json',
              cred_dir / 'cx-accounts.json', cred_dir / 'jw-cache.json',
              cred_dir / 'jw-cache-ahu.json'):
        try:
            if p.exists() and p.stat().st_size > 2:
                return True
        except OSError:
            pass
    return False
