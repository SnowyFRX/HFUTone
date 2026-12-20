/* cloud.js —— 联网公告的前端展示。
 *
 * 职责：
 *   1. 冷启动及定时轮询拉取 /api/cloud/notices（返回未读与全部有效公告）
 *   2. 桌面端：未读公告以顶部横幅提示；安卓端：右上角公告小按钮 + 未读红点，随时可点开回看
 *   3. 紧急公告（level 为 urgent / critical，或带 popup/force_popup 标记）未读时全界面中心弹窗，
 *      样式对齐更新弹窗；自动避让刷脸/验证码/App 登录等阻塞流程
 *
 * 不碰签到 / 教务 / 直播任何主流程；拉不到就静默降级。
 * Chromium 83 兼容：不用 ?. / ?? / 原生 gap。
 */
(function () {
  'use strict';

  var POLL_MS = 180000;          // 3 分钟，与服务端 poll_interval_sec 默认值一致
  var BLOCKING_FLOWS = '#cxFaceBackdrop.open, #cxCapBackdrop.open, #yktAppBackdrop.open, #hfutOnboarding.is-visible, body.onboarding-open';
  var timer = 0;
  var urgentRetryTimer = 0;
  var allNotices = [];           // 全部有效公告（含已读，带 read 标记）
  var unreadNotices = [];        // 当前未读公告
  var urgentQueue = [];          // 待弹窗展示的未读紧急公告队列
  var activeUrgent = null;       // 正在中心弹窗展示的紧急公告
  var autoPromptedIds = {};      // 本会话已自动弹过的紧急公告 id，防离线重试刷屏
  var busy = false;
  var pendingReload = false;
  var loadedOnce = false;
  var lastError = '';
  var lastCheckAt = 0;
  var bootRetried = false;
  var checkingUpdate = false;

  function $(id) { return document.getElementById(id); }

  function showToast(msg, kind) {
    var wrap = $('toasts');
    if (!wrap || !msg) { return; }
    var el = document.createElement('div');
    el.className = 'toast' + (kind === 'ok' ? ' ok' : (kind === 'warn' ? ' warn' : ''));
    el.textContent = String(msg);
    wrap.appendChild(el);
    setTimeout(function () {
      if (el) { el.classList.add('out'); }
    }, 3000);
    setTimeout(function () {
      if (el && el.parentNode) { el.parentNode.removeChild(el); }
    }, 3220);
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function levelOf(n) {
    return String((n && n.level) || 'info').toLowerCase();
  }

  function levelClass(level) {
    var l = String(level || 'info').toLowerCase();
    if (l === 'critical') { return 'is-critical'; }
    if (l === 'urgent') { return 'is-urgent'; }
    if (l === 'warning') { return 'is-warn'; }
    return 'is-info';
  }

  function levelLabel(level) {
    var l = String(level || 'info').toLowerCase();
    if (l === 'critical') { return '紧急'; }
    if (l === 'urgent') { return '紧急'; }
    if (l === 'warning') { return '重要'; }
    return '通知';
  }

  function isUrgent(n) {
    if (!n || typeof n !== 'object') { return false; }
    var l = levelOf(n);
    return l === 'urgent' || l === 'critical' || !!n.popup || !!n.force_popup || !!n.modal;
  }

  function hasBlockingFlow() {
    try { return !!document.querySelector(BLOCKING_FLOWS); } catch (e) { return false; }
  }

  function syncUnread() {
    unreadNotices = allNotices.filter(function (n) { return n && !n.read; });
  }

  function renderEntry() {
    var dot = $('androidNoticeDot');
    var btn = $('androidNoticeBtn');
    var hasUnread = unreadNotices.length > 0;
    var hasUrgentUnread = unreadNotices.some(isUrgent);

    if (dot) {
      dot.hidden = !hasUnread;
      dot.classList.toggle('is-urgent', hasUrgentUnread);
    }
    if (btn) {
      var label = hasUnread ? ('系统公告（' + unreadNotices.length + ' 条未读）') : '系统公告';
      btn.setAttribute('aria-label', label);
      btn.title = label;
    }

    var bar = $('cloudBar');
    if (!bar) { return; }
    if (!hasUnread) {
      bar.hidden = true;
      bar.innerHTML = '';
      return;
    }
    var n = unreadNotices[0];
    var more = unreadNotices.length > 1
      ? ' <span class="cloud-more">+' + (unreadNotices.length - 1) + '</span>'
      : '';
    bar.className = 'cloud-bar ' + levelClass(n.level);
    bar.hidden = false;
    bar.innerHTML =
      '<span class="cloud-bar-title">' + esc(n.title || '公告') + more + '</span>' +
      '<span class="cloud-bar-go">查看 &rsaquo;</span>';
  }

  function renderSheet(list, unreadSnapshot) {
    var body = $('cloudList');
    if (!body) { return; }
    if (!list.length) {
      var msg = (busy && !loadedOnce)
        ? '正在拉取最新公告…'
        : (lastError ? ('拉取公告失败：' + esc(lastError)) : '暂无系统公告。');
      body.innerHTML = '<p class="ykt-empty">' + msg + '</p>';
      return;
    }
    var errBanner = lastError
      ? '<p class="ykt-empty" style="padding:6px 0 10px;color:#b54d30">刷新未连上公告服务（' + esc(lastError) + '），以下为本地缓存</p>'
      : '';
    body.innerHTML = errBanner + list.map(function (n) {
      var id = String(n.id || '');
      var isNew = unreadSnapshot ? !!unreadSnapshot[id] : !n.read;
      var act = n.action && typeof n.action === 'object' ? n.action : null;
      var btn = '';
      if (act && act.label) {
        btn = '<button type="button" class="cloud-act" data-act="' +
              esc(act.type || '') + '" data-url="' + esc(act.url || '') + '">' +
              esc(act.label) + '</button>';
      }
      var cls = 'cloud-item ' + levelClass(n.level) + (isNew ? ' is-unread' : ' is-read');
      return '<article class="' + cls + '">' +
               '<div class="cloud-item-head">' +
                 '<span class="cloud-item-title-wrap">' +
                   '<span class="cloud-lvl-tag">' + esc(levelLabel(n.level)) + '</span>' +
                   (isNew ? '<span class="cloud-new-pill">新</span>' : '') +
                   '<b>' + esc(n.title || '公告') + '</b>' +
                 '</span>' +
                 (id ? '<span class="cloud-item-id">' + esc(id) + '</span>' : '') +
               '</div>' +
               '<p class="cloud-item-body">' + esc(n.content || '') + '</p>' +
               (btn ? '<div class="cloud-item-foot">' + btn + '</div>' : '') +
             '</article>';
    }).join('');
  }

  function markIdsRead(ids) {
    var clean = [];
    var seen = {};
    for (var i = 0; i < ids.length; i++) {
      var id = String(ids[i] || '').trim();
      if (id && !seen[id]) {
        seen[id] = true;
        clean.push(id);
      }
    }
    if (!clean.length) { return; }
    for (var j = 0; j < allNotices.length; j++) {
      var nid = String((allNotices[j] && allNotices[j].id) || '');
      if (seen[nid]) { allNotices[j].read = true; }
    }
    urgentQueue = urgentQueue.filter(function (item) {
      return !seen[String((item && item.id) || '')];
    });
    syncUnread();
    renderEntry();
    fetch('/api/cloud/read', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(clean.length === 1 ? { id: clean[0] } : { ids: clean })
    }).catch(function () { /* 静默 */ });
  }

  function openSheet() {
    var bd = $('cloudBackdrop');
    if (!bd) { return; }
    var unreadSnap = {};
    var unreadIds = [];
    for (var i = 0; i < unreadNotices.length; i++) {
      var id = String((unreadNotices[i] && unreadNotices[i].id) || '');
      if (id) {
        unreadSnap[id] = true;
        unreadIds.push(id);
      }
    }
    renderSheet(allNotices, unreadSnap);
    bd.classList.add('open');
    if (unreadIds.length) {
      markIdsRead(unreadIds);
    }
    if (!loadedOnce && !busy) {
      load(true);
    }
  }

  function closeSheet(markRemaining) {
    var bd = $('cloudBackdrop');
    if (bd) { bd.classList.remove('open'); }
    if (markRemaining && unreadNotices.length) {
      var ids = unreadNotices.map(function (n) { return String((n && n.id) || ''); });
      markIdsRead(ids);
    }
  }

  function runAction(actType, actUrl, fromUrgent, btnEl) {
    var t = String(actType || '');
    var u = String(actUrl || '');
    if (t === 'check_update') {
      if (checkingUpdate) { return; }
      if (!window.HFUTUpdate || typeof window.HFUTUpdate.check !== 'function') {
        showToast('更新模块未就绪，请稍后重试', 'warn');
        return;
      }
      checkingUpdate = true;
      var origLabel = btnEl ? btnEl.textContent : '';
      if (btnEl) {
        btnEl.disabled = true;
        btnEl.textContent = '正在检测更新…';
      }
      showToast('正在检测最新版本…');
      var restoreBtn = function (tempText) {
        checkingUpdate = false;
        if (!btnEl) { return; }
        btnEl.disabled = false;
        if (tempText) {
          btnEl.textContent = tempText;
          setTimeout(function () {
            if (btnEl && btnEl.textContent === tempText) {
              btnEl.textContent = origLabel;
            }
          }, 2200);
        } else {
          btnEl.textContent = origLabel;
        }
      };
      window.HFUTUpdate.check(true, false).then(function (d) {
        if (d && d.ok && d.hasNew) {
          restoreBtn('');
          if (fromUrgent) {
            var cur = activeUrgent;
            activeUrgent = null;
            if (cur && cur.id) { markIdsRead([String(cur.id)]); }
            var ubd = $('cloudUrgentBackdrop');
            if (ubd) { ubd.classList.remove('open'); }
          } else {
            closeSheet(true);
          }
          showToast('发现新版本 v' + d.latest, 'ok');
          if (window.HFUTUpdate && typeof window.HFUTUpdate.openModal === 'function') {
            window.HFUTUpdate.openModal();
          }
        } else if (d && d.ok) {
          restoreBtn('✓ 已是最新');
          showToast('当前已是最新版本（v' + (d.current || '') + '）', 'ok');
        } else {
          restoreBtn('');
          var reason = (d && (d.detail || d.error)) || '请检查网络后重试';
          showToast('检测更新失败：' + reason, 'warn');
        }
      }).catch(function () {
        restoreBtn('');
        showToast('检测更新失败：网络异常，请稍后重试', 'warn');
      });
    } else if (t === 'open_url' && /^https:\/\//i.test(u)) {
      window.open(u, '_blank', 'noopener');
    }
  }

  function renderUrgent(n) {
    var bd = $('cloudUrgentBackdrop');
    if (!bd || !n) { return; }
    var critical = levelOf(n) === 'critical';
    bd.classList.toggle('is-critical', critical);
    bd.classList.toggle('is-urgent', !critical);

    var kicker = $('cloudUrgentKicker');
    var badge = $('cloudUrgentBadge');
    var cnt = $('cloudUrgentCount');
    var title = $('cloudUrgentTitle');
    var meta = $('cloudUrgentMeta');
    var body = $('cloudUrgentBody');
    var actBtn = $('cloudUrgentActBtn');
    var okBtn = $('cloudUrgentClose');

    if (kicker) { kicker.textContent = critical ? 'CRITICAL NOTICE' : 'URGENT NOTICE'; }
    if (badge) { badge.textContent = critical ? '重要紧急' : '紧急公告'; }
    if (cnt) {
      if (urgentQueue.length > 0) {
        cnt.textContent = '还有 ' + urgentQueue.length + ' 条';
        cnt.hidden = false;
      } else {
        cnt.hidden = true;
      }
    }
    if (title) { title.textContent = n.title || '紧急公告'; }
    if (meta) {
      var nid = String(n.id || '');
      if (nid) {
        meta.textContent = nid;
        meta.hidden = false;
      } else {
        meta.hidden = true;
      }
    }
    if (body) { body.textContent = n.content || ''; }

    var act = n.action && typeof n.action === 'object' ? n.action : null;
    if (actBtn) {
      if (act && act.label) {
        actBtn.textContent = String(act.label);
        actBtn.setAttribute('data-act', String(act.type || ''));
        actBtn.setAttribute('data-url', String(act.url || ''));
        actBtn.hidden = false;
      } else {
        actBtn.hidden = true;
        actBtn.removeAttribute('data-act');
        actBtn.removeAttribute('data-url');
      }
    }
    if (okBtn) {
      okBtn.textContent = urgentQueue.length > 0 ? '下一条紧急公告' : '我知道了';
    }
  }

  function showNextUrgent() {
    if (urgentRetryTimer) {
      clearTimeout(urgentRetryTimer);
      urgentRetryTimer = 0;
    }
    var bd = $('cloudUrgentBackdrop');
    if (!bd) { return; }
    if (activeUrgent) {
      // 当前已在展示紧急公告：刷新剩余条数提示
      renderUrgent(activeUrgent);
      return;
    }
    if (!urgentQueue.length) { return; }
    if (hasBlockingFlow()) {
      // 用户正在刷脸/滑块/登录：不抢焦、不关摄像头，4 秒后再试
      urgentRetryTimer = setTimeout(showNextUrgent, 4000);
      return;
    }
    // 跳过已经标记为已读的条目
    var next = null;
    while (urgentQueue.length) {
      var cand = urgentQueue.shift();
      if (cand && !cand.read) {
        next = cand;
        break;
      }
    }
    if (!next) { return; }
    activeUrgent = next;
    autoPromptedIds[String(next.id || '')] = true;
    // 若普通公告列表恰好开着，收起避免双层叠加（不提前标已读）
    closeSheet(false);
    renderUrgent(next);
    bd.classList.add('open');
  }

  function dismissUrgent() {
    var bd = $('cloudUrgentBackdrop');
    var cur = activeUrgent;
    activeUrgent = null;
    if (cur && cur.id) {
      markIdsRead([String(cur.id)]);
    }
    if (urgentQueue.length > 0) {
      showNextUrgent();
      return;
    }
    if (bd) { bd.classList.remove('open'); }
  }

  function enqueueUrgentNotices() {
    var inQueue = {};
    for (var i = 0; i < urgentQueue.length; i++) {
      inQueue[String((urgentQueue[i] && urgentQueue[i].id) || '')] = true;
    }
    if (activeUrgent && activeUrgent.id) {
      inQueue[String(activeUrgent.id)] = true;
    }
    for (var j = 0; j < unreadNotices.length; j++) {
      var n = unreadNotices[j];
      var id = String((n && n.id) || '');
      if (!id || !isUrgent(n)) { continue; }
      if (autoPromptedIds[id] || inQueue[id]) { continue; }
      inQueue[id] = true;
      urgentQueue.push(n);
    }
    if (urgentQueue.length) {
      showNextUrgent();
    }
  }

  function apply(data) {
    loadedOnce = true;
    lastError = (data && data.error) ? String(data.error) : '';
    var rawAll = (data && Array.isArray(data.allNotices)) ? data.allNotices : null;
    if (rawAll) {
      allNotices = rawAll.map(function (n) {
        var copy = {};
        for (var k in n) {
          if (Object.prototype.hasOwnProperty.call(n, k)) { copy[k] = n[k]; }
        }
        copy.read = !!n.read;
        return copy;
      });
    } else {
      var rawUnread = (data && Array.isArray(data.notices)) ? data.notices : [];
      allNotices = rawUnread.map(function (n) {
        var copy = {};
        for (var k in n) {
          if (Object.prototype.hasOwnProperty.call(n, k)) { copy[k] = n[k]; }
        }
        copy.read = false;
        return copy;
      });
    }
    syncUnread();
    renderEntry();

    // 学校切换等场景下清除已不在当前有效公告集中的旧队列项
    var validIds = {};
    for (var vi = 0; vi < allNotices.length; vi++) {
      var vid = String((allNotices[vi] && allNotices[vi].id) || '');
      if (vid) { validIds[vid] = true; }
    }
    urgentQueue = urgentQueue.filter(function (item) {
      return item && validIds[String(item.id || '')];
    });

    var sheetBd = $('cloudBackdrop');
    if (sheetBd && sheetBd.classList.contains('open')) {
      renderSheet(allNotices, null);
    }

    enqueueUrgentNotices();

    if (data && data.pollIntervalSec) {
      var sec = Math.max(60, Math.min(Number(data.pollIntervalSec) || 180, 3600));
      POLL_MS = sec * 1000;
    }
  }

  function setRefreshBusy(on) {
    var rb = $('cloudRefreshBtn');
    if (!rb) { return; }
    rb.disabled = !!on;
    rb.textContent = on ? '刷新中…' : '刷新';
  }

  function load(force) {
    if (busy) {
      if (force) { pendingReload = true; }
      return Promise.resolve();
    }
    busy = true;
    lastCheckAt = Date.now();
    setRefreshBusy(true);
    var applied = false;
    return fetch('/api/cloud/notices', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ force: !!force })
    }).then(function (r) {
      if (!r.ok) { throw new Error('HTTP ' + r.status); }
      return r.json();
    })
      .then(function (d) {
        applied = true;
        apply(d);
      })
      .catch(function (err) {
        loadedOnce = true;
        lastError = (err && err.message) ? String(err.message) : '网络异常';
      })
      .then(function () {
        busy = false;
        setRefreshBusy(false);
        if (pendingReload) {
          pendingReload = false;
          setTimeout(function () { load(true); }, 0);
          return;
        }
        if (!applied) {
          var sheetBd = $('cloudBackdrop');
          if (sheetBd && sheetBd.classList.contains('open')) {
            renderSheet(allNotices, null);
          }
          // 冷启动或唤醒瞬间可能网络未就绪：4 秒后自动重试一次，避免用户必须手动刷新
          if (!bootRetried) {
            bootRetried = true;
            setTimeout(function () { load(true); }, 4000);
          }
        }
      });
  }

  function pingTelemetry() {
    fetch('/api/cloud/telemetry', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).catch(function () { /* 静默 */ });
  }

  function schedule() {
    if (timer) { clearTimeout(timer); }
    timer = setTimeout(function () {
      load(false).then(schedule, schedule);
    }, POLL_MS);
  }

  function wire() {
    var bar = $('cloudBar');
    if (bar) {
      bar.addEventListener('click', function () { openSheet(); });
    }
    var androidBtn = $('androidNoticeBtn');
    if (androidBtn) {
      androidBtn.addEventListener('click', function () { openSheet(); });
    }
    var refBtn = $('cloudRefreshBtn');
    if (refBtn) {
      refBtn.addEventListener('click', function () { load(true); });
    }
    var close = $('cloudClose');
    if (close) {
      close.addEventListener('click', function () { closeSheet(true); });
    }
    var bd = $('cloudBackdrop');
    if (bd) {
      bd.addEventListener('click', function (e) {
        if (e.target === bd) { closeSheet(true); }
      });
    }
    var list = $('cloudList');
    if (list) {
      list.addEventListener('click', function (e) {
        var btn = e.target.closest ? e.target.closest('.cloud-act') : null;
        if (!btn) { return; }
        runAction(btn.getAttribute('data-act'), btn.getAttribute('data-url'), false, btn);
      });
    }

    var urgentClose = $('cloudUrgentClose');
    if (urgentClose) {
      urgentClose.addEventListener('click', function () { dismissUrgent(); });
    }
    var urgentAct = $('cloudUrgentActBtn');
    if (urgentAct) {
      urgentAct.addEventListener('click', function () {
        runAction(urgentAct.getAttribute('data-act'), urgentAct.getAttribute('data-url'), true, urgentAct);
      });
    }

    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape') { return; }
      var ubd = $('cloudUrgentBackdrop');
      if (ubd && ubd.classList.contains('open')) {
        dismissUrgent();
        return;
      }
      var cbd = $('cloudBackdrop');
      if (cbd && cbd.classList.contains('open')) {
        closeSheet(true);
      }
    });
  }

  function start() {
    wire();
    // 冷启动直接 force=true 校验一次（仍走 ETag/304，无更新仅 0 字节），
    // 确保重启或刚进入应用时能立刻弹出紧急公告，不被 300s 本地缓存闷住。
    load(true).then(schedule, schedule);
    // 切回前台时若距上次校验 >= 15s，自动校验一次（ETag/304 零负担）
    var onResume = function () {
      if (document.hidden) { return; }
      if ((Date.now() - lastCheckAt) >= 15000) {
        load(true);
      }
    };
    if (document.addEventListener) { document.addEventListener('visibilitychange', onResume); }
    if (window.addEventListener) {
      window.addEventListener('pageshow', onResume);
      window.addEventListener('hfut:school-change', function () { load(true); });
    }
    // 匿名统计：冷启动后 5s 与 30s 各触发一次（服务端/本地按日+登录态自动去重）
    setTimeout(pingTelemetry, 5000);
    setTimeout(pingTelemetry, 30000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start);
  } else {
    start();
  }

  window.HFUTCloud = {
    reload: function () { return load(true); },
    open: openSheet,
    _apply: apply,
    _isUrgent: isUrgent
  };
})();
