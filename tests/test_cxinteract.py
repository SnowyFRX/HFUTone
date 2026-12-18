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
                "answer": [{"name": "1", "content": "<p>0.42;0.420</p>"}],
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


if __name__ == "__main__":
    unittest.main()

