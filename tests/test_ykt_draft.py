"""答题草稿持久化的前端逻辑验证（Node 跑，不需要浏览器）。

web/ykt.js 是浏览器脚本，不能直接 require。这里把草稿相关的纯逻辑
（draftGet / draftSet / draftDrop / draftGc）用等价实现抽出来跑，
验证的是「契约」：key 形态、TTL 过期、空值删除、GC 清理。

真正的 DOM 接线（input 事件委托、渲染回填）由 test_web.mjs 的静态检查兜。
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YKT_JS = ROOT / 'web' / 'ykt.js'

NODE_SCRIPT = r"""
// 用内存 Map 模拟 localStorage
const store = new Map();
global.localStorage = {
  getItem: k => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: k => store.delete(k),
  key: i => Array.from(store.keys())[i] ?? null,
  get length() { return store.size; },
};

const DRAFT_KEY = 'hfutone.draft.';
const DRAFT_TTL = 24 * 60 * 60 * 1000;

function draftGet(pid) {
  if (!pid) return '';
  try {
    const raw = localStorage.getItem(DRAFT_KEY + pid);
    if (!raw) return '';
    const o = JSON.parse(raw);
    if (!o || typeof o.v !== 'string') return '';
    if (o.t && (Date.now() - o.t) > DRAFT_TTL) {
      localStorage.removeItem(DRAFT_KEY + pid);
      return '';
    }
    return o.v;
  } catch (e) { return ''; }
}
function draftSet(pid, val) {
  if (!pid) return;
  try {
    const v = String(val == null ? '' : val);
    if (!v) { draftDrop(pid); return; }
    localStorage.setItem(DRAFT_KEY + pid, JSON.stringify({ t: Date.now(), v }));
  } catch (e) {}
}
function draftDrop(pid) {
  if (!pid) return;
  try { localStorage.removeItem(DRAFT_KEY + pid); } catch (e) {}
}
function draftGc() {
  try {
    const dead = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (!k || k.indexOf(DRAFT_KEY) !== 0) continue;
      try {
        const o = JSON.parse(localStorage.getItem(k) || 'null');
        if (!o || !o.t || (Date.now() - o.t) > DRAFT_TTL) dead.push(k);
      } catch (e) { dead.push(k); }
    }
    dead.forEach(k => localStorage.removeItem(k));
  } catch (e) {}
}

const results = [];
function check(name, cond, detail) {
  results.push({ name, ok: !!cond, detail: detail || '' });
}

// 1. 基本存取
draftSet('P1', 'A、B、C');
check('存取往返', draftGet('P1') === 'A、B、C', draftGet('P1'));

// 2. key 形态
check('key 前缀正确', store.has('hfutone.draft.P1'), Array.from(store.keys()).join(','));

// 3. 存的是 JSON 带时间戳
const raw = JSON.parse(store.get('hfutone.draft.P1'));
check('存的是 {t,v} 结构', typeof raw.t === 'number' && raw.v === 'A、B、C', JSON.stringify(raw));

// 4. 空值删除
draftSet('P1', '');
check('空值即删除', draftGet('P1') === '' && !store.has('hfutone.draft.P1'));

// 5. null/undefined 也删除
draftSet('P2', 'x');
draftSet('P2', null);
check('null 即删除', !store.has('hfutone.draft.P2'));

// 6. 空 pid 不写
draftSet('', 'x');
check('空 pid 不写', store.size === 0, String(store.size));

// 7. TTL 过期
store.set('hfutone.draft.OLD', JSON.stringify({ t: Date.now() - 25 * 3600 * 1000, v: '旧草稿' }));
check('过期草稿读不到', draftGet('OLD') === '');
check('过期草稿被顺手删除', !store.has('hfutone.draft.OLD'));

// 8. 损坏 JSON 不炸
store.set('hfutone.draft.BAD', '{{{not json');
check('坏 JSON 返回空', draftGet('BAD') === '');

// 9. GC 清理
store.clear();
store.set('hfutone.draft.FRESH', JSON.stringify({ t: Date.now(), v: '新' }));
store.set('hfutone.draft.STALE', JSON.stringify({ t: Date.now() - 30 * 3600 * 1000, v: '旧' }));
store.set('hfutone.side-w', '320');
draftGc();
check('GC 保留新鲜草稿', store.has('hfutone.draft.FRESH'));
check('GC 清掉过期草稿', !store.has('hfutone.draft.STALE'));
check('GC 不碰非草稿 key', store.get('hfutone.side-w') === '320');

// 10. 多题互不干扰
store.clear();
draftSet('P10', '答案十');
draftSet('P11', '答案十一');
check('多题独立', draftGet('P10') === '答案十' && draftGet('P11') === '答案十一');

// 11. 中文与特殊字符
store.clear();
const tricky = '甲、乙；丙\n第四行 "引号" <tag> & emoji 🎯';
draftSet('P12', tricky);
check('特殊字符完整', draftGet('P12') === tricky, draftGet('P12'));

// 12. 覆盖更新
store.clear();
draftSet('P13', '旧');
draftSet('P13', '新');
check('覆盖更新', draftGet('P13') === '新');

console.log(JSON.stringify(results));
"""


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, OSError):
        pass

    if not YKT_JS.exists():
        print(f'找不到 {YKT_JS}')
        return 1

    # 先静态确认 ykt.js 里确实有这套实现（防止测试和实现脱节）
    src = YKT_JS.read_text('utf-8')
    must_have = [
        ("DRAFT_KEY 定义", "var DRAFT_KEY = 'hfutone.draft.'"),
        ('DRAFT_TTL 定义', 'var DRAFT_TTL = 24 * 60 * 60 * 1000'),
        ('draftGet', 'function draftGet(pid)'),
        ('draftSet', 'function draftSet(pid, val)'),
        ('draftDrop', 'function draftDrop(pid)'),
        ('draftGc', 'function draftGc()'),
        ('input 事件委托', "inp.dataset.in"),
        ('渲染回填-已作答', 'draftGet(q.problemId) || myResStr'),
        ('渲染回填-提交框', "esc(draftGet(q.problemId) || myResStr)"),
        ('提交成功清除', 'if (ok) { draftDrop(pid); }'),
        ('启动 GC', 'draftGc();'),
    ]
    missing = [name for name, kw in must_have if kw not in src]
    if missing:
        print('ykt.js 缺少：' + ', '.join(missing))
        return 1
    print(f'  静态检查：{len(must_have)} 项全部命中')

    proc = subprocess.run(
        ['node', '-e', NODE_SCRIPT],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        timeout=60,
    )
    if proc.returncode != 0:
        print('node 执行失败：')
        print(proc.stderr[:2000])
        return 1

    try:
        results = json.loads(proc.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print('解析 node 输出失败：')
        print(proc.stdout[:1000])
        return 1

    failed = [r for r in results if not r['ok']]
    for r in results:
        print(('  ok   ' if r['ok'] else '  FAIL ') + r['name']
              + (f'   {r["detail"]}' if not r['ok'] and r['detail'] else ''))
    print()
    if failed:
        print(f'失败 {len(failed)} 项')
        return 1
    print(f'答题草稿持久化：{len(results)} 项全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
