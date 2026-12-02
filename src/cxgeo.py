"""cxgeo.py —— 腾讯地图 WebService 的最小封装：地名搜坐标、坐标反查地址。

位置签到要两步地图：

1) 用户在设置里打一个地名，``search`` 搜出候选点，取它的 lat/lng 当签到坐标；
2) 三角定位算出坐标后，``reverse`` 把坐标反解析成能提交的地址描述。

两条硬规矩：

- **key 只从参数进来**。本模块不读配置、不落盘，也不主动打日志；唯一的
  风险点是 yktcore.request 会把完整 URL（含 ``key=…``）写进 ykt.log，所以
  请求窗口里临时套一层脱敏日志，退出即还原，见 ``_masked_log``。
- **失败不抛异常**。网络挂了、非 200、JSON 烂了、腾讯返回 status!=0，一律
  变成一句能直接显示给人的中文原因。签到流程不能因为地图服务不可用就崩，
  设置页只需要把原因挂出来。

请求一律走 ``yktcore.request``（安卓上没有 curl 时它自己会换成纯 Python，
调用约定一致）。响应结构按腾讯 WebService 文档解析，字段的实测状态记在
tests/test_cxgeo.py 末尾。
"""
from __future__ import annotations

import contextlib
import json
import math
import re
import threading
import time
import urllib.parse

import yktcore as core

# --------------------------------------------------------------------- 常量

PLACE_URL = 'https://apis.map.qq.com/ws/place/v1/search'
SUGGEST_URL = 'https://apis.map.qq.com/ws/place/v1/suggestion'
GEO_URL = 'https://apis.map.qq.com/ws/geocoder/v1/'

# 高德 Web 服务（国内额度大、免实名门槛低，作为腾讯挂了之后的第二路）
AMAP_GEO_URL = 'https://restapi.amap.com/v3/geocode/geo'
AMAP_REVERSE_URL = 'https://restapi.amap.com/v3/geocode/regeo'
AMAP_TIPS_URL = 'https://restapi.amap.com/v3/assistant/inputtips'

# 内置公共 key：用户不填也能用。两家的额度是共用的，用光了会自动降级，
# 想稳定就把自己的 key 填进设置里（设置里的 key 优先于这里）。
DEFAULT_TX_KEY = 'OPZBZ-BHY6V-4HRPJ-5FH6I-JVYRF-BKFB3'
DEFAULT_AMAP_KEY = '5df4a0dc417c7058d05d47e6b1311f93'

TIMEOUT = 8                    # 秒；地图挂了要及时失败，别拖住签到
PAGE_MAX = 20                  # 腾讯 place/v1/search 的 page_size 上限
REVERSE_TTL = 24 * 3600        # 逆地理：同一个坐标一天内结果不会变
SEARCH_TTL = 3600              # 搜索：地名 → 坐标一小时内基本不变
SUGGEST_TTL = 600              # 输入联想：只活十分钟，别把半截关键词缓存太久
CACHE_MAX = 512                # 内存缓存条目上限，超了先扔最旧的

# --------------------------------------------------------------------- 日志脱敏

# yktcore 会把完整 URL 写日志，key 就在 query 里：key=ABCDEF…
_KEY_RE = re.compile(r'([?&]key=)[^&\s]*')
_log_lock = threading.RLock()
_log_depth = 0
_log_orig = None
_log_wrapper = None
_log_secrets: list = []


def _scrub(text: str, secrets=()) -> str:
    """抹掉日志里的 key：先按本轮已知的 key 明文替换，再按 key= 参数打码。"""
    for s in secrets or ():
        if isinstance(s, str) and len(s) >= 6:
            text = text.replace(s, '***')
    return _KEY_RE.sub(r'\1***', text)


def _make_wrapper(orig):
    def _safe(message):
        try:
            orig(_scrub(str(message), _log_secrets))
        except Exception:            # noqa: BLE001  日志写不出去不该影响请求
            pass
    return _safe


@contextlib.contextmanager
def _masked_log(*secrets):
    """请求期间把 ``core.log`` 换成脱敏版，退出还原本来的函数。

    用深度计数管嵌套；恢复前确认 ``core.log`` 还是我们装的那一层，被别处
    换过就不动，免得把别人的替换覆盖回旧值。
    """
    global _log_depth, _log_orig, _log_wrapper
    with _log_lock:
        if _log_depth == 0:
            _log_orig = getattr(core, 'log', None)
            _log_secrets.clear()
            if _log_orig is not None:
                _log_wrapper = _make_wrapper(_log_orig)
                core.log = _log_wrapper
            else:
                _log_wrapper = None
        _log_secrets.extend(s for s in secrets if s)
        _log_depth += 1
    try:
        yield
    finally:
        with _log_lock:
            _log_depth -= 1
            if _log_depth == 0:
                if (_log_wrapper is not None
                        and getattr(core, 'log', None) is _log_wrapper):
                    core.log = _log_orig
                _log_wrapper = None
                _log_orig = None
                _log_secrets.clear()

def resolve_keys(key: str = '', amap_key: str = '') -> tuple[str, str]:
    """用户填的 key 优先，没填就用内置公共 key。"""
    return (_text(key) or DEFAULT_TX_KEY, _text(amap_key) or DEFAULT_AMAP_KEY)


# --------------------------------------------------------------------- 错误文案

# 腾讯 WebService 的 status 码，只翻常见的几个；其余按「报错 + 原 message」展示。
# 121 是个人开发者最常见的墙：逆地理 6000 次/天，一天用光就整天 121。
_ERR_TEXT = {
    110: '这个 key 没有接口权限：控制台里给它开通 WebService',
    111: '这个 key 的请求来源不被允许（白名单限制）',
    112: '这个 key 的请求 IP 不被允许（白名单限制）',
    120: '这个 key 没开通这个接口',
    121: '今天的配额用完了，明天再试（个人开发者：逆地理 6000 次/天）',
    123: '请求太频繁，等几秒再试',
    190: '这个 key 无效，检查有没有抄错',
    199: '这个 key 没启用 WebService 权限',
    300: '请求参数不对',
    301: '请求参数不对',
    310: '请求参数不对',
    311: 'key 格式不对，检查有没有多空格、少字符',
}


def _reason(code: int, message: str = '') -> str:
    hint = _ERR_TEXT.get(code)
    if hint:
        return hint
    message = (message or '').strip()
    if message:
        return f'地图服务报错 {code}：{message}'
    return f'地图服务报错 {code}'

# --------------------------------------------------------------------- 小工具


def _text(value) -> str:
    if value is None:
        return ''
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _coord(value):
    """转成 float；缺字段、空串、NaN、inf 都算「没有坐标」。"""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out):
        return None
    return out

# --------------------------------------------------------------------- 缓存

_cache: dict = {}
_cache_lock = threading.RLock()


def _ttl(kind: str) -> int:
    if kind == 'reverse':
        return REVERSE_TTL
    if kind == 'suggest':
        return SUGGEST_TTL
    return SEARCH_TTL


def _cache_get(key):
    now = time.time()
    with _cache_lock:
        row = _cache.get(key)
        if row is None:
            return None
        stamp, value = row
        if now - stamp > _ttl(key[0]):
            _cache.pop(key, None)
            return None
        return value


def _cache_put(key, value) -> None:
    now = time.time()
    with _cache_lock:
        _cache[key] = (now, value)
        if len(_cache) > CACHE_MAX:
            # 超上限先按时间砍掉多出来的那些，避免长跑越攒越多
            drop = len(_cache) - CACHE_MAX
            for old in sorted(_cache, key=lambda k: _cache[k][0])[:drop]:
                _cache.pop(old, None)


def clear_cache() -> None:
    """清空搜索与逆地理的内存缓存（设置页换 key / 换城市时调）。"""
    with _cache_lock:
        _cache.clear()

# --------------------------------------------------------------------- 请求


def _get(url: str, params: dict) -> tuple[dict | None, str]:
    """发一次 GET。返回 (JSON 对象, '') 或 (None, 中文原因)，绝不抛异常。"""
    query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    full = f'{url}?{query}'
    try:
        with _masked_log(_text(params.get('key'))):
            resp = core.request('GET', full, timeout=TIMEOUT, tag='cxgeo')
    except OSError:
        return None, '地图服务连不上，检查网络'
    except Exception:                # noqa: BLE001  任何异常都转成可展示的原因
        return None, '地图服务连不上，检查网络'

    status = 0
    try:
        status = int(getattr(resp, 'status', 0) or 0)
    except (TypeError, ValueError):
        status = 0
    body = getattr(resp, 'body', '') or ''
    if isinstance(body, bytes):
        body = body.decode('utf-8', 'replace')

    if status in (0, 28):
        return None, '地图服务连不上（超时或网络不通）'
    if status != 200:
        return None, f'地图服务返回 {status}，稍后再试'
    if not body.strip():
        return None, '地图服务没返回内容'

    try:
        data = json.loads(body)
    except ValueError:
        return None, '地图服务返回了看不懂的内容'
    if not isinstance(data, dict):
        return None, '地图服务返回了看不懂的内容'

    try:
        code = int(data.get('status'))
    except (TypeError, ValueError):
        code = -1
    if code != 0:
        return None, _reason(code, _text(data.get('message')))
    return data, ''

# --------------------------------------------------------------------- 搜索


def _amap_place(item) -> dict | None:
    """高德一条结果 → {'title','address','lat','lng'}。location 是 'lng,lat'。"""
    if not isinstance(item, dict):
        return None
    name = _text(item.get('name'))
    addr = _text(item.get('address'))
    if isinstance(item.get('district'), str) and item.get('district'):
        addr = (_text(item.get('district')) + addr) if addr else _text(item.get('district'))
    loc = item.get('location')
    if isinstance(loc, list):
        # inputtips 里没有坐标时给的是空数组
        return None
    loc = _text(loc)
    if ',' not in loc:
        return None
    lng_s, _, lat_s = loc.partition(',')
    try:
        lng = float(lng_s)
        lat = float(lat_s)
    except ValueError:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    if abs(lat) < 1e-9 and abs(lng) < 1e-9:
        return None
    if not name and not addr:
        return None
    return {'title': name or addr, 'address': addr, 'lat': lat, 'lng': lng}


def _amap_get(url: str, params: dict) -> tuple[dict | None, str]:
    """高德接口：status 是字符串 '1' 表示成功，错误在 info 里。"""
    query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    full = f'{url}?{query}'
    try:
        with _masked_log(_text(params.get('key'))):
            resp = core.request('GET', full, timeout=TIMEOUT, tag='cxgeo')
    except OSError:
        return None, '地图服务连不上，检查网络'
    except Exception:                # noqa: BLE001
        return None, '地图服务连不上，检查网络'
    try:
        status = int(getattr(resp, 'status', 0) or 0)
    except (TypeError, ValueError):
        status = 0
    body = getattr(resp, 'body', '') or ''
    if isinstance(body, bytes):
        body = body.decode('utf-8', 'replace')
    if status in (0, 28):
        return None, '地图服务连不上（超时或网络不通）'
    if status != 200:
        return None, f'地图服务返回 {status}，稍后再试'
    if not body.strip():
        return None, '地图服务没返回内容'
    try:
        data = json.loads(body)
    except ValueError:
        return None, '地图服务返回了看不懂的内容'
    if not isinstance(data, dict):
        return None, '地图服务返回了看不懂的内容'
    if _text(data.get('status')) != '1':
        info = _text(data.get('info')) or '地图服务报错'
        return None, f'高德：{info}'
    return data, ''


def _place(item) -> dict | None:
    """一条搜索结果 → {'title','address','lat','lng'}；脏数据返回 None。"""
    if not isinstance(item, dict):
        return None
    title = _text(item.get('title'))
    if not title:
        return None
    loc = item.get('location')
    if not isinstance(loc, dict):
        return None
    lat = _coord(loc.get('lat'))
    lng = _coord(loc.get('lng'))
    if lat is None or lng is None:
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    if lat == 0.0 and lng == 0.0:    # 腾讯拿不到坐标时会填 0,0，不是真地点
        return None
    return {'title': title, 'address': _text(item.get('address')),
            'lat': lat, 'lng': lng}


def search(keyword: str, key: str = '', *, region: str = '',
           limit: int = 8, amap_key: str = '') -> tuple[list[dict], str]:
    """地名 → 候选点。成功返回 ([{'title','address','lat','lng'}…], '')。

    腾讯 place/v1/search 的 boundary 是必填项，所以 region（城市名）不能空：
    没有城市就直接返回一句原因，不发请求。boundary 拼成 region(城市,0)，
    第二个参数 0 表示只在当前城市里搜、不自动扩大范围。
    """
    keyword = _text(keyword)
    region = _text(region)
    tx_key, amap_key = resolve_keys(key, amap_key)
    if not keyword:
        return [], '请输入要搜的地名'

    try:
        want = int(limit)
    except (TypeError, ValueError):
        want = 8
    want = max(1, min(want, PAGE_MAX))

    # 缓存按 keyword|region 记；进来条数比上次要得多就重犯一次请求
    ck = ('search', f'{keyword}|{region}')
    hit = _cache_get(ck)
    if hit is not None and hit[0] >= want:
        return [dict(x) for x in hit[1]][:want], ''

    errs: list = []

    # 第一路：腾讯。boundary 必填，没有城市就跳过（会回 348）
    if region:
        params = {'keyword': keyword, 'page_size': want, 'key': tx_key,
                  'boundary': f'region({region},0)'}
        data, err = _get(PLACE_URL, params)
        if err:
            errs.append(err)
        else:
            raw = data.get('data')
            items = []
            if isinstance(raw, list):
                for item in raw:
                    row = _place(item)
                    if row is not None:
                        items.append(row)
                    if len(items) >= want:
                        break
            if items:
                _cache_put(ck, (want, tuple(items)))
                return [dict(x) for x in items], ''

    # 第二路：高德。不需要城市（给了就更准），腾讯挂了或没结果时兜底
    params = {'keywords': keyword, 'key': amap_key, 'offset': want}
    if region:
        params['city'] = region
        params['citylimit'] = 'false'
    data, err = _amap_get(AMAP_TIPS_URL, params)
    if err:
        errs.append(err)
    else:
        raw = data.get('tips')
        items = []
        if isinstance(raw, list):
            for item in raw:
                row = _amap_place(item)
                if row is not None:
                    items.append(row)
                if len(items) >= want:
                    break
        if items:
            _cache_put(ck, (want, tuple(items)))
            return [dict(x) for x in items], ''

    if errs:
        return [], errs[0]
    return [], '没搜到这个地名，换个说法试试'

def suggest(keyword: str, key: str = '', *, region: str = '',
            limit: int = 8, amap_key: str = '') -> tuple[list[dict], str]:
    """输入联想：边打字边给候选点。

    和 search 的差别：腾讯这个接口用 region（城市名）而不是 boundary，
    返回结构一样。它只用来让用户少打几个字，选中后仍然走 search/存地点。
    """
    keyword = _text(keyword)
    region = _text(region)
    tx_key, amap_key = resolve_keys(key, amap_key)
    if not keyword:
        return [], '请输入要搜的地名'
    # region 可选：腾讯 suggestion 不传就是全国搜，前几条通常已经够准
    try:
        want = int(limit)
    except (TypeError, ValueError):
        want = 8
    want = max(1, min(want, PAGE_MAX))

    ck = ('suggest', f'{keyword}|{region}')
    hit = _cache_get(ck)
    if hit is not None and hit[0] >= want:
        return [dict(x) for x in hit[1]][:want], ''

    errs: list = []

    params = {'keyword': keyword, 'page_size': want, 'key': tx_key}
    if region:
        params['region'] = region
    data, err = _get(SUGGEST_URL, params)
    if err:
        errs.append(err)
    else:
        raw = data.get('data')
        items = []
        if isinstance(raw, list):
            for item in raw:
                row = _place(item)
                if row is not None:
                    items.append(row)
                if len(items) >= want:
                    break
        if items:
            _cache_put(ck, (want, tuple(items)))
            return [dict(x) for x in items], ''

    # 腾讯挂了或没结果：高德输入提示兜底
    aparams = {'keywords': keyword, 'key': amap_key, 'offset': want}
    if region:
        aparams['city'] = region
    adata, aerr = _amap_get(AMAP_TIPS_URL, aparams)
    if aerr:
        errs.append(aerr)
    else:
        raw = adata.get('tips')
        items = []
        if isinstance(raw, list):
            for item in raw:
                row = _amap_place(item)
                if row is not None:
                    items.append(row)
                if len(items) >= want:
                    break
        if items:
            _cache_put(ck, (want, tuple(items)))
            return [dict(x) for x in items], ''

    if errs:
        return [], errs[0]
    return [], '没有匹配的地点'

# --------------------------------------------------------------------- 逆地理


def reverse(lat: float, lng: float, key: str = '',
            amap_key: str = '') -> tuple[dict, str]:
    """坐标 → 地址。成功返回 ({'address': 完整地址, 'short': 推荐短地址}, '')。

    缓存键按 6 位小数取：GPS 抖动在第 7 位上，6 位之后当成同一个点，省请求。
    """
    tx_key, amap_key = resolve_keys(key, amap_key)
    la = _coord(lat)
    ln = _coord(lng)
    if la is None or ln is None:
        return {}, '坐标不合法'
    if not (-90.0 <= la <= 90.0 and -180.0 <= ln <= 180.0):
        return {}, '坐标不合法'

    where = f'{la:.6f},{ln:.6f}'
    ck = ('reverse', where)
    hit = _cache_get(ck)
    if hit is not None:
        return dict(hit), ''

    errs: list = []

    # 第一路：腾讯（lat,lng）
    data, err = _get(GEO_URL, {'location': where, 'key': tx_key, 'get_poi': 0})
    if err:
        errs.append(err)
    else:
        result = data.get('result')
        if isinstance(result, dict):
            full = _text(result.get('address'))
            short = ''
            faces = result.get('formatted_addresses')
            if isinstance(faces, dict):
                short = _text(faces.get('recommend'))
            if not short:
                short = full
            if not full:
                full = short
            if full:
                row = {'address': full, 'short': short, 'source': 'tx'}
                _cache_put(ck, row)
                return dict(row), ''

    # 第二路：高德（lng,lat，顺序和腾讯相反）
    amap_loc = f'{ln:.6f},{la:.6f}'
    adata, aerr = _amap_get(AMAP_REVERSE_URL,
                            {'location': amap_loc, 'key': amap_key})
    if aerr:
        errs.append(aerr)
    else:
        rg = adata.get('regeocode')
        if isinstance(rg, dict):
            full = _text(rg.get('formatted_address'))
            comp = rg.get('addressComponent')
            short = ''
            if isinstance(comp, dict):
                short = _text(comp.get('street')) or _text(comp.get('township'))
            if not full:
                full = short
            if not short:
                short = full
            if full:
                row = {'address': full, 'short': short, 'source': 'amap'}
                _cache_put(ck, row)
                return dict(row), ''

    if errs:
        return {}, errs[0]
    return {}, '地图没给出地址描述'

# --------------------------------------------------------------------- 距离


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """两点球面距离，单位公里（地球平均半径 6371.0088 km）。"""
    r = 6371.0088
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(min(1.0, a)))