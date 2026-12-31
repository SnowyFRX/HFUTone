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
  const exportHook = '\n  window.__YKT_TEST = { esc: esc, qSig: qSig, diffQuestions: diffQuestions, markSeen: markSeen, Q_SEEN: Q_SEEN, Q_CACHE: Q_CACHE, AI_CACHE: AI_CACHE, AI_BUSY: AI_BUSY, AI_STREAM_TEXT: AI_STREAM_TEXT, AI_PREP_STATUS: AI_PREP_STATUS, aiBoxHtml: aiBoxHtml, renderQuestions: renderQuestions, abortAiStreams: abortAiStreams, setLesson: function (id) { qLesson = id; } };\n  window.HFUTYkt =';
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

test('cxinteract.js 提交失败只按后端 code 分支锁定，不再按 msg 中文文案判断', async () => {
  const src = fs.readFileSync(path.join(WEB, 'cxinteract.js'), 'utf8');
  assert.doesNotMatch(src, /errMsg\.indexOf\(['"]已/, '提交回调不得再用 errMsg.indexOf(已...) 判断状态');

  const elements = new Map();
  function makeEl(id) {
    const classes = new Set();
    return {
      id, value: '', textContent: '', innerHTML: '', hidden: false, disabled: false,
      className: '', children: [], style: {}, dataset: {},
      classList: {
        add: (...xs) => xs.forEach((x) => classes.add(x)),
        remove: (...xs) => xs.forEach((x) => classes.delete(x)),
        contains: (x) => classes.has(x),
      },
      setAttribute() {}, getAttribute() { return ''; },
      addEventListener() {},
      appendChild(c) { this.children.push(c); },
      removeChild(c) { this.children = this.children.filter((x) => x !== c); },
      querySelectorAll() { return []; },
      querySelector() { return null; },
      focus() {}, scrollIntoView() {},
    };
  }
  const getEl = (id) => {
    if (!elements.has(id)) elements.set(id, makeEl(id));
    return elements.get(id);
  };
  const doc = {
    getElementById: getEl,
    createElement: (tag) => makeEl('tag:' + tag),
    addEventListener() {},
    body: makeEl('body'),
    querySelector(sel) {
      if (sel.indexOf('input[data-qid="q1"]:checked') !== -1) return { value: 'A' };
      return getEl(sel);
    },
    querySelectorAll() { return []; },
  };

  let submitPayload = { ok: false, code: 'upstream_error', msg: '' };
  let deferSubmit = null;
  const fetchCalls = [];
  const globalToasts = [];
  function fakeFetch(url) {
    fetchCalls.push(String(url));
    if (String(url).indexOf('/api/cx/interaction/submit') !== -1) {
      if (deferSubmit) {
        return deferSubmit.then((body) => ({ json: () => Promise.resolve(body) }));
      }
      return Promise.resolve({ json: () => Promise.resolve(submitPayload) });
    }
    let body = { ok: true, items: [] };
    if (String(url).indexOf('/api/cx/interaction/detail') !== -1) {
      body = {
        ok: true,
        active: { status: 1, endTime: Date.now() + 60000, answered: false },
        questions: [{ id: 'q1', type: 0, supported: true, required: true, options: [{ name: 'A', contentHtml: '选项A' }] }],
      };
    }
    return Promise.resolve({ json: () => Promise.resolve(body) });
  }

  const win = {
    setTimeout, clearTimeout, console,
    cxToast: (msg, isErr) => globalToasts.push({ msg, isErr }),
  };
  win.window = win;
  const ctx = vm.createContext({
    window: win, document: doc, fetch: fakeFetch,
    setInterval: () => 1, clearInterval: () => {}, setTimeout: () => 1, clearTimeout: () => {},
    console, Date, Math, JSON, Promise, Number, String, Array, Object, RegExp, Error,
  });
  win.setTimeout = ctx.setTimeout;
  win.clearTimeout = ctx.clearTimeout;
  vm.runInContext(src, ctx);

  const flush = () => new Promise((resolve) => setImmediate(resolve));
  const item = { type: 42, activeId: 'A1', courseId: 'C1', classId: 'CL1', name: '测试练习', endTime: Date.now() + 60000 };

  // 场景 1：code = already_submitted，即使 msg 不含「已提交」也锁定并显示固定友好提示（绿字）
  win.CxInteract.openItem(item);
  await flush(); await flush();
  submitPayload = { ok: false, code: 'already_submitted', msg: '提交失败：您已提交过，重复操作被拒' };
  win.CxInteract.submitCurrent();
  await flush(); await flush(); await flush();
  assert.equal(getEl('cxInteractSubmit').disabled, true, 'already_submitted 应锁定提交按钮');
  assert.equal(getEl('cxInteractSubmit').textContent, '已提交');
  assert.match(getEl('cxInteractTip').className, /is-ok/, '已提交提示应为非错误样式');
  assert.equal(getEl('cxInteractTip').textContent, '该互动已提交，无需重复提交');

  // 场景 2：msg 故意带「已提交」字样但 code 不是 already_submitted —— 不得误锁，按钮恢复可重试
  win.CxInteract.closeModal();
  win.CxInteract.openItem({ ...item, activeId: 'A2' });
  await flush(); await flush();
  submitPayload = { ok: false, code: 'upstream_error', msg: '服务器提示已提交队列拥堵，请重试' };
  win.CxInteract.submitCurrent();
  await flush(); await flush(); await flush();
  assert.equal(getEl('cxInteractSubmit').disabled, false);
  assert.equal(getEl('cxInteractSubmit').textContent, '提交');
  assert.match(getEl('cxInteractTip').className, /is-err/);

  // 场景 3：code = ended → 锁定为已截止
  win.CxInteract.closeModal();
  win.CxInteract.openItem({ ...item, activeId: 'A3' });
  await flush(); await flush();
  submitPayload = { ok: false, code: 'ended', msg: '教师端已收题' };
  win.CxInteract.submitCurrent();
  await flush(); await flush(); await flush();
  assert.equal(getEl('cxInteractSubmit').disabled, true);
  assert.equal(getEl('cxInteractSubmit').textContent, '已截止');

  // 场景 4：code = maybe_submitted → 不锁死，提示核实是否已提交
  win.CxInteract.closeModal();
  win.CxInteract.openItem({ ...item, activeId: 'A4' });
  await flush(); await flush();
  submitPayload = { ok: false, code: 'maybe_submitted', msg: '请勿重复操作' };
  win.CxInteract.submitCurrent();
  await flush(); await flush(); await flush();
  assert.equal(getEl('cxInteractSubmit').disabled, false);
  assert.match(getEl('cxInteractTip').textContent, /核实/);

  // 场景 5：切换弹窗竞态 —— A5 晚到返回 already_submitted 时，不得污染 B5 内联提示，且必须触发 refreshList
  win.CxInteract.closeModal();
  win.CxInteract.openItem({ ...item, activeId: 'A5' });
  await flush(); await flush();
  let resolveA5;
  deferSubmit = new Promise((r) => { resolveA5 = r; });
  const listBefore = fetchCalls.filter((u) => u.indexOf('/api/cx/interactions') !== -1).length;
  win.CxInteract.submitCurrent();
  win.CxInteract.closeModal();
  getEl('cxInteractTip').hidden = true;
  getEl('cxInteractTip').textContent = '';
  win.CxInteract.openItem({ ...item, activeId: 'B5' });
  await flush(); await flush();
  resolveA5({ ok: false, code: 'already_submitted', msg: '已提交' });
  deferSubmit = null;
  await flush(); await flush(); await flush();
  assert.equal(getEl('cxInteractTip').textContent, '', '旧请求不得污染新弹窗 B5 的内联提示');
  assert.equal(getEl('cxInteractSubmit').disabled, false, '旧请求不得锁定新弹窗 B5');
  assert.ok(globalToasts.some((t) => t.msg.indexOf('已提交') !== -1), '切走后应走全局 toast 提示');
  const listAfter = fetchCalls.filter((u) => u.indexOf('/api/cx/interactions') !== -1).length;
  assert.ok(listAfter > listBefore, '切走后收到终态码仍应刷新列表');

  // 场景 6：lockModalInputs 同时禁用填空增删按钮
  assert.match(src, /button\.cx-q-blank-add,\s*button\.cx-q-blank-del/);
});

test('ppt.js 老师流音频保护静态回归：AbortError 不得误静音、NotAllowedError 提示并在手势后恢复有声、兼容 Chromium 83', () => {
  const src = fs.readFileSync(path.join(WEB, 'ppt.js'), 'utf8');
  assert.match(src, /function applyVideoAudioState\(wantAudio\)/, '应统一管理 defaultMuted/muted/volume');
  assert.match(src, /videoEl\.removeAttribute\('muted'\)/, '有声流必须移除 HTML muted 属性');
  assert.match(src, /name !== 'NotAllowedError'/, 'AbortError 等非策略错误不得把老师流静默静音');
  assert.match(src, /function armUnmuteOnGesture\(\)/, '策略拦截后应绑定下次用户手势自动解除静音');
  assert.match(src, /function disarmUnmuteOnGesture\(\)/, 'teardown 应主动解绑手势监听');
  assert.match(src, /var urlAtPlay = NV\.streamUrl;/, 'play() 拒绝回调必须校验发起时的流地址');
  assert.match(src, /if \(gen !== NV\.playGen\) \{ return; \}/, 'play() 拒绝回调必须校验播放代次防同流迟到拒绝串台');
  assert.match(src, /if \(NV\.streamUrl !== urlAtPlay\) \{ return; \}/, '切流后旧 play() 拒绝不得误静音新流');
  assert.match(src, /if \(playerObj && NV\.player !== playerObj\) \{ return; \}/, '旧播放器拒绝不得误静音新播放器');
  assert.match(src, /if \(!keepChannels\) \{ syncDesktopLiveState\(false\); \}/, '切频道 teardown(true) 不得把直播卡移出首位制造 DOM 闪跳与重播');
  assert.doesNotMatch(
    extractPptFn(src, 'armUnmuteOnGesture'),
    /addEventListener\(\s*['"]pointerdown['"]/,
    '不得监听无激活权限的 pointerdown 提前拆掉 click',
  );
  assert.doesNotMatch(src, /pr\.catch\(function \(\) \{\s*videoEl\.muted = true;/, '不得存在无条件 catch 静音');
  assert.doesNotMatch(src, /\b(const|let)\b|\?\?|\?\./, 'ppt.js 必须保持严格 ES5 / Chromium 83 兼容');
});

function extractPptFn(src, name) {
  const start = src.indexOf('function ' + name + '(');
  assert.ok(start >= 0, `ppt.js 未找到函数 ${name}`);
  let depth = 0;
  let quote = '';
  let lineComment = false;
  let blockComment = false;
  for (let i = src.indexOf('{', start); i < src.length; i++) {
    const c = src[i];
    const n = src[i + 1];
    if (lineComment) { if (c === '\n') { lineComment = false; } continue; }
    if (blockComment) { if (c === '*' && n === '/') { blockComment = false; i++; } continue; }
    if (quote) {
      if (c === '\\') { i++; continue; }
      if (c === quote) { quote = ''; }
      continue;
    }
    if (c === '/' && n === '/') { lineComment = true; i++; continue; }
    if (c === '/' && n === '*') { blockComment = true; i++; continue; }
    if (c === "'" || c === '"' || c === '`') { quote = c; continue; }
    if (c === '{') { depth++; } else if (c === '}') {
      depth--;
      if (depth === 0) { return src.slice(start, i + 1); }
    }
  }
  throw new Error(`ppt.js 提取 ${name} 失败`);
}

test('ppt.js playNativeVideo 行为：仅 NotAllowedError 静音兜底，AbortError 与切流/换播放器迟到拒绝不得误静音', async () => {
  const src = fs.readFileSync(path.join(WEB, 'ppt.js'), 'utf8');
  const code = [
    'var unmuteGestureHandler = null;',
    extractPptFn(src, 'applyVideoAudioState'),
    extractPptFn(src, 'disarmUnmuteOnGesture'),
    extractPptFn(src, 'armUnmuteOnGesture'),
    extractPptFn(src, 'playNativeVideo'),
  ].join('\n');

  function makeSandbox() {
    const attrs = {};
    const listeners = {};
    let nextPlay = () => Promise.resolve();
    const videoEl = {
      muted: true,
      defaultMuted: true,
      volume: 0.5,
      paused: false,
      play() { return nextPlay(); },
      setAttribute(k, v) { attrs[k] = v; },
      removeAttribute(k) { delete attrs[k]; },
      hasAttribute(k) { return Object.prototype.hasOwnProperty.call(attrs, k); },
    };
    const document = {
      addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
      removeEventListener(type, fn) {
        listeners[type] = (listeners[type] || []).filter((f) => f !== fn);
      },
      fire(type) { (listeners[type] || []).slice().forEach((fn) => fn()); },
      listenerCount(type) { return (listeners[type] || []).length; },
    };
    const toasts = [];
    const NV = {
      active: true,
      currentSt: { withAudio: true },
      autoplayMuted: false,
      unmuteBound: false,
      playGen: 0,
      streamUrl: 'rtmp://a',
      player: null,
    };
    const ctx = vm.createContext({
      NV, videoEl, document,
      toast(msg, kind, id) { toasts.push([msg, kind, id]); },
      Promise,
    });
    vm.runInContext(code, ctx);
    return {
      ctx, NV, videoEl, document, toasts,
      setPlay(fn) { nextPlay = fn; },
      playNativeVideo: ctx.playNativeVideo,
      disarmUnmuteOnGesture: ctx.disarmUnmuteOnGesture,
    };
  }
  const tick = () => new Promise((r) => setTimeout(r, 0));
  function rejectNamed(name) {
    const e = new Error(name);
    e.name = name;
    return Promise.reject(e);
  }

  // 1) AbortError：不得静音、不得弹提示
  let sb = makeSandbox();
  sb.setPlay(() => rejectNamed('AbortError'));
  sb.playNativeVideo(null, true);
  await tick();
  assert.equal(sb.videoEl.muted, false, 'AbortError 不得把老师流静音');
  assert.equal(sb.NV.autoplayMuted, false);
  assert.equal(sb.toasts.length, 0);

  // 2) NotAllowedError：静音兜底 + 提示 + 合法手势（click/keydown，非 pointerdown）恢复有声并解绑监听
  sb = makeSandbox();
  let calls = 0;
  sb.setPlay(() => (++calls === 1 ? rejectNamed('NotAllowedError') : Promise.resolve()));
  sb.playNativeVideo(null, true);
  await tick();
  assert.equal(sb.videoEl.muted, true);
  assert.equal(sb.NV.autoplayMuted, true);
  assert.equal(sb.toasts.length, 1);
  assert.equal(sb.toasts[0][2], 'live-unmute');
  assert.equal(sb.document.listenerCount('pointerdown'), 0, '不得绑定 pointerdown');
  assert.equal(sb.document.listenerCount('click'), 1);
  assert.equal(sb.document.listenerCount('keydown'), 1);
  sb.videoEl.paused = true;
  sb.document.fire('click');
  await tick();
  assert.equal(sb.NV.autoplayMuted, false, 'click 手势后应恢复有声');
  assert.equal(sb.videoEl.muted, false);
  assert.equal(sb.document.listenerCount('click'), 0, '手势触发后应解绑监听');
  assert.equal(sb.document.listenerCount('keydown'), 0);

  // 3) 切流后旧 play() 迟到的 NotAllowedError 不得误静音新流
  sb = makeSandbox();
  let rejectOld;
  sb.setPlay(() => new Promise((_res, rej) => { rejectOld = rej; }));
  sb.playNativeVideo(null, true);
  sb.NV.streamUrl = 'rtmp://b';
  sb.videoEl.muted = false;
  const e3 = new Error('blocked'); e3.name = 'NotAllowedError';
  rejectOld(e3);
  await tick();
  assert.equal(sb.videoEl.muted, false, '切流后旧流拒绝不得静音新流');
  assert.equal(sb.NV.autoplayMuted, false);
  assert.equal(sb.toasts.length, 0);

  // 4) 换播放器后旧 player 的迟到 NotAllowedError 不得误静音
  sb = makeSandbox();
  let rejectPlayer;
  const oldPlayer = { play: () => new Promise((_res, rej) => { rejectPlayer = rej; }) };
  sb.NV.player = oldPlayer;
  sb.playNativeVideo(oldPlayer, true);
  sb.NV.player = { play: () => Promise.resolve() };
  sb.videoEl.muted = false;
  const e4 = new Error('blocked'); e4.name = 'NotAllowedError';
  rejectPlayer(e4);
  await tick();
  assert.equal(sb.videoEl.muted, false);
  assert.equal(sb.NV.autoplayMuted, false);
  assert.equal(sb.toasts.length, 0);

  // 5) teardown 主动解绑：disarmUnmuteOnGesture 清掉已注册监听
  sb = makeSandbox();
  sb.setPlay(() => rejectNamed('NotAllowedError'));
  sb.playNativeVideo(null, true);
  await tick();
  assert.equal(sb.NV.unmuteBound, true);
  sb.disarmUnmuteOnGesture();
  assert.equal(sb.NV.unmuteBound, false);
  assert.equal(sb.document.listenerCount('click'), 0);
  assert.equal(sb.document.listenerCount('keydown'), 0);

  // 6) 同流快速二次起播：旧 play() 迟到的 NotAllowedError 必须被 playGen 拦截，不得静音新起播
  sb = makeSandbox();
  let rejectFirst;
  sb.setPlay(() => new Promise((_res, rej) => { rejectFirst = rej; }));
  sb.playNativeVideo(null, true);
  sb.setPlay(() => Promise.resolve());
  sb.playNativeVideo(null, true);
  const e6 = new Error('blocked'); e6.name = 'NotAllowedError';
  rejectFirst(e6);
  await tick();
  assert.equal(sb.videoEl.muted, false, '同流新起播后旧 play() 迟到拒绝不得误静音');
  assert.equal(sb.NV.autoplayMuted, false);
  assert.equal(sb.toasts.length, 0);
});

test('error-reporter.js 全局异常监听：去重防风暴、节流、脱敏、降级 fetch 与 Chromium 83 兼容', () => {
  const src = fs.readFileSync(path.join(WEB, 'error-reporter.js'), 'utf8');
  // Chromium 83 禁止语法静态守卫（可选链 / 空值合并 / replaceAll）
  assert.doesNotMatch(src, /\?\./, 'error-reporter.js 不得使用可选链 ?.（Chromium 83 不支持）');
  assert.doesNotMatch(src, /\?\?/, 'error-reporter.js 不得使用空值合并 ??（Chromium 83 不支持）');
  assert.doesNotMatch(src, /\.replaceAll\(/, 'error-reporter.js 不得使用 replaceAll（Chromium 83 不支持）');

  const listeners = {};
  const sent = [];
  let nowVal = 1700000000000;
  let beaconOk = true;

  class FakeBlob {
    constructor(parts) { this.text = parts.join(''); }
  }

  const sandbox = {
    Date,
    Object,
    String,
    Number,
    JSON,
    Blob: FakeBlob,
    location: { href: 'http://127.0.0.1:8765/?token=sample_secret_123456' },
    navigator: {
      sendBeacon(url, blob) {
        if (!beaconOk) return false;
        sent.push({ via: 'beacon', url, body: JSON.parse(blob.text) });
        return true;
      },
    },
    fetch(url, opt) {
      sent.push({ via: 'fetch', url, body: JSON.parse(opt.body) });
      return Promise.reject(new Error('offline'));
    },
    addEventListener(ev, fn) {
      (listeners[ev] = listeners[ev] || []).push(fn);
    },
  };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(src, sandbox, { filename: 'web/error-reporter.js' });

  assert.ok(sandbox.HFUTLiveBoot, '应暴露 window.HFUTLiveBoot 兼容对象');
  assert.ok(listeners.error && listeners.error.length === 1, '应挂载 window error 监听');
  assert.ok(listeners.unhandledrejection && listeners.unhandledrejection.length === 1, '应挂载 unhandledrejection 监听');

  // 使用可控时钟实例测试去重、节流与脱敏
  const repSent = [];
  const repWin = {
    Blob: FakeBlob,
    addEventListener() {},
  };
  const reporter = sandbox.HFUTErrorReporter.createReporter({
    window: repWin,
    navigator: {
      sendBeacon(url, blob) {
        if (!beaconOk) return false;
        repSent.push({ via: 'beacon', url, body: JSON.parse(blob.text) });
        return true;
      },
    },
    location: { href: 'http://127.0.0.1:8765/?sessionid=dummy_session_1234567890' },
    now: () => nowVal,
    fetch(url, opt) {
      repSent.push({ via: 'fetch', url, body: JSON.parse(opt.body) });
      return Promise.reject(new Error('network down'));
    },
  });

  // 1) 首条异常成功上报且脱敏
  const ok1 = reporter.report('error', {
    message: 'fail Bearer fake_token_abc12345',
    filename: 'http://127.0.0.1:8765/app.js?cookie=dummy_ck_999',
    lineno: 12,
    colno: 3,
  });
  assert.equal(ok1, true);
  assert.equal(repSent.length, 1);
  assert.equal(repSent[0].url, '/api/frontend/error');
  assert.equal(repSent[0].via, 'beacon');
  assert.ok(!JSON.stringify(repSent[0].body).includes('fake_token_abc12345'));
  assert.ok(!JSON.stringify(repSent[0].body).includes('dummy_session_1234567890'));
  assert.ok(!JSON.stringify(repSent[0].body).includes('dummy_ck_999'));

  // 2) 同指纹 30s 内重复异常被防风暴去重拦截
  const okDup = reporter.report('error', {
    message: 'fail Bearer fake_token_abc12345',
    filename: 'http://127.0.0.1:8765/app.js?cookie=dummy_ck_999',
    lineno: 12,
    colno: 3,
  });
  assert.equal(okDup, false);
  assert.equal(repSent.length, 1);

  // 3) 自身上报端点异常被忽略防死循环
  assert.equal(reporter.report('unhandledrejection', { reason: new Error('POST /api/frontend/error failed') }), false);

  // 4) sendBeacon 返回 false 时自动降级 fetch 且拒绝不抛错
  beaconOk = false;
  const okFetch = reporter.report('unhandledrejection', { reason: new Error('unique-err-fetch') });
  assert.equal(okFetch, true);
  assert.equal(repSent[repSent.length - 1].via, 'fetch');

  // 5) 60s 滑动窗口限流（总计最多 10 条）
  for (let i = 0; i < 20; i++) {
    reporter.report('error', { message: `storm-${i}`, lineno: i + 1 });
  }
  assert.equal(repSent.length, 10, '60 秒窗口内最多上报 10 条防风暴');

  // 6) 超过 60s 窗口后恢复上报
  nowVal += 61000;
  assert.equal(reporter.report('error', { message: 'after-window', lineno: 99 }), true);
  assert.equal(repSent.length, 11);

  // 7) JSON / 引号 / 转义引号 / Basic 认证 / 项目键名与截断边界脱敏覆盖
  const sanitize = sandbox.HFUTErrorReporter.sanitizeText;
  const redactCases = [
    ['{"token": "dummy_json_tok_111", "ok": true}', 'dummy_json_tok_111'],
    ['sessionid="dummy_quoted_sid_222"', 'dummy_quoted_sid_222'],
    ["'password': 'dummy_single_pwd_333'", 'dummy_single_pwd_333'],
    ['cookie: "sid=dummy_cookie_444"', 'dummy_cookie_444'],
    ['{\\"apiKey\\": \\"dummy_escaped_key_555\\"}', 'dummy_escaped_key_555'],
    ['Authorization: Basic dXNlcjpkdW1teV9wYXNzXzY2Ng==', 'dXNlcjpkdW1teV9wYXNzXzY2Ng=='],
    ['{"lessonToken": "dummy_ltok_777", "auth_token": "dummy_atok_888", "tgc": "dummy_tgc_999"}', 'dummy_ltok_777'],
    ['{"token": "dummy_unclosed_secret_12345', 'dummy_unclosed_secret_12345'],
    ['{\\"token\\": \\"dummy_escaped_unclosed_777', 'dummy_escaped_unclosed_777'],
    ['{"password": "abc\\"dummy_after_esc_666"}', 'dummy_after_esc_666'],
  ];
  for (const [raw, secret] of redactCases) {
    const out = sanitize(raw, 500);
    assert.ok(!out.includes(secret), `前端脱敏遗漏：${raw} -> ${out}`);
    assert.ok(out.includes('[REDACTED]'), `前端脱敏缺少标记：${raw} -> ${out}`);
  }
  const edgeTok = 'x'.repeat(970) + ' {"token": "dummy_boundary_secret_9876543210"}';
  assert.ok(!sanitize(edgeTok, 1000).includes('dummy_boundary_secret'), '跨截断边界 token 不得泄露');
  const edgeJwt = 'x'.repeat(955) + ' eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyX2lkIjoxMjM0NTZ9.dummySig123456';
  assert.ok(!sanitize(edgeJwt, 1000).includes('eyJ1c2VyX2lk'), '跨截断边界 JWT 不得泄露');

  // 8) sendBeacon 抛异常时也应降级走 fetch，不丢失上报
  const throwSent = [];
  const throwRep = sandbox.HFUTErrorReporter.createReporter({
    window: { Blob: FakeBlob, addEventListener() {} },
    navigator: { sendBeacon() { throw new Error('blocked'); } },
    location: { href: 'http://127.0.0.1:8765/' },
    now: () => nowVal,
    fetch(url, opt) {
      throwSent.push({ url, body: JSON.parse(opt.body) });
      return Promise.resolve({ ok: true });
    },
  });
  assert.equal(throwRep.report('error', { message: 'beacon-throws' }), true);
  assert.equal(throwSent.length, 1);
  assert.equal(throwSent[0].url, '/api/frontend/error');
});

test('AI 流式解析在 renderQuestions 重绘后保留已输出文本与禁用按钮，并正确展示预解析进度态', () => {
  const { api, getEl } = loadYktSandbox();
  api.setLesson('L_UX');
  api.Q_CACHE['L_UX'] = [
    { problemId: 'P_STREAM', typeName: '单选', problemType: 1, answered: false, closed: false, dt: 1000, limitSec: 60 },
    { problemId: 'P_PREP', typeName: '单选', problemType: 1, answered: false, closed: false, dt: 1000, limitSec: 60 },
    { problemId: 'P_QUEUE', typeName: '判断', problemType: 4, answered: false, closed: false, dt: 1000, limitSec: 60 },
  ];
  api.AI_BUSY['P_STREAM'] = true;
  api.AI_STREAM_TEXT['P_STREAM'] = '根据定义，先推导第一步…';
  api.AI_PREP_STATUS['P_PREP'] = 'preparing';
  api.AI_PREP_STATUS['P_QUEUE'] = 'queued';

  api.renderQuestions();
  const html = getEl('yktQStage').innerHTML;
  assert.match(html, /data-pid="P_STREAM"[\s\S]*?disabled>解析中…<\/button>/);
  assert.match(html, /data-ai-box="P_STREAM"[\s\S]*?q-ai-stream">根据定义，先推导第一步…<\/p>/);
  assert.match(html, /class="q-ai-box is-loading is-pregen" data-ai-box="P_PREP"[\s\S]*?后台预解析中…/);
  assert.match(html, /class="q-ai-box is-loading is-pregen" data-ai-box="P_QUEUE"[\s\S]*?排队预解析中…/);

  // 缓存命中后应覆盖预解析提示
  api.AI_CACHE['P_PREP'] = { suggested: 'B', explanation: '解析完成', model: 'deepseek-reasoner' };
  const resolved = api.aiBoxHtml('P_PREP', false, '', '单选');
  assert.match(resolved, /AI 建议：B/);
  assert.doesNotMatch(resolved, /后台预解析中/);

  // 切课/关弹层时 abortAiStreams 必须清空预解析状态，避免旧课残留驱动无限轮询
  api.AI_PREP_STATUS['P_STALE'] = 'queued';
  api.abortAiStreams();
  assert.equal(Object.keys(api.AI_PREP_STATUS).length, 0);
});

test('全局快捷键守卫、统一 HFUTToast、移动端灯箱手势、设置未保存提示与文案图标修正', () => {
  const appSrc = fs.readFileSync(path.join(WEB, 'app.js'), 'utf-8');
  const jwSrc = fs.readFileSync(path.join(WEB, 'jw.js'), 'utf-8');
  const yktSrc = fs.readFileSync(path.join(WEB, 'ykt.js'), 'utf-8');
  const pptSrc = fs.readFileSync(path.join(WEB, 'ppt.js'), 'utf-8');
  const mobSrc = fs.readFileSync(path.join(WEB, 'mobile.js'), 'utf-8');
  const htmlSrc = fs.readFileSync(path.join(WEB, 'index.html'), 'utf-8');

  // P0-2: 快捷键与 Esc 层级守卫
  assert.match(appSrc, /function hasActiveOverlayOrSubpage/);
  assert.match(jwSrc, /if \(e\.defaultPrevented\) \{ return; \}/);
  assert.match(jwSrc, /document\.querySelector\('\.backdrop\.open'\)/);
  assert.match(pptSrc, /hfutConfirmBackdrop[\s\S]*?diagBackdrop[\s\S]*?funReportBackdrop/);

  // P0-3: 统一 HFUTToast & 修复 mobile.js 错误类名
  assert.match(appSrc, /window\.HFUTToast\s*=\s*showGlobalToast/);
  assert.doesNotMatch(mobSrc, /is-out/);
  assert.match(mobSrc, /window\.HFUTToast/);

  // P1-5: 课件灯箱移动端触摸手势
  assert.match(yktSrc, /bindPresZoomTouch/);
  assert.match(yktSrc, /touchstart[\s\S]*?touchmove[\s\S]*?touchend/);

  // P2-7 & P2-8: AI 设置脏检查、过时文案修正、顶栏图标区分与桌面重跑引导入口
  assert.doesNotMatch(yktSrc, /设置 → 其他/);
  assert.match(yktSrc, /设置 → AI 与提醒/);
  assert.match(htmlSrc, /智谱 GLM（glm-z1-flash）/);
  assert.doesNotMatch(htmlSrc, /智谱 GLM（glm-4-flash）/);
  assert.match(pptSrc, /function isAiDirty\(\)/);
  assert.match(pptSrc, /AI 配置尚未保存/);
  assert.match(pptSrc, /function markAiSavedSnapshot\(\) \{\s*aiSavedSnapshot = readAiFormSnapshot\(\);\s*syncAiDirtyHint\(\);/);
  assert.match(pptSrc, /if \(force\) \{\s*aiSavedSnapshot = null;\s*syncAiDirtyHint\(\);/);
  assert.match(htmlSrc, /id="btnJw"[\s\S]*?<path d="M22 10L12 5 2 10l10 5 10-5z"/);
  assert.match(htmlSrc, /<div class="set-about-android">\s*<button[^>]*id="androidOpenAboutBtn"/);
  assert.match(pptSrc, /androidReplayOnboardingBtn/);

  // Chromium 83 兼容性防回退
  for (const src of [yktSrc, pptSrc, mobSrc, jwSrc]) {
    assert.doesNotMatch(src, /\?\?/);
    assert.doesNotMatch(src, /\?\./);
  }
});


