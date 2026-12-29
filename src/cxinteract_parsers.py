"""cxinteract_parsers.py —— 学习通课堂互动解析、HTML 清洗、图片安全拉取与错误码归一。

与 `src/cxinteract.py` 配套，承载无状态解析与错误分类函数及常量单真源；
`src/cxinteract.py` 原样重导出全部符号以保持既有调用点与测试完全兼容。
"""
from __future__ import annotations

import html
import ipaddress
import json
import re
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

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
_ENDED_TTL_SEC = 1800       # 30 分钟：仅短期压制陈旧扫描快照，避免误判/重新开放后永久压成已结束
_ACTIVITY_CACHE_TTL = 3600  # 1 小时
_QUIZ_IMG_TIMEOUT = 10.0
_QUIZ_IMG_MAX_BYTES = 4 * 1024 * 1024   # 单张题干图片上限 4MB
# 活动没有 endTime 时，按「开始时间 + 90 分钟」判过期（一节大课的上限）
_ACTIVITY_DEFAULT_WINDOW = 90 * 60

_SAFE_TAGS = {"p", "br", "b", "strong", "i", "em", "u", "sub", "sup", "span", "div", "img"}
_VOID_TAGS = {"br", "img"}
_SKIP_CONTENT_TAGS = {"script", "style", "iframe", "object", "svg"}

_ALLOWED_FETCH_DOMAINS = ("chaoxing.com",)
_ALLOWED_IMG_DOMAINS = ("chaoxing.com", "cldisk.com")

_SUBJ_PLACEHOLDER_RE = re.compile(
    r"^(?:答案略|略|无|无标准答案|见教材|参考教材|言之有理即可|酌情给分|开放题|开放性题目|自主作答)[。！!.\s]*$"
)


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
            attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
            for cand_key in ("src", "data-original"):
                raw_u = attr_map.get(cand_key, "")
                if raw_u.startswith("//"):
                    raw_u = "https:" + raw_u
                if raw_u and _is_allowed_url(raw_u, _ALLOWED_IMG_DOMAINS):
                    src = raw_u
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


def _norm_blank_text(raw: Any) -> str:
    """规范化填空/简答文本：把 HTML &nbsp; 解出的 \\xa0 转成普通空格并去首尾空白（保留数值 0）。"""
    if raw is None:
        return ""
    return str(raw).replace("\xa0", " ").strip()


def extract_plain_text(raw: Any) -> str:
    """提取纯文本（用于简答/填空参考答案，去除 <p>/<br> 等 HTML 标签并反转义，保留数值 0）。"""
    if raw is None or raw == "":
        return ""
    s = re.sub(r"<br\s*/?>", "\n", str(raw), flags=re.I)
    s = re.sub(r"</p\s*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return _norm_blank_text(html.unescape(s))


def _parse_json_list_maybe(raw: Any) -> list | None:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("["):
            try:
                obj = json.loads(s)
                if isinstance(obj, list):
                    return obj
            except ValueError:
                return None
    return None


class _ImgUrlExtractor(HTMLParser):
    """提取题干 HTML 中的图片地址（兼容 src 与 data-original，按白名单域名过滤防 SSRF）。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.urls: list[str] = []
        self.has_img = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        if tag.lower() != "img":
            return
        self.has_img = True
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        # 优先取 data-original（若 src 为空或 data: 占位图），否则优先 src
        src_raw = attr_map.get("src", "")
        orig_raw = attr_map.get("data-original", "")
        cands = (orig_raw, src_raw) if (not src_raw or src_raw.startswith("data:")) else (src_raw, orig_raw)
        for raw_u in cands:
            u = raw_u
            if u.startswith("//"):
                u = "https:" + u
            if u and _is_allowed_url(u, _ALLOWED_IMG_DOMAINS):
                if u not in self.urls:
                    self.urls.append(u)
                break


def _has_img_tag(raw_html: Any) -> bool:
    return bool(re.search(r"<img\b", str(raw_html or ""), flags=re.I))


def extract_img_urls(raw_html: Any) -> list[str]:
    if not raw_html:
        return []
    p = _ImgUrlExtractor()
    try:
        p.feed(str(raw_html))
        p.close()
    except Exception:                                    # noqa: BLE001
        return []
    return p.urls


def _detect_img_mime(data: bytes, content_type: str = "") -> str:
    """严格按图片魔数识别 MIME，拒绝 Content-Type 伪装成 image/* 的 HTML 错误页。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


_ORIG_URLOPEN = urllib.request.urlopen


class _SafeImgRedirectHandler(urllib.request.HTTPRedirectHandler):
    """题干图片 3xx 跳转守卫：仅允许白名单域名，且跳离 chaoxing.com 时剥离 Cookie。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urljoin(req.full_url, str(newurl or "").strip())
        if not _is_allowed_url(target, _ALLOWED_IMG_DOMAINS):
            raise urllib.error.URLError("图片跳转域名不在学习通白名单内")
        new_req = super().redirect_request(req, fp, code, msg, headers, target)
        if new_req is not None and not _is_allowed_url(target, _ALLOWED_FETCH_DOMAINS):
            new_req.remove_header("Cookie")
        return new_req


_SAFE_IMG_OPENER = urllib.request.build_opener(_SafeImgRedirectHandler())


def _fetch_quiz_image(
    api,
    url: str,
    timeout: float = _QUIZ_IMG_TIMEOUT,
    max_bytes: int = _QUIZ_IMG_MAX_BYTES,
) -> tuple[bytes | None, str, str]:
    """用当前学习通会话凭据下载题干公式/图片，带超时、跳转域名白名单与体积上限保护。"""
    u = str(url or "").strip()
    if u.startswith("//"):
        u = "https:" + u
    if not _is_allowed_url(u, _ALLOWED_IMG_DOMAINS):
        return None, "", "图片域名不在学习通白名单内"

    headers = {
        "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/116.0 Mobile Safari/537.36",
        "Referer": f"{MOBILELEARN}/",
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    }
    if _is_allowed_url(u, _ALLOWED_FETCH_DOMAINS):
        try:
            store = getattr(api, "store", None)
            ck = store.get_cookie() if (store is not None and hasattr(store, "get_cookie")) else ""
            if ck:
                headers["Cookie"] = str(ck)
        except Exception:                                    # noqa: BLE001
            pass

    req = urllib.request.Request(u, headers=headers, method="GET")
    opener = _SAFE_IMG_OPENER.open if urllib.request.urlopen is _ORIG_URLOPEN else urllib.request.urlopen
    try:
        with opener(req, timeout=timeout) as resp:
            final_url = resp.geturl() if hasattr(resp, "geturl") else u
            if final_url and not _is_allowed_url(str(final_url), _ALLOWED_IMG_DOMAINS):
                err = "图片跳转域名不在学习通白名单内"
                core.log(f"[学习通][随堂练习] 题干图片拉取被拦截 url={u} final={final_url}")
                return None, "", err
            status = int(getattr(resp, "status", 200) or 200)
            if status != 200:
                err = f"HTTP {status}"
                core.log(f"[学习通][随堂练习] 题干图片拉取失败 url={u} err={err}")
                return None, "", err
            ct = str(resp.headers.get("Content-Type") or "") if getattr(resp, "headers", None) else ""
            data = resp.read(max_bytes + 1)
            if not data:
                core.log(f"[学习通][随堂练习] 题干图片为空 url={u}")
                return None, "", "图片内容为空"
            if len(data) > max_bytes:
                core.log(f"[学习通][随堂练习] 题干图片超过体积上限({max_bytes}B) url={u}")
                return None, "", "图片体积超过上限"
            mime = _detect_img_mime(data, ct)
            if not mime:
                core.log(f"[学习通][随堂练习] 题干图片格式无效 ct={ct} url={u}")
                return None, "", "返回内容不是有效图片"
            return data, mime, ""
    except urllib.error.HTTPError as exc:
        err = f"HTTP {exc.code}"
        core.log(f"[学习通][随堂练习] 题干图片拉取失败 url={u} err={err}")
        return None, "", err
    except Exception as exc:                               # noqa: BLE001
        err = str(exc)[:100] or "网络异常"
        core.log(f"[学习通][随堂练习] 题干图片拉取失败 url={u} err={err}")
        return None, "", err


def _extract_blank_suggestion(raw: Any) -> str:
    """从填空题单个空的参考答案中提取有效候选值。

    兼容：
      - HTML 片段（<p>...</p>、<br>、&nbsp;）
      - JSON 数组同义答案（["0.42", "0.420"] 或 [{"content": "..."}]）
      - 过滤「答案略 / 无标准答案」等占位词
      - 保留含分号（; / ；）的工科/公式/代码答案，不再粗暴按分号截断
    """
    if raw is None:
        return ""
    arr = _parse_json_list_maybe(raw)
    if arr is not None:
        for item in arr:
            if isinstance(item, dict):
                raw_v = None
                for k in ("content", "answer", "text", "value"):
                    v = item.get(k)
                    if v is not None and str(v).strip() != "":
                        raw_v = v
                        break
                cand = _extract_blank_suggestion(raw_v)
            else:
                cand = _extract_blank_suggestion(item)
            if cand:
                return cand
        return ""
    plain = extract_plain_text(raw)
    if not plain:
        return ""
    # 提取后再次检查是不是被 HTML 包裹的 JSON 数组
    inner_arr = _parse_json_list_maybe(plain)
    if inner_arr is not None:
        return _extract_blank_suggestion(inner_arr)
    cand = _norm_blank_text(plain)
    if cand and not _SUBJ_PLACEHOLDER_RE.match(cand):
        return cand
    return ""


def _infer_blank_count(q: dict) -> int:
    """当老师隐藏 answer 数组时，从题目元字段、已有空位结构或题干占位符推断填空数量。"""
    for k in ("blankNum", "blankCount", "answerCount", "emptyCount", "blanksCount"):
        v = _safe_int(q.get(k), 0)
        if v > 0:
            return min(v, 20)
    for k in ("personAnswer", "studentAnswer"):
        obj = q.get(k)
        if isinstance(obj, dict) and isinstance(obj.get("blankAnswer"), list) and obj["blankAnswer"]:
            return min(len(obj["blankAnswer"]), 20)
    raw_html = str(q.get("content") or "")
    if raw_html:
        inp_cnt = len(re.findall(r"<input\b", raw_html, flags=re.I))
        if inp_cnt > 0:
            return min(inp_cnt, 20)
        plain = extract_plain_text(raw_html)
        markers = re.findall(r"_{2,}|（\s*）|\(\s*\)|【\s*】|\[\s*\]", plain)
        if markers:
            return min(len(markers), 20)
    return 1


def _parse_blank_defs(q: dict) -> tuple[list[dict], list[str], bool]:
    """解析填空题（qtype==2）的空位列表与参考答案，返回 (blanks, suggested_blanks, inferred)。"""
    ans_arr = _parse_json_list_maybe(q.get("answer")) or []
    blanks: list[dict] = []
    suggested_blanks: list[str] = []
    if ans_arr:
        for bidx, b in enumerate(ans_arr):
            if isinstance(b, dict):
                bname = str(b.get("name") or (bidx + 1))
                # 修复：此前用 `b.get("content") is not None`，当 content="" 而答案在 answer 字段时会漏读！
                raw_ans = ""
                for key in ("content", "answer", "text", "value"):
                    val = b.get(key)
                    if val is not None and str(val).strip() != "":
                        raw_ans = val
                        break
                sug = _extract_blank_suggestion(raw_ans)
                blanks.append({"name": bname, "suggested": sug})
                suggested_blanks.append(sug)
            elif isinstance(b, (str, int, float)):
                sug = _extract_blank_suggestion(str(b))
                blanks.append({"name": str(bidx + 1), "suggested": sug})
                suggested_blanks.append(sug)
    if blanks:
        return blanks, suggested_blanks, False
    n = _infer_blank_count(q)
    blanks = [{"name": str(i + 1), "suggested": ""} for i in range(n)]
    suggested_blanks = [""] * n
    return blanks, suggested_blanks, True


def _extract_student_answer(q: dict, qtype: int) -> Any:
    """提取学生已提交的答案，用于查看已作答随堂练习时回显内容。"""
    src = q.get("studentAnswer")
    if not _has_real_student_answer(src):
        src = q.get("personAnswer")
    if not _has_real_student_answer(src):
        return None
    if qtype == 2 and isinstance(src, list):
        out_l = []
        for item in src:
            if isinstance(item, dict):
                v = item.get("content")
                if v is None or str(v).strip() == "":
                    v = item.get("answer")
                out_l.append(_norm_blank_text(v))
            else:
                out_l.append(_norm_blank_text(item))
        if any(out_l):
            return out_l
        return None
    if isinstance(src, list):
        src = src[0] if src else None
    if isinstance(src, (int, float)) and not isinstance(src, bool):
        return [str(src)] if qtype == 2 else str(src)
    if isinstance(src, str):
        return _norm_blank_text(src)
    if not isinstance(src, dict):
        return None
    if qtype == 2:
        ba = src.get("blankAnswer")
        if isinstance(ba, list) and ba:
            out = []
            for item in ba:
                if isinstance(item, dict):
                    v = item.get("content")
                    if v is None or str(v).strip() == "":
                        v = item.get("answer")
                    out.append(_norm_blank_text(v))
                else:
                    out.append(_norm_blank_text(item))
            if any(out):
                return out
        raw_t = src.get("content")
        if raw_t is None or str(raw_t).strip() == "":
            raw_t = src.get("answer")
        txt = _norm_blank_text(raw_t)
        return [txt] if txt else None
    if qtype == 4:
        raw_s = src.get("content")
        if raw_s is None or str(raw_s).strip() == "":
            raw_s = src.get("answer")
        return _norm_blank_text(raw_s)
    opt = str(src.get("myoption") or src.get("answer") or "").strip()
    if not opt:
        return None
    if qtype == 1:
        return [ch for ch in opt if ch.strip() and ch not in (",", ";", " ")]
    return opt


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
    if stu_ans is None or stu_ans is False or stu_ans == "":
        return False
    if isinstance(stu_ans, (int, float)):
        return True
    if isinstance(stu_ans, str):
        return bool(stu_ans.strip())
    if isinstance(stu_ans, list):
        return any(_has_real_student_answer(x) for x in stu_ans)
    if isinstance(stu_ans, dict):
        for k in ("myoption", "content", "answer"):
            val = stu_ans.get(k)
            if val is not None and str(val).strip():
                return True
        for k in ("blankAnswer", "imgs", "recs"):
            v = stu_ans.get(k)
            if isinstance(v, list) and any(
                (isinstance(i, dict) and i.get("content") is not None and str(i.get("content")).strip())
                or (isinstance(i, (int, float)) and not isinstance(i, bool))
                or (isinstance(i, str) and i.strip())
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


ERR_ALREADY_SUBMITTED = "already_submitted"
ERR_MAYBE_SUBMITTED = "maybe_submitted"
ERR_ENDED = "ended"
ERR_NOT_STARTED = "not_started"
ERR_INVALID_PARAM = "invalid_param"
ERR_UNSUPPORTED = "unsupported"
ERR_NETWORK = "network"
ERR_UPSTREAM = "upstream_error"


def _infer_err_code(msg: Any) -> str:
    """把上游或本地错误文案归一成稳定机器码。

    上游 msg 文案会随学习通版本/语言环境变动，因此文案匹配只允许收在后端这一处；
    前端与其他调用方一律只读返回体里的 code，不再对 msg 做子串判断。

    注意：仅靠中文文案推测出的「重复/已提交」一律返回 ERR_MAYBE_SUBMITTED，
    绝不直接当作确定事实写进本地 _submitted；只有本地本来就确认交过，或经详情接口
    核实服务端已作答，才升级为 ERR_ALREADY_SUBMITTED。
    """
    m = str(msg or "")
    # 1) 不确定/否定语境（如「无法确认是否已提交」「未找到已提交记录」）绝不判为已提交
    if any(k in m for k in ("无法确认", "未找到", "是否", "可能", "核实")):
        if any(k in m for k in ("API_ACCESS_BLOCKED", "网络", "超时", "连接", "请求失败", "接口解析失败")):
            return ERR_NETWORK
        return ERR_UPSTREAM
    # 2) 明确网络/连接错误优先于「已关闭」「重复操作」（避免「连接已关闭」误判为 ended）
    if any(k in m for k in ("API_ACCESS_BLOCKED", "网络", "超时", "连接失败", "连接已关闭",
                            "连接断开", "请求失败", "接口解析失败")):
        return ERR_NETWORK
    # 3) 活动终态优先于「重复提交」（如「活动已结束，请勿重复提交」应判为 ended）
    if any(k in m for k in ("已结束", "已截止", "已关闭", "活动已过期", "练习已过期",
                            "投票已过期", "问卷已过期", "讨论已过期")):
        return ERR_ENDED
    # 4) 限流/防抖/处理中（如「操作过于频繁，请勿重复操作」「操作处理中，请勿重复提交」）
    if any(k in m for k in ("频繁", "过快", "繁忙", "处理中")):
        return ERR_UPSTREAM
    if "未开始" in m:
        return ERR_NOT_STARTED
    if any(k in m for k in ("参数不完整", "参数错误", "请选择", "请输入")):
        return ERR_INVALID_PARAM
    if "不支持" in m:
        return ERR_UNSUPPORTED
    # 5) 明确表示已作答/已提交的文案 → maybe_submitted（由调用方决定是否再查详情确认）
    if any(k in m for k in ("已提交", "已作答", "已答过", "已经答", "已投过", "已投票",
                            "已经投过", "已交卷", "重复提交", "重复作答", "重复投票",
                            "提交过了", "已经提交", "已参加过", "已参与", "已回复",
                            "重复回复", "已填写")):
        return ERR_MAYBE_SUBMITTED
    # 6) 裸「重复操作」排除「提交失败/稍后再试」后才作为 maybe_submitted
    if "重复操作" in m and not any(k in m for k in ("提交失败", "稍后再试", "稍后重试")):
        return ERR_MAYBE_SUBMITTED
    return ERR_UPSTREAM


def _fail(msg: Any, code: str = "", **extra: Any) -> dict:
    """构造互动操作失败返回：msg 给人看、code 给程序分支判断；保留 alreadySubmitted 兼容字段。"""
    text = str(msg or "操作失败")
    resolved = code or _infer_err_code(text)
    out: dict[str, Any] = dict(extra)
    out["ok"] = False
    out["msg"] = text
    out["code"] = resolved
    if resolved == ERR_ALREADY_SUBMITTED:
        out["alreadySubmitted"] = True
    else:
        out.pop("alreadySubmitted", None)
    return out
