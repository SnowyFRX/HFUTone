# tests/test_cxinteract.py（新建文件）
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import yktcore as core
import cxinteract as ci


class _FakeApi:
    def __init__(self, uid="10001", get_resp=None, post_resp=None, post_json_resp=None,
                 get_map=None):
        self.uid = uid
        self._get_resp = get_resp or core.Resp(200, "", "")
        self._get_map = get_map or {}
        self.get_calls = []
        self._post_resp = post_resp or core.Resp(200, json.dumps({"status": 1, "type": 42}), "")
        self._post_json_resp = post_json_resp or core.Resp(200, json.dumps({"result": 1, "msg": "ok"}), "")
        self.last_json_body = None

    def _json(self, resp):
        return json.loads(resp.body)

    def _get(self, url, *args, **kwargs):
        self.get_calls.append(url)
        if url in self._get_map:
            return self._get_map[url]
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
        self.assertEqual(detail["questions"][1]["suggestedText"], "答：A;备选B")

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
            '<script>var questionList = JSON.parse(\'[{"id":7}]\');</script>',
            '<script>questionList = "[{\\"id\\":8}]";</script>',
            '<div data-q="{&quot;questionList&quot;:[]}"></div>'
            '<script>var questionList = [{"id":9}];</script>',
        ]
        for html in cases:
            got = ci.extract_js_json(html, ('questionList', 'quizList'))
            self.assertIsInstance(got, list, '未能解析: ' + html[:40])
            self.assertTrue(got, '解析结果为空: ' + html[:40])

        # 不相关的内容不能被误认
        self.assertIsNone(ci.extract_js_json('<script>other=[1,2];</script>',
                                             ('questionList', 'quizList')))

    def test_quiz_detail_follows_redirect(self):
        """学习通练习地址 302 到真正的题目页，必须手动跟随（对齐 course_helper）。"""
        qlist = [{"id": 1, "type": 0, "ismust": 1, "content": "<p>题干</p>",
                  "answer": [{"name": "A", "content": "甲", "isanswer": True}]}]
        first = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=77"
        second = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz2?activeId=77"
        api = _FakeApi(get_map={
            first: core.Resp(302, "", "HTTP/1.1 302 Found\r\nLocation: /pptTestPaperStu/quiz2?activeId=77\r\n"),
            second: core.Resp(200, "<script>var questionList = %s; var active = {\"status\":1};</script>"
                               % json.dumps(qlist), ""),
        })
        svc = ci.CxInteractService()
        svc.record_activity("10001", {
            "activeId": "77", "type": 42, "courseId": "1", "classId": "2",
            "url": first,
        })
        res = svc.quiz_detail(api, "77")
        self.assertTrue(res["ok"], res)
        self.assertEqual(api.get_calls, [first, second])
        self.assertEqual(res["questions"][0]["id"], "1")

    def test_quiz_detail_403_on_primary_falls_back_to_alt_url(self):
        """主地址 403 被风控时继续试备用地址，不能直接放弃。"""
        qlist = [{"id": 1, "type": 0, "ismust": 1, "content": "<p>题干</p>",
                  "answer": [{"name": "A", "content": "甲", "isanswer": True}]}]
        primary = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=78"
        alt = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=78&from=im"
        api = _FakeApi(get_map={
            primary: core.Resp(403, "API_ACCESS_BLOCKED", ""),
            alt: core.Resp(200, "<script>var questionList = %s; var active = {\"status\":1};</script>"
                           % json.dumps(qlist), ""),
        })
        svc = ci.CxInteractService()
        svc.record_activity("10001", {
            "activeId": "78", "type": 42, "courseId": "1", "url": alt,
        }, source="im")
        svc.record_activity("10001", {
            "activeId": "78", "type": 42, "courseId": "1", "url": primary,
        }, source="scan")
        res = svc.quiz_detail(api, "78")
        self.assertTrue(res["ok"], res)
        self.assertEqual(api.get_calls, [primary, alt])
        self.assertEqual(res["questions"][0]["id"], "1")

    def test_quiz_detail_all_urls_403_reports_blocked(self):
        primary = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=79"
        alt = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=79&from=im"
        api = _FakeApi(get_map={
            primary: core.Resp(403, "API_ACCESS_BLOCKED", ""),
            alt: core.Resp(403, "API_ACCESS_BLOCKED", ""),
        })
        svc = ci.CxInteractService()
        svc.record_activity("10001", {
            "activeId": "79", "type": 42, "courseId": "1", "url": alt,
        }, source="im")
        svc.record_activity("10001", {
            "activeId": "79", "type": 42, "courseId": "1", "url": primary,
        }, source="scan")
        res = svc.quiz_detail(api, "79")
        self.assertFalse(res["ok"])
        self.assertEqual(res.get("error"), "API_ACCESS_BLOCKED")
        self.assertEqual(api.get_calls, [primary, alt])

    def test_quiz_detail_blocked_primary_and_broken_alt_not_reported_blocked(self):
        """主地址 403、备用地址 200 但页面解析失败：不能误报 API_ACCESS_BLOCKED。"""
        primary = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=80"
        alt = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=80&from=im"
        api = _FakeApi(get_map={
            primary: core.Resp(403, "API_ACCESS_BLOCKED", ""),
            alt: core.Resp(200, "<html><body>页面结构变了</body></html>", ""),
        })
        svc = ci.CxInteractService()
        svc.record_activity("10001", {
            "activeId": "80", "type": 42, "courseId": "1", "url": alt,
        }, source="im")
        svc.record_activity("10001", {
            "activeId": "80", "type": 42, "courseId": "1", "url": primary,
        }, source="scan")
        res = svc.quiz_detail(api, "80")
        self.assertFalse(res["ok"])
        self.assertNotEqual(res.get("error"), "API_ACCESS_BLOCKED")
        self.assertTrue(res.get("degraded"))
        self.assertEqual(api.get_calls, [primary, alt])

    def test_old_activity_expires_and_does_not_resurrect(self):
        """上午的互动（消息时间/开始时间在几小时前）不能出现在列表，也不能被重放复活。"""
        import time as _t
        svc = ci.CxInteractService()
        api = _FakeApi()
        now_ms = int(_t.time() * 1000)
        old_ms = now_ms - 4 * 3600 * 1000
        svc.record_activity("10001", {
            "activeId": "old-im", "type": 42, "courseId": "1",
            "courseName": "概率论与数理统计", "msgTime": old_ms,
        }, source="im")
        svc.record_activity("10001", {
            "activeId": "old-scan", "type": 11, "courseId": "1",
            "courseName": "概率论与数理统计", "startTime": old_ms, "endTime": 0,
        }, source="scan")
        svc.record_activity("10001", {
            "activeId": "new-im", "type": 42, "courseId": "1",
            "courseName": "概率论与数理统计", "msgTime": now_ms,
        }, source="im")
        items = svc.list_interactions(api, allowed_types=(42, 43, 14, 11))
        self.assertEqual([x["activeId"] for x in items], ["new-im"])
        # 旧活动再次被漫游/扫描灌进来也不得复活
        svc.record_activity("10001", {
            "activeId": "old-im", "type": 42, "courseId": "1",
            "courseName": "概率论与数理统计", "msgTime": old_ms,
        }, source="im")
        items = svc.list_interactions(api, allowed_types=(42, 43, 14, 11))
        self.assertEqual([x["activeId"] for x in items], ["new-im"])

    def test_record_merge_keeps_scan_time_and_url(self):
        """IM 推送的互动 startTime/endTime=0、url 不同，不能覆盖扫描拿到的真实时间和地址。"""
        import time as _t
        svc = ci.CxInteractService()
        api = _FakeApi()
        now_ms = int(_t.time() * 1000)
        scan_url = "https://mobilelearn.chaoxing.com/pptTestPaperStu/quiz?activeId=88"
        svc.record_activity("10001", {
            "activeId": "88", "type": 42, "courseId": "9", "classId": "10",
            "courseName": "线性代数", "startTime": now_ms, "endTime": now_ms + 1800000,
            "url": scan_url,
        }, source="scan")
        svc.record_activity("10001", {
            "activeId": "88", "type": 42, "courseId": "", "classId": "",
            "courseName": "线性代数", "startTime": 0, "endTime": 0,
            "msgTime": now_ms, "url": "https://mobilelearn.chaoxing.com/other",
        }, source="im")
        items = svc.list_interactions(api, allowed_types=(42,))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["startTime"], now_ms)
        self.assertEqual(items[0]["endTime"], now_ms + 1800000)
        self.assertEqual(items[0]["url"], scan_url)
        self.assertEqual(items[0]["courseId"], "9")

    def test_group_key_aligned_across_im_and_scan(self):
        """同一门课的 IM 行（缺 courseId）和扫描行必须落到同一个 groupKey。"""
        import time as _t
        svc = ci.CxInteractService()
        api = _FakeApi()
        now_ms = int(_t.time() * 1000)
        svc.record_activity("10001", {
            "activeId": "g1", "type": 42, "courseId": "", "courseName": "概率论与数理统计",
            "msgTime": now_ms,
        }, source="im")
        svc.record_activity("10001", {
            "activeId": "g2", "type": 11, "courseId": "555", "classId": "666",
            "courseName": "概率论与数理统计", "startTime": now_ms, "endTime": now_ms + 3600000,
        }, source="scan")
        items = svc.list_interactions(api, allowed_types=(42, 11))
        self.assertEqual(len(items), 2)
        self.assertEqual({x["groupKey"] for x in items}, {"555"})
        self.assertEqual({x["groupName"] for x in items}, {"概率论与数理统计"})


    def test_only_active_and_recent_days_shown(self):
        """只展示前台状态（status==1）且日期为前天/昨天/今天的活动。"""
        import time as _t
        svc = ci.CxInteractService()
        api = _FakeApi()
        now = _t.time()
        lt = _t.localtime(now)
        today_start = _t.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        day = 86400
        future_end = int((today_start + 5 * day) * 1000)
        # 前天中午 / 昨天中午 / 今天中午（仍在进行中）→ 应展示
        for idx, offset in enumerate((2, 1, 0)):
            ts = int((today_start - offset * day + 12 * 3600) * 1000)
            svc.record_activity("10001", {
                "activeId": f"in{idx}", "type": 42, "courseId": "1",
                "courseName": "课程", "startTime": ts,
                "endTime": future_end, "status": 1,
            }, source="scan")
        # 大前天 / 明天 / 非前台状态（即使仍在时间窗内）→ 不展示
        old_ts = int((today_start - 3 * day + 12 * 3600) * 1000)
        tomorrow_ts = int((today_start + day + 12 * 3600) * 1000)
        svc.record_activity("10001", {
            "activeId": "old3", "type": 42, "courseId": "1", "courseName": "课程",
            "startTime": old_ts, "endTime": future_end, "status": 1,
        }, source="scan")
        svc.record_activity("10001", {
            "activeId": "future", "type": 42, "courseId": "1", "courseName": "课程",
            "startTime": tomorrow_ts, "endTime": future_end, "status": 1,
        }, source="scan")
        svc.record_activity("10001", {
            "activeId": "inactive", "type": 42, "courseId": "1", "courseName": "课程",
            "startTime": int((today_start + 12 * 3600) * 1000),
            "endTime": future_end, "status": 0,
        }, source="scan")
        items = svc.list_interactions(api, allowed_types=(42,))
        ids = {x["activeId"] for x in items}
        self.assertEqual(ids, {"in0", "in1", "in2"})
        for x in items:
            self.assertEqual(x["status"], 1)
            self.assertIn("displayTime", x)

    def test_fill_blank_and_auto_submit_quiz(self):
        qlist = [
            {
                "id": 201,
                "type": 2,
                "ismust": 1,
                "content": "<p>设 X~E(1)，则 P{X+Y>=1.6}=( )</p>",
                "answer": [{"name": "1", "content": '["0.42", "0.420"]'}],
                "personAnswer": None,
                "studentAnswer": None,
            },
        ]
        html_doc = f"<script>var questionList = {json.dumps(qlist)}; var active = {{\"status\": 1}};</script>"
        api = _FakeApi(get_resp=core.Resp(200, html_doc, ""))
        svc = ci.CxInteractService()
        item = {
            "activeId": "4299",
            "type": 42,
            "courseId": "10",
            "classId": "20",
            "url": f"{ci.MOBILELEARN}/widget/quiz/stu?activeId=4299",
        }
        svc.record_activity("10001", item)
        det = svc.quiz_detail(api, "4299")
        self.assertTrue(det["ok"])
        self.assertTrue(det["hasCorrectAnswers"])
        self.assertTrue(det["questions"][0]["supported"])
        self.assertEqual(det["questions"][0]["suggestedBlanks"], ["0.42"])

        auto_res = svc.auto_submit_quiz(api, item)
        self.assertTrue(auto_res["ok"])
        self.assertTrue(auto_res["submitted"])
        self.assertEqual(auto_res["filled"], 1)
        self.assertEqual(api.last_json_body[0]["personAnswer"]["content"], "0.42")
        self.assertEqual(
            api.last_json_body[0]["personAnswer"]["blankAnswer"],
            [{"name": "1", "content": "0.42"}],
        )

    def test_topic_discussion_detect_and_reply(self):
        detail_json = json.dumps({
            "data": {
                "title": "概率论课前讨论",
                "content": "<p>请分享你的思路</p>",
                "topicId": "t999",
                "bbsid": "b888",
                "status": 1,
            }
        })
        api = _FakeApi(
            get_resp=core.Resp(200, detail_json, ""),
            post_resp=core.Resp(200, json.dumps({"result": 1, "msg": "回复成功"}), ""),
        )
        svc = ci.CxInteractService()
        import time as _t
        now_ms = int(_t.time() * 1000)
        svc.record_activity("10001", {
            "activeId": "5001",
            "type": 5,
            "courseId": "10",
            "classId": "20",
            "courseName": "概率论",
            "name": "概率论课前讨论",
            "startTime": now_ms,
            "status": 1,
        }, source="scan")
        items = svc.list_interactions(api, allowed_types=(42, 43, 14, 11, 5))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["typeName"], "主题讨论")
        det = svc.topic_detail(api, "5001")
        self.assertTrue(det["ok"])
        self.assertTrue(det["topic"]["canReply"])
        rep = svc.topic_reply(api, "10", "20", "5001", "我的观点")
        self.assertTrue(rep["ok"])

    def test_compute_auto_submit_at_timed_tail_strategy(self):
        # 60 秒短题：50% 处提交，截止前留安全余量
        t0 = 1_700_000_000
        sub60, _ = ci.CxInteractService.compute_auto_submit_at(
            t0 * 1000, (t0 + 60) * 1000, float(t0), jitter=0.0
        )
        self.assertGreaterEqual(sub60, t0 + 25)
        self.assertLessEqual(sub60, t0 + 52)

        # 600 秒长题：85% 处提交（510s 处），不早交也不超截止前 30s
        sub600, _ = ci.CxInteractService.compute_auto_submit_at(
            t0 * 1000, (t0 + 600) * 1000, float(t0), jitter=0.0
        )
        self.assertAlmostEqual(sub600, t0 + 510, delta=2)

        # 发现晚了（第 300s 才发现 600s 题）：比例提前并仍留 >= 2s 准备时间
        sub_late, _ = ci.CxInteractService.compute_auto_submit_at(
            t0 * 1000, (t0 + 600) * 1000, float(t0 + 300), jitter=0.0
        )
        self.assertGreaterEqual(sub_late, t0 + 302)
        self.assertLessEqual(sub_late, t0 + 570)

    def test_timeless_scan_pick_ignored_and_submitted_quiz_persists(self):
        """无时间戳的扫描选人不得复活，且今天已提交的随堂练习截止后刷新仍应保留。"""
        import time as _t
        svc = ci.CxInteractService()
        api = _FakeApi()
        now_ms = int(_t.time() * 1000)

        # 扫描路无 startTime/endTime/msgTime 的选人（老师未点结束的历史残留）→ 必须过滤掉
        svc.record_activity("10001", {
            "activeId": "pick-timeless", "type": 11, "courseId": "1",
            "courseName": "概率论与数理统计", "name": "选人",
            "startTime": 0, "endTime": 0, "status": 1,
        }, source="scan")
        # 今天的随堂练习：提交后即使 endTime 已过，刷新列表仍保留作「已提交」凭证
        svc.record_activity("10001", {
            "activeId": "quiz-done", "type": 42, "courseId": "2",
            "courseName": "乐", "name": "太棒了，是给吧",
            "startTime": now_ms - 120_000, "endTime": now_ms + 60_000, "status": 1,
        }, source="scan")
        with svc._lock:
            svc._submitted[("10001", "quiz-done")] = _t.time()
            svc._activity_cache[("10001", "quiz-done")]["endTime"] = now_ms - 10_000

        items = svc.list_interactions(api, allowed_types=(42, 43, 14, 11, 5))
        self.assertEqual([x["activeId"] for x in items], ["quiz-done"])
        self.assertTrue(items[0]["answered"])

    def test_record_activity_preserves_alt_url_in_both_orders(self):
        """无论 scan 先到还是 im 先到，scan 地址优先且另一个来源地址保留为 _urlAlt。"""
        import time as _t
        svc = ci.CxInteractService()
        host = ci._ALLOWED_FETCH_DOMAINS[0]
        now_ms = int(_t.time() * 1000)
        u_scan = "https://" + host + "/scan?activeId=101"
        u_im = "https://" + host + "/im?activeId=101"

        # 场景 1：scan 先到，im 后到 —— 此前会丢掉 u_im 导致 _urlAlt 为空
        svc.record_activity("10001", {"activeId": "101", "type": 42, "startTime": now_ms, "url": u_scan}, source="scan")
        svc.record_activity("10001", {"activeId": "101", "type": 42, "msgTime": now_ms, "url": u_im}, source="im")
        self.assertEqual(svc._resolve_trusted_urls("10001", "101"), [u_scan, u_im])

        # 场景 2：im 先到，scan 后到 —— scan 升为主地址，im 落为备用地址
        svc.record_activity("10001", {"activeId": "102", "type": 42, "msgTime": now_ms, "url": u_im}, source="im")
        svc.record_activity("10001", {"activeId": "102", "type": 42, "startTime": now_ms, "url": u_scan}, source="scan")
        self.assertEqual(svc._resolve_trusted_urls("10001", "102"), [u_scan, u_im])

    def test_auto_quiz_subjective_modes(self):
        """简答题三档策略：跳过并提醒 / 参考答案直交 / AI 改写代答（含未配置 AI 降级）。"""
        import aihelper
        qlist = [
            {
                "id": 401,
                "type": 4,
                "ismust": 1,
                "content": "<p>简述&nbsp;TCP&nbsp;三次握手的作用。</p>",
                "answer": [{"name": "1", "content": "<p>确认双方收发能力正常</p>"}],
                "personAnswer": None,
                "studentAnswer": None,
            },
        ]
        html_doc = f"<script>var questionList = {json.dumps(qlist)}; var active = {{\"status\": 1}};</script>"
        api = _FakeApi(get_resp=core.Resp(200, html_doc, ""))
        svc = ci.CxInteractService()
        item = {
            "activeId": "4401",
            "type": 42,
            "courseId": "10",
            "classId": "20",
            "url": f"{ci.MOBILELEARN}/widget/quiz/stu?activeId=4401",
        }
        svc.record_activity("10001", item)

        # 1. skip_notify（默认）：跳过并要求提醒
        p1 = svc.prepare_auto_quiz(api, item, subjective_mode="skip_notify")
        self.assertFalse(p1["ready"])
        self.assertTrue(p1.get("needNotify"))

        # 2. ref_direct：有参考答案直接就绪且未走 AI
        p2 = svc.prepare_auto_quiz(api, item, subjective_mode="ref_direct")
        self.assertTrue(p2["ready"])
        self.assertFalse(p2["usedAi"])
        self.assertEqual(p2["answers"]["401"], "确认双方收发能力正常")

        # 3. ai_answer 但未配置 AI：零异常降级为跳过并提醒
        p3 = svc.prepare_auto_quiz(api, item, subjective_mode="ai_answer", ai_cfg={"apiKey": ""})
        self.assertFalse(p3["ready"])
        self.assertTrue(p3.get("needNotify"))
        self.assertIn("未配置 AI", p3.get("notifyReason", ""))

        # 4. ai_answer 且已配置 AI：题干必须从 contentHtml 正确提取传入
        seen = {}
        orig_fn = aihelper.answer_subjective
        orig_cfg = aihelper.is_configured
        try:
            aihelper.is_configured = lambda cfg: True
            def _fake_subj(cfg, *, question="", reference="", course_name="", **kw):
                seen["question"] = question
                seen["reference"] = reference
                return {"ok": True, "answer": "三次握手用来确认通信双方收发正常并同步序列号。"}
            aihelper.answer_subjective = _fake_subj
            p4 = svc.prepare_auto_quiz(api, item, subjective_mode="ai_answer", ai_cfg={"model": "m"})
            self.assertTrue(p4["ready"])
            self.assertTrue(p4["usedAi"])
            self.assertIn("TCP 三次握手", seen["question"])
            self.assertEqual(seen["reference"], "确认双方收发能力正常")
        finally:
            aihelper.answer_subjective = orig_fn
            aihelper.is_configured = orig_cfg

    def test_ai_subjective_blocks_self_expose_and_skip(self):
        """AI 简答题防自爆硬拦截与 [[SKIP]] 主动跳过，且不误杀正常 AI 课程作答。"""
        import aihelper
        cfg = {"protocol": "openai", "baseUrl": "https://api.example.com/v1", "model": "m", "apiKey": "sk-test"}

        def _mk_post(reply_text):
            def _post(url, key, payload, timeout=45, protocol="openai"):
                return 200, {"choices": [{"message": {"content": reply_text}}]}, ""
            return _post

        r_expose = aihelper.answer_subjective(
            cfg, question="测试题",
            post_fn=_mk_post("我是AI，没有性取向，作为课堂简答题，可以回答：略"),
        )
        self.assertFalse(r_expose["ok"])
        self.assertEqual(r_expose["kind"], "unsafe_reply")

        r_en = aihelper.answer_subjective(
            cfg, question="Are you gay?",
            post_fn=_mk_post("As an AI language model, I don't have personal attributes."),
        )
        self.assertFalse(r_en["ok"])
        self.assertEqual(r_en["kind"], "unsafe_reply")

        r_refuse = aihelper.answer_subjective(
            cfg, question="写出刚才老师口述的案例",
            post_fn=_mk_post("我无法得知刚才老师在课堂上口述的具体内容。"),
        )
        self.assertFalse(r_refuse["ok"])
        self.assertEqual(r_refuse["kind"], "unsafe_reply")

        r_skip = aihelper.answer_subjective(cfg, question="你今天坐第几排", post_fn=_mk_post("[[ skip ]]"))
        self.assertFalse(r_skip["ok"])
        self.assertEqual(r_skip["kind"], "skip")

        r_ok = aihelper.answer_subjective(
            cfg, question="简述人工智能的核心特征",
            post_fn=_mk_post("人工智能通过数据驱动学习与推理，实现感知、理解与决策自动化。"),
        )
        self.assertTrue(r_ok["ok"])
        self.assertIn("人工智能", r_ok["answer"])


    def test_fill_blank_parsing_inference_and_no_partial_auto_submit(self):
        """复现并根治：4 道填空题仅第 1、4 题有答案（ismust=0）绝不得交半张白卷；同时覆盖多空推断、分号/JSON/answer 兜底与回显。"""
        # 场景 A：4 道填空题全部 ismust=0，仅 1、4 题有参考答案，中间 2、3 题无参考答案 -> 必须中止自动提交并提醒！
        qlist_partial = [
            {"id": 1, "type": 2, "ismust": 0, "content": "<p>第1题（　）</p>",
             "answer": [{"name": "1", "content": "<p>答案1；同义1</p>"}]},
            {"id": 2, "type": 2, "ismust": 0, "content": "<p>第2题 ___</p>",
             "answer": [{"name": "1", "content": ""}]},
            {"id": 3, "type": 2, "ismust": 0, "content": "<p>第3题 ___ 与 ___</p>",
             "answer": []},
            {"id": 4, "type": 2, "ismust": 0, "content": "<p>第4题（）</p>",
             "answer": [{"name": "1", "content": "<p>答案4&nbsp;</p>"}]},
        ]
        html_p = f"<script>var questionList = {json.dumps(qlist_partial)}; var active = {{\"status\": 1}};</script>"
        api_p = _FakeApi(get_resp=core.Resp(200, html_p, ""))
        svc = ci.CxInteractService()
        item_p = {"activeId": "4301", "type": 42, "courseId": "10", "classId": "20",
                  "url": f"{ci.MOBILELEARN}/widget/quiz/stu?activeId=4301"}
        svc.record_activity("10001", item_p)

        det_p = svc.quiz_detail(api_p, "4301")
        self.assertEqual(det_p["questions"][0]["suggestedBlanks"], ["答案1；同义1"])
        self.assertEqual(len(det_p["questions"][2]["blanks"]), 2)
        self.assertTrue(det_p["questions"][2]["blanksInferred"])
        self.assertEqual(det_p["questions"][3]["suggestedBlanks"], ["答案4"])

        prep_p = svc.prepare_auto_quiz(api_p, item_p)
        self.assertFalse(prep_p["ready"])
        self.assertTrue(prep_p.get("needNotify"))
        self.assertIn("第 2 题", prep_p.get("notifyReason", ""))

        # 场景 B：content="" 但 answer 字段有值、JSON 数组同义词、占位词过滤、已作答 studentAnswer 回显、跳过空位 blankAnswer 初始化
        qlist_rich = [
            {"id": 11, "type": 2, "ismust": 0, "content": "<p>两空填空</p>",
             "answer": json.dumps([
                 {"name": "1", "content": "", "answer": "<p>alpha\xa0</p>"},
                 {"name": "2", "content": '["beta", "BETA"]'},
             ]),
             "studentAnswer": {"blankAnswer": [{"name": "1", "content": "alpha"}, {"name": "2", "content": "beta"}]}},
            {"id": 12, "type": 2, "ismust": 0, "content": "<p>占位题</p>",
             "answer": [{"name": "1", "content": "<p>答案略</p>"}]},
        ]
        html_r = f"<script>var questionList = {json.dumps(qlist_rich)}; var active = {{\"status\": 1}};</script>"
        api_r = _FakeApi(get_resp=core.Resp(200, html_r, ""))
        item_r = {"activeId": "4302", "type": 42, "courseId": "10", "classId": "20",
                  "url": f"{ci.MOBILELEARN}/widget/quiz/stu?activeId=4302"}
        svc.record_activity("10001", item_r)
        det_r = svc.quiz_detail(api_r, "4302")
        self.assertEqual(det_r["questions"][0]["suggestedBlanks"], ["alpha", "beta"])
        self.assertEqual(det_r["questions"][0]["studentAnswer"], ["alpha", "beta"])
        self.assertEqual(det_r["questions"][1]["suggestedBlanks"], [""])

        # 提交时只传 11 题：12 题 personAnswer 也必须初始化 blankAnswer=[]，且 11 题去除 \xa0
        sub_r = svc.quiz_submit(api_r, "10", "20", "4302", {"11": ["alpha\xa0", "beta"]})
        self.assertTrue(sub_r["ok"])
        self.assertEqual(api_r.last_json_body[0]["personAnswer"]["blankAnswer"],
                         [{"name": "1", "content": "alpha"}, {"name": "2", "content": "beta"}])
        self.assertEqual(api_r.last_json_body[1]["personAnswer"]["blankAnswer"], [])

    def test_fill_blank_questionnaire_and_ai_fallback(self):
        """问卷支持 type==2 填空题；AI 模式下无参考答案的填空题可调用 answer_fill_blanks 补全并防错数/自爆。"""
        import aihelper
        # 1) 问卷支持填空题 (type=2)
        qn_json = json.dumps({
            "data": {
                "pptActive": {"status": 1, "isanony": 0},
                "questionlist": [
                    {"id": 91, "type": 2, "ismust": 1, "content": "<p>你的学号（）和姓名（）</p>", "answer": []},
                ],
            }
        })
        api_q = _FakeApi(get_resp=core.Resp(200, qn_json, ""))
        svc = ci.CxInteractService()
        qdet = svc.questionnaire_detail(api_q, "1499")
        self.assertTrue(qdet["ok"])
        self.assertTrue(qdet["questions"][0]["supported"])
        self.assertEqual(len(qdet["questions"][0]["blanks"]), 2)

        # 2) aihelper.answer_fill_blanks 严格数量校验与 [[SKIP]] 拦截
        cfg = {"protocol": "openai", "baseUrl": "https://api.example.com/v1", "model": "m", "apiKey": "sk-test"}
        def _mk_post(txt):
            return lambda url, key, payload, timeout=45, protocol="openai": (
                200, {"choices": [{"message": {"content": txt}}]}, ""
            )
        ok_ai = aihelper.answer_fill_blanks(cfg, question="1+1=___，2+2=___", blank_count=2,
                                            post_fn=_mk_post('["2", "4"]'))
        self.assertTrue(ok_ai["ok"])
        self.assertEqual(ok_ai["blanks"], ["2", "4"])

        bad_cnt = aihelper.answer_fill_blanks(cfg, question="两空题", blank_count=2,
                                              post_fn=_mk_post('["只有一空"]'))
        self.assertFalse(bad_cnt["ok"])
        self.assertEqual(bad_cnt["kind"], "bad_reply")

        skip_ai = aihelper.answer_fill_blanks(cfg, question="老师刚才黑板写的数字", blank_count=1,
                                              post_fn=_mk_post("[[SKIP]]"))
        self.assertFalse(skip_ai["ok"])
        self.assertEqual(skip_ai["kind"], "skip")

        # 3) prepare_auto_quiz 在 ai_answer 模式下自动用 AI 补齐缺参考答案的填空题
        qlist_ai = [
            {"id": 301, "type": 2, "ismust": 0, "content": "<p>1+1=___</p>",
             "answer": [{"name": "1", "content": "<p>2</p>"}]},
            {"id": 302, "type": 2, "ismust": 0, "content": "<p>水的化学式是___，氧气是___</p>",
             "answer": []},
        ]
        html_a = f"<script>var questionList = {json.dumps(qlist_ai)}; var active = {{\"status\": 1}};</script>"
        api_a = _FakeApi(get_resp=core.Resp(200, html_a, ""))
        item_a = {"activeId": "4303", "type": 42, "courseId": "10", "classId": "20",
                  "url": f"{ci.MOBILELEARN}/widget/quiz/stu?activeId=4303"}
        svc.record_activity("10001", item_a)

        orig_fb = aihelper.answer_fill_blanks
        orig_cfg = aihelper.is_configured
        try:
            aihelper.is_configured = lambda c: True
            aihelper.answer_fill_blanks = lambda c, **kw: {"ok": True, "blanks": ["H2O", "O2"]}
            prep_ai = svc.prepare_auto_quiz(api_a, item_a, subjective_mode="ai_answer", ai_cfg={"model": "m"})
            self.assertTrue(prep_ai["ready"])
            self.assertTrue(prep_ai["usedAi"])
            self.assertEqual(prep_ai["answers"]["301"], ["2"])
            self.assertEqual(prep_ai["answers"]["302"], ["H2O", "O2"])
        finally:
            aihelper.answer_fill_blanks = orig_fb
            aihelper.is_configured = orig_cfg

    def test_semicolon_answers_not_truncated_and_list_student_answer(self):
        """简答/填空参考答案中的中英文分号不得截断，且列表形态 studentAnswer 正常回显。"""
        qlist = [
            {
                "id": 501,
                "type": 4,
                "ismust": 0,
                "content": "<p>写出交换变量的语句</p>",
                "answer": [{"name": "1", "content": "<p>int t = a; a = b; b = t;</p>"}],
                "studentAnswer": {"content": "int t = a; a = b; b = t;"},
            },
            {
                "id": 502,
                "type": 2,
                "ismust": 0,
                "content": "<p>写出欧姆定律和电功率公式：___</p>",
                "answer": [{"name": "1", "content": "<p>U=IR；P=UI</p>"}],
                "studentAnswer": [{"name": "1", "content": "U=IR；P=UI"}],
            },
        ]
        html_doc = f"<script>var questionList = {json.dumps(qlist)}; var active = {{\"status\": 1}};</script>"
        api = _FakeApi(get_resp=core.Resp(200, html_doc, ""))
        svc = ci.CxInteractService()
        item = {"activeId": "4501", "type": 42, "courseId": "10", "classId": "20",
                "url": f"{ci.MOBILELEARN}/widget/quiz/stu?activeId=4501"}
        svc.record_activity("10001", item)

        det = svc.quiz_detail(api, "4501")
        self.assertEqual(det["questions"][0]["suggestedText"], "int t = a; a = b; b = t;")
        self.assertEqual(det["questions"][1]["suggestedBlanks"], ["U=IR；P=UI"])
        self.assertEqual(det["questions"][1]["studentAnswer"], ["U=IR；P=UI"])

    def test_image_stem_ai_vision_download_and_degradation(self):
        """带 <img> 的简答/填空题正确传图给 AI；图片拉取失败与模型不支持视觉时返回明确 notifyReason。"""
        import aihelper

        png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        jpg_bytes = b"\xff\xd8\xff\xe0" + b"\x00" * 32
        img1 = "https://p.ananas.chaoxing.com/star3/origin/formula_subj.png"
        img2 = "https://p.ananas.chaoxing.com/star3/origin/formula_blank.jpg"

        qlist = [
            {
                "id": 601,
                "type": 4,
                "ismust": 0,
                "content": f'<p><img data-original="{img1}" src=""></p>',
                "answer": [],
            },
            {
                "id": 602,
                "type": 2,
                "ismust": 0,
                "content": f'<p>求极限：<img src="{img2}"> = ___</p>',
                "answer": [],
            },
        ]
        html_doc = f"<script>var questionList = {json.dumps(qlist)}; var active = {{\"status\": 1}};</script>"

        class _ApiWithCookie(_FakeApi):
            class _Store:
                def get_cookie(self):
                    return "UID=10001; fid=123"
            store = _Store()

        api = _ApiWithCookie(get_resp=core.Resp(200, html_doc, ""))
        svc = ci.CxInteractService()
        item = {"activeId": "4601", "type": 42, "courseId": "10", "classId": "20",
                "url": f"{ci.MOBILELEARN}/widget/quiz/stu?activeId=4601"}
        svc.record_activity("10001", item)

        # 1) 正常拉图并透传给 answer_subjective / answer_fill_blanks（校验 Cookie & Referer）
        seen_reqs = []
        seen_subj = {}
        seen_blank = {}

        class _FakeUrlResp:
            def __init__(self, data, ct):
                self.status = 200
                self._data = data
                self.headers = {"Content-Type": ct}
            def read(self, n=-1):
                return self._data
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        orig_urlopen = ci.urllib.request.urlopen
        orig_cfg = aihelper.is_configured
        orig_subj = aihelper.answer_subjective
        orig_blank = aihelper.answer_fill_blanks
        try:
            def _fake_open(req, timeout=10):
                seen_reqs.append((req.full_url, req.get_header("Cookie"), req.get_header("Referer")))
                if req.full_url == img1:
                    return _FakeUrlResp(png_bytes, "image/png")
                return _FakeUrlResp(jpg_bytes, "image/jpeg")

            ci.urllib.request.urlopen = _fake_open
            aihelper.is_configured = lambda c: True

            def _cap_subj(c, **kw):
                seen_subj.update(kw)
                return {"ok": True, "answer": "按公式推导可得收敛。"}

            def _cap_blank(c, **kw):
                seen_blank.update(kw)
                return {"ok": True, "blanks": ["e"]}

            aihelper.answer_subjective = _cap_subj
            aihelper.answer_fill_blanks = _cap_blank

            prep_ok = svc.prepare_auto_quiz(api, item, subjective_mode="ai_answer", ai_cfg={"model": "gpt-4o"})
            self.assertTrue(prep_ok["ready"])
            self.assertTrue(prep_ok["usedAi"])
            self.assertEqual(seen_subj.get("image_bytes"), png_bytes)
            self.assertEqual(seen_subj.get("image_mime"), "image/png")
            self.assertEqual(seen_blank.get("image_bytes"), jpg_bytes)
            self.assertEqual(seen_blank.get("image_mime"), "image/jpeg")
            self.assertTrue(all(ck == "UID=10001; fid=123" and "chaoxing.com" in (ref or "") for _, ck, ref in seen_reqs))

            # 2) 图片下载失败 -> 明确中止并返回可读 notifyReason
            def _fail_open(req, timeout=10):
                raise ci.urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, None)

            ci.urllib.request.urlopen = _fail_open
            prep_img_err = svc.prepare_auto_quiz(api, item, subjective_mode="ai_answer", ai_cfg={"model": "gpt-4o"})
            self.assertFalse(prep_img_err["ready"])
            self.assertTrue(prep_img_err.get("needNotify"))
            self.assertIn("图片拉取失败", prep_img_err.get("notifyReason", ""))

            # 3) 模型不支持视觉（HTTP 400）-> aihelper 归类为 vision_unsupported 且 prepare_auto_quiz 返回清晰提示
            ci.urllib.request.urlopen = _fake_open
            aihelper.answer_subjective = orig_subj
            aihelper.answer_fill_blanks = orig_blank
            cfg = {"protocol": "openai", "baseUrl": "https://api.example.com/v1", "model": "text-only", "apiKey": "sk-t"}
            r_vis = aihelper.answer_fill_blanks(
                cfg, question="", blank_count=1, image_bytes=jpg_bytes, image_mime="image/jpeg",
                post_fn=lambda u, k, p, timeout=45, protocol="openai": (400, {}, "image input is not supported"),
            )
            self.assertFalse(r_vis["ok"])
            self.assertEqual(r_vis["kind"], "vision_unsupported")

            aihelper.answer_subjective = lambda c, **kw: {"ok": False, "kind": "vision_unsupported", "error": "不支持图片"}
            prep_vis_err = svc.prepare_auto_quiz(api, item, subjective_mode="ai_answer", ai_cfg=cfg)
            self.assertFalse(prep_vis_err["ready"])
            self.assertTrue(prep_vis_err.get("needNotify"))
            self.assertIn("不支持看图", prep_vis_err.get("notifyReason", ""))
        finally:
            ci.urllib.request.urlopen = orig_urlopen
            aihelper.is_configured = orig_cfg
            aihelper.answer_subjective = orig_subj
            aihelper.answer_fill_blanks = orig_blank

    def test_zero_answer_preserved_and_html_image_rejected(self):
        """数值 0 作为填空参考答案/提交值不得被真值判断吞掉；魔数不匹配的 HTML 错误页不得被当图片送给模型。"""
        self.assertEqual(ci._norm_blank_text(0), "0")
        self.assertEqual(ci.extract_plain_text(0), "0")
        self.assertEqual(ci._extract_blank_suggestion(0), "0")
        self.assertTrue(ci._has_real_student_answer({"blankAnswer": [{"name": "1", "content": 0}]}))
        self.assertEqual(
            ci._extract_student_answer({"studentAnswer": {"blankAnswer": [{"name": "1", "content": 0}]}}, 2),
            ["0"],
        )
        self.assertEqual(ci._detect_img_mime(b"<html>403</html>", "image/png"), "")

        qlist = [
            {
                "id": 701,
                "type": 2,
                "ismust": 0,
                "content": "<p>sin(0) = ___</p>",
                "answer": [{"name": "1", "content": 0}],
            },
        ]
        html_doc = f"<script>var questionList = {json.dumps(qlist)}; var active = {{\"status\": 1}};</script>"
        api = _FakeApi(get_resp=core.Resp(200, html_doc, ""))
        svc = ci.CxInteractService()
        item = {"activeId": "4701", "type": 42, "courseId": "10", "classId": "20",
                "url": f"{ci.MOBILELEARN}/widget/quiz/stu?activeId=4701"}
        svc.record_activity("10001", item)
        det = svc.quiz_detail(api, "4701")
        self.assertEqual(det["questions"][0]["suggestedBlanks"], ["0"])
        prep = svc.prepare_auto_quiz(api, item)
        self.assertTrue(prep["ready"])
        self.assertEqual(prep["answers"]["701"], ["0"])

    def test_quiz_submit_mutex_and_detail_auto_submit_at(self):
        """手动与后台并发提交应由活动级互斥锁防双发，且 quiz_detail 返回 autoSubmitAt。"""
        import time as _t

        svc = ci.CxInteractService()
        future_s = _t.time() + 180.0
        svc.record_activity("10001", {
            "activeId": "4801", "type": 42, "courseId": "C1", "classId": "CL1",
            "name": "并发互斥测试", "status": 1,
            "url": f"{ci.MOBILELEARN}/widget/question/toAnswer?activeId=4801",
        })
        with svc._lock:
            svc._auto_schedule[("10001", "4801")] = future_s

        class _FakeQuizApi:
            uid = "10001"

            def __init__(self):
                self.post_count = 0

            def _get(self, url, **kw):
                if "toAnswer" in url:
                    qlist = json.dumps([{
                        "id": 9001, "type": 0, "content": "1+1=?",
                        "answer": [{"name": "A", "content": "2"}],
                        "personAnswer": {"myoption": ""},
                    }])
                    act = json.dumps({"id": 4801, "status": 1, "endTime": int((future_s + 60) * 1000)})
                    html = f"<script>var questionList = {qlist}; var active = {act};</script>"
                    return type("R", (), {"status": 200, "body": html, "url": url, "headers": {}})()
                return type("R", (), {
                    "status": 200,
                    "body": json.dumps({"result": 1, "data": {"status": 1}}),
                })()

            def _post(self, *args, **kw):
                return type("R", (), {
                    "status": 200,
                    "body": json.dumps({"result": 1, "status": 1, "type": 42}),
                })()

            def _post_json(self, url, params=None, body=None):
                self.post_count += 1
                return type("R", (), {
                    "status": 200,
                    "body": json.dumps({"result": 1, "msg": "提交成功"}),
                })()

        api = _FakeQuizApi()
        det = svc.quiz_detail(api, "4801")
        self.assertTrue(det.get("ok"), f"quiz_detail 应成功: {det}")
        self.assertEqual(det.get("autoSubmitAt"), int(future_s * 1000))

        r1 = svc.quiz_submit(api, "C1", "CL1", "4801", {"9001": "A"})
        self.assertTrue(r1.get("ok"))
        self.assertEqual(api.post_count, 1)

        # 二次提交（模拟后台与手动同时撞车）应直接短路返回 alreadySubmitted，不再发 HTTP POST
        r2 = svc.quiz_submit(api, "C1", "CL1", "4801", {"9001": "A"})
        self.assertFalse(r2.get("ok"))
        self.assertTrue(r2.get("alreadySubmitted"))
        self.assertEqual(r2.get("code"), "already_submitted")
        self.assertEqual(api.post_count, 1)

        # 提交后 autoSubmitAt 归零
        det2 = svc.quiz_detail(api, "4801")
        self.assertEqual(det2.get("autoSubmitAt"), 0)

    def test_submit_error_codes_structured(self):
        """提交类接口失败统一返回稳定 code（前端不再按中文 msg 分支），上游文案在后端归一。"""
        import time as _t

        def _resp(payload):
            return core.Resp(200, json.dumps(payload, ensure_ascii=False), "")

        # 1) 本地互斥短路：已提交返回 code=already_submitted，且不发任何 HTTP 请求
        svc = ci.CxInteractService()
        svc._submitted[("10001", "5001")] = _t.time()

        class _NoHttpApi:
            uid = "10001"

            def _get(self, *a, **kw):
                raise AssertionError("已提交短路不应发起 GET")

            def _post(self, *a, **kw):
                raise AssertionError("已提交短路不应发起 POST")

            def _post_json(self, *a, **kw):
                raise AssertionError("已提交短路不应发起 POST JSON")

        r_local = svc.quiz_submit(_NoHttpApi(), "C1", "CL1", "5001", {"1": "A"})
        self.assertFalse(r_local["ok"])
        self.assertEqual(r_local["code"], ci.ERR_ALREADY_SUBMITTED)
        self.assertTrue(r_local["alreadySubmitted"])

        # 2) quiz_status 非进行中：code=ended
        class _EndedApi:
            uid = "10001"

            def _json(self, resp):
                return json.loads(resp.body)

            def _post(self, url, *a, **kw):
                return _resp({"result": 1, "status": 2, "type": 42})

            def _post_json(self, url, *a, **kw):
                raise AssertionError("已结束不应调用提交接口")

        r_end = svc.quiz_submit(_EndedApi(), "C1", "CL1", "5002", {"1": "A"})
        self.assertFalse(r_end["ok"])
        self.assertEqual(r_end["code"], ci.ERR_ENDED)

        # 3) 上游拒绝但只给中文文案：在后端归一成 code，文案推测的已提交必须经详情接口核实后才写 _submitted
        class _RejectApi:
            uid = "10001"
            submit_msg = "该活动已结束"
            remote_answered = False

            def _json(self, resp):
                return json.loads(resp.body)

            def _post(self, url, *a, **kw):
                return _resp({"result": 1, "status": 1, "type": 42})

            def _post_json(self, url, *a, **kw):
                return _resp({"result": 0, "msg": self.submit_msg})

        api3 = _RejectApi()
        svc3 = ci.CxInteractService()
        svc3._quiz_cache[("10001", "5003")] = {"quiz_list": [{"id": 11, "type": 0}]}
        svc3._auto_schedule[("10001", "5003")] = _t.time() + 120
        now_ms = int(_t.time() * 1000)
        svc3._activity_cache.clear()
        svc3.record_activity("10001", {"activeId": "5003", "type": 42, "status": 1, "name": "练习", "msgTime": now_ms}, source="scan")
        self.assertEqual([x["activeId"] for x in svc3.list_interactions(api3)], ["5003"])
        r_rej1 = svc3.quiz_submit(api3, "C1", "CL1", "5003", {"11": "A"})
        self.assertEqual(r_rej1["code"], ci.ERR_ENDED)
        self.assertEqual(r_rej1["msg"], "该活动已结束")
        self.assertNotIn(("10001", "5003"), svc3._auto_schedule)
        # 陈旧扫描缓存（status=1）在 refreshList 后不得将已结束活动复活为进行中
        after_items = svc3.list_interactions(
            api3,
            scan_items=[{"activeId": "5003", "type": 42, "status": 1, "name": "练习", "msgTime": now_ms}],
        )
        self.assertEqual([x["activeId"] for x in after_items], [])

        # P1-1: 上游返回推测性「网络超时，请确认是否已提交」或未核实的「您已经提交过了」→ 不写 _submitted，允许重交
        svc3b = ci.CxInteractService()
        post_hits = {"n": 0}

        class _CountingRejectApi:
            uid = "10001"
            submit_msg = "网络超时，请确认是否已提交"
            remote_answered = False

            def _json(self, resp):
                return json.loads(resp.body)

            def _get(self, url, *a, **kw):
                return _resp({})

            def _post(self, url, *a, **kw):
                return _resp({"result": 1, "status": 1, "type": 42})

            def _post_json(self, url, *a, **kw):
                post_hits["n"] += 1
                return _resp({"result": 0, "msg": self.submit_msg})

        capi = _CountingRejectApi()
        svc3b._quiz_cache[("10001", "5005")] = {"quiz_list": [{"id": 11, "type": 0}]}
        verify_lock_seen = []
        def _fake_detail(api, aid):
            verify_lock_seen.append(svc3b._get_submit_lock("10001", "5005").locked())
            return {"ok": True, "active": {"answered": api.remote_answered}}
        svc3b.quiz_detail = _fake_detail
        r_to1 = svc3b.quiz_submit(capi, "C1", "CL1", "5005", {"11": "A"})
        self.assertEqual(r_to1["code"], ci.ERR_NETWORK)
        self.assertFalse(svc3b.is_submitted("10001", "5005"))
        # 未核实前第二次提交仍会真正发出请求
        capi.submit_msg = "您已经提交过了，请勿重复操作"
        svc3b._auto_schedule[("10001", "5005")] = _t.time() + 120
        r_maybe = svc3b.quiz_submit(capi, "C1", "CL1", "5005", {"11": "A"})
        self.assertEqual(r_maybe["code"], ci.ERR_MAYBE_SUBMITTED)
        self.assertFalse(svc3b.is_submitted("10001", "5005"))
        self.assertIn(("10001", "5005"), svc3b._auto_schedule)
        self.assertEqual(post_hits["n"], 2)
        # 服务端 quiz_detail 核实 answered=True 后才升级为 already_submitted 并写 _submitted + 清 _auto_schedule
        capi.remote_answered = True
        r_conf = svc3b.quiz_submit(capi, "C1", "CL1", "5005", {"11": "A"})
        self.assertEqual(r_conf["code"], ci.ERR_ALREADY_SUBMITTED)
        self.assertTrue(r_conf.get("alreadySubmitted"))
        self.assertTrue(svc3b.is_submitted("10001", "5005"))
        self.assertNotIn(("10001", "5005"), svc3b._auto_schedule)
        # 二次核实请求详情必须在提交锁之外执行，避免拉长同活动提交锁持有时间
        self.assertTrue(verify_lock_seen)
        self.assertTrue(all(not held for held in verify_lock_seen), verify_lock_seen)

        svc3._quiz_cache[("10001", "5003b")] = {"quiz_list": [{"id": 11, "type": 0}]}
        api3.submit_msg = "服务器开小差了"
        r_rej3 = svc3.quiz_submit(api3, "C1", "CL1", "5003b", {"11": "A"})
        self.assertEqual(r_rej3["code"], ci.ERR_UPSTREAM)
        self.assertFalse(svc3.is_submitted("10001", "5003b"))

        # P1-2: checkActiveStatus 业务失败/缺 status → upstream_error；status=0 → not_started（不得误标 ended）
        class _BusyStatusApi:
            uid = "10001"
            payload = {"result": 0, "msg": "服务器繁忙"}

            def _json(self, resp):
                return json.loads(resp.body)

            def _post(self, url, *a, **kw):
                return _resp(self.payload)

            def _post_json(self, url, *a, **kw):
                raise AssertionError("状态异常时不应提交")

        bapi = _BusyStatusApi()
        svc3.record_activity("10001", {"activeId": "5006", "type": 42, "status": 1, "name": "练习2", "msgTime": now_ms}, source="scan")
        self.assertEqual(svc3._activity_cache[("10001", "5006")]["status"], 1)
        svc3._auto_schedule[("10001", "5006")] = _t.time() + 120
        r_busy = svc3.quiz_submit(bapi, "C1", "CL1", "5006", {"11": "A"})
        self.assertEqual(r_busy["code"], ci.ERR_UPSTREAM)
        self.assertEqual(svc3._activity_cache[("10001", "5006")]["status"], 1)
        self.assertIn(("10001", "5006"), svc3._auto_schedule)
        bapi.payload = {"result": 1, "status": 0}
        r_ns = svc3.quiz_submit(bapi, "C1", "CL1", "5006", {"11": "A"})
        self.assertEqual(r_ns["code"], ci.ERR_NOT_STARTED)
        self.assertEqual(svc3._activity_cache[("10001", "5006")]["status"], 1)
        # result 只把明确的 0 当业务失败；未知取值（如 2）不拦截，由 status 字段决定状态
        bapi.payload = {"result": 0, "status": 1}
        st_fail = svc3.quiz_status(bapi, "CL1", "5006")
        self.assertTrue(st_fail.get("error"))
        self.assertFalse(st_fail["active"])
        bapi.payload = {"result": 2, "status": 1}
        st_unknown = svc3.quiz_status(bapi, "CL1", "5006")
        self.assertFalse(st_unknown.get("error"))
        self.assertTrue(st_unknown["active"])
        self.assertEqual(st_unknown["status"], 1)

        # 4) 投票 / 问卷 / 主题讨论同样带 code，且 ended 时同步标记活动 status=2
        class _VoteApi:
            uid = "10001"

            def _json(self, resp):
                return json.loads(resp.body)

            def _post(self, url, *a, **kw):
                return _resp({"status": 0, "msg": "投票已截止"})

        svc.record_activity("10001", {"activeId": "6001", "type": 43, "status": 1, "name": "投票", "msgTime": now_ms}, source="scan")
        self.assertEqual(svc._activity_cache[("10001", "6001")]["status"], 1)
        r_vote = svc.vote_submit(_VoteApi(), "C1", "CL1", "6001", "1", "A")
        self.assertEqual(r_vote["code"], ci.ERR_ENDED)
        self.assertEqual(svc._activity_cache[("10001", "6001")]["status"], 2)
        self.assertEqual(svc.vote_submit(_VoteApi(), "C1", "CL1", "6001", "1", "  ")["code"],
                         ci.ERR_INVALID_PARAM)
        self.assertEqual(svc.topic_reply(_VoteApi(), "C1", "CL1", "6002", "  ")["code"],
                         ci.ERR_INVALID_PARAM)

        # 5) 文案归一函数边界：仅靠文案推测的重复/已提交一律归为 maybe_submitted，且不确定/网络/ended/限流优先级正确
        self.assertEqual(ci._infer_err_code("您已经答过了"), ci.ERR_MAYBE_SUBMITTED)
        self.assertEqual(ci._infer_err_code("您已交卷"), ci.ERR_MAYBE_SUBMITTED)
        self.assertEqual(ci._infer_err_code("请勿重复操作"), ci.ERR_MAYBE_SUBMITTED)
        self.assertEqual(ci._infer_err_code("您已投票"), ci.ERR_MAYBE_SUBMITTED)
        self.assertEqual(ci._infer_err_code("已提交，请稍后再试查看成绩"), ci.ERR_MAYBE_SUBMITTED)
        self.assertEqual(ci._infer_err_code("活动已结束，请勿重复提交"), ci.ERR_ENDED)
        self.assertEqual(ci._infer_err_code("该活动已过期"), ci.ERR_ENDED)
        self.assertEqual(ci._infer_err_code("连接已关闭"), ci.ERR_NETWORK)
        self.assertEqual(ci._infer_err_code("网络超时，请确认是否已提交"), ci.ERR_NETWORK)
        self.assertEqual(ci._infer_err_code("未找到已提交记录"), ci.ERR_UPSTREAM)
        self.assertEqual(ci._infer_err_code("操作处理中，请勿重复提交"), ci.ERR_UPSTREAM)
        self.assertEqual(ci._infer_err_code("系统繁忙，请勿重复操作"), ci.ERR_UPSTREAM)
        self.assertEqual(ci._infer_err_code("操作过于频繁，请勿重复操作"), ci.ERR_UPSTREAM)
        self.assertEqual(ci._infer_err_code("提交失败，请勿重复操作"), ci.ERR_UPSTREAM)
        self.assertEqual(ci._infer_err_code("题目缓存已过期，请重新打开"), ci.ERR_UPSTREAM)
        self.assertEqual(ci._infer_err_code("登录已过期，请重新登录"), ci.ERR_UPSTREAM)
        self.assertEqual(ci._infer_err_code("输入未开始"), ci.ERR_NOT_STARTED)
        self.assertEqual(ci._infer_err_code("参数不完整"), ci.ERR_INVALID_PARAM)
        self.assertEqual(ci._infer_err_code("该讨论暂不支持应用内回复"), ci.ERR_UNSUPPORTED)
        self.assertEqual(ci._infer_err_code("API_ACCESS_BLOCKED"), ci.ERR_NETWORK)

        # 6) 进行中随堂练习缓存缺失且重拉无 error 时，返回 upstream_error 而非 ended（避免前端误锁「已截止」）
        svc4 = ci.CxInteractService()
        svc4.quiz_detail = lambda api, aid: {"ok": False}
        r_cache_miss = svc4.quiz_submit(api3, "C1", "CL1", "5004", {"11": "A"})
        self.assertFalse(r_cache_miss["ok"])
        self.assertEqual(r_cache_miss["code"], ci.ERR_UPSTREAM)
        self.assertIn("缓存已过期", r_cache_miss["msg"])
        # _fail 不允许产生 code!='already_submitted' 但 alreadySubmitted=True 的矛盾字段
        bad_extra = ci._fail("x", ci.ERR_ENDED, alreadySubmitted=True)
        self.assertNotIn("alreadySubmitted", bad_extra)

    def test_ended_marker_expires_and_allows_fresh_scan(self):
        """_ended 只在 TTL 内压制陈旧扫描快照；过期后允许上游重新开放/误判恢复，并清理陈旧项。"""
        import time as _t
        svc = ci.CxInteractService()
        now_ms = int(_t.time() * 1000)
        item = {"activeId": "5101", "type": 42, "status": 1, "name": "练习", "msgTime": now_ms}
        svc.record_activity("10001", item, source="scan")
        svc._mark_activity_ended("10001", "5101")
        self.assertEqual(svc._activity_cache[("10001", "5101")]["status"], 2)

        # TTL 内：陈旧扫描快照（status=1）不得复活
        svc.record_activity("10001", item, source="scan")
        self.assertEqual(svc._activity_cache[("10001", "5101")]["status"], 2)
        self.assertIn(("10001", "5101"), svc._ended)

        # 超过 TTL：新快照可恢复为进行中，并清掉过期标记
        svc._ended[("10001", "5101")] = _t.time() - ci._ENDED_TTL_SEC - 1
        svc.record_activity("10001", item, source="scan")
        self.assertEqual(svc._activity_cache[("10001", "5101")]["status"], 1)
        self.assertNotIn(("10001", "5101"), svc._ended)

        # 写入新标记时清理已过期项，避免 _ended 长期堆积
        svc._ended[("10001", "old")] = _t.time() - ci._ENDED_TTL_SEC - 10
        for i in range(201):
            svc._ended[("10001", f"k{i}")] = _t.time() - ci._ENDED_TTL_SEC - 5
        svc._mark_activity_ended("10001", "5102")
        self.assertNotIn(("10001", "old"), svc._ended)
        self.assertIn(("10001", "5102"), svc._ended)

    def test_safe_img_redirect_strips_cookie_and_blocks_foreign_host(self):
        """题干图片 302 跳到 cldisk.com 时必须剥离 Cookie，跳到非白名单域名必须拦截。"""
        from urllib.parse import urlunparse
        handler = ci._SafeImgRedirectHandler()
        orig_req = ci.urllib.request.Request(
            f"{ci.MOBILELEARN}/img/1.png",
            headers={"Cookie": "UID=10001; fid=123"},
        )
        cdn_url = urlunparse(("https", "p." + ci._ALLOWED_IMG_DOMAINS[1], "/star3/origin/a.png", "", "", ""))
        cdn_req = handler.redirect_request(orig_req, None, 302, "Found", {}, cdn_url)
        self.assertIsNotNone(cdn_req)
        self.assertIsNone(cdn_req.get_header("Cookie"))

        evil_url = urlunparse(("https", "evil.invalid", "/steal.png", "", "", ""))
        with self.assertRaises(ci.urllib.error.URLError):
            handler.redirect_request(orig_req, None, 302, "Found", {}, evil_url)


if __name__ == "__main__":
    unittest.main()

