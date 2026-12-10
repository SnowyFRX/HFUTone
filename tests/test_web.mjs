/**
 * tests/test_web.mjs —— 零依赖 Node 内置测试：覆盖 web/*.js 语法与核心交互逻辑。
 * 运行：node --test tests/test_web.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const WEB = path.join(ROOT, 'web');

function makeStubElement(id = '') {
  const classes = new Set();
  return {
    id,
    value: '',
    textContent: '',
    innerHTML: '',
    title: '',
    hidden: false,
    disabled: false,
    checked: false,
    scrollTop: 0,
    dataset: {},
    style: { setProperty() {} },
    classList: {
      add: (...xs) => xs.forEach((x) => classes.add(x)),
      remove: (...xs) => xs.forEach((x) => classes.delete(x)),
      toggle: (x, force) => {
        const on = force === undefined ? !classes.has(x) : !!force;
        if (on) classes.add(x); else classes.delete(x);
        return on;
      },
      contains: (x) => classes.has(x),
    },
    setAttribute() {},
    getAttribute() { return ''; },
    addEventListener() {},
    querySelectorAll() { return []; },
    querySelector() { return null; },
    appendChild() {},
    focus() {},
    scrollIntoView() {},
    select() {},
  };
}

function loadYktSandbox() {
  const elements = new Map();
  const getEl = (id) => {
    if (!elements.has(id)) elements.set(id, makeStubElement(id));
    return elements.get(id);
  };
  const toasts = [];
  const toastEl = getEl('toasts');
  toastEl.appendChild = (el) => toasts.push(el.textContent);

  const storage = new Map();
  const windowObj = {
    innerWidth: 1280,
    addEventListener() {},
    location: { protocol: 'http:' },
  };
  const documentObj = {
    readyState: 'complete',
    hidden: false,
    documentElement: { style: { setProperty() {} } },
    body: makeStubElement('body'),
    getElementById: getEl,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: (tag) => makeStubElement(tag),
    addEventListener() {},
  };
  const sandbox = {
    window: windowObj,
    document: documentObj,
    navigator: { userAgent: 'Mozilla/5.0', onLine: true },
    sessionStorage: {
      getItem: (k) => (storage.has(k) ? storage.get(k) : null),
      setItem: (k, v) => storage.set(k, String(v)),
      removeItem: (k) => storage.delete(k),
    },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    getComputedStyle: () => ({ getPropertyValue: () => '640px' }),
    fetch: () => Promise.resolve({ json: () => Promise.resolve({ ok: true, lessons: [] }) }),
    setInterval: () => 1,
    clearInterval() {},
    setTimeout: () => 1,
    clearTimeout() {},
    requestAnimationFrame: (fn) => fn(),
    encodeURIComponent,
    decodeURIComponent,
    AbortController,
    console,
  };
  windowObj.window = windowObj;
  sandbox.globalThis = sandbox;
  const timerSrc = fs.readFileSync(path.join(WEB, 'timer-hub.js'), 'utf-8');
  vm.runInNewContext(timerSrc, sandbox, { filename: 'timer-hub.js' });
  sandbox.TimerHub = sandbox.window.TimerHub;
  const rawSrc = fs.readFileSync(path.join(WEB, 'ykt.js'), 'utf-8');
  const exportHook = '\n  window.__YKT_TEST = { esc: esc, qSig: qSig, diffQuestions: diffQuestions, markSeen: markSeen, Q_SEEN: Q_SEEN, Q_CACHE: Q_CACHE, AI_CACHE: AI_CACHE, aiBoxHtml: aiBoxHtml, renderQuestions: renderQuestions, setLesson: function (id) { qLesson = id; } };\n  window.HFUTYkt =';
  assert.ok(rawSrc.includes('window.HFUTYkt ='), 'ykt.js 应暴露 window.HFUTYkt');
  const src = rawSrc.replace('window.HFUTYkt =', exportHook);
  vm.runInNewContext(src, sandbox, { filename: 'ykt.js' });
  return { api: sandbox.window.__YKT_TEST, getEl, toasts };
}

test('所有 web/*.js 均可正常编译无语法错误', () => {
  const files = fs.readdirSync(WEB).filter((f) => f.endsWith('.js') && !f.endsWith('.bundle.js'));
  assert.ok(files.length >= 8);
  for (const f of files) {
    const code = fs.readFileSync(path.join(WEB, f), 'utf-8');
    assert.doesNotThrow(() => new vm.Script(code, { filename: f }), `${f} 语法错误`);
  }
});

test('diffQuestions 配合 Q_SEEN 不再对同一题目重复误报新题', () => {
  const { api } = loadYktSandbox();
  const q1 = { problemId: '1001', typeName: '单选', closed: false, answered: false, limitSec: 60, extendSec: 0 };
  const q2 = { problemId: '1002', typeName: '判断', closed: false, answered: false, limitSec: 60, extendSec: 0 };
  api.markSeen('L1', [q1]);
  // 模拟缓存短暂被清空后再次拉到已见过的 q1 -> 不应再报「老师发布了 1 道新题」
  assert.equal(api.diffQuestions('L1', [], [q1]), '');
  // 真正新题 q2 出现时 -> 仅报告 1 道新题
  assert.equal(api.diffQuestions('L1', [q1], [q1, q2]), '老师发布了 1 道新题');
  // 再次收到同样快照 -> 不重复报告
  assert.equal(api.diffQuestions('L1', [q1], [q1, q2]), '');
  // 收题提示
  const q2Closed = { ...q2, closed: true };
  assert.equal(api.diffQuestions('L1', [q1, q2], [q1, q2Closed]), '已收题：判断');
});

test('aiBoxHtml 正确渲染错误态 class 及重算入口', () => {
  const { api } = loadYktSandbox();
  api.AI_CACHE['p_err'] = { error: 'Key 无效', kind: 'auth', hint: '去设置检查', retryable: false };
  const errHtml = api.aiBoxHtml('p_err', true, '', '单选');
  assert.match(errHtml, /class="q-ai-box is-err"/);
  assert.doesNotMatch(errHtml, /<div class="q-ai-box"[^>]*\sis-err>/);
  assert.doesNotMatch(errHtml, /data-act="ai-retry"/);
  assert.match(errHtml, /data-act="ai-settings"/);

  api.AI_CACHE['p_ok'] = { suggested: 'C', explanation: '解析文本', model: 'deepseek-chat' };
  const okHtml = api.aiBoxHtml('p_ok', true, '', '单选');
  assert.match(okHtml, /AI 建议：C/);
  assert.match(okHtml, /data-act="ai-force"/);
  assert.match(okHtml, /data-act="ai-vision"/);
});

test('renderQuestions 将待作答置顶且已作答默认折叠并高亮判断题', () => {
  const { api, getEl } = loadYktSandbox();
  api.setLesson('L_TEST');
  api.Q_CACHE['L_TEST'] = [
    { problemId: 'P_DONE', typeName: '单选', problemType: 1, answered: true, closed: false, dt: 1000, limitSec: 60 },
    { problemId: 'P_TODO', typeName: '判断', problemType: 4, answered: false, closed: false, dt: 1000, limitSec: 60 },
  ];
  api.AI_CACHE['P_TODO'] = { suggested: '正确', explanation: '显然正确', model: 'm' };
  api.renderQuestions();
  const html = getEl('yktQStage').innerHTML;
  const idxTodo = html.indexOf('data-pid="P_TODO"');
  const idxDone = html.indexOf('data-pid="P_DONE"');
  assert.ok(idxTodo >= 0 && idxDone > idxTodo, '待作答卡片应排在已作答卡片之前');
  assert.match(html, /class="q-card is-answered" data-pid="P_DONE"[\s\S]*?<details class="q-fold">/);
  assert.equal(api.esc('<script>'), '&lt;script&gt;');
});

test('motion.js 为标签栏挂载滑动胶囊并暴露 syncTracks 接口', () => {
  const pillTrack = {
    classList: {
      classes: new Set(),
      add(c) { this.classes.add(c); },
      contains(c) { return this.classes.has(c); },
    },
    dataset: {},
    children: [],
    insertBefore(el) { this.children.unshift(el); },
    querySelector(sel) {
      if (sel === ':scope > .mo-pill') return this.children.find((x) => x.className.includes('mo-pill')) || null;
      return { offsetLeft: 12, offsetTop: 3, offsetWidth: 88, offsetHeight: 30 };
    },
  };
  const tracksBySel = {
    '.side-tabs': [pillTrack],
    '.set-nav': [],
    '.cx-login-tabs': [],
    '.jw-tabs': [],
    '.seg': [],
  };
  const winObj = {
    matchMedia: () => ({ matches: false }),
    addEventListener() {},
  };
  const docObj = {
    readyState: 'complete',
    documentElement: { style: {} },
    querySelectorAll: (sel) => tracksBySel[sel] || [],
    createElement: (tag) => ({
      tagName: tag.toUpperCase(),
      className: '',
      style: {},
      classList: {
        classes: new Set(['is-instant']),
        add(c) { this.classes.add(c); },
        remove(c) { this.classes.delete(c); },
        contains(c) { return this.classes.has(c); },
      },
      setAttribute() {},
    }),
    addEventListener() {},
  };
  const sb = {
    window: winObj,
    document: docObj,
    requestAnimationFrame: (fn) => fn(),
    setTimeout: () => 1,
    clearTimeout() {},
  };
  winObj.window = winObj;
  const code = fs.readFileSync(path.join(WEB, 'motion.js'), 'utf-8');
  vm.runInNewContext(code, sb, { filename: 'motion.js' });

  assert.ok(winObj.HFUTMotion && typeof winObj.HFUTMotion.syncTracks === 'function');
  assert.ok(pillTrack.classList.contains('mo-track'));
  assert.ok(pillTrack.classList.contains('mo-ready'));
  const pill = pillTrack.children[0];
  assert.ok(pill && pill.className.includes('mo-pill'));
  assert.equal(pill.style.width, '88px');
  assert.equal(pill.style.transform, 'translate3d(12px,3px,0)');
  assert.equal(pill.style.opacity, '1');
});

test('ppt.js / ppt-guard.js 与 ykt.css 覆盖 notice/answered 通知展示及测试按钮且无 Chromium 83 禁用语法', () => {
  const pptSrc = fs.readFileSync(path.join(WEB, 'ppt.js'), 'utf-8');
  const guardSrc = fs.readFileSync(path.join(WEB, 'ppt-guard.js'), 'utf-8');
  const timerSrc = fs.readFileSync(path.join(WEB, 'timer-hub.js'), 'utf-8');
  const cssSrc = fs.readFileSync(path.join(WEB, 'ykt.css'), 'utf-8');
  const motionCss = fs.readFileSync(path.join(WEB, 'motion.css'), 'utf-8').replace(/\/\*[\s\S]*?\*\//g, '');
  assert.match(guardSrc, /notice:\s*\['提醒',\s*'is-notice'\]/);
  assert.match(guardSrc, /answered:\s*\['AI答',\s*'is-signed'\]/);
  assert.match(pptSrc, /\/api\/autosign\/test_notify/);
  assert.match(pptSrc, /refreshAndroidPerms/);
  assert.match(cssSrc, /\.autosign-badge\.is-notice/);
  for (const src of [pptSrc, guardSrc, timerSrc]) {
    assert.doesNotMatch(src, /\?\?/);
    assert.doesNotMatch(src, /\?\./);
  }
  assert.doesNotMatch(motionCss, /(?:^|[\s;{])inset:/m);
  assert.doesNotMatch(motionCss, /:has\(/);
});

test('jw.js 教务探活状态分支正确处理断连红标与刚刚探活且无 Chromium 83 禁用语法', () => {
  const jwSrc = fs.readFileSync(path.join(WEB, 'jw.js'), 'utf-8');
  assert.match(jwSrc, /if\s*\(!st\.loggedIn\s*&&\s*alive\s*===\s*false\)/);
  assert.match(jwSrc, /已断连 · 请重新登录/);
  assert.match(jwSrc, /刚刚探活/);
  assert.match(jwSrc, /getExplicitWebvpn/);
  assert.match(jwSrc, /refreshJwStatusOnly/);
  assert.doesNotMatch(jwSrc, /\?\?/);
  assert.doesNotMatch(jwSrc, /\?\./);
});

test('cx.js 封禁状态：状态轮询同步 blockedUntil、自动扫描静默、applySignedEvents 只标已签', () => {
  const src = fs.readFileSync(path.join(WEB, 'cx.js'), 'utf8');
  // apply() 必须读 /api/cx/state 里的 blockedUntil，横幅才不依赖一次扫描
  const applyBody = src.slice(src.indexOf('function apply(d)'), src.indexOf('function refresh()'));
  assert.match(applyBody, /blockedUntil/, 'apply() 应同步封禁状态');
  // 封禁时只有手动刷新（useCache === false）才弹 toast
  assert.match(src, /if \(useCache === false\) \{ toast\(S\.blockedText/);
  // 横幅文案不再带误导性的换账号建议
  assert.doesNotMatch(src, /换账号登录/);
  // 已移除的自动刷新残留
  assert.doesNotMatch(src, /startAutoScan|pauseAuto|resumeAuto/);
  assert.ok(typeof src === 'string' && src.includes('applySignedEvents'));
  // 只处理 signed / already，且按 platform === 'cx' 过滤
  const fn = src.slice(src.indexOf('function applySignedEvents'), src.indexOf('window.HFUTCx = {'));
  assert.match(fn, /platform \|\| ''\) !== 'cx'/);
  assert.match(fn, /st !== 'signed' && st !== 'already'/);
});
