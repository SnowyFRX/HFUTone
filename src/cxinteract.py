# src/cxinteract.py（新建文件 — 扁平导入，严禁 from src.xxx）
from __future__ import annotations

import copy
import html
import ipaddress
import json
import re
import threading
import time
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, urlencode, urlparse

INTERACTION_TYPES = {
    42: "随堂练习",
    43: "投票",
    14: "问卷",
    11: "点名",
}

MOBILELEARN = "https://mobilelearn.chaoxing.com"
_QUIZ_CACHE_TTL = 900       # 15 分钟
_ACTIVITY_CACHE_TTL = 3600  # 1 小时

_SAFE_TAGS = {"p", "br", "b", "strong", "i", "em", "u", "sub", "sup", "span", "div", "img"}
_VOID_TAGS = {"br", "img"}
_SKIP_CONTENT_TAGS = {"script", "style", "iframe", "object", "svg"}

_ALLOWED_FETCH_DOMAINS = ("chaoxing.com",)
_ALLOWED_IMG_DOMAINS = ("chaoxing.com", "cldisk.com")


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _is_allowed_url(url: str, allowed_domains: tuple[str, ...]) -> bool:
    if not url:
        return False
    try:
        p = urlparse(url.strip())
    except Exception:
        return False
    if p.scheme not in ("http", "https"):
        return False
    host = (p.hostname or "").lower()
    if not host or host == "localhost":
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass
    if p.port not in (None, 80, 443):
        return False
    return any(host == d or host.endswith("." + d) for d in allowed_domains)


class _SafeHtmlSanitizer(HTMLParser):
    """带结束标签栈平衡的白名单 HTML 清洗器，防 XSS 与图片 Referer 防盗链。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._out: list[str] = []
        self._stack: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        t = tag.lower()
        if t in _SKIP_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0 or t not in _SAFE_TAGS:
            return
        if t == "img":
            src = ""
            for k, v in attrs:
                if k.lower() == "src" and v and _is_allowed_url(v, _ALLOWED_IMG_DOMAINS):
                    src = v.strip()
                    break
            if src:
                safe_src = html.escape(src, quote=True)
                self._out.append(
                    f'<img src="{safe_src}" referrerpolicy="no-referrer" loading="lazy">'
                )
            return
        self._out.append(f"<{t}>")
        if t not in _VOID_TAGS:
            self._stack.append(t)

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t in _SKIP_CONTENT_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0 or t not in _SAFE_TAGS or t in _VOID_TAGS:
            return
        if t in self._stack:
            while self._stack:
                top = self._stack.pop()
                self._out.append(f"</{top}>")
                if top == t:
                    break

    def handle_data(self, data: str):
        if self._skip_depth == 0:
            self._out.append(html.escape(data))

    def result(self) -> str:
        while self._stack:
            self._out.append(f"</{self._stack.pop()}>")
        return "".join(self._out)


def sanitize_html(raw: Any) -> str:
    if not raw:
        return ""
    parser = _SafeHtmlSanitizer()
    parser.feed(str(raw))
    parser.close()
    return parser.result()


def extract_plain_text(raw: Any) -> str:
    """提取纯文本（用于简答题参考答案，去除 <p>/<br> 等 HTML 标签并反转义）。"""
    if not raw:
        return ""
    s = re.sub(r"<br\s*/?>", "\n", str(raw), flags=re.I)
    s = re.sub(r"</p\s*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return html.unescape(s).strip()


def extract_js_json(text: str, var_names: tuple[str, ...]) -> Any:
    """从一个 HTML 页面里抠出内嵌的 JS 对象/数组。

    2026-12-17 实测修正：原先有两处过窄，导致学习通改版后 "随堂练习"
    一直报「题目解析失败（页面结构变更）」：

      ① 只在 <script> 标签内部搜索。学习通的初始数据有时塞在
         `<body onload="...">` 或 `data-*` 属性里，不在 <script> 内；
      ② 变量名前要求是白名单字符（`^` / 空白 / `;,(>.`）。真实页面常见
         `}` 或引号紧贴在 `questionList=` 前面，一律漏掉。

    现在：先扫 <script> 内层（最常见，也最快），再退化到全文；
    名字前的约束改成「不是标识符字符」的负向后视，覆盖面更宽。
    """
    decoder = json.JSONDecoder()
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", text, flags=re.I | re.S)
    pools = list(scripts)
    pools.append(text)          # 兜底：全文再来一遍

    for chunk in pools:
        for name in var_names:
            pattern = re.compile(
                rf"(?<![A-Za-z0-9_$])(?:(?:var|let|const)\s+|window\.)?"
                rf"{re.escape(name)}\s*=\s*",
                re.M,
            )
            for m in pattern.finditer(chunk):
                pos = m.end()
                while pos < len(chunk) and chunk[pos] in " \t\r\n":
                    pos += 1
                if pos >= len(chunk) or chunk[pos] not in "[{":
                    continue
                try:
                    obj, _ = decoder.raw_decode(chunk, pos)
                    return obj
                except json.JSONDecodeError:
                    continue
    return None


def _has_real_student_answer(stu_ans: Any) -> bool:
    if not stu_ans:
        return False
    if isinstance(stu_ans, str):
        return bool(stu_ans.strip())
    if isinstance(stu_ans, list):
        return any(_has_real_student_answer(x) for x in stu_ans)
    if isinstance(stu_ans, dict):
        for k in ("myoption", "content", "answer"):
            if str(stu_ans.get(k) or "").strip():
                return True
        for k in ("blankAnswer", "imgs", "recs"):
            v = stu_ans.get(k)
            if isinstance(v, list) and any(
                (isinstance(i, dict) and str(i.get("content") or "").strip()) or (isinstance(i, str) and i.strip())
                for i in v
            ):
                return True
        return False
    return False


def _json_or_err(api, resp) -> tuple[dict | None, str]:
    if resp is None:
        return None, "请求失败"
    status = getattr(resp, "status", 0)
    body = getattr(resp, "body", "") or ""
    if status == 403 or "API_ACCESS_BLOCKED" in body:
        return None, "API_ACCESS_BLOCKED"
    try:
        data = api._json(resp) if hasattr(api, "_json") else json.loads(body)
        if isinstance(data, dict):
            return data, ""
        return None, "接口返回非 JSON 对象"
    except Exception:
        return None, f"接口解析失败 (HTTP {status})"


class CxInteractService:
    """学习通课堂互动服务（无全局单例依赖，调用时传入具体 Cx 实例，天然兼容 P4 多账号）。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._quiz_cache: dict[tuple[str, str], dict] = {}
        self._activity_cache: dict[tuple[str, str], dict] = {}
        self._submitted: dict[tuple[str, str], float] = {}

    def record_activity(self, uid: str, item: dict, source: str = "im"):
        aid = str(item.get("activeId") or "")
        atype = _safe_int(item.get("type") if item.get("type") is not None else item.get("activeType"), 0)
        if not aid or atype not in INTERACTION_TYPES:
            return
        now = time.time()
        normalized = {
            "activeId": aid,
            "type": atype,
            "typeName": INTERACTION_TYPES[atype],
            "courseId": str(item.get("courseId") or ""),
            "classId": str(item.get("classId") or ""),
            "courseName": str(item.get("courseName") or ""),
            "name": str(item.get("name") or INTERACTION_TYPES[atype]),
            "status": _safe_int(item.get("status"), 1),
            "startTime": _safe_int(item.get("startTime"), 0),
            "endTime": _safe_int(item.get("endTime"), 0),
            "url": str(item.get("url") or ""),
            "source": source,
            "_ts": now,
        }
        with self._lock:
            key = (str(uid), aid)
            prev = self._activity_cache.get(key)
            if isinstance(prev, dict):
                # 2026-12-17 实测：原先每次都把 _ts 刷成 now，
                # 于是 _ACTIVITY_CACHE_TTL 永远不触发 —— 只要活动还在 IM 推送里，
                # 上午的互动就会一直挂在列表上。现在：
                #   · _first_seen 冻结在第一次见到它的时刻（TTL 按它算）；
                #   · _ts 只在内容真的变了（换标题 / 换时间 / 换状态）时刷新。
                normalized["_first_seen"] = prev.get("_first_seen") or prev.get("_ts") or now
                same = all(prev.get(k) == normalized.get(k)
                           for k in ("name", "startTime", "endTime", "status", "url"))
                normalized["_ts"] = prev.get("_ts") if same else now
            else:
                normalized["_first_seen"] = now
            self._activity_cache[key] = normalized

    def clear_cache(self, uid: str | None = None):
        """登出/切号时连同 _submitted 一起清理，防止旧状态残留隐藏卡片。"""
        with self._lock:
            if uid is None:
                self._activity_cache.clear()
                self._quiz_cache.clear()
                self._submitted.clear()
            else:
                u = str(uid)
                self._activity_cache = {k: v for k, v in self._activity_cache.items() if k[0] != u}
                self._quiz_cache = {k: v for k, v in self._quiz_cache.items() if k[0] != u}
                self._submitted = {k: v for k, v in self._submitted.items() if k[0] != u}

    def list_interactions(
        self,
        api,
        scan_items: list[dict] | None = None,
        allowed_types: tuple[int, ...] = (42,),  # Step 1: (42,)；Step 2: (42, 43, 14)；Step 3: (42, 43, 14, 11)
    ) -> list[dict]:
        uid = str(getattr(api, "uid", "") or "")
        for it in (scan_items or []):
            self.record_activity(uid, it, source="scan")

        now_s = time.time()
        now_ms = int(now_s * 1000)
        out = []
        with self._lock:
            for (k_uid, aid), item in list(self._activity_cache.items()):
                if now_s - item.get("_ts", 0) > _ACTIVITY_CACHE_TTL:
                    del self._activity_cache[(k_uid, aid)]
                    continue
                if k_uid != uid or item.get("type") not in allowed_types:
                    continue
                # 过期判定（2026-12-17 加强）：
                # IM 推送的互动通常只有 activeId / 课程名，没有 endTime，
                # 原先 `if end_ms and ...` 对 0 直接放行 → 上午的活动留到下午。
                # 现在三级兜底：结束时间 → 开始时间+默认窗口 → 首次见到时刻+TTL。
                end_ms = _safe_int(item.get("endTime"), 0)
                start_ms = _safe_int(item.get("startTime"), 0)
                first_s = float(item.get("_first_seen") or item.get("_ts") or 0)
                if end_ms:
                    if end_ms < now_ms:
                        continue
                elif start_ms:
                    # 互动类活动很少超过 45 分钟；没有结束时间就按它算
                    if start_ms + 45 * 60 * 1000 < now_ms:
                        continue
                elif first_s and (now_s - first_s) > _ACTIVITY_CACHE_TTL:
                    continue
                row = {k: v for k, v in item.items() if k not in ("_ts", "_first_seen")}
                row["answered"] = (uid, aid) in self._submitted
                # 2026-12-17：给前端一个稳定的分组键。同一门课的多个互动
                # （选人 + 随堂练习）收束到一组里，不再一条条散着铺。
                row["groupKey"] = str(item.get("courseId") or item.get("courseName")
                                      or item.get("classId") or "other")
                row["groupName"] = str(item.get("courseName") or "未命名课程")
                out.append(row)
        out.sort(key=lambda x: x.get("startTime") or 0, reverse=True)
        return out

    def _resolve_trusted_url(self, uid: str, active_id: str) -> str:
        with self._lock:
            item = self._activity_cache.get((str(uid), str(active_id)))
        url = (item or {}).get("url") or ""
        return url if _is_allowed_url(url, _ALLOWED_FETCH_DOMAINS) else ""

    # ---------- P1: 随堂练习 (type=42) ----------
    def quiz_status(self, api, class_id: str, active_id: str) -> dict:
        resp = api._post(
            f"{MOBILELEARN}/pptTestPaperStu/checkActiveStatus",
            {"classId": str(class_id), "activePrimaryId": str(active_id), "appType": "15"},
        )
        data, err = _json_or_err(api, resp)
        if err:
            return {"active": False, "status": 0, "error": err}
        st = _safe_int(data.get("status"), 0)
        return {"active": st == 1, "status": st, "type": _safe_int(data.get("type"), 42)}

    def quiz_detail(self, api, active_id: str) -> dict:
        uid = str(getattr(api, "uid", "") or "")
        url = self._resolve_trusted_url(uid, active_id)
        if not url:
            return {"ok": False, "degraded": True, "error": "未找到可信练习地址，请先刷新课程或前往学习通 App 作答"}

        resp = api._get(url)
        if getattr(resp, "status", 0) == 403 or "API_ACCESS_BLOCKED" in (getattr(resp, "body", "") or ""):
            return {"ok": False, "error": "API_ACCESS_BLOCKED"}
        html_text = getattr(resp, "body", "") or ""

        raw_list = extract_js_json(html_text, ("questionList", "quizList"))
        raw_active = extract_js_json(html_text, ("active",)) or {}
        if not isinstance(raw_list, list):
            return {"ok": False, "degraded": True, "error": "题目解析失败（页面结构变更），请前往学习通 App 作答"}

        with self._lock:
            self._prune_quiz_cache()
            self._quiz_cache[(uid, str(active_id))] = {
                "ts": time.time(),
                "quiz_list": copy.deepcopy(raw_list),
                "active": raw_active,
            }

        questions = []
        has_correct = False
        answered_all = bool(raw_list)

        for idx, q in enumerate(raw_list):
            qtype = _safe_int(q.get("type"), -1)
            qid = str(q["id"]) if q.get("id") is not None else str(idx)
            opts = []
            suggested = []
            suggested_text = ""

            if qtype == 4:
                ans_arr = q.get("answer") or []
                if isinstance(ans_arr, list) and ans_arr and isinstance(ans_arr[0], dict):
                    plain = extract_plain_text(ans_arr[0].get("answer"))
                    suggested_text = plain.split(";")[0].strip() if plain else ""
                    if suggested_text:
                        has_correct = True
            else:
                for opt in q.get("answer") or []:
                    if not isinstance(opt, dict):
                        continue
                    name = str(opt.get("name") or "")
                    is_ans = bool(opt.get("isanswer"))
                    if is_ans and name:
                        suggested.append(name)
                    opts.append({
                        "name": name,
                        "contentHtml": sanitize_html(opt.get("content")),
                        "isAnswer": is_ans,
                    })
                if suggested:
                    has_correct = True

            is_answered = _has_real_student_answer(q.get("studentAnswer"))
            if not is_answered:
                answered_all = False

            questions.append({
                "id": qid,
                "index": idx,
                "type": qtype,
                "supported": qtype in (0, 1, 3, 16, 4),
                "required": _safe_int(q.get("ismust"), 0) == 1,
                "contentHtml": sanitize_html(q.get("content")),
                "options": opts,
                "suggested": suggested,
                "suggestedText": suggested_text,
                "answered": is_answered,
            })

        return {
            "ok": True,
            "active": {
                "id": str(active_id),
                "type": 42,
                "status": _safe_int(raw_active.get("status"), 1),
                "endTime": _safe_int(raw_active.get("endTime"), 0),
                "isAnony": False,
                "answered": answered_all,
            },
            "hasCorrectAnswers": has_correct,
            "questions": questions,
        }

    def quiz_submit(self, api, course_id: str, class_id: str, active_id: str, answers: dict[str, Any]) -> dict:
        st = self.quiz_status(api, class_id, active_id)
        if st.get("error"):
            return {"ok": False, "msg": st["error"]}
        if not st["active"]:
            return {"ok": False, "msg": "随堂练习已结束"}

        uid = str(getattr(api, "uid", "") or "")
        with self._lock:
            cached = self._quiz_cache.get((uid, str(active_id)))
        if not cached:
            refreshed = self.quiz_detail(api, active_id)
            if not refreshed.get("ok"):
                return {"ok": False, "msg": refreshed.get("error", "题目缓存已过期，请重新打开")}
            with self._lock:
                cached = self._quiz_cache.get((uid, str(active_id)))

        submit_list = copy.deepcopy(cached["quiz_list"])
        for idx, q in enumerate(submit_list):
            qid = str(q["id"]) if q.get("id") is not None else str(idx)
            qtype = _safe_int(q.get("type"), -1)
            pa = q.get("personAnswer")
            if not isinstance(pa, dict):
                pa = {}
                q["personAnswer"] = pa
            # 对齐 course_helper pages/actives/quiz.dart:216-256 初始化 personAnswer 结构
            if qtype in (0, 1, 3, 16):
                pa.setdefault("myoption", "")
            elif qtype == 4:
                pa.setdefault("content", "")
                if not isinstance(pa.get("recs"), list):
                    pa["recs"] = []
                if not isinstance(pa.get("imgs"), list):
                    pa["imgs"] = []

            if qid not in answers:
                continue
            val = answers[qid]
            if qtype in (0, 3, 16):
                pa["myoption"] = str(val).strip()
            elif qtype == 1:
                if isinstance(val, list):
                    chosen = {str(x).strip() for x in val if str(x).strip()}
                    ordered = [str(o.get("name") or "") for o in (q.get("answer") or []) if str(o.get("name") or "") in chosen]
                    pa["myoption"] = "".join(ordered) if ordered else "".join(str(x).strip() for x in val)
                else:
                    pa["myoption"] = str(val).strip()
            elif qtype == 4:
                pa["content"] = str(val)

        resp = api._post_json(
            f"{MOBILELEARN}/v2/apis/studentQuestion/doQuestionAnswering",
            params={
                "activeId": str(active_id),
                "courseId": str(course_id),
                "classId": str(class_id),
                "DB_STRATEGY": "PRIMARY_KEY",
                "STRATEGY_PARA": "activeId",
            },
            body=submit_list,
        )
        data, err = _json_or_err(api, resp)
        if err:
            return {"ok": False, "msg": err}
        ok = _safe_int(data.get("result"), 0) == 1
        if ok:
            with self._lock:
                self._submitted[(uid, str(active_id))] = time.time()
        return {
            "ok": ok,
            "msg": str(data.get("msg") or data.get("errorMsg") or ("提交成功" if ok else "提交失败")),
        }

    # ---------- P3: 投票 (type=43) ----------
    def vote_detail(self, api, active_id: str) -> dict:
        # P2-4（2026-12-17 审查）：activeId 直接拼进查询串，含 & / # / = 时会截断。
        # 统一用 quote（同文件 pick_attend 已经这么做了）。
        resp = api._get(f"{MOBILELEARN}/v2/apis/quiz/quizDetail"
                        f"?activeId={quote(str(active_id), safe='')}")
        data, err = _json_or_err(api, resp)
        if err:
            return {"ok": False, "error": err}
        payload = data.get("data") or data
        # course_helper vote.dart:62,72 — 真实键为全小写 questionlist 与 pptActive.isanony
        active = payload.get("pptActive") or payload.get("active") or {}
        qlist = payload.get("questionlist") or payload.get("questionList") or []
        answered = payload.get("pptUserAttend") is not None
        raw_anony = active.get("isanony") if active.get("isanony") is not None else active.get("isAnony")

        questions = []
        for idx, q in enumerate(qlist):
            qid = str(q["id"]) if q.get("id") is not None else str(idx)
            opts = []
            for opt in q.get("answer") or []:
                if not isinstance(opt, dict):
                    continue
                opts.append({
                    "name": str(opt.get("name") or ""),
                    "contentHtml": sanitize_html(opt.get("content")),
                    "isAnswer": False,
                })
            questions.append({
                "id": qid,
                "index": idx,
                "type": 0,  # 投票单选
                "supported": True,
                "required": True,
                "contentHtml": sanitize_html(q.get("content")),
                "options": opts,
                "suggested": [],
                "suggestedText": "",
                "answered": answered,
            })

        return {
            "ok": True,
            "active": {
                "id": str(active_id),
                "type": 43,
                "status": _safe_int(active.get("status"), 1),
                "endTime": _safe_int(active.get("endTime") or active.get("endtime"), 0),
                "isAnony": _safe_int(raw_anony, 0) == 1,
                "answered": answered,
            },
            "hasCorrectAnswers": False,
            "questions": questions,
        }

    def vote_submit(
        self,
        api,
        course_id: str,
        class_id: str,
        active_id: str,
        question_id: str,
        option: str,
    ) -> dict:
        opt = str(option or "").strip()
        if not opt:
            return {"ok": False, "msg": "请选择投票选项"}
        resp = api._post(
            f"{MOBILELEARN}/widget/quickvote/doQuestion",
            {
                "activeId": str(active_id),
                "courseId": str(course_id),
                "classId": str(class_id),
                "questionId": str(question_id),
                "option": opt,
            },
        )
        data, err = _json_or_err(api, resp)
        if err:
            return {"ok": False, "msg": err}
        ok = _safe_int(data.get("status"), 0) == 1
        uid = str(getattr(api, "uid", "") or "")
        if ok:
            with self._lock:
                self._submitted[(uid, str(active_id))] = time.time()
        return {
            "ok": ok,
            "msg": str(data.get("msg") or data.get("errorMsg") or ("投票成功" if ok else "投票失败")),
        }

    # ---------- P3: 问卷 (type=14) ----------
    def questionnaire_detail(self, api, active_id: str) -> dict:
        # P2-4：同上，统一 URL 编码
        resp = api._get(f"{MOBILELEARN}/v2/apis/quiz/quizDetail"
                        f"?activeId={quote(str(active_id), safe='')}")
        data, err = _json_or_err(api, resp)
        if err:
            return {"ok": False, "error": err}
        payload = data.get("data") or data
        # course_helper questionnaire.dart:82 — 真实键为全小写 questionlist 与 pptActive
        active = payload.get("pptActive") or payload.get("active") or {}
        qlist = payload.get("questionlist") or payload.get("questionList") or []
        answered = payload.get("pptUserAttend") is not None
        raw_anony = active.get("isanony") if active.get("isanony") is not None else active.get("isAnony")

        questions = []
        for idx, q in enumerate(qlist):
            qtype = _safe_int(q.get("type"), -1)
            qid = str(q["id"]) if q.get("id") is not None else str(idx)
            opts = []
            if qtype != 4:
                for opt in q.get("answer") or []:
                    if not isinstance(opt, dict):
                        continue
                    opts.append({
                        "name": str(opt.get("name") or ""),
                        "contentHtml": sanitize_html(opt.get("content")),
                        "isAnswer": False,
                    })
            questions.append({
                "id": qid,
                "index": idx,
                "type": qtype,
                "supported": qtype in (0, 1, 3, 16, 4),
                "required": _safe_int(q.get("ismust"), 0) == 1,
                "contentHtml": sanitize_html(q.get("content")),
                "options": opts,
                "suggested": [],
                "suggestedText": "",
                "answered": answered,
            })

        return {
            "ok": True,
            "active": {
                "id": str(active_id),
                "type": 14,
                "status": _safe_int(active.get("status"), 1),
                "endTime": _safe_int(active.get("endTime") or active.get("endtime"), 0),
                "isAnony": _safe_int(raw_anony, 0) == 1,
                "answered": answered,
            },
            "hasCorrectAnswers": False,
            "questions": questions,
        }

    def questionnaire_submit(
        self,
        api,
        course_id: str,
        class_id: str,
        active_id: str,
        answers: dict[str, Any],
    ) -> dict:
        # course_helper api/quiz.dart:131-138 — 必须带 preventsubmit=1 与每题的 questionId={qid}
        pairs: list[tuple[str, str]] = [
            ("preventsubmit", "1"),
            ("courseId", str(course_id)),
            ("classId", str(class_id)),
            ("activeId", str(active_id)),
        ]
        for qid, val in (answers or {}).items():
            vals = [str(x or "").strip() for x in val] if isinstance(val, list) else [str(val or "").strip()]
            vals = [v for v in vals if v]
            if not vals:
                continue
            pairs.append(("questionId", str(qid)))
            key = f"answer{qid}"
            for v in vals:
                pairs.append((key, v))

        resp = api._post_form_pairs(
            f"{MOBILELEARN}/v2/apis/studentQuestion/doQuestion",
            pairs,
        )
        data, err = _json_or_err(api, resp)
        if err:
            return {"ok": False, "msg": err}
        ok = _safe_int(data.get("result"), 0) == 1
        uid = str(getattr(api, "uid", "") or "")
        if ok:
            with self._lock:
                self._submitted[(uid, str(active_id))] = time.time()
        return {
            "ok": ok,
            "msg": str(data.get("msg") or data.get("errorMsg") or ("提交成功" if ok else "提交失败")),
        }

    # ---------- P2: 点名 / 选人查询 (type=11) ----------
    def pick_attend(self, api, active_id: str) -> dict:
        qs = urlencode({
            "activeId": str(active_id),
            "qasort": "0",
            "screenMode": "0",
            "webCacheId": str(active_id),
            "_": str(int(time.time() * 1000)),
        })
        resp = api._get(f"{MOBILELEARN}/widget/webcache/pick/stu/pickAttend?{qs}")
        data, err = _json_or_err(api, resp)
        if err:
            return {"ok": False, "state": "error", "picked": False, "chosen": [], "error": err}

        result_code = _safe_int(data.get("result"), 0)
        if result_code == 0:
            return {"ok": True, "state": "waiting", "picked": False, "chosen": []}

        payload = data.get("data") or {}
        st = _safe_int(payload.get("status"), 1)
        state = "running" if st == 1 else "ended"
        my_uid = str(getattr(api, "uid", "") or "")

        chosen = []
        picked = False
        for u in payload.get("userListChoose") or []:
            if not isinstance(u, dict):
                continue
            uid = str(u.get("userId") or u.get("uid") or "")
            is_me = bool(my_uid and uid == my_uid)
            if is_me:
                picked = True
            chosen.append({
                "userId": uid,
                "name": str(u.get("name") or u.get("realname") or ""),
                "isMe": is_me,
            })

        return {
            "ok": True,
            "state": state,
            "picked": picked,
            "chosen": chosen,
        }

    def _prune_quiz_cache(self):
        now = time.time()
        self._quiz_cache = {k: v for k, v in self._quiz_cache.items() if now - v["ts"] <= _QUIZ_CACHE_TTL}

