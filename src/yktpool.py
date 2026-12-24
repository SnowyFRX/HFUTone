"""yktpool.py —— 雨课堂多账号池。

设计要点：

1. **每个账号一个独立 Store 文件**（`.config/ykt-acc-<id>.json`），
   互不共享 cookie / device_uuid / 登录态。这是多账号不串号的前提。
2. **没配多账号时完全走旧路径**（`.config/config.json` 的单例 Store），
   对现有用户零影响。
3. `request()` 的 identity 由 `Ykt` 实例自己持有，不再读模块级全局，
   所以多个实例可以真正并发。

账号元数据存在 `.config/ykt-accounts.json`（**不存 cookie**）。
"""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path

import yktapi
import yktcore as core

META_NAME = 'ykt-accounts.json'
STORE_PREFIX = 'ykt-acc-'
MAX_ACCOUNTS = 8
_ACCOUNT_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,40}$')


def is_valid_account_id(account_id: str) -> bool:
    return bool(_ACCOUNT_ID_RE.fullmatch(str(account_id or '').strip()))


class Account:
    __slots__ = ('id', 'name', 'userId', 'addedAt', 'lastUsedAt')

    def __init__(self, aid: str, name: str = '', user_id: str = '',
                 added_at: str = '', last_used: str = ''):
        self.id = aid
        self.name = name
        self.userId = user_id
        self.addedAt = added_at
        self.lastUsedAt = last_used

    def as_dict(self) -> dict:
        return {'id': self.id, 'name': self.name, 'userId': self.userId,
                'addedAt': self.addedAt, 'lastUsedAt': self.lastUsedAt}


class YktPool:
    """账号池。线程安全；实例懒创建。"""

    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else Path(core.CONFIG_DIR)
        self._meta_path = self.root / META_NAME
        self._lock = threading.RLock()
        self._accounts: dict[str, Account] = {}
        self._instances: dict[str, yktapi.Ykt] = {}
        self._active_id = ''
        self._legacy: yktapi.Ykt | None = None
        self._load()

    # ---------------------------------------------------------------- 元数据

    def _load(self) -> None:
        try:
            raw = json.loads(self._meta_path.read_text('utf-8'))
        except (OSError, ValueError):
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        for item in (raw.get('accounts') or []):
            if not isinstance(item, dict):
                continue
            aid = str(item.get('id') or '').strip()
            if not aid or not is_valid_account_id(aid):
                continue
            self._accounts[aid] = Account(
                aid,
                str(item.get('name') or ''),
                str(item.get('userId') or ''),
                str(item.get('addedAt') or ''),
                str(item.get('lastUsedAt') or ''),
            )
        self._active_id = str(raw.get('activeId') or '')

    def _save(self) -> bool:
        data = {
            'version': 1,
            'activeId': self._active_id,
            'accounts': [a.as_dict() for a in self._accounts.values()],
        }
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = self._meta_path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), 'utf-8')
            tmp.replace(self._meta_path)
            return True
        except OSError as exc:
            core.log(f'[账号池] 写入失败：{exc}')
            return False

    def has_accounts(self) -> bool:
        return bool(self._accounts)

    def has_account(self, account_id: str) -> bool:
        aid = str(account_id or '').strip()
        if not is_valid_account_id(aid):
            return False
        with self._lock:
            return aid in self._accounts

    def list(self, exclude_user_id: str = '') -> list[dict]:
        """账号列表（含 active 标记与登录态摘要）。

        传入 `exclude_user_id` 时自动过滤与主账号重复的旧迁移条目，
        避免「主账号固定为自己」模式下出现自己和自己重复帮签。
        """
        ex_uid = str(exclude_user_id or '').strip()
        with self._lock:
            out = []
            for aid, acc in self._accounts.items():
                y = self._instances.get(aid)
                store_user: dict = {}
                if y is None:
                    has_app = has_web = False
                    try:
                        st = core.Store(self.store_path(aid))
                        has_app = bool(st.get_app_cookie())
                        has_web = bool(st.get_cookie())
                        store_user = st.get_user() or {}
                    except Exception:                # noqa: BLE001
                        pass
                else:
                    has_app = bool(y.store.get_app_cookie())
                    has_web = bool(y.store.get_cookie())
                    store_user = y.store.get_user() or {}
                uid = str(acc.userId or store_user.get('userId') or '').strip()
                if ex_uid and uid and uid == ex_uid:
                    continue
                real_name = str(store_user.get('name') or '').strip()
                d = acc.as_dict()
                d['userId'] = uid
                if real_name and (not d['name'] or d['name'].startswith('账号')):
                    d['name'] = real_name
                d['realName'] = real_name
                d['active'] = (aid == self._active_id)
                d['hasApp'] = has_app
                d['hasWeb'] = has_web
                out.append(d)
            return out

    def create_helper(self, name: str = '', user_id: str = '') -> str:
        """直接建一个空白帮签副账号槽位（不复制主账号，不切换 active）。"""
        with self._lock:
            if len(self._accounts) >= MAX_ACCOUNTS:
                raise ValueError(f'最多 {MAX_ACCOUNTS} 个帮签账号')
            aid = 'acc_' + secrets.token_hex(4)
            now = time.strftime('%Y-%m-%dT%H:%M:%S%z')
            clean = str(name or '').strip()[:24] or f'室友{len(self._accounts) + 1}'
            self._accounts[aid] = Account(aid, clean, user_id=str(user_id or ''),
                                          added_at=now, last_used=now)
            self._save()
            return aid

    def update_user_meta(self, account_id: str, user: dict,
                         remark: str = '') -> None:
        """登录成功后同步副账号的真实姓名与 userId 到元数据。"""
        with self._lock:
            acc = self._accounts.get(account_id)
            if not acc:
                return
            uid = str((user or {}).get('userId') or '').strip()
            real_name = str((user or {}).get('name') or '').strip()
            rk = str(remark or '').strip()[:24]
            if uid:
                acc.userId = uid
            if rk:
                acc.name = rk
            elif real_name and (not acc.name or acc.name.startswith(('账号', '室友'))):
                acc.name = real_name[:24]
            acc.lastUsedAt = time.strftime('%Y-%m-%dT%H:%M:%S%z')
            self._save()

    def find_by_user_id(self, user_id: str) -> str:
        """按 userId 查找已有帮签槽位（同一室友重登复用旧槽位，不产生重复行）。"""
        uid = str(user_id or '').strip()
        if not uid:
            return ''
        with self._lock:
            for aid, acc in self._accounts.items():
                if acc.userId == uid:
                    return aid
                try:
                    u = core.Store(self.store_path(aid)).get_user() or {}
                    if str(u.get('userId') or '').strip() == uid:
                        return aid
                except Exception:                    # noqa: BLE001
                    pass
            return ''

    # ---------------------------------------------------------------- 实例

    def store_path(self, account_id: str) -> Path:
        aid = str(account_id or '').strip()
        if not is_valid_account_id(aid):
            raise ValueError(f'非法的帮签账号 ID: {aid!r}')
        return self.root / f'{STORE_PREFIX}{aid}.json'

    def get(self, account_id: str) -> yktapi.Ykt:
        """取某账号的 Ykt 实例（懒创建 + 缓存）。"""
        with self._lock:
            y = self._instances.get(account_id)
            if y is None:
                store = core.Store(self.store_path(account_id))
                y = yktapi.Ykt(store=store, account_id=account_id)
                self._instances[account_id] = y
            return y

    def active(self) -> yktapi.Ykt:
        """当前账号。

        没有配置多账号时返回旧的单例（`.config/config.json`）——完全兼容
        现有单账号用户，不会因为这次改造而丢登录态。
        """
        with self._lock:
            if self._active_id and self._active_id in self._accounts:
                return self.get(self._active_id)
            if self._legacy is None:
                self._legacy = yktapi.Ykt()
            return self._legacy

    # ---------------------------------------------------------------- 增删改

    def add(self, name: str = '', copy_from_active: bool = False) -> str:
        """新增一个账号。

        默认 `copy_from_active=False`（建空白账号，使用独立新设备 uuid，切过去重新登录），
        避免把当前账号的 cookie 与 device_uuid 克隆成重复号。
        若首次从单账号升级到多账号，且旧 `config.json` 里已有登录态，会先自动
        把原单账号纳管为主账号，防止用户丢失自己的原登录态。
        """
        with self._lock:
            if not self._accounts and not copy_from_active:
                legacy_path = self.root / core.CONFIG_FILE.name
                if legacy_path.exists():
                    try:
                        legacy_store = core.Store(legacy_path)
                        if legacy_store.get_app_cookie() or legacy_store.get_cookie():
                            u = legacy_store.get_user()
                            main_name = str(u.get('name') or '').strip() or '主账号'
                            main_uid = str(u.get('userId') or '').strip()
                            main_id = 'acc_' + secrets.token_hex(4)
                            now_m = time.strftime('%Y-%m-%dT%H:%M:%S%z')
                            self._accounts[main_id] = Account(
                                main_id, main_name[:24], user_id=main_uid,
                                added_at=now_m, last_used=now_m)
                            main_dst = self.store_path(main_id)
                            if not main_dst.exists():
                                main_dst.write_bytes(legacy_path.read_bytes())
                            self._active_id = main_id
                    except Exception as exc:         # noqa: BLE001
                        core.log(f'[账号池] 迁移现有主账号失败：{exc}')

            if len(self._accounts) >= MAX_ACCOUNTS:
                raise ValueError(f'最多 {MAX_ACCOUNTS} 个账号')
            aid = 'acc_' + secrets.token_hex(4)
            now = time.strftime('%Y-%m-%dT%H:%M:%S%z')
            self._accounts[aid] = Account(aid, name or f'账号{len(self._accounts) + 1}',
                                          added_at=now)
            dst = self.store_path(aid)
            if copy_from_active:
                try:
                    src = self.active().store.path
                    if src.exists() and not dst.exists():
                        raw = json.loads(src.read_text('utf-8'))
                        if isinstance(raw, dict):
                            # 复制凭据时重置 device_uuid，避免两个账号撞同一设备指纹
                            raw.pop('device_uuid', None)
                            dst.write_text(
                                json.dumps(raw, ensure_ascii=False, indent=1),
                                'utf-8')
                        else:
                            dst.write_bytes(src.read_bytes())
                except Exception as exc:             # noqa: BLE001
                    core.log(f'[账号池] 复制现有登录态失败：{exc}')
            self._active_id = aid
            self._save()
            return aid

    def remove(self, account_id: str) -> bool:
        with self._lock:
            if account_id not in self._accounts:
                return False
            self._accounts.pop(account_id, None)
            self._instances.pop(account_id, None)
            try:
                self.store_path(account_id).unlink(missing_ok=True)
            except (OSError, ValueError):
                pass
            if self._active_id == account_id:
                self._active_id = next(iter(self._accounts), '')
            self._save()
            return True

    def rename(self, account_id: str, name: str) -> bool:
        with self._lock:
            acc = self._accounts.get(account_id)
            if not acc:
                return False
            acc.name = str(name or '').strip()[:24] or acc.name
            self._save()
            return True

    def set_active(self, account_id: str) -> bool:
        with self._lock:
            if account_id not in self._accounts:
                return False
            self._active_id = account_id
            acc = self._accounts[account_id]
            acc.lastUsedAt = time.strftime('%Y-%m-%dT%H:%M:%S%z')
            self._save()
            return True

    def active_id(self) -> str:
        return self._active_id
