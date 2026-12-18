/* ============================================================================
   card.js —— 校园卡：余额、收支汇总、账单流水
   数据全部来自本机后端 /api/card/*（src/ycard.py 负责跟 ycard.ahu.edu.cn 通信）。
   这里只做三件事：切视图、发请求、把结果画出来。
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

  function todayMonth() {
    var d = new Date();
    return d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2);
  }

  function api(path, body) {
    var opt = { headers: { 'Accept': 'application/json' } };
    if (body !== undefined) {
      opt.method = 'POST';
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body || {});
    }
    return fetch(path, opt).then(function (r) { return r.json(); });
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

  function showLogin(message, okTone) {
    var box = $('cardLogin');
    if (!box) { return; }
    box.hidden = false;
    var msg = $('cardLoginMsg');
    if (msg) {
      msg.textContent = message || '';
      msg.classList.toggle('ok', !!okTone);
    }
  }

  function hideLogin() {
    var box = $('cardLogin');
    if (box) { box.hidden = true; }
  }

  /** 余额做个 480ms 的滚动数字：换月/刷新时能看出「值变了」，也不用等动画结束才可用。 */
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

  function renderHero(card) {
    if (!card) { return; }
    animateBalance(Number(card.balance || 0));
    $('cardOwner').textContent = (card.name || '校园卡') + (card.sno ? ' · ' + card.sno : '');
    $('cardNo').textContent = card.cardNo ? ('卡号 ' + card.cardNo) : '—';
    $('cardStatus').textContent = card.status || '正常';
    $('cardType').textContent = card.cardType || '校园卡';
    var hero = $('cardHero');
    if (hero) {
      hero.dataset.tone = card.status && card.status !== '正常' ? 'warn' : 'ok';
    }
    var box = $('cardAccounts');
    if (box) {
      var list = (card.accounts || []).filter(function (a) { return a.name; });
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

  function escapeHtml(text) {
    return String(text == null ? '' : text).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function renderSummary(summary, total) {
    $('cardExpense').textContent = summary ? '¥' + summary.expenseText : '--';
    $('cardIncome').textContent = summary ? '¥' + summary.incomeText : '--';
    $('cardCount').textContent = (total === null || total === undefined) ? '--' : String(total);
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

  function loadOverview(force) {
    if (state.busy) { return; }
    setBusy(true);
    state.month = $('cardMonth') && $('cardMonth').value ? $('cardMonth').value : todayMonth();
    if ($('cardMonth') && !$('cardMonth').value) { $('cardMonth').value = state.month; }
    var url = '/api/card/overview?month=' + encodeURIComponent(state.month) + (force ? '&force=1' : '');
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
        $('cardBills').removeAttribute('data-last-day');
        renderBills(res.records || [], false);
      }
      updateMoreButton();
    }).catch(function (err) {
      setBusy(false);
      handleError({ error: '读取失败：' + err });
    });
  }

  function doLogin() {
    var user = ($('cardUser').value || '').trim();
    var pass = $('cardPass').value || '';
    if (!pass) {
      showLogin('先填智慧安大密码');
      return;
    }
    setBusy(true);
    showLogin('正在登录智慧安大…', true);
    api('/api/card/login', { username: user, password: pass }).then(function (res) {
      setBusy(false);
      if (!res || !res.ok) {
        showLogin((res && res.error) || '登录失败');
        return;
      }
      $('cardPass').value = '';
      hideLogin();
      state.loaded = true;
      state.page = 1;
      state.pages = res.pages === undefined ? null : res.pages;
      renderHero(res.card);
      renderSummary(res.summary, res.total);
      renderBills(res.records || [], false);
      updateMoreButton();
    }).catch(function (err) {
      setBusy(false);
      showLogin('登录失败：' + err);
    });
  }

  // ------------------------------------------------------------------ 视图切换
  function openCard() {
    var view = $('viewCard');
    if (!view) { return; }
    // 先把别的板块收干净：教务视图、设置/说明这类页内浮层
    if (document.body.classList.contains('mode-jw')) {
      var jw = $('viewJw');
      if (jw) { jw.hidden = true; }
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
          loadOverview(false);
        } else if (res && res.hasPassword) {
          loadOverview(false);   // 存过密码：后端会自己换 token
        } else {
          showLogin('');
        }
      }).catch(function () { loadOverview(false); });
    }
  }

  function closeCard() {
    var view = $('viewCard');
    document.body.classList.remove('mode-card');
    if (view) { view.hidden = true; }
    var btn = $('btnCard');
    if (btn) { btn.setAttribute('aria-pressed', 'false'); }
  }

  function isOpen() {
    return document.body.classList.contains('mode-card');
  }

  function boot() {
    var btn = $('btnCard');
    if (btn) {
      btn.addEventListener('click', function () { isOpen() ? closeCard() : openCard(); });
    }
    var refresh = $('cardRefresh');
    if (refresh) { refresh.addEventListener('click', function () { loadOverview(true); }); }
    var loginBtn = $('cardLoginBtn');
    if (loginBtn) { loginBtn.addEventListener('click', doLogin); }
    var pass = $('cardPass');
    if (pass) {
      pass.addEventListener('keydown', function (e) { if (e.key === 'Enter') { doLogin(); } });
    }
    var month = $('cardMonth');
    if (month) {
      month.value = todayMonth();
      month.addEventListener('change', function () {
        state.month = month.value || todayMonth();
        $('cardBills').removeAttribute('data-last-day');
        loadRecords(false);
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
        $('cardBills').removeAttribute('data-last-day');
        loadRecords(false);
      });
    }
    var more = $('cardMore');
    if (more) { more.addEventListener('click', function () { loadRecords(true); }); }

    // 安卓物理返回键：先关校园卡，再交给原来的层级处理
    var prevBack = window.HFUTBack;
    window.HFUTBack = function () {
      if (isOpen()) { closeCard(); return true; }
      return typeof prevBack === 'function' ? prevBack() : false;
    };

    // 深链接：#card 直接打开校园卡（系统通知、桌面快捷方式都能用）
    if (/card$/.test(location.hash || '')) { openCard(); }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.HFUTCard = { open: openCard, close: closeCard, reload: function () { loadOverview(true); } };
})();
