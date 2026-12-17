/* ============================================================================
   HFUTone · 高阶动效与触感微交互控制器（零依赖 / Chromium 83+ & Android WebView 兼容）
   - 滑动弹性指示器：side-tabs / set-nav / cx-login-tabs / jw-tabs / seg
   - 平滑手风琴折叠：<details.set-fold> 与 <details.q-fold>
   - 物理弹性按压：scale(0.96) + 深度内阴影 + 释放超调回弹（Spring Overshoot）
   - 触感水墨涟漪：按压起点扩散反馈
   - Fluid Morph：胶囊按钮向弹窗面板的高阻尼流体形态变换
   - Shared Element Transition：Card 到详情页的共享元素平滑缩放转场
   - Conic Gradient Border + 呼吸弥散背光：自动为重点大 Card 挂载动态光效
   - Spring Cascade：全站列表元素交错弹性入场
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

  function clamp(v, lo, hi) {
    return v < lo ? lo : (v > hi ? hi : v);
  }

  function byId(id) {
    return (document && typeof document.getElementById === 'function') ? document.getElementById(id) : null;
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
        body.style.height = '';
        body.style.paddingTop = '';
        body.style.paddingBottom = '';
        body.style.opacity = '';
        if (wasOpen) { details.open = false; }
        if (details.dataset) { delete details.dataset.moBusy; }
      }
      function onEnd(ev) {
        if (ev && (ev.target !== body || ev.propertyName !== 'height')) { return; }
        finish(closing);
      }

      var closing = !!details.open;
      body.addEventListener('transitionend', onEnd);
      timer = setTimeout(function () { finish(closing); }, 290);

      if (closing) {
        var curH = body.offsetHeight;
        body.style.height = curH + 'px';
        body.style.opacity = '1';
        void body.offsetHeight;
        body.classList.add('mo-fold-animating');
        requestAnimationFrame(function () {
          body.style.height = '0px';
          body.style.paddingTop = '0px';
          body.style.paddingBottom = '0px';
          body.style.opacity = '0';
        });
      } else {
        details.open = true;
        var targetH = body.offsetHeight;
        body.style.height = '0px';
        body.style.paddingTop = '0px';
        body.style.paddingBottom = '0px';
        body.style.opacity = '0';
        void body.offsetHeight;
        body.classList.add('mo-fold-animating');
        requestAnimationFrame(function () {
          body.style.height = targetH + 'px';
          body.style.paddingTop = '';
          body.style.paddingBottom = '';
          body.style.opacity = '1';
        });
      }
    });
  }

  /* ------------------------------------ 3. 物理弹性按压 scale(0.96) + 释放超调回弹 */
  var PRESS_SEL = [
    'button',
    '.android-nav-btn',
    '.android-live-bar',
    '.jw-home-exam-chip',
    '.jw-preset-chip'
  ].join(', ');

  var activePressEl = null;
  var pressStartX = 0;
  var pressStartY = 0;
  var pressDragged = false;

  function releasePress(el, bounce) {
    if (!el) { return; }
    el.classList.remove('mo-pressing');
    if (bounce && !reducedMotion()) {
      el.classList.remove('mo-spring-release');
      void el.offsetWidth;
      el.classList.add('mo-spring-release');
      setTimeout(function () {
        if (el) { el.classList.remove('mo-spring-release'); }
      }, 360);
    }
  }

  function initSpringPress() {
    document.addEventListener('pointerdown', function (e) {
      if (reducedMotion()) { return; }
      if (e.button !== undefined && e.button !== 0) { return; }
      var btn = e.target && e.target.closest ? e.target.closest(PRESS_SEL) : null;
      if (!btn || btn.disabled) { return; }
      if (activePressEl && activePressEl !== btn) {
        releasePress(activePressEl, false);
      }
      activePressEl = btn;
      pressStartX = typeof e.clientX === 'number' ? e.clientX : 0;
      pressStartY = typeof e.clientY === 'number' ? e.clientY : 0;
      pressDragged = false;
      btn.classList.add('mo-pressable');
      if (btn.parentElement && btn.parentElement.classList && btn.parentElement.classList.contains('mo-track')) {
        btn.classList.add('mo-track-btn');
      }
      btn.classList.remove('mo-spring-release');
      btn.classList.add('mo-pressing');
    }, { passive: true });

    document.addEventListener('pointermove', function (e) {
      if (!activePressEl || pressDragged) { return; }
      var dx = Math.abs((typeof e.clientX === 'number' ? e.clientX : pressStartX) - pressStartX);
      var dy = Math.abs((typeof e.clientY === 'number' ? e.clientY : pressStartY) - pressStartY);
      if (dx > 10 || dy > 10) {
        pressDragged = true;
        var el = activePressEl;
        activePressEl = null;
        releasePress(el, false);
      }
    }, { passive: true });

    document.addEventListener('pointerup', function () {
      if (!activePressEl) { return; }
      var el = activePressEl;
      activePressEl = null;
      releasePress(el, !pressDragged);
    }, { passive: true });

    document.addEventListener('pointercancel', function () {
      if (!activePressEl) { return; }
      var el = activePressEl;
      activePressEl = null;
      releasePress(el, false);
    }, { passive: true });
  }

  /* ------------------------------------------------ 4. 触感水墨涟漪 */
  function initRipple() {
    var HOST_SEL = [
      'button.primary',
      '.head-actions button:not(#btnYkt)',
      '.q-opt-btn',
      '.q-ai-btn',
      '.q-body button',
      '.ykt-row-btns button',
      '.sheet-actions button',
      '.android-hero-main',
      '.android-hero-subbtn',
      '.android-btn-carbon',
      '.android-btn-accent',
      '.android-btn-soft',
      '.live-zoom-pill-btn',
      '.live-zoom-icon-btn',
      '.rule-course-pick',
      '.rule-pick-row',
      '.rule-picker-close',
      '.ykt-liveqr-btn',
      '.ykt-q-export-btn',
      '.scan-mode-card',
      '.scan-mode-go',
      '.scan-mode-settings',
      '.scan-mode-chip',
      '.set-pool-add',
      '.acc-btns button',
      '.ykt-qrlogin-refresh',
      '.scan-foot button'
    ].join(', ');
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

  /* ----------------------------- 5. 触发源追踪（Fluid Morph & Shared Element） */
  var lastPillOrigin = null;
  var lastCardOrigin = null;

  var CARD_ORIGIN_SEL = [
    '.android-hero-card',
    '.android-guard-strip',
    '.android-kpi-card',
    '.ykt-row',
    '.jw-exam-card',
    '.jw-tt-card',
    '.jw-course-block',
    '.jw-home-exam-chip',
    '.side-panels > .ykt-panel',
    '.live-card'
  ].join(', ');

  function captureRect(el) {
    if (!el || !el.getBoundingClientRect) { return null; }
    var r = el.getBoundingClientRect();
    if (!r || r.width < 12 || r.height < 12) { return null; }
    var br = 18;
    try {
      var cs = window.getComputedStyle(el);
      var parsed = parseFloat(cs && cs.borderTopLeftRadius);
      if (!isNaN(parsed)) { br = parsed; }
    } catch (_) {}
    return {
      left: r.left, top: r.top, width: r.width, height: r.height,
      cx: r.left + r.width / 2, cy: r.top + r.height / 2,
      radius: br, at: Date.now()
    };
  }

  function initOriginTracker() {
    document.addEventListener('click', function (e) {
      var tgt = e.target;
      if (!tgt || !tgt.closest) { return; }
      // 底部常驻导航切换 Tab 保持干净利落，不当作 Card 共享转场或弹窗源
      if (tgt.closest('#androidBottomNav')) {
        lastCardOrigin = null;
        lastPillOrigin = null;
        return;
      }
      var btn = tgt.closest('button, a, .jw-home-exam-chip');
      if (btn) {
        var pr = captureRect(btn);
        if (pr) { lastPillOrigin = pr; }
      }
      var card = tgt.closest(CARD_ORIGIN_SEL);
      if (card) {
        var cr = captureRect(card);
        if (cr) { lastCardOrigin = cr; }
      } else {
        lastCardOrigin = null;
      }
    }, true);
  }

  /* ------------------------------------ 6. Fluid Morph（胶囊按钮 -> 弹窗面板） */
  function runFluidMorph(sheet, origin) {
    if (!sheet || !origin || reducedMotion()) { return; }
    if ((Date.now() - origin.at) > 750) { return; }
    var target = sheet.getBoundingClientRect ? sheet.getBoundingClientRect() : null;
    if (!target || target.width < 40 || target.height < 40) { return; }

    var dx = origin.cx - (target.left + target.width / 2);
    var dy = origin.cy - (target.top + target.height / 2);
    var sx = clamp(origin.width / target.width, 0.28, 0.92);
    var sy = clamp(origin.height / target.height, 0.16, 0.92);
    var startRad = clamp(Math.round(origin.radius / Math.min(sx, sy)), 24, 96);

    sheet.classList.add('mo-morph-active');
    sheet.style.transformOrigin = 'center center';
    sheet.style.transform = 'translate3d(' + dx.toFixed(1) + 'px,' + dy.toFixed(1) + 'px,0) scale(' + sx.toFixed(3) + ',' + sy.toFixed(3) + ')';
    sheet.style.borderRadius = startRad + 'px';
    sheet.style.opacity = '0.35';
    void sheet.offsetWidth;

    sheet.classList.add('mo-morph-run');
    requestAnimationFrame(function () {
      sheet.style.transform = 'translate3d(0,0,0) scale(1,1)';
      sheet.style.borderRadius = '';
      sheet.style.opacity = '1';
    });

    var done = false;
    function cleanup() {
      if (done) { return; }
      done = true;
      sheet.removeEventListener('transitionend', onEnd);
      sheet.classList.remove('mo-morph-run');
      sheet.classList.remove('mo-morph-active');
      sheet.style.transformOrigin = '';
      sheet.style.transform = '';
      sheet.style.borderRadius = '';
      sheet.style.opacity = '';
    }
    function onEnd(ev) {
      if (ev && (ev.target !== sheet || (ev.propertyName && ev.propertyName !== 'transform'))) { return; }
      cleanup();
    }
    sheet.addEventListener('transitionend', onEnd);
    setTimeout(cleanup, 480);
  }

  /* ------------------------------------ 7. Shared Element Transition（Card -> 详情页） */
  function flashSharedVeil() {
    if (reducedMotion() || !document.body) { return; }
    var veil = document.createElement('div');
    veil.className = 'mo-shared-veil';
    veil.setAttribute('aria-hidden', 'true');
    document.body.appendChild(veil);
    void veil.offsetWidth;
    veil.classList.add('is-in');
    setTimeout(function () { veil.classList.remove('is-in'); }, 150);
    setTimeout(function () {
      if (veil && veil.parentNode) { veil.parentNode.removeChild(veil); }
    }, 440);
  }

  function runSharedElement(targetEl, origin) {
    if (!targetEl || !origin || reducedMotion()) { return; }
    if ((Date.now() - origin.at) > 850) { return; }
    var rect = targetEl.getBoundingClientRect ? targetEl.getBoundingClientRect() : null;
    if (!rect || rect.width < 40 || rect.height < 40) { return; }

    var dx = clamp(origin.cx - (rect.left + rect.width / 2), -240, 240);
    var dy = clamp(origin.cy - (rect.top + Math.min(rect.height, window.innerHeight || 720) / 2), -260, 260);
    var sx = clamp(origin.width / rect.width, 0.72, 0.96);
    var sy = clamp(origin.height / Math.min(rect.height, window.innerHeight || 720), 0.56, 0.94);

    flashSharedVeil();
    targetEl.classList.add('mo-shared-active');
    targetEl.style.transformOrigin = 'center top';
    targetEl.style.transform = 'translate3d(' + dx.toFixed(1) + 'px,' + dy.toFixed(1) + 'px,0) scale(' + sx.toFixed(3) + ',' + sy.toFixed(3) + ')';
    targetEl.style.borderRadius = clamp(Math.round(origin.radius), 16, 28) + 'px';
    targetEl.style.opacity = '0.45';
    void targetEl.offsetWidth;

    targetEl.classList.add('mo-shared-run');
    requestAnimationFrame(function () {
      targetEl.style.transform = 'translate3d(0,0,0) scale(1,1)';
      targetEl.style.borderRadius = '';
      targetEl.style.opacity = '1';
    });

    var done = false;
    function cleanup() {
      if (done) { return; }
      done = true;
      targetEl.removeEventListener('transitionend', onEnd);
      targetEl.classList.remove('mo-shared-run');
      targetEl.classList.remove('mo-shared-active');
      targetEl.style.transformOrigin = '';
      targetEl.style.transform = '';
      targetEl.style.borderRadius = '';
      targetEl.style.opacity = '';
    }
    function onEnd(ev) {
      if (ev && (ev.target !== targetEl || (ev.propertyName && ev.propertyName !== 'transform'))) { return; }
      cleanup();
    }
    targetEl.addEventListener('transitionend', onEnd);
    setTimeout(cleanup, 500);
  }

  function initMorphAndSharedTransitions() {
    if (typeof MutationObserver === 'undefined') { return; }

    // 监听所有弹窗与内联详情子页的 open 变化
    var backs = document.querySelectorAll('.backdrop');
    Array.prototype.forEach.call(backs, function (bd) {
      if (bd.id === 'cxFaceBackdrop' || bd.id === 'scanBackdrop' || bd.id === 'cloudUrgentBackdrop') { return; } // 全屏刷脸、光学扫码与紧急中心弹窗各有独立入场动效
      var wasOpen = bd.classList.contains('open');
      new MutationObserver(function () {
        var nowOpen = bd.classList.contains('open');
        if (nowOpen && !wasOpen) {
          // 安卓端公告底抽屉使用专属底部弹性上滑动画，避免从右上角小铃铛对角拉伸
          if (bd.id === 'cloudBackdrop' && document.body && document.body.classList.contains('is-android')) {
            wasOpen = nowOpen;
            return;
          }
          var sheet = bd.querySelector('.sheet, .pres-sheet');
          if (sheet) {
            if (bd.classList.contains('inline-subpage')) {
              if (lastCardOrigin) {
                runSharedElement(sheet, lastCardOrigin);
              }
            } else {
              runFluidMorph(sheet, lastPillOrigin);
            }
          }
        }
        wasOpen = nowOpen;
      }).observe(bd, { attributes: true, attributeFilter: ['class'] });
    });

    // 监听教务全页 (#viewJw) 与课程详情 (#jwCourseDetail) 的展开（Card -> 详情页共享转场）
    ['viewJw', 'jwCourseDetail'].forEach(function (id) {
      var el = byId(id);
      if (!el) { return; }
      var wasHidden = !!el.hidden;
      new MutationObserver(function () {
        var nowHidden = !!el.hidden;
        if (!nowHidden && wasHidden && lastCardOrigin) {
          runSharedElement(el, lastCardOrigin);
        }
        wasHidden = nowHidden;
      }).observe(el, { attributes: true, attributeFilter: ['hidden'] });
    });
  }

  /* ----------------------------- 8. 重点大 Card 旋转渐变描边 + 呼吸弥散背光 */
  function attachConicBorder(cardEl, withGlow) {
    if (!cardEl || (cardEl.dataset && cardEl.dataset.moConicWired)) { return; }
    if (cardEl.dataset) { cardEl.dataset.moConicWired = '1'; }
    cardEl.classList.add('mo-conic-host');

    var frame = document.createElement('span');
    frame.className = 'mo-conic-frame';
    frame.setAttribute('aria-hidden', 'true');
    var spinner = document.createElement('span');
    spinner.className = 'mo-conic-spinner';
    frame.appendChild(spinner);
    cardEl.appendChild(frame);

    if (withGlow && cardEl.parentNode) {
      var wrap = document.createElement('div');
      wrap.className = 'mo-glow-wrap';
      var glow = document.createElement('span');
      glow.className = 'mo-ambient-glow';
      glow.setAttribute('aria-hidden', 'true');
      cardEl.parentNode.insertBefore(wrap, cardEl);
      wrap.appendChild(glow);
      wrap.appendChild(cardEl);

      var syncGlowTone = function () {
        var tone = cardEl.getAttribute ? (cardEl.getAttribute('data-tone') || '') : '';
        wrap.hidden = !!cardEl.hidden;
        wrap.classList.toggle('is-glow-exam', cardEl.classList.contains('is-exam') || tone === 'exam');
        wrap.classList.toggle('is-glow-calm', cardEl.classList.contains('is-calm') || tone === 'calm');
      };
      syncGlowTone();
      if (typeof MutationObserver !== 'undefined') {
        new MutationObserver(syncGlowTone).observe(cardEl, {
          attributes: true, attributeFilter: ['class', 'hidden', 'data-tone']
        });
      }
    }
  }

  function initConicCards() {
    var hero = byId('androidHeroCard');
    if (hero) { attachConicBorder(hero, true); }

    // 桌面端 & 安卓端直播卡片：只在直播中启用流光描边，静态待机保持克制
    var liveCard = byId('liveCard');
    var liveStage = byId('liveStage');
    if (liveCard && liveStage && typeof MutationObserver !== 'undefined') {
      var syncLiveConic = function () {
        if (liveStage.classList.contains('is-live')) {
          attachConicBorder(liveCard, false);
          liveCard.classList.add('mo-conic-host');
        } else {
          liveCard.classList.remove('mo-conic-host');
        }
      };
      syncLiveConic();
      new MutationObserver(syncLiveConic).observe(liveStage, {
        attributes: true, attributeFilter: ['class']
      });
    }
  }

  /* ------------------------------------------------ 9. 列表交错弹性入场 */
  function cascadeElements(nodeList, forceReplay) {
    if (reducedMotion() || !nodeList || !nodeList.length) { return; }
    Array.prototype.forEach.call(nodeList, function (card, idx) {
      if (!forceReplay && card.dataset && card.dataset.moSeen) { return; }
      if (card.dataset) { card.dataset.moSeen = '1'; }
      var delay = Math.min(idx, 9) * 38;
      card.style.setProperty('--mo-d', delay + 'ms');
      card.classList.remove('mo-stagger');
      if (forceReplay) { void card.offsetWidth; }
      card.classList.add('mo-stagger');
      setTimeout(function () {
        card.classList.remove('mo-stagger');
      }, 440 + delay);
    });
  }

  function initStagger() {
    if (typeof MutationObserver === 'undefined') { return; }
    var BOX_SEL = [
      { id: 'yktQStage', card: '.q-card' },
      { id: 'jwExamList', card: '.jw-exam-card' },
      { id: 'jwNewsList', card: '.jw-news-item' },
      { id: 'autoSignEvents', card: '.autosign-row, .autosign-ev' },
      { id: 'yktLessons', card: '.ykt-row' },
      { id: 'cxSigns', card: '.ykt-row' },
      { id: 'rows', card: '.row' },
      { id: 'ruleCourseList', card: '.rule-pick-row' },
      { id: 'yktAccList', card: '.acc-row' }
    ];

    BOX_SEL.forEach(function (item) {
      var box = byId(item.id);
      if (!box) { return; }
      var ob = new MutationObserver(function (muts) {
        if (reducedMotion()) { return; }
        var hasAdd = muts.some(function (m) { return m.addedNodes && m.addedNodes.length > 0; });
        if (!hasAdd) { return; }
        cascadeElements(box.querySelectorAll(item.card), false);
      });
      ob.observe(box, { childList: true });
    });
  }

  /* ------------------------------------------------ 10. 滚动顶栏阴影 */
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
    initSpringPress();
    initRipple();
    initOriginTracker();
    initMorphAndSharedTransitions();
    initConicCards();
    initStagger();
    initScrollElevation();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }

  window.HFUTMotion = {
    syncTracks: syncAllTracks,
    cascade: function (container, sel) {
      if (!container) { return; }
      cascadeElements(container.querySelectorAll(sel || '> *'), true);
    }
  };
})();
