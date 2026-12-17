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

    def test_secondary_account_gets_independent_unique_id(self):
        """主账号沿用 cx-device.json 的 uniqueId，副账号必须获得独立且持久化的 uniqueId。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "cx-accounts.json").write_text(json.dumps({
                "primary_uid": "1001", "active_uid": "1001", "epoch": 1,
                "accounts": [
                    {"uid": "1001", "name": "主号", "school": "S", "label": "", "status": "ok", "added_at": 1},
                    {"uid": "1002", "name": "副号", "school": "S", "label": "", "status": "ok", "added_at": 2},
                ],
            }), encoding="utf-8")
            (cfg / "cx-device.json").write_text(json.dumps({"uniqueId": "PRIMARY_DEV_ID"}), encoding="utf-8")
            (cfg / "cx-acc-1001.json").write_text(
                json.dumps({"uniqueId": "PRIMARY_DEV_ID", "user": {"uid": "1001"}}), encoding="utf-8")
            # 模拟旧版/临时 store 把主号 uniqueId 复制到了副号文件里
            (cfg / "cx-acc-1002.json").write_text(
                json.dumps({"uniqueId": "PRIMARY_DEV_ID", "user": {"uid": "1002"}}), encoding="utf-8")

            pool = cp.CxPool(cfg)
            s1 = pool.get("1001")
            s2 = pool.get("1002")
            self.assertEqual(s1.api.store.get_unique_id(), "PRIMARY_DEV_ID")
            u2 = s2.api.store.get_unique_id()
            self.assertTrue(u2 and u2 != "PRIMARY_DEV_ID", "副账号应生成独立 uniqueId")

            # 重新实例化后副账号 uniqueId 保持稳定不漂移
            pool2 = cp.CxPool(cfg)
            self.assertEqual(pool2.get("1002").api.store.get_unique_id(), u2)

    def test_fanout_sign_staggered_skips_and_isolates_face(self):
        """错峰帮签：跳过主号/非共有课/已签，按序错峰签共有课副号，probe=False 且绝不泄露主号人脸。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "cx-accounts.json").write_text(json.dumps({
                "primary_uid": "1001", "active_uid": "1001", "epoch": 1,
                "accounts": [
                    {"uid": "1001", "name": "主号", "school": "S", "label": "", "status": "ok", "added_at": 1},
                    {"uid": "1002", "name": "同班A", "school": "S", "label": "室友A", "status": "ok", "added_at": 2},
                    {"uid": "1003", "name": "已签B", "school": "S", "label": "", "status": "ok", "added_at": 3},
                    {"uid": "1004", "name": "异班C", "school": "S", "label": "", "status": "ok", "added_at": 4},
                ],
            }), encoding="utf-8")
            for u in ("1001", "1002", "1003", "1004"):
                (cfg / f"cx-acc-{u}.json").write_text(
                    json.dumps({"cookie": f"C_{u}", "user": {"uid": u}}), encoding="utf-8")
            # 主号有人脸，副号 1002 没有人脸
            (cfg / "cx-face-1001.jpg").write_bytes(b"primary-face")

            pool = cp.CxPool(cfg)
            calls = []
            sleeps = []

            class _FakeApi:
                def __init__(self, info, bpath):
                    self._info = info
                    self.block_path = bpath

                def attend_info(self, aid):
                    return self._info

            class _FakeSigner:
                def __init__(self, uid):
                    self.uid = uid

                def sign(self, item, **kw):
                    calls.append((self.uid, item.get("activeId"), kw))
                    return {"ok": True, "status": "signed", "detail": "签到成功", "needs": []}

            pool._slots["1002"] = cp.CxSlot("1002", _FakeApi({"status": 0}, cfg / "b2.json"), _FakeSigner("1002"))
            pool._slots["1003"] = cp.CxSlot("1003", _FakeApi({"status": 1}, cfg / "b3.json"), _FakeSigner("1003"))
            pool._slots["1004"] = cp.CxSlot("1004", _FakeApi({}, cfg / "b4.json"), _FakeSigner("1004"))

            res = pool.fanout_sign(
                "1001",
                {"activeId": "9001", "courseId": "C1", "signType": "qrcode"},
                enc="qr_enc_0",
                address="翡翠湖校区",
                lat=31.77,
                lng=117.2,
                sleep_fn=lambda s: sleeps.append(s),
                rng_fn=lambda a, b: 1.1,
            )

            self.assertEqual(len(sleeps), 3)
            self.assertEqual(sleeps, [1.1, 1.1, 1.1])
            self.assertEqual([x["uid"] for x in res["signed"]], ["1002"])
            self.assertEqual([x["uid"] for x in res["already"]], ["1003"])
            self.assertEqual([x["uid"] for x in res["skipped"]], ["1004"])
            self.assertFalse(res["aborted"])
            self.assertEqual(len(calls), 1)
            uid_c, aid_c, kw_c = calls[0]
            self.assertEqual(uid_c, "1002")
            self.assertEqual(aid_c, "9001")
            self.assertFalse(kw_c["probe"])
            self.assertEqual(kw_c["face_path"], "")
            self.assertFalse(kw_c["with_face"])
            self.assertEqual(kw_c["trigger"], "fanout")

            # 人脸二维码活动：主号有人脸但副号 1002 无底图时必须跳过，绝不复用主号底图
            calls.clear()
            res_face = pool.fanout_sign(
                "1001",
                {"activeId": "9002", "courseId": "C1", "signType": "qrcode", "needFace": True},
                enc="qr_enc_face",
                delay_range=(0.0, 0.0),
            )
            self.assertEqual(calls, [])
            self.assertTrue(any(x["uid"] == "1002" and "人脸" in x["reason"] for x in res_face["skipped"]))

            # 仅动态二维码生效（默认 0.8~1.4s）；非二维码类型直接跳过不发请求
            seen_ranges = []
            pool.fanout_sign(
                "1001",
                {"activeId": "9009", "courseId": "C1", "signType": "qrcode"},
                enc="qr_enc_1",
                sleep_fn=lambda _s: None,
                rng_fn=lambda a, b: (seen_ranges.append((a, b)) or a),
            )
            self.assertTrue(seen_ranges and all(r == (0.8, 1.4) for r in seen_ranges))
            calls.clear()
            res_non_qr = pool.fanout_sign(
                "1001",
                {"activeId": "9010", "courseId": "C1", "signType": "location"},
                sleep_fn=lambda _s: None,
            )
            self.assertEqual(res_non_qr["total"], 0)
            self.assertEqual(calls, [])

    def test_fanout_sign_aborts_on_global_block(self):
        """任一副账号触发 API_ACCESS_BLOCKED 时立即全局冷却并熔断其余副账号。"""
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            (cfg / "cx-accounts.json").write_text(json.dumps({
                "primary_uid": "1001", "active_uid": "1001", "epoch": 1,
                "accounts": [
                    {"uid": "1001", "name": "主号", "school": "S", "label": "", "status": "ok", "added_at": 1},
                    {"uid": "1002", "name": "副号1", "school": "S", "label": "", "status": "ok", "added_at": 2},
                    {"uid": "1003", "name": "副号2", "school": "S", "label": "", "status": "ok", "added_at": 3},
                ],
            }), encoding="utf-8")
            for u in ("1001", "1002", "1003"):
                (cfg / f"cx-acc-{u}.json").write_text(
                    json.dumps({"cookie": f"C_{u}", "user": {"uid": u}}), encoding="utf-8")

            pool = cp.CxPool(cfg)
            called_3 = []

            class _BlockApi:
                block_path = cfg / "b2.json"

                def attend_info(self, aid):
                    raise RuntimeError("API_ACCESS_BLOCKED 您已被限制访问")

            class _OkApi:
                block_path = cfg / "b3.json"

                def attend_info(self, aid):
                    called_3.append(aid)
                    return {"status": 0}

            class _DummySigner:
                def sign(self, item, **kw):
                    called_3.append("sign")
                    return {"ok": True, "status": "signed", "detail": "签到成功", "needs": []}

            pool._slots["1002"] = cp.CxSlot("1002", _BlockApi(), _DummySigner())
            pool._slots["1003"] = cp.CxSlot("1003", _OkApi(), _DummySigner())

            res = pool.fanout_sign(
                "1001",
                {"activeId": "9003", "courseId": "C1", "signType": "qrcode"},
                enc="qr_enc_blk",
                delay_range=(0.0, 0.0),
            )
            self.assertTrue(res["aborted"])
            self.assertGreater(pool.global_cool_remaining(), 0.0)
            self.assertEqual(called_3, [], "熔断后绝不能继续请求后续副账号")


if __name__ == "__main__":
    unittest.main()

