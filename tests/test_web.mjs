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

test('双校改动静态回归：空 captchaImage 不弹框、引导按学校写开关、校园卡刷新不再带 force', () => {
  const jwSrc = fs.readFileSync(path.join(WEB, 'jw.js'), 'utf-8');
  const jwLines = jwSrc.split(/\r?\n/);
  jwLines.forEach((line, i) => {
    if (line.includes('showCaptcha(lr.captchaImage)')) {
      const ctx = jwLines.slice(Math.max(0, i - 5), i + 1).join('\n');
      assert.match(ctx, /if\s*\([^)]*lr\.captchaImage[^)]*\)\s*\{/,
        `jw.js 第 ${i + 1} 行 showCaptcha 缺少 captchaImage 守卫`);
    }
  });
  const obSrc = fs.readFileSync(path.join(WEB, 'onboarding.js'), 'utf-8');
  assert.match(obSrc, /if\s*\(\w+\.school === 'hfut'\)\s*\{\s*yktPatch\.qrAutoSign/);
  assert.match(obSrc, /if\s*\(\w+\.school !== 'none'\)\s*\{\s*patch\.autoSign/);
  const cardSrc = fs.readFileSync(path.join(WEB, 'card.js'), 'utf-8');
  assert.doesNotMatch(cardSrc, /force=1/);
  assert.match(cardSrc, /function loadOverview\(\)/);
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

test('cloud.js 安卓公告红点、回看列表与紧急公告中心弹窗（Chromium 83 兼容）', () => {
  const src = fs.readFileSync(path.join(WEB, 'cloud.js'), 'utf8');
  const codeOnly = src.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
  assert.doesNotMatch(codeOnly, /\?\?/);
  assert.doesNotMatch(codeOnly, /\?\./);

  const elements = {};
  function makeEl(id) {
    const cls = new Set();
    const attrs = {};
    const listeners = {};
    const el = {
      id,
      hidden: false,
      disabled: false,
      title: '',
      textContent: '',
      innerHTML: '',
      className: '',
      classList: {
        add(c) { cls.add(c); },
        remove(c) { cls.delete(c); },
        contains(c) { return cls.has(c); },
        toggle(c, on) { if (on) { cls.add(c); } else { cls.delete(c); } },
      },
      setAttribute(k, v) { attrs[k] = String(v); },
      getAttribute(k) { return attrs[k] || ''; },
      removeAttribute(k) { delete attrs[k]; },
      addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
      click() { (listeners.click || []).forEach((fn) => fn({ target: el })); },
    };
    elements[id] = el;
    return el;
  }

  for (const id of [
    'cloudBar', 'androidNoticeBtn', 'androidNoticeDot', 'cloudBackdrop', 'cloudList',
    'cloudClose', 'cloudRefreshBtn', 'cloudUrgentBackdrop', 'cloudUrgentKicker',
    'cloudUrgentBadge', 'cloudUrgentCount', 'cloudUrgentTitle', 'cloudUrgentMeta',
    'cloudUrgentBody', 'cloudUrgentActBtn', 'cloudUrgentClose',
  ]) {
    makeEl(id);
  }
  elements.androidNoticeDot.hidden = true;
  elements.cloudBar.hidden = true;

  const readPosts = [];
  const noticePosts = [];
  const doc = {
    readyState: 'complete',
    hidden: false,
    getElementById: (id) => elements[id] || null,
    querySelector: () => null,
    addEventListener: () => {},
  };
  const win = {
    document: doc,
    addEventListener: () => {},
    fetch: (url, opts) => {
      if (url === '/api/cloud/read') {
        readPosts.push(JSON.parse(opts.body));
        return Promise.resolve({ json: () => Promise.resolve({ ok: true }) });
      }
      if (url === '/api/cloud/notices') {
        noticePosts.push(JSON.parse(opts.body));
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve({ ok: true, notices: [], allNotices: [], pollIntervalSec: 300 }),
        });
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve({ ok: true }),
      });
    },
    setTimeout: () => 1,
    clearTimeout: () => {},
    open: () => {},
  };
  win.window = win;

  vm.runInNewContext(src, win, { filename: 'cloud.js' });
  assert.ok(win.HFUTCloud && typeof win.HFUTCloud._apply === 'function');
  assert.equal(noticePosts.length, 1, '冷启动必须立刻拉一次公告');
  assert.deepEqual(noticePosts[0], { force: true }, '冷启动应传 force:true 走 ETag/304 实时检查，不被 300s 缓存闷住');

  // 1. 普通未读公告：点亮红点，不弹紧急弹窗
  win.HFUTCloud._apply({
    allNotices: [
      { id: 'n-info-1', title: '常规公告', level: 'info', content: '内容A', read: false },
      { id: 'n-old-1', title: '历史公告', level: 'info', content: '内容B', read: true },
    ],
    pollIntervalSec: 300,
  });
  assert.equal(elements.androidNoticeDot.hidden, false, '有未读普通公告时红点应显示');
  assert.equal(elements.cloudUrgentBackdrop.classList.contains('open'), false, '普通公告不应弹中心紧急弹窗');

  // 点击安卓右上角公告按钮：打开列表且保留历史已读公告，并清除红点
  elements.androidNoticeBtn.click();
  assert.equal(elements.cloudBackdrop.classList.contains('open'), true);
  assert.match(elements.cloudList.innerHTML, /常规公告/);
  assert.match(elements.cloudList.innerHTML, /历史公告/);
  assert.equal(elements.androidNoticeDot.hidden, true, '点开公告后红点应清除');
  assert.equal(readPosts.length, 1);
  assert.deepEqual(readPosts[0], { id: 'n-info-1' });

  // 2. 服务端下发紧急公告：自动弹出中心弹窗，关闭后标已读
  win.HFUTCloud._apply({
    allNotices: [
      { id: 'n-urg-1', title: '停服维护', level: 'urgent', content: '今晚 23:00 维护', read: false },
      { id: 'n-info-1', title: '常规公告', level: 'info', content: '内容A', read: true },
    ],
    pollIntervalSec: 300,
  });
  assert.equal(elements.cloudUrgentBackdrop.classList.contains('open'), true, '紧急公告应自动居中弹窗');
  assert.equal(elements.cloudUrgentTitle.textContent, '停服维护');
  assert.equal(elements.cloudUrgentBody.textContent, '今晚 23:00 维护');
  assert.equal(elements.cloudBackdrop.classList.contains('open'), false, '弹出紧急公告时应收起底部普通列表');
  assert.equal(elements.androidNoticeDot.hidden, false, '紧急公告未确认前红点保持可见');

  elements.cloudUrgentClose.click();
  assert.equal(elements.cloudUrgentBackdrop.classList.contains('open'), false);
  assert.equal(elements.cloudUrgentBadge.textContent !== undefined, true);
  assert.equal(elements.androidNoticeDot.hidden, true, '确认紧急公告后红点应清除');
  assert.deepEqual(readPosts[readPosts.length - 1], { id: 'n-urg-1' });
});

test('双校统计链路静态回归：公告按学校过滤、遥测上报当前学校模式', () => {
  const serverSrc = fs.readFileSync(path.join(WEB, '..', 'web', 'server.py'), 'utf8');
  const cloudSrc = fs.readFileSync(path.join(WEB, '..', 'src', 'cloud.py'), 'utf8');
  assert.match(serverSrc, /active_notices\(got\.get\('notices'\) or \[\], plat, ver, rids, school=school\)/,
    '公告查询必须把当前学校模式传给 active_notices');
  assert.match(serverSrc, /jwapi\.normalize_school\(getattr\(JW, 'school', 'hfut'\)\)/,
    '_run_telemetry_ping 应读取当前生效学校并归一化');
  assert.match(serverSrc, /jw_school=jw_school/,
    '遥测上报必须携带 jw_school');
  assert.match(cloudSrc, /def _school_matches\(schools: list, current: str\)/,
    'cloud.py 应提供公告学校定向匹配');
  assert.match(cloudSrc, /'jw_school': sc or None/,
    'telemetry ping 请求体应包含 jw_school');
  assert.match(cloudSrc, /'\|' \+ \(sc or '-'\)/,
    'login_sig 应包含学校模式，切校后当天也会补报');
});

test('ppt-guard.js / mobile.js / ykt.css / mobile.css 后台直播截码雷达态势、锁屏省电与 Chromium 83 兼容', () => {
  const guardSrc = fs.readFileSync(path.join(WEB, 'ppt-guard.js'), 'utf8');
  const mobileSrc = fs.readFileSync(path.join(WEB, 'mobile.js'), 'utf8');
  const pptSrc = fs.readFileSync(path.join(WEB, 'ppt.js'), 'utf8');
  const yktCss = fs.readFileSync(path.join(WEB, 'ykt.css'), 'utf8');
  const mobCss = fs.readFileSync(path.join(WEB, 'mobile.css'), 'utf8');

  for (const [name, js] of [['ppt-guard.js', guardSrc], ['mobile.js', mobileSrc], ['ppt.js', pptSrc]]) {
    const clean = js.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/.*$/gm, '');
    assert.doesNotMatch(clean, /\?\?/, `${name} 不得使用 ??`);
    assert.doesNotMatch(clean, /\?\./, `${name} 不得使用 ?. `);
  }
  for (const [name, css] of [['ykt.css', yktCss], ['mobile.css', mobCss]]) {
    assert.doesNotMatch(css, /\binset\s*:/, `${name} 不得使用 inset:`);
    assert.doesNotMatch(css, /:has\s*\(/, `${name} 不得使用 :has()`);
  }

  assert.match(guardSrc, /autoSignLiveQr/, '守护条应渲染直播截码实时雷达横幅');
  assert.match(guardSrc, /autosign-watch-pill/, '守护标题应显示直播截码中胶囊');
  assert.match(mobileSrc, /is-watching/, '安卓顶栏与守护条应同步截码中呼吸态');
  assert.match(mobileSrc, /已后台收起省电/, '安卓锁屏/退后台满 8s 应自动收起前台视频流省电');
  assert.match(mobileSrc, /syncMode:\s*function/, 'HFUTMobileLive 应暴露 syncMode 与 ppt.js 实时同步播放模式');
  assert.match(pptSrc, /getMode:\s*function/, 'HFUTLivePlayer 应暴露实际播放协议模式（flv/hls）');
  assert.match(pptSrc, /NV\.canFlv\s*=/, 'requestStartLive 应持久化 d.hub/NV.canFlv，避免安卓切通道误判 canFlv=false');
  assert.match(pptSrc, /notifyMobileLiveMode\(\)/, 'ppt.js 切换通道或降级 HLS 时应即时同步安卓顶条文案');
  assert.match(pptSrc, /NV\.lastSyncedMode/, 'notifyMobileLiveMode 应对同模式去重，避免 timeupdate 高频抖动 DOM');
  assert.match(pptSrc, /if\s*\(\s*NV\.active\s*&&\s*sameStreamHls\s*\)\s*\{\s*return true;\s*\}/, '已在播同流 HLS 时后台轮询不得因冷却到期打断画面');
  const htmlSrc = fs.readFileSync(path.join(WEB, 'index.html'), 'utf8');
  assert.match(htmlSrc, /data-sec="client"\s+checked/, '诊断面板应默认勾选前端错误（client）区段');
  const yktSrc = fs.readFileSync(path.join(WEB, 'ykt.js'), 'utf8');
  const cxSrc = fs.readFileSync(path.join(WEB, 'cx.js'), 'utf8');
  assert.match(pptSrc, /grabQrNow:\s*grabQrNow/, 'HFUTLivePlayer 应暴露统一双平台截帧入口 grabQrNow');
  assert.match(pptSrc, /\/api\/live\/qr_frame/, '截帧识码应走 /api/live/qr_frame 双平台自动识码');
  assert.match(mobileSrc, /HFUTLivePlayer\.grabQrNow/, '安卓底部截帧按钮应走双平台统一入口');
  assert.match(yktSrc, /signLiveQr:\s*signLiveQr/, 'HFUTYkt 应暴露 signLiveQr 承接雨课堂动态码提交');
  assert.match(cxSrc, /handleLiveQrDecoded:\s*handleLiveQrDecoded/, 'HFUTCx 应暴露 handleLiveQrDecoded 承接学习通码提交');
  assert.match(htmlSrc, /id="setCxAutoGroup"/, '设置页应独立分组学习通自动化卡片');
  assert.match(htmlSrc, /id="setYktAutoGroup"/, '设置页应独立分组雨课堂自动化卡片');
  assert.match(htmlSrc, /class="set-switch"/, '设置页开关应采用现代右置胶囊拨动开关');
  assert.match(pptSrc, /syncSubSwitches\(\)/, '父开关切换时应联动更新子开关弱化态');
});

test('校园卡付款码静态回归：接口、二维码、入口与返回键/Esc 层级', () => {
  const cardRouteSrc = fs.readFileSync(path.join(ROOT, 'web', 'routes', 'card.py'), 'utf8');
  const ycardSrc = fs.readFileSync(path.join(ROOT, 'src', 'ycard.py'), 'utf8');
  const cardSrc = fs.readFileSync(path.join(WEB, 'card.js'), 'utf8');
  const htmlSrc = fs.readFileSync(path.join(WEB, 'index.html'), 'utf8');
  const mobileSrc = fs.readFileSync(path.join(WEB, 'mobile.js'), 'utf8');
  const jwSrc = fs.readFileSync(path.join(WEB, 'jw.js'), 'utf8');

  assert.match(ycardSrc, /def pay_code\(/, 'ycard.py 应提供 pay_code()');
  assert.match(ycardSrc, /\/berserker-app\/ykt\/tsm\/codebarPayinfo/, '应先走 codebarPayinfo 查付款账户');
  assert.match(ycardSrc, /\/berserker-app\/ykt\/tsm\/batchGetBarCodeGet/, '应走 batchGetBarCodeGet 取付款码');
  assert.match(cardRouteSrc, /path == '\/api\/card\/paycode'/, 'routes/card.py 应提供 /api/card/paycode');
  assert.match(cardRouteSrc, /qrencode\.encode_data_uri\(str\(code\)/, '服务端应把付款码编码为二维码 data URI');
  assert.match(htmlSrc, /id="cardPayEntry"/, '卡片页应有付款码入口');
  assert.match(htmlSrc, /id="cardPayBackdrop"/, '应有付款码弹层');
  assert.match(cardSrc, /api\('\/api\/card\/paycode'\)/, 'card.js 应请求 /api/card/paycode');
  assert.match(cardSrc, /closePay:\s*closeCardPay/, 'HFUTCard 应暴露 closePay 供返回键调用');
  assert.match(mobileSrc, /modal\.id === 'cardPayBackdrop'[\s\S]{0,160}HFUTCard\.closePay\(\)/,
    '安卓返回键应先关闭付款码弹层');
  assert.match(jwSrc, /cardPayBackdrop[\s\S]{0,80}payBd\.classList\.contains\('open'\)[\s\S]{0,40}return;/,
    'Esc 在付款码弹层打开时不得直接退出卡片页');
});

test('select-enhance 程序化赋值同步按钮文案：重启后设置下拉不再显示默认第一项', () => {
  const src = fs.readFileSync(path.join(WEB, 'select-enhance.js'), 'utf8');
  assert.match(src, /Object\.defineProperty\(sel,\s*prop/, '应拦截实例 value/selectedIndex 赋值并同步显示');
  assert.match(src, /\['value',\s*'selectedIndex'\]/, '应同时覆盖 value 与 selectedIndex');
  assert.match(src, /desc\.set\.call\(sel,\s*v\);\s*sync\(\);/, '原生 setter 执行后必须调用 sync()');
});
