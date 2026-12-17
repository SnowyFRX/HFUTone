# tests/test_cxinteract.py（新建文件）
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import yktcore as core
import cxinteract as ci


class _FakeApi:
    def __init__(self, uid="10001", get_resp=None, post_resp=None, post_json_resp=None):
        self.uid = uid
        self._get_resp = get_resp or core.Resp(200, "", "")
        self._post_resp = post_resp or core.Resp(200, json.dumps({"status": 1, "type": 42}), "")
        self._post_json_resp = post_json_resp or core.Resp(200, json.dumps({"result": 1, "msg": "ok"}), "")
        self.last_json_body = None

    def _json(self, resp):
        return json.loads(resp.body)

    def _get(self, url, *args, **kwargs):
        return self._get_resp

    def _post(self, url, *args, **kwargs):
        return self._post_resp

    def _post_json(self, url, params=None, body=None, **kwargs):
        self.last_json_body = body
        return self._post_json_resp


class TestCxInteract(unittest.TestCase):
    def test_sanitize_html_and_img_whitelist(self):
        raw = '<p>题干<script>alert(1)</script><img src="https://p.ananas.chaoxing.com/a.png" onerror="x"><img src="https://evil.com/b.png"><img src="http://127.0.0.1/c.png"><b>加粗'
        cleaned = ci.sanitize_html(raw)
        self.assertNotIn("<script", cleaned)
        self.assertNotIn("onerror", cleaned)
        self.assertIn('src="https://p.ananas.chaoxing.com/a.png"', cleaned)
        self.assertIn('referrerpolicy="no-referrer"', cleaned)
        self.assertNotIn("evil.com", cleaned)
        self.assertNotIn("127.0.0.1", cleaned)
        self.assertTrue(cleaned.endswith("</b></p>"))

    def test_extract_plain_text(self):
        self.assertEqual(ci.extract_plain_text("<p>答：<b>A</b></p>"), "答：A")
        self.assertEqual(ci.extract_plain_text("第一行<br/>第二行"), "第一行\n第二行")

    def test_ssrf_untrusted_url_rejected(self):
        svc = ci.CxInteractService()
        api = _FakeApi()
        svc.record_activity("10001", {"activeId": "9", "type": 42, "url": "http://127.0.0.1:8080/a"})
        res = svc.quiz_detail(api, "9")
        self.assertFalse(res["ok"])
        self.assertTrue(res.get("degraded"))

    def test_quiz_detail_ismust_zero_and_submit_null_person_answer(self):
        qlist = [
            {
                "id": 0,
                "type": 1,
                "ismust": "0",
                "content": "<p>多选题</p>",
                "answer": [
                    {"name": "A", "content": "甲", "isanswer": True},
                    {"name": "B", "content": "乙", "isanswer": False},
                    {"name": "C", "content": "丙", "isanswer": True},
                ],
                "personAnswer": None,
                "studentAnswer": None,
            },
            {
                "id": 102,
                "type": 4,
                "ismust": "1",
                "content": "<p>简答题</p>",
                "answer": [{"answer": "<p>答：<b>A</b>;备选B</p>"}],
                "personAnswer": None,
                "studentAnswer": None,
            },
        ]
        html_doc = f"<script>var questionList = {json.dumps(qlist)}; var active = {{\"status\": 1}};</script>"
        api = _FakeApi(get_resp=core.Resp(200, html_doc, ""))
        svc = ci.CxInteractService()
        svc.record_activity("10001", {
            "activeId": "4201",
            "type": 42,
            "courseId": "1",
            "classId": "2",
            "url": "https://mobilelearn.chaoxing.com/widget/quiz/stu?activeId=4201",
        })

        detail = svc.quiz_detail(api, "4201")
        self.assertTrue(detail["ok"])
        self.assertFalse(detail["questions"][0]["required"])
        self.assertTrue(detail["questions"][1]["required"])
        self.assertEqual(detail["questions"][0]["id"], "0")
        self.assertEqual(detail["questions"][1]["suggestedText"], "答：A")

        sub = svc.quiz_submit(api, "1", "2", "4201", {"0": ["C", "A"], "102": "我的答案"})
        self.assertTrue(sub["ok"])
        self.assertEqual(api.last_json_body[0]["personAnswer"]["myoption"], "AC")
        self.assertEqual(api.last_json_body[1]["personAnswer"]["content"], "我的答案")
        self.assertEqual(api.last_json_body[1]["personAnswer"]["recs"], [])
        self.assertEqual(api.last_json_body[1]["personAnswer"]["imgs"], [])

        items = svc.list_interactions(api, allowed_types=(42,))
        self.assertTrue(items[0]["answered"])
        svc.clear_cache("10001")
        svc.record_activity("10001", {"activeId": "4201", "type": 42})
        items_after = svc.list_interactions(api, allowed_types=(42,))
        self.assertFalse(items_after[0]["answered"])


    def test_extract_js_json_forms(self):
        """页面内嵌数据要能从多种真实形态里抠出来。

        2026-12-17 实测：学习通改版后「随堂练习」一直报
        「题目解析失败（页面结构变更）」。根因是解析器两处过窄：
          · 只在 <script> 内部搜；
          · 变量名前要求白名单字符（`;,(>.` 等）。
        真实页面常见 `questionList=` 紧贴 `}`、或数据塞在 onload 里。
        """
        cases = [
            '<script>var questionList = [{"id":1}];</script>',
            '<script>questionList=[{"id":2}];</script>',
            '<script>var a={};questionList=[{"id":3}];</script>',
            '<body onload="x(questionList=[{"id":4}])">',
            '<script>window.questionList = [{"id":5}];</script>',
            '<script>quizList = [{"id":6}];</script>',
        ]
        for html in cases:
            got = ci.extract_js_json(html, ('questionList', 'quizList'))
            self.assertIsInstance(got, list, '未能解析: ' + html[:40])
            self.assertTrue(got, '解析结果为空: ' + html[:40])

        # 不相关的内容不能被误认
        self.assertIsNone(ci.extract_js_json('<script>other=[1,2];</script>',
                                             ('questionList', 'quizList')))


if __name__ == "__main__":
    unittest.main()

