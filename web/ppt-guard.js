/* ============================================================================
   HFUTone · 签到守护状态条
   —— 从 ppt.js 拆出来的独立模块：只负责渲染守护面板、轮询 /api/autosign/state、
      处理「待处理」快捷按钮。依赖 TimerHub 与全局 $ / api / toast。
   ========================================================================== */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };

  function api(path, body) {
    var opt = { headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) { opt.method = 'POST'; opt.body = JSON.stringify(body); }
    return fetch(path, opt).then(function (r) { return r.json(); })
      .catch(function () { return { ok: false }; });
  }

  function toast(msg, kind, id) {
    if (typeof window.HFUTToast === 'function') {
      return window.HFUTToast(msg, kind, id);
    }
    var wrap = $('toasts');
    if (!wrap) { return null; }
    var el = document.createElement('div');
    el.className = 'toast' + (kind ? ' ' + kind : '');
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(function () { el.classList.add('out'); }, 2600);
    setTimeout(function () { el.remove(); }, 2960);
    return el;
  }


  /* ------------------------------------------------ 自动签到守护状态条 */
  var asPanel = $('autoSignPanel');
  var asLastId = 0;
  var asInit = false;
  var asQuickEvent = null;
  var asWatchFast = false;

  function openNeedAction(ev) {
    if (!ev || !ev.refId) { return; }
    if (ev.platform === 'cx') {
      if (window.HFUTCx && window.HFUTCx.signById) {
        window.HFUTCx.signById(ev.refId, ev.item || null);
      }
    } else if (ev.platform === 'ykt') {
      if (window.HFUTMobileJump) {
        window.HFUTMobileJump('classroom', 'ykt');
      } else {
        var clsNav = document.querySelector('#androidBottomNav .android-nav-btn[data-android-tab="classroom"]');
        if (clsNav) { clsNav.click(); }
        var tabYkt = $('tabYkt');
        if (tabYkt) { tabYkt.click(); }
      }
      if (window.HFUTYkt && typeof window.HFUTYkt.refresh === 'function') {
        try {
          window.HFUTYkt.refresh(true);
        } catch (err) {
          if (window.console && console.warn) {
            console.warn('[guard] 刷新雨课堂状态失败:', err);
          }
        }
      }
    }
  }

  function openCxQuizNotice() {
    if (window.HFUTMobileJump) {
      window.HFUTMobileJump('classroom', 'cx');
    } else {
      var clsNav = document.querySelector('#androidBottomNav .android-nav-btn[data-android-tab="classroom"]');
      if (clsNav) { clsNav.click(); }
      var tabCx = $('tabCx');
      if (tabCx) { tabCx.click(); }
    }
    if (window.CxInteract && typeof window.CxInteract.refresh === 'function') {
      try {
        window.CxInteract.refresh();
      } catch (err) {
        if (window.console && console.warn) {
          console.warn('[guard] 刷新学习通互动失败:', err);
        }
      }
    }
    setTimeout(function () {
      var bar = $('cxInteractBar');
      if (bar && !bar.hidden && typeof bar.scrollIntoView === 'function') {
        bar.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    }, 180);
  }

  function renderAutoSign(d) {
    if (!asPanel || !d || d.ok === false) { return; }
    var dot = $('autoSignDot');
    var title = $('autoSignTitle');
    var meta = $('autoSignMeta');
    var box = $('autoSignEvents');
    var quickBtn = $('autoSignQuickBtn');
    var liveQrBox = $('autoSignLiveQr');
    var readyHint = $('setLiveQrReadyHint');
    var active = !!(d.cxAutoSign || d.cxAutoQuiz || d.yktAutoSign);
    var st = d.stats || {};
    var lq = d.liveQr || {};
    var lqList = Array.isArray(lq.list) ? lq.list : [];
    var watching = lqList.length > 0;

    if (watching !== asWatchFast) {
      asWatchFast = watching;
      TimerHub.every('ppt.autoSign', watching ? 2500 : 12000, refreshAutoSignState, { pauseOffline: false });
    }

    if (dot) {
      dot.className = 'dot' + (watching ? ' ok is-watching' : (active ? ' ok' : ''));
    }
    if (window.HFUTMobileSyncGuard) {
      window.HFUTMobileSyncGuard(d);
    }
    if (title) {
      title.textContent = '';
      title.appendChild(document.createTextNode(active ? '签到守护 · 已开启' : '签到守护 · 未开启'));
      if (watching) {
        var wp = document.createElement('span');
        wp.className = 'autosign-watch-pill';
        wp.textContent = '直播截码中';
        title.appendChild(wp);
      }
      if (st.needAction) {
        var cnt = document.createElement('span');
        cnt.className = 'autosign-need-pill';
        cnt.textContent = st.needAction + ' 待处理';
        title.appendChild(cnt);
      }
    }
    if (liveQrBox) {
      if (!watching) {
        liveQrBox.hidden = true;
        liveQrBox.textContent = '';
      } else {
        var first = lqList[0] || {};
        liveQrBox.hidden = false;
        liveQrBox.textContent = '';
        var rDot = document.createElement('span');
        rDot.className = 'autosign-radar-dot';
        rDot.setAttribute('aria-hidden', 'true');
        var rMain = document.createElement('span');
        rMain.className = 'autosign-radar-main';
        var pTag = first.label || (first.platform === 'cx' ? '学习通' : '雨课堂');
        rMain.appendChild(document.createTextNode('正在后台盯 PPT 直播 · '));
        var rCourse = document.createElement('strong');
        rCourse.textContent = first.course ? (pTag + '「' + first.course + '」') : pTag;
        rMain.appendChild(rCourse);
        var rStat = document.createElement('span');
        rStat.className = 'autosign-radar-stat';
        rStat.textContent = '已扫 ' + (first.frames || 0) + ' 帧 · ' + (first.seconds || 0) + 's · 签完即停';
        liveQrBox.appendChild(rDot);
        liveQrBox.appendChild(rMain);
        liveQrBox.appendChild(rStat);
      }
    }
    if (readyHint && d.liveQrReady) {
      var rdy = d.liveQrReady;
      var _getCaps = window.HFUTSchool && (window.HFUTSchool.capabilities || window.HFUTSchool.caps);
      var hasLive = !_getCaps || !!(_getCaps() || {}).hasLive;
      var wantAny = hasLive && !!(rdy.cxLiveQr || rdy.yktLiveQr);
      if (!wantAny) {
        readyHint.hidden = true;
      } else {
        readyHint.hidden = false;
        if (rdy.credsConfigured === false) {
          readyHint.className = 'set-liveqr-ready is-info';
          readyHint.textContent = '教室直播截码需合工大教务登录；外校常规自动签到与手动扫码均不受影响。';
        } else if (rdy.campusKnown && rdy.campusReachable === false) {
          readyHint.className = 'set-liveqr-ready is-warn';
          readyHint.textContent = '统一认证已就绪 · 当前校外网络，连回校园网/VPN 自动生效。';
        } else {
          readyHint.className = 'set-liveqr-ready is-ok';
          readyHint.textContent = '✓ 后台直播截码已就绪 · 平时零流量待机，锁屏遇码按需起流、签上即停。';
        }
      }
    }
    if (meta) {
      // 自动轮询已取消（签到走 IM 实时推送）：有 cxPollingEnabled=false 时
      // 不能再显示「兜底 N 秒」，否则守护页说在兜底、实际一个请求都不发。
      var pollingOn = d.cxPollingEnabled !== false;
      var effSec = d.effectiveCxPollSec || d.pollIntervalSec || 180;
      var cxLabel = d.cxAutoSign ? '开' : (d.cxAutoQuiz ? '仅自动交题' : '关');
      var imLabel;
      if (d.imConnected) {
        imLabel = '后端IM在线' + (pollingOn ? (' · 兜底 ' + effSec + 's') : ' · 零轮询');
      } else if (d.imState === 'paused' || d.imState === 'idle') {
        imLabel = d.imDetail || (d.imState === 'paused' ? '后台暂停' : '学习通未登录');
      } else {
        imLabel = 'IM重连中' + (pollingOn ? (' · 降级 ' + effSec + 's') : ' · 等重连');
      }
      var parts = [
        '学习通：' + cxLabel,
        '雨课堂：' + (d.yktAutoSign ? '开' : '关'),
        imLabel,
        '累计已签 ' + (st.signed || 0)
      ];
      if (d.scheduleLabel) { parts.push(d.scheduleLabel); }
      if (d.preLiveQrActive && d.preLiveQrActive.length) {
        parts.push((d.preLiveQrActive[0].label || '预盯流') + '：' + d.preLiveQrActive[0].course);
      }
      if (st.imTriggered) { parts.push('IM 秒签 ' + st.imTriggered); }
      if (d.webhookConfigured) { parts.push('推送已配'); }
      meta.textContent = parts.join(' · ');
    }

    var events = d.events || [];
    // 后端刚秒签成功的活动：把学习通列表里对应那行标成已签（零额外请求）
    if (window.HFUTCx && window.HFUTCx.applySignedEvents) {
      try { window.HFUTCx.applySignedEvents(events); } catch (e) { /* 忽略 */ }
    }
    // 同步雨课堂官方 App 扫码探测状态到课程行（复用本轮 /api/autosign/state，零额外请求）
    if (window.HFUTYkt && window.HFUTYkt.applyProbeState) {
      try { window.HFUTYkt.applyProbeState(d.yktProbe || {}); } catch (e) { /* 忽略 */ }
    }
    asQuickEvent = null;
    for (var k = 0; k < events.length; k++) {
      if (events[k].status === 'need_action' && events[k].refId) {
        asQuickEvent = events[k];
        break;
      }
    }
    if (quickBtn) {
      if (asQuickEvent) {
        quickBtn.hidden = false;
        quickBtn.textContent = (asQuickEvent.detail && asQuickEvent.detail.indexOf('验证码') >= 0)
          ? '去验证' : '手动签到';
      } else {
        quickBtn.hidden = true;
      }
    }

    if (events.length && events[0].id > asLastId) {
      if (asInit) {
        var latest = events[0];
        if (latest.status === 'signed') {
          toast('[' + latest.trigger + '] 已签到：' + latest.name, 'ok');
          if (window.HFUTFun && window.HFUTFun.playSignSound) { window.HFUTFun.playSignSound(); }
        } else if (latest.status === 'answered') {
          var isCxAi = (latest.platform === 'cx' && String(latest.trigger || '').indexOf('AI') >= 0);
          var ansTag = (latest.platform === 'cx' && !isCxAi) ? '[自动交题] ' : '[AI作答] ';
          toast(ansTag + latest.name + (latest.detail ? (' · ' + latest.detail) : ''), 'ok');
        } else if (latest.status === 'need_action') {
          toast('需人工处理：' + latest.name + '（' + latest.detail + '）');
        } else if (latest.status === 'notice') {
          var nHead = '课堂提醒';
          var nTr = String(latest.trigger || '');
          var nDt = String(latest.detail || '');
          var nNm = String(latest.name || '');
          if (nTr.indexOf('课表') >= 0) { nHead = '上课提醒'; }
          else if (nTr.indexOf('考试') >= 0) { nHead = '考前提醒'; }
          else if (nTr.indexOf('测试') >= 0) { nHead = '通知测试'; }
          else if (nTr.indexOf('按课程') >= 0 || nDt.indexOf('手动签到') >= 0 || nDt.indexOf('仅提醒') >= 0) { nHead = '手动签到提醒'; }
          else if (nTr.indexOf('AI') >= 0 || nTr.indexOf('随堂') >= 0 || nNm.indexOf('新题') >= 0 || nDt.indexOf('新题') >= 0 || nDt.indexOf('主观题') >= 0 || nDt.indexOf('简答') >= 0 || nDt.indexOf('作答') >= 0) { nHead = '随堂题提醒'; }
          toast('[' + nHead + '] ' + nNm + (nDt ? (' · ' + nDt) : ''));
        }
      }
      asLastId = events[0].id;
    }
    asInit = true;

    if (!box) { return; }
    box.textContent = '';
    if (!events.length) {
      var empty = document.createElement('p');
      empty.className = 'autosign-empty';
      empty.textContent = active ? '暂无记录，等待 IM 通知或巡检。' : '暂无记录。';
      box.appendChild(empty);
      return;
    }
    var statusMap = {
      signed: ['已签', 'is-signed'],
      already: ['已签', 'is-signed'],
      answered: ['AI答', 'is-signed'],
      need_action: ['需人工', 'is-need'],
      notice: ['提醒', 'is-notice'],
      failed: ['失败', 'is-fail'],
      info: ['记录', '']
    };
    var platMap = { cx: '学习通', ykt: '雨课堂', system: '系统' };

    // 签到记录与系统提醒分组：上课/考前/随堂题/测试不再混进签到记录里
    var catLabel = { class: '上课', exam: '考前', question: '随堂题', test: '测试', system: '系统' };
    var signinEvents = events.filter(function (ev) {
      if (ev.category) { return ev.category === 'signin'; }
      return ['signed', 'already', 'need_action', 'failed', 'answered', 'info'].indexOf(ev.status) >= 0;
    });
    var noticeEvents = events.filter(function (ev) {
      return signinEvents.indexOf(ev) < 0;
    });

    function appendEvent(ev) {
      var row = document.createElement('div');
      row.className = 'autosign-row';
      var info = statusMap[ev.status] || ['记录', ''];
      if (ev.status === 'answered' && ev.platform === 'cx') {
        var cxUsedAi = String(ev.trigger || '').indexOf('AI') >= 0;
        info = [cxUsedAi ? 'AI答' : '已交题', 'is-signed'];
      } else if (ev.status === 'notice') {
        info = [catLabel[ev.category] || '提醒', 'is-notice'];
      } else if (ev.status === 'info') {
        info = ['签到记录', ''];
      }

      var badge = document.createElement('span');
      badge.className = 'autosign-badge ' + info[1];
      badge.textContent = info[0];

      var body = document.createElement('div');
      body.className = 'autosign-row-body';

      var eye = document.createElement('div');
      eye.className = 'autosign-row-eyebrow';
      eye.textContent = (ev.time || '') + ' · ' + (platMap[ev.platform] || ev.platform)
        + ' · ' + (ev.trigger || '轮询');

      var head = document.createElement('div');
      head.className = 'autosign-row-head';
      head.textContent = ev.name || (platMap[ev.platform] || '签到事件');

      var det = document.createElement('div');
      det.className = 'autosign-row-detail';
      det.textContent = ev.detail || '';

      body.appendChild(eye);
      body.appendChild(head);
      if (ev.detail) { body.appendChild(det); }
      row.appendChild(badge);
      row.appendChild(body);
      if (ev.status === 'need_action' && ev.refId) {
        var actBtn = document.createElement('button');
        actBtn.type = 'button';
        actBtn.className = 'autosign-act-btn';
        actBtn.textContent = (ev.detail && ev.detail.indexOf('验证码') >= 0) ? '去验证' : '手动签到';
        actBtn.addEventListener('click', function () { openNeedAction(ev); });
        row.appendChild(actBtn);
      } else if (ev.status === 'notice' && ev.platform === 'cx' && ev.refId &&
          (ev.trigger === '随堂练习提醒' || ev.category === 'question')) {
        var quizBtn = document.createElement('button');
        quizBtn.type = 'button';
        quizBtn.className = 'autosign-act-btn';
        quizBtn.textContent = '去答题';
        quizBtn.addEventListener('click', function () { openCxQuizNotice(); });
        row.appendChild(quizBtn);
      }
      box.appendChild(row);
    }

    function appendGroup(title, list, limit) {
      if (!list.length) { return; }
      var gh = document.createElement('div');
      gh.className = 'autosign-group-head';
      gh.textContent = title + ' · ' + list.length;
      box.appendChild(gh);
      list.slice(0, limit).forEach(appendEvent);
    }

    appendGroup('签到记录', signinEvents, 8);
    appendGroup('其他提醒', noticeEvents, 6);
  }

  function refreshAutoSignState() {
    if (!asPanel) { return Promise.resolve(); }
    return api('/api/autosign/state').then(function (d) {
      renderAutoSign(d);
    });
  }

  if (asPanel) {
    var toggleBtn = $('autoSignToggleBtn');
    var drawer = $('autoSignDrawer');
    if (toggleBtn && drawer) {
      toggleBtn.addEventListener('click', function () {
        var open = drawer.hidden;
        drawer.hidden = !open;
        toggleBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
        toggleBtn.textContent = open ? '收起 ▴' : '记录 ▾';
      });
    }
    var quickBtn0 = $('autoSignQuickBtn');
    if (quickBtn0) {
      quickBtn0.addEventListener('click', function () {
        if (asQuickEvent) { openNeedAction(asQuickEvent); }
      });
    }
    var clearBtn = $('autoSignClearBtn');
    if (clearBtn) {
      clearBtn.addEventListener('click', function () {
        api('/api/autosign/clear', {}).then(function (d) {
          if (d && d.state) { renderAutoSign(d.state); }
          else { refreshAutoSignState(); }
        });
      });
    }
    refreshAutoSignState();
    TimerHub.every('ppt.autoSign', 12000, refreshAutoSignState, { pauseOffline: false });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { refreshAutoSignState(); }
    });
  }

  // 供 ppt.js（设置页里的「测试推送」等）与外部调用
  window.renderAutoSign = renderAutoSign;
  window.refreshAutoSignState = refreshAutoSignState;
})();
