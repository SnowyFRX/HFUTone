import json
import sys
import atexit
import shutil
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'web'))
import server


def _mktmp(tag: str = 't') -> Path:
    """建一个跑完自动删的临时目录。

    以前直接 mkdtemp() 不清理，一次 check_all 留几个，
    十天堆出 2000 多个目录（2026-12-15 清理）。
    prefix 带 hfutone- 是为了让 .gitignore 的 hfutone-*/ 兜住漏网的情况。
    """
    p = Path(tempfile.mkdtemp(prefix='hfutone-%s-' % tag))
    atexit.register(shutil.rmtree, p, True)
    return p

tmp = _mktmp('settings')
server.CRED_DIR = tmp
server.SETTINGS_FILE = tmp / 'settings.json'

fails = []


def check(cond, msg):
    if not cond:
        fails.append(msg)
        print('  [FAIL]', msg)


print('--- 默认值 ---')
cfg = server.read_settings()
print('ykt.signMode   :', cfg['ykt']['signMode'])
print('cx.location    :', cfg['cx']['location'])
check(cfg['ykt']['signMode'] == 'app', '默认应为 app（App 身份是唯一签到通道）')
check(cfg['ykt'].get('scanFreeFirst') is False, 'scanFreeFirst 默认应为关')
check(cfg['cx']['location'] == {'address': '', 'lat': 0.0, 'lng': 0.0},
      '坐标默认应为空')

print('--- 改签到通道 ---')
for m in ('scan', 'app', 'both'):
    cfg = server.write_settings({'ykt': {'signMode': m}})
    check(cfg['ykt']['signMode'] == m, f'{m} 写入失败')
    check(server.read_settings()['ykt']['signMode'] == m, f'{m} 读回失败')
print('三种模式都通')

print('--- 非法模式应被忽略 ---')
cfg = server.write_settings({'ykt': {'signMode': 'nonsense'}})
check(cfg['ykt']['signMode'] == 'both', f'非法模式不该生效（应保持上一次的 both），实际 {cfg["ykt"]["signMode"]}')

print('--- 免扫码实验开关 ---')
cfg = server.write_settings({'ykt': {'scanFreeFirst': True}})
check(cfg['ykt'].get('scanFreeFirst') is True, 'scanFreeFirst 写入 true 失败')
check(server.read_settings()['ykt'].get('scanFreeFirst') is True, 'scanFreeFirst 读回失败')
cfg = server.write_settings({'ykt': {'scanFreeFirst': 'yes'}})
check(cfg['ykt'].get('scanFreeFirst') is True, '非 bool 不该改动 scanFreeFirst')
cfg = server.write_settings({'ykt': {'scanFreeFirst': False}})
check(cfg['ykt'].get('scanFreeFirst') is False, 'scanFreeFirst 关不回去')

print('--- 位置坐标 ---')
cfg = server.write_settings({'cx': {'location': {
    'address': '翡翠湖校区 · 西二302', 'lat': 31.860123, 'lng': 117.280456}}})
print('写后:', cfg['cx']['location'])
check(cfg['cx']['location']['address'] == '翡翠湖校区 · 西二302', '地址没存上')
check(abs(cfg['cx']['location']['lat'] - 31.860123) < 1e-6, '纬度没存上')

print('--- 越界应被钳制 ---')
cfg = server.write_settings({'cx': {'location': {'lat': 999, 'lng': -999}}})
print('钳制后:', cfg['cx']['location'])
check(cfg['cx']['location']['lat'] == 90, f'纬度应钳到 90，实际 {cfg["cx"]["location"]["lat"]}')
check(cfg['cx']['location']['lng'] == -180, f'经度应钳到 -180，实际 {cfg["cx"]["location"]["lng"]}')

print('--- 只改一个字段不该抹掉其他 ---')
server.write_settings({'cx': {'location': {'address': 'A', 'lat': 1.5, 'lng': 2.5}}})
cfg = server.write_settings({'cx': {'location': {'address': 'B'}}})
print('结果:', cfg['cx']['location'])
check(cfg['cx']['location']['address'] == 'B', '地址没更新')
check(abs(cfg['cx']['location']['lat'] - 1.5) < 1e-6, '纬度被抹掉了')
check(abs(cfg['cx']['location']['lng'] - 2.5) < 1e-6, '经度被抹掉了')

print('--- 导出与导入迁移 ---')
server.write_settings({
    'ai': {'provider': 'openai', 'protocol': 'openai', 'baseUrl': 'https://api.openai.com/v1', 'model': 'o3-mini', 'apiKey': 'sk-secret-1'},
    'cx': {'mapKey': 'tx-map-secret', 'mapCity': '合肥'},
    'autoSign': {'webhookUrl': 'https://example.com/hook', 'pollIntervalSec': 120},
})
exp_clean = server.export_settings(include_secrets=False)
check(exp_clean['settings']['ai']['apiKey'] == '', '默认导出应擦除 AI apiKey')
check(exp_clean['settings']['cx']['mapKey'] == '', '默认导出应擦除腾讯地图 mapKey')
check(exp_clean['settings']['autoSign']['webhookUrl'] == '', '默认导出应擦除 webhookUrl')
check(exp_clean['settings']['cx']['mapCity'] == '合肥', '非敏感配置应完整导出')

exp_full = server.export_settings(include_secrets=True)
check(exp_full['settings']['ai']['apiKey'] == 'sk-secret-1', '勾选含密钥后应导出 apiKey')

# 用脱敏备份修改非敏感项，不应覆盖本机已有密钥
exp_clean['settings']['autoSign']['pollIntervalSec'] = 90
ok_imp, res_imp = server.import_settings(exp_clean)
check(ok_imp is True, '合法备份应导入成功')
check(res_imp['autoSign']['pollIntervalSec'] == 90, '导入字段应生效')
check(res_imp['ai']['apiKey'] == 'sk-secret-1', '脱敏备份不应清空本机 apiKey')
check(res_imp['cx']['mapKey'] == 'tx-map-secret', '脱敏备份不应清空本机 mapKey')
check(res_imp['autoSign']['webhookUrl'] == 'https://example.com/hook', '脱敏备份不应清空本机 webhookUrl')

ok_bad, err_bad = server.import_settings({'unrelated': 1})
check(ok_bad is False and bool(err_bad), '无效配置应拒绝导入')

print('--- 学校模式与首次引导设置 ---')
for sc in ('ahu', 'none', 'hfut'):
    cfg = server.write_settings({'jw': {'school': sc}})
    check(cfg['jw']['school'] == sc, f'jw.school={sc} 写入失败')
    check(server.read_settings()['jw']['school'] == sc, f'jw.school={sc} 读回失败')
cfg = server.write_settings({'jw': {'school': 'invalid_school'}})
check(cfg['jw']['school'] == 'hfut', f'非法 jw.school 应归一化为 hfut，实际 {cfg["jw"]["school"]}')

cfg = server.write_settings({'onboarding': {'done': True, 'skipped': False, 'version': 2}})
check(cfg['onboarding'] == {'done': True, 'skipped': False, 'version': 2},
      f'onboarding 写入失败：{cfg["onboarding"]}')
cfg = server.write_settings({'onboarding': {'done': False, 'skipped': True, 'version': 3}})
cfg = server.write_settings({'onboarding': {'done': 'yes', 'skipped': 1, 'version': -5}})
check(cfg['onboarding']['done'] is False and cfg['onboarding']['skipped'] is True
      and cfg['onboarding']['version'] == 1,
      f'onboarding 非法值应被忽略并保留原值、version 夹到 1：{cfg["onboarding"]}')

print('--- 全新安装老用户判定（device_uuid 不算已有数据）---')
for _p in (tmp / 'jw-creds.json', tmp / 'jw-creds-ahu.json', tmp / 'card-creds.json',
           tmp / 'cx.json', tmp / 'cx-accounts.json',
           tmp / 'jw-cache.json', tmp / 'jw-cache-ahu.json'):
    try:
        _p.unlink()
    except OSError:
        pass
(tmp / 'ykt.json').write_text(json.dumps({'device_uuid': 'abc123'}), 'utf-8')
check(server._has_existing_user_data() is False, '只有 device_uuid 的 ykt.json 不该算老用户')
(tmp / 'ykt.json').write_text(json.dumps({'device_uuid': 'abc123', 'cookie': 'enc:xx'}), 'utf-8')
check(server._has_existing_user_data() is True, '带 cookie 的 ykt.json 才算老用户')
(tmp / 'ykt.json').write_text(json.dumps({'device_uuid': 'abc123', 'checked': {'L1': '12-19'}}), 'utf-8')
check(server._has_existing_user_data() is True, '带已签记录的 ykt.json 算老用户')
try:
    (tmp / 'ykt.json').unlink()
except OSError:
    pass

print('--- 磁盘内容 ---')
print(json.dumps(json.loads(server.SETTINGS_FILE.read_text('utf-8')),
                 ensure_ascii=False, indent=1))

if fails:
    print(f'\n共 {len(fails)} 项失败')
    raise SystemExit(1)
print('\n设置读写全部通过')
