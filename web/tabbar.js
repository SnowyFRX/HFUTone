/* ============================================================================
   tabbar.js —— 手机端底部主导航
   不重写任何业务逻辑：点底栏等于点顶栏那几个按钮，选中态从 body 的 mode-* 类反推。
   四项 = 签到 / 教务 / 校园卡 / 设置：
     · 签到 = 雨课堂 + 学习通那张卡（原来「课表」占的位置）；
     · 课表不再单独占一格，已经并进「教务」里的第一个页签。
   ========================================================================== */
(function () {
  'use strict';

  var ITEMS = [
    {
      key: 'sign', label: '签到',
      icon: '<path d="M9 4.2H7.4A1.9 1.9 0 0 0 5.5 6.1v12.1a1.9 1.9 0 0 0 1.9 1.9h9.2a1.9 1.9 0 0 0 1.9-1.9V6.1a1.9 1.9 0 0 0-1.9-1.9H15"/>' +
            '<rect x="9" y="2.6" width="6" height="3.4" rx="1.2"/><path d="M8.9 13.4l2.1 2.1 4-4.2"/>'
    },
    {
      key: 'academic', label: '教务',
      icon: '<path d="M4 5.5h6.2c1 0 1.8.8 1.8 1.8V20c0-.9-.8-1.6-1.8-1.6H4z"/><path d="M20 5.5h-6.2c-1 0-1.8.8-1.8 1.8V20c0-.9.8-1.6 1.8-1.6H20z"/>'
    },
    {
      key: 'card', label: '校园卡',
      icon: '<rect x="3" y="6" width="18" height="12.5" rx="2.6"/><path d="M3 10.4h18"/><path d="M6.6 14.6h4"/>'
    },
    {
      key: 'settings', label: '设置',
      icon: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-2.9 1.2 2 2 0 1 1-4 0 1.7 1.7 0 0 0-2.9-1.2l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1A1.7 1.7 0 0 0 3 15a2 2 0 1 1 0-4 1.7 1.7 0 0 0 1.4-2.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1A1.7 1.7 0 0 0 10 4a2 2 0 1 1 4 0 1.7 1.7 0 0 0 2.9 1.2l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1A1.7 1.7 0 0 0 21 11a2 2 0 1 1 0 4z"/>'
    }
  ];

  var buttons = {};
  var lastSignPing = 0;

  /** 没有任何全屏板块挂着的时候，脚下站的就是「签到」那一屏。 */
  function currentMode() {
    var body = document.body.classList;
    if (body.contains('mode-card')) { return 'card'; }
    if (body.contains('mode-settings')) { return 'settings'; }
    if (body.contains('mode-jw')) { return 'academic'; }
    return 'sign';
  }

  function sync() {
    var mode = currentMode();
    ITEMS.forEach(function (item) {
      var el = buttons[item.key];
      if (!el) { return; }
      if (mode === item.key) {
        el.setAttribute('aria-current', 'page');
      } else {
        el.removeAttribute('aria-current');
      }
    });
  }

  /** 离开当前板块：每个板块自己带开合逻辑，这里只负责「别让两个板块同时挂着」。 */
  function leaveMode(mode) {
    if (mode === 'card') {
      if (window.HFUTCard) { window.HFUTCard.close(); }
      return;
    }
    if (mode === 'settings') {
      var settings = document.getElementById('btnSettings');
      if (settings) { settings.click(); }
      return;
    }
    if (mode === 'academic') {
      var btn = document.getElementById('btnJw');
      if (btn) { btn.click(); }
    }
  }

  /** 签到屏：宽屏上把右侧那一栏展开（安卓本来就常驻），回到顶部并轻刷一次。 */
  function enterSign() {
    var side = document.getElementById('viewYkt');
    if (side && !side.classList.contains('is-open')) {
      var toggle = document.getElementById('btnYkt');
      if (toggle && toggle.offsetParent !== null) { toggle.click(); }
    }
    if (side) { side.scrollTop = 0; }
    if (document.scrollingElement) { document.scrollingElement.scrollTop = 0; }
    window.scrollTo({ top: 0, behavior: 'smooth' });
    pingSign();
  }

  /** 轻刷：3 秒内连点只刷一次，避免把后端签到轮询打爆。 */
  function pingSign() {
    var now = Date.now();
    if (now - lastSignPing < 3000) { return; }
    lastSignPing = now;
    fetch('/api/ykt/refresh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).catch(function () { /* 刷不到由前端轮询兜底 */ });
    setTimeout(function () {
      if (window.HFUTYkt && typeof window.HFUTYkt.refresh === 'function') {
        try { window.HFUTYkt.refresh(false); } catch (e) { /* 忽略 */ }
      }
    }, 700);
  }

  function click(key) {
    var active = currentMode();
    if (active === key) {
      if (key === 'sign') {
        // 已经在签到屏：再点一下 = 回顶 + 刷新（微信点当前 tab 的手感）
        enterSign();
      } else {
        // 其它板块再点一次 = 退回签到屏
        leaveMode(key);
      }
      setTimeout(sync, 0);
      setTimeout(sync, 120);
      return;
    }
    if (active !== 'sign') {
      leaveMode(active);
    }
    if (key === 'sign') {
      enterSign();
    } else if (key === 'card' && window.HFUTCard) {
      window.HFUTCard.open();
    } else {
      var target = { academic: 'btnJw', settings: 'btnSettings' }[key];
      var btn = document.getElementById(target);
      if (btn) { btn.click(); }
    }
    // 业务方是异步切视图的（有的要拉数据），下一个宏任务再校准一次
    setTimeout(sync, 0);
    setTimeout(sync, 120);
  }

  function build() {
    if (document.getElementById('appTabbar')) { return; }
    var nav = document.createElement('nav');
    nav.className = 'tabbar';
    nav.id = 'appTabbar';
    nav.setAttribute('aria-label', '主导航');
    ITEMS.forEach(function (item) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'tabbar-item';
      btn.setAttribute('data-tab', item.key);
      var svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox', '0 0 24 24');
      svg.setAttribute('aria-hidden', 'true');
      svg.innerHTML = item.icon;
      var lab = document.createElement('span');
      lab.textContent = item.label;
      btn.appendChild(svg);
      btn.appendChild(lab);
      btn.addEventListener('click', function () { click(item.key); });
      buttons[item.key] = btn;
      nav.appendChild(btn);
    });
    document.body.appendChild(nav);

    // body 的 mode-* 一变就重新点亮底栏
    if (window.MutationObserver) {
      new MutationObserver(sync).observe(document.body, { attributes: true, attributeFilter: ['class'] });
    }
    sync();

    // 输入框聚焦时把底栏收起来，免得盖住键盘上方的输入区
    document.addEventListener('focusin', function (e) {
      if (e.target && /INPUT|TEXTAREA/.test(e.target.tagName)) {
        document.body.classList.add('kb-open');
      }
    });
    document.addEventListener('focusout', function () {
      document.body.classList.remove('kb-open');
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', build);
  } else {
    build();
  }

  window.HFUTTabbar = { sync: sync };
})();
