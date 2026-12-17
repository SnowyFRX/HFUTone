/* web/cxinteract.js — 严格 ES5（兼容 QtWebEngine 5.15 / Chromium 83 与旧版 Android WebView） */
(function (win, doc) {
  'use strict';

  var state = {
    items: [],
    currentItem: null,
    currentDetail: null,
    submitting: false,
    // P2-3（2026-12-17 审查）：弹层请求令牌。快速切换活动时，
    // 旧请求晚到会覆盖当前弹层的题目/点名结果，甚至把 A 的 qid 提交给 B。
    reqSeq: 0,
    countdownTimer: null,
    pickTimer: null,
    pickInFlight: false,
    pickStartTs: 0,
    tipTimer: null
  };

  function $(id) {
    return doc.getElementById(id);
  }

  function isModalOpen() {
    var m = $('cxInteractModal');
    return !!(m && m.classList.contains('open'));
  }

  function openModalShell(kickerText, titleText) {
    var modal = $('cxInteractModal');
    var kickerEl = $('cxInteractKicker');
    var titleEl = $('cxInteractTitle');
    if (kickerEl) kickerEl.textContent = kickerText || 'INTERACTION';
    if (titleEl) titleEl.textContent = titleText || '课堂互动';
    if (modal) modal.classList.add('open');
  }

  function typeKicker(t) {
    if (t === 42) return 'INTERACTION · QUIZ';
    if (t === 43) return 'INTERACTION · VOTE';
    if (t === 14) return 'INTERACTION · POLL';
    if (t === 11) return 'INTERACTION · PICK';
    return 'INTERACTION';
  }

  function toast(msg, isErr) {
    var text = String(msg || '');
    if (!text) return;
    if (isModalOpen()) {
      showInlineTip($('cxInteractTip'), text, isErr);
      return;
    }
    if (typeof win.cxToast === 'function') {
      win.cxToast(text, !!isErr);
      return;
    }
    showInlineTip($('cxInteractBarTip'), text, isErr);
  }

  function showInlineTip(el, text, isErr) {
    if (!el) return;
    el.textContent = text;
    el.className = 'cx-inter-tip' + (isErr ? ' is-err' : ' is-ok');
    el.hidden = false;
    if (state.tipTimer) clearTimeout(state.tipTimer);
    state.tipTimer = setTimeout(function () {
      el.hidden = true;
    }, 3500);
  }

  function clearTips() {
    var t1 = $('cxInteractTip');
    var t2 = $('cxInteractBarTip');
    if (t1) t1.hidden = true;
    if (t2) t2.hidden = true;
  }

  function fetchJson(url, opts, cb) {
    var reqOpts = opts || {};
    fetch(url, reqOpts)
      .then(function (r) { return r.json(); })
      .then(function (data) { cb(null, data); })
      .catch(function (err) { cb(err || new Error('网络错误'), null); });
  }

  function stopTimers() {
    if (state.countdownTimer) {
      clearInterval(state.countdownTimer);
      state.countdownTimer = null;
    }
    if (state.pickTimer) {
      clearInterval(state.pickTimer);
      state.pickTimer = null;
    }
    state.pickInFlight = false;
  }

  function startCountdown(endTimeMs) {
    var el = $('cxInteractCountdown');
    if (!el) return;
    if (!endTimeMs || endTimeMs <= 0) {
      el.hidden = true;
      return;
    }
    function tick() {
      var left = Math.floor((endTimeMs - Date.now()) / 1000);
      if (left <= 0) {
        el.textContent = '已截止';
        el.className = 'cx-inter-countdown is-urgent';
        clearInterval(state.countdownTimer);
        state.countdownTimer = null;
        return;
      }
      var m = Math.floor(left / 60);
      var s = left % 60;
      el.textContent = '剩余 ' + (m < 10 ? '0' : '') + m + ':' + (s < 10 ? '0' : '') + s;
      el.className = 'cx-inter-countdown' + (left <= 60 ? ' is-urgent' : '');
    }
    el.hidden = false;
    tick();
    state.countdownTimer = setInterval(tick, 1000);
  }

  function getOptionDisplayLabel(opt, qtype) {
    var raw = String((opt && opt.name) || '');
    if (qtype === 16) {
      return raw === '1' ? '对' : '错';
    }
    return raw;
  }

  function refreshList() {
    fetchJson('/api/cx/interactions', { method: 'GET' }, function (err, data) {
      if (err || !data) {
        return;
      }
      if (data.ok === false && data.error) {
        toast(data.error, true);
        return;
      }
      state.items = Array.isArray(data.items) ? data.items : (Array.isArray(data) ? data : []);
      renderBar();
    });
  }

  function renderCard(bar, item, showCourse) {
    var card = doc.createElement('div');
    card.className = 'cx-inter-card' + (item.answered ? ' is-done' : '');

    var badge = doc.createElement('span');
    badge.className = 'cx-inter-badge type-' + item.type;
    badge.textContent = item.typeName || '互动';

    var info = doc.createElement('div');
    info.className = 'cx-inter-info';
    var title = doc.createElement('div');
    title.className = 'cx-inter-name';
    title.textContent = item.name || item.typeName || '课堂互动';
    var sub = doc.createElement('div');
    sub.className = 'cx-inter-course';
    // 分组后组标题已经是课程名，组内不再重复
    sub.textContent = showCourse ? (item.courseName || '') : '';
    info.appendChild(title);
    if (sub.textContent) { info.appendChild(sub); }

    var btn = doc.createElement('button');
    btn.type = 'button';
    btn.className = 'cx-inter-open';
    if (item.type === 11) {
      btn.textContent = '查看点名';
    } else {
      btn.textContent = item.answered ? '已提交' : '去作答';
    }
    btn.onclick = function () {
      openItem(item);
    };

    card.appendChild(badge);
    card.appendChild(info);
    card.appendChild(btn);
    bar.appendChild(card);
  }

  // 只展示「前台状态」（进行中，status==1）且日期为前天/昨天/今天的活动
  function activityTimeMs(it) {
    var t = Number(it.startTime || it.msgTime || it.endTime || it.displayTime || 0);
    if (!t) t = Number(it.displayTime || 0);
    return isFinite(t) ? t : 0;
  }

  function isDisplayableActivity(it) {
    if (!it) return false;
    if (Number(it.status) !== 1) return false;
    var ts = activityTimeMs(it);
    if (!ts) return false;
    var d = new Date(ts);
    if (isNaN(d.getTime())) return false;
    var now = new Date();
    var todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    var dayMs = 24 * 3600 * 1000;
    // [前天 00:00, 明天 00:00) → 前天、昨天、今天
    return d.getTime() >= todayStart - 2 * dayMs && d.getTime() < todayStart + dayMs;
  }

  function renderBar() {
    var bar = $('cxInteractBar');
    if (!bar) return;
    bar.innerHTML = '';

    var visible = [];
    for (var vi = 0; vi < (state.items || []).length; vi++) {
      if (isDisplayableActivity(state.items[vi])) visible.push(state.items[vi]);
    }
    if (visible.length === 0) {
      bar.hidden = true;
      return;
    }
    bar.hidden = false;

    // 2026-12-17：按课程收束。同一门课的「选人 + 随堂练习」归到一组，
    // 组标题用课程名；只要不止一条互动就显示组标题（同一门课多条也收束），
    // 只有一条时不显示标题，省一屏空间。
    var order = [];
    var groups = {};
    for (var i = 0; i < visible.length; i++) {
      var it = visible[i];
      var key = it.groupKey || it.courseId || it.courseName || 'other';
      if (!groups[key]) {
        groups[key] = { name: it.groupName || it.courseName || '未命名课程', items: [] };
        order.push(key);
      }
      groups[key].items.push(it);
    }

    var multi = visible.length > 1;
    for (var g = 0; g < order.length; g++) {
      var grp = groups[order[g]];
      if (multi) {
        var head = doc.createElement('div');
        head.className = 'cx-inter-group';
        head.textContent = grp.name;
        bar.appendChild(head);
      }
      for (var k = 0; k < grp.items.length; k++) {
        renderCard(bar, grp.items[k], !multi);
      }
    }
  }

  function openItem(item) {
    stopTimers();
    clearTips();
    state.currentItem = item;
    state.currentDetail = null;

    if (item.type === 11) {
      openPickModal(item);
      return;
    }

    var bodyEl = $('cxInteractBody');
    var autoBtn = $('cxInteractAutoFill');
    var submitBtn = $('cxInteractSubmit');

    if (bodyEl) bodyEl.innerHTML = '<p class="ykt-empty">正在加载题目…</p>';
    if (autoBtn) autoBtn.hidden = true;
    if (submitBtn) {
      submitBtn.hidden = false;
      submitBtn.disabled = true;
      submitBtn.textContent = '提交';
    }
    openModalShell(typeKicker(item.type), item.name || item.typeName || '课堂互动');
    // P2-3：本次请求的令牌，回调里比对；不一致说明用户已经切走了
    state.reqSeq += 1;
    var _seq = state.reqSeq;

    var url = '/api/cx/interaction/detail?type=' + encodeURIComponent(item.type) +
      '&activeId=' + encodeURIComponent(item.activeId);
    fetchJson(url, { method: 'GET' }, function (err, data) {
      // P2-3：过期响应直接丢弃，别覆盖当前弹层
      if (_seq !== state.reqSeq) { return; }
      if (err || !data) {
        if (bodyEl) bodyEl.textContent = '加载失败，请重试';
        toast('加载失败，请重试', true);
        return;
      }
      if (!data.ok) {
        if (bodyEl) bodyEl.textContent = data.error || '加载失败';
        toast(data.error || '加载失败', true);
        return;
      }
      state.currentDetail = data;
      startCountdown(data.active && data.active.endTime ? data.active.endTime : item.endTime);
      renderQuestions(data);
      if (autoBtn) {
        autoBtn.hidden = !(item.type === 42 && data.hasCorrectAnswers);
      }
      if (submitBtn) {
        submitBtn.disabled = !!(data.active && data.active.answered);
        submitBtn.textContent = (data.active && data.active.answered) ? '已参与' : '提交';
      }
    });
  }

  function renderQuestions(detail) {
    var bodyEl = $('cxInteractBody');
    if (!bodyEl) return;
    bodyEl.innerHTML = '';

    var qs = detail.questions || [];
    if (qs.length === 0) {
      bodyEl.textContent = '暂无题目内容';
      return;
    }

    for (var i = 0; i < qs.length; i++) {
      var q = qs[i];
      var block = doc.createElement('div');
      block.className = 'cx-q-item';
      block.setAttribute('data-qid', String(q.id));
      block.setAttribute('data-qtype', String(q.type));

      var hd = doc.createElement('div');
      hd.className = 'cx-q-title';
      var idxSpan = doc.createElement('span');
      idxSpan.className = 'cx-q-idx';
      idxSpan.textContent = (i + 1) + '. ' + (q.required ? '[必答] ' : '');
      var stem = doc.createElement('span');
      stem.className = 'cx-q-stem';
      stem.innerHTML = q.contentHtml || '';
      hd.appendChild(idxSpan);
      hd.appendChild(stem);
      block.appendChild(hd);

      if (!q.supported) {
        var unsup = doc.createElement('div');
        unsup.className = 'cx-q-unsup';
        unsup.textContent = '暂不支持该题型，请前往学习通 App 作答';
        block.appendChild(unsup);
        bodyEl.appendChild(block);
        continue;
      }

      if (q.type === 4) {
        var ta = doc.createElement('textarea');
        ta.className = 'cx-q-textarea';
        ta.rows = 3;
        ta.placeholder = '请输入回答内容...';
        ta.setAttribute('data-qid', String(q.id));
        ta.disabled = !!(detail.active && detail.active.answered);
        block.appendChild(ta);
      } else {
        var isMulti = (q.type === 1);
        var opts = q.options || [];
        var list = doc.createElement('div');
        list.className = 'cx-q-opts';
        for (var j = 0; j < opts.length; j++) {
          var opt = opts[j];
          var label = doc.createElement('label');
          label.className = 'cx-q-opt';
          var inp = doc.createElement('input');
          inp.type = isMulti ? 'checkbox' : 'radio';
          inp.name = 'cx_q_' + q.id;
          inp.value = String(opt.name || '');
          inp.setAttribute('data-qid', String(q.id));
          inp.disabled = !!(detail.active && detail.active.answered);
          inp.onchange = (function (wrapEl) {
            return function () {
              var all = wrapEl.querySelectorAll('.cx-q-opt');
              for (var idx = 0; idx < all.length; idx++) {
                var box = all[idx].querySelector('input');
                all[idx].className = 'cx-q-opt' + (box && box.checked ? ' is-selected' : '');
              }
            };
          })(list);

          var keySpan = doc.createElement('span');
          keySpan.className = 'cx-q-opt-key';
          var disp = getOptionDisplayLabel(opt, q.type);
          keySpan.textContent = disp ? (disp + '. ') : '';

          var txtSpan = doc.createElement('span');
          txtSpan.className = 'cx-q-opt-txt';
          txtSpan.innerHTML = opt.contentHtml || '';

          label.appendChild(inp);
          label.appendChild(keySpan);
          label.appendChild(txtSpan);
          list.appendChild(label);
        }
        block.appendChild(list);
      }
      bodyEl.appendChild(block);
    }
  }

  function autoFillCorrect() {
    if (!state.currentDetail || !state.currentDetail.questions) return;
    var qs = state.currentDetail.questions;
    var filled = 0;
    for (var i = 0; i < qs.length; i++) {
      var q = qs[i];
      if (q.type === 4 && q.suggestedText) {
        var ta = doc.querySelector('textarea[data-qid="' + q.id + '"]');
        if (ta) {
          ta.value = q.suggestedText;
          filled++;
        }
      } else if (q.suggested && q.suggested.length > 0) {
        var inputs = doc.querySelectorAll('input[data-qid="' + q.id + '"]');
        for (var j = 0; j < inputs.length; j++) {
          inputs[j].checked = (q.suggested.indexOf(inputs[j].value) !== -1);
          if (inputs[j].parentNode && inputs[j].parentNode.className.indexOf('cx-q-opt') >= 0) {
            inputs[j].parentNode.className = 'cx-q-opt' + (inputs[j].checked ? ' is-selected' : '');
          }
        }
        filled++;
      }
    }
    toast(filled > 0 ? '已填入参考答案，请核对后手动点击提交' : '未检测到参考答案', filled === 0);
  }

  function collectAnswers() {
    var answers = {};
    var detail = state.currentDetail;
    if (!detail || !detail.questions) return { ok: false, msg: '题目未加载' };
    var qs = detail.questions;
    for (var i = 0; i < qs.length; i++) {
      var q = qs[i];
      if (!q.supported) continue;
      var qid = String(q.id);
      if (q.type === 4) {
        var ta = doc.querySelector('textarea[data-qid="' + qid + '"]');
        var val = ta ? String(ta.value || '').trim() : '';
        if (q.required && !val) {
          return { ok: false, msg: '第 ' + (i + 1) + ' 题为必答题，请先作答' };
        }
        if (val) answers[qid] = val;
      } else if (q.type === 1) {
        var cbs = doc.querySelectorAll('input[data-qid="' + qid + '"]:checked');
        var arr = [];
        for (var j = 0; j < cbs.length; j++) arr.push(cbs[j].value);
        if (q.required && arr.length === 0) {
          return { ok: false, msg: '第 ' + (i + 1) + ' 题为必答题，请至少选一项' };
        }
        if (arr.length > 0) answers[qid] = arr;
      } else {
        var rb = doc.querySelector('input[data-qid="' + qid + '"]:checked');
        var rv = rb ? rb.value : '';
        if (q.required && !rv) {
          return { ok: false, msg: '第 ' + (i + 1) + ' 题为必答题，请选择一项' };
        }
        if (rv) answers[qid] = rv;
      }
    }
    return { ok: true, answers: answers };
  }

  function submitCurrent() {
    if (state.submitting || !state.currentItem) return;
    var collected = collectAnswers();
    if (!collected.ok) {
      toast(collected.msg, true);
      return;
    }
    if (Object.keys(collected.answers).length === 0) {
      toast('请先选择或填写答案后再提交', true);
      return;
    }

    var submitBtn = $('cxInteractSubmit');
    var submitSeq = state.reqSeq;
    var submitAid = state.currentItem.activeId;
    state.submitting = true;
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = '提交中...';
    }

    var payload = {
      type: state.currentItem.type,
      courseId: state.currentItem.courseId,
      classId: state.currentItem.classId,
      activeId: submitAid,
      answers: collected.answers
    };

    fetchJson('/api/cx/interaction/submit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }, function (err, data) {
      state.submitting = false;
      var stillSame = (submitSeq === state.reqSeq && isModalOpen() && state.currentItem && state.currentItem.activeId === submitAid);
      if (err || !data) {
        if (stillSame && submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = '提交';
        }
        toast('提交失败，请检查网络', true);
        return;
      }
      if (data.ok) {
        toast(data.msg || '提交成功', false);
        refreshList();
        if (stillSame) {
          if (submitBtn) submitBtn.textContent = '已提交';
          setTimeout(function () {
            if (submitSeq === state.reqSeq && state.currentItem && state.currentItem.activeId === submitAid) {
              closeModal();
            }
          }, 900);
        }
      } else {
        if (stillSame && submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = '提交';
        }
        toast(data.msg || '提交失败', true);
      }
    });
  }

  /* ---------- Step 3: P2 点名 / 选人查询 (type=11) ---------- */
  function openPickModal(item) {
    var bodyEl = $('cxInteractBody');
    var autoBtn = $('cxInteractAutoFill');
    var submitBtn = $('cxInteractSubmit');
    var cdEl = $('cxInteractCountdown');

    if (cdEl) cdEl.hidden = true;
    if (autoBtn) autoBtn.hidden = true;
    if (submitBtn) submitBtn.hidden = true;
    if (bodyEl) bodyEl.innerHTML = '<p class="ykt-empty">正在查询点名状态…</p>';
    openModalShell(typeKicker(11), item.courseName || item.name || '课堂点名');

    state.pickStartTs = Date.now();
    state.pickInFlight = false;
    var lastPickData = null;

    function renderPick(data) {
      if (!bodyEl) return;
      bodyEl.innerHTML = '';
      var box = doc.createElement('div');
      box.className = 'cx-pick-box';

      var stEl = doc.createElement('div');
      stEl.className = 'cx-pick-status' + (data.picked ? ' is-picked' : '');
      var isErrState = (!data.ok || data.state === 'error');
      if (isErrState) {
        stEl.textContent = data.error || '查询失败';
      } else if (data.state === 'waiting') {
        stEl.textContent = '老师尚未开始选人，等待中...';
      } else if (data.picked) {
        stEl.textContent = '你已被点名！（状态：' + (data.state === 'ended' ? '已结束' : '进行中') + '）';
      } else if (data.state === 'ended') {
        stEl.textContent = '本次点名已结束，未被抽中';
      } else {
        stEl.textContent = '点名进行中，暂未被抽中';
      }
      box.appendChild(stEl);

      var chosen = data.chosen || [];
      if (chosen.length > 0) {
        var ul = doc.createElement('ul');
        ul.className = 'cx-pick-list';
        for (var i = 0; i < chosen.length; i++) {
          var li = doc.createElement('li');
          li.textContent = (chosen[i].name || chosen[i].userId || '') + (chosen[i].isMe ? '（我）' : '');
          if (chosen[i].isMe) li.className = 'is-me';
          ul.appendChild(li);
        }
        box.appendChild(ul);
      }

      if (data.paused || isErrState) {
        var resumeBtn = doc.createElement('button');
        resumeBtn.type = 'button';
        resumeBtn.textContent = isErrState ? '重新查询' : '继续刷新';
        resumeBtn.onclick = function () {
          state.pickStartTs = Date.now();
          pollPick();
          startPickLoop();
        };
        box.appendChild(resumeBtn);
      }
      bodyEl.appendChild(box);
    }

    function pollPick() {
      if (state.pickInFlight || !isModalOpen()) return;
      if (Date.now() - state.pickStartTs >= 180000) {
        stopTimers();
        var snap = lastPickData ? {
          ok: lastPickData.ok,
          state: lastPickData.state,
          picked: !!lastPickData.picked,
          chosen: lastPickData.chosen || [],
          paused: true
        } : { ok: true, state: 'running', picked: false, chosen: [], paused: true };
        renderPick(snap);
        toast('已自动暂停轮询，可点击「继续刷新」', false);
        return;
      }
      state.pickInFlight = true;
      // P2-3：点名轮询也带令牌比对（轮询可能跨越用户切换活动的瞬间）
      state.reqSeq += 1;
      var _pickSeq = state.reqSeq;
      fetchJson('/api/cx/pick?activeId=' + encodeURIComponent(item.activeId), { method: 'GET' }, function (err, data) {
        state.pickInFlight = false;
        // P2-3：过期响应丢弃（用户已切到别的活动）
        if (_pickSeq !== state.reqSeq) { return; }
        if (err || !data) {
          stopTimers();
          renderPick({ ok: false, state: 'error', picked: false, chosen: [], error: '点名状态查询失败' });
          toast('点名状态查询失败', true);
          return;
        }
        if (data.ok && data.state !== 'error') {
          lastPickData = data;
        }
        renderPick(data);
        if (!data.ok || data.state === 'error' || data.error === 'API_ACCESS_BLOCKED' || data.state === 'ended') {
          stopTimers();
        }
      });
    }

    function startPickLoop() {
      stopTimers();
      state.pickTimer = setInterval(pollPick, 3000);
    }

    pollPick();
    startPickLoop();
  }

  function closeModal() {
    stopTimers();
    clearTips();
    var modal = $('cxInteractModal');
    if (modal) modal.classList.remove('open');
    var zoom = $('cxInteractImgZoom');
    if (zoom) zoom.classList.remove('open');
    state.currentItem = null;
    state.currentDetail = null;
  }

  function reset() {
    closeModal();
    state.items = [];
    renderBar();
  }

  /* 绑定原生交互细节：点击遮罩关闭、ESC 关闭、题干图片点击放大 */
  (function bindNativeEvents() {
    var modal = $('cxInteractModal');
    if (modal) {
      modal.addEventListener('click', function (ev) {
        if (ev.target === modal) closeModal();
      });
    }
    var bodyEl = $('cxInteractBody');
    if (bodyEl) {
      bodyEl.addEventListener('click', function (ev) {
        var t = ev.target;
        if (t && t.tagName === 'IMG' && t.src) {
          var zoom = $('cxInteractImgZoom');
          var zImg = $('cxInteractImgZoomEl');
          if (zoom && zImg) {
            zImg.src = t.src;
            zoom.classList.add('open');
          }
        }
      });
    }
    doc.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') {
        var zoom = $('cxInteractImgZoom');
        if (zoom && zoom.classList.contains('open')) {
          zoom.classList.remove('open');
          return;
        }
        if (isModalOpen()) closeModal();
      }
    });
  })();

  win.CxInteract = {
    refreshList: refreshList,
    openItem: openItem,
    autoFillCorrect: autoFillCorrect,
    submitCurrent: submitCurrent,
    closeModal: closeModal,
    reset: reset
  };
})(window, document);

