# tests/test_cxvote.py（新建文件）
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import yktcore as core
import cxinteract as ci


class _FakeVoteApi:
    def __init__(self):
        self.uid = "20001"
        self.last_post = None
        self.last_pairs = None
        self.next_get = core.Resp(200, "{}", "")
        self.next_post = core.Resp(200, json.dumps({"status": 1, "msg": "投票成功"}), "")
        self.next_pairs_resp = core.Resp(200, json.dumps({"result": 1, "msg": "ok"}), "")

    def _json(self, resp):
        return json.loads(resp.body)

    def _get(self, url, *args, **kwargs):
        return self.next_get

    def _post(self, url, data=None, **kwargs):
        self.last_post = (url, data)
        return self.next_post

    def _post_form_pairs(self, url, pairs, **kwargs):
        self.last_pairs = (url, list(pairs))
        return self.next_pairs_resp


class TestCxVoteAndQuestionnaire(unittest.TestCase):
    def test_vote_detail_lowercase_keys_and_submit_status_one(self):
        api = _FakeVoteApi()
        api.next_get = core.Resp(200, json.dumps({
            "data": {
                "pptActive": {"status": 1, "endTime": 0, "isanony": 1},
                "pptUserAttend": None,
                "questionlist": [{
                    "id": 88,
                    "content": "<p>赞成吗</p>",
                    "answer": [{"name": "A", "content": "赞成"}, {"name": "B", "content": "反对"}],
                }],
            }
        }), "")
        svc = ci.CxInteractService()
        d = svc.vote_detail(api, "4301")
        self.assertTrue(d["ok"])
        self.assertTrue(d["active"]["isAnony"])
        self.assertFalse(d["active"]["answered"])
        self.assertEqual(len(d["questions"]), 1)

        res = svc.vote_submit(api, "1", "2", "4301", "88", "A")
        self.assertTrue(res["ok"])
        self.assertEqual(api.last_post[1]["option"], "A")

    def test_questionnaire_preventsubmit_questionId_duplicate_keys_and_type16(self):
        api = _FakeVoteApi()
        api.next_get = core.Resp(200, json.dumps({
            "data": {
                "pptActive": {"status": 1, "isanony": 0},
                "pptUserAttend": None,
                "questionlist": [
                    {"id": 10, "type": 1, "ismust": "0", "content": "多选", "answer": [{"name": "A", "content": "1"}, {"name": "B", "content": "2"}]},
                    {"id": 11, "type": 16, "ismust": "1", "content": "判断", "answer": [{"name": "1", "content": "对"}, {"name": "2", "content": "错"}]},
                    {"id": 12, "type": 4, "ismust": "1", "content": "建议", "answer": []},
                ],
            }
        }), "")
        svc = ci.CxInteractService()
        d = svc.questionnaire_detail(api, "1401")
        self.assertTrue(d["ok"])
        self.assertFalse(d["questions"][0]["required"])
        self.assertTrue(d["questions"][1]["supported"])
        self.assertTrue(d["questions"][1]["required"])

        res = svc.questionnaire_submit(api, "1", "2", "1401", {"10": ["A", "B"], "11": "1", "12": "很好"})
        self.assertTrue(res["ok"])
        pairs = api.last_pairs[1]
        self.assertEqual(pairs[0], ("preventsubmit", "1"))
        self.assertIn(("questionId", "10"), pairs)
        self.assertIn(("answer10", "A"), pairs)
        self.assertIn(("answer10", "B"), pairs)
        self.assertIn(("questionId", "11"), pairs)
        self.assertIn(("answer11", "1"), pairs)
        self.assertIn(("questionId", "12"), pairs)
        self.assertIn(("answer12", "很好"), pairs)


if __name__ == "__main__":
    unittest.main()

