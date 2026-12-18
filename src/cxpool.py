# src/cxpool.py（新建文件 — 扁平导入）
from __future__ import annotations

import json
import os
import random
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


FANOUT_DELAY_QR: tuple[float, float] = (0.8, 1.4)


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
        self._fanout_inflight: set[str] = set()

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
        return self.config_dir / f"cx-face-{uid}.jpg"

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
            primary = self.primary_uid()
            if not primary or uid == primary:
                store = cx.CxStore(acc_path, unique_id=self.unique_id)
            else:
                self._ensure_independent_unique_id(acc_path)
                store = cx.CxStore(acc_path, unique_id="")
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

    def _ensure_independent_unique_id(self, acc_path: Path) -> None:
        """为副账号固化独立设备指纹 uniqueId（避免与主账号共享同一设备号被关联风控）。"""
        try:
            raw = json.loads(acc_path.read_text("utf-8"))
        except Exception:
            return
        if not isinstance(raw, dict):
            return
        cur = str(raw.get("uniqueId") or "").strip()
        if not cur or cur == self.unique_id:
            raw["uniqueId"] = uuid.uuid4().hex
            _atomic_write(acc_path, raw)

    @staticmethod
    def _is_blocked_text(text: Any) -> bool:
        s = str(text or "")
        return any(k in s for k in ("API_ACCESS_BLOCKED", "限制访问", "风控冷却", "已封禁"))

    def note_global_block(self, seconds: float = 45.0):
        with self._lock:
            self._global_cool_until = max(self._global_cool_until, time.time() + seconds)

    def global_cool_remaining(self) -> float:
        return max(0.0, self._global_cool_until - time.time())

    def fanout_sign(
        self,
        source_uid: str,
        item: dict,
        *,
        pattern: str = "",
        code: str = "",
        enc: str = "",
        enc2: str = "",
        address: str = "",
        lat: float | None = None,
        lng: float | None = None,
        target_uids: list[str] | None = None,
        delay_range: tuple[float, float] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        rng_fn: Callable[[float, float], float] = random.uniform,
    ) -> dict:
        """主号/当前号动态二维码签完后，串行错峰帮签账号池中其他共有课副账号。

        规则：
        - 仅对动态二维码签到（signType == 'qrcode' 或携带 enc）生效，其余类型直接跳过；
        - 仅保持单条 IM 监听，不在副账号上起额外长连接；
        - 每个副账号签前随机错峰 0.8~1.4 秒，兼顾动态码时效与防同秒连发；
        - 先查 attend_info：非共有课/无权访问跳过，已签记 already；
        - 绝不透传主号的人脸/拍照文件；若活动要求拍照或人脸且副号无独立底图则跳过；
        - probe=False（沿用主号已校准坐标，避免副号重复三点探测）；
        - 任一副号触发 API_ACCESS_BLOCKED / 封控，立刻调用 note_global_block(60) 并熔断其余副号。
        """
        src_uid = str(source_uid or "").strip()
        aid = str((item or {}).get("activeId") or "").strip()
        is_qr = (str((item or {}).get("signType") or "").lower() == "qrcode" or bool(str(enc or "").strip()))
        if not aid or not is_qr:
            return {
                "ok": True, "total": 0, "signed": [], "already": [],
                "skipped": [], "failed": [], "aborted": False, "abortReason": "",
            }

        inflight_key = f"{src_uid}:{aid}"
        with self._lock:
            if inflight_key in self._fanout_inflight:
                return {
                    "ok": True, "total": 0, "signed": [], "already": [],
                    "skipped": [], "failed": [], "aborted": False,
                    "abortReason": "", "dedup": True,
                }
            self._fanout_inflight.add(inflight_key)
            wanted_set = (
                {str(u).strip() for u in target_uids if str(u).strip()}
                if isinstance(target_uids, list) else None
            )
            candidates = [
                dict(a) for a in (self._meta.get("accounts") or [])
                if str(a.get("uid") or "") != src_uid
                and str(a.get("status") or "ok") != "expired"
                and (wanted_set is None or str(a.get("uid") or "") in wanted_set)
            ]

        signed: list[dict] = []
        already: list[dict] = []
        skipped: list[dict] = []
        failed: list[dict] = []
        aborted = False
        abort_reason = ""

        try:
            if not candidates:
                return {
                    "ok": True, "total": 0, "signed": signed, "already": already,
                    "skipped": skipped, "failed": failed, "aborted": False, "abortReason": "",
                }
            if self.global_cool_remaining() > 0:
                return {
                    "ok": True, "total": len(candidates), "signed": signed, "already": already,
                    "skipped": skipped, "failed": failed, "aborted": True,
                    "abortReason": "全局风控冷却中，已跳过多账号帮签",
                }

            if delay_range is None:
                delay_range = FANOUT_DELAY_QR
            lo, hi = delay_range
            lo = max(0.0, float(lo))
            hi = max(lo, float(hi))
            need_face = bool(item.get("needFace"))
            need_photo = bool(item.get("needPhoto"))

            for acc in candidates:
                uid = str(acc.get("uid") or "").strip()
                label = str(acc.get("label") or acc.get("name") or uid)
                if self.global_cool_remaining() > 0:
                    aborted = True
                    abort_reason = "触发全局风控冷却，已熔断其余副账号"
                    break

                if hi > 0:
                    delay = max(0.0, float(rng_fn(lo, hi)))
                    if delay > 0:
                        sleep_fn(delay)

                if self.global_cool_remaining() > 0:
                    aborted = True
                    abort_reason = "触发全局风控冷却，已熔断其余副账号"
                    break

                slot = self.get(uid)
                if slot is None:
                    skipped.append({"uid": uid, "name": label, "reason": "账号未就绪"})
                    continue

                bpath = getattr(slot.api, "block_path", None)
                if cx.blocked_until(bpath) > 0:
                    skipped.append({"uid": uid, "name": label, "reason": "账号风控冷却中"})
                    continue

                # 1) 先查 attend_info：非共有课或无权访问时直接跳过，不白打签到提交
                try:
                    info = slot.api.attend_info(aid)
                except Exception as exc:
                    if cx.blocked_until(bpath) > 0 or self._is_blocked_text(exc):
                        self.note_global_block(60.0)
                        failed.append({"uid": uid, "name": label, "reason": str(exc)[:80] or "触发风控"})
                        aborted = True
                        abort_reason = "副账号触发风控限制，已立即熔断"
                        break
                    failed.append({"uid": uid, "name": label, "reason": f"查询状态失败：{str(exc)[:60]}"})
                    continue

                if cx.blocked_until(bpath) > 0:
                    self.note_global_block(60.0)
                    failed.append({"uid": uid, "name": label, "reason": "触发风控限制"})
                    aborted = True
                    abort_reason = "副账号触发风控限制，已立即熔断"
                    break
                if not info:
                    skipped.append({"uid": uid, "name": label, "reason": "非共有课或无权访问"})
                    continue
                if str(info.get("status") or "") == "1":
                    already.append({"uid": uid, "name": label})
                    continue

                # 2) 人脸/拍照隔离：绝不复用主号底图，仅当副号有自己的独立人脸底图时才允许带人脸
                own_face = self.face_path_for(uid).exists()
                if need_photo or (need_face and not own_face):
                    skipped.append({"uid": uid, "name": label, "reason": "需本人拍照或人脸"})
                    continue

                # 3) 发起帮签（沿用主号已验证参数/坐标，probe=False 不做二次探测）
                item_copy = {k: v for k, v in item.items() if k != "_calibrated"}
                try:
                    res = slot.signer.sign(
                        item_copy,
                        pattern=pattern,
                        code=code,
                        enc=enc,
                        enc2=enc2,
                        address=address,
                        lat=lat,
                        lng=lng,
                        photo_path="",
                        face_path="",
                        with_face=bool(need_face and own_face),
                        probe=False,
                        trigger="fanout",
                    )
                except Exception as exc:
                    if cx.blocked_until(bpath) > 0 or self._is_blocked_text(exc):
                        self.note_global_block(60.0)
                        failed.append({"uid": uid, "name": label, "reason": str(exc)[:80] or "触发风控"})
                        aborted = True
                        abort_reason = "副账号触发风控限制，已立即熔断"
                        break
                    failed.append({"uid": uid, "name": label, "reason": str(exc)[:80]})
                    continue

                detail = str((res or {}).get("detail") or "")
                if cx.blocked_until(bpath) > 0 or self._is_blocked_text(detail):
                    self.note_global_block(60.0)
                    failed.append({"uid": uid, "name": label, "reason": detail or "触发风控限制"})
                    aborted = True
                    abort_reason = "副账号触发风控限制，已立即熔断"
                    break

                if (res or {}).get("ok"):
                    if "已签" in detail:
                        already.append({"uid": uid, "name": label})
                    else:
                        signed.append({"uid": uid, "name": label, "detail": detail or "签到成功"})
                elif (res or {}).get("status") == "need" or (res or {}).get("needs"):
                    needs = list((res or {}).get("needs") or [])
                    why = "需" + "/".join(needs) if needs else (detail or "需人工验证")
                    skipped.append({"uid": uid, "name": label, "reason": why})
                else:
                    failed.append({"uid": uid, "name": label, "reason": detail or "签到失败"})

            return {
                "ok": True,
                "total": len(candidates),
                "signed": signed,
                "already": already,
                "skipped": skipped,
                "failed": failed,
                "aborted": aborted,
                "abortReason": abort_reason,
            }
        finally:
            with self._lock:
                self._fanout_inflight.discard(inflight_key)

