/* ============================================================================
   card.js —— 安大校园卡：余额、收支汇总、账单流水
   数据全部来自本机后端 /api/card/*（仅在 school === 'ahu' 时开放入口）。
   严格 ES5 兼容 Chromium 83 / 旧 Android WebView。
   ========================================================================== */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var state = {
    month: '',
    type: '',
    page: 1,
    pages: null,
    loaded: false,
    busy: false
  };

  var cardAuthTab = 'qr';
  var cardQrTimer = 0;
  var cardQrSeq = 0;
  var cardQrUrl = '';
  var cardQrActive = false;
  var cardQrPollInflight = false;
  var cardPaySeq = 0;
  var cardPayTick = 0;
  var cardPayAdvance = 0;
  var cardPayDeadline = 0;
  var cardPayResumeFn = null;

  function copyCardText(txt, onOk, onErr) {
    if (!txt) { return; }
    function fallback() {
      try {
        var ta = document.createElement('textarea');
        ta.value = txt;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        var ok = document.execCommand('copy');
        document.body.removeChild(ta);
        if (ok) { if (onOk) { onOk(); } }
        else if (onErr) { onErr(); }
      } catch (_) {
        if (onErr) { onErr(); }
      }
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(onOk, fallback);
    } else {
      fallback();
    }
  }

  function setCardPayEntry(on) {
    var box = $('cardPayEntry');
    if (box) { box.hidden = !(on && isAndroidCardPay()); }
  }

  function stopCardPayTimers() {
    cardPaySeq++;
    cardPayDeadline = 0;
    cardPayResumeFn = null;
    if (cardPayTick) { clearInterval(cardPayTick); cardPayTick = 0; }
    if (cardPayAdvance) { clearTimeout(cardPayAdvance); cardPayAdvance = 0; }
  }

  function closeCardPay() {
    stopCardPayTimers();
    var bd = $('cardPayBackdrop');
    if (bd) { bd.classList.remove('open'); }
    var img = $('cardPayImg');
    if (img) { img.hidden = true; img.removeAttribute('src'); }
  }

  function isAndroidCardPay() {
    return !!(document.body && document.body.classList.contains('is-android'));
  }

  function maskCardAccount(acc) {
    var s = String(acc || '').trim();
    if (!s) { return '校园卡'; }
    if (s.length <= 6) { return s; }
    return s.slice(0, 3) + '****' + s.slice(-4);
  }

  function setCardPayProg(pct, ending) {
    var bar = $('cardPayProgBar');
    if (!bar) { return; }
    var p = Math.max(0, Math.min(100, Number(pct) || 0));
    bar.style.width = p.toFixed(1) + '%';
    bar.classList.toggle('is-ending', !!ending);
  }

  function cardPayFail(msg) {
    var img = $('cardPayImg');
    var loading = $('cardPayLoading');
    var status = $('cardPayStatus');
    if (img) { img.hidden = true; img.removeAttribute('src'); }
    setCardPayProg(0, false);
    if (loading) { loading.hidden = false; loading.textContent = '付款码暂不可用，点此重试'; }
    if (status) {
      status.textContent = msg || '付款码生成失败';
      status.classList.remove('is-ok');
      status.classList.add('is-warn');
    }
  }

  function loadCardPay() {
    stopCardPayTimers();
    var mySeq = cardPaySeq;
    var img = $('cardPayImg');
    var loading = $('cardPayLoading');
    var status = $('cardPayStatus');
    var meta = $('cardPayMeta');
    if (img) { img.hidden = true; img.removeAttribute('src'); }
    setCardPayProg(100, false);
    if (loading) {
      loading.hidden = false;
      loading.innerHTML = '<span class="card-qr-spin" aria-hidden="true"></span><span>正在生成付款码…</span>';
    }
    if (status) { status.textContent = ''; status.classList.remove('is-ok', 'is-warn'); }
    if (meta) { meta.textContent = ''; }
    api('/api/card/paycode').then(function (d) {
      if (mySeq !== cardPaySeq) { return; }
      if (!d || !d.ok) {
        if (d && (d.kind === 'credentials' || d.kind === 'auth' || d.kind === 'expired')) {
          closeCardPay();
          handleError(d);
          return;
        }
        cardPayFail((d && d.error) || '付款码生成失败');
        return;
      }
      var imgs = d.qrImages && d.qrImages.length ? d.qrImages : (d.qrImage ? [d.qrImage] : []);
      var okImgs = imgs.filter(function (x) { return !!x; });
      if (!okImgs.length) {
        cardPayFail('付款码二维码生成失败');
        return;
      }
      var step = Number(d.expires || 60);
      if (!isFinite(step) || step <= 0) { step = 60; }
      var ttl = $('cardPayTtl');
      if (ttl) { ttl.textContent = String(Math.round(step)); }
      if (meta) {
        meta.textContent = (d.name ? d.name + ' · ' : '')
          + '卡号 ' + maskCardAccount(d.account || d.payacc)
          + ' · 每 ' + Math.round(step) + ' 秒换码';
      }
      var idx = 0;
      var deadline = 0;
      function paint() {
        if (mySeq !== cardPaySeq) { return; }
        if (img) { img.src = okImgs[idx]; img.hidden = false; }
        if (loading) { loading.hidden = true; }
        deadline = Date.now() + step * 1000;
        cardPayDeadline = deadline;
        var left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
        setCardPayProg(100, false);
        if (status) {
          status.textContent = '请出示给扫码设备 · ' + left + ' 秒后自动更新';
          status.classList.remove('is-warn');
          status.classList.add('is-ok');
        }
      }
      function tick() {
        if (mySeq !== cardPaySeq) { return; }
        var remainMs = Math.max(0, deadline - Date.now());
        var left = Math.ceil(remainMs / 1000);
        setCardPayProg((remainMs / (step * 1000)) * 100, left <= 10);
        if (status) {
          status.textContent = left > 0
            ? '请出示给扫码设备 · ' + left + ' 秒后自动更新'
            : '正在更新付款码…';
        }
      }
      function scheduleNext() {
        if (cardPayAdvance) { clearTimeout(cardPayAdvance); cardPayAdvance = 0; }
        cardPayAdvance = setTimeout(advance, step * 1000);
      }
      function advance() {
        if (mySeq !== cardPaySeq) { return; }
        idx++;
        if (idx < okImgs.length) {
          paint();
          scheduleNext();
        } else {
          loadCardPay();
        }
      }
      cardPayResumeFn = function () {
        if (mySeq !== cardPaySeq) { return; }
        var now = Date.now();
        if (cardPayDeadline && now >= cardPayDeadline) {
          var skipped = Math.floor((now - cardPayDeadline) / (step * 1000)) + 1;
          idx += skipped;
          if (idx < okImgs.length) {
            paint();
            scheduleNext();
          } else {
            loadCardPay();
          }
        } else {
          tick();
        }
      };
      paint();
      cardPayTick = setInterval(tick, 1000);
      scheduleNext();
    }).catch(function () {
      if (mySeq !== cardPaySeq) { return; }
      cardPayFail('连接本地服务失败，请重试');
    });
  }

  function openCardPay() {
    if (!isAndroidCardPay()) { return; }
    var bd = $('cardPayBackdrop');
    if (!bd) { return; }
    bd.classList.add('open');
    loadCardPay();
  }

  function stopCardQr(cancelServer) {
    cardQrSeq++;
    cardQrPollInflight = false;
    if (cardQrTimer) { clearInterval(cardQrTimer); cardQrTimer = 0; }
    if (cancelServer && cardQrActive) {
      cardQrActive = false;
      api('/api/jw/ahu_qr/cancel', {}).catch(function () {});
    } else if (cancelServer) {
      cardQrActive = false;
    }
  }

  function setCardQrStatus(txt, tone) {
    var el = $('cardQrStatus');
    if (!el) { return; }
    el.textContent = txt || '';
    el.classList.toggle('is-ok', tone === 'ok');
    el.classList.toggle('is-warn', tone === 'warn');
  }

  function setCardQrStale(on, label) {
    var frame = $('cardQrFrame');
    var stale = $('cardQrStale');
    var txt = $('cardQrStaleText');
    if (frame) { frame.classList.toggle('is-stale', !!on); }
    if (stale) { stale.hidden = !on; }
    if (txt && label) { txt.textContent = label; }
  }

  function setCardQrLoading(on, label) {
    var ph = $('cardQrPh');
    if (!ph) { return; }
    ph.hidden = !on;
    if (on) {
      ph.innerHTML = '<span class="card-qr-spin" aria-hidden="true"></span><span>' + (label || '正在获取二维码…') + '</span>';
    }
  }

  function syncCardAuthUi() {
    var showQr = (cardAuthTab === 'qr');
    var seg = $('cardAuthSeg');
    if (seg) {
      Array.prototype.forEach.call(seg.querySelectorAll('[data-card-auth]'), function (b) {
        var on = b.getAttribute('data-card-auth') === cardAuthTab;
        b.classList.toggle('is-on', on);
        b.setAttribute('aria-selected', on ? 'true' : 'false');
      });
    }
    if ($('cardQrPane')) { $('cardQrPane').hidden = !showQr; }
    if ($('cardPwdPane')) { $('cardPwdPane').hidden = showQr; }
  }

  function pollCardQrOnce(mySeq) {
    if (mySeq !== cardQrSeq || cardQrPollInflight) { return; }
    cardQrPollInflight = true;
    api('/api/jw/ahu_qr/poll').then(function (p) {
      cardQrPollInflight = false;
      if (mySeq !== cardQrSeq || !p) { return; }
      var st = p.status || 'idle';
      if (st === 'scanned') {
        setCardQrStatus(p.message || '已扫码，请确认登录', 'ok');
      } else if (st === 'confirming') {
        setCardQrStatus('已确认，正在同步校园卡与教务…', 'ok');
      } else if (st === 'ok') {
        cardQrActive = false;
        stopCardQr(false);
        setCardQrStale(false);
        if (p.username && $('cardUser')) { $('cardUser').value = p.username; }
        if (p.cardSynced) {
          setCardQrStatus(p.message || '登录成功！正在加载校园卡余额与流水…', 'ok');
          loadOverview();
        } else {
          setCardQrStale(true, '未拿到校园卡票据，点此重试');
          setCardQrStatus('教务已登录，但校园卡单点票据未生效，请点此重扫或切「账号密码」登录', 'warn');
        }
      } else if (st === 'idle' || st === 'expired' || st === 'cancelled' || st === 'error') {
        cardQrActive = false;
        stopCardQr(false);
        var staleLabel = st === 'expired' ? '已过期，点此刷新' : (st === 'cancelled' ? '已取消，点此刷新' : '已失效，点此刷新');
        setCardQrStale(true, staleLabel);
        setCardQrStatus(
          st === 'idle' ? '二维码会话已失效，请点击刷新' : (p.message || '扫码未完成，请点击刷新重试'),
          'warn'
        );
      }
    }).catch(function () {
      cardQrPollInflight = false;
    });
  }

  function startCardQr() {
    if (!isOpen()) { return; }
    stopCardQr(false);
    syncCardAuthUi();
    var mySeq = ++cardQrSeq;
    cardQrUrl = '';
    var img = $('cardQrImg');
    var copyBtn = $('cardQrCopy');
    if (img) { img.hidden = true; img.removeAttribute('src'); }
    setCardQrStale(false);
    setCardQrLoading(true, '正在获取二维码…');
    if (copyBtn) { copyBtn.hidden = true; }
    setCardQrStatus('正在向智慧安大请求二维码…', '');
    cardQrActive = true;

    api('/api/jw/ahu_qr/start', { mode: 'cas', target: 'card' }).then(function (d) {
      if (mySeq !== cardQrSeq) { return; }
      if (!d || !d.ok || !d.qrImage) {
        cardQrActive = false;
        setCardQrLoading(false);
        setCardQrStale(true, '获取失败，点此重试');
        setCardQrStatus((d && d.error) || '获取二维码失败', 'warn');
        return;
      }
      if (img) { img.src = d.qrImage; img.hidden = false; }
      setCardQrLoading(false);
      setCardQrStale(false);
      cardQrUrl = d.qrUrl || '';
      if (copyBtn) { copyBtn.hidden = !cardQrUrl; }
      setCardQrStatus(d.message || '请使用微信或钉钉扫码（成功后自动登录校园卡与教务）', '');

      cardQrTimer = setInterval(function () {
        if (mySeq !== cardQrSeq) { stopCardQr(false); return; }
        pollCardQrOnce(mySeq);
      }, 1500);
    }).catch(function () {
      if (mySeq !== cardQrSeq) { return; }
      cardQrActive = false;
      setCardQrLoading(false);
      setCardQrStale(true, '网络异常，点此重试');
      setCardQrStatus('连接本地服务失败，请重试', 'warn');
    });
  }

  function todayMonth() {
    var d = new Date();
    return d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2);
  }

  function api(path, body) {
    var opt = { headers: { 'Accept': 'application/json' }, cache: 'no-store' };
    if (body !== undefined) {
      opt.method = 'POST';
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body || {});
    }
    return fetch(path, opt).then(function (r) {
      return r.json().catch(function () { return { ok: false, error: 'HTTP ' + r.status }; });
    });
  }

  function money(cents, sign) {
    var v = Math.abs(Number(cents || 0)) / 100;
    var text = v.toFixed(2);
    if (sign === '+') { return '+' + text; }
    if (sign === '-') { return '-' + text; }
    return text;
  }

  function setBusy(on) {
    state.busy = !!on;
    var btn = $('cardRefresh');
    if (btn) { btn.classList.toggle('spin', !!on); }
    var lb = $('cardLoginBtn');
    if (lb) { lb.disabled = !!on; }
  }

  function showLogin(message, okTone, keepTab) {
    var box = $('cardLogin');
    if (!box) { return; }
    setCardPayEntry(false);
    closeCardPay();
    box.hidden = false;
    if ($('cardLogoutBtn')) { $('cardLogoutBtn').hidden = true; }
    var msg = $('cardLoginMsg');
    if (msg) {
      msg.textContent = message || '';
      msg.classList.toggle('ok', !!okTone);
    }
    if (!keepTab) {
      syncCardAuthUi();
      if (cardAuthTab === 'qr' && !cardQrTimer && !cardQrActive && isOpen()) {
        startCardQr();
      }
    }
  }

  function hideLogin() {
    stopCardQr(true);
    setCardPayEntry(true);
    var box = $('cardLogin');
    if (box) { box.hidden = true; }
    if ($('cardLogoutBtn')) { $('cardLogoutBtn').hidden = false; }
  }

  function animateBalance(cents) {
    var el = $('cardBalance');
    if (!el) { return; }
    var target = Number(cents || 0) / 100;
    if (!isFinite(target) || target < 0) { target = 0; }
    var calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var start = parseFloat(el.textContent);
    if (!isFinite(start) || calm) { start = target; }
    if (Math.abs(target - start) < 0.005) { el.textContent = target.toFixed(2); return; }
    var begun = 0;
    function step(ts) {
      if (!begun) { begun = ts; }
      var k = Math.min(1, (ts - begun) / 480);
      var eased = 1 - Math.pow(1 - k, 3);
      el.textContent = (start + (target - start) * eased).toFixed(2);
      if (k < 1) { requestAnimationFrame(step); }
    }
    requestAnimationFrame(step);
  }

  function escapeHtml(text) {
    return String(text == null ? '' : text).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function renderHero(card) {
    if (!card) { return; }
    animateBalance(Number(card.balance || 0));
    if ($('cardOwner')) {
      $('cardOwner').textContent = (card.name || '校园卡') + (card.sno ? ' · ' + card.sno : '');
    }
    if ($('cardNo')) {
      $('cardNo').textContent = card.cardNo ? ('卡号 ' + card.cardNo) : '—';
    }
    if ($('cardStatus')) {
      $('cardStatus').textContent = card.status || '正常';
    }
    if ($('cardType')) {
      $('cardType').textContent = card.cardType || '校园卡';
    }
    var hero = $('cardHero');
    if (hero) {
      hero.setAttribute('data-tone', card.status && card.status !== '正常' ? 'warn' : 'ok');
    }
    var box = $('cardAccounts');
    if (box) {
      var list = (card.accounts || []).filter(function (a) { return a && a.name; });
      if (list.length > 1) {
        box.hidden = false;
        box.innerHTML = list.map(function (a) {
          return '<span class="card-account-chip">' + escapeHtml(a.name) +
            ' <b>¥' + money(a.balance) + '</b></span>';
        }).join('');
      } else {
        box.hidden = true;
        box.innerHTML = '';
      }
    }
  }

  function renderSummary(summary, total) {
    if ($('cardExpense')) { $('cardExpense').textContent = summary ? '¥' + summary.expenseText : '--'; }
    if ($('cardIncome')) { $('cardIncome').textContent = summary ? '¥' + summary.incomeText : '--'; }
    if ($('cardCount')) { $('cardCount').textContent = (total === null || total === undefined) ? '--' : String(total); }
  }

  function billIcon(record) {
    if (record.income) { return '↑'; }
    var kind = (record.kind || '') + (record.place || '');
    if (/食堂|餐|饭|食/.test(kind)) { return '🍚'; }
    if (/超市|便利|商店/.test(kind)) { return '🛒'; }
    if (/水|热水|浴室|澡/.test(kind)) { return '🚿'; }
    if (/电/.test(kind)) { return '⚡'; }
    if (/网/.test(kind)) { return '🌐'; }
    if (/打印|复印/.test(kind)) { return '🖨'; }
    if (/图书|借/.test(kind)) { return '📚'; }
    return '💳';
  }

  function dayOf(time) {
    var raw = String(time || '');
    var match = raw.match(/(\d{4})-(\d{1,2})-(\d{1,2})/);
    if (!match) { return '未知日期'; }
    return match[1] + '-' + ('0' + match[2]).slice(-2) + '-' + ('0' + match[3]).slice(-2);
  }

  function renderBills(records, append) {
    var box = $('cardBills');
    if (!box) { return; }
    if (!append) {
      box.innerHTML = '';
      box.removeAttribute('data-last-day');
    } else {
      var empty = box.querySelector('.card-empty');
      if (empty) { box.removeChild(empty); }
    }
    if (!records || !records.length) {
      if (!append) {
        box.innerHTML = '<p class="card-empty">这个月还没有流水</p>';
      }
      return;
    }
    var lastDay = box.getAttribute('data-last-day') || '';
    var html = [];
    records.forEach(function (record) {
      var day = dayOf(record.time);
      if (day !== lastDay) {
        html.push('<p class="card-day"><span>' + day + '</span></p>');
        lastDay = day;
      }
      var clock = String(record.time || '').slice(11, 16);
      var sub = [clock, record.detail || record.kind, record.terminal ? '窗口 ' + record.terminal : '']
        .filter(Boolean).join(' · ');
      html.push(
        '<div class="card-bill" data-income="' + (record.income ? '1' : '0') + '">' +
          '<span class="card-bill-icon" aria-hidden="true">' + billIcon(record) + '</span>' +
          '<div class="card-bill-main">' +
            '<p class="card-bill-place">' + escapeHtml(record.place || record.kind || '校园卡交易') +
              (record.refund ? ' <small>退款</small>' : '') + '</p>' +
            '<p class="card-bill-sub">' + escapeHtml(sub) + '</p>' +
          '</div>' +
          '<div class="card-bill-amount">' + money(record.amount, record.income ? '+' : '-') +
            '<small>余额 ¥' + money(record.balance) + '</small></div>' +
        '</div>'
      );
    });
    box.insertAdjacentHTML('beforeend', html.join(''));
    box.setAttribute('data-last-day', lastDay);
  }

  function updateMoreButton() {
    var btn = $('cardMore');
    if (!btn) { return; }
    var more = state.pages === null || state.page < state.pages;
    btn.hidden = !more;
    btn.disabled = state.busy;
    btn.textContent = state.busy ? '加载中…' : '加载更多';
  }

  function loadOverview() {
    if (state.busy) { return; }
    setBusy(true);
    state.month = $('cardMonth') && $('cardMonth').value ? $('cardMonth').value : todayMonth();
    if ($('cardMonth') && !$('cardMonth').value) { $('cardMonth').value = state.month; }
    var url = '/api/card/overview?month=' + encodeURIComponent(state.month) +
      (state.type ? '&type=' + encodeURIComponent(state.type) : '');
    api(url).then(function (res) {
      setBusy(false);
      if (!res || !res.ok) {
        handleError(res);
        return;
      }
      state.loaded = true;
      state.page = 1;
      state.pages = res.pages === undefined ? null : res.pages;
      hideLogin();
      renderHero(res.card);
      renderSummary(res.summary, res.total);
      renderBills(res.records || [], false);
      updateMoreButton();
    }).catch(function (err) {
      setBusy(false);
      handleError({ error: '读取失败：' + err });
    });
  }

  function handleError(res) {
    var kind = (res && res.kind) || 'error';
    var message = (res && res.error) || '读取失败';
    if (kind === 'credentials' || kind === 'auth' || kind === 'expired') {
      if (state.loaded) { clearCardDom(); }
      showLogin(message);
      return;
    }
    var box = $('cardBills');
    if (box && !state.loaded) {
      box.innerHTML = '<p class="card-empty">' + escapeHtml(message) + '</p>';
    } else if (box) {
      box.insertAdjacentHTML('beforeend', '<p class="card-empty">' + escapeHtml(message) + '</p>');
    }
  }

  function loadRecords(append) {
    if (state.busy) { return; }
    setBusy(true);
    var nextPage = append ? state.page + 1 : 1;
    var url = '/api/card/records?month=' + encodeURIComponent(state.month) +
      '&page=' + nextPage + (state.type ? '&type=' + state.type : '');
    api(url).then(function (res) {
      setBusy(false);
      if (!res || !res.ok) {
        handleError(res);
        return;
      }
      if (append) {
        state.page = nextPage;
        state.pages = res.pages === undefined ? state.pages : res.pages;
        renderBills(res.records || [], true);
      } else {
        state.page = 1;
        state.pages = res.pages === undefined ? null : res.pages;
        renderBills(res.records || [], false);
      }
      updateMoreButton();
    }).catch(function (err) {
      setBusy(false);
      handleError({ error: '读取失败：' + err });
    });
  }

  function doLogin() {
    if (state.busy) { return; }
    var user = ($('cardUser') && $('cardUser').value || '').trim();
    var pass = ($('cardPass') && $('cardPass').value) || '';
    if (!pass) {
      showLogin('先填智慧安大密码', false, true);
      return;
    }
    setBusy(true);
    showLogin('正在登录智慧安大…', true, true);
    api('/api/card/login', { username: user, password: pass }).then(function (res) {
      setBusy(false);
      if (!res || !res.ok) {
        showLogin((res && res.error) || '登录失败', false, true);
        return;
      }
      if ($('cardPass')) { $('cardPass').value = ''; }
      hideLogin();
      state.loaded = true;
      state.month = (res && res.month) || ($('cardMonth') && $('cardMonth').value) || todayMonth();
      if ($('cardMonth')) { $('cardMonth').value = state.month; }
      state.page = 1;
      state.pages = res.pages === undefined ? null : res.pages;
      renderHero(res.card);
      renderSummary(res.summary, res.total);
      renderBills(res.records || [], false);
      updateMoreButton();
    }).catch(function (err) {
      setBusy(false);
      showLogin('登录失败：' + err, false, true);
    });
  }

  function openCard() {
    var view = $('viewCard');
    if (!view) { return; }
    if (document.body.classList.contains('mode-jw')) {
      if (window.HFUTJw && typeof window.HFUTJw.close === 'function') {
        window.HFUTJw.close();
      } else {
        var jw = $('viewJw');
        if (jw) { jw.hidden = true; }
      }
    }
    document.body.classList.remove('mode-jw', 'mode-tt', 'mode-settings', 'mode-about', 'mode-fun');
    ['settingsBackdrop', 'aboutBackdrop', 'funReportBackdrop'].forEach(function (id) {
      var el = $(id);
      if (el) { el.classList.remove('open'); }
    });
    document.body.classList.add('mode-card');
    view.hidden = false;
    var btn = $('btnCard');
    if (btn) { btn.setAttribute('aria-pressed', 'true'); }
    window.scrollTo({ top: 0, behavior: 'smooth' });
    if (!state.loaded) {
      api('/api/card/state').then(function (res) {
        if ($('cardUser') && res && res.username) { $('cardUser').value = res.username; }
        if (res && res.loggedIn) {
          loadOverview();
        } else if (res && res.hasPassword) {
          loadOverview();
        } else {
          showLogin('');
        }
      }).catch(function () { loadOverview(); });
    }
  }

  function closeCard() {
    stopCardQr(true);
    closeCardPay();
    var view = $('viewCard');
    document.body.classList.remove('mode-card');
    if (view) { view.hidden = true; }
    var btn = $('btnCard');
    if (btn) { btn.setAttribute('aria-pressed', 'false'); }
  }

  function isOpen() {
    return document.body.classList.contains('mode-card');
  }

  function clearCardDom() {
    setCardPayEntry(false);
    closeCardPay();
    state.loaded = false;
    state.page = 1;
    state.pages = null;
    state.type = '';
    if ($('cardBalance')) { $('cardBalance').textContent = '--'; }
    if ($('cardOwner')) { $('cardOwner').textContent = '未登录'; }
    if ($('cardNo')) { $('cardNo').textContent = '—'; }
    if ($('cardStatus')) { $('cardStatus').textContent = '—'; }
    if ($('cardType')) { $('cardType').textContent = '校园卡'; }
    if ($('cardAccounts')) { $('cardAccounts').hidden = true; $('cardAccounts').innerHTML = ''; }
    if ($('cardExpense')) { $('cardExpense').textContent = '--'; }
    if ($('cardIncome')) { $('cardIncome').textContent = '--'; }
    if ($('cardCount')) { $('cardCount').textContent = '--'; }
    if ($('cardBills')) { $('cardBills').innerHTML = ''; }
    if ($('cardMore')) { $('cardMore').hidden = true; }
    if ($('cardPass')) { $('cardPass').value = ''; }
    if ($('cardLoginMsg')) { $('cardLoginMsg').textContent = ''; }
    if ($('cardLogoutBtn')) { $('cardLogoutBtn').hidden = true; }
    var segEl = $('cardTypeSeg');
    if (segEl) {
      Array.prototype.forEach.call(segEl.querySelectorAll('button'), function (b) {
        var isAll = !(b.getAttribute('data-type'));
        b.classList.toggle('on', isAll);
        b.setAttribute('aria-selected', isAll ? 'true' : 'false');
      });
    }
  }

  function resetCard() {
    cardAuthTab = 'qr';
    clearCardDom();
    if ($('cardLogin')) { $('cardLogin').hidden = true; }
    closeCard();
  }

  function doLogout() {
    if (state.busy) { return; }
    setBusy(true);
    api('/api/card/logout', {}).then(function () {
      setBusy(false);
      clearCardDom();
      showLogin('已退出校园卡账号，可重新登录或切换学号', true);
    }).catch(function () {
      setBusy(false);
      clearCardDom();
      showLogin('已退出校园卡账号');
    });
  }

  function boot() {
    var btn = $('btnCard');
    if (btn) {
      btn.addEventListener('click', function () { isOpen() ? closeCard() : openCard(); });
    }
    var backBtn = $('cardBackBtn');
    if (backBtn) {
      backBtn.addEventListener('click', closeCard);
    }
    var logoutBtn = $('cardLogoutBtn');
    if (logoutBtn) {
      logoutBtn.addEventListener('click', doLogout);
    }
    var refresh = $('cardRefresh');
    if (refresh) { refresh.addEventListener('click', function () { loadOverview(); }); }
    var payBtn = $('cardPayBtn');
    if (payBtn) { payBtn.addEventListener('click', openCardPay); }
    var payClose = $('cardPayClose');
    if (payClose) { payClose.addEventListener('click', closeCardPay); }
    var payRefresh = $('cardPayRefresh');
    if (payRefresh) { payRefresh.addEventListener('click', loadCardPay); }
    var payFrame = $('cardPayFrame');
    if (payFrame) {
      payFrame.addEventListener('click', loadCardPay);
      payFrame.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          loadCardPay();
        }
      });
    }
    var payBackdrop = $('cardPayBackdrop');
    if (payBackdrop) {
      payBackdrop.addEventListener('click', function (e) {
        if (e.target === payBackdrop) { closeCardPay(); }
      });
    }
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && payBackdrop && payBackdrop.classList.contains('open')) {
        closeCardPay();
      }
    });
    var loginBtn = $('cardLoginBtn');
    if (loginBtn) { loginBtn.addEventListener('click', doLogin); }
    var passEye = $('cardPassEye');
    if (passEye) {
      passEye.addEventListener('click', function () {
        var inp = $('cardPass');
        if (!inp) { return; }
        inp.type = (inp.type === 'password') ? 'text' : 'password';
      });
    }
    var authSeg = $('cardAuthSeg');
    if (authSeg) {
      authSeg.addEventListener('click', function (e) {
        var b = e.target && e.target.closest ? e.target.closest('[data-card-auth]') : null;
        if (!b) { return; }
        var tab = b.getAttribute('data-card-auth') || 'qr';
        if (tab === cardAuthTab) { return; }
        cardAuthTab = tab;
        syncCardAuthUi();
        if (tab === 'qr') {
          startCardQr();
        } else {
          stopCardQr(true);
          if ($('cardPass')) { $('cardPass').focus(); }
        }
      });
    }
    var qrRefresh = $('cardQrRefresh');
    if (qrRefresh) { qrRefresh.addEventListener('click', startCardQr); }
    var qrFrame = $('cardQrFrame');
    if (qrFrame) {
      qrFrame.addEventListener('click', startCardQr);
      qrFrame.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          startCardQr();
        }
      });
    }
    var qrCopy = $('cardQrCopy');
    if (qrCopy) {
      qrCopy.addEventListener('click', function () {
        if (!cardQrUrl) { return; }
        copyCardText(cardQrUrl, function () {
          setCardQrStatus('已复制授权链接，去微信粘贴打开确认即可', 'ok');
        }, function () {
          setCardQrStatus('复制失败，请截屏二维码到微信扫一扫', 'warn');
        });
      });
    }
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) { return; }
      if (cardQrTimer && isOpen()) {
        pollCardQrOnce(cardQrSeq);
      }
      if (payBackdrop && payBackdrop.classList.contains('open') && cardPayResumeFn) {
        cardPayResumeFn();
      }
    });
    var pass = $('cardPass');
    if (pass) {
      pass.addEventListener('keydown', function (e) { if (e.key === 'Enter') { doLogin(); } });
    }
    var month = $('cardMonth');
    if (month) {
      month.value = todayMonth();
      month.addEventListener('change', function () {
        state.month = month.value || todayMonth();
        state.type = '';
        var segEl = $('cardTypeSeg');
        if (segEl) {
          Array.prototype.forEach.call(segEl.querySelectorAll('button'), function (b) {
            var isAll = !(b.getAttribute('data-type'));
            b.classList.toggle('on', isAll);
            b.setAttribute('aria-selected', isAll ? 'true' : 'false');
          });
        }
        loadOverview();
      });
    }
    var seg = $('cardTypeSeg');
    if (seg) {
      seg.addEventListener('click', function (e) {
        var target = e.target.closest('button[data-type]');
        if (!target) { return; }
        Array.prototype.forEach.call(seg.querySelectorAll('button'), function (b) {
          var on = b === target;
          b.classList.toggle('on', on);
          b.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        state.type = target.getAttribute('data-type') || '';
        loadRecords(false);
      });
    }
    var more = $('cardMore');
    if (more) { more.addEventListener('click', function () { loadRecords(true); }); }

    /* 系统返回键统一由 mobile.js → jw.js（先关前景弹层再退 mode-card，并同步底部导航）接管 */

    function tryOpenFromHash() {
      if (/card$/.test(location.hash || '') && document.body.classList.contains('has-card')) {
        openCard();
        return true;
      }
      return false;
    }
    if (!tryOpenFromHash() && /card$/.test(location.hash || '')) {
      var onSchoolReady = function () {
        if (tryOpenFromHash()) {
          window.removeEventListener('hfut:school-change', onSchoolReady);
        }
      };
      window.addEventListener('hfut:school-change', onSchoolReady);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.HFUTCard = {
    open: openCard,
    close: closeCard,
    closePay: closeCardPay,
    isOpen: isOpen,
    reset: resetCard,
    reload: function () { loadOverview(); }
  };
})();
