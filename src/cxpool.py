# src/cxpool.py（新建文件 — 扁平导入）
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import cxapi as cx
import yktcore as core
from cxsign import CxSigner


def _atomic_write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class CxSlot:
    uid: str
    api: Any
    signer: Any
    lock: threading.RLock = field(default_factory=threading.RLock)


class CxPool:
    def __init__(self, config_dir: Path, init_signer_fn: Callable[[Any], None] | None = None):
        self.config_dir = Path(config_dir)
        self.meta_path = self.config_dir / "cx-accounts.json"
        self.device_path = self.config_dir / "cx-device.json"
        self._init_signer_fn = init_signer_fn  # 挂载 sync_location / sync_extra_courses / priority_names_fn
        self._lock = threading.RLock()
        self._slots: dict[str, CxSlot] = {}
        self._epoch: int = 1
        self._global_cool_until: float = 0.0

        self.unique_id = self._ensure_shared_unique_id()
        self._migrate_legacy_if_needed()
        self._meta = self._load_meta()
        self._adopt_orphan_face()

    def _ensure_shared_unique_id(self) -> str:
        if self.device_path.exists():
            try:
                uid = json.loads(self.device_path.read_text("utf-8")).get("uniqueId")
                if uid:
                    return str(uid)
            except Exception:
                pass
        legacy = self.config_dir / "cx.json"
        uid = ""
        if legacy.exists():
            try:
                uid = str(json.loads(legacy.read_text("utf-8")).get("uniqueId") or "")
            except Exception:
                pass
        if not uid:
            uid = uuid.uuid4().hex
        _atomic_write(self.device_path, {"uniqueId": uid})
        return uid

    def _migrate_legacy_if_needed(self):
        """幂等迁移旧版单账号：将 cx.json 移为 cx.json.bak，复制为 cx-acc-<uid>.json，并固化 primary_uid。"""
        legacy = self.config_dir / "cx.json"
        if self.meta_path.exists() or not legacy.exists():
            return
        try:
            raw = json.loads(legacy.read_text("utf-8"))
        except Exception:
            return
        user = raw.get("user") or {}
        uid = str(user.get("uid") or raw.get("uid") or "").strip()
        if not uid:
            return
        acc_file = self.config_dir / f"cx-acc-{uid}.json"
        if not acc_file.exists():
            shutil.copy2(legacy, acc_file)
        for prefix, ext in (("cx-signed", ".json"), ("cx-block", ".json")):
            old_f = self.config_dir / f"{prefix}{ext}"
            new_f = self.config_dir / f"{prefix}-{uid}{ext}"
            if old_f.exists() and not new_f.exists():
                shutil.copy2(old_f, new_f)
        # P1-3：人脸底图也要归属主账号，而且必须「移动」不能「复制」——
        # 全局 cx-face.jpg 留着就会被副账号读到（local_face_path 已改为不回退）。
        legacy_face = self.config_dir / "cx-face.jpg"
        face_file = self.config_dir / f"cx-face-{uid}.jpg"
        if legacy_face.exists() and not face_file.exists():
            try:
                os.replace(legacy_face, face_file)
            except OSError:
                pass
        os.replace(legacy, self.config_dir / "cx.json.bak")
        _atomic_write(self.meta_path, {
            "primary_uid": uid,
            "active_uid": uid,
            "accounts": [{
                "uid": uid,
                "name": str(user.get("name") or ""),
                "school": str(user.get("school") or ""),
                "label": "",
                "status": "ok",
                "added_at": int(time.time()),
            }],
        })

    def _adopt_orphan_face(self) -> None:
        """把单账号时代遗留的全局 cx-face.jpg 归给 primary_uid。

        P1-3（2026-12-17 审查）：`_migrate_legacy_if_needed` 只在
        `cx-accounts.json` 不存在时跑一次；但 `cx-face.jpg` 可能是那之后
        才由旧版单账号逻辑保存出来的（用户先迁移、再退回旧版存了一次底图）。
        留在全局就会被**副账号**读到 —— 副账号刷脸时把主账号的人脸照片
        传上去校验，属隐私泄漏。这里把它移交给主账号，全局不再保留。
        """
        face = self.config_dir / "cx-face.jpg"
        if not face.exists():
            return
        primary = str((self._meta or {}).get("primary_uid") or "").strip()
        if not primary:
            return
        target = self.config_dir / f"cx-face-{primary}.jpg"
        if target.exists():
            # 主账号已有自己的底图，全局这份是冗余的孤儿，直接删掉
            try:
                face.unlink()
            except OSError:
                pass
            return
        try:
            os.replace(face, target)
            core.log(f"[学习通] 旧版全局人脸底图已归给主账号 {primary[:6]}…")
        except OSError:
            pass

    def _load_meta(self) -> dict:
        if self.meta_path.exists():
            try:
                data = json.loads(self.meta_path.read_text("utf-8"))
                if isinstance(data, dict):
                    data.setdefault("active_uid", "")
                    data.setdefault("accounts", [])
                    if not data.get("primary_uid") and data["accounts"]:
                        data["primary_uid"] = str(data["accounts"][0].get("uid") or "")
                    else:
                        data.setdefault("primary_uid", "")
                    return data
            except Exception:
                pass
        return {"primary_uid": "", "active_uid": "", "accounts": []}

    def _save_meta(self):
        _atomic_write(self.meta_path, self._meta)

    @property
    def epoch(self) -> int:
        return self._epoch

    def primary_uid(self) -> str:
        """返回持久化的 primary_uid（用于 cloud.py 匿名统计 cx_hash 稳定去重，新增/删除账号均不漂移）。"""
        with self._lock:
            return str(self._meta.get("primary_uid") or "")

    def active_uid(self) -> str:
        with self._lock:
            return str(self._meta.get("active_uid") or "")

    def face_path_for(self, uid: str) -> Path:
        per = self.config_dir / f"cx-face-{uid}.jpg"
        return per if per.exists() else (self.config_dir / "cx-face.jpg")

    def get(self, uid: str) -> CxSlot | None:
        uid = str(uid or "").strip()
        if not uid:
            return None
        with self._lock:
            if uid in self._slots:
                return self._slots[uid]
            acc_path = self.config_dir / f"cx-acc-{uid}.json"
            if not acc_path.exists():
                return None
            bpath = self.config_dir / f"cx-block-{uid}.json"
            store = cx.CxStore(acc_path, unique_id=self.unique_id)
            api = cx.Cx(store=store, block_path=bpath)
            signer = CxSigner(
                api=api,
                signed_path=self.config_dir / f"cx-signed-{uid}.json",
            )
            if self._init_signer_fn:
                self._init_signer_fn(signer)
            slot = CxSlot(uid=uid, api=api, signer=signer)
            self._slots[uid] = slot
            return slot

    def active(self) -> CxSlot | None:
        return self.get(self.active_uid())

    def list_accounts(self) -> dict:
        with self._lock:
            return {
                "primary_uid": self._meta.get("primary_uid") or "",
                "active_uid": self._meta.get("active_uid") or "",
                "epoch": self._epoch,
                "accounts": list(self._meta.get("accounts") or []),
            }

    def set_active(self, uid: str) -> bool:
        uid = str(uid or "").strip()
        with self._lock:
            if not any(a["uid"] == uid for a in self._meta.get("accounts") or []):
                return False
            if self._meta.get("active_uid") == uid:
                return True
            self._meta["active_uid"] = uid
            self._epoch += 1
            self._save_meta()
            return True

    def add_from_temp_store(self, temp_store, user_info: dict, make_active: bool = False) -> str:
        uid = str(user_info.get("uid") or "").strip()
        if not uid:
            raise ValueError("missing uid")
        with self._lock:
            acc_path = self.config_dir / f"cx-acc-{uid}.json"
            temp_store.save_to(acc_path)
            self._slots.pop(uid, None)
            # P2-5（2026-12-17 审查）：同号重登现在也走这里（P0-2 之后每次都 promote），
            # 必须保留用户起的备注名与最初的添加时间，否则每次重登都被洗掉。
            prev = None
            for a in (self._meta.get("accounts") or []):
                if a.get("uid") == uid:
                    prev = a
                    break
            accs = [a for a in (self._meta.get("accounts") or []) if a["uid"] != uid]
            accs.append({
                "uid": uid,
                "name": str(user_info.get("name") or ""),
                "school": str(user_info.get("school") or ""),
                "label": str(user_info.get("label")
                             or (prev or {}).get("label") or ""),
                "status": "ok",
                "added_at": int((prev or {}).get("added_at") or time.time()),
            })
            self._meta["accounts"] = accs
            if not self._meta.get("primary_uid"):
                self._meta["primary_uid"] = uid
            if make_active or not self._meta.get("active_uid"):
                self._meta["active_uid"] = uid
                self._epoch += 1
            self._save_meta()
            return uid

    def remove(self, uid: str) -> bool:
        uid = str(uid or "").strip()
        with self._lock:
            old_accs = self._meta.get("accounts") or []
            new_accs = [a for a in old_accs if a["uid"] != uid]
            if len(new_accs) == len(old_accs):
                return False
            self._meta["accounts"] = new_accs
            self._slots.pop(uid, None)
            for p in (
                self.config_dir / f"cx-acc-{uid}.json",
                self.config_dir / f"cx-signed-{uid}.json",
                self.config_dir / f"cx-block-{uid}.json",
                self.config_dir / f"cx-face-{uid}.jpg",
            ):
                if p.exists():
                    p.unlink(missing_ok=True)
            if self._meta.get("active_uid") == uid:
                self._meta["active_uid"] = new_accs[0]["uid"] if new_accs else ""
                self._epoch += 1
            # 注：primary_uid 保持不变，防止统计哈希漂移
            self._save_meta()
            return True

    def rename(self, uid: str, label: str) -> bool:
        with self._lock:
            for a in self._meta.get("accounts") or []:
                if a["uid"] == str(uid):
                    a["label"] = str(label or "")[:32]
                    self._save_meta()
                    return True
            return False

    def set_status(self, uid: str, status: str) -> bool:
        with self._lock:
            for a in self._meta.get("accounts") or []:
                if str(a.get("uid") or "") == str(uid):
                    a["status"] = str(status or "")[:16]
                    self._save_meta()
                    return True
            return False

    def note_global_block(self, seconds: float = 45.0):
        with self._lock:
            self._global_cool_until = max(self._global_cool_until, time.time() + seconds)

    def global_cool_remaining(self) -> float:
        return max(0.0, self._global_cool_until - time.time())

