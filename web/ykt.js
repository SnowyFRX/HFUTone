/* ============================================================================
   HFUTone · 雨课堂一栏
   只做界面与调用：所有协议都在 web/server.py 的 /api/ykt/* 后面。
   ========================================================================== */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

  var state = { loggedIn: false, lessons: [], loaded: false, busy: false, error: '', user: {} };

  /* ------------------------------------------------------------------ 工具 */
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function api(path, body) {
    var opt = body === undefined ? {} : {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    };
    return fetch(path, opt).then(function (r) {
      return r.json().catch(function () { return { ok: false, error: 'HTTP ' + r.status }; });
    }, function (e) {
      return { ok: false, error: String(e && e.message || e) };
    });
  }

  function toast(msg, kind, id) {
    if (typeof window.HFUTToast === 'function') {
      return window.HFUTToast(msg, kind, id);
    }
    var wrap = $('toasts');
    if (!wrap) { console.log('[ykt]', msg); return null; }
    var el = id ? wrap.querySelector('[data-toast-id="' + id + '"]') : null;
    if (el) {
      el.className = 'toast' + (kind ? ' ' + kind : '');
      el.textContent = msg;
      if (el._hideTimer) { clearTimeout(el._hideTimer); el._hideTimer = 0; }
      if (el._rmTimer) { clearTimeout(el._rmTimer); el._rmTimer = 0; }
    } else {
      el = document.createElement('div');
      el.className = 'toast' + (kind ? ' ' + kind : '');
      el.textContent = msg;
      if (id) { el.setAttribute('data-toast-id', id); }
      wrap.appendChild(el);
    }
    el._hideTimer = setTimeout(function () {
      el._hideTimer = 0;
      el.classList.add('out');
      el._rmTimer = setTimeout(function () {
        el._rmTimer = 0;
        el.remove();
      }, 360);
    }, 2600);
    return el;
  }

  /* -------------------------------------------------------- 侧栏开合
     直播是底座，雨课堂是附加层：默认收起，需要时展开成右侧一栏。 */
  var sideOpen = false;
  var lastPending = 0;

  function setSide(open) {
    sideOpen = !!open;
    // 不再用 hidden 硬切：display:none 会把过渡一起掐掉。
    // 收起/展开交给 .is-open，CSS 那边做宽度/位移/透明度过渡。
    var el = $('viewYkt');
    el.classList.toggle('is-open', sideOpen);
    el.setAttribute('aria-hidden', sideOpen ? 'false' : 'true');
    $('btnYkt').setAttribute('aria-expanded', sideOpen ? 'true' : 'false');
    $('btnYkt').classList.toggle('is-on', sideOpen);
    if (sideOpen) {
      // 侧栏比窗口高的时候（雨课堂面板 + PPT 卡片）浏览器可能停在底部，
      // 顶上的「YUKETANG」被裁掉半行。打开时归零，等渲染完再确认一次。
      el.scrollTop = 0;
      refresh(false);
      requestAnimationFrame(function () { el.scrollTop = 0; });
    }
  }

  function toggleSide() {
    setSide(!sideOpen);
  }

  /* --------------------------------------------------------- 面板切换
     雨课堂 / 学习通 两个面板共用一块固定高度的区域，切的是 display 和
     选中态。高度写死在 CSS 里（--side-panel-h），所以下面的直播画面
     不会因为面板内容多少而改变大小。 */
  var PANELS = {
    ykt: { tab: 'tabYkt', panel: 'panelYkt' },
    cx: { tab: 'tabCx', panel: 'panelCx' }
  };

  function showPanel(which) {
    var want = PANELS[which] ? which : 'ykt';
    Object.keys(PANELS).forEach(function (k) {
      var on = k === want;
      var tab = $(PANELS[k].tab);
      var panel = $(PANELS[k].panel);
      if (tab) {
        tab.classList.toggle('is-on', on);
        tab.setAttribute('aria-selected', on ? 'true' : 'false');
        tab.setAttribute('tabindex', on ? '0' : '-1');
      }
      if (panel) { panel.hidden = !on; }
    });
    // 切过去的那块先滚到顶，别让人接着上一块的滚动位置
    var box = $('sidePanels');
    if (box) { box.scrollTop = 0; }
    // 切到哪一块就把哪一块刷一遍：学习通要真的扫（不是只读缓存），
    // 雨课堂走 lessons 缓存，开销小
    if (want === 'cx' && window.HFUTCx) {
      if (window.HFUTCx.activate) { window.HFUTCx.activate(); }
      else if (window.HFUTCx.refresh) { window.HFUTCx.refresh(); }
    } else if (want === 'ykt') {
      refresh(false);
    }
  }

  function wireTabs() {
    Object.keys(PANELS).forEach(function (k) {
      var tab = $(PANELS[k].tab);
      if (!tab) { return; }
      tab.addEventListener('click', function () { showPanel(k); });
      // 左右方向键在两个 tab 之间走，键盘用户不用 Tab 乱跳
      tab.addEventListener('keydown', function (e) {
        if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') { return; }
        e.preventDefault();
        var next = k === 'ykt' ? 'cx' : 'ykt';
        showPanel(next);
        var el = $(PANELS[next].tab);
        if (el) { el.focus(); }
      });
    });
  }

  /* ------------------------------------------------------------ 侧栏宽度
     桌面端 PPT 已迁至左侧宽屏主舞台，右侧栏专属「雨课堂 / 学习通 + 签到守护」，
     默认 460px，左右比例舒展，拖动分隔条可随时微调，双击复位。 */
  var SIDE_DEFAULT = 460, SIDE_MIN = 340;

  function sideWidth() {
    var v = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--side-w'));
    return v > 0 ? v : SIDE_DEFAULT;
  }

  function applySideWidth(px) {
    document.documentElement.style.setProperty('--side-w', Math.round(px) + 'px');
  }

  function wireSideGrip() {
    var grip = $('sideGrip');
    if (!grip) { return; }
    var drag = null;

    grip.addEventListener('pointerdown', function (e) {
      drag = { x: e.clientX, w: sideWidth() };
      document.body.classList.add('is-side-drag');
      try { grip.setPointerCapture(e.pointerId); } catch (err) { /* 拿不到就退化成普通拖动 */ }
      e.preventDefault();
    });

    grip.addEventListener('pointermove', function (e) {
      if (!drag) { return; }
      var max = Math.min(680, window.innerWidth * 0.48);   // 保留足够空间给左侧宽屏直播/PPT
      var want = drag.w - (e.clientX - drag.x);
      applySideWidth(Math.max(SIDE_MIN, Math.min(max, want)));
    });

    function stop() {
      if (!drag) { return; }
      drag = null;
      document.body.classList.remove('is-side-drag');
      try {
        localStorage.setItem('hfutone.side-w.v2', String(Math.round(sideWidth())));
      } catch (err) { /* 无痕模式存不了，不算错 */ }
    }
    grip.addEventListener('pointerup', stop);
    grip.addEventListener('pointercancel', stop);

    grip.addEventListener('dblclick', function () {
      applySideWidth(SIDE_DEFAULT);
      try { localStorage.removeItem('hfutone.side-w.v2'); } catch (err) { /* 忽略 */ }
    });

    var saved = 0;
    try { saved = parseFloat(localStorage.getItem('hfutone.side-w.v2') || '0'); } catch (err) { saved = 0; }
    if (saved >= SIDE_MIN) { applySideWidth(saved); }
  }

  /* ---------------------------------------------------------------- 渲染 */
  // 官方 App 扫码探测状态（来自 /api/autosign/state 的 yktProbe）：
  //   awaiting 里的课 = 正在每 15s/45s 轻探进班态
  //   blocked  里的课 = 已命中 51203，停掉截帧与 qr-code/verify
  var probeState = { awaiting: [], blocked: [], interval: 0 };

  function probeOf(lessonId) {
    var lid = String(lessonId || '');
    if (!lid) return null;
    if (probeState.blocked.indexOf(lid) >= 0) return 'blocked';
    if (probeState.awaiting.indexOf(lid) >= 0) return 'probing';
    return null;
  }

  function statusOf(row) {
    if (row.checkedAt) {
      // '服务器' 是 on-lesson 的 signinStatus 来的，比本地标记更权威
      var when = row.checkedAt === '服务器' ? '· 服务器记录' : row.checkedAt;
      return { text: '已签到 ' + when, cls: 'is-on' };
    }
    if (row._state) return row._state;
    var p = probeOf(row.lessonId);
    if (p === 'blocked') {
      var bsec = probeState.interval || 15;
      return { text: '待扫码 · 每 ' + bsec + 's 轻探 · 已跳过 51203', cls: 'is-warn' };
    }
    if (p === 'probing') {
      var sec = probeState.interval || 15;
      return { text: '待扫码 · 每 ' + sec + 's 轻探', cls: 'is-warn' };
    }
    if (row._needScan) {
      return { text: '待扫码 · 请用官方 App 扫码', cls: 'is-warn' };
    }
    return { text: '未签到', cls: 'is-off' };
  }

  function applyProbeState(pr) {
    var src = (pr && typeof pr === 'object') ? pr : {};
    var nextAwaiting = Array.isArray(src.awaiting) ? src.awaiting.map(String) : [];
    var nextBlocked = Array.isArray(src.blocked) ? src.blocked.map(String) : [];
    var nextInterval = Number(src.interval) || 0;
    var prevAwaiting = probeState.awaiting || [];
    var changed = nextInterval !== probeState.interval
      || nextAwaiting.join(',') !== prevAwaiting.join(',')
      || nextBlocked.join(',') !== probeState.blocked.join(',');
    probeState = {
      awaiting: nextAwaiting,
      blocked: nextBlocked,
      interval: nextInterval
    };
    if (changed) { render(); }
    // 如果之前在等扫码的课刚刚离开了 awaiting（后端 probe_joined 已确认签上），
    // 立刻 pull() 同步最新课程列表，自动变绿并收起放大扫码弹窗。
    var leftAwaiting = prevAwaiting.some(function (id) {
      return nextAwaiting.indexOf(id) < 0;
    });
    if (leftAwaiting) {
      pull();
    } else if (liveQrRow && liveQrRow.lessonId) {
      var rowNow = rowById(String(liveQrRow.lessonId));
      if (rowNow && rowNow.checkedAt) {
        closeLiveQr();
        toast('官方 App 扫码已同步，已自动接管课件', 'ok');
      }
    }
    return changed;
  }

  function refreshProbeState() {
    return api('/api/autosign/state').then(function (d) {
      applyProbeState(d && d.yktProbe);
    }).catch(function () { /* 静默：拿不到就按未签到显示 */ });
  }

  function render() {
    var box = $('yktLessons');
    var user = state.user || {};
    var who = (user.name || '').trim();
    var status, count;
    if (!state.loggedIn) {
      status = state.error || '未登录';
      count = '';
    } else if (state.error) {
      status = '加载失败：' + state.error;
      count = who;
    } else if (!state.loaded) {
      status = who ? who + ' · 正在加载…' : '正在加载…';
      count = user.school || '';
    } else {
      status = (who || '已登录') + ' · ' + (state.lessons.length ? state.lessons.length + ' 节在播' : '暂无在播');
      count = user.school || '';
    }
    $('yktStatus').textContent = status;
    $('yktDot').className = 'dot' + (state.loggedIn && !state.error ? ' ok' : (state.error ? ' err' : ''));
    $('yktCount').textContent = count;
    $('yktLogout').hidden = !state.loggedIn;
    if (accPrimary && (!!accPrimary.loggedIn !== !!state.loggedIn)) {
      loadAccounts();
    }

    // 身份标识：让「App 登录成功了」和「App 身份真的生效了」在界面上能分开看。
    // 之前两者混在一起，用户点了登录、看到绿色成功、退出弹层却什么也没变。
    var idEl = $('yktIdentity');
    if (idEl) {
      var isApp = (state.identity || 'web') === 'app';
      idEl.hidden = !state.loggedIn;
      idEl.textContent = isApp ? 'App 身份' : '浏览器身份';
      idEl.className = 'identity' + (isApp ? ' is-app' : '');
      idEl.title = isApp
        ? '当前用 App 体系凭据发请求，动态码考勤可免扫'
        : '当前用浏览器凭据发请求；动态码考勤需要 App 身份';
    }

    // 未签到红点：不打扰看直播，只在顶栏那个开关上点一下
    var pending = state.loggedIn
      ? state.lessons.filter(function (r) { return !r.checkedAt; }).length : 0;
    $('yktBadge').hidden = !pending;
    var yTab = $('yktTabCount');
    if (yTab) {
      yTab.textContent = String(pending);
      yTab.hidden = pending <= 0;
    }
    if (window.HFUTSyncUnread) { window.HFUTSyncUnread('ykt', pending); }
    if (pending && !lastPending) {
      toast('雨课堂：' + pending + ' 节课还没签到', 'warn');
    }
    lastPending = pending;
    $('yktCheckAll').disabled = !state.loggedIn || !state.lessons.length || state.busy;

    if (!state.loggedIn) {
      box.innerHTML = '<p class="ykt-empty">'
        + (state.error ? esc(state.error) + '，点【App 登录】重新登一下。'
                       : '还没登录。点【App 登录】用手机号/验证码登一次即可（手机号+密码也行）。')
        + '</p>';
      return;
    }
    if (!state.lessons.length) {
      box.innerHTML = '<p class="ykt-empty">当前没有进行中的课堂。上课后再点【刷新课程】。</p>';
      return;
    }
    var hasCamScan = !!(window.HFUTAndroid && window.HFUTAndroid.decodeQrFrame);
    box.innerHTML = state.lessons.map(function (row) {
      var st = statusOf(row);
      var p = probeOf(row.lessonId);
      var needQrHelp = !row.checkedAt && (p === 'probing' || p === 'blocked' || !!row._needScan);
      var camBtn = hasCamScan
        ? ('<button data-act="camscan" type="button" class="'
            + (needQrHelp ? 'is-qr-primary' : 'is-qr-cta') + '">'
            + (row.checkedAt ? '扫码帮签' : '扫码签到') + '</button>')
        : '';
      return '<div class="ykt-row" data-id="' + esc(row.lessonId) + '">'
        + '<div class="ykt-row-main">'
        + '<div class="ykt-row-name">' + esc(row.name || row.courseName || row.lessonId) + '</div>'
        + '<div class="ykt-row-meta">' + esc(row.lessonId)
        + (row.classroomName ? ' · ' + esc(row.classroomName) : '')
        + (row.teacher ? ' · ' + esc(row.teacher) : '') + '</div>'
        + '</div>'
        + '<span class="ykt-row-state ' + st.cls + '">' + esc(st.text) + '</span>'
        + '<div class="ykt-row-btns">'
        + (needQrHelp
            ? (hasCamScan
                ? (camBtn + '<button data-act="probenow" type="button">我已扫码</button>')
                : ('<button data-act="liveqr" type="button" class="is-qr-cta">放大扫码</button>'
                    + '<button data-act="probenow" type="button">我已扫码</button>'))
            : ('<button data-act="check" type="button"' + (row.checkedAt ? ' disabled' : '') + '>签到</button>'
                + camBtn))
        + '<button data-act="pres" type="button">看课件</button>'
        + '<button data-act="q" type="button">题目</button>'
        + (row.checkedAt === '服务器'
            ? '<button data-act="mark" type="button" disabled title="服务器已记录签到，取消本地标记也不会改服务器">服务器已签</button>'
            : '<button data-act="mark" type="button">' + (row.checkedAt ? '取消标记' : '标记已签') + '</button>')
        + '</div></div>';
    }).join('');
  }

  function rowById(id) {
    for (var i = 0; i < state.lessons.length; i++) {
      if (state.lessons[i].lessonId === id) return state.lessons[i];
    }
    return null;
  }

  /* -------------------------------------------------------------- 状态同步 */
  function pull() {
    return api('/api/ykt/state').then(function (d) {
      if (d && typeof d.loggedIn === 'boolean') {
        state.loggedIn = d.loggedIn;
        state.lessons = d.lessons || [];
        state.loaded = d.loaded;
        state.busy = d.busy;
        state.error = d.error || '';
        state.user = d.user || {};
        state.identity = d.identity || 'web';
        render();
        // 放大扫码弹窗打开期间，如果 pull 发现该课已签上，自动收起弹窗
        if (liveQrRow && liveQrRow.lessonId) {
          var curQrRow = rowById(liveQrRow.lessonId);
          if (curQrRow && curQrRow.checkedAt) {
            closeLiveQr();
            toast('官方 App 扫码已同步，已自动接管课件', 'ok');
          }
        }
        if (state.loggedIn && !(state.user.name || '').trim()) {
          // 登录态在、但还不知道是谁（例如上次没拉到）——补拉一次
          api('/api/ykt/profile').then(function (u) {
            if (u && u.user && u.user.name) { state.user = u.user; render(); }
          });
        }
      }
      return d;
    });
  }

  function refresh(force) {
    if (!state.loggedIn) { return pull(); }
    $('yktStatus').textContent = '正在拉取课程…';
    return api(force ? '/api/ykt/refresh' : '/api/ykt/lessons', {}).then(function (d) {
      if (d && d.error) { state.error = d.error; }
      return pull();
    });
  }

  /* --------------------------------------------------------------- 弹层 */
  function openBackdrop(id) { $(id).classList.add('open'); }
  function closeBackdrop(id) {
    if (id === 'yktQBackdrop') {
      abortAiStreams();
      stopQuestionPoll();
      TimerHub.stop('ykt.qtick');
      qTimer = null;
      Q_RENDER_PENDING = false;
    }
    if (id === 'yktPresBackdrop') { stopPresFollow(); }
    $(id).classList.remove('open');
  }

  /* --------------------------------------------------------------- 随堂题 */
  var qTimer = null, qLesson = '';
  /* 轮询：网关是一次性快照（hello 后立刻断开），老师中途发布/收题/延长
     这边都收不到。面板打开时每 15 秒重连拉一次，对比新旧快照给出提示。
     缓存必须挂在模块级（Q_CACHE / Q_SEEN / Q_LOADED），不能挂在 row 上：
     pull() 每 15 秒用新对象替换 state.lessons，挂在 row 上会导致每 15 秒
     丢失历史快照，把旧题误判为「老师发布了新题」。 */
  var Q_CACHE = {};   // lessonId -> items[]
  var Q_SEEN = {};    // lessonId -> { problemId: true }
  var Q_LOADED = {};  // lessonId -> boolean
  // 老师当前放映页（0-based，-1=未知）。来自 /api/ykt/questions 与 /api/ykt/pres
  // 的 currentIndex；用来显示「老师放映至第 N 页」并过滤已经讲过去的历史题。
  var Q_CURRENT = {};
  var qPollTimer = null;
  var qFetching = false;

  /* ------------------------------------------------------ 答题草稿本地持久化
     手动作答时 WebView 被系统回收、切后台回来、或误关弹层，输入内容会全丢。
     主观题尤其致命（大段推导）。这里按 problemId 实时存 localStorage，
     渲染时优先回填，提交成功后清除。

     存储形态：hfutone.draft.<problemId> = {t: 毫秒时间戳, v: 文本}
     清理：超过 DRAFT_TTL 的草稿在启动时清掉，避免 localStorage 无限膨胀。 */
  var DRAFT_KEY = 'hfutone.draft.';
  var DRAFT_TTL = 24 * 60 * 60 * 1000;   // 24 小时

  function draftGet(pid) {
    if (!pid) { return ''; }
    try {
      var raw = localStorage.getItem(DRAFT_KEY + pid);
      if (!raw) { return ''; }
      var o = JSON.parse(raw);
      if (!o || typeof o.v !== 'string') { return ''; }
      if (o.t && (Date.now() - o.t) > DRAFT_TTL) {
        localStorage.removeItem(DRAFT_KEY + pid);
        return '';
      }
      return o.v;
    } catch (e) { return ''; }
  }

  function draftSet(pid, val) {
    if (!pid) { return; }
    try {
      var v = String(val == null ? '' : val);
      if (!v) { draftDrop(pid); return; }
      localStorage.setItem(DRAFT_KEY + pid, JSON.stringify({ t: Date.now(), v: v }));
    } catch (e) { /* 隐私模式/配额满就当没有 */ }
  }

  function draftDrop(pid) {
    if (!pid) { return; }
    try { localStorage.removeItem(DRAFT_KEY + pid); } catch (e) { /* 忽略 */ }
  }

  /* 启动时清一遍过期草稿：localStorage 是长期存储，不清会越攒越多 */
  function draftGc() {
    try {
      var dead = [];
      for (var i = 0; i < localStorage.length; i++) {
        var k = localStorage.key(i);
        if (!k || k.indexOf(DRAFT_KEY) !== 0) { continue; }
        try {
          var o = JSON.parse(localStorage.getItem(k) || 'null');
          if (!o || !o.t || (Date.now() - o.t) > DRAFT_TTL) { dead.push(k); }
        } catch (e) { dead.push(k); }
      }
      dead.forEach(function (k) { localStorage.removeItem(k); });
    } catch (e) { /* 忽略 */ }
  }
  var Q_POLL_MS = 15000;
  // 课件弹层里同步「老师放映至第 N 页」的定时器（老师翻页后跟着走）
  var presTimer = null;

  function qSig(list) {
    return (list || []).map(function (q) {
      return [q.problemId, q.closed ? 1 : 0, q.answered ? 1 : 0, q.limitSec || 0, q.extendSec || 0].join(':');
    }).join('|');
  }

  function markSeen(lessonId, list) {
    if (!Q_SEEN[lessonId]) { Q_SEEN[lessonId] = {}; }
    (list || []).forEach(function (q) {
      if (q && q.problemId) { Q_SEEN[lessonId][String(q.problemId)] = true; }
    });
  }

  function leftText(q) {
    if (q.unlimited || !q.limitSec || !q.dt) return '不限时';
    var left = q.dt + q.limitSec + (q.extendSec || 0) - Math.floor(Date.now() / 1000);
    if (left <= 0) return '已超时';
    var m = Math.floor(left / 60), s = left % 60;
    return '剩 ' + (m ? m + ' 分 ' : '') + s + ' 秒';
  }

  var AI_CACHE = {}; // pid -> {suggested, explanation, model} 或 {error, kind, hint, retryable}
  var AI_CTRL = {};  // pid -> AbortController，切课/关弹层时取消在飞的流式请求

  function abortAiStreams() {
    Object.keys(AI_CTRL).forEach(function (pid) {
      try { AI_CTRL[pid].abort(); } catch (e) { /* 忽略 */ }
      delete AI_CTRL[pid];
      delete AI_STREAM_TEXT[pid];
    });
    Object.keys(AI_PREP_STATUS).forEach(function (pid) { delete AI_PREP_STATUS[pid]; });
    stopAiPrepPoll();
  }
  var AI_REQ = {};   // pid -> 最近一次请求参数，重试用
  var AI_BUSY = {};  // pid -> 请求进行中，防连点重复烧 token
  var AI_STREAM_TEXT = {}; // pid -> 流式输出中已收到的原文，防止轮询重绘洗白
  var AI_PREP_STATUS = {}; // pid -> 后台预生成状态 ('preparing' | 'queued')
  var AI_PREP_POLL = null;
  var AI_CACHE_KEY = 'hfutone-ykt-ai-cache';
  var AI_REQ_KEY = 'hfutone-ykt-ai-req';

  function aiLoadCache() {
    try {
      var raw = sessionStorage.getItem(AI_CACHE_KEY);
      if (!raw) { return; }
      var obj = JSON.parse(raw);
      if (obj && typeof obj === 'object' && !Array.isArray(obj)) { AI_CACHE = obj; }
    } catch (e) { /* sessionStorage 不可用就纯内存 */ }
  }

  function aiSaveCache() {
    try {
      var persist = {};
      var keys = Object.keys(AI_CACHE).filter(function (k) {
        return AI_CACHE[k] && !AI_CACHE[k].error;
      });
      if (keys.length > 120) {
        keys = keys.slice(keys.length - 120);
      }
      keys.forEach(function (k) { persist[k] = AI_CACHE[k]; });
      sessionStorage.setItem(AI_CACHE_KEY, JSON.stringify(persist));
    } catch (e) { /* 忽略配额与隐私模式报错 */ }
  }

  // 题干里出现这些词，或题干为空，才把课件图一起送进模型
  function aiIsImageQuestion(text) {
    var t = String(text || '').trim();
    if (!t) { return true; }
    return /如图|下图|上图|图中|见图|图所示|表格|图片|附图|图表/.test(t);
  }

  function aiLoadReq() {
    try {
      var raw = sessionStorage.getItem(AI_REQ_KEY);
      if (!raw) { return; }
      var obj = JSON.parse(raw);
      if (obj && typeof obj === 'object' && !Array.isArray(obj)) { AI_REQ = obj; }
    } catch (e) { /* 忽略 */ }
  }

  function aiSaveReq() {
    try { sessionStorage.setItem(AI_REQ_KEY, JSON.stringify(AI_REQ)); } catch (e) { /* 忽略 */ }
  }

  aiLoadCache();
  aiLoadReq();

  function findSlideForQuestion(slides, q) {
    if (!Array.isArray(slides) || !slides.length) { return null; }
    var pid = String((q && q.problemId) || '');
    if (pid) {
      for (var i = 0; i < slides.length; i++) {
        if (slides[i] && slides[i].problem && String(slides[i].problem.problemId || '') === pid) {
          return slides[i];
        }
      }
    }
    return (q && q.index >= 0 && q.index < slides.length) ? slides[q.index] : null;
  }

  function aiBoxHtml(pid, hasImg, slideIdx, typeName) {
    if (AI_BUSY[pid]) {
      return '<div class="q-ai-box is-loading" data-ai-box="' + esc(pid) + '">'
        + '<div class="q-ai-hd"><span class="q-ai-ans">AI 解析中…</span></div>'
        + '<p class="q-ai-text q-ai-stream">' + esc(AI_STREAM_TEXT[pid] || '') + '</p>'
        + '</div>';
    }
    var cached = AI_CACHE[pid];
    if (!cached) {
      var prep = AI_PREP_STATUS[pid];
      if (prep === 'preparing' || prep === 'queued') {
        var prepTitle = prep === 'preparing' ? '后台预解析中…' : '排队预解析中…';
        var prepBody = prep === 'preparing'
          ? 'AI 正在后台预生成本题解析，完成后自动展示；也可点上方「✦ AI 解析」立即查看流式输出。'
          : '本题已在后台预生成队列中，完成后自动展示；也可点上方「✦ AI 解析」优先解析。';
        return '<div class="q-ai-box is-loading is-pregen" data-ai-box="' + esc(pid) + '">'
          + '<div class="q-ai-hd"><span class="q-ai-ans">' + prepTitle + '</span>'
          + '<span class="q-ai-model">自动预生成</span></div>'
          + '<p class="q-ai-text">' + prepBody + '</p>'
          + '</div>';
      }
      return '<div class="q-ai-box" data-ai-box="' + esc(pid) + '" hidden></div>';
    }
    var extraAttrs = ' data-pid="' + esc(pid) + '"'
      + (slideIdx !== undefined && slideIdx !== '' && slideIdx !== null ? ' data-slide-idx="' + esc(slideIdx) + '"' : '')
      + ' data-type="' + esc(typeName || '随堂题') + '"';
    if (cached.error) {
      return '<div class="q-ai-box is-err" data-ai-box="' + esc(pid) + '">'
        + '<div class="q-ai-hd"><span class="q-ai-ans">AI 解析失败</span>'
        + (cached.kind ? '<span class="q-ai-model">' + esc(cached.kind) + '</span>' : '')
        + '</div>'
        + '<p class="q-ai-text">' + esc(cached.error) + '</p>'
        + (cached.hint ? '<p class="q-ai-hint">' + esc(cached.hint) + '</p>' : '')
        + '<div class="q-ai-acts">'
        + (cached.retryable !== false
          ? '<button type="button" class="q-ai-act" data-act="ai-retry"' + extraAttrs + '>重试</button>'
          : '')
        + '<button type="button" class="q-ai-act" data-act="ai-settings">去设置</button>'
        + '</div></div>';
    }
    var confMap = {
      high: { label: '高置信', cls: 'is-high' },
      medium: { label: '中置信', cls: 'is-mid' },
      low: { label: '低置信·建议复核', cls: 'is-low' }
    };
    var confInfo = cached.confidence && confMap[String(cached.confidence).toLowerCase()];
    var confHtml = confInfo
      ? '<span class="q-ai-conf ' + confInfo.cls + '">' + confInfo.label + '</span>'
      : '';
    return '<div class="q-ai-box" data-ai-box="' + esc(pid) + '">'
      + '<div class="q-ai-hd">'
      + (cached.suggested ? '<span class="q-ai-ans">AI 建议：' + esc(cached.suggested) + '</span>' : '<span class="q-ai-ans">AI 解析</span>')
      + confHtml
      + (cached.model ? '<span class="q-ai-model">' + esc(cached.model) + '</span>' : '')
      + '</div>'
      + '<p class="q-ai-text">' + esc(cached.explanation || '') + '</p>'
      + '<div class="q-ai-acts">'
      + '<button type="button" class="q-ai-act" data-act="ai-force"' + extraAttrs + '>重算</button>'
      + (hasImg ? '<button type="button" class="q-ai-act" data-act="ai-vision"' + extraAttrs + '>带图重算</button>' : '')
      + '</div>'
      + '</div>';
  }

  var AI_HYDRATE_TIMER = null;

  function stopAiPrepPoll() {
    if (AI_PREP_POLL) {
      clearTimeout(AI_PREP_POLL);
      AI_PREP_POLL = null;
    }
  }

  // 后端预生成/别处解析过的答案（含未发布预埋题），打开题目时直接取回来显示，避免重复调 AI
  function hydrateAiCache() {
    var bd = $('yktQBackdrop');
    if (!bd || !bd.classList.contains('open')) { stopAiPrepPoll(); return; }
    if (AI_HYDRATE_TIMER) { clearTimeout(AI_HYDRATE_TIMER); }
    AI_HYDRATE_TIMER = setTimeout(function () {
      AI_HYDRATE_TIMER = null;
      var slides = (PRES_CACHE[qLesson] || {}).slides || [];
      var seen = {};
      var items = [];
      (Q_CACHE[qLesson] || []).forEach(function (q) {
        var pid = String((q && q.problemId) || '');
        if (!pid || seen[pid]) { return; }
        seen[pid] = true;
        var slide = findSlideForQuestion(slides, q || {});
        var prob = slide && slide.problem ? slide.problem : null;
        items.push({
          problemId: pid,
          body: (prob && prob.body) || '',
          options: (prob && prob.options) || []
        });
      });
      // 同时覆盖课件里预埋的未发布题，命中后端预生成缓存后打开即看
      slides.forEach(function (s) {
        var prob = s && s.problem ? s.problem : null;
        var pid = String((prob && prob.problemId) || '');
        if (!pid || seen[pid]) { return; }
        seen[pid] = true;
        items.push({
          problemId: pid,
          body: (prob && prob.body) || '',
          options: (prob && prob.options) || []
        });
      });
      items = items.filter(function (it) {
        // 错误态也要重新拉：后端预生成成功后应覆盖之前的失败气泡
        return it.problemId
          && (!AI_CACHE[it.problemId] || AI_CACHE[it.problemId].error);
      });
      if (!items.length) { stopAiPrepPoll(); return; }
      api('/api/ai/cache', { items: items }).then(function (d) {
        if (!d || !d.ok) { return; }
        var hit = false;
        var answers = d.answers || {};
        Object.keys(answers).forEach(function (pid) {
          var a = answers[pid];
          if (a && a.suggested && (!AI_CACHE[pid] || AI_CACHE[pid].error)) {
            AI_CACHE[pid] = {
              suggested: a.suggested,
              explanation: a.explanation || '',
              model: a.model || '',
              confidence: a.confidence || ''
            };
            delete AI_PREP_STATUS[pid];
            hit = true;
          }
        });
        var prog = (d.progress && typeof d.progress === 'object') ? d.progress : {};
        var prepChanged = false;
        var itemPids = {};
        items.forEach(function (it) {
          var pid = it.problemId;
          itemPids[pid] = 1;
          var nextState = (!AI_CACHE[pid] && (prog[pid] === 'preparing' || prog[pid] === 'queued')) ? prog[pid] : '';
          var prevState = AI_PREP_STATUS[pid] || '';
          if (nextState !== prevState) {
            if (nextState) { AI_PREP_STATUS[pid] = nextState; }
            else { delete AI_PREP_STATUS[pid]; }
            prepChanged = true;
          }
        });
        // 清掉不属于当前题目列表的陈旧状态，避免旧课残留驱动无限轮询
        Object.keys(AI_PREP_STATUS).forEach(function (k) {
          if (!itemPids[k]) { delete AI_PREP_STATUS[k]; }
        });
        if (hit) { aiSaveCache(); }
        if (hit || prepChanged) { renderQuestions(); }
        stopAiPrepPoll();
        var hasPending = Object.keys(AI_PREP_STATUS).some(function (k) {
          return !!itemPids[k] && !!AI_PREP_STATUS[k];
        });
        if (hasPending && $('yktQBackdrop') && $('yktQBackdrop').classList.contains('open')) {
          AI_PREP_POLL = setTimeout(function () {
            AI_PREP_POLL = null;
            hydrateAiCache();
          }, 3500);
        }
      });
    }, 300);
  }

  function openAiSettings() {
    if ($('yktQBackdrop') && $('yktQBackdrop').classList.contains('open')) {
      closeBackdrop('yktQBackdrop');
      stopQuestionPoll();
      TimerHub.stop('ykt.qtick'); qTimer = null;
    }
    var ext = window.HFUTLivePpt;
    if (ext && typeof ext.openSettings === 'function') { ext.openSettings(); }
    if (typeof window.HFUTSetNav === 'function') {
      window.HFUTSetNav('ai', 'setAiGroup');
      return;
    }
    var tab = document.querySelector('.set-tab[data-pane="ai"]');
    if (tab && !tab.classList.contains('is-on')) { tab.click(); }
    var grp = document.getElementById('setAiGroup');
    if (grp) {
      grp.open = true;
      setTimeout(function () {
        try {
          grp.scrollIntoView({ block: 'center', behavior: 'smooth' });
        } catch (e) { grp.scrollIntoView(); }
      }, 80);
    }
  }

  function aiSetLoading(pid) {
    var box = document.querySelector('[data-ai-box="' + pid + '"]');
    if (!box) { return null; }
    box.hidden = false;
    box.className = 'q-ai-box is-loading';
    box.innerHTML = '<div class="q-ai-hd"><span class="q-ai-ans">AI 解析中…</span></div>'
      + '<p class="q-ai-text q-ai-stream">' + esc(AI_STREAM_TEXT[pid] || '') + '</p>';
    return box;
  }

  function aiApplyResult(pid, d) {
    delete AI_BUSY[pid];
    delete AI_STREAM_TEXT[pid];
    delete AI_PREP_STATUS[pid];
    if (d && d.ok) {
      AI_CACHE[pid] = {
        suggested: d.suggested || '',
        explanation: d.explanation || d.raw || '',
        model: d.model || '',
        confidence: d.confidence || ''
      };
    } else {
      AI_CACHE[pid] = {
        error: (d && d.error) || 'AI 解析失败，请先在「设置 → AI 与提醒」配置接口',
        kind: (d && d.kind) || '',
        hint: (d && d.hint) || '',
        retryable: !d || d.retryable !== false
      };
    }
    aiSaveCache();
    renderQuestions();
    if (d && d.ok && d.suggested) {
      var inp = document.querySelector('[data-in="' + pid + '"]');
      if (inp && !inp.value) { inp.value = d.suggested; }
    }
  }

  function aiAsk(pid, req, btn) {
    if (AI_BUSY[pid]) { return; }
    AI_BUSY[pid] = true;
    AI_STREAM_TEXT[pid] = '';
    AI_REQ[pid] = req;
    aiSaveReq();
    if (btn) { btn.disabled = true; btn.textContent = '解析中…'; }
    aiSetLoading(pid);
    var got = '';
    function onDelta(piece) {
      got += piece;
      AI_STREAM_TEXT[pid] = got;
      // 每次动态查询当前 DOM 节点，防止 15 秒轮询重绘后写入已脱离 DOM 的旧引用
      var curBox = document.querySelector('[data-ai-box="' + pid + '"]');
      var curStream = curBox && curBox.querySelector('.q-ai-stream');
      if (curStream) { curStream.textContent = got; }
    }
    function resetBtn() {
      if (btn) { btn.disabled = false; btn.textContent = '✦ AI 解析'; }
      var liveBtn = document.querySelector('[data-act="ai"][data-pid="' + pid + '"]');
      if (liveBtn) { liveBtn.disabled = false; liveBtn.textContent = '✦ AI 解析'; }
    }
    function fallback() {
      api('/api/ai/explain', req).then(function (d) {
        resetBtn();
        aiApplyResult(pid, d);
      }, function () {
        resetBtn();
        aiApplyResult(pid, { ok: false, error: '请求失败，请稍后重试' });
      });
    }
    aiStream(req, onDelta, pid).then(function (res) {
      if (res && res.__aborted) {
        // 切课/关弹层主动取消：不要再退回一次性请求，那会白调一次 AI
        delete AI_BUSY[pid];
        delete AI_STREAM_TEXT[pid];
        resetBtn();
        if ($('yktQBackdrop') && $('yktQBackdrop').classList.contains('open')) {
          renderQuestions();
        }
        return;
      }
      if (res && res.__error) { resetBtn(); aiApplyResult(pid, res.__error); return; }
      if (res && res.done) { resetBtn(); aiApplyResult(pid, res); return; }
      fallback();
    }, function () {
      fallback();
    });
  }

  function aiStream(req, onDelta, pid) {
    var ctrl = null;
    if (pid && typeof AbortController !== 'undefined') {
      ctrl = new AbortController();
      AI_CTRL[pid] = ctrl;
    }
    var opts = {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req)
    };
    if (ctrl) { opts.signal = ctrl.signal; }
    return fetch('/api/ai/explain_stream', opts).then(function (r) {
      var ct = (r.headers.get('Content-Type') || '');
      if (ct.indexOf('text/event-stream') < 0 || !r.body || !r.body.getReader) {
        return r.json().then(function (d) { return { __error: d }; },
          function () { return null; });
      }
      var reader = r.body.getReader();
      var dec = new TextDecoder('utf-8');
      var buf = '';
      var finalRes = null;
      function pump() {
        return reader.read().then(function (step) {
          if (step.done) { return finalRes || { done: false }; }
          buf = (buf + dec.decode(step.value, { stream: true })).replace(/\r\n/g, '\n');
          var idx;
          while ((idx = buf.indexOf('\n\n')) >= 0) {
            var evt = buf.slice(0, idx);
            buf = buf.slice(idx + 2);
            evt.split('\n').forEach(function (line) {
              if (line.indexOf('data:') !== 0) { return; }
              try {
                var obj = JSON.parse(line.slice(5).trim());
                if (obj.delta) { onDelta(String(obj.delta)); }
                if (obj.done) { finalRes = obj; }
              } catch (e) { /* 半行/非 JSON 忽略 */ }
            });
          }
          return pump();
        });
      }
      return pump();
    }).catch(function (e) {
      return { __aborted: !!(e && e.name === 'AbortError') };
    }).finally(function () {
      if (pid && AI_CTRL[pid] === ctrl) { delete AI_CTRL[pid]; }
    });
  }

  // 正在输入时不重绘：轮询每 15 秒来一次，直接 innerHTML 会丢焦点、光标
  // 跳到开头、折叠的题目收回、列表滚回顶部。这里挂起，等失焦再补一次。
  var Q_RENDER_PENDING = false;

  function renderQuestions() {
    var stageEl = $('yktQStage');
    var ae = document.activeElement;
    if (stageEl && ae && stageEl.contains(ae) && (ae.tagName === 'INPUT' || ae.tagName === 'TEXTAREA')) {
      Q_RENDER_PENDING = true;
      return;
    }
    Q_RENDER_PENDING = false;
    var items = Q_CACHE[qLesson] || [];
    var slides = (PRES_CACHE[qLesson] || {}).slides || [];
    var curIdx = (typeof Q_CURRENT[qLesson] === 'number') ? Q_CURRENT[qLesson] : -1;

    // 已作答状态以课件数据为准：presentation/fetch 里 problem.result 是服务端
    // 记的"我答过什么"。WS 的 timeline 快照常常不带这个字段，导致明明在网页版
    // 答过了，这边还显示"未作答"。同 problemId 时用课件那份覆盖。
    var answeredBySlide = {};
    slides.forEach(function (s) {
      var p = s && s.problem;
      if (!p) { return; }
      var pid = String(p.problemId || '');
      if (!pid) { return; }
      if (p.answered) {
        answeredBySlide[pid] = p.myResult;
      }
    });
    items.forEach(function (q) {
      var pid = String(q.problemId || '');
      if (answeredBySlide[pid] !== undefined && !q.answered) {
        q.answered = true;
        if (q.myResult === undefined) { q.myResult = answeredBySlide[pid]; }
      }
    });

    // 已发布的题（来自 WS timeline）**不按页过滤**。
    // 页号不能当时间线用：老师可以跳页、可以翻回去、也可以翻到第 30 页之后
    // 才发布挂在第 10 页的题 —— 用「页号 < 当前页」判历史会把这些真正需要
    // 作答的题误杀。要不要处理只由 closed / answered 决定（下面每张卡片自己判）。
    // 注意必须保留 Q_CACHE 里的**原始下标**：tickQuestions 按它找 [data-left]，
    // 直接 filter 会让下标整体前移、倒计时错位。
    var visible = items.map(function (q, idx) { return { q: q, i: idx }; });

    // 课件里预埋、还没发布的题：只摆出来给人看，不提前交（交了会被拒）。
    // 2026-12-17 恢复：这段在 bd16cc5（2026-12-10）被删掉了，理由是
    // 「老师可能永远不讲，提前列出来占屏」。但实际用起来，提前看到题、
    // 让 AI 先算一遍，比空白面板有用得多 —— 恢复，并明确标「未发布」。
    // 2026-12-17：补上「原始设计」里缺失的一环 —— 按老师当前放映页过滤。
    // 场景：这次上课老师直接从第 32 页开始讲，前 31 页的预埋题就不该出现。
    // 边界与后端 AI 预生成（autosign._prepare_from_presentation 的
    // `idx < cur - 1` 跳过）完全对齐：保留当前页及前一页，更早的收起来。
    // curIdx 为 -1（老师还没放映 / 页号未知）时不过滤，全量显示 ——
    // 页号一旦出现，过滤立即生效。
    var pending = slides.filter(function (s) {
      return s && s.problem && !s.problem.published
        && !items.some(function (q) {
          return String(q.problemId) === String(s.problem.problemId);
        })
        && !(curIdx >= 0 && Number(s.index) < curIdx - 1);
    });
    var pageNote = curIdx >= 0 ? ('老师放映至第 ' + (curIdx + 1) + ' 页 · ') : '';
    $('yktQCount').textContent = pageNote + (visible.length
      ? visible.length + ' 道' + (pending.length ? ' · 另有 ' + pending.length + ' 道未发布' : '')
      : (pending.length ? pending.length + ' 道未发布' : ''));
    if (!visible.length && !pending.length) {
      $('yktQStage').innerHTML = '<p class="pres-empty">这节课还没有题目。老师发了题再点 ↻ 拉一次。</p>';
      return;
    }

    function pageHtml(slide) {
      if (!slide || !slide.url) { return ''; }
      return '<img class="q-page" loading="lazy" data-i="' + slide.index + '"'
        + ' alt="课件第 ' + (slide.index + 1) + ' 页"'
        + ' src="/api/ykt/img?u=' + encodeURIComponent(slide.url) + '">';
    }
    function stemHtml(p, pid, interactive, ptype, pickedList) {
      if (!p) { return ''; }
      var out = p.body ? '<p class="q-stem">' + esc(p.body) + '</p>' : '';
      if (p.options && p.options.length) {
        if (interactive) {
          var aiRec = (AI_CACHE[pid] && AI_CACHE[pid].suggested) || '';
          var aiRecTrim = aiRec.trim().toUpperCase();
          var aiKeys = aiRec ? aiRecTrim.split(/[\s,，、]+/) : [];
          var aiBool = /^(正确|对|TRUE|T|✓|√)$/.test(aiRecTrim) ? 'T'
            : (/^(错误|错|FALSE|F|×|✗)$/.test(aiRecTrim) ? 'F' : '');
          // 高亮优先用本地草稿：点选后重渲染（轮询/切前台）不能把勾选丢了
          var draftVal = interactive ? draftGet(pid) : '';
          var pickSource = draftVal
            ? draftVal.split(/[,，、\s]+/)
            : (pickedList || []);
          var pickedKeys = pickSource.map(function (x) { return String(x || '').trim().toUpperCase(); });
          out += '<div class="q-opt-btns" data-opt-wrap="' + esc(pid) + '" data-ptype="' + (ptype || 1) + '">'
            + p.options.map(function (o) {
              var k = String(o.key || '').trim();
              var ku = k.toUpperCase();
              var valStr = String(o.value || '').trim();
              var isRec = aiKeys.indexOf(ku) >= 0
                || (aiBool === 'T' && /^(正确|对|true)/i.test(valStr))
                || (aiBool === 'F' && /^(错误|错|false)/i.test(valStr));
              var isPicked = pickedKeys.indexOf(ku) >= 0;
              return '<button type="button" class="q-opt-btn' + (isRec ? ' is-ai-rec' : '') + (isPicked ? ' is-picked' : '') + '"'
                + ' data-act="pick" data-pid="' + esc(pid) + '" data-key="' + esc(k) + '">'
                + '<b>' + esc(k) + '</b><span>' + esc(o.value || '') + '</span></button>';
            }).join('') + '</div>';
        } else {
          out += '<ul class="q-opts">' + p.options.map(function (o) {
            return '<li><b>' + esc(o.key || '') + '</b>' + esc(o.value || '') + '</li>';
          }).join('') + '</ul>';
        }
      }
      return out;
    }

    // 排序：待作答置顶，已作答/已收题折叠排在中间，未发布预埋题置底
    var enriched = visible.map(function (v) {
      var q = v.q;
      var slide = findSlideForQuestion(slides, q);
      var p = slide && slide.problem ? slide.problem : null;
      var isAnswered = !!(q.answered || (p && p.answered));
      var priority = (!isAnswered && !q.closed) ? 0 : 1;
      return { q: q, origIdx: v.i, slide: slide, p: p, isAnswered: isAnswered, priority: priority };
    });
    enriched.sort(function (a, b) {
      return (a.priority - b.priority) || (a.origIdx - b.origIdx);
    });

    var cards = enriched.map(function (entry) {
      var q = entry.q, i = entry.origIdx, slide = entry.slide, p = entry.p, isAnswered = entry.isAnswered;
      var hasImg = !!(slide && slide.url);
      var myResArr = (p && p.myResult) ? (Array.isArray(p.myResult) ? p.myResult : [String(p.myResult)]) : [];
      var myResStr = myResArr.join(',');
      var draftStr = draftGet(q.problemId);
      var pickedArr = draftStr ? draftStr.split(/[,，、\s]+/).filter(Boolean) : myResArr;
      var badge = q.closed ? '<span class="q-badge is-closed">已收题</span>'
        : (isAnswered ? '<span class="q-badge is-done">已作答' + (myResStr ? '（' + esc(myResStr) + '）' : '') + '</span>'
          : '<span class="q-badge">待作答</span>');
      var dead = leftText(q) === '已超时';
      var ph = q.problemType === 2 ? '多选：点选上方选项或输入 A,B'
        : q.problemType === 3 ? '填空：多个空用逗号分隔'
          : q.problemType === 5 ? '主观题文字答案'
            : '点选上方选项或输入 A / B / C / D';
      var canPick = !!(p && p.options && p.options.length && (q.problemType === 1 || q.problemType === 2 || q.problemType === 4));
      // 只有客观题（单选/多选/判断）才给提交入口；填空/主观只提供 AI 解析参考，
      // 连输入框都不给，避免用户白输一版再发现交不上去。
      var isObjective = (q.problemType === 1 || q.problemType === 2 || q.problemType === 4);
      var submitHtml = isObjective
        ? ('<div class="q-body">'
           + '<input type="text" data-in="' + esc(q.problemId) + '" placeholder="' + esc(ph) + '"'
           + ' value="' + esc(draftGet(q.problemId) || myResStr) + '">'
           + '<button type="button" data-act="send" data-pid="' + esc(q.problemId) + '"'
           + ' data-type="' + q.problemType + '">' + (isAnswered ? '重新提交' : '提交') + '</button>'
           + '</div>')
        : '<p class="q-note is-hint">此类题请在雨课堂官方客户端作答（这里只提供 AI 解析参考）</p>';
      var aiBusy = !!AI_BUSY[q.problemId];
      var headHtml = '<div class="q-head">'
        + '<span class="q-badge">' + esc(q.typeName) + '</span>'
        + badge
        + '<button type="button" class="q-ai-btn" data-act="ai" data-pid="' + esc(q.problemId) + '" data-type="' + esc(q.typeName) + '"'
        + (aiBusy ? ' disabled' : '') + '>' + (aiBusy ? '解析中…' : '✦ AI 解析') + '</button>'
        + '<span class="q-left" data-left="' + i + '">' + esc(leftText(q)) + '</span>'
        + '</div>';
      var bodyDetailHtml = pageHtml(slide)
        + stemHtml(p, q.problemId, canPick, q.problemType, pickedArr)
        + submitHtml
        + '<p class="q-note" data-note="' + esc(q.problemId) + '">'
        + (dead && isObjective ? '已超时：仍可提交——只要老师还没结束作答，服务端就还能收（有缓冲期）' : '') + '</p>';

      if (isAnswered) {
        var preview = (p && p.body) ? String(p.body).replace(/\s+/g, ' ').trim() : ('第 ' + (i + 1) + ' 题');
        return '<div class="q-card is-answered" data-pid="' + esc(q.problemId) + '">'
          + headHtml
          + aiBoxHtml(q.problemId, hasImg, '', q.typeName)
          + '<details class="q-fold">'
          + '<summary class="q-fold-sum">'
          + '<span class="q-fold-title">' + esc(preview) + '</span>'
          + '<span class="q-fold-act">展开选项</span>'
          + '</summary>'
          + '<div class="q-fold-body">' + bodyDetailHtml + '</div>'
          + '</details>'
          + '</div>';
      }

      return '<div class="q-card" data-pid="' + esc(q.problemId) + '">'
        + headHtml
        + pageHtml(slide)
        + stemHtml(p, q.problemId, canPick, q.problemType, pickedArr)
        + aiBoxHtml(q.problemId, hasImg, '', q.typeName)
        + submitHtml
        + '<p class="q-note" data-note="' + esc(q.problemId) + '">'
        + (dead && isObjective ? '已超时：仍可提交——只要老师还没结束作答，服务端就还能收（有缓冲期）' : '') + '</p>'
        + '</div>';
    }).join('');

    // 未发布的预埋题：置底、标「未发布」、只给 AI 解析不给提交
    var later = pending.map(function (s) {
      var pid = String((s.problem && s.problem.problemId) || ('slide_' + s.index));
      var pendBusy = !!AI_BUSY[pid];
      return '<div class="q-card is-pending" data-pid="' + esc(pid) + '">'
        + '<div class="q-head">'
        + '<span class="q-badge is-closed">未发布</span>'
        + '<button type="button" class="q-ai-btn" data-act="ai" data-pid="' + esc(pid)
        + '" data-slide-idx="' + s.index + '" data-type="随堂题"'
        + (pendBusy ? ' disabled' : '') + '>' + (pendBusy ? '解析中…' : '✦ AI 解析') + '</button>'
        + '<span class="q-left">课件第 ' + (s.index + 1) + ' 页</span>'
        + '</div>'
        + pageHtml(s)
        + stemHtml(s.problem, pid, false, 0)
        + aiBoxHtml(pid, !!(s && s.url), s.index, '随堂题')
        + '</div>';
    }).join('');

    // 重绘前记下滚动位置和展开的「已作答」卡片，画完恢复，
    // 避免列表跳回顶部、用户展开的内容自己收回去。
    var sheet = $('yktQBackdrop') ? $('yktQBackdrop').querySelector('.sheet') : null;
    var scrollTop = sheet ? sheet.scrollTop : 0;
    var openPids = [];
    if (stageEl) {
      stageEl.querySelectorAll('.q-card').forEach(function (card) {
        var d = card.querySelector('details');
        if (d && d.open && card.dataset && card.dataset.pid) {
          openPids.push(card.dataset.pid);
        }
      });
    }
    $('yktQStage').innerHTML = cards + later;
    if (sheet) { sheet.scrollTop = scrollTop; }
    if (stageEl) {
      openPids.forEach(function (pid) {
        var card = stageEl.querySelector('.q-card[data-pid="' + pid + '"]');
        if (card) {
          var d = card.querySelector('details');
          if (d) { d.open = true; }
        }
      });
    }
    tickQuestions();
    hydrateAiCache();
  }

  function tickQuestions() {
    var items = Q_CACHE[qLesson] || [];
    items.forEach(function (q, i) {
      var el = document.querySelector('[data-left="' + i + '"]');
      if (!el) return;
      var t = leftText(q);
      el.textContent = t;
      el.classList.toggle('is-urgent', t.indexOf('剩') === 0 && parseInt(t.replace(/\D/g, ''), 10) <= 60);
    });
  }

  /* ---------------------------------------------------- 本课题目缓存（localStorage）
     只存**最近这一节课**的题目列表：刷页面/重开弹层还能看见这节课做过的题，
     换到别的课（lessonId 不同）时不恢复，所以上次课的历史题不会串进来。
     12 小时自动过期，避免长期占空间。 */
  var Q_STORE_KEY = 'hfutone.ykt.qcache';

  function saveQCache(lessonId) {
    if (!lessonId) { return; }
    try {
      localStorage.setItem(Q_STORE_KEY, JSON.stringify({
        lessonId: lessonId, at: Date.now(), items: Q_CACHE[lessonId] || []
      }));
    } catch (e) { /* 配额满/隐私模式忽略 */ }
  }

  function loadQCache(lessonId) {
    if (!lessonId) { return []; }
    try {
      var o = JSON.parse(localStorage.getItem(Q_STORE_KEY) || 'null');
      if (!o || o.lessonId !== lessonId) { return []; }   // 不是同一节课，不恢复
      if (!o.at || (Date.now() - o.at) > 12 * 3600 * 1000) { return []; }
      return Array.isArray(o.items) ? o.items : [];
    } catch (e) { return []; }
  }

  /* 合并题目列表：**只增不删**。
     新快照里的题用新对象（状态最新）；旧列表里有的、新快照没返回的，原样保留
     —— 包括已收题的（显示「已收题」徽标）。服务端 timeline 是"当前活跃"快照，
     老师翻页后旧题可能不再下发；直接覆盖会让做过的题凭空消失。
     上一节课的题不会串进来：Q_CACHE 和 localStorage 都按 lessonId 隔离。 */
  function mergeQuestionLists(oldList, newList) {
    var out = [];
    var seen = {};
    var oldMap = {};
    (oldList || []).forEach(function (q) {
      var op = String((q && q.problemId) || '');
      if (op) { oldMap[op] = q; }
    });
    (newList || []).forEach(function (q) {
      var pid = String((q && q.problemId) || '');
      if (!pid) { return; }
      // 已作答是"只进不退"的：旧状态说答过、新快照说没答（后端课件缓存过期）
      // 时以答过为准，否则刚交完 15 秒轮询会把题翻回"未作答"。
      var old = oldMap[pid];
      if (old && old.answered && !q.answered) {
        q.answered = true;
        if (q.myResult === undefined && old.myResult !== undefined) {
          q.myResult = old.myResult;
        }
      }
      seen[pid] = true;
      out.push(q);
    });
    (oldList || []).forEach(function (q) {
      var pid = String((q && q.problemId) || '');
      if (!pid || seen[pid]) { return; }
      out.push(q);          // 已收题也保留，别丢
    });
    return out;
  }

  /* 对比两次快照：新题、收题、时限变化。返回要提示的文案（可为空）。 */
  function diffQuestions(lessonId, oldList, newList) {
    var old = {};
    (oldList || []).forEach(function (q) { old[String(q.problemId)] = q; });
    if (!Q_SEEN[lessonId]) { Q_SEEN[lessonId] = {}; }
    var seen = Q_SEEN[lessonId];
    var added = 0, closed = [], changed = 0;
    (newList || []).forEach(function (q) {
      var pid = String(q.problemId);
      var was = old[pid];
      if (!was) {
        if (!seen[pid]) { added += 1; }
        seen[pid] = true;
        return;
      }
      seen[pid] = true;
      var wasClosed = !!was.closed, nowClosed = !!q.closed;
      if (!wasClosed && nowClosed) { closed.push(q.typeName || '题目'); }
      if (was.limitSec !== q.limitSec || was.extendSec !== q.extendSec) { changed += 1; }
    });
    var msgs = [];
    if (added) { msgs.push('老师发布了 ' + added + ' 道新题'); }
    if (closed.length) { msgs.push('已收题：' + closed.slice(0, 3).join('、')); }
    if (!added && !closed.length && changed) { msgs.push('题目时限有变化'); }
    return msgs.join('；');
  }

  function stopQuestionPoll() {
    TimerHub.stop('ykt.qpoll');
    qPollTimer = null;
    stopAiPrepPoll();
  }

  function pollQuestions(lessonId) {
    stopQuestionPoll();          // 幂等：重复调用不会叠定时器
    qPollTimer = TimerHub.every('ykt.qpoll', Q_POLL_MS, function () {
      if (!$('yktQBackdrop').classList.contains('open')) { stopQuestionPoll(); return; }
      if (qFetching) { return; }               // 上一次还没回来，别叠请求
      qFetching = true;
      api('/api/ykt/questions?lesson=' + encodeURIComponent(lessonId)
          + '&wait=6').then(function (d) {
        qFetching = false;
        if (!d || !d.ok) { return; }           // 失败静默，下一轮再试
        var after = d.items || [];
        var before = Q_CACHE[lessonId] || [];
        // 老师翻页只更新页码，**不早退**：下面照常走合并、落盘、diff，
        // 否则会跳过新题提示，也绕开「只增不删」的统一入口。
        var pageChanged = false;
        if (typeof d.currentIndex === 'number' && d.currentIndex >= 0
            && d.currentIndex !== Q_CURRENT[lessonId]) {
          Q_CURRENT[lessonId] = d.currentIndex;
          pageChanged = true;
        }
        // 首次快照尚未落盘时，仅写入基线不弹「新题」提示。
        // 也要合并：openQuestions 可能刚从 localStorage 恢复了这节课的题。
        if (!Q_LOADED[lessonId]) {
          Q_CACHE[lessonId] = mergeQuestionLists(before, after);
          saveQCache(lessonId);
          markSeen(lessonId, Q_CACHE[lessonId]);
          Q_LOADED[lessonId] = true;
          if (qLesson === lessonId) { renderQuestions(); }
          return;
        }
        // 偶发网关空快照不覆盖已有缓存，防止下一轮误报新题
        if (!after.length && before.length) { return; }
        var merged = mergeQuestionLists(before, after);
        var note = diffQuestions(lessonId, before, after);
        var changed = qSig(before) !== qSig(merged);
        Q_CACHE[lessonId] = merged;
        saveQCache(lessonId);
        if ((changed || pageChanged) && qLesson === lessonId) { renderQuestions(); }
        if (note) { toast('随堂题更新：' + note, 'ok'); }
      }, function () { qFetching = false; });
    });
  }

  function loadQuestions(lessonId) {
    qLesson = lessonId;
    qFetching = true;
    $('yktQStage').innerHTML = '<p class="pres-empty">正在连网关拉题目（最多十几秒）…</p>';
    $('yktQCount').textContent = '';
    api('/api/ykt/questions?lesson=' + encodeURIComponent(lessonId)).then(function (d) {
      qFetching = false;
      if (!d || !d.ok) {
        $('yktQStage').innerHTML = '<p class="pres-empty">' + esc((d && d.error) || '拉取失败') + '</p>';
        return;
      }
      var items = d.items || [];
      // 刷新也不能把已出现、未收题的题刷没
      Q_CACHE[lessonId] = mergeQuestionLists(Q_CACHE[lessonId] || [], items);
      saveQCache(lessonId);
      items = Q_CACHE[lessonId];
      if (typeof d.currentIndex === 'number' && d.currentIndex >= 0) {
        Q_CURRENT[lessonId] = d.currentIndex;
      }
      markSeen(lessonId, items);
      Q_LOADED[lessonId] = true;
      renderQuestions();
    }, function () { qFetching = false; });
  }

  function openQuestions(row) {
    // 恢复本课上次的题目列表（不同 lessonId 不恢复 → 上次课的题不会出现）
    var restored = loadQCache(row.lessonId);
    if (restored.length) {
      Q_CACHE[row.lessonId] = mergeQuestionLists(restored, Q_CACHE[row.lessonId] || []);
    }
    openBackdrop('yktQBackdrop');
    $('yktQTitle').textContent = (row.courseName || row.name || '课堂') + ' · 随堂题';
    $('yktQTitle').title = (row.name || row.courseName || '课堂') + ' · 随堂题';
    stopQuestionPoll();
    if (qLesson && qLesson !== row.lessonId) { abortAiStreams(); }
    qFetching = false;
    TimerHub.stop('ykt.qtick'); qTimer = null;
    qTimer = TimerHub.every('ykt.qtick', 1000, function () {
      if (!$('yktQBackdrop').classList.contains('open')) return;
      tickQuestions();
    }, { pauseOffline: false });

    // 题干在课件页里（老师插入习题时连同 body/options 一起下发，未发布也有）。
    // 先把课件拉下来，题目卡片才能带上题干和那一页的图。
    function render() {
      PRES.slides = (PRES_CACHE[row.lessonId] || {}).slides || [];  // 点题图放大时用这一份
      if (Q_LOADED[row.lessonId]) {
        qLesson = row.lessonId;
        renderQuestions();
      } else {
        loadQuestions(row.lessonId);
      }
    }
    if (PRES_CACHE[row.lessonId]) { render(); pollQuestions(row.lessonId); return; }
    $('yktQStage').innerHTML = '<p class="pres-empty">正在拉课件页（题干在上面）…</p>';
    api('/api/ykt/pres?lesson=' + encodeURIComponent(row.lessonId)).then(function (d) {
      PRES_CACHE[row.lessonId] = { slides: (d && d.ok && d.slides) || [], title: (d && d.title) || '' };
      render();
      pollQuestions(row.lessonId);
    }, function () { PRES_CACHE[row.lessonId] = { slides: [], title: '' }; render();
                     pollQuestions(row.lessonId); });
  }

  /* --------------------------------------------------------------- 课件 */
  function openPres(row, force) {
    presRow = row;
    openBackdrop('yktPresBackdrop');
    $('yktPresTitle').textContent = (row.courseName || row.name || '课堂课件');
    $('yktPresTitle').title = row.name || row.courseName || '';

    // 课件页在一次课堂里是静态的（图片地址不会变），重复点「看课件」不该再拉一遍。
    // 缓存必须按 lessonId 存在模块级，不能挂在 row 上：pull() 每 15 秒用服务端
    // 返回的新对象整个替换 state.lessons，挂在 row 上的字段下一轮就没了。
    var cached = PRES_CACHE[row.lessonId];
    if (!force && cached && cached.slides && cached.slides.length) {
      renderPres(row, cached);
      return;
    }

    $('yktPresCount').textContent = '正在拉取…';
    $('yktPresStage').innerHTML = '<p class="pres-empty">正在拉取课件…</p>';
    api('/api/ykt/pres?lesson=' + encodeURIComponent(row.lessonId)).then(function (d) {
      if (!d || !d.ok) {
        $('yktPresStage').innerHTML = '<p class="pres-empty">' + esc((d && d.error) || '拉取失败') + '</p>';
        $('yktPresCount').textContent = '';
        return;
      }
      PRES_CACHE[row.lessonId] = { slides: d.slides || [], title: d.title || '' };
      if (typeof d.currentIndex === 'number' && d.currentIndex >= 0) {
        Q_CURRENT[row.lessonId] = d.currentIndex;
      }
      renderPres(row, d);
      startPresFollow(row.lessonId);
    });
  }

  /* 课件弹层期间每 20 秒同步一次放映页。老师翻页后「老师放映至第 N 页」
     要跟着变，不能只在打开时读一次。只改计数行文本，不重绘整个课件
     （innerHTML 重绘会让正在看的页闪一下）。 */
  function startPresFollow(lessonId) {
    TimerHub.stop('ykt.pres'); presTimer = null;
    presTimer = TimerHub.every('ykt.pres', 20000, function () {
      if (!$('yktPresBackdrop').classList.contains('open')) {
        stopPresFollow();
        return;
      }
      api('/api/ykt/questions?lesson=' + encodeURIComponent(lessonId) + '&wait=5')
        .then(function (d) {
          if (!d || !d.ok) { return; }
          // -1 表示"没拿到"，不能拼出「第 0 页」
          if (typeof d.currentIndex !== 'number' || d.currentIndex < 0) { return; }
          // 异步回来时可能已经切课/关弹层：确认还是同一课、弹层还开着
          if (!presRow || String(presRow.lessonId) !== String(lessonId)) { return; }
          if (!$('yktPresBackdrop').classList.contains('open')) { return; }
          if (d.currentIndex === Q_CURRENT[lessonId]) { return; }
          Q_CURRENT[lessonId] = d.currentIndex;
          var slides = (PRES_CACHE[lessonId] || {}).slides || [];
          var withQ = slides.filter(function (x) { return x && x.problem; }).length;
          $('yktPresCount').textContent = slides.length + ' 页'
            + ' · 老师放映至第 ' + (d.currentIndex + 1) + ' 页'
            + (withQ ? ' · 含 ' + withQ + ' 道随堂题' : '');
        }, function () { /* 失败静默，下一轮再试 */ });
    });
  }

  function stopPresFollow() {
    TimerHub.stop('ykt.pres'); presTimer = null;
  }

  function renderPres(row, d) {
      $('yktPresTitle').textContent = d.title || row.courseName || row.name || '课堂课件';
      $('yktPresTitle').title = row.name || d.title || '';
      var slides = d.slides || [];
      // 课件里预埋的随堂题：老师还没翻到那页、也还没点发布，服务端已经把题干
      // 和选项一起返回了。这里只做个角标提示，不提前替用户答题（发了没解锁的题
      // 交上去会被拒）。
      var withQ = slides.filter(function (s) { return s && s.problem; }).length;
      var cur = (typeof d.currentIndex === 'number') ? d.currentIndex
                : (typeof Q_CURRENT[row.lessonId] === 'number' ? Q_CURRENT[row.lessonId] : -1);
      $('yktPresCount').textContent = slides.length + ' 页'
        + (cur >= 0 ? ' · 老师放映至第 ' + (cur + 1) + ' 页' : '')
        + (withQ ? ' · 含 ' + withQ + ' 道随堂题' : '');
      if (!slides.length) {
        $('yktPresStage').innerHTML = '<p class="pres-empty">这份课件没有可显示的页</p>';
        return;
      }
      $('yktPresStage').innerHTML = slides.map(function (s, i) {
        var src = s.url ? '/api/ykt/img?u=' + encodeURIComponent(s.url) : '';
        var q = s.problem
          ? '<span class="pres-q" title="' + esc((s.problem.body || '').slice(0, 60))
            + (s.problem.published ? '' : '（还没发布）') + '">题</span>'
          : '';
        if (!src) { return '<p class="pres-empty">第 ' + (i + 1) + ' 页没有图片' + q + '</p>'; }
        return '<div class="pres-cell"><img loading="lazy" data-i="' + i + '" alt="第 '
          + (i + 1) + ' 页" src="' + src + '">' + q + '</div>';
      }).join('');
      PRES.slides = slides;
  }

  /* ------------------------------------------------ 课件单页放大
     缩略图只有 240px 宽，1080p 的 PPT 缩到那个尺寸字全是糊的。
     点一页进单页大图，←/→ 翻页，Esc 或点空白退出。 */
  var PRES = { slides: [], at: 0 };
  var PRES_CACHE = {};        // lessonId -> {slides, title}，课件页是静态的
  var presRow = null;              // 当前课件弹层属于哪个课堂，↻ 要用
  var PZ_VIEW = { scale: 1, tx: 0, ty: 0 };
  var pzSuppressClickUntil = 0;

  function pzSrc(s) {
    return s && s.url ? '/api/ykt/img?u=' + encodeURIComponent(s.url) : '';
  }

  function pzClampPan() {
    var img = $('yktPzImg');
    if (!img || PZ_VIEW.scale <= 1) {
      PZ_VIEW.tx = 0;
      PZ_VIEW.ty = 0;
      return;
    }
    var baseW = img.offsetWidth || (img.clientWidth || 0);
    var baseH = img.offsetHeight || (img.clientHeight || 0);
    var maxX = Math.max(0, (baseW * (PZ_VIEW.scale - 1)) / 2 + 24);
    var maxY = Math.max(0, (baseH * (PZ_VIEW.scale - 1)) / 2 + 24);
    if (PZ_VIEW.tx > maxX) { PZ_VIEW.tx = maxX; }
    if (PZ_VIEW.tx < -maxX) { PZ_VIEW.tx = -maxX; }
    if (PZ_VIEW.ty > maxY) { PZ_VIEW.ty = maxY; }
    if (PZ_VIEW.ty < -maxY) { PZ_VIEW.ty = -maxY; }
  }

  function pzApplyTransform(animate) {
    var img = $('yktPzImg');
    if (!img || !img.style) { return; }
    img.style.transition = animate ? 'transform 160ms ease-out' : 'none';
    if (PZ_VIEW.scale === 1 && PZ_VIEW.tx === 0 && PZ_VIEW.ty === 0) {
      img.style.transform = '';
      return;
    }
    img.style.transform = 'translate3d(' + PZ_VIEW.tx.toFixed(1) + 'px,'
      + PZ_VIEW.ty.toFixed(1) + 'px,0) scale(' + PZ_VIEW.scale.toFixed(3) + ')';
  }

  function pzResetZoom(animate) {
    PZ_VIEW.scale = 1;
    PZ_VIEW.tx = 0;
    PZ_VIEW.ty = 0;
    pzApplyTransform(!!animate);
  }

  function pzShow(i) {
    var box = $('yktPresZoom');
    var img = $('yktPzImg');
    if (!box || !img || !PRES.slides.length) { return; }
    var n = PRES.slides.length;
    PRES.at = ((i % n) + n) % n;              // 循环翻页
    var src = pzSrc(PRES.slides[PRES.at]);
    if (!src) { return; }
    pzResetZoom(false);
    img.src = src;
    img.alt = '第 ' + (PRES.at + 1) + ' 页';
    var c = $('yktPzCounter');
    if (c) { c.textContent = (PRES.at + 1) + ' / ' + n; }
    box.hidden = false;
  }

  function pzHide() {
    pzResetZoom(false);
    var box = $('yktPresZoom');
    if (box) { box.hidden = true; }
  }

  function pzOpen() {
    var box = $('yktPresZoom');
    return !!box && !box.hidden;
  }

  /* --------------------------------------------------------------- 事件 */
  function bind() {
    // 鼠标点完按钮就主动失焦：Chromium 会给聚焦元素画一圈系统强调色焦点环，
    // 这台机器强调色是橙黄，点在哪个按钮上就在哪个按钮外面留一圈框。
    // 只对指针点击生效（e.detail > 0），键盘 Enter 触发时 detail 是 0，焦点照旧留着。
    document.addEventListener('click', function (e) {
      if (!e.detail) return;
      var btn = e.target.closest ? e.target.closest('button, summary') : null;
      if (btn && btn.blur) btn.blur();
    }, true);

    // 答题草稿：输入即存（input 事件覆盖键入/粘贴/语音输入），
    // 用事件委托挂在题目舞台容器上，重渲染后依然生效。
    document.addEventListener('input', function (e) {
      var inp = e.target;
      if (!inp || !inp.dataset || !inp.dataset.in) { return; }
      draftSet(inp.dataset.in, inp.value);
    }, true);
    // 启动时清一次过期草稿
    draftGc();

    // 输入框失焦后，把被挂起的重绘补上（见 renderQuestions 开头的焦点保护）。
    // 必须留足 280ms 延迟：手机端手指按下「提交」或选项按钮时，focusout 先于
    // click 触发，若用 0ms 会瞬间重建 DOM 把即将触发的 click 吞掉。
    var qBlurTimer = 0;
    document.addEventListener('focusout', function (e) {
      if (!Q_RENDER_PENDING) { return; }
      if (!e.target || !e.target.dataset || !e.target.dataset.in) { return; }
      if (qBlurTimer) { clearTimeout(qBlurTimer); }
      qBlurTimer = setTimeout(function () {
        qBlurTimer = 0;
        if (!Q_RENDER_PENDING) { return; }
        if (!$('yktQBackdrop') || !$('yktQBackdrop').classList.contains('open')) {
          Q_RENDER_PENDING = false;
          return;
        }
        renderQuestions();
        if (qLesson) { saveQCache(qLesson); }
      }, 280);
    }, true);

    $('btnYkt').addEventListener('click', toggleSide);


    $('yktRefreshBtn').addEventListener('click', function () { refresh(true); });

    /* ------------------------------------------------ App 登录（方案 A）
       用 App 身份登录一次即可：这套凭据既走 App 接口（动态码考勤免扫），
       也走网页接口（实测 on-lesson 两种头都 200）。
       两种登录方式，短信那条是两步（发码 / 登录），每步各过一次人机验证：
         kind=1  手机号/邮箱 + 密码
         kind=3  手机号 + 短信验证码（POST /api/v3/user/code/send 发码） */
    var appTimer = null;
    var appKind = 1;
    var appCodeTimer = null;

    function appShowForm() {
      if ($('yktAppForm')) { $('yktAppForm').hidden = false; }
      if ($('yktAppStage')) { $('yktAppStage').hidden = true; }
      if ($('yktAppFrame')) { $('yktAppFrame').src = 'about:blank'; }
      appSyncMode();
    }

    function appStopPoll() {
      TimerHub.stop('ykt.applogin'); appTimer = null;
    }

    /* ------------------------------------------------ 发送验证码按钮的状态
       原来这个按钮点完就只是 disabled 一下再 enabled 回来，人根本看不出
       码到底发没发出去 —— 尤其验证是在 iframe 里做的，主表单那一侧一点动静
       都没有，只能靠猜。改成三态：发送中 / 已发送 + 倒计时 / 重新发送。 */
    function appCodeReset(label) {
      if (appCodeTimer) { clearInterval(appCodeTimer); appCodeTimer = null; }
      var b = $('yktAppSendCode');
      if (!b) { return; }
      b.disabled = false;
      b.classList.remove('is-sent');
      b.textContent = label || '发送验证码';
    }

    function appCodeCountdown(sec) {
      if (appCodeTimer) { clearInterval(appCodeTimer); appCodeTimer = null; }
      var b = $('yktAppSendCode');
      if (!b) { return; }
      var left = sec || 60;
      b.classList.add('is-sent');
      b.disabled = true;
      b.textContent = '已发送 ' + left + 's';
      appCodeTimer = setInterval(function () {
        left -= 1;
        if (left <= 0) { appCodeReset('重新发送'); return; }
        b.textContent = '已发送 ' + left + 's';
      }, 1000);
    }

    function appMsg(text, cls) {
      var m = $('yktAppMsg');
      if (!m) { return; }
      m.textContent = text || '';
      // err-line 是尺寸与位置的基础类，修饰类只能追加；直接覆盖会把
      // min-height / 字号一起丢掉，提示行变成一行没样式的裸文本
      m.className = 'err-line' + (cls ? ' ' + cls : '');
    }

    /* 统一的「回到表单」。任何终态（发码成功 / 失败 / 取消）都走这里，
       免得人被关在验证页里：上一次 404 被 .then 吞掉之后，界面就停在那儿
       一动不动，看起来像验证按钮根本没生效。 */
    function appBackToForm(text, cls) {
      appStopPoll();
      appShowForm();
      if (text) { appMsg(text, cls || ''); }
    }

    /* 验证页发来的进度通知（见 yktapplogin.captcha_html 里的 notify）。
       轮询是 900ms 一次，这一步让它看起来是"立刻返回"。 */
    window.addEventListener('message', function (ev) {
      var d = ev.data;
      if (!d || d.src !== 'hfutone-ykt-captcha') { return; }
      var fr = $('yktAppFrame');
      if (fr && fr.contentWindow && ev.source && ev.source !== fr.contentWindow) { return; }
      var msg = $('yktAppStageMsg');
      if (d.phase === 'submitting') {
        if (msg) { msg.className = 'err-line'; msg.textContent = '验证通过，正在提交…'; }
      } else if (d.phase === 'sent') {
        appBackToForm('验证码已发送，填进来再点「去验证并登录」');
        appCodeCountdown(60);
        if ($('yktAppCode')) { $('yktAppCode').focus(); }
      } else if (d.phase === 'ok') {
        // 真正的收尾交给轮询（它还要刷新课表、关弹层），这里只先把话说清楚
        if (msg) {
          msg.className = 'app-result is-ok';
          msg.textContent = '✅ App 身份可用' + (d.name ? '：' + d.name : '');
        }
      } else if (d.phase === 'fail') {
        appBackToForm('❌ ' + (d.error || '人机验证没走完'), 'is-err');
      } else if (d.phase === 'closed' || d.phase === 'cancelled') {
        appStopPoll();
        appShowForm();
      }
    });

    /* 切换「密码 / 验证码 / 微信扫码」时同步字段与分段控件的选中态 */
    var appTargetAccountId = '';
    var appCreateHelper = false;
    var qrLoginToken = '';
    var qrLoginPolling = false;

    function qrStopPoll() {
      TimerHub.stop('ykt.qrlogin');
      qrLoginPolling = false;
    }

    function qrResetBox(msg) {
      var img = $('yktAppQrImg');
      var ld = $('yktAppQrLoading');
      var st = $('yktAppQrStatus');
      if (img) { img.hidden = true; img.removeAttribute('src'); }
      if (ld) { ld.hidden = false; ld.textContent = msg || '正在获取二维码…'; }
      if (st) { st.textContent = msg || '请使用微信扫一扫登录长江雨课堂'; }
    }

    function qrStartLogin() {
      qrStopPoll();
      qrLoginToken = '';
      qrResetBox('正在获取二维码…');
      var remark = ($('yktAppRemark') && $('yktAppRemark').value || '').trim();
      api('/api/ykt/qrlogin/start', {
        accountId: appTargetAccountId,
        createHelper: appCreateHelper,
        remark: remark
      }).then(function (d) {
        if (!d || !d.ok || !d.token) {
          qrResetBox((d && d.error) || '获取二维码失败，请点刷新重试');
          return;
        }
        qrLoginToken = d.token;
        var img = $('yktAppQrImg');
        var ld = $('yktAppQrLoading');
        var st = $('yktAppQrStatus');
        var src = d.qrImage || '';
        if (src && !/^data:|^https?:\/\//i.test(src)) {
          src = 'data:image/png;base64,' + src;
        }
        if (img && src) {
          img.src = src;
          img.hidden = false;
          if (ld) { ld.hidden = true; }
        } else if (ld) {
          ld.hidden = false;
          ld.textContent = '二维码图片缺失，请刷新重试';
        }
        if (st) { st.textContent = '请使用微信扫一扫登录长江雨课堂'; }
        qrPollLoop();
      }).catch(function (e) {
        qrResetBox('获取二维码失败：' + (e && e.message ? e.message : e));
      });
    }

    function qrPollLoop() {
      qrStopPoll();
      TimerHub.every('ykt.qrlogin', 1600, function () {
        var bd = $('yktAppBackdrop');
        if (bd && !bd.classList.contains('open')) {
          qrStopPoll();
          qrLoginToken = '';
          return;
        }
        if (qrLoginPolling || !qrLoginToken) { return; }
        qrLoginPolling = true;
        var liveRemark = ($('yktAppRemark') && $('yktAppRemark').value || '').trim();
        api('/api/ykt/qrlogin/poll', { token: qrLoginToken, remark: liveRemark }).then(function (d) {
          qrLoginPolling = false;
          if (!d) { return; }
          var st = d.status || '';
          var el = $('yktAppQrStatus');
          if (st === 'confirmed') {
            qrStopPoll();
            qrLoginToken = '';
            var who = (d.user && d.user.name) || '';
            if (el) { el.textContent = '✅ 扫码登录成功' + (who ? '：' + who : ''); }
            toast((d.isHelper ? '已添加帮签账号' : '雨课堂扫码登录成功') + (who ? '：' + who : ''), 'ok');
            setTimeout(function () {
              closeBackdrop('yktAppBackdrop');
              appShowForm();
              loadAccounts();
              if (!d.isHelper) { pull().then(function () { refresh(true); }); }
            }, 900);
          } else if (st === 'expired') {
            qrStopPoll();
            qrLoginToken = '';
            if (el) { el.textContent = d.message || '二维码已过期，请点击「刷新二维码」'; }
          } else if (st === 'fail') {
            qrStopPoll();
            qrLoginToken = '';
            if (el) { el.textContent = '❌ ' + (d.message || '扫码登录失败'); }
            toast(d.message || '扫码登录失败', 'warn');
          } else if (d.message && el) {
            el.textContent = d.message;
          }
        }).catch(function () {
          qrLoginPolling = false;
        });
      });
    }

    function appSyncMode() {
      var isQr = String(appKind) === 'qr';
      var sms = appKind === 3;
      if ($('yktAppCredFields')) { $('yktAppCredFields').hidden = isQr; }
      if ($('yktAppQrBox')) { $('yktAppQrBox').hidden = !isQr; }
      if ($('yktAppGo')) { $('yktAppGo').hidden = isQr; }
      if ($('yktAppPwdField')) { $('yktAppPwdField').hidden = isQr || sms; }
      if ($('yktAppCodeField')) { $('yktAppCodeField').hidden = isQr || !sms; }
      if ($('yktAppAccount')) {
        $('yktAppAccount').placeholder = sms ? '11 位手机号' : '13800138000 / 邮箱';
      }
      if ($('yktAppAccountLabel')) {
        $('yktAppAccountLabel').textContent = sms ? '手机号' : '手机号 / 邮箱';
      }
      var seg = $('yktAppMode');
      if (seg) {
        var btns = seg.querySelectorAll('button[data-kind]');
        for (var i = 0; i < btns.length; i++) {
          var b = btns[i];
          var on = String(b.getAttribute('data-kind')) === String(appKind);
          if (on) { b.classList.add('on'); } else { b.classList.remove('on'); }
          b.setAttribute('aria-selected', on ? 'true' : 'false');
        }
      }
      if (window.HFUTMotion && window.HFUTMotion.syncTracks) {
        requestAnimationFrame(function () { window.HFUTMotion.syncTracks(false); });
      }
      if (isQr) {
        qrStartLogin();
      } else {
        qrStopPoll();
        if (qrLoginToken) {
          qrLoginToken = '';
          api('/api/ykt/qrlogin/cancel', {});
        }
      }
    }

    window._yktOpenLogin = function (opts) {
      opts = opts || {};
      appTargetAccountId = String(opts.accountId || '').trim();
      appCreateHelper = !!opts.createHelper;
      var isHelper = !!(appCreateHelper || appTargetAccountId);
      appStopPoll();
      qrStopPoll();
      appKind = opts.defaultKind || 1;
      appShowForm();
      appMsg('');
      appCodeReset('发送验证码');
      if ($('yktAppTitle')) {
        $('yktAppTitle').textContent = appCreateHelper
          ? '添加帮签室友账号'
          : (appTargetAccountId
              ? ('重新登录 · ' + (opts.name || '室友账号'))
              : '雨课堂登录');
      }
      if ($('yktAppLead')) {
        $('yktAppLead').textContent = isHelper
          ? '独立保存该室友的凭据与设备 UUID，绝不影响你的主账号。动态码帮签推荐用密码/短信 App 登录。'
          : 'App 身份登录一次，14 天内免重登；也支持微信扫码快捷登录。';
      }
      if ($('yktAppRemarkField')) {
        $('yktAppRemarkField').hidden = !appCreateHelper;
      }
      if ($('yktAppRemark')) {
        $('yktAppRemark').value = opts.remark || '';
      }
      if ($('yktAppAccount')) { $('yktAppAccount').value = ''; }
      if ($('yktAppPassword')) { $('yktAppPassword').value = ''; }
      if ($('yktAppCode')) { $('yktAppCode').value = ''; }
      appSyncMode();
      openBackdrop('yktAppBackdrop');
      if (appKind !== 'qr' && $('yktAppAccount')) {
        $('yktAppAccount').focus();
      }
    };

    function appOpenStage(page) {
      if ($('yktAppForm')) { $('yktAppForm').hidden = true; }
      if ($('yktAppStage')) { $('yktAppStage').hidden = false; }
      if ($('yktAppStageMsg')) {
        $('yktAppStageMsg').className = 'err-line';
        $('yktAppStageMsg').textContent = '请在下面完成人机验证';
      }
      if ($('yktAppFrame')) { $('yktAppFrame').src = page || '/api/ykt/applogin/page'; }
      appPoll();
    }

    function appPoll() {
      appStopPoll();
      appTimer = TimerHub.every('ykt.applogin', 900, function () {
        var msg = $('yktAppStageMsg');
        api('/api/ykt/applogin/state').then(function (d) {
          if (!d) { return; }
          var st = d.state || '';
          if (st === 'waiting') {
            if (msg && msg.className !== 'app-result') {
              msg.className = 'err-line';
              msg.textContent = '请在下面完成人机验证';
            }
            return;
          }
          if (st === 'sending' || st === 'verifying') {
            if (msg) { msg.className = 'err-line'; msg.textContent = d.message || '正在处理…'; }
            return;
          }
          if (st === 'sent') {
            // 短信第一步完成：人机验证用掉了，回表单填验证码
            appBackToForm('验证码已发送，填进来再点「去验证并登录」');
            appCodeCountdown(60);
            if ($('yktAppCode')) { $('yktAppCode').focus(); }
            return;
          }
          if (st === 'ok') {
            appStopPoll();
            var who = (d.user && d.user.name) || '';
            var isHelper = !!d.isHelper;
            if (msg) {
              msg.className = 'app-result is-ok';
              msg.textContent = isHelper
                ? ('✅ 帮签账号已就绪' + (who ? '：' + who : '') + '\n已加入设置里的帮签账号池，主账号保持不变。')
                : ('✅ App 身份可用' + (who ? '：' + who : '') + '\n动态二维码考勤不用再扫码了；雨课堂面板右上角会显示「App 身份」。');
            }
            toast((isHelper ? '帮签账号已就绪' : '雨课堂 App 身份已生效') + (who ? '：' + who : ''), 'ok');
            setTimeout(function () {
              closeBackdrop('yktAppBackdrop');
              appShowForm();
              loadAccounts();
              if (!isHelper) { pull().then(function () { refresh(true); }); }
            }, isHelper ? 1200 : 1800);
            return;
          }
          if (st === 'fail') {
            var ver = d.verify || {};
            var name = (d.user && d.user.name) || '';
            var text;
            if (name && ver && ver.ok === false && ver.note) {
              // 登录成功但身份不可用 —— 最容易被误读成「什么也没变」的情况
              text = '⚠️ 账号登录成功（' + name + '），但 App 身份不可用：'
                + (ver.note || '')
                + (ver.code ? '（code=' + ver.code + '）' : '')
                + '；雨课堂仍按浏览器身份工作，签到照旧。';
            } else {
              text = '❌ ' + (d.message || '登录失败');
            }
            toast(text, 'err');
            appBackToForm(text, 'is-err');
            return;
          }
          /* st === 'idle'：什么都没开始，保持现状 */
        }).catch(function () {
          // 端点异常绝不能静默：上一次就是这里 404 被吞，验证完页面一动不动
          if (msg && msg.className !== 'app-result') {
            msg.className = 'err-line';
            msg.textContent = '读不到登录状态，点「返回重填」重试';
          }
        });
      });
    }

    if ($('yktAppMode')) {
      $('yktAppMode').addEventListener('click', function (ev) {
        var t = ev.target && ev.target.closest ? ev.target.closest('button[data-kind]') : ev.target;
        var k = t && t.getAttribute ? t.getAttribute('data-kind') : '';
        if (!k) { return; }
        appKind = (k === 'qr') ? 'qr' : (parseInt(k, 10) === 3 ? 3 : 1);
        appMsg('');
        appCodeReset('发送验证码');
        appSyncMode();
      });
    }

    if ($('yktAppQrRefresh')) {
      $('yktAppQrRefresh').addEventListener('click', function () {
        qrStartLogin();
      });
    }

    if ($('yktAppSendCode')) {
      $('yktAppSendCode').addEventListener('click', function () {
        var phone = ($('yktAppAccount') && $('yktAppAccount').value || '').trim();
        if (!/^1\d{10}$/.test(phone)) {
          appMsg('先填 11 位手机号');
          return;
        }
        var b = $('yktAppSendCode');
        b.disabled = true;
        b.classList.remove('is-sent');
        b.textContent = '发送中…';
        appMsg('正在打开人机验证…');
        var remark = ($('yktAppRemark') && $('yktAppRemark').value || '').trim();
        api('/api/ykt/applogin/sendsms', {
          phone: phone,
          accountId: appTargetAccountId,
          createHelper: appCreateHelper,
          remark: remark
        }).then(function (d) {
          if (!d || !d.ok) {
            appCodeReset('重新发送');
            appMsg((d && d.error) || '发送失败');
            return;
          }
          appMsg('');
          appOpenStage(d.page);
        }).catch(function (e) {
          appCodeReset('重新发送');
          appMsg('打不开人机验证：' + (e && e.message ? e.message : e));
        });
      });
    }

    if ($('yktAppBtn')) {
      $('yktAppBtn').addEventListener('click', function () {
        if (window._yktOpenLogin) { window._yktOpenLogin({}); }
      });
    }

    if ($('yktAppCancel')) {
      $('yktAppCancel').addEventListener('click', function () {
        appStopPoll();
        qrStopPoll();
        api('/api/ykt/applogin/cancel', {});
        api('/api/ykt/qrlogin/cancel', {});
        appCodeReset('发送验证码');
        appMsg('');
        closeBackdrop('yktAppBackdrop');
        appShowForm();
      });
    }

    if ($('yktAppBack')) {
      $('yktAppBack').addEventListener('click', function () {
        // 返回重填：会话作废，避免残留的 stage 把下一次验证带到错误的分支
        appStopPoll();
        api('/api/ykt/applogin/cancel', {});
        appCodeReset($('yktAppSendCode') && $('yktAppSendCode').classList.contains('is-sent')
          ? '重新发送' : '发送验证码');
        appShowForm();
      });
    }

    if ($('yktAppGo')) {
      $('yktAppGo').addEventListener('click', function () {
        var acc = ($('yktAppAccount') && $('yktAppAccount').value || '').trim();
        var secret = appKind === 3
          ? ($('yktAppCode') && $('yktAppCode').value || '').trim()
          : ($('yktAppPassword') && $('yktAppPassword').value || '');
        if (!acc || !secret) {
          appMsg(appKind === 3 ? '手机号和验证码都要填' : '账号和密码都要填');
          return;
        }
        $('yktAppGo').disabled = true;
        appMsg('正在准备人机验证…');
        var remark = ($('yktAppRemark') && $('yktAppRemark').value || '').trim();
        api('/api/ykt/applogin/start', {
          account: acc,
          password: secret,
          kind: appKind,
          accountId: appTargetAccountId,
          createHelper: appCreateHelper,
          remark: remark
        }).then(function (d) {
          $('yktAppGo').disabled = false;
          if (!d || !d.ok) {
            appMsg((d && d.error) || '启动失败');
            return;
          }
          appMsg('');
          appOpenStage(d.page);
        }).catch(function (e) {
          $('yktAppGo').disabled = false;
          appMsg('启动失败：' + (e && e.message ? e.message : e));
        });
      });
    }
    $('yktLogout').addEventListener('click', function () {
      api('/api/ykt/logout', {}).then(function (r) {
        if (r && r.primary) {
          accPrimary = r.primary;
          renderAccounts();
        }
        pull();
        loadAccounts();
      });
    });

    $('yktCheckAll').addEventListener('click', function () {
      var items = state.lessons.filter(function (r) { return !r.checkedAt; })
        .map(function (r) {
          return { lessonId: r.lessonId, classroomId: r.classroomId, name: r.name,
                   signinStatus: r.signinStatus || 0 };
        });
      if (!items.length) { toast('没有需要签到的课堂'); return; }
      state.busy = true;
      render();
      $('yktStatus').textContent = '正在签到 ' + items.length + ' 节…';
      api('/api/ykt/checkin_all', { items: items }).then(function (d) {
        state.busy = false;
        if (!d || !d.ok) {
          toast('签到失败：' + (d && d.error || '未知'));
          render();
          return;
        }
        var res = d.results || [];
        var ok = res.filter(function (r) { return r.status === 'checked' || r.status === 'already'; }).length;
        var joined = res.filter(function (r) { return r.status === 'joined'; }).length;
        var bad = res.filter(function (r) { return !r.ok; });
        res.forEach(function (r) {
          var row = rowById(r.lessonId);
          if (!row) return;
          if (r.status === 'joined') {
            // 进班成功但考勤里还没有签到记录：保持"未签到"，红点不灭
            row.checkedAt = '';
            row._state = { text: '已进班 · 待签到', cls: 'is-warn' };
          } else if (r.ok) {
            row.checkedAt = '刚刚';
            delete row._state;
            delete row._needScan;
          } else if (r.status === 'need_scan') {
            row._needScan = true;
            delete row._state;
          } else {
            var badText = r.status === 'need_location' ? '需位置签到' : (r.detail || '失败');
            row._state = { text: badText, cls: 'is-warn' };
          }
        });
        state.lessons = d.lessons || state.lessons;
        render();
        if (res.some(function (r) { return r && r.status === 'need_scan'; })) {
          refreshProbeState();
        }
        toast('签到完成：成功 ' + ok
              + (joined ? '，已进班待签到 ' + joined : '')
              + (bad.length ? '，失败 ' + bad.length : ''), bad.length ? 'warn' : 'ok');
      });
    });

    $('yktLessons').addEventListener('click', function (e) {
      var btn = e.target.closest('button[data-act]');
      if (!btn) return;
      var row = rowById(btn.closest('.ykt-row').dataset.id);
      if (!row) return;
      var act = btn.dataset.act;
      if (act === 'check') {
        btn.disabled = true;
        btn.textContent = '签…';
        api('/api/ykt/checkin', {
          lessonId: row.lessonId, classroomId: row.classroomId, name: row.name,
          signinStatus: row.signinStatus || 0
        }).then(function (d) {
          btn.textContent = '签到';
          if (d && d.status === 'joined') {
            // 只是进了班，老师还没发签到——别显示成已签到
            row.checkedAt = '';
            row._state = { text: '已进班 · 待签到', cls: 'is-warn' };
            toast((row.name || '') + ' 已进班，老师还没发起签到', 'warn');
          } else if (d && d.ok) {
            row.checkedAt = '刚刚';
            delete row._state;
            delete row._needScan;
            toast((row.name || '') + ' 已签到', 'ok');
          } else if (d && d.status === 'need_scan') {
            row._needScan = true;
            delete row._state;
            refreshProbeState();
            toast('动态码课堂：可点「放大扫码」用官方 App 扫，扫完点「我已扫码」', 'warn');
          } else {
            row._state = {
              text: (d && d.status === 'need_location') ? '需位置签到' : ((d && d.detail) || '失败'),
              cls: 'is-warn'
            };
            toast('签到失败：' + ((d && d.detail) || (d && d.error) || '未知'), 'warn');
          }
          render();
        });
      } else if (act === 'camscan') {
        openScanModeSheet(row);
      } else if (act === 'liveqr') {
        openLiveQr(row);
      } else if (act === 'probenow') {
        probeNowFor(row, btn);
      } else if (act === 'pres') {
        openPres(row);
      } else if (act === 'q') {
        openQuestions(row);
      } else if (act === 'mark') {
        api('/api/ykt/mark', { lessonId: row.lessonId, on: !row.checkedAt }).then(function () {
          row.checkedAt = row.checkedAt ? '' : '手动';
          render();
        });
      }
    });

    $('yktPresClose').addEventListener('click', function () {
      pzHide();
      stopPresFollow();
      closeBackdrop('yktPresBackdrop');
    });

    $('yktPresReload').addEventListener('click', function () {
      if (presRow) { openPres(presRow, true); }
    });

    // 点缩略图 → 单页大图
    $('yktPresStage').addEventListener('click', function (e) {
      var img = e.target.closest ? e.target.closest('img[data-i]') : null;
      if (!img) { return; }
      pzShow(Number(img.dataset.i) || 0);
    });
    $('yktPzClose').addEventListener('click', pzHide);
    $('yktPzPrev').addEventListener('click', function () { pzShow(PRES.at - 1); });
    $('yktPzNext').addEventListener('click', function () { pzShow(PRES.at + 1); });
    // 点图外空白处退出（点图本身不退出，方便放大细看）
    $('yktPresZoom').addEventListener('click', function (e) {
      if (Date.now() < pzSuppressClickUntil) { return; }
      if (e.target === this) { pzHide(); }
    });

    // 移动端单页大图手势：左右滑动翻页、双指捏合缩放、放大后单指拖动、双击放大/复原
    (function bindPresZoomTouch() {
      var zoomBox = $('yktPresZoom');
      var zoomImg = $('yktPzImg');
      if (!zoomBox || !zoomImg) { return; }
      var mode = '';
      var x0 = 0, y0 = 0, tx0 = 0, ty0 = 0;
      var lastX = 0, lastY = 0;
      var dist0 = 1, scale0 = 1, mx0 = 0, my0 = 0;
      var lastTapAt = 0, lastTapX = 0, lastTapY = 0;

      function touchDist(t1, t2) {
        var dx = t2.clientX - t1.clientX;
        var dy = t2.clientY - t1.clientY;
        return Math.sqrt(dx * dx + dy * dy) || 1;
      }

      zoomBox.addEventListener('touchstart', function (e) {
        if (!e.touches || !e.touches.length) { return; }
        if (e.target && e.target.closest && e.target.closest('button')) { return; }
        if (e.touches.length >= 2) {
          mode = 'pinch';
          dist0 = touchDist(e.touches[0], e.touches[1]);
          scale0 = PZ_VIEW.scale;
          mx0 = (e.touches[0].clientX + e.touches[1].clientX) / 2;
          my0 = (e.touches[0].clientY + e.touches[1].clientY) / 2;
          tx0 = PZ_VIEW.tx;
          ty0 = PZ_VIEW.ty;
          lastTapAt = 0;
          return;
        }
        var t = e.touches[0];
        x0 = lastX = t.clientX;
        y0 = lastY = t.clientY;
        tx0 = PZ_VIEW.tx;
        ty0 = PZ_VIEW.ty;
        mode = PZ_VIEW.scale > 1.02 ? 'pan' : 'swipe';
      }, { passive: true });

      zoomBox.addEventListener('touchmove', function (e) {
        if (!mode || !e.touches || !e.touches.length) { return; }
        if (mode === 'pinch' && e.touches.length >= 2) {
          e.preventDefault();
          var d = touchDist(e.touches[0], e.touches[1]);
          var nextScale = Math.max(1, Math.min(4, scale0 * (d / dist0)));
          var mx = (e.touches[0].clientX + e.touches[1].clientX) / 2;
          var my = (e.touches[0].clientY + e.touches[1].clientY) / 2;
          PZ_VIEW.scale = nextScale;
          PZ_VIEW.tx = tx0 + (mx - mx0);
          PZ_VIEW.ty = ty0 + (my - my0);
          pzClampPan();
          pzApplyTransform(false);
          return;
        }
        if (e.touches.length !== 1) { return; }
        var t = e.touches[0];
        lastX = t.clientX;
        lastY = t.clientY;
        var dx = lastX - x0;
        var dy = lastY - y0;
        if (mode === 'pan') {
          e.preventDefault();
          PZ_VIEW.tx = tx0 + dx;
          PZ_VIEW.ty = ty0 + dy;
          pzClampPan();
          pzApplyTransform(false);
        } else if (mode === 'swipe') {
          if (Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(dy)) {
            e.preventDefault();
            PZ_VIEW.tx = dx * 0.35;
            PZ_VIEW.ty = 0;
            pzApplyTransform(false);
          }
        }
      }, { passive: false });

      function finishTouch(e) {
        if (!mode) { return; }
        var curMode = mode;
        if (e && e.touches && e.touches.length === 1 && curMode === 'pinch') {
          // 双指松开一根：平滑转单指拖动，避免画面跳变
          var t1 = e.touches[0];
          x0 = lastX = t1.clientX;
          y0 = lastY = t1.clientY;
          tx0 = PZ_VIEW.tx;
          ty0 = PZ_VIEW.ty;
          mode = PZ_VIEW.scale > 1.02 ? 'pan' : '';
          pzSuppressClickUntil = Date.now() + 300;
          return;
        }
        mode = '';
        if (curMode === 'pinch') {
          pzSuppressClickUntil = Date.now() + 300;
          if (PZ_VIEW.scale < 1.08) {
            pzResetZoom(true);
          } else {
            pzClampPan();
            pzApplyTransform(true);
          }
          return;
        }
        var dx = lastX - x0;
        var dy = lastY - y0;
        var moved = Math.abs(dx) >= 10 || Math.abs(dy) >= 10;
        if (curMode === 'swipe') {
          if (Math.abs(dx) >= 48 && Math.abs(dx) > Math.abs(dy) * 1.15 && PRES.slides.length > 1) {
            pzSuppressClickUntil = Date.now() + 300;
            pzShow(PRES.at + (dx < 0 ? 1 : -1));
            return;
          }
          if (moved) {
            pzSuppressClickUntil = Date.now() + 260;
            pzResetZoom(true);
            return;
          }
        } else if (curMode === 'pan' && moved) {
          pzSuppressClickUntil = Date.now() + 260;
          pzClampPan();
          pzApplyTransform(true);
          return;
        }
        // 双击课件图快速 2.2x 放大 / 复原
        if (!moved && e && e.target === zoomImg) {
          var now = Date.now();
          if (lastTapAt && (now - lastTapAt) < 280
              && Math.abs(lastX - lastTapX) < 36 && Math.abs(lastY - lastTapY) < 36) {
            lastTapAt = 0;
            pzSuppressClickUntil = now + 320;
            if (PZ_VIEW.scale > 1.05) {
              pzResetZoom(true);
            } else {
              var rect = zoomImg.getBoundingClientRect ? zoomImg.getBoundingClientRect() : null;
              PZ_VIEW.scale = 2.2;
              if (rect && rect.width && rect.height) {
                var cx = rect.left + rect.width / 2;
                var cy = rect.top + rect.height / 2;
                PZ_VIEW.tx = (cx - lastX) * (PZ_VIEW.scale - 1);
                PZ_VIEW.ty = (cy - lastY) * (PZ_VIEW.scale - 1);
              } else {
                PZ_VIEW.tx = 0;
                PZ_VIEW.ty = 0;
              }
              pzClampPan();
              pzApplyTransform(true);
            }
          } else {
            lastTapAt = now;
            lastTapX = lastX;
            lastTapY = lastY;
          }
        }
      }

      zoomBox.addEventListener('touchend', finishTouch, { passive: true });
      zoomBox.addEventListener('touchcancel', finishTouch, { passive: true });
    })();

    $('yktQClose').addEventListener('click', function () {
      closeBackdrop('yktQBackdrop');
      TimerHub.stop('ykt.qtick'); qTimer = null;
    });
    $('yktQReload').addEventListener('click', function () { loadQuestions(qLesson); });
    if ($('yktQExport')) {
      $('yktQExport').addEventListener('click', exportQuestionsMarkdown);
    }
    if ($('yktLiveQrClose')) {
      $('yktLiveQrClose').addEventListener('click', closeLiveQr);
    }
    if ($('yktLiveQrRefreshBtn')) {
      $('yktLiveQrRefreshBtn').addEventListener('click', function () { fetchLiveQr(true); });
    }
    if ($('yktLiveQrProbeBtn')) {
      $('yktLiveQrProbeBtn').addEventListener('click', function () {
        if (liveQrRow) { probeNowFor(liveQrRow, $('yktLiveQrProbeBtn')); }
      });
    }
    if ($('yktLiveQrBackdrop')) {
      $('yktLiveQrBackdrop').addEventListener('click', function (e) {
        if (e.target === this) { closeLiveQr(); }
      });
    }

    $('yktQStage').addEventListener('click', function (e) {
      // 0. 点击题目里的课件图 → 单页大图放大查看
      var qImg = e.target.closest('img.q-page[data-i]');
      if (qImg && PRES.slides && PRES.slides.length) {
        pzShow(Number(qImg.dataset.i) || 0);
        return;
      }

      // 1. 点选 A/B/C/D 选项按钮
      var pickBtn = e.target.closest('button[data-act="pick"]');
      if (pickBtn) {
        var ppid = pickBtn.dataset.pid;
        var key = String(pickBtn.dataset.key || '').trim();
        var wrap = pickBtn.closest('.q-opt-btns');
        var isMulti = wrap && Number(wrap.dataset.ptype) === 2;
        if (isMulti) {
          pickBtn.classList.toggle('is-picked');
        } else {
          if (wrap) {
            wrap.querySelectorAll('.q-opt-btn').forEach(function (b) { b.classList.remove('is-picked'); });
          }
          pickBtn.classList.add('is-picked');
        }
        var picked = [];
        if (wrap) {
          wrap.querySelectorAll('.q-opt-btn.is-picked').forEach(function (b) {
            if (b.dataset.key) { picked.push(b.dataset.key); }
          });
        }
        var inp = document.querySelector('[data-in="' + ppid + '"]');
        if (inp) {
          inp.value = picked.join(',');
          draftSet(ppid, inp.value);   // JS 赋值不触发 input 事件，得显式存
        }
        return;
      }

      // 2. 点击「✦ AI 解析」或解析卡里的「重算 / 带图重算」
      var aiBtn = e.target.closest('button[data-act="ai"], button[data-act="ai-force"], button[data-act="ai-vision"]');
      if (aiBtn) {
        var actName = aiBtn.dataset.act;
        var apid = aiBtn.dataset.pid;
        var slides = (PRES_CACHE[qLesson] || {}).slides || [];
        var slide = null;
        if (aiBtn.dataset.slideIdx !== undefined && aiBtn.dataset.slideIdx !== '') {
          slide = slides[Number(aiBtn.dataset.slideIdx)] || null;
        } else {
          var qObj = (Q_CACHE[qLesson] || []).filter(function (x) { return String(x.problemId) === String(apid); })[0];
          slide = findSlideForQuestion(slides, qObj || { problemId: apid });
        }
        var prob = slide && slide.problem ? slide.problem : null;
        var isForce = actName === 'ai-force' || actName === 'ai-vision';
        var forceVis = actName === 'ai-vision';
        var slidePos = slide ? slides.indexOf(slide) : -1;
        var adjCtx = buildSlideContextText(slides, slidePos);
        if (isForce) { delete AI_CACHE[apid]; }
        aiAsk(apid, {
          problemId: apid,
          typeName: aiBtn.dataset.type || '随堂题',
          body: (prob && prob.body) || '',
          options: (prob && prob.options) || [],
          context: adjCtx,
          imageUrl: (slide && slide.url) || '',
          // 有 PPT 原图就默认开启多模态识图（模型不支持识图时后端自动降级纯文本）
          useVision: forceVis || !!(slide && slide.url) || aiIsImageQuestion(prob && prob.body),
          force: isForce
        }, actName === 'ai' ? aiBtn : null);
        return;
      }

      // 2b. 失败气泡里的「重试」与「去设置」
      var retryBtn = e.target.closest('button[data-act="ai-retry"]');
      if (retryBtn) {
        var rpid = retryBtn.dataset.pid;
        var lastReq = AI_REQ[rpid];
        if (lastReq) {
          delete AI_CACHE[rpid];
          aiAsk(rpid, lastReq, null);
        } else {
          toast('请重新点题目上的「✦ AI 解析」', '');
        }
        return;
      }

      var aiSetBtn = e.target.closest('button[data-act="ai-settings"]');
      if (aiSetBtn) { openAiSettings(); return; }

      // 3. 手动点击「提交」
      var btn = e.target.closest('button[data-act="send"]');
      if (!btn) return;
      var pid = btn.dataset.pid;
      var input = document.querySelector('[data-in="' + pid + '"]');
      var note = document.querySelector('[data-note="' + pid + '"]');
      var text = (input && input.value || '').trim();
      if (!text) {
        if (note) { note.textContent = '先把答案填进去'; note.className = 'q-note is-err'; }
        return;
      }
      btn.disabled = true;
      if (note) { note.textContent = '提交中…'; note.className = 'q-note'; }
      // 不再传 dt：后端一律取提交时刻的毫秒时间戳（2026-12-10 HAR 实测）。
      // 以前传的是题目的发布时刻 q.dt，会让服务端返回 HTTP 400。
      api('/api/ykt/answer', {
        lessonId: qLesson, problemId: pid,
        type: parseInt(btn.dataset.type, 10) || 1,
        text: text
      }).then(function (d) {
        btn.disabled = false;
        var ok = !!(d && d.ok);
        // 提交成功：草稿使命结束，清掉。放在 note 判空之前，
        // 保证 note 缺失时草稿也能正常回收。
        if (ok) { draftDrop(pid); }
        if (!note) return;
        if (ok) {
          note.textContent = (d.note || '提交成功') + (d.retried ? '（已走补交通道）' : '');
          note.className = 'q-note is-ok';
          (Q_CACHE[qLesson] || []).forEach(function (q) {
            if (String(q.problemId) === String(pid)) { q.answered = true; }
          });
          var slidesNow = (PRES_CACHE[qLesson] || {}).slides || [];
          slidesNow.forEach(function (s) {
            if (s && s.problem && String(s.problem.problemId) === String(pid)) {
              s.problem.answered = true;
              s.problem.myResult = text;
            }
          });
          saveQCache(qLesson);      // 立刻落盘，刷新/重启不掉
          renderQuestions();
        } else {
          note.textContent = '失败：' + ((d && d.error) || '未知');
          note.className = 'q-note is-err';
        }
      });
    });

    document.addEventListener('keydown', function (e) {
      // 单页放大层开着时，方向键翻页、Esc 只关这一层（别把整个课件层也关了）
      if (pzOpen()) {
        if (e.key === 'ArrowLeft') { e.preventDefault(); pzShow(PRES.at - 1); return; }
        if (e.key === 'ArrowRight') { e.preventDefault(); pzShow(PRES.at + 1); return; }
        if (e.key === 'Escape') { e.preventDefault(); pzHide(); return; }
      }
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      if ($('yktAppBackdrop') && $('yktAppBackdrop').classList.contains('open')) {
        e.preventDefault();
        if ($('yktAppCancel')) { $('yktAppCancel').click(); }
        return;
      }
      if ($('yktLiveQrBackdrop') && $('yktLiveQrBackdrop').classList.contains('open')) {
        e.preventDefault();
        closeLiveQr();
        return;
      }
      if ($('yktQBackdrop') && $('yktQBackdrop').classList.contains('open')) {
        e.preventDefault();
        closeBackdrop('yktQBackdrop');
        TimerHub.stop('ykt.qtick'); qTimer = null;
        return;
      }
      if ($('yktPresBackdrop') && $('yktPresBackdrop').classList.contains('open')) {
        e.preventDefault();
        pzHide();
        stopPresFollow();
        closeBackdrop('yktPresBackdrop');
        return;
      }
      if (document.querySelector('.backdrop.open')) { return; }
      if (sideOpen) {
        e.preventDefault();
        setSide(false);
        return;
      }
    });

    // 点遮罩关闭（课件层除外，避免误触关掉正在看的页）
    ['yktAppBackdrop'].forEach(function (id) {
      var el = $(id);
      if (!el) { return; }
      el.addEventListener('click', function (e) {
        if (e.target === this) {
          if (id === 'yktAppBackdrop') {
            appStopPoll();
            qrStopPoll();
            api('/api/ykt/qrlogin/cancel', {});
            appShowForm();
          }
          closeBackdrop(id);
        }
      });
    });
  }

  /* ------------------------------------------------ 路线 ②：动态码放大 & 立即接管 */
  var liveQrRow = null;
  var liveQrBusy = false;
  var liveQrSeq = 0;

  function buildSlideContextText(slides, pos) {
    var out = [];
    var deckTitle = (PRES_CACHE[qLesson] && PRES_CACHE[qLesson].title) || '';
    if (deckTitle) { out.push('课件：' + String(deckTitle).trim()); }
    if (!Array.isArray(slides) || pos < 0) { return out.join('\n').slice(0, 600); }
    var lo = Math.max(0, pos - 2);
    var hi = Math.min(slides.length, pos + 2);
    for (var i = lo; i < hi; i++) {
      if (i === pos) { continue; }
      var s = slides[i];
      if (!s) { continue; }
      var bits = [];
      if (s.title) { bits.push(String(s.title).trim()); }
      if (s.text) { bits.push(String(s.text).trim()); }
      if (s.problem && s.problem.body) { bits.push(String(s.problem.body).trim()); }
      if (bits.length) {
        out.push('[第' + (s.index || (i + 1)) + '页] ' + bits.join(' '));
      }
    }
    return out.join('\n').slice(0, 600);
  }

  function fetchLiveQr(force) {
    if (!liveQrRow || liveQrBusy) { return; }
    liveQrBusy = true;
    if (force) { liveQrSeq = 0; }
    var course = liveQrRow.name || liveQrRow.courseName || '';
    var url = '/api/ykt/live_qr?course=' + encodeURIComponent(course)
      + (force ? '&force=1' : '')
      + ((!force && liveQrSeq > 0) ? ('&since=' + liveQrSeq) : '');
    api(url).then(function (d) {
      liveQrBusy = false;
      if (!liveQrRow) { return; }
      if (d && d.unchanged) { return; }
      if (d && typeof d.seq === 'number' && d.seq > 0) { liveQrSeq = d.seq; }
      var img = $('yktLiveQrImg');
      var empty = $('yktLiveQrEmpty');
      var badge = $('yktLiveQrBadge');
      var note = $('yktLiveQrNote');
      if (d && d.ok && d.dataUrl) {
        if (img) {
          img.src = d.dataUrl;
          img.hidden = false;
          img.classList.toggle('is-fullframe', !d.cropped);
        }
        if (empty) { empty.hidden = true; }
        if (badge) {
          badge.textContent = (d.found ? '已定位动态码 · ' : 'PPT 画面 · ')
            + (d.at || '刚刚');
          badge.classList.toggle('is-live', !!d.found);
        }
        if (note && d.note) { note.textContent = d.note; }
      } else if (d && d.relayStopped && img && !img.hidden && img.getAttribute('src')) {
        // 非连续播流模式下已通过单次截帧展示出图：轮询不要把已有画面抹成空态
        if (badge) {
          badge.textContent = '已截取当前帧 · 点「刷新画面」更新';
        }
      } else {
        if (img) { img.hidden = true; }
        if (empty) {
          empty.hidden = false;
          empty.textContent = (d && d.note) || 'PPT 直播画面未开启，请先开始播放 PPT 画面';
        }
        if (badge) {
          badge.textContent = '等待 PPT 画面';
          badge.classList.remove('is-live');
        }
      }
    }, function () {
      liveQrBusy = false;
    });
  }

  function openLiveQr(row) {
    if (!row || !$('yktLiveQrBackdrop')) { return; }
    liveQrRow = row;
    liveQrSeq = 0;
    var titleEl = $('yktLiveQrTitle');
    if (titleEl) { titleEl.textContent = (row.courseName || row.name || '课堂') + ' · 放大扫码'; }
    var img = $('yktLiveQrImg');
    var empty = $('yktLiveQrEmpty');
    if (img) { img.hidden = true; img.removeAttribute('src'); }
    if (empty) { empty.hidden = false; empty.textContent = '正在从教室 PPT 直播提取二维码…'; }
    openBackdrop('yktLiveQrBackdrop');
    fetchLiveQr(true);
    TimerHub.every('ykt.liveqr', 1800, function () { fetchLiveQr(false); });
  }

  function closeLiveQr() {
    liveQrRow = null;
    liveQrBusy = false;
    liveQrSeq = 0;
    TimerHub.stop('ykt.liveqr');
    closeBackdrop('yktLiveQrBackdrop');
  }

  function probeNowFor(row, btn) {
    if (!row || !row.lessonId) { return; }
    var oldText = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = '同步中…'; }
    api('/api/ykt/probe_now', {
      lessonId: row.lessonId,
      classroomId: row.classroomId || '',
      name: row.name || row.courseName || ''
    }).then(function (d) {
      if (btn) { btn.disabled = false; btn.textContent = oldText || '我已扫码'; }
      if (d && d.ok && d.status === 'checked') {
        closeLiveQr();
        toast(d.detail || '已确认签到，正在接管课件与 AI 随堂题', 'ok');
        pull();
      } else {
        toast((d && d.detail) || '服务端尚未同步，请稍后再试', 'warn');
        refreshProbeState();
      }
    }, function () {
      if (btn) { btn.disabled = false; btn.textContent = oldText || '我已扫码'; }
      toast('探测请求失败，请检查网络连接', 'warn');
    });
  }

  /* ------------------------------------------------ 课后一键导出随堂题解 (Markdown) */
  // ---- 摄像头扫码与直播截帧识码共用同款选号弹窗（单人 vs 多账号） ----
  var scanMode = 'solo';            // 'solo' | 'multi'
  var scanSheetMode = 'camera';     // 'camera' | 'cx_qr' | 'live'
  var livePlatform = 'ykt';         // 'ykt' | 'cx'
  var scanTargetLesson = null;      // 用户点击的那一门具体课堂对象
  var cxQrTarget = null;            // 学习通二维码卡片目标活动
  var scanSelectedHelpers = {};     // ykt aid -> true
  var liveCxAccCache = [];          // 学习通可用副账号列表
  var liveSelectedCx = {};          // cx uid -> true
  var liveGrabCallback = null;
  var cxQrCallback = null;
  var scanPendingPrimary = true;
  var scanPendingHelpers = [];
  var scanSessionTotal = 1;
  var scanSessionSigned = 0;

  function openScanModeBackdrop() {
    var bd = $('scanModeBackdrop');
    if (bd) {
      bd.classList.add('open');
      if (window.HFUTMotion && window.HFUTMotion.cascade) {
        requestAnimationFrame(function () {
          window.HFUTMotion.cascade(bd, '.scan-mode-card');
        });
      }
    }
  }

  function openScanModeSheet(targetRow) {
    wireScanButton();
    var active = targetRow || currentYktLesson();
    if (!active) {
      toast('主账号当前没有进行中的课堂，请先刷新课程', 'warn');
      return;
    }
    scanSheetMode = 'camera';
    liveGrabCallback = null;
    scanTargetLesson = active;
    var kicker = document.querySelector('#scanModeBackdrop .acc-kicker');
    if (kicker) { kicker.textContent = 'SCAN CHECK-IN'; }
    var ttl = $('scanModeTitle');
    if (ttl) { ttl.textContent = '选择扫码签到方式'; }
    var lead = $('scanModeLead');
    if (lead) {
      lead.textContent = '目标课堂：' + (active.name || active.courseName || active.lessonId) +
        (active.checkedAt ? '（主账号已签，多账号模式将自动跳过主账号）'
          : '（仅对主账号当前这门课生效，不浪费额外请求）');
    }
    loadAccounts().then(function () {
      renderScanModeChoices();
      openScanModeBackdrop();
    });
  }

  function loadCxHelpers() {
    return api('/api/cx/accounts').then(function (r) {
      var list = (r && Array.isArray(r.accounts)) ? r.accounts : [];
      var actUid = String((r && (r.activeUid || r.active_uid)) || '');
      liveCxAccCache = list.filter(function (a) {
        return a && String(a.uid || '') !== actUid
          && a.loggedIn !== false
          && String(a.status || 'ok') !== 'expired';
      });
      return liveCxAccCache;
    }).catch(function () {
      liveCxAccCache = [];
      return liveCxAccCache;
    });
  }

  function countLiveHelpers(platform) {
    if (platform === 'cx') {
      return loadCxHelpers().then(function (list) { return list.length; });
    }
    return loadAccounts().then(function () {
      return accCache.filter(function (a) { return a.hasApp || a.hasWeb; }).length;
    }).catch(function () { return 0; });
  }

  function openCxQrModeSheet(item, onConfirm) {
    wireScanButton();
    scanSheetMode = 'cx_qr';
    cxQrTarget = item || null;
    cxQrCallback = (typeof onConfirm === 'function') ? onConfirm : null;
    liveGrabCallback = null;
    var kicker = document.querySelector('#scanModeBackdrop .acc-kicker');
    if (kicker) { kicker.textContent = 'SCAN CHECK-IN'; }
    var ttl = $('scanModeTitle');
    if (ttl) { ttl.textContent = '选择学习通扫码方式'; }
    var lead = $('scanModeLead');
    if (lead) {
      var cname = (item && (item.courseName || item.name)) || '学习通二维码签到';
      lead.textContent = '目标签到：' + cname +
        (item && item.signed
          ? '（当前账号已签，多账号模式将帮签所选共有课副号）'
          : '（仅对当前这门共有课生效，0.8~1.4s 随机错峰且绝不复用人脸）');
    }
    loadCxHelpers().then(function () {
      renderScanModeChoices();
      openScanModeBackdrop();
    });
  }

  function openLiveGrabModeSheet(platform, onConfirm) {
    if (typeof platform === 'function') {
      onConfirm = platform;
      platform = 'ykt';
    }
    wireScanButton();
    scanSheetMode = 'live';
    livePlatform = (platform === 'cx') ? 'cx' : 'ykt';
    liveGrabCallback = (typeof onConfirm === 'function') ? onConfirm : null;
    cxQrCallback = null;
    var kicker = document.querySelector('#scanModeBackdrop .acc-kicker');
    if (kicker) { kicker.textContent = 'LIVE QR CHECK-IN'; }
    var ttl = $('scanModeTitle');
    if (ttl) {
      ttl.textContent = livePlatform === 'cx' ? '选择学习通截帧方式' : '选择雨课堂截帧方式';
    }
    var lead = $('scanModeLead');
    if (lead) {
      lead.textContent = '已识别' + (livePlatform === 'cx' ? '学习通' : '雨课堂') +
        '动态二维码；确认后优先抓取最新直播画面提交（画面变化时自动回退刚识别的码）。';
    }
    var loader = (livePlatform === 'cx') ? loadCxHelpers() : loadAccounts().catch(function () { return null; });
    loader.then(function () {
      renderScanModeChoices();
      openScanModeBackdrop();
    });
  }

  function closeScanModeSheet() {
    var bd = $('scanModeBackdrop');
    if (bd) { bd.classList.remove('open'); }
    liveGrabCallback = null;
    cxQrCallback = null;
  }

  function confirmCxQr(mode) {
    var cb = cxQrCallback;
    var bd = $('scanModeBackdrop');
    if (typeof cb !== 'function') {
      cxQrCallback = null;
      if (bd) { bd.classList.remove('open'); }
      return;
    }
    if (mode === 'multi') {
      var cxUids = liveCxAccCache
        .filter(function (a) { return liveSelectedCx[a.uid] !== false; })
        .map(function (a) { return String(a.uid); });
      if (!cxUids.length) {
        toast('请至少勾选 1 位学习通帮签副号', 'warn');
        return;
      }
      cxQrCallback = null;
      if (bd) { bd.classList.remove('open'); }
      cb({ mode: 'multi', cxUids: cxUids });
      return;
    }
    cxQrCallback = null;
    if (bd) { bd.classList.remove('open'); }
    cb({ mode: 'solo', cxUids: [] });
  }

  function confirmLiveGrab(mode) {
    var cb = liveGrabCallback;
    var bd = $('scanModeBackdrop');
    if (typeof cb !== 'function') {
      liveGrabCallback = null;
      if (bd) { bd.classList.remove('open'); }
      return;
    }
    if (mode === 'multi') {
      if (livePlatform === 'cx') {
        var cxUids = liveCxAccCache
          .filter(function (a) { return liveSelectedCx[a.uid] !== false; })
          .map(function (a) { return String(a.uid); });
        if (!cxUids.length) {
          toast('请至少勾选 1 位学习通帮签副号', 'warn');
          return;
        }
        liveGrabCallback = null;
        if (bd) { bd.classList.remove('open'); }
        cb({ mode: 'multi', yktIds: [], cxUids: cxUids });
        return;
      }
      var yktIds = accCache
        .filter(function (a) { return (a.hasApp || a.hasWeb) && scanSelectedHelpers[a.id] !== false; })
        .map(function (a) { return a.id; });
      if (!yktIds.length) {
        toast('请至少勾选 1 位雨课堂帮签室友', 'warn');
        return;
      }
      liveGrabCallback = null;
      if (bd) { bd.classList.remove('open'); }
      cb({ mode: 'multi', yktIds: yktIds, cxUids: [] });
      return;
    }
    liveGrabCallback = null;
    if (bd) { bd.classList.remove('open'); }
    cb({ mode: 'solo', yktIds: [], cxUids: [] });
  }

  function renderScanModeChoices() {
    var chipsBox = $('scanModeChips');
    var goBtn = $('scanModeMultiBtn');
    var sub = $('scanModeMultiSub');
    var soloSub = $('scanModeSoloSub');
    var multiCard = $('scanModeMultiCard');

    if (scanSheetMode === 'cx_qr' || (scanSheetMode === 'live' && livePlatform === 'cx')) {
      var isCxCam = (scanSheetMode === 'cx_qr');
      var cxPriSigned = !!(isCxCam && cxQrTarget && cxQrTarget.signed);
      if (soloSub) {
        soloSub.textContent = isCxCam
          ? (cxPriSigned ? '当前学习通账号已签（如怀疑未同步可重扫）' : '仅提交当前学习通账号，对准投屏二维码即签')
          : '仅提交当前学习通账号，识别到动态码后立即签到';
      }
      var readyCx = liveCxAccCache.slice();
      readyCx.forEach(function (a) {
        if (liveSelectedCx[a.uid] === undefined) { liveSelectedCx[a.uid] = true; }
      });
      if (!readyCx.length) {
        if (chipsBox) {
          chipsBox.innerHTML = '<span class="set-hint" style="margin:0">还没有未过期的学习通副账号，点右侧「管理帮签账号池」去添加。</span>';
        }
        if (goBtn) { goBtn.disabled = true; goBtn.textContent = '暂无帮签副号'; }
        if (multiCard) { multiCard.classList.toggle('is-active', false); }
        if (sub) { sub.textContent = '主账号 + 勾选的共有课副号（0.8~1.4s 随机错峰，仅动态码生效）'; }
        return;
      }
      var pickedCx = 0;
      if (chipsBox) {
        chipsBox.innerHTML = readyCx.map(function (a) {
          var on = liveSelectedCx[a.uid] !== false;
          if (on) { pickedCx += 1; }
          var nm = a.remark || a.label || a.name || a.uid;
          return '<button type="button" class="scan-mode-chip' + (on ? ' is-on' : ' is-off') +
            '" data-helper-platform="cx" data-helper-id="' + esc(a.uid) + '">' +
            (on ? '✓ ' : '') + esc(nm) + '</button>';
        }).join('');
      }
      if (multiCard) { multiCard.classList.toggle('is-active', pickedCx > 0); }
      if (sub) {
        sub.textContent = cxPriSigned
          ? ('当前账号已签，本次将 0.8~1.4s 随机错峰帮签所选 ' + pickedCx + ' 位共有课副号')
          : ('主账号 + ' + pickedCx + ' 位共有课副号，0.8~1.4s 随机错峰提交（独立指纹、遇风控即熔断）');
      }
      if (goBtn) {
        goBtn.disabled = pickedCx === 0;
        if (pickedCx === 0) {
          goBtn.textContent = '请至少勾选 1 位帮签副号';
        } else if (isCxCam) {
          goBtn.textContent = cxPriSigned
            ? ('开始为 ' + pickedCx + ' 位副号扫码')
            : ('开始多账号扫码（共 ' + (pickedCx + 1) + ' 人）');
        } else {
          goBtn.textContent = '开始多账号截帧签到（共 ' + (pickedCx + 1) + ' 人）';
        }
      }
      return;
    }

    if (scanSheetMode === 'live' && livePlatform === 'ykt') {
      if (soloSub) {
        soloSub.textContent = '仅提交当前雨课堂主账号，识别到动态码后立即签到';
      }
      var readyYkt = accCache.filter(function (a) { return a.hasApp || a.hasWeb; });
      readyYkt.forEach(function (a) {
        if (scanSelectedHelpers[a.id] === undefined) { scanSelectedHelpers[a.id] = true; }
      });
      var pickedYkt = 0;
      if (chipsBox) {
        chipsBox.innerHTML = readyYkt.map(function (a) {
          var on = scanSelectedHelpers[a.id] !== false;
          if (on) { pickedYkt += 1; }
          var tag = a.hasApp ? '' : ' (网页)';
          return '<button type="button" class="scan-mode-chip' + (on ? ' is-on' : ' is-off') +
            '" data-helper-platform="ykt" data-helper-id="' + esc(a.id) + '">' +
            (on ? '✓ ' : '') + esc(a.name || a.id) + tag + '</button>';
        }).join('');
      }
      if (multiCard) { multiCard.classList.toggle('is-active', pickedYkt > 0); }
      if (sub) {
        sub.textContent = '主账号 + ' + pickedYkt + ' 位同班室友，仅对共有课 0.2~0.4s 随机错峰提交';
      }
      if (goBtn) {
        goBtn.disabled = pickedYkt === 0;
        goBtn.textContent = pickedYkt === 0
          ? '请至少勾选 1 位室友'
          : ('开始多账号截帧签到（共 ' + (pickedYkt + 1) + ' 人）');
      }
      return;
    }

    var priName = (accPrimary && accPrimary.loggedIn && accPrimary.name)
      || (state.loggedIn && state.user && state.user.name) || '主账号';
    var priSigned = !!(scanTargetLesson && scanTargetLesson.checkedAt);
    if (soloSub) {
      soloSub.textContent = priSigned
        ? ('「' + priName + '」本节已签（如怀疑未同步可再次重扫）')
        : ('仅提交「' + priName + '」，约 0.5 秒极速完成');
    }
    var ready = accCache.filter(function (a) { return a.hasApp || a.hasWeb; });
    // 默认勾选所有已登录室友，记住用户本次取消勾选的状态
    ready.forEach(function (a) {
      if (scanSelectedHelpers[a.id] === undefined) { scanSelectedHelpers[a.id] = true; }
    });
    if (!ready.length) {
      if (chipsBox) {
        chipsBox.innerHTML = '<span class="set-hint" style="margin:0">还没有已登录的帮签室友账号，点右侧「管理帮签账号池」去添加。</span>';
      }
      if (goBtn) { goBtn.disabled = true; goBtn.textContent = '暂无帮签账号'; }
      if (multiCard) {
        multiCard.classList.toggle('is-active', false);
      }
      if (sub) { sub.textContent = '主账号 + 帮签账号池中已登录室友（仅对共有课生效）'; }
      return;
    }
    var pickedCount = 0;
    if (chipsBox) {
      chipsBox.innerHTML = ready.map(function (a) {
        var on = scanSelectedHelpers[a.id] !== false;
        if (on) { pickedCount += 1; }
        var badge = a.hasApp ? '' : ' (网页)';
        return '<button type="button" class="scan-mode-chip' + (on ? ' is-on' : ' is-off') +
          '" data-helper-platform="ykt" data-helper-id="' + esc(a.id) + '">' + (on ? '✓ ' : '') +
          esc(a.name || a.id) + badge + '</button>';
      }).join('');
    }
    if (multiCard) {
      multiCard.classList.toggle('is-active', pickedCount > 0);
    }
    if (sub) {
      sub.textContent = priSigned
        ? ('主账号（' + priName + '）已签将自动跳过，本次仅签所选 ' + pickedCount + ' 位同班室友')
        : ('主账号（' + priName + '）+ ' + pickedCount + ' 位同班室友，仅对共有课 0.2~0.4s 错峰提交');
    }
    if (goBtn) {
      goBtn.disabled = pickedCount === 0;
      if (pickedCount === 0) {
        goBtn.textContent = '请至少勾选 1 位室友';
      } else if (priSigned) {
        goBtn.textContent = '开始为 ' + pickedCount + ' 位室友扫码';
      } else {
        goBtn.textContent = '开始多账号扫码（共 ' + (pickedCount + 1) + ' 人）';
      }
    }
  }

  function resolveScanLesson() {
    if (scanTargetLesson && scanTargetLesson.lessonId) {
      return rowById(scanTargetLesson.lessonId) || scanTargetLesson;
    }
    return currentYktLesson();
  }

  function launchCameraScan(mode) {
    if (!window.HFUTScan) { toast('扫码模块未加载'); return; }
    var active = resolveScanLesson();
    if (!active) { toast('主账号当前没有进行中的课堂', 'warn'); return; }
    scanTargetLesson = active;
    scanMode = mode;
    closeScanModeSheet();
    var meta = '';
    if (mode === 'multi') {
      var priSigned = !!active.checkedAt;
      scanPendingPrimary = !priSigned;
      scanPendingHelpers = accCache
        .filter(function (a) { return (a.hasApp || a.hasWeb) && scanSelectedHelpers[a.id] !== false; })
        .map(function (a) { return a.id; });
      scanSessionTotal = (scanPendingPrimary ? 1 : 0) + scanPendingHelpers.length;
      scanSessionSigned = 0;
      if (scanSessionTotal === 0) {
        toast('请至少勾选 1 位室友', 'warn');
        return;
      }
      meta = priSigned
        ? ('帮签模式 · 主账号已签自动跳过，仅提交 ' + scanPendingHelpers.length + ' 位同班室友（0.2~0.4s 错峰）')
        : ('多账号共有课模式 · 主账号 + ' + scanPendingHelpers.length + ' 位室友（0.2~0.4s 错峰，失败自动等下一码补签）');
    } else {
      scanPendingPrimary = true;
      scanPendingHelpers = [];
      scanSessionTotal = 1;
      scanSessionSigned = 0;
      meta = '单人极速模式 · 对准老师投屏二维码，自动识别并在 5 秒窗口内提交';
    }
    window.HFUTScan.start(function (qrText) {
      return submitScannedQr(qrText);
    }, meta).catch(function () { /* start 内部已提示 */ });
  }

  function wireScanButton() {
    var modeBd = $('scanModeBackdrop');
    if (modeBd && !modeBd.dataset.wired) {
      modeBd.dataset.wired = '1';
      modeBd.addEventListener('click', function (e) {
        if (e.target === modeBd) { closeScanModeSheet(); }
      });
      if ($('scanModeClose')) {
        $('scanModeClose').addEventListener('click', closeScanModeSheet);
      }
      if ($('scanModeSoloBtn')) {
        $('scanModeSoloBtn').addEventListener('click', function () {
          if (scanSheetMode === 'live') { confirmLiveGrab('solo'); return; }
          if (scanSheetMode === 'cx_qr') { confirmCxQr('solo'); return; }
          launchCameraScan('solo');
        });
      }
      if ($('scanModeMultiBtn')) {
        $('scanModeMultiBtn').addEventListener('click', function () {
          if (scanSheetMode === 'live') { confirmLiveGrab('multi'); return; }
          if (scanSheetMode === 'cx_qr') { confirmCxQr('multi'); return; }
          launchCameraScan('multi');
        });
      }
      if ($('scanModeChips')) {
        $('scanModeChips').addEventListener('click', function (e) {
          var chip = e.target.closest ? e.target.closest('button[data-helper-id]') : null;
          if (!chip) { return; }
          var hid = chip.getAttribute('data-helper-id');
          var plat = chip.getAttribute('data-helper-platform') || 'ykt';
          if (plat === 'cx') {
            liveSelectedCx[hid] = !(liveSelectedCx[hid] !== false);
          } else {
            scanSelectedHelpers[hid] = !(scanSelectedHelpers[hid] !== false);
          }
          renderScanModeChoices();
        });
      }
      if ($('scanModeGoSettings')) {
        $('scanModeGoSettings').addEventListener('click', function () {
          var targetGrp = (scanSheetMode === 'cx_qr' ||
            (scanSheetMode === 'live' && livePlatform === 'cx'))
            ? 'setCxPoolGroup' : 'setYktPoolGroup';
          closeScanModeSheet();
          var lz = $('liveZoom');
          if (lz && lz.classList.contains('open') && $('liveZoomClose')) {
            $('liveZoomClose').click();
          }
          // 跳转到「设置 → 账号地点 → 对应平台帮签账号池」
          var navSet = document.querySelector('.android-nav-btn[data-android-tab="settings"]');
          if (navSet) { navSet.click(); }
          else if ($('btnSettings')) { $('btnSettings').click(); }
          setTimeout(function () {
            if (typeof window.HFUTSetNav === 'function') {
              window.HFUTSetNav('loc', targetGrp);
              return;
            }
            var tabLoc = document.querySelector('#settingsBackdrop .set-tab[data-pane="loc"]');
            if (tabLoc) { tabLoc.click(); }
            var grp = $(targetGrp);
            if (grp && grp.tagName === 'DETAILS') { grp.open = true; }
            if (grp && grp.scrollIntoView) { grp.scrollIntoView({ behavior: 'smooth', block: 'center' }); }
          }, 90);
        });
      }
      document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && modeBd.classList.contains('open')) {
          e.preventDefault();
          closeScanModeSheet();
        }
      });
    }
  }

  function currentYktLesson() {
    // 优先挑还没签到的那门；都签过了就退回第一门
    for (var i = 0; i < state.lessons.length; i++) {
      var L = state.lessons[i];
      if (L && L.lessonId && !L.checkedAt) { return L; }
    }
    return (state.lessons && state.lessons[0]) || null;
  }

  var scanSubmitting = false;

  function submitScannedQr(qrText) {
    if (scanSubmitting) { return Promise.resolve(); }
    var active = resolveScanLesson();
    if (!active) {
      toast('主账号当前暂无进行中的课堂，请先刷新课程');
      if (window.HFUTScan && window.HFUTScan.markError) {
        window.HFUTScan.markError('当前暂无进行中的课堂，请先刷新课程');
      }
      if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
      return Promise.resolve();
    }
    scanSubmitting = true;
    var done = function () { scanSubmitting = false; };

    if (scanMode !== 'multi') {
      return api('/api/ykt/scan_signin', {
        qrContent: qrText,
        lessonId: String(active.lessonId || ''),
        classroomId: String(active.classroomId || ''),
        name: String(active.name || ''),
        fanout: false
      }).then(function (r) {
        if (r && r.ok) {
          toast('签到成功', 'ok');
          if (window.HFUTScan && window.HFUTScan.markSuccess) {
            window.HFUTScan.markSuccess('签到成功');
          } else if (window.HFUTScan) {
            window.HFUTScan.stop();
          }
          var rb = $('yktRefreshBtn');
          if (rb) { rb.click(); }
        } else {
          var reason = (r && (r.detail || r.error)) || '未知原因';
          toast('未成功：' + reason, 'warn');
          if (window.HFUTScan && window.HFUTScan.markError) {
            window.HFUTScan.markError('未成功：' + reason);
          }
          if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
        }
      }).then(done, function () {
        done();
        if (window.HFUTScan && window.HFUTScan.markError) { window.HFUTScan.markError('提交异常，请重试'); }
        if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
      });
    }

    // 多账号模式：仅对仍未完成的账号提交（二次扫新码自动跳过已签成功与非共有课）
    var reqCount = (scanPendingPrimary ? 1 : 0) + scanPendingHelpers.length;
    if (window.HFUTScan && window.HFUTScan.setMeta) {
      window.HFUTScan.setMeta('正在为 ' + reqCount + ' 个账号提交共有课签到…');
    }
    return api('/api/ykt/fanout', {
      qrContent: qrText,
      lessonId: String(active.lessonId || ''),
      classroomId: String(active.classroomId || ''),
      name: String(active.name || ''),
      includePrimary: scanPendingPrimary,
      accountIds: scanPendingHelpers,
      staggerMinMs: 200,
      staggerMaxMs: 400
    }).then(function (r) {
      if (!r || !r.results) {
        var errMsg = (r && r.error) || '未知';
        toast('批量签到失败：' + errMsg, 'warn');
        if (window.HFUTScan && window.HFUTScan.markError) {
          window.HFUTScan.markError('批量签到失败：' + errMsg);
        }
        if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
        return;
      }
      var nextHelpers = [];
      var nextPrimary = false;
      var roundOk = 0;
      var roundSkip = 0;
      var lines = [];
      r.results.forEach(function (x) {
        if (x.ok) {
          roundOk += 1;
          scanSessionSigned += 1;
          lines.push('✓ ' + (x.name || x.accountId));
        } else if (x.stage === 'not_in_class') {
          roundSkip += 1;
          lines.push('— ' + (x.name || x.accountId) + '(非共有课)');
        } else {
          lines.push('✗ ' + (x.name || x.accountId));
          if (x.retryable !== false) {
            if (x.accountId === '__primary__') { nextPrimary = true; }
            else { nextHelpers.push(x.accountId); }
          }
        }
      });
      scanPendingPrimary = nextPrimary;
      scanPendingHelpers = nextHelpers;
      var remaining = (scanPendingPrimary ? 1 : 0) + scanPendingHelpers.length;
      toast(lines.join('  '), remaining === 0 ? 'ok' : 'warn');

      if (roundOk > 0) {
        var rb = $('yktRefreshBtn');
        if (rb) { rb.click(); }
      }
      if (remaining === 0) {
        var fin = '签到完成 ' + scanSessionSigned + ' 人' +
          (roundSkip > 0 ? ('（跳过 ' + roundSkip + ' 位非共有课）') : '');
        if (window.HFUTScan && window.HFUTScan.markSuccess) {
          window.HFUTScan.markSuccess(fin);
        } else if (window.HFUTScan) {
          window.HFUTScan.stop();
        }
      } else {
        if (window.HFUTScan && window.HFUTScan.markError) {
          window.HFUTScan.markError('已签 ' + scanSessionSigned + ' 人，对准下一张动态码自动补签剩余 ' + remaining + ' 人');
        }
        if (window.HFUTScan && window.HFUTScan.setMeta) {
          window.HFUTScan.setMeta('下一帧仅补签未成功的 ' + remaining + ' 人，不重复提交已签账号');
        }
        if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
      }
    }).then(done, function () {
      done();
      if (window.HFUTScan && window.HFUTScan.markError) { window.HFUTScan.markError('提交异常，请重试'); }
      if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
    });
  }

  // ---- 设置页 · 雨课堂帮签账号池（主账号始终固定为用户本人） ----
  var accCache = [];
  var accPrimary = null;
  var accRenameId = '';
  var accConfirmRemoveId = '';
  var accConfirmTimer = 0;

  function loadAccounts() {
    return api('/api/ykt/accounts').then(function (r) {
      accPrimary = (r && r.primary) || null;
      accCache = (r && r.accounts) || [];
      renderAccounts();
      var hint = $('yktAccHint');
      if (hint) {
        var max = (r && r.max) || 8;
        hint.textContent = '已添加 ' + accCache.length + ' / ' + max +
          ' 位帮签室友；扫码选「多账号签到」时仅对与主账号共有的当前课生效。';
      }
    }).catch(function () { /* 静默 */ });
  }

  function renderAccounts() {
    var priBox = $('setYktPoolPrimary');
    if (priBox) {
      var p = accPrimary || {};
      var isLogged = (typeof p.loggedIn === 'boolean') ? p.loggedIn : !!state.loggedIn;
      var pName = isLogged ? (p.name || (state.user && state.user.name) || '主账号') : '未登录';
      var pDotCls = !isLogged ? '' : (p.hasApp ? ' is-app' : (p.hasWeb ? ' is-web' : ''));
      var pTag = !isLogged ? '<span class="acc-tag is-off">未登录</span>'
        : (p.hasApp ? '<span class="acc-tag">App 就绪</span>'
          : (p.hasWeb ? '<span class="acc-tag is-web">网页凭据</span>'
            : '<span class="acc-tag is-off">未登录</span>'));
      priBox.innerHTML = '<span class="set-pool-primary-left"><span class="set-pool-dot' + pDotCls +
        '" aria-hidden="true"></span><span>主账号（始终固定）：<b>' + esc(pName) + '</b></span></span>' + pTag;
    }
    var subEl = $('setYktPoolSub');
    if (subEl) {
      var nRoom = accCache.length;
      subEl.textContent = nRoom ? ('主账号 + ' + nRoom + ' 位室友') : '仅主账号';
      subEl.classList.toggle('is-ok', nRoom > 0);
    }
    var box = $('yktAccList');
    if (!box) { return; }
    if (!accCache.length) {
      box.innerHTML = '<p class="ykt-empty" style="margin:6px 0 2px">还没有添加帮签室友。点右上角「+ 添加室友」，支持密码、短信或微信扫码一步登录。</p>';
      return;
    }
    box.innerHTML = accCache.map(function (a) {
      var tag = a.hasApp ? '<span class="acc-tag">App 就绪</span>'
        : (a.hasWeb ? '<span class="acc-tag is-web">网页凭据</span>'
          : '<span class="acc-tag is-off">未登录</span>');
      var editing = (accRenameId === a.id);
      var confirming = (accConfirmRemoveId === a.id);
      var nameHtml = editing
        ? '<input type="text" class="acc-rename-input" data-rename-for="' + esc(a.id) +
          '" maxlength="24" value="' + esc(a.name || '') + '" placeholder="输入备注名">'
        : '<div class="acc-name">' + esc(a.name || a.id) + tag + '</div>';
      var loginLabel = (a.hasApp || a.hasWeb) ? '重登' : '登录';
      var btnsHtml = editing
        ? '<button type="button" class="primary" data-act="rename-save">保存</button>' +
          '<button type="button" data-act="rename-cancel">取消</button>'
        : '<button type="button" data-act="login">' + loginLabel + '</button>' +
          '<button type="button" data-act="rename">改名</button>' +
          '<button type="button"' + (confirming ? ' class="is-danger"' : '') + ' data-act="remove">' +
          (confirming ? '确认删除' : '删除') + '</button>';
      var subText = a.realName && a.realName !== a.name
        ? (a.realName + ' · ' + (a.hasApp ? '支持动态码帮签' : (a.hasWeb ? '仅网页凭据' : '需登录')))
        : (a.hasApp ? '独立 UUID · 支持动态码帮签' : (a.hasWeb ? '网页凭据（建议改用密码/短信登录）' : '点击「登录」完成绑定'));
      return '<div class="acc-row" data-id="' + esc(a.id) + '">' +
        '<div class="acc-main">' +
          nameHtml +
          '<div class="acc-meta">' + esc(subText) + '</div>' +
        '</div>' +
        '<div class="acc-btns">' + btnsHtml + '</div>' +
      '</div>';
    }).join('');
    if (accRenameId) {
      var inp = box.querySelector('input.acc-rename-input');
      if (inp) { inp.focus(); inp.select(); }
    }
  }

  function wireAccounts() {
    var addBtn = $('yktPoolAddBtn');
    if (addBtn) {
      addBtn.addEventListener('click', function () {
        if (window._yktOpenLogin) {
          window._yktOpenLogin({ createHelper: true });
        }
      });
    }
    var list = $('yktAccList');
    if (list) {
      list.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' && e.target && e.target.classList && e.target.classList.contains('acc-rename-input')) {
          e.preventDefault();
          var row = e.target.closest('.acc-row');
          var saveBtn = row ? row.querySelector('button[data-act="rename-save"]') : null;
          if (saveBtn) { saveBtn.click(); }
        }
      });
      list.addEventListener('click', function (e) {
        var b = e.target.closest ? e.target.closest('button[data-act]') : null;
        if (!b) { return; }
        var row = b.closest('.acc-row');
        var id = row ? row.dataset.id : '';
        var act = b.getAttribute('data-act');
        if (act === 'login') {
          var found = accCache.filter(function (x) { return x.id === id; })[0];
          if (window._yktOpenLogin) {
            window._yktOpenLogin({ accountId: id, name: found ? found.name : '' });
          }
        } else if (act === 'rename') {
          accConfirmRemoveId = '';
          accRenameId = id;
          renderAccounts();
        } else if (act === 'rename-cancel') {
          accRenameId = '';
          renderAccounts();
        } else if (act === 'rename-save') {
          var inp = row ? row.querySelector('input.acc-rename-input') : null;
          var nn = inp ? String(inp.value || '').trim() : '';
          if (!nn) { toast('备注名不能为空'); return; }
          accRenameId = '';
          api('/api/ykt/accounts/rename', { id: id, name: nn }).then(function (r) {
            loadAccounts();
            if (r && r.ok) { toast('已改名'); }
          });
        } else if (act === 'remove') {
          if (accConfirmRemoveId !== id) {
            accConfirmRemoveId = id;
            if (accConfirmTimer) { clearTimeout(accConfirmTimer); }
            accConfirmTimer = setTimeout(function () {
              accConfirmRemoveId = '';
              renderAccounts();
            }, 3500);
            renderAccounts();
            return;
          }
          accConfirmRemoveId = '';
          api('/api/ykt/accounts/remove', { id: id }).then(function (r) {
            loadAccounts();
            if (r && r.ok) { toast('已移除帮签账号'); }
          });
        }
      });
    }
  }

  function exportQuestionsMarkdown() {
    var items = Q_CACHE[qLesson] || [];
    if (!items.length) {
      toast('当前课堂还没有随堂题可导出', 'warn');
      return;
    }
    var slides = (PRES_CACHE[qLesson] || {}).slides || [];
    var row = rowById(qLesson);
    var courseTitle = ($('yktQTitle') && $('yktQTitle').textContent)
      || (row && (row.courseName || row.name)) || ('课堂 ' + qLesson);
    var d = new Date();
    var pad2 = function (n) { return n < 10 ? ('0' + n) : String(n); };
    var ymd = d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate());
    var lines = [
      '# ' + courseTitle + ' · 随堂题解',
      '',
      '> 导出时间：' + ymd + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes())
        + ' · 共 ' + items.length + ' 题（HFUTone 本地整理）',
      ''
    ];
    var confText = { high: '高', medium: '中', low: '低（建议复核）' };
    items.forEach(function (q, idx) {
      var slide = findSlideForQuestion(slides, q);
      var p = (slide && slide.problem) || q;
      var pid = String(q.problemId || '');
      var ai = AI_CACHE[pid] || null;
      var myRes = (p && p.myResult)
        ? (Array.isArray(p.myResult) ? p.myResult.join(', ') : String(p.myResult))
        : (draftGet(pid) || '');
      lines.push('## 第 ' + (idx + 1) + ' 题（' + (q.typeName || '随堂题') + '）');
      lines.push('');
      if (p && p.body) {
        lines.push('**题干**：' + String(p.body).trim());
        lines.push('');
      }
      var opts = (p && Array.isArray(p.options)) ? p.options : [];
      if (opts.length) {
        opts.forEach(function (o) {
          if (o && (o.key || o.value)) {
            lines.push('- **' + (o.key || '') + '.** ' + String(o.value || '').trim());
          }
        });
        lines.push('');
      }
      if (myRes) {
        lines.push('- **我的作答**：' + myRes);
      }
      if (ai && !ai.error) {
        if (ai.suggested) {
          var cStr = (ai.confidence && confText[String(ai.confidence).toLowerCase()])
            ? ('（置信度：' + confText[String(ai.confidence).toLowerCase()] + '）') : '';
          lines.push('- **AI 推荐答案**：' + ai.suggested + cStr);
        }
        if (ai.explanation) {
          lines.push('- **AI 解析**：' + String(ai.explanation).replace(/\n+/g, ' '));
        }
      }
      lines.push('');
    });
    var md = lines.join('\n');
    var safeName = String(courseTitle).replace(/[\\/:*?"<>|]/g, '_').slice(0, 40)
      + '-随堂题解-' + ymd.replace(/-/g, '') + '.md';
    var isAndroid = !!(document.body && document.body.classList.contains('is-android'));
    if (isAndroid && navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(md).then(function () {
        toast('已复制 Markdown 题解到剪贴板（共 ' + items.length + ' 题）', 'ok');
      }, function () { toast('复制失败，请重试', 'warn'); });
      return;
    }
    try {
      var blob = new Blob([md], { type: 'text/markdown;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = safeName;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
      toast('已导出：' + safeName, 'ok');
    } catch (e) {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(md).then(function () {
          toast('已复制 Markdown 题解到剪贴板', 'ok');
        }, function () { toast('导出失败', 'warn'); });
      } else {
        toast('当前环境不支持下载，请重试', 'warn');
      }
    }
  }

  /* ---------------------------------------------------------------- 启动 */
  function boot() {
    bind();
    wireTabs();
    wireScanButton();
    wireAccounts();
    window.HFUTYktReloadAccounts = loadAccounts;
    var setBtn = $('btnSettings');
    if (setBtn) {
      setBtn.addEventListener('click', function () { loadAccounts(); });
    }
    loadAccounts();
    pull();
    // 前台保持状态同步；后台息屏由后端守护线程兜底，避免 WebView 空转耗电
    TimerHub.every('ykt.pull', 15000, pull);
    // 首屏补拉一次探测状态；后续由 ppt-guard.js 的 12s /api/autosign/state 推送
    // applyProbeState（零额外请求，且只在状态变化时重绘）。
    refreshProbeState();
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { pull(); }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  wireSideGrip();

  function firstPendingYktLesson() {
    if (!Array.isArray(state.lessons)) { return null; }
    for (var i = 0; i < state.lessons.length; i++) {
      var L = state.lessons[i];
      if (L && L.lessonId && !L.checkedAt) { return L; }
    }
    return null;
  }

  function hasPendingLesson() {
    return !!(state.loggedIn && firstPendingYktLesson());
  }

  function signLiveQr(qrUrl, opts) {
    if (!state.loggedIn) {
      toast('识别到雨课堂签到码，请先登录雨课堂', 'warn', 'live-grab-qr');
      return Promise.resolve({ ok: false, error: 'not_logged_in' });
    }
    var isMulti = !!(opts && opts.mode === 'multi' && Array.isArray(opts.accountIds) && opts.accountIds.length);
    var active = firstPendingYktLesson() || (isMulti ? currentYktLesson() : null);
    if (isMulti && active && active.lessonId) {
      toast('已识别雨课堂动态码，正在多账号 0.2~0.4s 错峰提交…', 'ok', 'live-grab-qr');
      return api('/api/ykt/fanout', {
        qrContent: String(qrUrl || ''),
        lessonId: String(active.lessonId || ''),
        classroomId: String(active.classroomId || ''),
        name: String(active.name || ''),
        includePrimary: !active.checkedAt,
        accountIds: opts.accountIds,
        staggerMinMs: 200,
        staggerMaxMs: 400
      }).then(function (r) {
        if (r && Array.isArray(r.results)) {
          var okCnt = r.signed || 0;
          var skipCnt = r.skipped || 0;
          var failCnt = r.results.length - okCnt - skipCnt;
          var parts = ['成功 ' + okCnt];
          if (skipCnt) { parts.push('跳过 ' + skipCnt); }
          if (failCnt > 0) { parts.push('未成 ' + failCnt); }
          toast('雨课堂多账号截帧签到：' + parts.join(' · '), okCnt > 0 ? 'ok' : 'warn', 'live-grab-qr');
          if (okCnt > 0 && window.HFUTFun && window.HFUTFun.playSignSound) { window.HFUTFun.playSignSound(); }
          if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
          pull();
          return r;
        }
        toast('雨课堂多账号签到失败：' + ((r && r.error) || '未知原因'), 'warn', 'live-grab-qr');
        return r || { ok: false };
      }, function () {
        toast('雨课堂多账号签到提交失败，请重试', 'warn', 'live-grab-qr');
        return { ok: false };
      });
    }
    // 只携带「未签到」的课堂 id；若列表里的课均已签或为空，则留空让后端
    // allow_lid_fetch=True 从二维码本身解析真实课号，避免错把新课 ticket 交到旧课。
    toast('已识别雨课堂动态码，正在提交…', 'ok', 'live-grab-qr');
    var payload = {
      qrContent: String(qrUrl || ''),
      lessonId: active ? String(active.lessonId || '') : '',
      classroomId: active ? String(active.classroomId || '') : '',
      name: active ? String(active.name || '') : '',
      fanout: isMulti
    };
    if (isMulti) { payload.accountIds = opts.accountIds; }
    return api('/api/ykt/scan_signin', payload).then(function (r) {
      if (r && r.ok) {
        var extra = (r.detail && r.detail !== '签到成功') ? ('（' + r.detail + '）') : '';
        toast('雨课堂签到成功！' + extra, 'ok', 'live-grab-qr');
        if (window.HFUTFun && window.HFUTFun.playSignSound) { window.HFUTFun.playSignSound(); }
        if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
        pull();
        return r;
      }
      if (r && r.qrExpired) {
        toast('这张雨课堂动态码刚过期，请再点一次「截帧识码」', 'warn', 'live-grab-qr');
        return r;
      }
      var reason = (r && (r.detail || r.error)) || '未知原因';
      toast('雨课堂签到未成功：' + reason, 'warn', 'live-grab-qr');
      return r || { ok: false };
    }, function () {
      toast('雨课堂签到提交失败，请重试', 'warn', 'live-grab-qr');
      return { ok: false };
    });
  }

  // 列表重绘后按钮可能被替换，每次 render 后补一次绑定并同步底部截帧按钮热态
  var _origRender = render;
  render = function () {
    _origRender.apply(null, arguments);
    try { wireScanButton(); } catch (e) { /* 忽略 */ }
    if (window.HFUTLivePlayer && typeof window.HFUTLivePlayer.syncGrabButtons === 'function') {
      try { window.HFUTLivePlayer.syncGrabButtons(); } catch (e) { /* 忽略 */ }
    }
  };

  window.HFUTYkt = { setSide: setSide, toggleSide: toggleSide, refresh: refresh,
                    setWidth: applySideWidth, showPanel: showPanel,
                    applyProbeState: applyProbeState,
                    hasPendingLesson: hasPendingLesson,
                    countLiveHelpers: countLiveHelpers,
                    openCxQrModeSheet: openCxQrModeSheet,
                    openLiveGrabModeSheet: openLiveGrabModeSheet,
                    signLiveQr: signLiveQr,
                    render: render, state: state };
})();