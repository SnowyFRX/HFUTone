"""cxgeo 的自检：搜索、逆地理、错误翻译、缓存、距离。

不联网：yktcore.request 整个换成假响应（和 test_updater 一个套路），腾讯
返回结构按文档字段手搓。我们这一侧要保证的是解析、清洗、缓存、错误翻译；
真接口还有哪些字段没确认过，记在文件末尾。

跑法：
    python tests/test_cxgeo.py
"""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
import cxgeo
import yktcore

SECRET = 'ABCDEF-1234-SECRET-KEY'

fails = []


def check(cond, msg):
    if cond:
        print('  [通过]', msg)
    else:
        fails.append(msg)
        print('  [FAIL]', msg)


class Resp:
    """只带 cxgeo 会用到的两个字段，跟 yktcore.Resp 的最小面一致。"""

    def __init__(self, status=200, body=''):
        self.status = status
        self.body = body


calls = []
reply = Resp(200, '{}')
log_lines = []


def collect(msg):
    log_lines.append(msg)


def fake(method, url, **kw):
    """假 request：记录调用、回放 reply；顺便像 yktcore 那样写一行日志。"""
    calls.append({'method': method, 'url': url, 'kw': kw})
    yktcore.log(f'[HTTP] {method} {url}  tag={kw.get("tag", "")}')
    if isinstance(reply, Exception):
        raise reply
    return reply


yktcore.request = fake
yktcore.log = collect                  # 别把日志写进 .config/logs


def serve(obj=None, status=200, text=None, exc=None):
    global reply
    if exc is not None:
        reply = exc
    elif text is not None:
        reply = Resp(status, text)
    else:
        reply = Resp(status, json.dumps(obj, ensure_ascii=False))


def params_of(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)


SEARCH_OK = {
    'status': 0, 'message': 'ok',
    'data': [
        {'id': '1', 'title': '合肥工业大学(翡翠湖校区)',
         'address': '安徽省合肥市蜀山区丹霞路485号',
         'location': {'lat': 31.7668, 'lng': 117.2246},
         'category': '教育', '_distance': 12},
        {'id': '2', 'title': '合肥工业大学',
         'address': '安徽省合肥市包河区屯溪路193号',
         'location': {'lat': 31.8451, 'lng': 117.2891}, 'category': '教育'},
        # 下面四条都是脏数据，必须被洗掉：空标题 / 越界坐标 / 缺坐标 / 不是数字
        {'id': '3', 'title': '   ', 'address': '没有标题',
         'location': {'lat': 31.8, 'lng': 117.2}},
        {'id': '4', 'title': '坐标越界', 'address': '',
         'location': {'lat': 999, 'lng': 117.2}},
        {'id': '5', 'title': '缺坐标', 'address': ''},
        {'id': '6', 'title': '坐标是字符串', 'address': '字符串坐标',
         'location': {'lat': '31.86', 'lng': '117.28'}},
    ],
}

GEO_OK = {
    'status': 0, 'message': 'ok',
    'result': {
        'address': '安徽省合肥市蜀山区丹霞路485号',
        'formatted_addresses': {'recommend': '合肥工业大学(翡翠湖校区)',
                                'rough': '蜀山区'},
        'address_component': {'province': '安徽省', 'city': '合肥市',
                              'district': '蜀山区'},
        'ad_info': {'adcode': '340104', 'city': '合肥市'},
    },
}

print('--- 0. 起手：确认走的是 yktcore.request ---')
cxgeo.clear_cache()
calls.clear()
serve({'status': 0, 'message': 'ok', 'data': []})
out, err = cxgeo.search('合肥', SECRET, region='合肥')   # 腾讯 boundary 必填
check(len(calls) == 1 and calls[0]['method'] == 'GET', '搜索走 GET，一次请求')
check(calls[0]['kw'].get('timeout') == 8, 'timeout=8')
check(calls[0]['kw'].get('tag') == 'cxgeo', '日志 tag=cxgeo')
check(out == [] and '地名' in err, '空结果给可展示的原因')

print('--- 1. 搜索成功：字段、类型、脏数据清洗 ---')
cxgeo.clear_cache()
calls.clear()
serve(SEARCH_OK)
items, err = cxgeo.search('合肥工业大学', SECRET, region='合肥', limit=8)
check(err == '', '没有错误')
check(len(items) == 3, f'脏数据洗掉，剩 3 条（实际 {len(items)}）')
check(items[0]['title'] == '合肥工业大学(翡翠湖校区)', 'title 原样保留')
check(items[0]['address'] == '安徽省合肥市蜀山区丹霞路485号', 'address 原样保留')
check(isinstance(items[0]['lat'], float)
      and abs(items[0]['lat'] - 31.7668) < 1e-9, 'lat 是数字')
check(isinstance(items[0]['lng'], float)
      and abs(items[0]['lng'] - 117.2246) < 1e-9, 'lng 是数字')
check(items[2]['title'] == '坐标是字符串', '字符串坐标转成数字，没被误杀')
check(all(x['title'] for x in items), '没有空标题')
check(all(-90 <= x['lat'] <= 90 and -180 <= x['lng'] <= 180 for x in items),
      '返回的坐标都在合法范围')
check(all(x['title'] not in ('坐标越界', '缺坐标') for x in items),
      '越界 / 缺坐标的条目被丢掉')
check(all(set(x) == {'title', 'address', 'lat', 'lng'} for x in items),
      '只回四个字段，不带腾讯的 id/category 等')

items2, err2 = cxgeo.search('合肥工业大学', SECRET, region='合肥', limit=2)
check(err2 == '' and len(items2) == 2, 'limit 限制条数（要 2 条给 2 条）')
check(items2[0] == items[0], '截断的是前两条')

print('--- 2. 请求参数：中文编码、page_size、boundary ---')
cxgeo.clear_cache()
calls.clear()
serve({'status': 0, 'message': 'ok', 'data': [SEARCH_OK['data'][0]]})
cxgeo.search('合肥工业大学', SECRET, region='合肥', limit=4)
url = calls[-1]['url']
q = params_of(url)
check('%E5%90%88%E8%82%A5' in url, '中文按 UTF-8 百分号编码')
check(q.get('keyword') == ['合肥工业大学'], '解析回来还是原文')
check(q.get('page_size') == ['4'], 'page_size 跟 limit 走')
check(q.get('boundary') == ['region(合肥,0)'], 'region 拼成 boundary=region(城市,0)')
check(q.get('key') == [SECRET], 'key 带在 query 上')
check('location' not in q, '搜索不带 location')

print('--- 3. 搜索 status!=0：空结果 + 中文原因 ---')
cxgeo.clear_cache()
serve({'status': 121, 'message': '配额超限'})
items, err = cxgeo.search('合肥', SECRET, region='合肥')
check(items == [], '失败时返回空列表')
check('配额' in err, f'配额错误文案可展示（{err}）')
serve({'status': 311, 'message': 'key格式错误'})
cxgeo.clear_cache()
items, err = cxgeo.search('合肥', SECRET, region='合肥')
check(items == [] and '格式' in err, f'311 key 格式错误有专门文案（{err}）')
serve({'status': 999, 'message': '未知错误'})
cxgeo.clear_cache()
items, err = cxgeo.search('合肥', SECRET, region='合肥')
check(items == [] and '999' in err and '未知错误' in err,
      f'没见过的 status 也带上原 message（{err}）')

print('--- 4. 逆地理：address / short 的取值优先级 ---')
cxgeo.clear_cache()
calls.clear()
serve(GEO_OK)
row, err = cxgeo.reverse(31.7668, 117.2246, SECRET)
check(err == '' and row, '成功')
check(row['address'] == '安徽省合肥市蜀山区丹霞路485号', 'address 用完整地址')
check(row['short'] == '合肥工业大学(翡翠湖校区)', 'short 优先 recommend')
q = params_of(calls[-1]['url'])
check(q.get('location') == ['31.766800,117.224600'], 'location 是 lat,lng 且 6 位小数')
check(q.get('get_poi') == ['0'], 'get_poi=0')

cxgeo.clear_cache()
serve({'status': 0, 'result': {
    'address': '安徽省合肥市包河区屯溪路193号',
    'formatted_addresses': {}}})
row, err = cxgeo.reverse(31.8451, 117.2891, SECRET)
check(err == '' and row['short'] == row['address'] == '安徽省合肥市包河区屯溪路193号',
      '没有 recommend 时 short 用 address')

cxgeo.clear_cache()
serve({'status': 0, 'result': {
    'formatted_addresses': {'recommend': '科学岛'}}})
row, err = cxgeo.reverse(31.9001, 117.1601, SECRET)
check(err == '' and row['address'] == '科学岛' and row['short'] == '科学岛',
      '只有 recommend 时 address 也补上，不留空')

cxgeo.clear_cache()
serve({'status': 0, 'result': {'address': '', 'formatted_addresses': {'recommend': ''}}})
row, err = cxgeo.reverse(31.9002, 117.1602, SECRET)
check(row == {} and '地址' in err, f'两边都没地址时给原因（{err}）')

print('--- 5. 逆地理 121：配额用完 ---')
cxgeo.clear_cache()
serve({'status': 121, 'message': '今日使用量已达到上限'})
row, err = cxgeo.reverse(31.1, 117.1, SECRET)
check(row == {}, '失败时返回空 dict')
check('配额' in err and '6000' in err, f'指出配额与每日上限（{err}）')
check('明天' in err, '给下一步提示，不是光报错')

print('--- 6. 网络异常 / 非 200 / 坏 JSON：一律不抛 ---')
cxgeo.clear_cache()
serve(exc=OSError('no route to host'))
try:
    row, err = cxgeo.reverse(30.1, 116.1, SECRET)
    threw = ''
except Exception as exc:               # noqa: BLE001
    row, err = {}, ''
    threw = type(exc).__name__
check(threw == '', f'OSError 没冒出来（{threw or "未抛"}）')
check(row == {} and '连不上' in err, f'给了连不上的原因（{err}）')

cxgeo.clear_cache()
serve(exc=OSError('temporary failure in name resolution'))
items, err = cxgeo.search('合肥', SECRET, region='合肥')
check(items == [] and '连不上' in err, f'搜索侧同样不抛（{err}）')

cxgeo.clear_cache()
serve(text='oops', status=500)
row, err = cxgeo.reverse(30.2, 116.2, SECRET)
check(row == {} and '500' in err, f'非 200 给出状态码（{err}）')

cxgeo.clear_cache()
serve(text='', status=0)
row, err = cxgeo.reverse(30.3, 116.3, SECRET)
check(row == {} and '连不上' in err, f'status=0 当网络不通（{err}）')

cxgeo.clear_cache()
serve(text='<html>404</html>')
row, err = cxgeo.reverse(30.4, 116.4, SECRET)
check(row == {} and '看不懂' in err, f'坏 JSON 有专门文案（{err}）')

cxgeo.clear_cache()
serve({'status': 0, 'result': 'not a dict'})
row, err = cxgeo.reverse(30.5, 116.5, SECRET)
check(row == {} and '结构' in err, f'结构不对也有文案（{err}）')

print('--- 7. 缓存：命中不再发请求；第 7 位小数算同一个点 ---')
cxgeo.clear_cache()
calls.clear()
serve(GEO_OK)
first, _ = cxgeo.reverse(31.7668, 117.2246, SECRET)
n1 = len(calls)
check(n1 == 1, '第一次发请求')
second, _ = cxgeo.reverse(31.7668, 117.2246, SECRET)
check(len(calls) == n1, '同坐标第二次没发请求')
check(second == first, '命中缓存拿到同样的内容')
third, _ = cxgeo.reverse(31.7668004, 117.2246004, SECRET)
check(len(calls) == n1, '第 7 位小数不同的坐标共用一条缓存')
check(third == first, '缓存命中时返回值一致')
fourth, _ = cxgeo.reverse(39.904, 116.407, SECRET)
check(len(calls) == n1 + 1, '换个点重新发请求')
check(fourth, '新点有结果')

cxgeo.clear_cache()
calls.clear()
serve({'status': 0, 'message': 'ok', 'data': [SEARCH_OK['data'][0]]})
cxgeo.search('合肥', SECRET, region='合肥')
cxgeo.search('合肥', SECRET, region='合肥')
check(len(calls) == 1, '同 keyword|region 只请求一次')
cxgeo.search('合肥', SECRET, region='芜湖')
check(len(calls) == 2, 'region 不同算另一条缓存')
cxgeo.search('合肥', SECRET, limit=20, region='合肥')
check(len(calls) == 3, '要的条数比上次多时重新取，不给残缺结果')

print('--- 8. 缓存过期与 clear_cache ---')
cxgeo.clear_cache()
calls.clear()
serve(GEO_OK)
cxgeo.reverse(31.5, 117.5, SECRET)
key = ('reverse', f'{31.5:.6f},{117.5:.6f}')
with cxgeo._cache_lock:
    check(key in cxgeo._cache, '缓存里有这条')
    cxgeo._cache[key] = (time.time() - 25 * 3600,
                         {'address': '旧缓存', 'short': '旧缓存'})
old, _ = cxgeo.reverse(31.5, 117.5, SECRET)
check(old['address'] != '旧缓存', '过了 24 小时的缓存不再用')
check(len(calls) == 2, '过期后重新请求')
cxgeo.clear_cache()
check(cxgeo._cache == {}, 'clear_cache 清干净')
cxgeo.reverse(31.5, 117.5, SECRET)
check(len(calls) == 3, '清空后再问要重新请求')

print('--- 9. haversine_km 的数值 ---')
hefei = (31.820, 117.220)
beijing = (39.904, 116.407)
d = cxgeo.haversine_km(*hefei, *beijing)
check(900 <= d <= 1000, f'合肥到北京约 900~1000km（实际 {d:.1f}）')
check(abs(cxgeo.haversine_km(*hefei, *hefei)) < 1e-9, '同一点距离为 0')
check(abs(cxgeo.haversine_km(*hefei, *beijing)
          - cxgeo.haversine_km(*beijing, *hefei)) < 1e-9, '对称')
check(abs(cxgeo.haversine_km(0, 0, 0, 1) - 111.19) < 1.0,
      '赤道上经度 1 度约 111km')

print('--- 10. key 不进日志 ---')
cxgeo.clear_cache()
calls.clear()
log_lines.clear()
serve(GEO_OK)
cxgeo.reverse(31.7668, 117.2246, SECRET)
joined = '\n'.join(log_lines)
check(bool(log_lines), '假 request 确实写了一条日志（模拟 yktcore 的行为）')
check(SECRET not in joined, '日志里没有 key 明文')
check('key=***' in joined, 'key 参数被打码成 key=***')
check('apis.map.qq.com' in joined, 'URL 主体还在，脱敏不是整行丢弃')
check(cxgeo._scrub(f'see {SECRET} and key={SECRET}', [SECRET]).count(SECRET) == 0,
      '兜底替换也认得明文 key')
check(yktcore.log is collect, '请求窗口退出后 log 恢复原样')

print('--- 11. 缺 key / 空地名 / 越界坐标：本地挡掉，不发请求 ---')
cxgeo.clear_cache()
calls.clear()
items, err = cxgeo.search('合肥', SECRET)
check(items == [] and '城市' in err and not calls,
      '不带城市不发请求（boundary 是腾讯 place 搜索的必填项）')
items, err = cxgeo.search('合肥', '', region='合肥')
check(items == [] and 'key' in err and not calls, '没填 key 不发请求')
items, err = cxgeo.search('   ', SECRET, region='合肥')
check(items == [] and '地名' in err and not calls, '空地名不发请求')
row, err = cxgeo.reverse(999, 117, SECRET)
check(row == {} and '坐标' in err and not calls, '越界坐标不发请求')
row, err = cxgeo.reverse('abc', 117, SECRET)
check(row == {} and '坐标' in err and not calls, '非数字坐标不发请求')
items, err = cxgeo.search('合肥', SECRET, region='合肥', limit='很多')
check(calls and params_of(calls[-1]['url']).get('page_size') == ['8'],
      'limit 传坏了回落到 8')
cxgeo.search('合肥', SECRET, region='合肥', limit=999)
check(params_of(calls[-1]['url']).get('page_size') == ['20'],
      'limit 超过腾讯上限时钳到 20')


print('--- 12. 输入联想：suggestion 接口 ---')
cxgeo.clear_cache()
calls.clear()
serve(SEARCH_OK)
items, err = cxgeo.suggest('合肥工大', SECRET, region='合肥')
check(err == '' and len(items) >= 1, '联想成功，拿到候选')
check('suggestion' in calls[-1]['url'], '走的是 place/v1/suggestion')
check('region=' in calls[-1]['url'], '带 region 参数（不是 boundary）')
seen = len(calls)
items2, err2 = cxgeo.suggest('合肥工大', SECRET)
check(err2 == '' and len(calls) == seen + 1, '不带城市也能联想（region 可选，走全国）')

print()
if fails:
    print(f'{len(fails)} 条不通过：')
    for msg in fails:
        print('  -', msg)
    sys.exit(1)
print('cxgeo 自检全部通过')

# --------------------------------------------------------------------- 假设
# 这里只用文档写明的字段，没对着真接口验过的地方记在这儿：
#
# 已按文档口径使用、但未实测的：
#   · place/v1/search 的 data[].{title,address,location.lat,location.lng}
#     —— 都是字符串/数字，location 可能整个缺（已按脏数据丢）
#   · place/v1/search 的 boundary 是必填项（官方文档确认），所以 region 为空
#     在本地就拦掉；「不传会回 348」这句是推断，没自己复现
#   · boundary=region(城市,0)：第二个参数 0 表示只在当前城市、不自动扩大范围
#     （文档确认）；没实测城市名不带「市」字是否命中
#   · page_size 上限 20（文档确认），没试过 21 是报错还是截断
#   · geocoder/v1：result.address 文档标「必有」，formatted_addresses 及
#     recommend 标「可选」；两边都空时给「地图没给出地址描述」，这是防御分支，
#     正常响应走不到
#   · status 121 的 message 原文没记录，文案按「配额用完」自己写
#   · 0,0 当无效坐标：腾讯拿不到坐标时填 0,0 是经验判断，未对着真响应确认
#
# 明确没用到、也没验证的字段：
#   · data[].id / category / _distance（后者只在 boundary=nearby 时出现）
#   · result.address_component / ad_info / formatted_addresses.rough
#   · 请求失败时的 ret / data 附带的错误明细