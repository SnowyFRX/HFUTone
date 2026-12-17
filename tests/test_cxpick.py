# tests/test_cxpick.py（新建文件）
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import yktcore as core
import cxinteract as ci


class _FakePickApi:
    def __init__(self, uid="30001", body="{}"):
        self.uid = uid
        self.resp = core.Resp(200, body, "")
        self.last_url = ""

    def _json(self, resp):
        return json.loads(resp.body)

    def _get(self, url, *args, **kwargs):
        self.last_url = url
        return self.resp


class TestCxPick(unittest.TestCase):
    def test_waiting_running_ended_states_and_query_params(self):
        svc = ci.CxInteractService()

        # waiting: result == 0
        api1 = _FakePickApi(body=json.dumps({"result": 0}))
        r1 = svc.pick_attend(api1, "1101")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["state"], "waiting")
        self.assertFalse(r1["picked"])
        self.assertIn("webCacheId=1101", api1.last_url)
        self.assertIn("qasort=0", api1.last_url)
        self.assertIn("screenMode=0", api1.last_url)

        # running & picked
        r2 = svc.pick_attend(_FakePickApi(
            uid="30001",
            body=json.dumps({
                "result": 1,
                "data": {
                    "status": 1,
                    "userListChoose": [{"userId": "30001", "name": "张三"}, {"userId": "30002", "name": "李四"}],
                },
            }),
        ), "1101")
        self.assertEqual(r2["state"], "running")
        self.assertTrue(r2["picked"])
        self.assertEqual(len(r2["chosen"]), 2)

        # ended & not picked
        r3 = svc.pick_attend(_FakePickApi(
            uid="30001",
            body=json.dumps({"result": 1, "data": {"status": 2, "userListChoose": [{"userId": "30002", "name": "李四"}]}}),
        ), "1101")
        self.assertEqual(r3["state"], "ended")
        self.assertFalse(r3["picked"])


if __name__ == "__main__":
    unittest.main()

