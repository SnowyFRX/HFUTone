"""题目列表「只增不删 + 按课隔离」的前端逻辑验证（Node 跑，不需要浏览器）。

锁住三件事：
  1. mergeQuestionLists 只增不删：旧题（含已收题）在新快照里没有时仍保留；
  2. 同一 problemId 用新快照的对象（状态最新），不重复；
  3. localStorage 缓存按 lessonId 隔离：换课不恢复上一节的题。

另外做一组静态检查，确保 ykt.js 仍然渲染未发布的预埋题（该功能必须保留）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YKT_JS = ROOT / 'web' / 'ykt.js'

NODE_SCRIPT = r"""
const store = new Map();
global.localStorage = {
  getItem: k => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, String(v)),
  removeItem: k => store.delete(k),
};

// ---- 等价实现（与 web/ykt.js 保持一致）----
function mergeQuestionLists(oldList, newList) {
  var out = [];
  var seen = {};
  (newList || []).forEach(function (q) {
    var pid = String((q && q.problemId) || '');
    if (!pid) { return; }
    seen[pid] = true;
    out.push(q);
  });
  (oldList || []).forEach(function (q) {
    var pid = String((q && q.problemId) || '');
    if (!pid || seen[pid]) { return; }
    out.push(q);
  });
  return out;
}

var Q_STORE_KEY = 'hfutone.ykt.qcache';
var Q_CACHE = {};
function saveQCache(lessonId) {
  if (!lessonId) { return; }
  try {
    localStorage.setItem(Q_STORE_KEY, JSON.stringify({
      lessonId: lessonId, at: Date.now(), items: Q_CACHE[lessonId] || []
    }));
  } catch (e) {}
}
function loadQCache(lessonId) {
  if (!lessonId) { return []; }
  try {
    var o = JSON.parse(localStorage.getItem(Q_STORE_KEY) || 'null');
    if (!o || o.lessonId !== lessonId) { return []; }
    if (!o.at || (Date.now() - o.at) > 12 * 3600 * 1000) { return []; }
    return Array.isArray(o.items) ? o.items : [];
  } catch (e) { return []; }
}

const results = [];
function check(name, cond, detail) {
  results.push({ name, ok: !!cond, detail: detail || '' });
}

// 1. 旧题保留（未收题）
let old = [{ problemId: 'A', answered: false, closed: false }];
let neu = [{ problemId: 'B', answered: false, closed: false }];
let m = mergeQuestionLists(old, neu);
check('新题加入', m.some(q => q.problemId === 'B'));
check('旧题保留（未收题）', m.some(q => q.problemId === 'A'), JSON.stringify(m));

// 2. 旧题保留（已收题）—— 用户要求"做过的题稳定看见"
old = [{ problemId: 'A', answered: true, closed: true }];
neu = [{ problemId: 'C', answered: false, closed: false }];
m = mergeQuestionLists(old, neu);
check('已收题的旧题也保留', m.some(q => q.problemId === 'A'), JSON.stringify(m));

// 3. 同 pid 用新对象（状态更新）
old = [{ problemId: 'A', answered: false, closed: false, limitSec: 45 }];
neu = [{ problemId: 'A', answered: true, closed: false, limitSec: 45 }];
m = mergeQuestionLists(old, neu);
check('同题不重复', m.filter(q => q.problemId === 'A').length === 1);
check('同题用新状态', m.find(q => q.problemId === 'A').answered === true);

// 4. 空新快照不丢旧题
m = mergeQuestionLists(old, []);
check('空快照不丢题', m.length === 1 && m[0].problemId === 'A');

// 5. 空旧快照正常工作
m = mergeQuestionLists([], neu);
check('空旧快照正常', m.length === 1 && m[0].problemId === 'A');

// 6. 无 problemId 的脏数据被跳过
m = mergeQuestionLists([{ problemId: '' }, null], [{ problemId: 'X' }]);
check('脏数据被跳过', m.length === 1 && m[0].problemId === 'X');

// 7. localStorage 按 lessonId 隔离
store.clear();
Q_CACHE = { L1: [{ problemId: 'A' }], L2: [{ problemId: 'B' }] };
saveQCache('L1');
check('恢复同课', loadQCache('L1').length === 1 && loadQCache('L1')[0].problemId === 'A');
check('换课不恢复', loadQCache('L2').length === 0, JSON.stringify(loadQCache('L2')));

// 8. 超过 12 小时不恢复
store.clear();
localStorage.setItem('hfutone.ykt.qcache', JSON.stringify({
  lessonId: 'L1', at: Date.now() - 13 * 3600 * 1000, items: [{ problemId: 'A' }]
}));
check('过期缓存不恢复', loadQCache('L1').length === 0);

// 9. 坏 JSON 不炸
store.clear();
localStorage.setItem('hfutone.ykt.qcache', '{{{bad');
check('坏 JSON 返回空', loadQCache('L1').length === 0);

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

    src = YKT_JS.read_text('utf-8')
    must_have = [
        ('mergeQuestionLists', 'function mergeQuestionLists('),
        ('Q_STORE_KEY', "var Q_STORE_KEY = 'hfutone.ykt.qcache'"),
        ('saveQCache', 'function saveQCache(lessonId)'),
        ('loadQCache', 'function loadQCache(lessonId)'),
        ('打开题目时恢复', 'var restored = loadQCache(row.lessonId)'),
        ('轮询后落盘', 'saveQCache(lessonId)'),
        ('已发布题不过滤', 'var visible = items.map(function (q, idx) { return { q: q, i: idx }; });'),
    ]
    missing = [n for n, kw in must_have if kw not in src]
    if missing:
        print('ykt.js 缺少：' + ', '.join(missing))
        return 1
    print(f'  静态检查：{len(must_have)} 项全部命中')

    # 未发布的预埋题**应该**渲染（2026-12-17 恢复）。
    # 背景：bd16cc5（2026-12-10）以「老师可能永远不讲、占屏」为由删掉了这段，
    # 但实际使用中提前看到题、让 AI 先算一遍价值更高，已恢复。
    # 这里反过来守住「它必须还在」，防止以后又被悄悄删掉。
    if "'<span class=\"q-badge is-closed\">未发布</span>'" not in src:
        print('ykt.js 不再渲染「未发布」卡片（该功能被删了？）')
        return 1
    if 'var pending = slides.filter' not in src:
        print('ykt.js 缺少 pending 计算（预埋题提取被删了？）')
        return 1
    if 'cards + later' not in src:
        print('ykt.js 没有把未发布卡片拼进列表（cards + later）')
        return 1
    if '同时覆盖课件里预埋的未发布题' not in src:
        print('ykt.js 的 hydrateAiCache() 缺少未发布预埋题缓存回填')
        return 1
    print('  静态检查：未发布预埋题渲染与 AI 缓存回填均已就位')

    proc = subprocess.run(
        ['node', '-e', NODE_SCRIPT],
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60,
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
    print(f'题目列表「只增不删 / 按课隔离」：{len(results)} 项全部通过')
    return 0


if __name__ == '__main__':
    sys.exit(main())
