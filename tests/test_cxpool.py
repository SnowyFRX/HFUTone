# tests/test_cxpool.py（新建文件）
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import cxapi
import cxpool as cp


class _DummyTempStore:
    def __init__(self, payload):
        self.payload = payload

    def save_to(self, dest_path):
        Path(dest_path).write_text(json.dumps(self.payload, ensure_ascii=False), encoding="utf-8")


class TestCxPool(unittest.TestCase):
    def test_migrate_add_switch_remove_and_stable_primary_uid(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td)
            (cfg / "cx.json").write_text(json.dumps({
                "uniqueId": "fake-dev-123",
                "user": {"uid": "1001", "name": "主号", "school": "HFUT"},
            }), encoding="utf-8")
            (cfg / "cx-signed.json").write_text("{}", encoding="utf-8")

            pool = cp.CxPool(cfg)
            self.assertEqual(pool.unique_id, "fake-dev-123")
            self.assertFalse((cfg / "cx.json").exists())
            self.assertTrue((cfg / "cx.json.bak").exists())
            self.assertTrue((cfg / "cx-acc-1001.json").exists())
            self.assertTrue((cfg / "cx-signed-1001.json").exists())
            self.assertEqual(pool.active_uid(), "1001")
            self.assertEqual(pool.primary_uid(), "1001")
            slot = pool.get("1001")
            self.assertIsNotNone(slot)
            self.assertEqual(slot.uid, "1001")

            # 新增副账号不冲掉主账号与 primary_uid
            ep0 = pool.epoch
            pool.add_from_temp_store(_DummyTempStore({"uid": "1002"}), {"uid": "1002", "name": "副号"}, make_active=False)
            self.assertEqual(pool.active_uid(), "1001")
            self.assertEqual(pool.primary_uid(), "1001")
            self.assertEqual(pool.epoch, ep0)

            # 切号递增 epoch
            self.assertTrue(pool.set_active("1002"))
            self.assertEqual(pool.epoch, ep0 + 1)

            # 删主号后 active 仍在 1002，primary_uid 保持 1001 不漂移，且清理 4 类文件
            (cfg / "cx-face-1001.jpg").write_bytes(b"jpg")
            (cfg / "cx-block-1001.json").write_text("{}", encoding="utf-8")
            self.assertTrue(pool.remove("1001"))
            self.assertEqual(pool.primary_uid(), "1001")
            for fname in ("cx-acc-1001.json", "cx-signed-1001.json", "cx-block-1001.json", "cx-face-1001.jpg"):
                self.assertFalse((cfg / fname).exists())


    def test_adopt_orphan_face(self):
        """孤儿 cx-face.jpg 归给主账号，副账号不再读到它。

        P1-3 / P0-1（2026-12-17 审查）：迁移只在 meta 不存在时跑一次，
        之后单账号版本又保存的全局底图必须被"收养"，否则副账号会拿主账号
        的人脸去校验，而且清不掉。
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "cx-accounts.json").write_text(json.dumps({
                "primary_uid": "1001", "active_uid": "1001", "epoch": 1,
                "accounts": [{"uid": "1001", "name": "A", "school": "S",
                              "label": "", "status": "ok", "added_at": 1}],
            }), encoding="utf-8")
            (cfg / "cx-acc-1001.json").write_text(
                json.dumps({"uniqueId": "DEV", "user": {"uid": "1001"}}), encoding="utf-8")
            (cfg / "cx-face.jpg").write_bytes(b"jpg")

            # 构造 CxPool 不能崩（P0-1 就是这里 NameError）
            pool = cp.CxPool(cfg)

            self.assertFalse((cfg / "cx-face.jpg").exists(), "全局底图应被移走")
            self.assertTrue((cfg / "cx-face-1001.jpg").exists(), "应归给主账号")
            # 副账号读不到主账号的人脸
            self.assertFalse(cxapi.has_local_face("1002"),
                             "副账号不该读到主账号的人脸")

    def test_same_account_relogin_writes_cookie_and_keeps_label(self):
        """同号重登必须落盘（P0-2），且保留备注名与添加时间（P2-5）。

        改成临时 store 登录之后，`active_uid == uid` 时若直接跳过 promote，
        新 cookie 会随临时 store 一起被 GC 丢弃，用户永远停在「未登录」。
        """
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "cx-accounts.json").write_text(json.dumps({
                "primary_uid": "1001", "active_uid": "1001", "epoch": 1,
                "accounts": [{"uid": "1001", "name": "A", "school": "S",
                              "label": "我的号", "status": "ok", "added_at": 1700000000}],
            }), encoding="utf-8")
            (cfg / "cx-acc-1001.json").write_text(
                json.dumps({"uniqueId": "DEV", "user": {"uid": "1001"}}), encoding="utf-8")

            pool = cp.CxPool(cfg)
            temp = _DummyTempStore({
                "uniqueId": "DEV", "cookie": "NEW_COOKIE",
                "user": {"uid": "1001", "name": "A", "school": "S"},
            })
            pool.add_from_temp_store(
                temp, {"uid": "1001", "name": "A", "school": "S"}, make_active=True)

            saved = json.loads((cfg / "cx-acc-1001.json").read_text(encoding="utf-8"))
            self.assertEqual(saved.get("cookie"), "NEW_COOKIE", "cookie 应已落盘")
            acc = next(a for a in pool.list_accounts()["accounts"] if a["uid"] == "1001")
            self.assertEqual(acc.get("label"), "我的号", "备注名应保留")
            self.assertEqual(acc.get("added_at"), 1700000000, "添加时间应保留")

    def test_switch_account_does_not_touch_other_file(self):
        """换号登录不得覆写旧账号文件（P1-2 / P1-2R）。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "cx-accounts.json").write_text(json.dumps({
                "primary_uid": "1001", "active_uid": "1001", "epoch": 1,
                "accounts": [{"uid": "1001", "name": "A", "school": "S",
                              "label": "", "status": "ok", "added_at": 1}],
            }), encoding="utf-8")
            (cfg / "cx-acc-1001.json").write_text(json.dumps({
                "uniqueId": "DEV", "cookie": "A_COOKIE", "user": {"uid": "1001"},
            }), encoding="utf-8")

            pool = cp.CxPool(cfg)
            temp = _DummyTempStore({
                "uniqueId": "DEV", "cookie": "B_COOKIE", "user": {"uid": "1002"},
            })
            pool.add_from_temp_store(
                temp, {"uid": "1002", "name": "B", "school": "S"}, make_active=True)

            a_saved = json.loads((cfg / "cx-acc-1001.json").read_text(encoding="utf-8"))
            self.assertEqual(a_saved.get("cookie"), "A_COOKIE", "旧账号文件不能被动")
            self.assertEqual(pool.active_uid(), "1002")
            self.assertTrue((cfg / "cx-acc-1002.json").exists(), "新账号文件应建立")


if __name__ == "__main__":
    unittest.main()

