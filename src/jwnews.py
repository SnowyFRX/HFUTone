"""jwnews.py —— 合肥工业大学通知公告多源聚合（纯标准库，零第三方依赖）。

支持 4 个官方频道：
1. jwc    本校教务处 https://jwc.hfut.edu.cn/{category}
2. xcjwb  宣城教务处 https://xcjwb.hfut.edu.cn/{category}/list{page}.htm
3. xc     宣城校区总站 https://xc.hfut.edu.cn/1955/list{page}.htm
4. search 校园新闻搜索 https://news.hfut.edu.cn/zq_search.jsp?wbtreeid=1137

每条新闻返回 {title, date, link, vpnLink}，方便校外一键走 WebVPN 打开。
"""
from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

import webvpn

PC_UA = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
    'AppleWebKit/537.36 (KHTML, like Gecko) '
    'Chrome/126.0.0.0 Safari/537.36'
)

JWC_CATEGORIES = [
    ('tzgg/jxbzl', '教学布置'),
    ('tzgg/cxcyl', '创新创业'),
    ('tzgg/qt', '其他通知'),
    ('wdxz', '文档下载'),
]

XCJWB_CATEGORIES = [
    ('714', '通知公告'),
    ('1177', '教学安排'),
    ('1178', '考试信息'),
    ('1179', '学籍管理'),
    ('1183', '创新创业'),
    ('1184', '学科竞赛'),
    ('573', '新闻公告'),
    ('1180', '校历'),
]

DATE_RE = re.compile(r'(\d{4}[-/.]\d{1,2}[-/.]\d{1,2})')


class _LinkBlockParser(HTMLParser):
    """通用新闻列表提取器：抓取包含 <a> 链接的 li / tr 块，同时提取附近日期。"""

    def __init__(self):
        super().__init__()
        self.items: list[tuple[str, str, str]] = []  # (title, href, block_text)
        self._in_block = False
        self._block_tag = ''
        self._block_text: list[str] = []
        self._in_a = False
        self._a_href = ''
        self._a_title_attr = ''
        self._a_text: list[str] = []
        self._best_link: tuple[str, str] | None = None

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        am = dict(attrs)
        if not self._in_block and t in ('li', 'tr'):
            self._in_block = True
            self._block_tag = t
            self._block_text = []
            self._best_link = None
        elif self._in_block and t == 'a':
            href = (am.get('href') or '').strip()
            if href and not href.startswith(('javascript:', '#', 'mailto:')):
                self._in_a = True
                self._a_href = href
                self._a_title_attr = (am.get('title') or '').strip()
                self._a_text = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._in_a and t == 'a':
            txt = re.sub(r'\s+', ' ', ''.join(self._a_text)).strip()
            title = self._a_title_attr if len(self._a_title_attr) > len(txt) else txt
            if title and (self._best_link is None or len(title) > len(self._best_link[0])):
                self._best_link = (title, self._a_href)
            self._in_a = False
        elif self._in_block and t == self._block_tag:
            if self._best_link:
                blk = re.sub(r'\s+', ' ', ''.join(self._block_text)).strip()
                self.items.append((self._best_link[0], self._best_link[1], blk))
            self._in_block = False
            self._block_tag = ''

    def handle_data(self, data):
        if self._in_block:
            self._block_text.append(data)
        if self._in_a:
            self._a_text.append(data)


def _parse_jwc_cards(html_text: str, base_url: str, limit: int = 40) -> list[dict]:
    """专门解析本校教务处 jwc.hfut.edu.cn 的 <a class="l3-news--item"> 卡片列表。"""
    news: list[dict] = []
    seen: set[str] = set()
    # 匹配每个 <a ... class="l3-news--item" ...>...</a>
    for m in re.finditer(
        r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*class=["\'][^"\']*l3-news--item[^"\']*["\'][^>]*>(.*?)</a>',
        html_text or '',
        flags=re.S | re.I,
    ):
        href, inner = m.group(1).strip(), m.group(2)
        m_title = re.search(r'class=["\'][^"\']*l3-news--title[^"\']*["\'][^>]*>(.*?)</div>', inner, flags=re.S | re.I)
        if not m_title:
            continue
        title = re.sub(r'<[^>]+>', '', m_title.group(1))
        title = re.sub(r'\s+', ' ', title).strip()
        if not title:
            continue
        m_ym = re.search(r'class=["\'][^"\']*l3-news--month[^"\']*["\'][^>]*>(.*?)</div>', inner, flags=re.S | re.I)
        m_day = re.search(r'class=["\'][^"\']*l3-news--day[^"\']*["\'][^>]*>(.*?)</div>', inner, flags=re.S | re.I)
        ym = re.sub(r'\s+', '', m_ym.group(1)) if m_ym else ''
        day = re.sub(r'\s+', '', m_day.group(1)) if m_day else ''
        date_str = f'{ym}-{day}' if (ym and day) else (ym or '')
        full_url = urllib.parse.urljoin(base_url, href)
        if full_url in seen:
            continue
        seen.add(full_url)
        news.append({
            'title': title,
            'date': date_str,
            'link': full_url,
            'vpnLink': webvpn.to_webvpn(full_url),
        })
        if len(news) >= limit:
            break
    return news


def parse_news_html(html_text: str, base_url: str, limit: int = 40) -> dict:
    """从 HFUT 通知/教务处 HTML 页面提取新闻列表与总页数。"""
    news = _parse_jwc_cards(html_text, base_url, limit=limit)
    if not news:
        p = _LinkBlockParser()
        p.feed(html_text or '')
        seen: set[str] = set()
        for title, href, blk in p.items:
            if len(title) < 4 or title in ('首页', '上一页', '下一页', '尾页', '更多', '通知公告'):
                continue
            full_url = urllib.parse.urljoin(base_url, href)
            if full_url in seen:
                continue
            m_date = DATE_RE.search(blk)
            date_str = m_date.group(1).replace('/', '-').replace('.', '-') if m_date else ''
            if not date_str and len(title) < 10:
                continue
            seen.add(full_url)
            news.append({
                'title': title,
                'date': date_str,
                'link': full_url,
                'vpnLink': webvpn.to_webvpn(full_url),
            })
            if len(news) >= limit:
                break

    total_page = 1
    for pat in (
        r'all_pages["\']?\s*[:=]\s*["\']?(\d+)',
        r'共\s*(\d+)\s*页',
        r'/\s*(\d+)\s*页',
    ):
        m_pg = re.search(pat, html_text or '')
        if m_pg:
            total_page = max(1, int(m_pg.group(1)))
            break

    return {'news': news, 'totalPage': total_page}


def _http_fetch(method: str, url: str, data: bytes | None = None,
                headers: dict | None = None, timeout: int = 15) -> str:
    hdrs = {'User-Agent': PC_UA, **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    for enc in ('utf-8', 'gb18030'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'replace')


def fetch_news(source: str = 'jwc', category: str = '',
               page: int = 1, keyword: str = '',
               fetcher=_http_fetch) -> dict:
    """统一拉取多源通知公告或关键词搜索。"""
    src = (source or 'jwc').strip().lower()
    pg = max(1, int(page or 1))
    kw = (keyword or '').strip()

    try:
        if kw or src == 'search':
            base = 'https://news.hfut.edu.cn/'
            url = f'{base}zq_search.jsp?wbtreeid=1137'
            form = urllib.parse.urlencode({
                'sitenewskeycode': kw,
                'currentnum': str(pg),
            }).encode('utf-8')
            html = fetcher('POST', url, data=form,
                           headers={'Content-Type': 'application/x-www-form-urlencoded'})
            parsed = parse_news_html(html, base)
            return {'ok': True, 'source': 'search', 'page': pg, 'keyword': kw, **parsed}

        if src == 'xc':
            base = 'https://xc.hfut.edu.cn/'
            url = f'{base}1955/list{pg}.htm' if pg > 1 else f'{base}1955/list.htm'
            html = fetcher('GET', url)
            parsed = parse_news_html(html, url)
            return {'ok': True, 'source': 'xc', 'page': pg, **parsed}

        if src == 'xcjwb':
            cat = (category or '714').strip()
            if not cat.isdigit():
                cat = '714'
            base = 'https://xcjwb.hfut.edu.cn/'
            url = f'{base}{cat}/list{pg}.htm' if pg > 1 else f'{base}{cat}/list.htm'
            html = fetcher('GET', url)
            parsed = parse_news_html(html, url)
            return {'ok': True, 'source': 'xcjwb', 'category': cat, 'page': pg, **parsed}

        # 默认：本校教务处 jwc.hfut.edu.cn
        cat = (category or 'tzgg/jxbzl').strip().strip('/')
        if not re.match(r'^[a-zA-Z0-9/_-]+$', cat):
            cat = 'tzgg/jxbzl'
        base = 'https://jwc.hfut.edu.cn/'
        url = f'{base}{cat}.htm' if pg == 1 else f'{base}{cat}/{pg}.htm'
        html = fetcher('GET', url)
        parsed = parse_news_html(html, url)
        return {'ok': True, 'source': 'jwc', 'category': cat, 'page': pg, **parsed}
    except Exception as e:
        return {'ok': False, 'source': src, 'page': pg, 'news': [], 'totalPage': 1, 'error': str(e)}
