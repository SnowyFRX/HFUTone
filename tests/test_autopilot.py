"""桌面端「课程开播时自动接画面」自检。

覆盖此前导致自动接画面完全失效的两处根因：
  1) app_qt.pyw 的 start_server() 漏调 sv.start_autopilot()；
  2) autopilot_tick() 仅在 STATE.courses 为空时才拉课表，课前打开软件后永远
     不会刷新状态，导致开播后依然停在「未开始」。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'web'))
sys.path.insert(0, str(ROOT / 'src'))

import server as sv

# AHUTone 默认学校模式为安大，本用例验证合工大教室直播自动接画面链路
sv.JW.set_school('hfut')

fails = []


def check(cond, msg):
    print(('  [通过] ' if cond else '  [FAIL] ') + msg)
    if not cond:
        fails.append(msg)


print('--- 1. app_qt.pyw 启动必须拉起 autopilot 守护 ---')
qt_src = (ROOT / 'app_qt.pyw').read_text('utf-8')
check('start_autopilot' in qt_src, 'app_qt.pyw 中必须调用 sv.start_autopilot()')

print('--- 2. 课前打开 -> 开播自动刷新课表并接画面 ---')
class FakeRelay:
    def __init__(self):
        self.running = False
        self.manual = False
        self.started_urls = []
        self.stopped = 0

    def start(self, url, title='', fps=20, quality=4, manual=False):
        self.running = True
        self.manual = manual
        self.started_urls.append((url, title))
        return {'ok': True}

    def stop(self):
        self.running = False
        self.manual = False
        self.stopped += 1


class FakeApi:
    def __init__(self):
        self.live_flag = False
        self.list_calls = 0

    def list_lives(self):
        self.list_calls += 1
        return [{
            'id': 'L100',
            'name': '高等数学',
            'statusName': '直播中' if self.live_flag else '未开始',
        }]


orig_read_settings = sv.read_settings
orig_read_creds = sv.read_creds
orig_get_streams = sv.get_streams
orig_open_players = sv.open_players
orig_relay = sv.PPT_RELAY
orig_stream_alive = sv.HfutLive.stream_alive
orig_ensure_api = sv.STATE.ensure_api

try:
    fake_api = FakeApi()
    fake_relay = FakeRelay()
    cfg_box = [{'autoPlay': True, 'streams': {'teacher': True, 'student': False, 'ppt': False},
                'ppt': {'fps': 20, 'quality': 4}}]
    opened_players = []

    sv.read_settings = lambda: cfg_box[0]
    sv.read_creds = lambda: ('20250001', 'secret')
    sv.STATE.ensure_api = lambda fresh=False: fake_api
    sv.PPT_RELAY = fake_relay
    sv.HfutLive.stream_alive = staticmethod(lambda url: True)
    sv.get_streams = lambda api, lid: [
        {'name': 'PPT', 'rtmp': 'rtmp://x/ppt', 'hls': 'http://x/ppt.m3u8'},
        {'name': '老师', 'rtmp': 'rtmp://x/tea', 'hls': 'http://x/tea.m3u8'},
    ]

    def fake_open_players(api, streams, cfg, skip=()):
        names = [s['name'] for s in streams if s['name'] == '老师' and s['name'] not in skip]
        opened_players.extend(names)
        return len(names), '', [], names

    sv.open_players = fake_open_players

    # 初始：课前打开软件，课表里是「未开始」
    sv.STATE.courses = [{'id': 'L100', 'name': '高等数学', 'statusName': '未开始'}]
    sv.STATE.auto = {'phase': 'waiting', 'lessonId': '', 'title': '',
                     'message': '', 'players': 0, 'playerNames': [], 'at': 0}
    sv._AUTOPILOT_LAST_REFRESH = 1000.0

    # 10 秒后未到 30 秒刷新线，不重拉
    fake_api.live_flag = True
    sv.autopilot_tick(now=1010.0)
    check(fake_api.list_calls == 0 and sv.STATE.auto['phase'] == 'waiting',
          '未到刷新间隔时不频繁打 list_lives')

    # 35 秒后达到刷新线：自动重拉 list_lives 发现开播，立刻接 PPT 并拉起老师播放器
    sv.autopilot_tick(now=1035.0)
    check(fake_api.list_calls == 1, '达到刷新间隔后自动重拉课表感知开播')
    check(sv.STATE.auto['phase'] == 'playing' and sv.STATE.auto['lessonId'] == 'L100',
          f'开播后状态应切为 playing: {sv.STATE.auto}')
    check(len(fake_relay.started_urls) == 1 and fake_relay.started_urls[0][0] == 'rtmp://x/ppt',
          '自动启动 PPT_RELAY 接画面')
    check(opened_players == ['老师'], f'自动拉起老师流播放器: {opened_players}')

    print('--- 3. 关闭 autoPlay 时只停自动流，不误伤手动流 ---')
    cfg_box[0]['autoPlay'] = False
    sv.autopilot_tick(now=1040.0)
    check(fake_relay.stopped == 1 and sv.STATE.auto['phase'] == 'off',
          '关闭 autoPlay 后自动停止自动推流')

    fake_relay.start('rtmp://x/manual', title='手动', manual=True)
    sv.autopilot_tick(now=1045.0)
    check(fake_relay.running and sv.STATE.auto['phase'] == 'playing',
          '关闭 autoPlay 不应掐掉用户手动拉取的画面')
finally:
    sv.read_settings = orig_read_settings
    sv.read_creds = orig_read_creds
    sv.get_streams = orig_get_streams
    sv.open_players = orig_open_players
    sv.PPT_RELAY = orig_relay
    sv.HfutLive.stream_alive = orig_stream_alive
    sv.STATE.ensure_api = orig_ensure_api

if fails:
    print(f'\n共 {len(fails)} 项失败')
    raise SystemExit(1)
print('\n自动接画面自检全部通过')
