/* ============================================================================
   HFUTone · 学习通签到一栏
   只做界面与调用：协议在 web/server.py 的 /api/cx/* 后面，实现在
   src/cxapi.py（接口）与 src/cxsign.py（编排）。
   ========================================================================== */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

  var AUTO = { running: false, promptedCap: {} };

  var LOGIN_AT_KEY = 'hfutone.cx.loggedAt';

  var S = {
    loggedIn: false,
    profile: {},
    signs: [],
    courses: [],
    loaded: false,
    busy: false,
    error: '',
    // 账号被学习通风控限制：到 blockedUntil 前不发任何请求（2026-12-10 被封 24h）
    blockedUntil: 0,
    blockedText: '',
    // 登录成功时刻（毫秒）：60 秒内不自动扫，先让 IM 连上
    loggedAt: 0,
    timer: null,
    pollTimer: null
  };

  /* 登录 60 秒冷静期要跨页面重载：用 localStorage 记一下登录时刻，
     只有距现在不到 60 秒才恢复（更早的自然失效，不留后遗症）。 */
  (function restoreLoggedAt() {
    try {
      var v = parseInt(localStorage.getItem(LOGIN_AT_KEY) || '0', 10);
      if (v && (Date.now() - v) < 60000) { S.loggedAt = v; }
    } catch (e) { /* 隐私模式忽略 */ }
  })();

  /* ------------------------------------------------------------------ 工具 */
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function api(path, body) {
    var opt = body === undefined
      ? { cache: 'no-store' }        // 登录态之类的 GET 绝不能被浏览器缓存
      : {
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

  /* toast(msg, kind, id)：带 id 时复用同一个元素原地更新。
     截帧识码这类多步流程用同一个 id，屏幕不再一层叠一层。 */
  function toast(msg, kind, id) {
    if (typeof window.HFUTToast === 'function') {
      return window.HFUTToast(msg, kind, id);
    }
    var wrap = $('toasts');
    if (!wrap) { console.log('[cx]', msg); return null; }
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

  /* 互动模块复用同一套 toast：它传的是布尔 isErr，这里映射成 app.css 的语义类。 */
  window.cxToast = function (msg, isErr) {
    toast(msg, isErr ? 'err' : 'ok');
  };

  function refreshCxInteractions() {
    if (!S.loggedIn) {
      resetCxInteractions();
      return;
    }
    if (window.CxInteract && typeof window.CxInteract.refreshList === 'function') {
      window.CxInteract.refreshList();
    }
  }

  function resetCxInteractions() {
    if (window.CxInteract && typeof window.CxInteract.reset === 'function') {
      window.CxInteract.reset();
    }
  }

  function when(ts) {
    if (!ts) { return ''; }
    var d = new Date(Number(ts));
    if (isNaN(d.getTime())) { return ''; }
    var p = function (n) { return (n < 10 ? '0' : '') + n; };
    return p(d.getHours()) + ':' + p(d.getMinutes());
  }

  /* ------------------------------------------------------------ 状态渲染 */
  var TYPE_TEXT = {
    normal: '普通签到',
    qrcode: '二维码签到',
    pattern: '手势签到',
    location: '位置签到',
    code: '签到码'
  };

  function paintState() {
    var dot = $('cxDot');
    var status = $('cxStatus');
    var count = $('cxCount');

    var blocked = !!(S.blockedUntil && Date.now() < S.blockedUntil);
    // 封禁横幅：状态点/文字太轻，单独一条暖色提示把解除时间说清楚
    var bar = $('cxBlockBar');
    if (bar) {
      if (blocked) {
        bar.hidden = false;
        bar.textContent = (S.blockedText || '学习通账号受限')
          + '。受限期间不会发起任何请求，到点自动恢复。';
      } else {
        bar.hidden = true;
      }
    }
    if (dot) {
      // 和雨课堂那边同一套类名：dot ok / dot err / dot（灰）
      // 之前这里写的是 is-on / is-warn，那是 .ykt-row-state 的状态类，
      // 挂在 dot 上没有任何样式，所以登录了也一直是灰点。
      dot.className = 'dot' + (blocked ? ' err'
        : (S.loggedIn && !S.error ? ' ok' : (S.error ? ' err' : '')));
    }
    if (status) {
      if (blocked) {
        status.textContent = S.blockedText || '学习通账号受限，暂停请求';
      } else if (!S.loggedIn) {
        status.textContent = '未登录';
      } else if (S.busy) {
        status.textContent = '正在处理…';
      } else if (S.error) {
        status.textContent = S.error;
      } else {
        var who = S.profile.name || '已登录';
        status.textContent = who + (S.profile.school ? ' · ' + S.profile.school : '');
      }
    }
    if (count) {
      var live = liveSigns();
      var pending = live.length;
      count.textContent = pending
        ? (pending + ' 个待签')
        : (S.signs.length ? '全部已签或已截止' : '');
      var cTab = $('cxTabCount');
      if (cTab) {
        cTab.textContent = String(pending);
        cTab.hidden = pending <= 0;
      }
      if (window.HFUTSyncUnread) { window.HFUTSyncUnread('cx', pending); }
    }

    if ($('cxLoginBtn')) { $('cxLoginBtn').hidden = S.loggedIn; }
    if ($('cxLogout')) { $('cxLogout').hidden = !S.loggedIn; }
    if ($('cxScanBtn')) { $('cxScanBtn').disabled = !S.loggedIn || S.busy || blocked; }
    if ($('cxSignAll')) {
      var auto = liveSigns().filter(function (x) { return x.canAuto; }).length;
      $('cxSignAll').disabled = !S.loggedIn || S.busy || !auto || blocked;
      $('cxSignAll').textContent = auto ? '一键签到（' + auto + '）' : '一键签到';
    }
    syncLiveGrabButtons();
  }

  var grabBusy = false;

  function syncLiveGrabButtons() {
    if (window.HFUTLivePlayer && typeof window.HFUTLivePlayer.syncGrabButtons === 'function') {
      window.HFUTLivePlayer.syncGrabButtons(grabBusy);
      return;
    }
    var qrCount = S.loggedIn
      ? liveSigns().filter(function (x) { return x.signType === 'qrcode'; }).length
      : 0;
    var isHot = qrCount > 0;
    var label = grabBusy ? '识别中…' : (isHot ? '截帧签到' : '截帧识码');
    var tip = isHot
      ? '检测到进行中的签到，点击立即截帧提交'
      : '点击识别当前画面里的学习通或雨课堂签到二维码';
    ['androidLiveGrabBtn', 'liveZoomGrab'].forEach(function (id) {
      var btn = $(id);
      if (!btn) { return; }
      btn.classList.toggle('is-idle', !isHot && !grabBusy);
      btn.classList.toggle('is-hot', isHot && !grabBusy);
      btn.classList.toggle('is-busy', grabBusy);
      btn.setAttribute('title', tip);
      btn.setAttribute('aria-label', label);
      var sp = btn.querySelector('span');
      if (sp) { sp.textContent = label; }
    });
  }

  function hasPendingQrSign() {
    return !!(S.loggedIn && liveSigns().some(function (x) { return x.signType === 'qrcode'; }));
  }

  function liveSigns() {
    // 只留还能签的：已签的排除，过了截止时间（endTime）的排除。
    // 扫描是一次性的快照，老师在 5 秒窗口里发的签到，等界面渲染出来
    // 往往就过了截止时间——不在渲染时再判一次，界面就会出现
    // "已截止却还显示待签"的假象。
    var now = Date.now();
    return (S.signs || []).filter(function (x) {
      if (x.signed || x.ended) { return false; }
      if (x.endTime && now > x.endTime) { return false; }
      return true;
    });
  }

  function paintList() {
    var box = $('cxSigns');
    if (!box) { return; }
    if (!S.loggedIn) {
      box.innerHTML = '<p class="ykt-empty">登录后这里会列出进行中的签到。</p>';
      return;
    }
    var rows = liveSigns();
    if (!rows.length) {
      box.innerHTML = '<p class="ykt-empty">'
        + (S.loaded ? '当前没有可签的签到。' : '点「刷新签到」看看有没有。')
        + '</p>';
      return;
    }

    var hasCamScan = !!(window.HFUTAndroid && window.HFUTAndroid.decodeQrFrame);
    box.innerHTML = rows.map(function (x) {
      var i = S.signs.indexOf(x);
      var label = TYPE_TEXT[x.signType] || x.signType;
      var stateText, cls;
      if (x.signed) {
        stateText = x.statusText || '已签到';
        cls = 'is-on';
      } else if (x.missing && x.missing.length) {
        stateText = '需' + x.missing.join(' · ');
        cls = 'is-warn';
      } else {
        stateText = '可直接签';
        cls = 'is-off';
      }

      // 去掉与类型标签重复的标题（例如标签已是「二维码签到」，副标题不再重复写一遍）
      var rawName = String(x.name || x.desc || '').trim();
      var extraName = (rawName && rawName !== label) ? rawName : '';
      var metaParts = [];
      if (x.startTime) { metaParts.push(when(x.startTime)); }
      if (extraName) { metaParts.push(esc(extraName)); }
      if (x.place) { metaParts.push(esc(x.place)); }
      if (x.fromChat) { metaParts.push('来自班级群'); }
      var metaHtml = metaParts.join(' · ');

      var isQr = (x.signType === 'qrcode');
      var camBtn = (hasCamScan && isQr && !x.ended)
        ? ('<button data-act="camscan" data-i="' + i + '" type="button" class="'
            + (x.signed ? 'is-qr-cta' : 'is-qr-primary') + '">'
            + (x.signed ? '扫码帮签' : '扫码签到') + '</button>')
        : '';
      var btn;
      if (x.signed) {
        btn = '<button type="button" class="cx-sign-btn is-done" disabled>已签到 ✓</button>' + camBtn;
      } else if (camBtn) {
        // 安卓端二维码卡片只留唯一主按钮「扫码签到」，与雨课堂同款，不再叠「去签到 →」
        btn = camBtn;
      } else if (x.missing && x.missing.length) {
        btn = '<button data-act="sign" data-i="' + i + '" type="button" class="cx-sign-btn is-need">去签到 →</button>';
      } else {
        btn = '<button data-act="sign" data-i="' + i + '" type="button" class="cx-sign-btn is-ready">立即签到</button>';
      }

      return ''
        + '<div class="ykt-row cx-card" data-i="' + i + '">'
        +   '<div class="ykt-row-main">'
        +     '<div class="ykt-row-name">'
        +       '<span class="cx-course-name">' + esc(x.courseName || '') + '</span>'
        +       '<span class="cx-tag">' + esc(label) + '</span>'
        +     '</div>'
        +     (metaHtml ? '<div class="ykt-row-meta">' + metaHtml + '</div>' : '')
        +   '</div>'
        +   '<span class="ykt-row-state ' + cls + '">' + esc(stateText) + '</span>'
        +   '<div class="ykt-row-btns">' + btn + '</div>'
        + '</div>';
    }).join('');
  }

  function apply(d) {
    if (!d) { return; }
    S.loggedIn = !!d.loggedIn;
    S.profile = d.profile || {};
    S.signs = d.signs || [];
    S.courses = d.courses || [];
    S.error = d.error || '';
    // 后端在签到/IM 等请求里发现的封禁，靠 12 秒一次的状态轮询同步到前端，
    // 不必等一次扫描才显示横幅（登录后 60 秒静默期内尤其需要）。
    if (typeof d.blockedUntil === 'number') {
      S.blockedUntil = d.blockedUntil;
      S.blockedText = d.blockedText || '';
    }
    if (S.signs.length) { S.loaded = true; }
    paintState();
    paintList();
    promptCaptchaIfNeeded();
    refreshCxInteractions();
  }

  function refresh() {
    return api('/api/cx/state').then(apply);
  }

  /* --------------------------------------------------------------- 登录 */
  var QR = { uuid: '', timer: 0, mode: 'qr' };

  function qrMode(mode) {
    QR.mode = mode;
    var tabs = document.querySelectorAll('.cx-login-tab');
    Array.prototype.forEach.call(tabs, function (b) {
      var on = b.getAttribute('data-mode') === mode;
      b.classList.toggle('is-on', on);
      b.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    if ($('cxQrPane')) { $('cxQrPane').hidden = mode !== 'qr'; }
    if ($('cxPwdPane')) { $('cxPwdPane').hidden = mode !== 'pwd'; }
    if ($('cxLoginSubmit')) { $('cxLoginSubmit').hidden = mode !== 'pwd'; }
    if (mode === 'qr') {
      if (!QR.uuid) { qrFetch(); }
      var el = $('cxQrRefresh');
      if (el && !QR.uuid) { el.textContent = '取二维码'; }
    } else {
      qrStop();
      var phone = $('cxPhone');
      if (phone) { setTimeout(function () { phone.focus(); }, 60); }
    }
  }

  function qrStop() {
    if (QR.timer) { clearInterval(QR.timer); QR.timer = 0; }
  }

  function qrFetch() {
    qrStop();
    var img = $('cxQrImg');
    var hint = $('cxQrHint');
    var msg = $('cxQrMsg');
    if (msg) { msg.textContent = ''; }
    if (img) { img.hidden = true; }
    if (hint) { hint.textContent = '正在取二维码（超星那边要 3~5 秒）…'; }
    var qrUrl = '/api/cx/qr';
    if (cxLoginMode === 'add') {
      var addRemark = $('cxAddRemark');
      qrUrl = '/api/cx/qr/new?mode=add'
        + (addRemark && String(addRemark.value || '').trim()
           ? '&remark=' + encodeURIComponent(String(addRemark.value).trim()) : '');
    }
    api(qrUrl).then(function (d) {
      if (!d || !d.ok || !d.uuid) {
        if (hint) { hint.textContent = '取二维码失败'; }
        if (msg) { msg.textContent = (d && d.error) || '请重试'; }
        return;
      }
      QR.uuid = d.uuid;
      if (img) {
        // 图片单独请求，和轮询并行；不再等后端把图也取回来
        img.src = d.img || ('/api/cx/qr/img?uuid=' + encodeURIComponent(d.uuid)
                            + '&t=' + Date.now());
        img.hidden = false;
      }
      if (hint) { hint.textContent = '打开手机学习通 → 右上角扫一扫'; }
      QR.timer = setInterval(qrPoll, 2000);
    }).catch(function (e) {
      if (hint) { hint.textContent = '取二维码失败'; }
      if (msg) { msg.textContent = String(e); }
    });
  }

  function qrPoll() {
    if (!QR.uuid) { qrStop(); return; }
    var pollMode = cxLoginMode;
    api('/api/cx/qr/poll' + (pollMode === 'add' ? '?mode=add' : '')).then(function (d) {
      var msg = $('cxQrMsg');
      if (!d) { return; }
      if (d.state === 'ok') {
        qrStop();
        QR.uuid = '';
        if (pollMode === 'add') {
          toast('副账号已添加', 'ok');
          resetCxLoginMode();
          closeLogin();
          loadCxAccounts();
          return;
        }
        // poll 的响应里已经带着登录态了，先用它把界面刷出来，
        // 别指望 refresh() 那一趟——它没回来之前界面还是「未登录」。
        // P2-6（余项）：扫码登录成功后账号池多了一条，同步刷新列表
        loadCxAccounts();
        if (d.loggedIn) {
          S.loggedIn = true;
          S.profile = d.profile || {};
          S.error = '';
          S.loggedAt = Date.now();
          try { localStorage.setItem(LOGIN_AT_KEY, String(S.loggedAt)); } catch (e) {}
        }
        closeLogin();
        paintState();
        toast('学习通登录成功', 'ok');
        // 登录成功不再立刻全量扫：新设备 + 刚登录 + 全量请求 = 风控最爱
        // （2026-12-10 清数据重登就是这样被封 24 小时的）。
        // 只拉一次轻量的状态，签到交给 IM 推送。
        refresh();
        return;
      }
      if (d.state === 'scanned') {
        if (msg) { msg.textContent = '已扫码，请在手机上点确认'; }
        return;
      }
      if (d.state === 'fail' || d.state === 'error') {
        qrStop();
        QR.uuid = '';
        if (msg) { msg.textContent = d.message || '登录失败，重新取一张'; }
        return;
      }
      if (d.state === 'expired') {
        // 码失效了不能干等：自动换一张，和手机上扫码 App 的行为一致
        qrStop();
        QR.uuid = '';
        if (msg) { msg.textContent = '二维码已失效，正在换一张…'; }
        setTimeout(qrFetch, 400);
        return;
      }
    }).catch(function () { /* 轮询失败就等下一轮 */ });
  }

  function openLogin(initialMode) {
    if ($('cxLoginMsg')) { $('cxLoginMsg').textContent = ''; }
    if ($('cxLoginBackdrop')) { $('cxLoginBackdrop').classList.add('open'); }
    QR.uuid = '';
    // P2-1（2026-12-17 审查）：原先固定 qrMode('qr')，即便紧接着要切到密码模式，
    // 二维码请求也已经在路上，白打两次超星接口，还会在密码输入期间每 2 秒轮询。
    // 现在允许调用方指定初始模式。
    qrMode(initialMode || 'qr');
  }

  function closeLogin() {
    qrStop();
    if ($('cxLoginBackdrop')) { $('cxLoginBackdrop').classList.remove('open'); }
    resetCxLoginMode();
  }

  function submitLogin() {
    if (cxLoginMode === 'add') {
      submitCxAddByPassword();
      return;
    }
    var phone = ($('cxPhone') && $('cxPhone').value || '').trim();
    var pwd = ($('cxPassword') && $('cxPassword').value || '');
    var msg = $('cxLoginMsg');
    if (!phone || !pwd) {
      if (msg) { msg.textContent = '手机号和密码都要填'; }
      return;
    }
    S.busy = true;
    paintState();
    if (msg) { msg.textContent = '登录中…'; }
    api('/api/cx/login', { phone: phone, password: pwd,
    mode: (cxLoginMode === 'add' ? 'add' : 'normal') }).then(function (d) {
      S.busy = false;
      if (d && d.ok) {
        if ($('cxPassword')) { $('cxPassword').value = ''; }
        closeLogin();
        S.loggedAt = Date.now();
        try { localStorage.setItem(LOGIN_AT_KEY, String(S.loggedAt)); } catch (e) {}
        toast('学习通登录成功', 'ok');
        if (window.HFUToneIM) { try { window.HFUToneIM.connect(true); } catch (e) { /* 忽略 */ } }
        // P2-6（2026-12-17 审查）：登录成功后账号池里多了一条，
        // 不刷新的话设置页仍显示「暂无已保存账号」，要整页重载才出现。
        loadCxAccounts();
        // 同上：刚登录不触发全量扫描，避免被当机器人
        refresh();
      } else {
        if (msg) { msg.textContent = (d && d.error) || '登录失败'; }
        paintState();
      }
    });
  }

  /* --------------------------------------------------------------- 扫描 */
  /* 自动签到开关存在 settings.json 里（cx.autoSign）。
     设置面板改完会调 window.cxApplySettings 把新值同步过来。 */
  function loadAutoCfg() {
    api('/api/settings').then(function (d) {
      if (d && d.settings) { applySettings(d.settings); }
    }).catch(function () { /* 拿不到就用默认：刷新开、签到关 */ });
  }

  function applySettings(cfg) {
    var cx = (cfg || {}).cx || {};
    S.cfg = { autoSign: !!cx.autoSign };
    if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
  }

  window.cxApplySettings = applySettings;

  // 手动刷新的最短间隔（毫秒）：连点也只有一轮真正发请求
  var SCAN_THROTTLE_MS = 10000;
  // 登录成功后多久内不自动扫（毫秒）：等 IM 连上，别让新设备立刻发请求
  function activeGrabToastId() {
    if (document.querySelector('#toasts [data-toast-id="live-grab-qr"]')) { return 'live-grab-qr'; }
    if (document.querySelector('#toasts [data-toast-id="cx-grab-qr"]')) { return 'cx-grab-qr'; }
    if (document.querySelector('#toasts [data-toast-id="cx-live-qr"]')) { return 'cx-live-qr'; }
    return '';
  }

  var LOGIN_QUIET_MS = 60000;
  var lastForceScanAt = 0;
  var scanSeq = 0;

  function doScan(useCache, opts) {
    var o = opts || {};
    var tid = o.toastId || '';
    if (!S.loggedIn) { return Promise.resolve(); }
    if (S.blockedUntil && Date.now() < S.blockedUntil) {
      // 只有手动刷新才提示；启动/切面板的自动扫描静默，信息已在横幅里
      if (useCache === false) { toast(S.blockedText || '学习通账号受限中', 'warn', tid); }
      return Promise.resolve({ skipped: 'blocked' });
    }
    var nowMs = Date.now();
    // 刚登录 60 秒内不自动扫：让 IM 先连上，避免「新设备 + 登录后立刻暴走」
    // 这个最像机器人的特征（2026-12-10 就是这样被封 24 小时）。
    // 用户手动点刷新（useCache === false）允许绕过。
    if (useCache !== false && S.loggedAt
        && (nowMs - S.loggedAt) < LOGIN_QUIET_MS) {
      return Promise.resolve({ skipped: 'quiet' });
    }
    // useCache=false 表示用户手动点了刷新：10 秒内重复点直接复用上一轮结果
    if (!useCache && (nowMs - lastForceScanAt) < SCAN_THROTTLE_MS) {
      // 静默返回会让用户以为按钮坏了，明确告诉他还要等几秒
      var waitSec = Math.ceil((SCAN_THROTTLE_MS - (nowMs - lastForceScanAt)) / 1000);
      if (!o.silentSkip) { toast('刚刷新过，' + waitSec + ' 秒后可再刷', 'warn', tid); }
      return Promise.resolve({ skipped: 'throttle', waitSec: waitSec });
    }
    if (!useCache) { lastForceScanAt = nowMs; }
    var seq = ++scanSeq;
    S.busy = true;
    S.error = '';
    paintState();
    // 第一次先扫「已激活」的课，几秒出结果；未激活的课程后端会后台补扫，
    // 下一轮刷新自然带上。用户不用干等十几秒。
    // useCache=true：自动轮询 / 切面板时用后端 90 秒缓存，别每 60 秒重扫一遍。
    var body = { force: !useCache };
    if (!S.loaded) { body.fast = 1; }
    return api('/api/cx/scan', body).then(function (d) {
      // 并发保护：若期间已有更新一轮 doScan 发出，忽略旧快照，避免提前清 S.busy 或回写旧列表
      if (seq !== scanSeq) { return; }
      S.busy = false;
      if (d && typeof d.blockedUntil === 'number') {
        S.blockedUntil = d.blockedUntil;
        S.blockedText = d.blockedText || '';
      }
      if (d && d.ok) {
        S.signs = d.signs || [];
        S.courses = d.courses || [];
        S.loaded = true;
        S.error = '';
      } else {
        S.error = (d && d.error) || '扫描失败';
      }
      paintState();
      paintList();
      refreshCxInteractions();
      if (d && d.ok) { autoSignIfEnabled(); }
    });
  }

  /* 自动签到已统一交由后端 AutoSignEngine（IM 事件秒签 + 零轮询，桌面与安卓通用）。
     这里只在前端刷新发现尚有可自动项时唤醒后端处理一次，避免前后端并发重复提交；
     若遇到需要验证码（showVCode=1）的签到，则自动弹出可见的滑动验证框交由用户手动完成。 */
  function promptCaptchaIfNeeded() {
    if (!S.cfg || !S.cfg.autoSign) { return; }
    if (document.hidden) { return; }
    if (document.querySelector('.backdrop.open')) { return; }
    var capItems = liveSigns().filter(function (x) {
      if (x.signed || !x.needCaptcha) { return false; }
      if (AUTO.promptedCap[x.activeId]) { return false; }
      // 只对除验证码外已具备条件的普通/位置签到主动弹窗
      if (x.signType !== 'normal' && x.signType !== 'location') { return false; }
      var miss = x.missing || [];
      return miss.indexOf('位置') < 0;
    });
    if (!capItems.length) { return; }
    var it = capItems[0];
    AUTO.promptedCap[it.activeId] = true;
    toast((it.courseName || '学习通') + ' · ' + (it.name || '签到') + ' 需要完成滑动验证', 'warn');
    capOpen(it.url || 'https://mobilelearn.chaoxing.com/', function (v) {
      signOne(it, { validate: v });
    }, true);
  }

  function autoSignIfEnabled() {
    if (!S.cfg || !S.cfg.autoSign) { return; }
    if (AUTO.running) { return; }
    var targets = liveSigns().filter(function (x) { return x.canAuto && !x.signed; });
    if (!targets.length) {
      promptCaptchaIfNeeded();
      return;
    }
    AUTO.running = true;
    api('/api/autosign/trigger', { platform: 'cx' }).then(function (d) {
      AUTO.running = false;
      if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
      if (d && d.cx && d.cx.signed) {
        toast('后端已自动签到 ' + d.cx.signed + ' 条', 'ok');
        refresh().then(promptCaptchaIfNeeded);
      } else {
        promptCaptchaIfNeeded();
      }
    }, function () {
      AUTO.running = false;
    });
  }

  /* 自动刷新已移除：签到改由后端 IM 实时推送驱动，前端不再定时全量扫描。
     保留的扫描入口只有：页面加载一次、切到学习通 tab（15 秒节流）、
     手动点「刷新签到」（10 秒节流）、截帧识码后补扫。 */

  /* 用户正在手动操作（签到/取验证码）时，把自动扫描按住，
     免得抢同一条 HTTP 通道让人干等。 */


  /* --------------------------------------------------------- 签到与补输入 */

  /* ---------------------------------------------------- 滑块验证码
     学习通的 showVCode=1 要求先过 captcha.chaoxing.com 的滑块，换到 validate
     才允许签到。取图/验图都走后端（图片要用 Referer，前端跨域拿不到）。

     x 的算法照 course_helper：把拖到的位置换算成设计稿坐标，再乘 280/264 减 8，
     得到缺口左边界（原图像素）。 */
  var CAP = { token: "", iv: "", ts: 0, referer: "", onOk: null, x: 0, dragging: false,
              gap: null, autoLeft: null, autoSubmit: false, autoTries: 0,
              bgImg: null, slImg: null, bgW: 320 };

  function capReset() {
    var slice = $("cxCapSlice");
    if (slice) { slice.style.left = "0px"; }
    CAP.x = 0;
    CAP.gap = null;
    CAP.autoLeft = null;
    var msg = $("cxCapMsg");
    if (msg) { msg.textContent = ""; msg.className = "err-line"; }
  }

  /* 把一张图加载成 <img>，再写进页面。返回 Image，识别要用它的自然尺寸。 */
  function capSetImage(el, src) {
    return new Promise(function (resolve, reject) {
      if (!src) { reject(new Error("没有图")); return; }
      var im = new Image();
      im.onload = function () { if (el) { el.src = src; } resolve(im); };
      im.onerror = function () { reject(new Error("图片加载失败")); };
      im.src = src;
    });
  }

  /* 安卓的 chaquopy 只有标准库，没有图像解码器；浏览器两端都可用，
     所以缺口识别走 canvas 取像素 + cxgap.js。 */
  function capPixels(img) {
    var w = img.naturalWidth || img.width;
    var h = img.naturalHeight || img.height;
    var c = document.createElement("canvas");
    c.width = w; c.height = h;
    var g = c.getContext("2d", { willReadFrequently: true });
    g.drawImage(img, 0, 0);
    return g.getImageData(0, 0, w, h);
  }

  function capDetect() {
    if (!CAP.bgImg || !CAP.slImg || !window.CxGap) { return null; }
    try {
      var b = capPixels(CAP.bgImg);
      var s = capPixels(CAP.slImg);
      return window.CxGap.find(b.data, b.width, b.height,
                               s.data, s.width, s.height);
    } catch (e) {
      return null;
    }
  }

  /* 拼图块摆到缺口位置：缺口左边界减去形状在切图里的左留白。 */
  function capAutoPlace(g) {
    var stage = $("cxCapStage");
    var slice = $("cxCapSlice");
    if (!stage || !slice || !stage.clientWidth) { return false; }
    var scale = stage.clientWidth / (g.bgW || 320);
    var left = (g.x - g.x0) * scale;
    var maxLeft = Math.max(0, stage.clientWidth - slice.clientWidth);
    left = Math.max(0, Math.min(maxLeft, left));
    slice.style.left = left + "px";
    CAP.gap = g;
    CAP.autoLeft = left;
    CAP.x = left;
    return true;
  }

  function capLoad(then, manualOnly) {
    capReset();
    var bg = $("cxCapBg");
    var slice = $("cxCapSlice");
    if (bg) { bg.removeAttribute("src"); }
    if (slice) { slice.removeAttribute("src"); }
    var msg = $("cxCapMsg");
    if (msg) { msg.textContent = "正在取验证码…"; }
    api("/api/cx/captcha/start?referer=" + encodeURIComponent(CAP.referer)).then(function (d) {
      if (!d || !d.ok) {
        if (msg) { msg.textContent = (d && d.error) || "取验证码失败"; }
        return;
      }
      CAP.token = d.token; CAP.iv = d.iv; CAP.ts = d.ts;
      CAP.originalWidth = d.width || 320;
      return Promise.all([capSetImage(bg, d.bg), capSetImage(slice, d.slice)])
        .then(function (imgs) {
          CAP.bgImg = imgs[0];
          CAP.slImg = imgs[1];
          CAP.bgW = imgs[0].naturalWidth || 320;
          if (manualOnly) {
            if (msg) { msg.textContent = "请手动把拼图拖到缺口处，然后点「验证」"; }
            if (then) { then(false); }
            return;
          }
          var g = capDetect();
          if (g && g.ok && capAutoPlace(g)) {
            if (msg) { msg.textContent = "已自动识别缺口，正在验证…"; }
            if (then) { then(true); }
          } else {
            if (msg) {
              msg.textContent = g && g.reason ? g.reason
                : "没能自动识别缺口，把拼图拖到缺口处再点「验证」";
            }
            if (then) { then(false); }
          }
        });
    }).catch(function (e) {
      if (msg) { msg.textContent = "取验证码失败：" + e; }
    });
  }

  /* 自动模式下的「识别完就提交」；人工接管后不再自动点。 */
  function capAutoAfterLoad(found) {
    if (!found || !CAP.autoSubmit) { return; }
    setTimeout(function () { if (CAP.autoSubmit) { capSubmit(); } }, 240);
  }

  function capShow() {
    var b = $("cxCapBackdrop");
    if (b) { b.classList.add("open"); }
  }

  function capHide() {
    var b = $("cxCapBackdrop");
    if (b) { b.classList.remove("open"); }
  }

  function capOpen(referer, onOk, manualOnly) {
    CAP.referer = referer || "https://mobilelearn.chaoxing.com/";
    CAP.onOk = onOk;
    CAP.autoSubmit = !manualOnly;
    CAP.autoTries = 0;
    capShow();
    capLoad(manualOnly ? null : capAutoAfterLoad, !!manualOnly);
  }

  function capDragStart(e) {
    CAP.dragging = true;
    CAP.autoSubmit = false;       // 人工开始拖了，就别再自动提交
    CAP.autoLeft = null;          // 位置不再是自动对位那个，提交改走人工换算
    CAP.startX = e.clientX != null ? e.clientX : (e.touches && e.touches[0].clientX) || 0;
    CAP.baseLeft = parseFloat(($("cxCapSlice") || {}).style.left) || 0;
  }

  function capDragMove(e) {
    if (!CAP.dragging) { return; }
    var stage = $("cxCapStage");
    var slice = $("cxCapSlice");
    if (!stage || !slice) { return; }
    var cx0 = e.clientX != null ? e.clientX : (e.touches && e.touches[0].clientX) || 0;
    var maxLeft = stage.clientWidth - slice.clientWidth;
    var left = Math.max(0, Math.min(maxLeft, CAP.baseLeft + (cx0 - CAP.startX)));
    slice.style.left = left + "px";
    CAP.x = left;
    if (e.cancelable) { e.preventDefault(); }
  }

  function capDragEnd() { CAP.dragging = false; }

  function capSubmit() {
    var stage = $("cxCapStage");
    var slice = $("cxCapSlice");
    var msg = $("cxCapMsg");
    if (!stage || !slice || !CAP.token) {
      if (msg) { msg.textContent = "验证码还没加载好"; }
      return;
    }
    var left = parseFloat(slice.style.left) || 0;
    var x;
    if (CAP.gap && CAP.autoLeft != null && Math.abs(left - CAP.autoLeft) < 2) {
      // 自动对位：x - x0 就是服务端要的值，不走 280/264-8 的经验公式。
      // 那条公式把人工对位换算过来偏约 4px，只是碰巧落在容差内。
      var ow = CAP.originalWidth || CAP.bgW || 320;
      x = (CAP.gap.x - CAP.gap.x0) * (ow / (CAP.bgW || 320));
    } else {
      // 人工拖动：沿用 course_helper 的公式，一步不少
      //   显示位置 -> 设计稿(320 宽) -> 缺口左边界(乘 280/264 再减 8) -> 原图坐标
      var design = left * (320 / stage.clientWidth);
      var cutout = design * (280 / 264) - 8;
      var ow2 = CAP.originalWidth || 320;
      x = cutout * (ow2 / 320);
    }
    if (x < 0) { x = 0; }
    if (msg) { msg.textContent = "正在验证…"; }
    api("/api/cx/captcha/verify", {
      x: Math.round(x), token: CAP.token, iv: CAP.iv, ts: CAP.ts, referer: CAP.referer
    }).then(function (d) {
      if (d && d.ok && d.validate) {
        capHide();
        var cb = CAP.onOk; CAP.onOk = null;
        CAP.autoSubmit = false;
        if (cb) { cb(d.validate); }
      } else {
        var why = (d && d.error) || "验证没通过";
        if (CAP.autoSubmit && CAP.autoTries < 2) {
          CAP.autoTries++;
          if (msg) { msg.textContent = why + "，自动换一张再试…"; }
          capLoad(capAutoAfterLoad);
          return;
        }
        CAP.autoSubmit = false;
        if (msg) { msg.textContent = why + "，手动把拼图拖到缺口再试"; }
        capLoad();
      }
    }).catch(function (e) {
      if (msg) { msg.textContent = "验证失败：" + e; }
    });
  }

  /* 手机原图五六 MB，直接 POST 会卡；长边压到 1600 再转 JPEG。
     二维码解码只需要像素，不需要原始分辨率。 */
  function compressImage(file, maxSide, quality) {
    return new Promise(function (resolve, reject) {
      var fr = new FileReader();
      fr.onload = function () {
        var img = new Image();
        img.onload = function () {
          var w = img.width, h = img.height;
          var s = Math.min(1, maxSide / Math.max(w, h));
          var canvas = document.createElement('canvas');
          canvas.width = Math.max(1, Math.round(w * s));
          canvas.height = Math.max(1, Math.round(h * s));
          canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
          try {
            resolve(canvas.toDataURL('image/jpeg', quality));
          } catch (e) {
            reject(e);
          }
        };
        img.onerror = reject;
        img.src = String(fr.result || '');
      };
      fr.onerror = reject;
      fr.readAsDataURL(file);
    });
  }

  function askInput(kind, lead, placeholder, onOk, onImage) {
    if (!$('cxInputBackdrop')) { return; }
    $('cxInputTitle').textContent = '补充' + kind;
    $('cxInputLead').textContent = lead || '';
    $('cxInputValue').value = '';
    $('cxInputValue').placeholder = placeholder || '';
    $('cxInputMsg').textContent = '';
    $('cxInputBackdrop').classList.add('open');
    $('cxInputBackdrop').dataset.kind = kind;

    var submit = function () {
      var v = ($('cxInputValue').value || '').trim();
      if (!v) { $('cxInputMsg').textContent = '还没填'; return; }
      $('cxInputBackdrop').classList.remove('open');
      onOk(v);
    };
    var btn = $('cxInputSubmit');
    if (btn) { btn.onclick = submit; }
    var inp = $('cxInputValue');
    if (inp) {
      inp.onkeydown = function (e) { if (e.key === 'Enter') { submit(); } };
      setTimeout(function () { inp.focus(); }, 60);

      /* 二维码签到可以直接粘截图：剪贴板里有图就读成 dataURL 交给后端解码，
         省掉「先存文件→再扫码→再抄链接」那一圈。拖进来同样接。 */
      var takeImage = function (file) {
        if (!file || !onImage) { return false; }
        var fr = new FileReader();
        fr.onload = function () {
          $('cxInputBackdrop').classList.remove('open');
          onImage(String(fr.result || ''));
        };
        fr.readAsDataURL(file);
        return true;
      };
      inp.onpaste = function (e) {
        var items = (e.clipboardData && e.clipboardData.items) || [];
        for (var i = 0; i < items.length; i++) {
          if (items[i].type && items[i].type.indexOf('image') === 0) {
            e.preventDefault();
            takeImage(items[i].getAsFile());
            return;
          }
        }
      };
      inp.ondragover = function (e) { if (onImage) { e.preventDefault(); } };
      inp.ondrop = function (e) {
        if (!onImage) { return; }
        e.preventDefault();
        var files = (e.dataTransfer && e.dataTransfer.files) || [];
        if (files.length) { takeImage(files[0]); }
      };
    }

    // 手机端 paste 事件通常只给文本，剪贴板里的图拿不到 —— 补一条拍照/选文件。
    var pickWrap = $('cxQrPickWrap');
    var fileInput = $('cxQrFile');
    var liveQrBtn = $('cxQrLiveBtn');
    if (pickWrap) {
      pickWrap.hidden = !onImage;
      var qrLink = pickWrap.querySelector('.cx-qr-link');
      if (qrLink) { qrLink.hidden = kind !== '二维码'; }
    }
    if (liveQrBtn) {
      liveQrBtn.hidden = !(kind === '二维码' && typeof window.HFUTLiveGrabFrame === 'function');
      liveQrBtn.disabled = false;
      liveQrBtn.textContent = '从直播截码';
      liveQrBtn.onclick = null;
    }
    if (fileInput) {
      fileInput.onchange = function () {
        var f = fileInput.files && fileInput.files[0];
        if (!f || !onImage) { return; }
        compressImage(f, 1600, 0.85).then(function (dataUrl) {
          $('cxInputBackdrop').classList.remove('open');
          onImage(dataUrl);
        }, function () {
          var msg = $('cxInputMsg');
          if (msg) { msg.textContent = '这张图读不出来，换一张试试'; }
        });
      };
    }
  }

  function mergeExtra(base, patch) {
    var out = {};
    Object.keys(base || {}).forEach(function (k) {
      if (base[k] !== undefined && base[k] !== '') { out[k] = base[k]; }
    });
    Object.keys(patch || {}).forEach(function (k) {
      if (patch[k] !== undefined) { out[k] = patch[k]; }
    });
    return out;
  }

  function locationKey(item) {
    return String((item && (item.courseId || item.courseName)) || '').slice(0, 48);
  }

  function stamp() {
    var d = new Date();
    return ('0' + (d.getMonth() + 1)).slice(-2) + '-' + ('0' + d.getDate()).slice(-2)
      + ' ' + ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
  }

  function rememberLocation(item, loc, addrSource) {
    var key = locationKey(item);
    if (!key || !loc) { return; }
    // 地址没反解出来时只记坐标：下次坐标能直接命中，地址留给老师填的
    // locationText，免得把「安大的坐标 + 工大的地址」这种矛盾存进记忆。
    var keepAddr = addrSource === 'local' ? '' : (loc.address || '');
    var one = {};
    one[key] = {
      address: keepAddr,
      lat: loc.lat,
      lng: loc.lng,
      at: stamp(),
      courseName: String(item.courseName || '').slice(0, 60)
    };
    api('/api/settings', { cx: { locationMemory: one } })
      .catch(function () { /* 记不住不影响这次签到 */ });
  }

  function openLocation(item, ex, d) {
    if (!window.CxLocation) { return; }
    var open = function (s) {
      var cx = (s && s.cx) || {};
      var key = locationKey(item);
      var mem = (cx.locationMemory || {})[key] || null;
      // 地址优先级：这次已填的 > 课程记忆 > 老师填的地址（item.place）> 默认地点。
      // 三角定位只改坐标，地址跟着老师那条走，页面才不会「地址工大、地图安大」。
      var place = (item && item.place) || '';
      var loc0 = cx.location || {};
      var cal = (d && d.calibrated) || null;
      var defaults;
      if (cal && cal.lat !== undefined && cal.lng !== undefined) {
        defaults = { address: cal.address || place || '', lat: cal.lat, lng: cal.lng };
      } else if (ex && ex.address) {
        defaults = { address: ex.address, lat: ex.lat, lng: ex.lng };
      } else {
        defaults = {
          address: (mem && mem.address) || place || loc0.address || '',
          lat: (mem && mem.lat) || loc0.lat || 0,
          lng: (mem && mem.lng) || loc0.lng || 0
        };
      }
      CxLocation.ask({
        mode: d ? 'retry' : 'need',
        item: item,
        locations: cx.locations || [],
        currentId: cx.locationId || '',
        memory: mem,
        defaults: defaults,
        reason: (d && d.detail) || '',
        probeAvailable: !!(d && d.probeAvailable),
        probeHint: (d && d.probeHint) || '',
        onOk: function (v) {
          if (v.remember) { rememberLocation(item, v); }
          signOne(item, mergeExtra(ex, {
            address: v.address, lat: v.lat, lng: v.lng, probe: !!v.probe
          }));
        }
      });
    };
    api('/api/settings').then(open, function () { open({}); });
  }

  /* ---------------------------------------------------- 人脸现场捕获（自动刷脸环）
     主流刷脸交互：圆形取景框 + 持续自动检测人脸/光线/清晰度/稳定性 + 进度环跑满
     自动抓拍提交；若服务端校验未通过则保持摄像头开启并自动进入下一轮重试，直到
     签到成功或用户取消。同时保留「立即抓拍」「相册/相机选图」「Ctrl+V 粘贴」兜底。 */
  var FACE_RING_LEN = 2 * Math.PI * 122; // 766.55
  var FACE = {
    stream: null,
    dataUrl: '',
    item: null,
    ex: null,
    timer: 0,
    busy: false,
    progress: 0,
    prevLuma: null,
    detector: null,
    detecting: false,
    autoTries: 0,
    sampleCanvas: null
  };

  function faceSetRing(pct, mode) {
    var fg = $('cxFaceRingFg');
    var stage = $('cxFaceStage');
    var pill = $('cxFacePill');
    var p = Math.max(0, Math.min(1, pct || 0));
    if (fg) {
      if (mode === 'busy') {
        fg.style.strokeDasharray = '';
        fg.style.strokeDashoffset = '';
      } else {
        fg.style.strokeDasharray = FACE_RING_LEN.toFixed(2);
        fg.style.strokeDashoffset = (FACE_RING_LEN * (1 - p)).toFixed(2);
      }
    }
    if (stage) {
      stage.classList.toggle('is-warn', mode === 'warn');
      stage.classList.toggle('is-busy', mode === 'busy');
      stage.classList.toggle('is-ok', mode === 'ok');
      stage.classList.toggle('is-locked', p > 0.08 && mode !== 'warn');
      stage.classList.toggle('is-scanning', !!FACE.stream && !FACE.busy && mode !== 'ok');
    }
    if (pill) {
      pill.classList.toggle('is-warn', mode === 'warn');
      pill.classList.toggle('is-busy', mode === 'busy');
      pill.classList.toggle('is-ok', mode === 'ok');
    }
  }

  function faceSetTip(tip, sub) {
    var lead = $('cxFaceLead');
    var msg = $('cxFaceMsg');
    if (lead && tip !== undefined) { lead.textContent = tip; }
    if (msg && sub !== undefined) { msg.textContent = sub; }
  }

  function faceStopLoop() {
    if (FACE.timer) {
      clearInterval(FACE.timer);
      FACE.timer = 0;
    }
    FACE.detecting = false;
    FACE.prevLuma = null;
  }

  function faceStopCamera() {
    faceStopLoop();
    if (FACE.stream) {
      try {
        FACE.stream.getTracks().forEach(function (t) { t.stop(); });
      } catch (e) { /* ignore */ }
      FACE.stream = null;
    }
    var v = $('cxFaceVideo');
    if (v) { v.srcObject = null; }
  }

  function faceSetPreview(dataUrl, showManualSubmit) {
    FACE.dataUrl = dataUrl || '';
    var v = $('cxFaceVideo');
    var img = $('cxFacePreview');
    var empty = $('cxFaceEmpty');
    var snap = $('cxFaceSnap');
    var retake = $('cxFaceRetake');
    var sub = $('cxFaceSubmit');
    if (FACE.dataUrl) {
      if (img) { img.src = FACE.dataUrl; img.hidden = false; }
      if (v) { v.hidden = true; }
      if (empty) { empty.hidden = true; }
      if (snap) { snap.hidden = true; }
      if (retake) { retake.hidden = false; }
      if (sub) { sub.hidden = !showManualSubmit; sub.disabled = false; }
    } else {
      if (img) { img.removeAttribute('src'); img.hidden = true; }
      if (v) { v.hidden = !FACE.stream; }
      if (empty) { empty.hidden = !!FACE.stream; }
      if (snap) { snap.hidden = !FACE.stream; }
      if (retake) { retake.hidden = true; }
      if (sub) { sub.hidden = true; sub.disabled = true; }
    }
  }

  function faceCaptureFrame() {
    var v = $('cxFaceVideo');
    if (!v || !v.videoWidth || !v.videoHeight) { return ''; }
    var w = v.videoWidth, h = v.videoHeight;
    var s = Math.min(1, 720 / Math.max(w, h));
    var c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(w * s));
    c.height = Math.max(1, Math.round(h * s));
    c.getContext('2d').drawImage(v, 0, 0, c.width, c.height);
    return c.toDataURL('image/jpeg', 0.88);
  }

  /* 轻量纯 Canvas 帧分析：采样圆框中心 96×96，算亮度、YCbCr 肤色占比、边缘清晰度与帧差稳定性。 */
  function faceAnalyzeCanvas(v) {
    var size = 96;
    if (!FACE.sampleCanvas) {
      FACE.sampleCanvas = document.createElement('canvas');
      FACE.sampleCanvas.width = size;
      FACE.sampleCanvas.height = size;
    }
    var g = FACE.sampleCanvas.getContext('2d', { willReadFrequently: true });
    var vw = v.videoWidth, vh = v.videoHeight;
    var side = Math.min(vw, vh);
    var sx = Math.round((vw - side) / 2);
    var sy = Math.round((vh - side) / 2);
    g.drawImage(v, sx, sy, side, side, 0, 0, size, size);
    var data = g.getImageData(0, 0, size, size).data;

    var count = 0, lumSum = 0, skinCount = 0, edgeSum = 0, diffSum = 0;
    var luma = new Uint8Array(size * size);
    var r2Max = (size * 0.42) * (size * 0.42);
    var cx0 = size / 2, cy0 = size / 2;

    for (var y = 0; y < size; y++) {
      for (var x = 0; x < size; x++) {
        var idx = y * size + x;
        var p = idx * 4;
        var r = data[p], gr = data[p + 1], b = data[p + 2];
        var yv = 0.299 * r + 0.587 * gr + 0.114 * b;
        luma[idx] = yv;
        var dx = x - cx0, dy = y - cy0;
        if (dx * dx + dy * dy > r2Max) { continue; }
        count++;
        lumSum += yv;
        var cb = 128 - 0.168736 * r - 0.331264 * gr + 0.5 * b;
        var cr = 128 + 0.5 * r - 0.418688 * gr - 0.081312 * b;
        if (yv > 45 && cb >= 77 && cb <= 127 && cr >= 133 && cr <= 173) {
          skinCount++;
        }
        if (x > 0 && y > 0) {
          edgeSum += Math.abs(yv - luma[idx - 1]) + Math.abs(yv - luma[idx - size]);
        }
        if (FACE.prevLuma) {
          diffSum += Math.abs(yv - FACE.prevLuma[idx]);
        }
      }
    }
    var motion = FACE.prevLuma ? (diffSum / Math.max(1, count)) : 99;
    FACE.prevLuma = luma;

    return {
      brightness: lumSum / Math.max(1, count),
      skinRatio: skinCount / Math.max(1, count),
      sharpness: edgeSum / Math.max(1, count),
      motion: motion
    };
  }

  /* 优先用浏览器原生 FaceDetector，不支持时平滑回退到 Canvas 启发式分析。 */
  function faceCheckFrame(v) {
    var m = faceAnalyzeCanvas(v);
    if (m.brightness < 45) {
      return Promise.resolve({ ok: false, mode: 'warn', tip: '光线偏暗，请面向光源' });
    }
    if (m.brightness > 238) {
      return Promise.resolve({ ok: false, mode: 'warn', tip: '画面过曝，请避开强背光' });
    }
    if (typeof window.FaceDetector === 'function') {
      if (!FACE.detector) {
        try {
          FACE.detector = new window.FaceDetector({ fastMode: true, maxDetectedFaces: 1 });
        } catch (e) {
          FACE.detector = false;
        }
      }
      if (FACE.detector) {
        return FACE.detector.detect(v).then(function (faces) {
          if (!faces || !faces.length) {
            return { ok: false, mode: 'warn', tip: '请把正脸放入圆框中' };
          }
          var box = faces[0].boundingBox;
          var vw = v.videoWidth || 1, vh = v.videoHeight || 1;
          var ratio = box.width / Math.min(vw, vh);
          var fx = (box.x + box.width / 2) / vw;
          var fy = (box.y + box.height / 2) / vh;
          if (ratio < 0.22) { return { ok: false, mode: 'warn', tip: '请靠近一点' }; }
          if (ratio > 0.85) { return { ok: false, mode: 'warn', tip: '请稍微离远一点' }; }
          if (Math.abs(fx - 0.5) > 0.24 || Math.abs(fy - 0.5) > 0.24) {
            return { ok: false, mode: 'warn', tip: '请把脸移到圆框中央' };
          }
          if (m.motion > 13) {
            return { ok: false, mode: 'warn', tip: '请保持头部静止…', soft: true };
          }
          return { ok: true, tip: '保持不动，正在识别…' };
        }).catch(function () {
          FACE.detector = false;
          return faceHeuristicJudge(m);
        });
      }
    }
    return Promise.resolve(faceHeuristicJudge(m));
  }

  function faceHeuristicJudge(m) {
    if (m.skinRatio < 0.14 || m.skinRatio > 0.86 || m.sharpness < 5.5) {
      return { ok: false, mode: 'warn', tip: '请把正脸放入圆框中' };
    }
    if (m.motion > 13) {
      return { ok: false, mode: 'warn', tip: '请保持头部静止…', soft: true };
    }
    return { ok: true, tip: '保持不动，正在识别…' };
  }

  function faceTriggerFlash() {
    var fl = $('cxFaceFlash');
    var st = $('cxFaceStage');
    if (fl) {
      fl.classList.add('is-flash');
      setTimeout(function () { fl.classList.remove('is-flash'); }, 240);
    }
    if (st) {
      st.classList.add('is-snap');
      setTimeout(function () { st.classList.remove('is-snap'); }, 220);
    }
  }

  function faceSubmitImage(dataUrl, fromAuto) {
    if (!dataUrl || FACE.busy) { return; }
    if (FACE.mode === 'enroll') {
      FACE.busy = true;
      faceStopLoop();
      faceSetRing(1, 'busy');
      faceSetTip('正在保存本机底图…', '');
      var doneCb = FACE.onSaved;
      api('/api/cx/face', { image: dataUrl }).then(function (d) {
        FACE.busy = false;
        var bd = $('cxFaceBackdrop');
        if (!bd || !bd.classList.contains('open')) { return; }
        if (d && d.ok) {
          S.hasLocalFace = true;
          faceStopCamera();
          faceSetRing(1, 'ok');
          faceSetTip('底图已保存到本机', '');
          toast('人脸底图已保存到本机', 'ok');
          if (typeof loadCxAccounts === 'function') { loadCxAccounts(); }
          if (typeof doneCb === 'function') { doneCb(); }
          setTimeout(faceClose, 420);
          return;
        }
        faceSetRing(0, 'warn');
        faceSetTip((d && d.error) || '保存失败，请重试', '');
      }).catch(function () {
        FACE.busy = false;
        faceSetRing(0, 'warn');
        faceSetTip('网络异常，请重试', '');
      });
      return;
    }
    if (!FACE.item) { return; }
    FACE.busy = true;
    faceStopLoop();
    faceSetRing(1, 'busy');
    faceSetTip('正在核验身份…', '');
    var save = !!($('cxFaceSave') && $('cxFaceSave').checked);
    var item = FACE.item;
    // 若后续还有尚未收集的条件（例如滑块验证码或二维码），先把人脸存好/带入参数直接进下一步，
    // 绝不先选码再花十几秒刷脸导致动态二维码 enc 过期，也不在缺码时白打一次 /api/cx/sign。
    var curEx = FACE.ex || {};
    var stillNeedMore = (item.signType === 'qrcode' && !curEx.enc)
      || (item.needCaptcha && item.signType !== 'qrcode' && !curEx.validate)
      || (item.needPhoto && !curEx.photoImage);
    if (stillNeedMore) {
      var finishPrep = function () {
        FACE.busy = false;
        if (save) { S.hasLocalFace = true; }
        faceStopCamera();
        faceSetRing(1, 'ok');
        faceSetTip('人脸已就绪，继续下一步…', '');
        var nextEx = mergeExtra(curEx, { faceImage: dataUrl, saveFace: save });
        setTimeout(function () {
          faceClose();
          signOne(item, nextEx);
        }, 320);
      };
      if (save) {
        api('/api/cx/face', { image: dataUrl }).then(finishPrep, finishPrep);
      } else {
        finishPrep();
      }
      return;
    }
    var ex = mergeExtra(FACE.ex, { faceImage: dataUrl, saveFace: save, _inFaceModal: true });

    signOne(item, ex).then(function (res) {
      FACE.busy = false;
      var bd = $('cxFaceBackdrop');
      if (!bd || !bd.classList.contains('open')) { return; }
      if (res && res.ok) {
        if (save) { S.hasLocalFace = true; }
        faceStopCamera();
        faceSetRing(1, 'ok');
        faceSetTip('核验通过，已签到', '');
        setTimeout(faceClose, 420);
        return;
      }
      var needs = (res && res.needs) || [];
      // 仍是人脸没过：保持摄像头开启，自动清零进度环继续下一轮，直到识别成功
      if (needs.indexOf('人脸') >= 0) {
        FACE.autoTries++;
        var why = (res && res.detail) || '人脸校验未通过';
        if (fromAuto && FACE.autoTries >= 8) {
          faceSetRing(0, 'warn');
          faceSetTip('多次识别未通过，请调整光线后点「重新识别」', why);
          faceSetPreview(dataUrl, true);
          return;
        }
        faceSetPreview('', false);
        faceSetRing(0, 'warn');
        faceSetTip('识别未通过，请微调角度继续对准…', why);
        if (FACE.stream) {
          setTimeout(function () {
            if ($('cxFaceBackdrop') && $('cxFaceBackdrop').classList.contains('open') && !FACE.busy) {
              faceStartLoop();
            }
          }, 900);
        }
        return;
      }
      // 转到其它人工步骤（比如验证码/位置/二维码）或硬失败：关掉刷脸框交给主流程
      faceClose();
    }).catch(function () {
      FACE.busy = false;
      faceSetRing(0, 'warn');
      faceSetTip('网络异常，请重试', '');
    });
  }

  function faceStartLoop() {
    faceStopLoop();
    FACE.progress = 0;
    faceSetRing(0, '');
    var v = $('cxFaceVideo');
    if (!v || !FACE.stream) { return; }
    FACE.timer = setInterval(function () {
      if (FACE.busy || FACE.detecting || !FACE.stream) { return; }
      if (!v.videoWidth || !v.videoHeight) { return; }
      FACE.detecting = true;
      faceCheckFrame(v).then(function (r) {
        FACE.detecting = false;
        if (FACE.busy || !FACE.stream) { return; }
        if (r.ok) {
          FACE.progress = Math.min(1, FACE.progress + 0.11);
          faceSetRing(FACE.progress, '');
          faceSetTip(r.tip);
          if (FACE.progress >= 1) {
            var shot = faceCaptureFrame();
            if (shot) {
              faceTriggerFlash();
              faceSetPreview(shot, false);
              faceSubmitImage(shot, true);
            }
          }
        } else {
          FACE.progress = Math.max(0, FACE.progress - (r.soft ? 0.08 : 0.18));
          faceSetRing(FACE.progress, r.mode || 'warn');
          faceSetTip(r.tip);
        }
      });
    }, 110);
  }

  function faceStartCamera() {
    faceStopCamera();
    var empty = $('cxFaceEmpty');
    var v = $('cxFaceVideo');
    var isAndroid = document.body && document.body.classList.contains('is-android');
    var fallbackHint = isAndroid
      ? '请授予相机权限，或点下方「相册 / 相机」选图'
      : '请点「相册 / 相机」选图或 Ctrl+V 粘贴照片';
    faceSetRing(0, '');
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      if (v) { v.hidden = true; }
      if (empty) {
        empty.innerHTML = isAndroid
          ? '未检测到可用摄像头<br>请点下方「相册 / 相机」拍照或选图'
          : '未检测到可用摄像头<br>可从相册选图或 Ctrl+V 粘贴';
        empty.hidden = false;
      }
      if ($('cxFaceSnap')) { $('cxFaceSnap').hidden = true; }
      faceSetTip('当前环境不支持网页摄像头', fallbackHint);
      return;
    }
    faceSetTip('正在打开摄像头…', '');
    // 安卓前置相机使用柔性约束，避免部分 ROM 因固定 640×480 报 OverconstrainedError
    var primary = isAndroid
      ? { video: { facingMode: 'user' }, audio: false }
      : { video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 } }, audio: false };
    navigator.mediaDevices.getUserMedia(primary).catch(function () {
      return navigator.mediaDevices.getUserMedia({ video: true, audio: false });
    }).then(function (stream) {
      var bd = $('cxFaceBackdrop');
      if (!bd || !bd.classList.contains('open')) {
        stream.getTracks().forEach(function (t) { t.stop(); });
        return;
      }
      FACE.stream = stream;
      if (v) {
        v.srcObject = stream;
        v.hidden = false;
        v.play().catch(function () { /* autoplay */ });
      }
      if (empty) { empty.hidden = true; }
      if ($('cxFaceSnap')) { $('cxFaceSnap').hidden = false; }
      faceSetTip('请将正脸置于圆框中央', '');
      faceStartLoop();
    }).catch(function () {
      if (v) { v.hidden = true; }
      if (empty) {
        empty.innerHTML = isAndroid
          ? '无法打开摄像头<br>请授予相机权限或点下方「相册 / 相机」'
          : '未检测到可用摄像头<br>可从相册选图或 Ctrl+V 粘贴';
        empty.hidden = false;
      }
      if ($('cxFaceSnap')) { $('cxFaceSnap').hidden = true; }
      faceSetTip('无法打开摄像头', fallbackHint);
    });
  }

  function faceClose() {
    faceStopCamera();
    FACE.dataUrl = '';
    FACE.mode = 'checkin';
    FACE.onSaved = null;
    FACE.item = null;
    FACE.ex = null;
    FACE.busy = false;
    FACE.progress = 0;
    FACE.autoTries = 0;
    faceSetRing(0, '');
    var bd = $('cxFaceBackdrop');
    if (bd) { bd.classList.remove('open'); }
  }

  function faceSnapNow() {
    if (FACE.busy) { return; }
    var shot = faceCaptureFrame();
    if (!shot) {
      faceSetTip('摄像头画面还没就绪，稍等一秒…');
      return;
    }
    faceTriggerFlash();
    faceSetPreview(shot, false);
    faceSubmitImage(shot, false);
  }

  function openFaceCapture(item, ex, reason) {
    var bd = $('cxFaceBackdrop');
    if (!bd) { return; }
    FACE.mode = 'checkin';
    FACE.onSaved = null;
    FACE.item = item;
    FACE.ex = ex || {};
    FACE.busy = false;
    FACE.autoTries = 0;
    if ($('cxFaceTitle')) { $('cxFaceTitle').textContent = '刷脸核验'; }
    var foot = bd.querySelector('.cx-face-foot');
    if (foot) { foot.hidden = false; }
    if ($('cxFaceFile')) { $('cxFaceFile').value = ''; }
    faceSetPreview('', false);
    faceSetTip('请把正脸放入圆框中', reason || '');
    bd.classList.add('open');
    faceStartCamera();
    api('/api/cx/face').then(function (d) {
      var clr = $('cxFaceClear');
      if (clr) { clr.hidden = !(d && d.saved); }
    }).catch(function () { /* ignore */ });
  }

  function openFaceEnroll(onSaved) {
    var bd = $('cxFaceBackdrop');
    if (!bd) { return; }
    FACE.mode = 'enroll';
    FACE.onSaved = (typeof onSaved === 'function') ? onSaved : null;
    FACE.item = null;
    FACE.ex = null;
    FACE.busy = false;
    FACE.autoTries = 0;
    if ($('cxFaceTitle')) { $('cxFaceTitle').textContent = '录入人脸底图'; }
    var foot = bd.querySelector('.cx-face-foot');
    if (foot) { foot.hidden = true; }
    if ($('cxFaceFile')) { $('cxFaceFile').value = ''; }
    faceSetPreview('', false);
    faceSetTip('请把正脸放入圆框中', '保持静止将自动抓拍并存为本机底图');
    bd.classList.add('open');
    faceStartCamera();
  }

  function openGesture(item, ex) {
    var label = [(item && item.courseName) || '', (item && item.name) || '']
      .filter(Boolean).join(' · ');
    var done = function (v) { signOne(item, mergeExtra(ex, { pattern: v })); };
    var manual = function () {
      askInput('手势',
        (label ? '「' + label + '」' : '') + '按九宫格顺序填数字，左上角是 1，右下角是 9。',
        '例如 12369', done);
    };
    if (window.CxGesture) {
      window.CxGesture.ask({
        name: label,
        lead: '按老师给的手势，在九宫格上依次划过；画完点提交。',
        onOk: done,
        onManual: manual
      });
    } else {
      manual();
    }
  }

  function resolveQrTarget(item, qrAid, silent) {
    var qid = String(qrAid || '').trim();
    var cur = String((item && item.activeId) || '').trim();
    if (!qid || qid === cur) { return item; }
    var all = S.signs || [];
    for (var k = 0; k < all.length; k++) {
      if (String(all[k].activeId || '').trim() === qid) {
        if (!silent) { toast('已自动匹配到二维码对应的签到活动', 'ok'); }
        return all[k];
      }
    }
    return null;
  }

  /**
   * 直接从正在播放的 <video>/<canvas> 直播画面零延迟截帧，交由后端解码学习通签到码
   * （安卓走原生 Java ZXing，桌面走 zxing-cpp/OpenCV），彻底避开 10 秒动态 enc 过期与单机无法扫码痛点。
   */
  function grabQrFromLiveFrames(item, maxTries, gapMs, onStatus, isCancelled) {
    var left = Math.max(1, maxTries || 3);
    var gap = Math.max(250, gapMs || 600);
    var lastErr = '';
    return new Promise(function (resolve) {
      function step(attempt) {
        if (isCancelled && isCancelled()) {
          resolve({ ok: false, cancelled: true });
          return;
        }
        var frame = typeof window.HFUTLiveGrabFrame === 'function' ? window.HFUTLiveGrabFrame() : '';
        if (!frame) {
          var liveErr = (window.HFUTLivePlayer && window.HFUTLivePlayer.getLastError)
            ? window.HFUTLivePlayer.getLastError() : '';
          if (liveErr) {
            resolve({ ok: false, error: liveErr });
            return;
          }
          if (attempt < left) {
            if (onStatus) { onStatus('正在等待直播画面出帧…（' + attempt + '/' + left + '）'); }
            setTimeout(function () { step(attempt + 1); }, gap);
          } else {
            resolve({ ok: false, error: lastErr || '直播画面尚未出帧' });
          }
          return;
        }
        if (onStatus) { onStatus('正在从直播 PPT 截帧识别二维码…（' + attempt + '/' + left + '）'); }
        api('/api/cx/qr_image', { image: frame }).then(function (p) {
          if (isCancelled && isCancelled()) {
            resolve({ ok: false, cancelled: true });
            return;
          }
          if (p && p.ok && p.data && p.data.enc) {
            // 纯本地比对二维码 URL 里的 id 与当前活动 activeId（零网络请求，绝不触发 enc 轮换）
            var target = resolveQrTarget(item, p.data.activeId);
            if (target) {
              resolve({ ok: true, target: target, enc: p.data.enc, code: p.data.code || '' });
              return;
            }
            lastErr = '画面里的码属于另一场签到（' + (p.data.activeId || '') + '）';
          } else if (p && p.error) {
            lastErr = p.error;
          }
          if (attempt < left) {
            setTimeout(function () { step(attempt + 1); }, gap);
          } else {
            resolve({ ok: false, error: lastErr || '直播画面里暂未识别到学习通二维码' });
          }
        });
      }
      step(1);
    });
  }

  function openQrPrompt(item, ex, hintMsg) {
    var pickQrTarget = function (qrAid) {
      var t = resolveQrTarget(item, qrAid);
      if (!t && qrAid) {
        toast('这张码属于另一场签到（' + qrAid + '），请先点「刷新签到」后再试', 'warn');
      }
      return t;
    };
    askInput('二维码',
      '点「从直播截码」可直接从教室 PPT 直播读码；也可拍图/粘链接。',
      '粘二维码链接…',
      function (v) {
        if (/^https?:\/\//i.test(v)) {
          api('/api/cx/qr_parse', { text: v }).then(function (p) {
            if (p && p.ok && p.data) {
              var target = pickQrTarget(p.data.activeId);
              if (!target) { return; }
              signOne(target, mergeExtra(ex, { enc: p.data.enc, code: p.data.code || '' }));
            } else {
              toast((p && p.error) || '二维码解析失败', 'warn');
            }
          });
          return;
        }
        toast('看起来不是链接，试试粘贴二维码图片', 'warn');
      },
      function (imageDataUrl) {
        api('/api/cx/qr_image', { image: imageDataUrl }).then(function (p) {
          if (p && p.ok && p.data) {
            var target = pickQrTarget(p.data.activeId);
            if (!target) { return; }
            toast('已从图片里读到签到码', 'ok');
            signOne(target, mergeExtra(ex, { enc: p.data.enc, code: p.data.code || '' }));
          } else {
            toast((p && p.error) || '图里没找到学习通签到码', 'warn');
          }
        });
      });
    if (hintMsg && $('cxInputMsg')) {
      $('cxInputMsg').textContent = String(hintMsg);
    }

    var liveQrBtn = $('cxQrLiveBtn');
    if (liveQrBtn && !liveQrBtn.hidden) {
      liveQrBtn.onclick = function () {
        var msgEl = $('cxInputMsg');
        var bd = $('cxInputBackdrop');
        // 校园网门控：截码走教室直播流，校外直接提示，不发无意义请求
        liveQrBtn.disabled = true;
        liveQrBtn.textContent = '检测校园网…';
        fetch('/api/live/campus').then(function (r) { return r.json(); }).then(function (d) {
          liveQrBtn.disabled = false;
          liveQrBtn.textContent = '从直播截码';
          if (d && !d.reachable) {
            if (msgEl) { msgEl.textContent = '校外网络：截码需要校园网或 VPN'; }
            return;
          }
          startLiveGrab();
        }, function () {
          // 探测失败按可达处理，拉流失败会有真实错误提示
          liveQrBtn.disabled = false;
          liveQrBtn.textContent = '从直播截码';
          startLiveGrab();
        });
      };

      var startLiveGrab = function () {
        var msgEl = $('cxInputMsg');
        var bd = $('cxInputBackdrop');
        liveQrBtn.disabled = true;
        liveQrBtn.textContent = '截码中…';
        // 若直播还没展开，经安卓校园网门控拉起教室 PPT 直播流再轮询截帧
        var hasFrame = typeof window.HFUTLiveGrabFrame === 'function' && !!window.HFUTLiveGrabFrame();
        var campusBlockedMsg = '';
        if (!hasFrame) {
          if (window.HFUTMobileLive && typeof window.HFUTMobileLive.openAndPull === 'function') {
            window.HFUTMobileLive.openAndPull(function (errTxt) {
              campusBlockedMsg = errTxt || '校外网络：截码需要校园网或 EasyConnect VPN';
            });
          } else if (window.HFUTLivePlayer && window.HFUTLivePlayer.openMobile) {
            window.HFUTLivePlayer.openMobile();
          }
        }
        grabQrFromLiveFrames(
          item,
          hasFrame ? 4 : 16,
          650,
          function (txt) { if (msgEl) { msgEl.textContent = txt; } },
          function () { return !bd || !bd.classList.contains('open') || !!campusBlockedMsg; }
        ).then(function (res) {
          liveQrBtn.disabled = false;
          liveQrBtn.textContent = '从直播截码';
          if (campusBlockedMsg) {
            if (msgEl) { msgEl.textContent = campusBlockedMsg; }
            return;
          }
          if (res && res.cancelled) { return; }
          if (res && res.ok) {
            if (bd) { bd.classList.remove('open'); }
            toast('已从直播 PPT 截到签到码，正在提交…', 'ok');
            signOne(res.target || item, mergeExtra(ex, { enc: res.enc, code: res.code || '' }));
          } else if (msgEl) {
            msgEl.textContent = (res && res.error) || '未识别到二维码，请确认 PPT 已切到二维码页后重试';
          }
        });
      };
    }
  }

  function openPhotoPrompt(item, ex) {
    askInput('照片',
      '此签到要求附带一张现场照片，点下方「选图片」拍照或选择照片。',
      '请点击下方选图片…',
      function () {
        toast('请点击「选图片」选择或拍摄一张照片', 'warn');
      },
      function (imageDataUrl) {
        signOne(item, mergeExtra(ex, { photoImage: imageDataUrl }));
      });
  }

  function signOne(item, extra) {
    var ex = extra || {};
    var isAndroid = document.body && document.body.classList.contains('is-android');
    // 多重条件堆叠的有序收集流水线（从长效静态 -> 短效实时）：
    //   1) 手势 / 签到码 -> 2) 人脸核验（全类型通用） -> 3) 现场照片 ->
    //   4) 滑块验证码 -> 5) 二维码（时效最短，永远最后一步压轴）
    if (item && item.signType === 'pattern' && !ex.pattern) {
      paintState();
      openGesture(item, ex);
      return Promise.resolve({ ok: false, status: 'need' });
    }
    if (item && item.signType === 'code' && !ex.code) {
      paintState();
      var n0 = item.numberCount || 0;
      askInput('签到码', n0 ? ('老师给的是 ' + n0 + ' 位数字。') : '', '签到码', function (v) {
        signOne(item, mergeExtra(ex, { code: v }));
      });
      return Promise.resolve({ ok: false, status: 'need' });
    }
    if (item && !item.signed && item.needFace && !ex.faceImage && !S.hasLocalFace) {
      paintState();
      openFaceCapture(item, ex, '');
      return Promise.resolve({ ok: false, status: 'need' });
    }
    if (item && !item.signed && item.needPhoto && !ex.photoImage) {
      paintState();
      openPhotoPrompt(item, ex);
      return Promise.resolve({ ok: false, status: 'need' });
    }
    // 非二维码类型（普通/手势/签到码/位置）直接预弹滑块拿 validate 一发提交；
    // 二维码类型的验证码必须绑定第一发服务端回执里的 enc2（validate_<enc2>），
    // 不能在没拿 enc2 前提前裸传 validate（否则会消耗过期二维码的原 enc）！
    if (item && item.needCaptcha && item.signType !== 'qrcode' && !ex.validate) {
      capOpen(item.url || 'https://mobilelearn.chaoxing.com/', function (v) {
        signOne(item, mergeExtra(ex, { validate: v }));
      }, !!ex._manualCap);
      return Promise.resolve({ ok: false, status: 'need' });
    }
    // 二维码签到：若前端直播 <video>/<canvas> 正在播放，优先零延迟直接截帧识别（安卓 + 桌面通用）；
    // 若未打开前端直播，直接放行到后端 /api/cx/sign 在校园网下自动拉取教室 PPT 流截码，
    // 非校园网或暂未识别到码时，根据返回 needs: ['二维码'] 弹出人工选码框兜底。
    if (item && item.signType === 'qrcode' && !ex.enc
        && typeof window.HFUTLiveGrabFrame === 'function' && window.HFUTLiveGrabFrame()) {
      S.busy = true;
      paintState();
      toast('正在从直播画面识别签到码…', 'ok', 'cx-live-qr');
      return grabQrFromLiveFrames(item, 3, 550).then(function (res) {
        S.busy = false;
        if (res && res.ok) {
          toast('已从直播截到签到码，正在提交…', 'ok', 'cx-live-qr');
          return signOne(res.target || item, mergeExtra(ex, { enc: res.enc, code: res.code || '' }));
        }
        paintState();
        openQrPrompt(item, ex, (res && res.error) || '');
        return { ok: false, status: 'need' };
      });
    }
    if (item && item.signType === 'qrcode' && !ex.enc) {
      toast('正在尝试从教室 PPT 直播自动截码…', 'ok');
    }
    S.busy = true;
    paintState();
    var payload = { item: item };
    Object.keys(ex).forEach(function (k) {
      if (k !== '_manualCap' && k !== '_inFaceModal') { payload[k] = ex[k]; }
    });
    return api('/api/cx/sign', payload).then(function (d) {
      S.busy = false;
      if (d && d.ok) {
        // 立刻就地把这条标成已签并重绘，不干等十几秒的全量扫描
        var doneAid = String(item.activeId || '');
        S.signs.forEach(function (row) {
          if (String(row.activeId || '') === doneAid) {
            row.signed = true;
            row.status = 1;
            row.statusText = '已签到';
            row.canAuto = false;
            row.missing = [];
          }
        });
        paintState();
        paintList();
        toast((item.courseName || '') + ' ' + (item.name || '') + ' 签到成功', 'ok', activeGrabToastId());
        if (window.HFUTFun && window.HFUTFun.playSignSound) { window.HFUTFun.playSignSound(); }
        // 这次用的坐标记到这门课名下：下次同一门课直接命中，不再问人
        if (d.usedLocation) {
          rememberLocation(item, d.usedLocation,
                           (d.calibrated || {}).addrSource || '');
        }
        // 坐标是探测出来的、但逆地理没成功：地址还是本机那行，说一声
        if (d.calibrated && d.calibrated.addrSource === 'local') {
          setTimeout(function () {
            toast('坐标已校准，但地址没能反解，学习通上仍显示本机那行地址', 'warn');
          }, 1400);
        }
        if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
        if (ex._inFaceModal) {
          // 留给 faceSubmitImage 播放 420ms 绿色对勾动画再收起
        }
        // 后端 _refresh_one 已同步更新快照，用轻量的 refresh() 代替耗时十几秒的 doScan()
        return refresh().then(function () { return d; });
      }
      // 缺东西：按 missing 弹对应输入框，填完再签一次（保留已有 extra）
      var needs = (d && d.needs) || [];
      if (needs.indexOf('手势') >= 0) {
        paintState();
        openGesture(item, ex);
        return;
      }
      if (needs.indexOf('签到码') >= 0) {
        paintState();
        var n = item.numberCount || 0;
        askInput('签到码', n ? ('老师给的是 ' + n + ' 位数字。') : '', '签到码', function (v) {
          signOne(item, mergeExtra(ex, { code: v }));
        });
        return;
      }
      if (needs.indexOf('二维码') >= 0) {
        paintState();
        if (isAndroid && window.HFUTScan && typeof window.HFUTScan.start === 'function') {
          openCxCameraScan(item);
        } else {
          openQrPrompt(item, ex, (d && d.detail) || '');
        }
        return;
      }
      if (needs.indexOf('照片') >= 0) {
        paintState();
        openPhotoPrompt(item, ex);
        return;
      }
      if (needs.indexOf('验证码') >= 0) {
        paintState();
        // 坐标校准可能已经在失败重试里跑过了，结果随 d.calibrated 回来。
        // 先把它落盘，滑完验证码重交时才用得上（否则又差 800 多米）。
        if (d && d.calibrated && d.calibrated.lat && d.calibrated.lng) {
          item.lat = d.calibrated.lat;
          item.lng = d.calibrated.lng;
          // saveSettings 在 ppt.js 的闭包里，cx.js 拿不到（和 openBackdrop 一样的坑），
          // 所以直接打 /api/settings。
          api('/api/settings', {
            cx: { location: { lat: d.calibrated.lat, lng: d.calibrated.lng } }
          }).catch(function () { /* 落盘失败不影响这次签到 */ });
          toast('坐标已自动校准到 ' + d.calibrated.lat.toFixed(6) + ', '
                + d.calibrated.lng.toFixed(6), 'ok');
        }
        // 学习通的验证码是滑块：enc2 独立放到 enc2 字段，绝不能覆盖二维码自己的 ex.enc！
        capOpen(item.url || 'https://mobilelearn.chaoxing.com/', function (validate) {
          signOne(item, mergeExtra(ex, {
            validate: validate,
            enc2: (d && d.enc2) || ex.enc2 || '',
            lat: item.lat !== undefined ? item.lat : ex.lat,
            lng: item.lng !== undefined ? item.lng : ex.lng
          }));
        });
        return;
      }
      if (needs.indexOf('位置') >= 0) {
        paintState();
        openLocation(item, ex, null);
        return;
      }
      if (needs.indexOf('人脸') >= 0) {
        paintState();
        // 如果已经在刷脸弹层内自动提交，把结果交回 faceSubmitImage 决定继续扫描，不要重开摄像头
        if (ex._inFaceModal) { return d; }
        openFaceCapture(item, ex, (d && d.detail) || '');
        return d;
      }
      paintState();
      if (d && d.ended) {
        var endAid = String(item.activeId || '');
        S.signs.forEach(function (row) {
          if (String(row.activeId || '') === endAid) { row.ended = true; }
        });
        paintState();
        paintList();
        toast((d && d.detail) || '该签到已结束', 'warn', activeGrabToastId());
        return d;
      }
      // 位置类失败：与其只弹一条 toast，不如把「改坐标 / 换地点 / 自动定位」
      // 直接摆出来，这一次就能签完。
      // 只有「根本没坐标」才弹窗让人填；配了主次地点后探测失败就只 toast，
      // 别在自动签到路径上突然打断。
      if (d && (d.needs || []).indexOf('位置') >= 0) {
        openLocation(item, ex, d);
        return;
      }
      var why = (d && d.detail) || (d && d.error) || '签到失败';
      // 「距教师指定签到地点 7820504.0 米」这种一眼就是坐标填错了，别只甩原文
      var m = /距教师指定签到地点\s*([\d.]+)\s*米/.exec(why);
      if (m && parseFloat(m[1]) > 50000) {
        why += '。这个距离明显不对，先换个地点再试（设置 → 位置签到坐标）';
      }
      // 二维码的 enc 被服务端轮换后，过期图里的码就是死码，换个现场的再拍
      if (/重新扫描|二维码过期/.test(why)) {
        why += '（这张图的 enc 已失效，拍现场屏幕上的码再试）';
      }
      toast(why, 'warn', activeGrabToastId());
    });
  }

  function signAll() {
    var auto = liveSigns().filter(function (x) { return x.canAuto; });
    if (!auto.length) { return; }
    S.busy = true;
    paintState();
    api('/api/cx/sign_all', {}).then(function (d) {
      S.busy = false;
      if (!d || d.ok === false) {
        toast((d && d.error) || '一键签到失败', 'warn');
        paintState();
        return;
      }
      var ok = (d.done || []).length;
      var bad = (d.failed || []).length;
      var skip = (d.skipped || []).length;
      var doneIds = {};
      (d.done || []).forEach(function (r) { if (r && r.activeId) { doneIds[String(r.activeId)] = true; } });
      S.signs.forEach(function (row) {
        if (doneIds[String(row.activeId || '')]) {
          row.signed = true;
          row.status = 1;
          row.statusText = '已签到';
          row.canAuto = false;
          row.missing = [];
        }
      });
      paintState();
      paintList();
      if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
      toast('签到完成：成功 ' + ok
        + (bad ? '，失败 ' + bad : '')
        + (skip ? '，跳过 ' + skip : ''),
        bad ? 'warn' : 'ok');
      refresh();
    });
  }

  /* --------------------------------------------------------------- 接线 */
  function wire() {
    var el;
    if ((el = $('cxLoginBtn'))) { el.addEventListener('click', openLogin); }
    if ((el = $('cxLoginCancel'))) { el.addEventListener('click', closeLogin); }
    if ((el = $('cxLoginSubmit'))) { el.addEventListener('click', submitLogin); }
    if ((el = $('cxQrRefresh'))) { el.addEventListener('click', qrFetch); }
    if ((el = $('cxQrImg'))) {
      el.addEventListener('click', qrFetch);      // 码过期了点图换一张
    }
    Array.prototype.forEach.call(document.querySelectorAll('.cx-login-tab'), function (b) {
      b.addEventListener('click', function () { qrMode(b.getAttribute('data-mode')); });
    });
    if ((el = $('cxPassword'))) {
      el.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { submitLogin(); }
      });
    }
    if ((el = $('cxLoginBackdrop'))) {
      el.addEventListener('click', function (e) {
        if (e.target === el) { closeLogin(); }
      });
    }

    if ((el = $('cxScanBtn'))) {
      // 直接传 doScan 会把 MouseEvent 当成 useCache（truthy）→ 永远走缓存，
      // 用户点了「刷新」却看不到变化。这里是手动刷新，明确要求强制扫。
      el.addEventListener('click', function () { doScan(false); });
    }
    if ((el = $('cxCapSubmit'))) { el.addEventListener('click', capSubmit); }
    if ((el = $('cxCapRetry'))) { el.addEventListener('click', capLoad); }
    if ((el = $('cxCapCancel'))) {
      el.addEventListener('click', function () {
        CAP.onOk = null;
        capHide();
      });
    }
    if ((el = $('cxCapSlice'))) {
      el.addEventListener('pointerdown', capDragStart);
      el.addEventListener('pointermove', capDragMove);
      el.addEventListener('pointerup', capDragEnd);
      el.addEventListener('pointercancel', capDragEnd);
    }
    if ((el = $('cxSignAll'))) { el.addEventListener('click', signAll); }

    if ((el = $('cxLogout'))) {
      el.addEventListener('click', function () {
        api('/api/cx/logout', {}).then(function () {
          S.signs = [];
          S.loaded = false;
          resetCxInteractions();
          toast('已退出学习通', 'ok');
          // P2-6：退出后账号池状态（哪条是活跃）也要刷新
          loadCxAccounts();
          refresh();
        });
      });
    }

    if ((el = $('cxInputCancel'))) {
      el.addEventListener('click', function () {
        if ($('cxInputBackdrop')) { $('cxInputBackdrop').classList.remove('open'); }
      });
    }

    if ((el = $('cxFaceSnap'))) { el.addEventListener('click', faceSnapNow); }
    if ((el = $('cxFaceRetake'))) {
      el.addEventListener('click', function () {
        FACE.autoTries = 0;
        faceSetPreview('', false);
        if (FACE.stream) {
          faceSetTip('请把正脸放入圆框中', '');
          faceStartLoop();
        } else {
          faceStartCamera();
        }
      });
    }
    if ((el = $('cxFaceFile'))) {
      el.addEventListener('change', function () {
        var f = el.files && el.files[0];
        if (!f) { return; }
        compressImage(f, 720, 0.88).then(function (dataUrl) {
          faceStopLoop();
          faceSetPreview(dataUrl, true);
          faceSetRing(1, '');
          faceSetTip('已选择照片', '点「使用此图签到」提交');
        }, function () {
          faceSetTip('这张图读不出来', '换一张试试');
        });
      });
    }
    if ((el = $('cxFaceClear'))) {
      el.addEventListener('click', function () {
        api('/api/cx/face', { action: 'clear' }).then(function () {
          S.hasLocalFace = false;
          el.hidden = true;
          toast('已清除本机保存的人脸底图', 'ok');
        });
      });
    }
    if ((el = $('cxFaceCancel'))) {
      el.addEventListener('click', function () {
        faceClose();
      });
    }
    if ((el = $('cxFaceSubmit'))) {
      el.addEventListener('click', function () {
        if (!FACE.dataUrl) { return; }
        faceSubmitImage(FACE.dataUrl, false);
      });
    }
    if ((el = $('cxFaceBackdrop'))) {
      el.addEventListener('click', function (e) {
        if (e.target === el) { faceClose(); }
      });
    }
    document.addEventListener('paste', function (e) {
      var bd = $('cxFaceBackdrop');
      if (!bd || !bd.classList.contains('open')) { return; }
      var items = (e.clipboardData && e.clipboardData.items) || [];
      for (var i = 0; i < items.length; i++) {
        if (items[i].type && items[i].type.indexOf('image') === 0) {
          e.preventDefault();
          var f = items[i].getAsFile();
          if (f) {
            compressImage(f, 720, 0.88).then(function (dataUrl) {
              faceStopLoop();
              faceSetPreview(dataUrl, true);
              faceSetRing(1, '');
              faceSetTip('已粘贴照片', '点「使用此图签到」提交');
            });
          }
          return;
        }
      }
    });

    // 列表按钮用事件委托，行是动态渲染的
    if ((el = $('cxSigns'))) {
      el.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-act="camscan"], [data-act="sign"]');
        if (!btn) { return; }
        var i = Number(btn.dataset.i);
        var item = S.signs[i];
        if (!item) { return; }
        if (btn.getAttribute('data-act') === 'camscan') {
          openCxCameraScan(item);
        } else {
          signOne(item);
        }
      });
    }

    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') { return; }
      closeLogin();
      faceClose();
      if ($('cxInputBackdrop')) { $('cxInputBackdrop').classList.remove('open'); }
    });

    // 安卓/手机切后台立刻释放摄像头（不留绿色隐私小点），切回前台自动恢复扫描
    document.addEventListener('visibilitychange', function () {
      var bd = $('cxFaceBackdrop');
      if (!bd || !bd.classList.contains('open')) { return; }
      if (document.hidden) {
        faceStopCamera();
      } else if (!FACE.busy && !FACE.dataUrl) {
        faceStartCamera();
      }
    });

    api('/api/cx/face').then(function (d) {
      S.hasLocalFace = !!(d && d.saved);
    }).catch(function () { /* ignore */ });
  }

  function start() {
    wire();
    loadAutoCfg();
    refresh().then(function () {
      // 打开面板用缓存扫描（后端 90 秒 TTL）：反复开关面板不会反复请求
      if (S.loggedIn) { doScan(true); }
    });
    // 和雨课堂一样，后台盯着——签到是有时间窗的
    S.pollTimer = TimerHub.every('cx.poll', 12000, refresh);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }

  function signById(activeId, fallbackItem) {
    var aid = String(activeId || '');
    var found = null;
    for (var i = 0; i < S.signs.length; i++) {
      if (String(S.signs[i].activeId || '') === aid) { found = S.signs[i]; break; }
    }
    var target = found || fallbackItem;
    if (!target || !target.activeId) {
      toast('未找到该签到活动，先点「刷新签到」试试', 'warn');
      return;
    }
    var isAndroid = document.body && document.body.classList.contains('is-android');
    if (isAndroid && target.signType === 'qrcode' && window.HFUTScan && typeof window.HFUTScan.start === 'function') {
      openCxCameraScan(target);
      return;
    }
    // 人工从守护卡片点进来：走统一 signOne（若同时要手势/签到码+验证码，先填码再人工滑块）
    signOne(target, { _manualCap: true });
  }

  var lastActivate = 0;

  /* 切到「学习通」面板时用：立刻扫一轮，但 15 秒内只认一次，
     免得来回点 tab 把 15 秒的扫描堆起来。 */
  function activate() {
    if (!S.loggedIn || S.busy) { return; }
    var now = Date.now();
    if (now - lastActivate < 15000) { return; }
    lastActivate = now;
    doScan(true);
  }

  function grabLiveNow() {
    if (grabBusy) { return; }
    if (!S.loggedIn) {
      toast('请先登录学习通，再使用截帧识码', 'warn');
      return;
    }
    var qrItems = liveSigns().filter(function (x) { return x.signType === 'qrcode'; });
    if (qrItems.length) {
      signOne(qrItems[0], {});
      return;
    }
    var frame = typeof window.HFUTLiveGrabFrame === 'function' ? window.HFUTLiveGrabFrame() : '';
    if (!frame) {
      toast('直播画面尚未出帧，请稍候再试', 'warn');
      return;
    }
    grabBusy = true;
    syncLiveGrabButtons();
    toast('正在识别当前画面里的学习通二维码…', 'ok', 'cx-grab-qr');
    api('/api/cx/qr_image', { image: frame }).then(function (p) {
      if (!(p && p.ok && p.data && p.data.enc)) {
        grabBusy = false;
        syncLiveGrabButtons();
        var err = (p && p.error) || '';
        if (!err || err.indexOf('没找到') >= 0) {
          toast('当前画面暂未检测到学习通签到二维码', 'warn', 'cx-grab-qr');
        } else {
          toast(err, 'warn', 'cx-grab-qr');
        }
        return;
      }
      var aid = p.data.activeId || '';
      var enc = p.data.enc;
      var rawCode = p.data.code || '';
      var target = resolveQrTarget(null, aid, true);
      if (target) {
        grabBusy = false;
        syncLiveGrabButtons();
        toast('已识别学习通签到码，正在提交…', 'ok', 'cx-grab-qr');
        signOne(target, { enc: enc, code: rawCode });
        return;
      }
      toast('已识别签到码，正在自动刷新学习通列表…', 'ok', 'cx-grab-qr');
      return doScan(false).then(function () {
        grabBusy = false;
        syncLiveGrabButtons();
        var target2 = resolveQrTarget(null, aid, true);
        if (target2) {
          toast('已匹配到学习通签到，正在自动提交…', 'ok', 'cx-grab-qr');
          signOne(target2, { enc: enc, code: rawCode });
        } else {
          toast('已识别二维码' + (aid ? ('（活动 ' + aid + '）') : '') + '，当前账号暂无匹配的进行中签到', 'warn', 'cx-grab-qr');
        }
      });
    }).catch(function () {
      grabBusy = false;
      syncLiveGrabButtons();
      toast('截帧识码请求失败，请稍后重试', 'warn', 'cx-grab-qr');
    });
  }

  var lastCxEventId = 0;

  /* 单一真相源同步：后端 CxSigner._last_signs 负责所有 IM 实时入列、去重与切号隔离；
     前端保留对已签行的即刻乐观标记，并在检测到新的学习通事件游标推进时，发一次
     本地 /api/cx/state（纯内存快照、零外网请求）同步最新列表。 */
  function applySignedEvents(events) {
    if (!Array.isArray(events) || !events.length) { return 0; }
    var maxCxId = lastCxEventId;
    var done = {};
    for (var i = 0; i < events.length; i++) {
      var ev = events[i];
      if (!ev || String(ev.platform || '') !== 'cx') { continue; }
      var eid = Number(ev.id || 0);
      if (eid > maxCxId) { maxCxId = eid; }
      var st = String(ev.status || '');
      if (st !== 'signed' && st !== 'already') { continue; }
      var ref = String(ev.refId || '').trim();
      if (ref) { done[ref] = true; }
    }
    var changed = 0;
    if (S.loggedIn && S.signs.length) {
      S.signs.forEach(function (row) {
        var aid = String(row.activeId || '');
        if (!aid || row.signed || !done[aid]) { return; }
        row.signed = true;
        row.status = 1;
        row.statusText = '已签到';
        row.canAuto = false;
        row.missing = [];
        row.ended = false;
        changed += 1;
      });
      if (changed) {
        paintState();
        paintList();
      }
    }
    if (maxCxId > lastCxEventId) {
      var isFirst = (lastCxEventId === 0);
      lastCxEventId = maxCxId;
      if (!isFirst || (S.loggedIn && !S.signs.length)) {
        refresh().catch(function (err) {
          if (window.console && console.warn) {
            console.warn('[cx] 同步学习通快照失败:', err);
          }
        });
      }
    }
    return changed;
  }

  function handleLiveQrDecoded(qrData, opts) {
    if (!S.loggedIn) {
      toast('识别到学习通签到码，请先登录学习通', 'warn', 'live-grab-qr');
      return Promise.resolve({ ok: false });
    }
    var aid = (qrData && qrData.activeId) || '';
    var enc = (qrData && qrData.enc) || '';
    // 只取二维码里的 c= 参数，绝不把整条 URL 塞进 code（会污染 sign_detail 的 msg= 参数）
    var rawCode = (qrData && qrData.code) || '';
    if (!enc) {
      toast('学习通二维码缺少有效 enc 参数', 'warn', 'live-grab-qr');
      return Promise.resolve({ ok: false });
    }
    var signExtra = { enc: enc, code: rawCode };
    if (opts && opts.mode === 'solo') {
      signExtra.fanout = false;
    } else if (opts && opts.mode === 'multi') {
      var hasCxTargets = Array.isArray(opts.fanoutUids) && opts.fanoutUids.length > 0;
      signExtra.fanout = hasCxTargets;
      if (hasCxTargets) { signExtra.fanoutUids = opts.fanoutUids; }
    }
    function submitIfActive(t) {
      if (!t) { return null; }
      if (t.signed && !(opts && opts.mode === 'multi' && Array.isArray(opts.fanoutUids) && opts.fanoutUids.length)) {
        toast('该学习通签到已完成，无需重复提交', 'ok', 'live-grab-qr');
        return Promise.resolve({ ok: true, already: true });
      }
      if (t.ended || (t.endTime && Date.now() > t.endTime)) {
        toast('该学习通签到已截止', 'warn', 'live-grab-qr');
        return Promise.resolve({ ok: false, ended: true });
      }
      toast('已识别学习通签到码，正在提交…', 'ok', 'live-grab-qr');
      return signOne(t, signExtra);
    }
    var target = resolveQrTarget(null, aid, true);
    var direct = submitIfActive(target);
    if (direct) { return direct; }
    if (S.blockedUntil && Date.now() < S.blockedUntil) {
      toast(S.blockedText || '学习通账号受限中，暂无法刷新签到列表', 'warn', 'live-grab-qr');
      return Promise.resolve({ ok: false, blocked: true });
    }
    toast('已识别学习通签到码，正在自动刷新列表…', 'ok', 'live-grab-qr');
    return doScan(false, { toastId: 'live-grab-qr', silentSkip: true }).then(function (scanRes) {
      var target2 = resolveQrTarget(null, aid, true);
      var after = submitIfActive(target2);
      if (after) { return after; }
      if (scanRes && scanRes.skipped === 'throttle') {
        toast('已识别学习通签到码，请 ' + (scanRes.waitSec || 5) + ' 秒后再点一次刷新匹配', 'warn', 'live-grab-qr');
        return { ok: false, skipped: 'throttle' };
      }
      if (scanRes && scanRes.skipped === 'blocked') {
        toast(S.blockedText || '学习通账号受限中，暂无法刷新签到列表', 'warn', 'live-grab-qr');
        return { ok: false, skipped: 'blocked' };
      }
      toast('已识别学习通二维码' + (aid ? ('（活动 ' + aid + '）') : '') + '，当前账号暂无匹配的进行中签到', 'warn', 'live-grab-qr');
      return { ok: false };
    });
  }

  function submitCxCameraQr(item, qrText, opts) {
    return api('/api/cx/qr_parse', { text: String(qrText || '') }).then(function (p) {
      if (!p || !p.ok || !p.data || !p.data.enc) {
        var parseErr = (p && p.error) || '未解析出有效学习通签到码，请重试';
        if (window.HFUTScan && window.HFUTScan.markError) { window.HFUTScan.markError(parseErr); }
        if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
        return { ok: false };
      }
      var target = resolveQrTarget(item, p.data.activeId, true) || item;
      var extra = { enc: p.data.enc, code: p.data.code || '' };
      if (opts && opts.mode === 'multi' && Array.isArray(opts.cxUids) && opts.cxUids.length) {
        extra.fanout = true;
        extra.fanoutUids = opts.cxUids;
      } else {
        extra.fanout = false;
      }
      return signOne(target, extra).then(function (r) {
        if (r && r.ok) {
          var okMsg = extra.fanout ? '主号已签，副号后台错峰帮签中' : '签到成功';
          if (window.HFUTScan && window.HFUTScan.markSuccess) {
            window.HFUTScan.markSuccess(okMsg);
          } else if (window.HFUTScan) {
            window.HFUTScan.stop();
          }
        } else if (r && r.status === 'need') {
          // 需要人脸/滑块等额外验证时先收起取景框，把焦点让给验证弹层
          if (window.HFUTScan) { window.HFUTScan.stop(); }
        } else {
          var failMsg = (r && (r.detail || r.error)) || '未成功，请对准新二维码重试';
          if (window.HFUTScan && window.HFUTScan.markError) { window.HFUTScan.markError(failMsg); }
          if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
        }
        return r;
      });
    }, function () {
      if (window.HFUTScan && window.HFUTScan.markError) { window.HFUTScan.markError('二维码解析失败，请重试'); }
      if (window.HFUTScan && window.HFUTScan.resetLast) { window.HFUTScan.resetLast(); }
      return { ok: false };
    });
  }

  function openCxCameraScan(item) {
    if (!window.HFUTScan) { toast('扫码模块未加载', 'warn'); return; }
    if (!window.HFUTYkt || typeof window.HFUTYkt.openCxQrModeSheet !== 'function') {
      toast('选号模块未就绪', 'warn');
      return;
    }
    window.HFUTYkt.openCxQrModeSheet(item, function (opts) {
      var meta = (opts && opts.mode === 'multi' && opts.cxUids && opts.cxUids.length)
        ? ('多账号共有课模式 · 主账号 + ' + opts.cxUids.length + ' 位副号（0.8~1.4s 随机错峰，独立指纹）')
        : '单人极速模式 · 对准学习通投屏二维码，自动识别提交';
      window.HFUTScan.start(function (qrText) {
        return submitCxCameraQr(item, qrText, opts);
      }, meta, { platform: 'cx' }).catch(function () { /* start 内部已提示 */ });
    });
  }

/* web/cx.js 追加：学习通多账号前端状态与交互（严格 ES5，与 ykt.js 交互完全一致） */
var cxAccCache = [];
var cxPrimaryUid = '';
var cxActiveUid = '';
var cxAccRenameUid = '';
var cxAccConfirmDelUid = '';
var cxLoginMode = 'normal'; /* 'normal' | 'add' */

function loadCxAccounts() {
  return fetch('/api/cx/accounts')
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (!d || !d.ok) return;
      cxAccCache = d.accounts || [];
      cxPrimaryUid = d.primaryUid || '';
      cxActiveUid = d.activeUid || '';
      renderCxAccounts();
    })
    .catch(function () {});
}

function renderCxAccounts() {
  var primaryEl = $('setCxPoolPrimary');
  var listEl = $('cxAccList');
  var pill = $('cxAccPill');
  var pillName = $('cxAccPillName');
  var activeAcc = null;
  for (var i = 0; i < cxAccCache.length; i++) {
    if (cxAccCache[i].uid === cxActiveUid) { activeAcc = cxAccCache[i]; break; }
  }
  if (primaryEl) {
    primaryEl.textContent = activeAcc
      ? ('当前使用：' + (activeAcc.remark || activeAcc.name || activeAcc.uid) +
         (activeAcc.school ? ' · ' + activeAcc.school : ''))
      : '尚未登录学习通账号';
  }
  var subEl = $('setCxPoolSub');
  if (subEl) {
    var curName = activeAcc ? (activeAcc.remark || activeAcc.name || activeAcc.uid) : '';
    if (cxAccCache.length >= 2 && curName) {
      subEl.textContent = cxAccCache.length + ' 个账号 · 当前 ' + curName;
      subEl.classList.add('is-ok');
    } else if (curName) {
      subEl.textContent = '已登录 · ' + curName;
      subEl.classList.add('is-ok');
    } else {
      subEl.textContent = '未登录';
      subEl.classList.remove('is-ok');
    }
  }
  if (pill && pillName) {
    if (cxAccCache.length >= 2 && activeAcc) {
      pillName.textContent = (activeAcc.remark || activeAcc.name || activeAcc.uid) + ' · 切换';
      pill.hidden = false;
    } else {
      pill.hidden = true;
    }
  }
  var fanoutRow = $('setCxAutoFanoutRow');
  if (fanoutRow) { fanoutRow.hidden = (cxAccCache.length < 2); }
  if (!listEl) return;
  if (!cxAccCache.length) {
    listEl.innerHTML = '<p class="ykt-empty" style="margin:6px 0 2px">暂无已保存账号。点击右上角「+ 添加账号」扫码或密码绑定。</p>';
    return;
  }
  listEl.innerHTML = cxAccCache.map(function (a) {
    var isCur = (a.uid === cxActiveUid);
    var isPri = (a.uid === cxPrimaryUid);
    var tagHtml = isCur
      ? '<span class="acc-tag">当前使用</span>'
      : (a.loggedIn ? '<span class="acc-tag is-web">已就绪</span>'
        : '<span class="acc-tag is-off">需重登</span>');
    var priBadge = isPri ? '<span class="acc-tag is-off">主号</span>' : '';
    var editing = (cxAccRenameUid === a.uid);
    var confirming = (cxAccConfirmDelUid === a.uid);
    var displayName = a.remark || a.name || a.uid;
    var nameHtml = editing
      ? '<input type="text" class="acc-rename-input" data-cx-rename="' + esc(a.uid) +
        '" maxlength="24" value="' + esc(displayName) + '" placeholder="输入备注名">'
      : '<div class="acc-name">' + esc(displayName) + priBadge + tagHtml + '</div>';
    var btnsHtml = editing
      ? '<button type="button" class="primary" data-cx-act="rename-save">保存</button>' +
        '<button type="button" data-cx-act="rename-cancel">取消</button>'
      : (isCur ? '' : '<button type="button" class="primary" data-cx-act="switch">切换</button>') +
        '<button type="button" data-cx-act="rename">改名</button>' +
        '<button type="button"' + (confirming ? ' class="is-danger"' : '') + ' data-cx-act="remove">' +
        (confirming ? '确认删除' : '删除') + '</button>';
    var metaHtml = esc((a.school ? a.school + ' · ' : '') + 'UID ' + a.uid) +
      (a.hasFace ? ' · <span class="acc-meta-nowrap">已存底图</span>' : '');
    return '<div class="acc-row" data-uid="' + esc(a.uid) + '">' +
      '<div class="acc-main">' + nameHtml + '<div class="acc-meta">' + metaHtml + '</div></div>' +
      '<div class="acc-btns">' + btnsHtml + '</div></div>';
  }).join('');
}

function postCxAccountAction(payload, onOk) {
  fetch('/api/cx/accounts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  })
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (!d || !d.ok) {
        if (typeof window.cxToast === 'function') window.cxToast((d && d.error) || '操作失败', true);
        return;
      }
      if (onOk) onOk(d);
    })
    .catch(function () {
      if (typeof window.cxToast === 'function') window.cxToast('网络请求失败', true);
    });
}

/* 切号后的全链路前端刷新：互动重置 → 人脸底图状态刷新 → 课程与签到刷新 → 账号列表刷新 */
function afterCxAccountSwitch() {
  if (window.CxInteract) window.CxInteract.reset();
  // 人脸刷新在 ppt.js 的 IIFE 里（refreshFaceSetting），经由导出对象调用。
  if (window.HFUTLivePpt && typeof window.HFUTLivePpt.refreshFaceSetting === 'function') {
    window.HFUTLivePpt.refreshFaceSetting();
  }
  // P1-5R（2026-12-17 第二轮审查）：
  //   · 清掉旧号残留的登录时间与数据标记 —— 否则 doScan() 在
  //     「未登录 / 受限 / 登录后 60 秒静默期」会直接短路，新号数据一个都不拉；
  //   · refresh() 与 doScan() 必须串行：并行时 refresh 的旧快照会覆盖扫描结果。
  S.loggedAt = 0;
  S.loaded = false;
  if (typeof refresh === 'function') {
    refresh().then(function () {
      if (S.loggedIn && typeof doScan === 'function') { doScan(true); }
    }, function () {});
  }
  loadCxAccounts();
}

/* ---------- 账号管理事件绑定与新增副账号流程（ES5） ---------- */
function resetCxLoginMode() {
  cxLoginMode = 'normal';
  var field = $('cxAddRemarkField');
  if (field) field.hidden = true;
  var remark = $('cxAddRemark');
  if (remark) remark.value = '';
}

function openCxAddAccount() {
  cxLoginMode = 'add';
  QR.uuid = '';
  var field = $('cxAddRemarkField');
  if (field) field.hidden = false;
  // P2-1：直接以密码模式打开，避免先拉二维码再切走
  if (typeof openLogin === 'function') {
    openLogin('pwd');
  } else {
    var bd = $('cxLoginBackdrop');
    if (bd) bd.classList.add('open');
  }
}

function submitCxAddByPassword() {
  var phoneEl = $('cxPhone');
  var pwdEl = $('cxPassword');
  var remarkEl = $('cxAddRemark');
  var phone = phoneEl ? String(phoneEl.value || '').trim() : '';
  var pwd = pwdEl ? String(pwdEl.value || '') : '';
  if (!phone || !pwd) {
    if (typeof window.cxToast === 'function') window.cxToast('请输入手机号和密码', true);
    return;
  }
  var remark = remarkEl ? String(remarkEl.value || '').trim() : '';
  fetch('/api/cx/accounts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'add', phone: phone, password: pwd, remark: remark })
  }).then(function (r) { return r.json(); }).then(function (d) {
    if (!d || !d.ok) {
      if (typeof window.cxToast === 'function') window.cxToast((d && d.error) || '添加失败', true);
      return;
    }
    if (typeof window.cxToast === 'function') window.cxToast('副账号已添加', false);
    resetCxLoginMode();
    if (typeof closeLogin === 'function') closeLogin();
    loadCxAccounts();
  }).catch(function () {
    if (typeof window.cxToast === 'function') window.cxToast('网络请求失败', true);
  });
}

/* 现有 cx.js 的 qrFetch()/qrPoll()/submitLogin()/closeLogin() 需按 cxLoginMode 分流：
   - qrFetch: 请求 '/api/cx/qr/new?mode=add'（普通模式保持原 /api/cx/qr）
   - qrPoll : 请求 '/api/cx/qr/poll?mode=add'；成功后若 cxLoginMode === 'add'，resetCxLoginMode() + loadCxAccounts()
   - submitLogin: 开头加 if (cxLoginMode === 'add') { submitCxAddByPassword(); return; }
   - closeLogin : 末尾调用 resetCxLoginMode()，避免下次普通登录残留备注输入框 */
function bindCxAccountEvents() {
  var listEl = $('cxAccList');
  if (listEl && !listEl._cxBound) {
    listEl._cxBound = true;
    listEl.addEventListener('click', function (ev) {
      var node = ev.target;
      var btn = null;
      while (node && node !== listEl) {
        if (node.getAttribute && node.getAttribute('data-cx-act')) { btn = node; break; }
        node = node.parentNode;
      }
      if (!btn) return;
      var act = btn.getAttribute('data-cx-act');
      var row = btn;
      while (row && row !== listEl) {
        if (row.className && String(row.className).indexOf('acc-row') !== -1) break;
        row = row.parentNode;
      }
      var uid = row ? (row.getAttribute('data-uid') || '') : '';
      if (!uid) return;
      if (act === 'switch') {
        postCxAccountAction({ action: 'switch', uid: uid }, function () {
          cxActiveUid = uid;
          afterCxAccountSwitch();
        });
      } else if (act === 'rename') {
        cxAccRenameUid = uid;
        cxAccConfirmDelUid = '';
        renderCxAccounts();
      } else if (act === 'rename-cancel') {
        cxAccRenameUid = '';
        renderCxAccounts();
      } else if (act === 'rename-save') {
        var inp = row ? row.querySelector('.acc-rename-input') : null;
        var label = inp ? String(inp.value || '').trim() : '';
        postCxAccountAction({ action: 'rename', uid: uid, remark: label }, function () {
          cxAccRenameUid = '';
          loadCxAccounts();
        });
      } else if (act === 'remove') {
        if (cxAccConfirmDelUid !== uid) {
          cxAccConfirmDelUid = uid;
          renderCxAccounts();
          return;
        }
        cxAccConfirmDelUid = '';
        postCxAccountAction({ action: 'remove', uid: uid }, function () {
          loadCxAccounts();
          if (uid === cxActiveUid) {
            if (window.CxInteract) window.CxInteract.reset();
            if (window.HFUTLivePpt && typeof window.HFUTLivePpt.refreshFaceSetting === 'function') {
              window.HFUTLivePpt.refreshFaceSetting();
            }
            // P1-5R：删掉最后一个账号后 S.loggedIn 会变 false，
            // 串行之后就不会再发一次注定失败的扫描去污染 S.error。
            S.loggedAt = 0;
            S.loaded = false;
            if (typeof refresh === 'function') {
              refresh().then(function () {
                if (S.loggedIn && typeof doScan === 'function') { doScan(true); }
              }, function () {});
            }
          }
        });
      }
    });
  }
  var addBtn = $('cxPoolAddBtn');
  if (addBtn && !addBtn._cxBound) {
    addBtn._cxBound = true;
    addBtn.addEventListener('click', openCxAddAccount);
  }
  var pill = $('cxAccPill');
  if (pill && !pill._cxBound) {
    pill._cxBound = true;
    pill.addEventListener('click', function () {
      // 安卓端底栏先切到「设置」，桌面端调用 openSettings 确保数据刷新
      if (typeof window.HFUTMobileTab === 'function') {
        try { window.HFUTMobileTab('settings'); } catch (e) { /* 桌面端没有这个 */ }
      } else if (window.HFUTLivePpt && typeof window.HFUTLivePpt.openSettings === 'function') {
        window.HFUTLivePpt.openSettings();
      } else {
        var sb = $('settingsBackdrop');
        if (sb) sb.classList.add('open');
      }
      setTimeout(function () {
        if (typeof window.HFUTSetNav === 'function') {
          window.HFUTSetNav('loc', 'setCxPoolGroup');
          return;
        }
        var tab = document.querySelector('.set-tab[data-pane="loc"]');
        if (tab && !tab.classList.contains('is-on')) { tab.click(); }
        var grp = $('setCxPoolGroup');
        if (grp && grp.tagName === 'DETAILS') { grp.open = true; }
        if (grp && grp.scrollIntoView) grp.scrollIntoView(true);
      }, 60);
    });
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', function () {
    bindCxAccountEvents();
    loadCxAccounts();
  });
} else {
  bindCxAccountEvents();
  loadCxAccounts();
}
  window.HFUTCx = {
    refresh: refresh,
    activate: activate,
    scan: doScan,
    signById: signById,
    openFaceEnroll: openFaceEnroll,
    grabLiveNow: grabLiveNow,
    handleLiveQrDecoded: handleLiveQrDecoded,
    hasPendingQrSign: hasPendingQrSign,
    isLoggedIn: function () { return !!S.loggedIn; },
    applySignedEvents: applySignedEvents,
    setLocalFace: function (v) { S.hasLocalFace = !!v; },
    state: function () { return S; }
  };
})();
