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
from urllib.parse import quote, urlencode, urljoin, urlparse

import yktcore as core

INTERACTION_TYPES = {
    42: "随堂练习",
    43: "投票",
    14: "问卷",
    11: "点名",
    5: "主题讨论",
}

MOBILELEARN = "https://mobilelearn.chaoxing.com"
_QUIZ_CACHE_TTL = 900       # 15 分钟
_ACTIVITY_CACHE_TTL = 3600  # 1 小时
# 活动没有 endTime 时，按「开始时间 + 90 分钟」判过期（一节大课的上限）
_ACTIVITY_DEFAULT_WINDOW = 90 * 60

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


def _norm_ms(val: Any) -> int:
    """时间统一成毫秒时间戳（接口有秒也有毫秒），无效值归 0。"""
    ms = _safe_int(val, 0)
    if ms <= 0:
        return 0
    if ms < 10_000_000_000:
        ms *= 1000
    return ms


def _norm_course_name(name: Any) -> str:
    """课程名归一化：去掉空白、忽略大小写，用于分组键与跨来源对齐。"""
    return re.sub(r"\s+", "", str(name or "")).casefold()


def _activity_ref_ms(item: dict) -> int:
    """活动归属日期用的时间基准：开始时间 → 消息时间 → 结束时间 → 首次见到。"""
    for k in ("startTime", "msgTime", "endTime"):
        ms = _norm_ms(item.get(k))
        if ms:
            return ms
    first_s = float(item.get("_first_seen") or item.get("_ts") or 0)
    return int(first_s * 1000) if first_s else 0


def _activity_active(item: dict) -> bool:
    """只展示「前台状态」（进行中）的活动，status==1。"""
    return _safe_int(item.get("status"), 0) == 1


def _activity_in_display_range(item: dict, now_s: float) -> bool:
    """只展示前天 / 昨天 / 今天（本地日期）的活动。"""
    ref_ms = _activity_ref_ms(item)
    if not ref_ms:
        return False
    lt = time.localtime(now_s)
    today_start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday,
                               0, 0, 0, 0, 0, -1))
    day_ms = 86400 * 1000
    start_ms = int(today_start * 1000) - 2 * day_ms
    end_ms = int(today_start * 1000) + day_ms
    return start_ms <= ref_ms < end_ms


def _activity_expired(item: dict, now_s: float) -> bool:
    """互动是否已过期。

    优先级：结束时间 → 开始时间 + 默认窗口 → 消息发送时间 + 缓存 TTL
    → 首次见到时间 + 缓存 TTL。IM 推送的互动没有 startTime/endTime，
    只能靠消息时间（msgTime）判断它是不是上午的旧消息。
    """
    now_ms = int(now_s * 1000)
    end_ms = _norm_ms(item.get("endTime"))
    if end_ms:
        return end_ms < now_ms
    start_ms = _norm_ms(item.get("startTime"))
    if start_ms:
        return start_ms + _ACTIVITY_DEFAULT_WINDOW * 1000 < now_ms
    msg_ms = _norm_ms(item.get("msgTime"))
    if msg_ms:
        return msg_ms + _ACTIVITY_CACHE_TTL * 1000 < now_ms
    # 扫描路（taskactivelist/activelist）无任何服务端时间戳的活动多为老师未手动结束的历史选人，
    # 绝不能拿 _first_seen 伪造成「今天刚刚」复活展示。
    if item.get("source") == "scan":
        return True
    first_s = float(item.get("_first_seen") or item.get("_ts") or 0)
    if not first_s:
        return True
    return (now_s - first_s) > _ACTIVITY_CACHE_TTL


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
    unescaped = html.unescape(text)
    if unescaped != text:
        pools.append(unescaped)  # 兜底：数据被 HTML 转义过（&quot; 等）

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
                # 兼容 questionList = JSON.parse("...") / JSON.parse('...') 形态
                if chunk.startswith("JSON.parse", pos):
                    pos += len("JSON.parse")
                    while pos < len(chunk) and chunk[pos] in " \t\r\n":
                        pos += 1
                    if pos < len(chunk) and chunk[pos] == "(":
                        pos += 1
                        while pos < len(chunk) and chunk[pos] in " \t\r\n":
                            pos += 1
                if pos >= len(chunk):
                    continue
                # 兼容 questionList = "[...]" / JSON.parse('[...]')（字符串再解一层）
                if chunk[pos] in ("'", '"'):
                    qc = chunk[pos]
                    if qc == '"':
                        try:
                            s, _ = decoder.raw_decode(chunk, pos)
                        except json.JSONDecodeError:
                            s = None
                    else:
                        buf: list[str] = []
                        i = pos + 1
                        while i < len(chunk):
                            c = chunk[i]
                            if c == "\\" and i + 1 < len(chunk):
                                nxt = chunk[i + 1]
                                if nxt in ("'", "\\"):
                                    buf.append(nxt)
                                else:
                                    buf.append("\\" + nxt)
                                i += 2
                                continue
                            if c == "'":
                                break
                            buf.append(c)
                            i += 1
                        s = "".join(buf)
                    if isinstance(s, str):
                        try:
                            obj = json.loads(s)
                            if isinstance(obj, (list, dict)):
                                return obj
                        except ValueError:
                            pass
                    continue
                if chunk[pos] not in "[{":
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
        self._topic_cache: dict[tuple[str, str], dict] = {}
        self._activity_cache: dict[tuple[str, str], dict] = {}
        self._submitted: dict[tuple[str, str], float] = {}
        self._auto_attempted: dict[tuple[str, str], float] = {}
        self._auto_schedule: dict[tuple[str, str], float] = {}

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
            "courseId": str(item.get("courseId") or "").strip(),
            "classId": str(item.get("classId") or "").strip(),
            "courseName": str(item.get("courseName") or "").strip(),
            "name": str(item.get("name") or INTERACTION_TYPES[atype]).strip(),
            "status": _safe_int(item.get("status"), 1),
            "startTime": _norm_ms(item.get("startTime")),
            "endTime": _norm_ms(item.get("endTime")),
            "msgTime": _norm_ms(item.get("msgTime")),
            "url": str(item.get("url") or "").strip(),
            "source": source,
            "_urlSource": source,
            "_urlAlt": "",
            "_ts": now,
        }
        with self._lock:
            key = (str(uid), aid)
            prev = self._activity_cache.get(key)
            if isinstance(prev, dict):
                # 2026-12-17 实测：原先每次都把 _ts 刷成 now，且 IM 推送的
                # startTime/endTime=0、url 可能和扫描路不同，直接整条覆盖会把
                # 扫描拿到的真实时间/地址冲掉，上午的互动于是永远不过期。
                # 现在改为「合并」：
                #   · 缺失的课程信息 / 时间用旧值补全；
                #   · 扫描路（taskactivelist）的 url 与 course_helper 的 active.url
                #     一致，优先级高于 IM 群消息里的 url；
                #   · _first_seen 冻结在第一次见到它的时刻；
                #   · _ts 只在内容真的变了（换标题 / 换时间 / 换状态）时刷新。
                for k in ("courseId", "classId", "courseName"):
                    if not normalized[k]:
                        normalized[k] = str(prev.get(k) or "")
                if not normalized["startTime"]:
                    normalized["startTime"] = _norm_ms(prev.get("startTime"))
                if not normalized["endTime"]:
                    normalized["endTime"] = _norm_ms(prev.get("endTime"))
                if not normalized["msgTime"]:
                    normalized["msgTime"] = _norm_ms(prev.get("msgTime"))
                incoming_url = normalized["url"]
                prev_url = str(prev.get("url") or "")
                prev_alt = str(prev.get("_urlAlt") or "")
                if not incoming_url:
                    normalized["url"] = prev_url
                    normalized["_urlSource"] = prev.get("_urlSource") or prev.get("source") or ""
                elif source != "scan" and prev.get("_urlSource") == "scan" and prev_url:
                    normalized["url"] = prev_url
                    normalized["_urlSource"] = "scan"
                # 保留另一个来源的地址作兜底：万一主地址解析失败还能试备用地址
                for u in (incoming_url, prev_url, prev_alt):
                    if u and u != normalized["url"]:
                        normalized["_urlAlt"] = u
                        break
                # 若该活动最初由 IM 实时推来，但后续扫描路记录未携带服务端时间戳，
                # 不能把 source 覆写成 scan 导致被「无时间戳扫描残留」规则误删。
                if (not normalized["startTime"] and not normalized["endTime"]
                        and not normalized["msgTime"] and prev.get("source") == "im"):
                    normalized["source"] = "im"
                normalized["_first_seen"] = prev.get("_first_seen") or prev.get("_ts") or now
                same = all(prev.get(k) == normalized.get(k)
                           for k in ("name", "startTime", "endTime", "status", "url"))
                normalized["_ts"] = prev.get("_ts") if same else now
            else:
                normalized["_first_seen"] = now
            # 已过期活动（上午的互动被漫游重放 / 扫描缓存重新灌入）不再入库，
            # 同时把缓存里的旧记录清掉，防止反复复活；但近三天内「已提交」的互动保留作回看凭证。
            is_sub = key in self._submitted
            if _activity_expired(normalized, now) and not (is_sub and _activity_in_display_range(normalized, now)):
                self._activity_cache.pop(key, None)
                return
            self._activity_cache[key] = normalized

    def clear_cache(self, uid: str | None = None):
        """登出/切号时连同 _submitted / _auto_attempted 一起清理，防止旧状态残留。"""
        with self._lock:
            if uid is None:
                self._activity_cache.clear()
                self._quiz_cache.clear()
                self._topic_cache.clear()
                self._submitted.clear()
                self._auto_attempted.clear()
                self._auto_schedule.clear()
            else:
                u = str(uid)
                self._activity_cache = {k: v for k, v in self._activity_cache.items() if k[0] != u}
                self._quiz_cache = {k: v for k, v in self._quiz_cache.items() if k[0] != u}
                self._topic_cache = {k: v for k, v in self._topic_cache.items() if k[0] != u}
                self._submitted = {k: v for k, v in self._submitted.items() if k[0] != u}
                self._auto_attempted = {k: v for k, v in self._auto_attempted.items() if k[0] != u}
                self._auto_schedule = {k: v for k, v in self._auto_schedule.items() if k[0] != u}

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
        out = []
        with self._lock:
            # 课程名 → courseId 对齐表：IM 推送的互动偶尔缺 courseId，
            # 若直接拿 courseName 当分组键，会和扫描路（有 courseId）分成两组。
            name_to_cid: dict[str, str] = {}
            cid_to_name: dict[str, str] = {}
            for (k_uid, _aid), item in self._activity_cache.items():
                if k_uid != uid:
                    continue
                cid = str(item.get("courseId") or "").strip()
                cname = str(item.get("courseName") or "").strip()
                if cid and cname:
                    cid_to_name.setdefault(cid, cname)
                    name_to_cid.setdefault(_norm_course_name(cname), cid)

            for (k_uid, aid), item in list(self._activity_cache.items()):
                # 过期判定（2026-12-17 加强）：
                # IM 推送的互动通常只有 activeId / 课程名，没有 endTime，
                # 现在统一交给 _activity_expired：结束时间 → 开始时间+窗口
                # → 消息时间+TTL → 首次见到时间+TTL。
                is_sub = (k_uid, aid) in self._submitted
                if _activity_expired(item, now_s) and not (is_sub and _activity_in_display_range(item, now_s)):
                    del self._activity_cache[(k_uid, aid)]
                    continue
                if k_uid != uid or item.get("type") not in allowed_types:
                    continue
                # 展示过滤：只保留前台状态（进行中）且日期在前天/昨天/今天的活动
                if not _activity_active(item):
                    continue
                if not _activity_in_display_range(item, now_s):
                    continue
                row = {k: v for k, v in item.items()
                       if k not in ("_ts", "_first_seen", "_urlSource", "_urlAlt")}
                row["displayTime"] = _activity_ref_ms(item)
                row["answered"] = (uid, aid) in self._submitted
                end_ms = _norm_ms(item.get("endTime"))
                row["expired"] = bool(end_ms and end_ms <= int(now_s * 1000))
                sched_s = self._auto_schedule.get((uid, aid), 0.0)
                row["autoSubmitAt"] = int(sched_s * 1000) if (sched_s > now_s and not row["answered"] and not row["expired"]) else 0
                cid = str(item.get("courseId") or "").strip()
                cname = str(item.get("courseName") or "").strip()
                if not cid and cname:
                    cid = name_to_cid.get(_norm_course_name(cname), "")
                if not cname and cid:
                    cname = cid_to_name.get(cid, "")
                row["courseId"] = cid or row.get("courseId") or ""
                row["courseName"] = cname or row.get("courseName") or ""
                # 2026-12-17：给前端一个稳定的分组键。同一门课的多个互动
                # （选人 + 随堂练习）收束到一组里，不再一条条散着铺。
                row["groupKey"] = (cid or _norm_course_name(cname)
                                   or str(item.get("classId") or "").strip() or "other")
                row["groupName"] = cname or "未命名课程"
                out.append(row)
        out.sort(key=lambda x: (x.get("startTime") or x.get("msgTime") or 0),
                 reverse=True)
        return out

    def _resolve_trusted_url(self, uid: str, active_id: str) -> str:
        urls = self._resolve_trusted_urls(uid, active_id)
        return urls[0] if urls else ""

    def _resolve_trusted_urls(self, uid: str, active_id: str) -> list[str]:
        with self._lock:
            item = self._activity_cache.get((str(uid), str(active_id))) or {}
        out: list[str] = []
        for u in (item.get("url") or "", item.get("_urlAlt") or ""):
            u = str(u or "").strip()
            if u and u not in out and _is_allowed_url(u, _ALLOWED_FETCH_DOMAINS):
                out.append(u)
        return out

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

    def _fetch_quiz_page(self, api, url: str):
        """抓取练习页，最多手动跟随 3 次 3xx 跳转。

        对齐 course_helper（lib/course_helper/api/api_service.dart）：它的 Dio
        默认 followRedirects=false，但 sendRequest 里用 allowRedirects 手动循环
        跟最多 3 跳。学习通的练习地址会 302 到真正的题目页；不跟随只能拿到一个
        空壳 302 响应，于是永远报「题目解析失败（页面结构变更）」。
        """
        cur = url
        resp = None
        for _ in range(4):
            resp = api._get(cur, with_headers=True)
            status = getattr(resp, "status", 0)
            if status not in (301, 302, 303, 307, 308):
                return resp, cur
            try:
                loc = resp.header("location")
            except Exception:                            # noqa: BLE001
                loc = ""
            if not loc:
                return resp, cur
            nxt = urljoin(cur, loc)
            if not _is_allowed_url(nxt, _ALLOWED_FETCH_DOMAINS):
                return resp, cur
            # 跟浏览器 / Dio CookieJar 一样，吸收跳转响应里的 Set-Cookie
            try:
                if hasattr(api, "_absorb_cookies"):
                    api._absorb_cookies(resp)
            except Exception:                            # noqa: BLE001
                pass
            cur = nxt
        return resp, cur

    def quiz_detail(self, api, active_id: str) -> dict:
        uid = str(getattr(api, "uid", "") or "")
        urls = self._resolve_trusted_urls(uid, active_id)
        if not urls:
            return {"ok": False, "degraded": True, "error": "未找到可信练习地址，请先刷新课程或前往学习通 App 作答"}

        resp = None
        final_url = ""
        html_text = ""
        raw_list = None
        raw_active = {}
        blocked_hit = False
        all_blocked = True
        for url in urls:
            resp, final_url = self._fetch_quiz_page(api, url)
            if getattr(resp, "status", 0) == 403 or "API_ACCESS_BLOCKED" in (getattr(resp, "body", "") or ""):
                # 主地址被风控拦截时继续试备用地址（IM 推送 url / 扫描 url 互为兜底）
                blocked_hit = True
                continue
            all_blocked = False
            html_text = getattr(resp, "body", "") or ""
            raw_list = extract_js_json(html_text, ("questionList", "quizList"))
            raw_active = extract_js_json(html_text, ("active",)) or {}
            if isinstance(raw_list, list):
                break

        if not isinstance(raw_list, list):
            if blocked_hit and all_blocked:
                return {"ok": False, "error": "API_ACCESS_BLOCKED"}
            core.log(
                f'[学习通][随堂练习] 题目解析失败 activeId={active_id} '
                f'status={getattr(resp, "status", 0)} url={final_url} '
                f'len={len(html_text)} hasQ={"questionList" in html_text} '
                f'hasQuiz={"quizList" in html_text}')
            return {"ok": False, "degraded": True, "error": "题目解析失败（页面结构变更），请前往学习通 App 作答"}

        active_status = _safe_int(raw_active.get("status"), 1)
        active_end_ms = _norm_ms(raw_active.get("endTime"))
        with self._lock:
            self._prune_quiz_cache()
            self._quiz_cache[(uid, str(active_id))] = {
                "ts": time.time(),
                "quiz_list": copy.deepcopy(raw_list),
                "active": raw_active,
            }
            cached_act = self._activity_cache.get((uid, str(active_id)))
            if isinstance(cached_act, dict):
                if active_end_ms and not _norm_ms(cached_act.get("endTime")):
                    cached_act["endTime"] = active_end_ms
                elif not active_end_ms:
                    active_end_ms = _norm_ms(cached_act.get("endTime"))
                if active_status != 1:
                    cached_act["status"] = active_status

        questions = []
        has_correct = False
        answered_all = bool(raw_list)

        for idx, q in enumerate(raw_list):
            qtype = _safe_int(q.get("type"), -1)
            qid = str(q["id"]) if q.get("id") is not None else str(idx)
            opts = []
            blanks = []
            suggested = []
            suggested_text = ""
            suggested_blanks = []

            if qtype == 4:
                ans_arr = q.get("answer") or []
                if isinstance(ans_arr, list) and ans_arr and isinstance(ans_arr[0], dict):
                    raw_ans = ans_arr[0].get("content")
                    if raw_ans is None or str(raw_ans).strip() == "":
                        raw_ans = ans_arr[0].get("answer")
                    plain = extract_plain_text(raw_ans)
                    suggested_text = plain.split(";")[0].strip() if plain else ""
                    if suggested_text:
                        has_correct = True
            elif qtype == 2:
                ans_arr = q.get("answer") or []
                if isinstance(ans_arr, list) and ans_arr:
                    for bidx, b in enumerate(ans_arr):
                        if not isinstance(b, dict):
                            continue
                        bname = str(b.get("name") or (bidx + 1))
                        raw_ans = b.get("content") if b.get("content") is not None else b.get("answer")
                        plain = extract_plain_text(raw_ans)
                        sug = plain.split(";")[0].strip() if plain else ""
                        blanks.append({"name": bname, "suggested": sug})
                        suggested_blanks.append(sug)
                if not blanks:
                    blanks.append({"name": "1", "suggested": ""})
                    suggested_blanks.append("")
                if any(suggested_blanks):
                    has_correct = True
                if len(suggested_blanks) == 1:
                    suggested_text = suggested_blanks[0]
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
                "supported": qtype in (0, 1, 2, 3, 16, 4),
                "required": _safe_int(q.get("ismust"), 0) == 1,
                "contentHtml": sanitize_html(q.get("content")),
                "options": opts,
                "blanks": blanks,
                "suggested": suggested,
                "suggestedText": suggested_text,
                "suggestedBlanks": suggested_blanks,
                "answered": is_answered,
            })

        return {
            "ok": True,
            "active": {
                "id": str(active_id),
                "type": 42,
                "status": active_status,
                "endTime": active_end_ms,
                "isAnony": False,
                "answered": answered_all,
            },
            "hasCorrectAnswers": has_correct,
            "questions": questions,
        }

    def quiz_submit(self, api, course_id: str, class_id: str, active_id: str, answers: dict[str, Any]) -> dict:
        uid = str(getattr(api, "uid", "") or "")
        st = self.quiz_status(api, class_id, active_id)
        if st.get("error"):
            return {"ok": False, "msg": st["error"]}
        if not st["active"]:
            with self._lock:
                cached_act = self._activity_cache.get((uid, str(active_id)))
                if isinstance(cached_act, dict):
                    cached_act["status"] = 2
            return {"ok": False, "msg": "随堂练习已结束"}

        with self._lock:
            cached = self._quiz_cache.get((uid, str(active_id)))
        if not cached:
            refreshed = self.quiz_detail(api, active_id)
            if not refreshed.get("ok"):
                return {"ok": False, "msg": refreshed.get("error", "题目缓存已过期，请重新打开")}
            with self._lock:
                cached = self._quiz_cache.get((uid, str(active_id)))
        if not cached:
            return {"ok": False, "msg": "题目缓存已过期，请重新打开"}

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
            elif qtype == 2:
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
            elif qtype == 2:
                vals = [str(x or "").strip() for x in val] if isinstance(val, list) else [str(val or "").strip()]
                ans_defs = q.get("answer") if isinstance(q.get("answer"), list) else []
                blank_list = []
                for bidx, v in enumerate(vals):
                    bname = str(bidx + 1)
                    if bidx < len(ans_defs) and isinstance(ans_defs[bidx], dict):
                        bname = str(ans_defs[bidx].get("name") or bname)
                    blank_list.append({"name": bname, "content": v})
                pa["blankAnswer"] = blank_list
                pa["content"] = vals[0] if len(vals) == 1 else "\n".join(vals)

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
                self._auto_schedule.pop((uid, str(active_id)), None)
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
                "endTime": _norm_ms(active.get("endTime") or active.get("endtime")),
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
                "endTime": _norm_ms(active.get("endTime") or active.get("endtime")),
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

    # ---------- 主题讨论 (type=5) ----------
    def topic_detail(self, api, active_id: str) -> dict:
        uid = str(getattr(api, "uid", "") or "")
        with self._lock:
            cached_act = dict(self._activity_cache.get((uid, str(active_id))) or {})

        title = str(cached_act.get("name") or "主题讨论")
        content_html = ""
        topic_id = ""
        bbsid = ""
        status = _safe_int(cached_act.get("status"), 1)
        end_ms = _norm_ms(cached_act.get("endTime"))
        answered = (uid, str(active_id)) in self._submitted

        # 1) 优先尝试移动端讨论详情接口
        try:
            qs = urlencode({"activeId": str(active_id)})
            resp = api._get(f"{MOBILELEARN}/v2/apis/discuss/getTopicDiscussInfo?{qs}")
            data, err = _json_or_err(api, resp)
            if not err and isinstance(data, dict):
                payload = data.get("data") if isinstance(data.get("data"), dict) else data
                if payload:
                    title = str(payload.get("title") or payload.get("name") or title)
                    raw_c = payload.get("content") or payload.get("desc") or payload.get("topicContent") or ""
                    if raw_c:
                        content_html = sanitize_html(raw_c)
                    topic_id = str(payload.get("topicId") or payload.get("uuid") or payload.get("id") or "")
                    bbsid = str(payload.get("bbsid") or payload.get("bbsId") or "")
                    if payload.get("status") is not None:
                        status = _safe_int(payload.get("status"), status)
                    if payload.get("endTime"):
                        end_ms = _norm_ms(payload.get("endTime")) or end_ms
                    if payload.get("isReply") or payload.get("answered"):
                        answered = True
        except Exception:                                  # noqa: BLE001
            pass

        # 2) 若接口未返回内容，尝试抓可信页面抽取标题与正文
        if not content_html:
            for url in self._resolve_trusted_urls(uid, active_id):
                try:
                    resp, _ = self._fetch_quiz_page(api, url)
                    body = getattr(resp, "body", "") or ""
                    if not body:
                        continue
                    if not bbsid:
                        m_bbs = re.search(r'bbsid["\']?\s*[:=]\s*["\']?([A-Za-z0-9_-]+)', body)
                        if m_bbs:
                            bbsid = m_bbs.group(1)
                    if not topic_id:
                        m_tid = re.search(r'(?:topicId|uuid)["\']?\s*[:=]\s*["\']?([A-Za-z0-9_-]+)', body)
                        if m_tid:
                            topic_id = m_tid.group(1)
                    m_cnt = re.search(r'<div[^>]+class=["\'][^"\']*(?:topicContent|discuss-content|content)[^"\']*["\'][^>]*>(.*?)</div>', body, flags=re.I | re.S)
                    if m_cnt:
                        content_html = sanitize_html(m_cnt.group(1))
                        break
                except Exception:                          # noqa: BLE001
                    continue

        with self._lock:
            self._topic_cache[(uid, str(active_id))] = {
                "ts": time.time(),
                "topicId": topic_id,
                "bbsid": bbsid,
                "courseId": str(cached_act.get("courseId") or ""),
                "classId": str(cached_act.get("classId") or ""),
            }

        return {
            "ok": True,
            "active": {
                "id": str(active_id),
                "type": 5,
                "status": status,
                "endTime": end_ms,
                "answered": answered,
            },
            "topic": {
                "title": title,
                "contentHtml": content_html,
                "topicId": topic_id,
                "bbsid": bbsid,
                "canReply": bool(topic_id and bbsid),
            },
        }

    def topic_reply(self, api, course_id: str, class_id: str, active_id: str, content: str) -> dict:
        text = str(content or "").strip()
        if not text:
            return {"ok": False, "msg": "请输入讨论回复内容"}
        uid = str(getattr(api, "uid", "") or "")
        with self._lock:
            meta = dict(self._topic_cache.get((uid, str(active_id))) or {})
        if not meta.get("topicId") or not meta.get("bbsid"):
            det = self.topic_detail(api, active_id)
            tinfo = det.get("topic") or {}
            meta["topicId"] = str(tinfo.get("topicId") or "")
            meta["bbsid"] = str(tinfo.get("bbsid") or "")
        if not meta.get("topicId") or not meta.get("bbsid"):
            return {"ok": False, "msg": "该讨论暂不支持应用内回复，请前往学习通 App 参与"}
        resp = api._post(
            f"{MOBILELEARN}/v2/apis/discuss/addTopicReply",
            {
                "activeId": str(active_id),
                "courseId": str(course_id or meta.get("courseId") or ""),
                "classId": str(class_id or meta.get("classId") or ""),
                "bbsid": meta["bbsid"],
                "topicId": meta["topicId"],
                "content": text,
            },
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
            "msg": str(data.get("msg") or data.get("errorMsg") or ("回复成功" if ok else "回复失败")),
        }

    # ---------- 随堂练习自动填入参考答案并按限时策略提交（零 AI 依赖） ----------
    @staticmethod
    def compute_auto_submit_at(
        start_ms: int,
        end_ms: int,
        found_at: float,
        questions: list[dict] | None = None,
        jitter: float = 0.0,
    ) -> tuple[float, str]:
        """计算拟人化提交时刻（对齐雨课堂限时尾声策略，零 AI 依赖）：

        - 有限时（end_ms > 0）：按时限线性递增比例（60s 50% → 300s+ 85%），
          扣减发现延迟（下限 40%），叠加轻微抖动，并在截止前留出安全余量。
        - 缺 endTime 兜底：按题型与含图情况本地估时（20~300s）。
        """
        prep = 2.0
        if end_ms > 0:
            end_s = end_ms / 1000.0
            start_s = (start_ms / 1000.0) if (start_ms > 0 and start_ms < end_ms) else found_at
            window = max(0.0, end_s - start_s)
            if window <= 4.0 or (end_s - found_at) <= 4.0:
                return found_at, "临近截止"
            ramp = min(1.0, max(0.0, (window - 60.0) / 240.0))
            base_ratio = 0.50 + (0.85 - 0.50) * ramp
            delay = max(0.0, found_at - start_s)
            ratio = base_ratio - (delay / window) + jitter
            ratio = max(0.40, min(0.85, ratio))
            target = start_s + ratio * window
            min_remain = min(30.0, max(8.0, window * 0.15))
            target = min(target, end_s - min_remain)
            target = max(target, found_at + prep)
            submit_at = min(target, end_s - 2.0)
            return submit_at, f"限时尾声策略（约 {int(round(ratio * 100))}% 处）"

        # 极少数缺 endTime 兜底：纯本地题型估时
        est_sec = 0.0
        for q in (questions or []):
            qt = _safe_int(q.get("type"), 0)
            if qt == 4:
                est_sec += 80.0
            elif qt == 2:
                est_sec += 60.0
            elif qt == 1:
                est_sec += 45.0
            else:
                est_sec += 30.0
            if "<img" in str(q.get("contentHtml") or "").lower():
                est_sec += 20.0
        if est_sec <= 0:
            est_sec = 35.0
        est_sec = max(20.0, min(300.0, est_sec * (1.0 + jitter)))
        start_s = (start_ms / 1000.0) if start_ms > 0 else found_at
        return max(found_at + prep, start_s + est_sec), f"本地题量估时（约 {int(round(est_sec))} 秒）"

    def is_submitted(self, uid: str, active_id: str) -> bool:
        with self._lock:
            return (str(uid), str(active_id)) in self._submitted

    def clear_auto_schedule(self, uid: str, active_id: str) -> None:
        with self._lock:
            self._auto_schedule.pop((str(uid), str(active_id)), None)

    def reset_auto_attempt(self, uid: str, active_id: str) -> None:
        """用户关闭开关或临时网络失败时释放占坑，允许后续重新调度。"""
        key = (str(uid), str(active_id))
        with self._lock:
            self._auto_schedule.pop(key, None)
            self._auto_attempted.pop(key, None)

    def should_auto_attempt(self, uid: str, active_id: str) -> bool:
        key = (str(uid), str(active_id))
        with self._lock:
            if key in self._submitted or key in self._auto_attempted:
                return False
            self._auto_attempted[key] = time.time()
            return True

    def prepare_auto_quiz(self, api, item: dict, found_at: float | None = None,
                          jitter: float = 0.0,
                          subjective_mode: str = "skip_notify",
                          ai_cfg: dict | None = None) -> dict:
        """拉题并校验全部必答题均有答案，按简答题策略处理主观题，计算定时提交时刻（不立即提交）。"""
        uid = str(getattr(api, "uid", "") or "")
        aid = str(item.get("activeId") or "").strip()
        cid = str(item.get("courseId") or "").strip()
        clid = str(item.get("classId") or "").strip()
        if not aid:
            return {"ok": False, "ready": False, "msg": "缺少 activeId"}
        mode = str(subjective_mode or "skip_notify").strip()
        if mode not in ("skip_notify", "ref_direct", "ai_answer"):
            mode = "skip_notify"

        detail = self.quiz_detail(api, aid)
        if not detail.get("ok"):
            return {
                "ok": False,
                "ready": False,
                "retryable": not bool(detail.get("degraded")),
                "msg": detail.get("error") or "拉题失败",
            }
        active = detail.get("active") or {}
        if active.get("answered"):
            return {"ok": True, "ready": False, "msg": "已作答"}
        now_s = time.time()
        end_ms = _norm_ms(active.get("endTime")) or _norm_ms(item.get("endTime"))
        start_ms = _norm_ms(item.get("startTime")) or _norm_ms(item.get("msgTime"))
        if end_ms and end_ms <= int(now_s * 1000):
            return {"ok": False, "ready": False, "msg": "已截止"}
        if _safe_int(active.get("status"), 1) != 1:
            return {"ok": False, "ready": False, "msg": "活动未在进行中"}

        qs = detail.get("questions") or []
        answers: dict[str, Any] = {}
        used_ai = False
        has_subjective = False
        course_name = str(item.get("courseName") or active.get("courseName") or "").strip()
        for q in qs:
            qid = str(q.get("id") or "")
            qtype = _safe_int(q.get("type"), -1)
            req = bool(q.get("required"))
            if not q.get("supported"):
                if req:
                    return {
                        "ok": False,
                        "ready": False,
                        "needNotify": True,
                        "notifyReason": "含暂不支持的必答题型，已跳过自动提交，请手动处理",
                        "msg": "含不支持的必答题型，已跳过自动提交",
                    }
                continue
            if qtype == 4:
                has_subjective = True
                val = str(q.get("suggestedText") or "").strip()
                if mode == "skip_notify":
                    if req:
                        return {
                            "ok": False,
                            "ready": False,
                            "needNotify": True,
                            "notifyReason": "含简答题，已按设置跳过自动提交，请手动核对作答",
                            "msg": "含简答题，已按设置跳过自动提交",
                        }
                    continue
                if mode == "ref_direct":
                    if val and not re.match(
                        r"^(?:答案略|略|无|无标准答案|见教材|参考教材|言之有理即可|酌情给分|开放题|开放性题目|自主作答)[。！!.\s]*$",
                        val,
                    ):
                        answers[qid] = val
                    elif req:
                        return {
                            "ok": False,
                            "ready": False,
                            "needNotify": True,
                            "notifyReason": "必答简答题无有效参考答案，已跳过自动提交，请手动填写",
                            "msg": "必答简答题无有效参考答案，已跳过自动提交",
                        }
                    continue
                # mode == "ai_answer"
                import aihelper
                if not aihelper.is_configured(ai_cfg):
                    if req:
                        return {
                            "ok": False,
                            "ready": False,
                            "needNotify": True,
                            "notifyReason": "未配置 AI 接口，简答题已降级跳过；请手动提交或在「设置 → 其他 → AI 随堂题辅助」配置",
                            "msg": "未配置 AI 接口，简答题已降级跳过",
                        }
                    continue
                raw_stem = str(q.get("contentHtml") or q.get("content") or q.get("title") or "")
                q_stem = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw_stem))).strip()
                ai_res = aihelper.answer_subjective(
                    ai_cfg, question=q_stem, reference=val, course_name=course_name
                )
                if ai_res.get("ok") and str(ai_res.get("answer") or "").strip():
                    answers[qid] = str(ai_res["answer"]).strip()
                    used_ai = True
                elif req:
                    err_txt = str(ai_res.get("error") or "接口异常").strip()
                    reason = (
                        f"{err_txt}，已跳过自动提交，请手动处理"
                        if ai_res.get("kind") in ("skip", "unsafe_reply")
                        else f"AI 简答题作答失败（{err_txt}），已跳过自动提交，请手动处理"
                    )
                    return {
                        "ok": False,
                        "ready": False,
                        "needNotify": True,
                        "notifyReason": reason,
                        "msg": reason,
                    }
            elif qtype == 2:
                sblanks = [str(x or "").strip() for x in (q.get("suggestedBlanks") or [])]
                if sblanks and all(sblanks):
                    answers[qid] = sblanks
                elif req:
                    return {
                        "ok": False,
                        "ready": False,
                        "needNotify": True,
                        "notifyReason": "必答填空题无完整参考答案，已跳过自动提交，请手动填写",
                        "msg": "必答填空题无完整参考答案，已跳过自动提交",
                    }
            elif qtype == 1:
                sug = [str(x).strip() for x in (q.get("suggested") or []) if str(x).strip()]
                if sug:
                    answers[qid] = sug
                elif req:
                    return {
                        "ok": False,
                        "ready": False,
                        "needNotify": True,
                        "notifyReason": "必答多选题无参考答案，已跳过自动提交，请手动处理",
                        "msg": "必答多选题无参考答案，已跳过自动提交",
                    }
            else:
                sug = [str(x).strip() for x in (q.get("suggested") or []) if str(x).strip()]
                if sug:
                    answers[qid] = sug[0]
                elif req:
                    return {
                        "ok": False,
                        "ready": False,
                        "needNotify": True,
                        "notifyReason": "必答题无参考答案，已跳过自动提交，请手动处理",
                        "msg": "必答题无参考答案，已跳过自动提交",
                    }

        if not answers:
            if has_subjective:
                return {
                    "ok": False,
                    "ready": False,
                    "needNotify": True,
                    "notifyReason": "含简答题且无可自动提交内容，已跳过并提醒手动处理",
                    "msg": "含简答题且无可自动提交内容，已跳过自动提交",
                }
            return {
                "ok": False,
                "ready": False,
                "needNotify": True,
                "notifyReason": "随堂练习未检测到参考答案，已跳过自动提交，请手动处理",
                "msg": "未检测到参考答案，已跳过自动提交",
            }

        submit_at, reason = self.compute_auto_submit_at(
            start_ms, end_ms, found_at if found_at is not None else now_s, qs, jitter=jitter
        )
        with self._lock:
            self._auto_schedule[(uid, aid)] = submit_at
        return {
            "ok": True,
            "ready": True,
            "activeId": aid,
            "courseId": cid,
            "classId": clid,
            "answers": answers,
            "filled": len(answers),
            "usedAi": used_ai,
            "hasSubjective": has_subjective,
            "submitAt": submit_at,
            "reason": reason,
        }

    def auto_submit_quiz(self, api, item: dict) -> dict:
        """立即校验并自动提交（供测试或无等待场景复用）。"""
        prep = self.prepare_auto_quiz(api, item)
        if not prep.get("ready"):
            return {"ok": bool(prep.get("ok")), "submitted": False, "msg": prep.get("msg") or ""}
        uid = str(getattr(api, "uid", "") or "")
        res = self.quiz_submit(api, prep["courseId"], prep["classId"], prep["activeId"], prep["answers"])
        self.clear_auto_schedule(uid, prep["activeId"])
        return {
            "ok": bool(res.get("ok")),
            "submitted": bool(res.get("ok")),
            "filled": prep["filled"],
            "msg": res.get("msg") or "",
        }

    def _prune_quiz_cache(self):
        now = time.time()
        self._quiz_cache = {k: v for k, v in self._quiz_cache.items() if now - v["ts"] <= _QUIZ_CACHE_TTL}

