/* ============================================================================
   HFUTone · 动效与触感微交互控制器（零依赖 / Chromium 83+ & Android WebView 兼容）
   - 滑动弹性指示器：side-tabs / set-nav / cx-login-tabs / jw-tabs / seg
   - 平滑手风琴折叠：<details.set-fold> 与 <details.q-fold>
   - 触感水墨涟漪：按压起点扩散反馈
   - 列表阶梯入场：动态渲染卡片渐次浮现（播放完毕自动清理 class 防锁死悬停）
   - 滚动顶栏阴影：容器向下滚动时自动浮起
   ========================================================================== */
(function () {
  'use strict';

  function reducedMotion() {
    try {
      return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (e) {
      return false;
    }
  }

  /* ------------------------------------------------ 1. 滑动弹性胶囊指示器 */
  var TRACK_SPECS = [
    { sel: '.side-tabs', ink: false },
    { sel: '.set-nav', ink: false },
    { sel: '.cx-login-tabs', ink: false },
    { sel: '.jw-tabs', ink: false },
    { sel: '.seg', ink: true }
  ];
  var trackedEls = [];

  function findActiveBtn(track) {
    return track.querySelector('button.is-on, button.is-active, button.on, button[aria-selected="true"]');
  }

  function hasClass(el, cls) {
    if (!el) { return false; }
    if (el.classList && el.classList.contains && el.classList.contains(cls)) { return true; }
    return typeof el.className === 'string' && (' ' + el.className + ' ').indexOf(' ' + cls + ' ') >= 0;
  }

  function findPill(track) {
    var kids = track && track.children;
    if (!kids) { return null; }
    for (var i = 0; i < kids.length; i++) {
      if (hasClass(kids[i], 'mo-pill')) {
        return kids[i];
      }
    }
    return null;
  }

  function syncTrack(track, instant) {
    if (!track) { return; }
    var pill = findPill(track);
    if (!pill) { return; }
    var active = findActiveBtn(track);
    if (!active || active.offsetWidth <= 0 || active.offsetHeight <= 0) {
      pill.style.opacity = '0';
      return;
    }
    // 此前处于隐藏态的轨道首次现身时必须瞬间落位，不能从 (0,0) 飞入
    var snap = !!instant || pill.style.opacity !== '1' || reducedMotion();
    if (snap) {
      pill.classList.add('is-instant');
    } else {
      pill.classList.remove('is-instant');
    }
    var x = active.offsetLeft;
    var y = active.offsetTop;
    pill.style.width = active.offsetWidth + 'px';
    pill.style.height = active.offsetHeight + 'px';
    pill.style.transform = 'translate3d(' + x + 'px,' + y + 'px,0)';
    pill.style.opacity = '1';
    track.classList.add('mo-ready');

    if (snap && !reducedMotion()) {
      requestAnimationFrame(function () {
        requestAnimationFrame(function () {
          pill.classList.remove('is-instant');
        });
      });
    }
  }

  function syncAllTracks(instant) {
    trackedEls.forEach(function (t) { syncTrack(t, instant); });
  }

  function initTracks() {
    TRACK_SPECS.forEach(function (spec) {
      var list = document.querySelectorAll(spec.sel);
      Array.prototype.forEach.call(list, function (track) {
        if (track.dataset && track.dataset.moTrackWired) { return; }
        if (track.dataset) { track.dataset.moTrackWired = '1'; }
        track.classList.add('mo-track');
        if (spec.ink) { track.classList.add('mo-track-ink'); }

        var pill = document.createElement('span');
        pill.className = 'mo-pill is-instant';
        pill.setAttribute('aria-hidden', 'true');
        track.insertBefore(pill, track.firstChild);
        trackedEls.push(track);

        syncTrack(track, true);

        if (typeof MutationObserver !== 'undefined') {
          var mo = new MutationObserver(function (muts) {
            var relevant = muts.some(function (m) {
              var tgt = m.target;
              if (!tgt || tgt === track) { return false; }
              if (tgt.classList && tgt.classList.contains('mo-pill')) { return false; }
              return true;
            });
            if (relevant) { syncTrack(track, false); }
          });
          mo.observe(track, {
            subtree: true,
            attributes: true,
            attributeFilter: ['class', 'aria-selected']
          });
        }
        if (typeof ResizeObserver !== 'undefined') {
          var ro = new ResizeObserver(function () { syncTrack(track, true); });
          ro.observe(track);
        }
      });
    });

    // 弹层或侧栏刚展开时，此前 display:none 的轨道需要即时校准一次
    document.addEventListener('click', function () {
      requestAnimationFrame(function () { syncAllTracks(false); });
    }, true);

    var resizeTimer = null;
    window.addEventListener('resize', function () {
      if (resizeTimer) { clearTimeout(resizeTimer); }
      resizeTimer = setTimeout(function () { syncAllTracks(true); }, 90);
    });
  }

  /* ------------------------------------------------ 2. 平滑手风琴折叠 */
  function initDetailsFold() {
    document.addEventListener('click', function (e) {
      if (reducedMotion()) { return; }
      var sum = e.target && e.target.closest ? e.target.closest('summary.set-fold-head, summary.q-fold-sum') : null;
      if (!sum) { return; }
      var details = sum.parentElement;
      if (!details || details.tagName !== 'DETAILS') { return; }
      var body = sum.nextElementSibling;
      if (!body) { return; }
      if (details.dataset && details.dataset.moBusy === '1') {
        e.preventDefault();
        return;
      }

      e.preventDefault();
      if (details.dataset) { details.dataset.moBusy = '1'; }

      var cleaned = false;
      var timer = null;
      function finish(wasOpen) {
        if (cleaned) { return; }
        cleaned = true;
        if (timer) { clearTimeout(timer); }
        body.removeEventListener('transitionend', onEnd);
        body.classList.remove('mo-fold-animating');
        body.style.maxHeight = '';
        body.style.opacity = '';
        body.style.transform = '';
        if (wasOpen) { details.open = false; }
        if (details.dataset) { delete details.dataset.moBusy; }
      }
      function onEnd(ev) {
        if (ev && ev.target !== body) { return; }
        finish(closing);
      }

      var closing = !!details.open;
      body.addEventListener('transitionend', onEnd);
      timer = setTimeout(function () { finish(closing); }, 320);

      if (closing) {
        var curH = body.scrollHeight;
        body.style.maxHeight = curH + 'px';
        body.style.opacity = '1';
        body.style.transform = 'translateY(0)';
        void body.offsetHeight;
        body.classList.add('mo-fold-animating');
        requestAnimationFrame(function () {
          body.style.maxHeight = '0px';
          body.style.opacity = '0';
          body.style.transform = 'translateY(-4px)';
        });
      } else {
        details.open = true;
        var targetH = body.scrollHeight;
        body.style.maxHeight = '0px';
        body.style.opacity = '0';
        body.style.transform = 'translateY(-4px)';
        void body.offsetHeight;
        body.classList.add('mo-fold-animating');
        requestAnimationFrame(function () {
          body.style.maxHeight = targetH + 'px';
          body.style.opacity = '1';
          body.style.transform = 'translateY(0)';
        });
      }
    });
  }

  /* ------------------------------------------------ 3. 触感水墨涟漪 */
  function initRipple() {
    var HOST_SEL = 'button.primary, .head-actions button:not(#btnYkt), .q-opt-btn, .q-ai-btn, .q-body button, .ykt-row-btns button, .sheet-actions button';
    document.addEventListener('pointerdown', function (e) {
      if (reducedMotion()) { return; }
      if (e.button !== undefined && e.button !== 0) { return; }
      var btn = e.target && e.target.closest ? e.target.closest(HOST_SEL) : null;
      if (!btn || btn.disabled) { return; }
      var rect = btn.getBoundingClientRect ? btn.getBoundingClientRect() : null;
      if (!rect || !rect.width || !rect.height) { return; }

      var size = Math.max(rect.width, rect.height) * 1.45;
      var x = (typeof e.clientX === 'number' && e.clientX) ? (e.clientX - rect.left) : (rect.width / 2);
      var y = (typeof e.clientY === 'number' && e.clientY) ? (e.clientY - rect.top) : (rect.height / 2);

      var rip = document.createElement('span');
      rip.className = 'mo-ripple';
      rip.setAttribute('aria-hidden', 'true');
      rip.style.width = size + 'px';
      rip.style.height = size + 'px';
      rip.style.left = x + 'px';
      rip.style.top = y + 'px';
      btn.appendChild(rip);
      setTimeout(function () {
        if (rip && rip.parentNode) { rip.parentNode.removeChild(rip); }
      }, 480);
    }, { passive: true });
  }

  /* ------------------------------------------------ 4. 列表阶梯入场 */
  function initStagger() {
    if (typeof MutationObserver === 'undefined') { return; }
    var BOX_SEL = [
      { id: 'yktQStage', card: '.q-card' },
      { id: 'jwExamList', card: '.jw-exam-card' },
      { id: 'jwNewsList', card: '.jw-news-item' },
      { id: 'autoSignEvents', card: '.autosign-row' },
      { id: 'yktLessons', card: '.ykt-row' }
    ];

    BOX_SEL.forEach(function (item) {
      var box = document.getElementById(item.id);
      if (!box) { return; }
      var ob = new MutationObserver(function (muts) {
        if (reducedMotion()) { return; }
        var hasAdd = muts.some(function (m) { return m.addedNodes && m.addedNodes.length > 0; });
        if (!hasAdd) { return; }
        var cards = box.querySelectorAll(item.card);
        Array.prototype.forEach.call(cards, function (card, idx) {
          if (card.dataset && card.dataset.moSeen) { return; }
          if (card.dataset) { card.dataset.moSeen = '1'; }
          var delay = Math.min(idx, 7) * 32;
          card.style.setProperty('--mo-d', delay + 'ms');
          card.classList.add('mo-stagger');
          setTimeout(function () {
            card.classList.remove('mo-stagger');
          }, 360 + delay);
        });
      });
      ob.observe(box, { childList: true });
    });
  }

  /* ------------------------------------------------ 5. 滚动顶栏阴影 */
  function initScrollElevation() {
    var stages = document.querySelectorAll('.pres-stage');
    Array.prototype.forEach.call(stages, function (stage) {
      var sheet = stage.parentElement;
      var head = sheet && sheet.querySelector ? sheet.querySelector('.pres-head') : null;
      if (!head) { return; }
      stage.addEventListener('scroll', function () {
        head.classList.toggle('mo-scrolled', stage.scrollTop > 4);
      }, { passive: true });
    });
  }

  function boot() {
    initTracks();
    initDetailsFold();
    initRipple();
    initStagger();
    initScrollElevation();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.HFUTMotion = {
    syncTracks: syncAllTracks
  };
})();
