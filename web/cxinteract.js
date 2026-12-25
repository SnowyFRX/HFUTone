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
    if (t === 5) return 'INTERACTION · TOPIC';
    return 'INTERACTION';
  }

  function isItemExpired(endTimeMs) {
    var end = Number(endTimeMs || 0);
    return !!(end > 0 && end <= Date.now());
  }

  function pad2(n) {
    return (n < 10 ? '0' : '') + n;
  }

  function formatActivityMeta(item) {
    var parts = [];
    var ts = activityTimeMs(item);
    if (ts > 0) {
      var d = new Date(ts);
      if (!isNaN(d.getTime())) {
        var now = new Date();
        var todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
        var dayMs = 24 * 3600 * 1000;
        var dayLabel = '';
        if (ts >= todayStart && ts < todayStart + dayMs) {
          dayLabel = '今天 ';
        } else if (ts >= todayStart - dayMs && ts < todayStart) {
          dayLabel = '昨天 ';
        } else {
          dayLabel = pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ';
        }
        parts.push(dayLabel + pad2(d.getHours()) + ':' + pad2(d.getMinutes()));
      }
    }
    var end = Number((item && item.endTime) || 0);
    if (end > 0) {
      var leftSec = Math.floor((end - Date.now()) / 1000);
      if (leftSec <= 0) {
        parts.push('已截止');
      } else if (leftSec < 3600) {
        parts.push('剩 ' + Math.max(1, Math.ceil(leftSec / 60)) + ' 分钟');
      }
    }
    var autoAt = Number((item && item.autoSubmitAt) || 0);
    if (autoAt > Date.now() && !item.answered) {
      var ad = new Date(autoAt);
      if (!isNaN(ad.getTime())) {
        parts.push('预计 ' + pad2(ad.getHours()) + ':' + pad2(ad.getMinutes()) + ' 自动交');
      }
    }
    return parts.join(' · ');
  }

  function lockModalInputs(reasonText) {
    var bodyEl = $('cxInteractBody');
    if (bodyEl) {
      var ctrls = bodyEl.querySelectorAll('input, textarea, button.cx-q-blank-add, button.cx-q-blank-del');
      for (var i = 0; i < ctrls.length; i++) {
        ctrls[i].disabled = true;
      }
      var opts = bodyEl.querySelectorAll('.cx-q-opt');
      for (var j = 0; j < opts.length; j++) {
        if (opts[j].className.indexOf('is-disabled') === -1) {
          opts[j].className += ' is-disabled';
        }
      }
    }
    var autoBtn = $('cxInteractAutoFill');
    if (autoBtn) autoBtn.hidden = true;
    var submitBtn = $('cxInteractSubmit');
    if (submitBtn) {
      submitBtn.disabled = true;
      if (reasonText) submitBtn.textContent = reasonText;
    }
  }

  function toast(msg, isErr, forceGlobal) {
    var text = String(msg || '');
    if (!text) return;
    if (!forceGlobal && isModalOpen()) {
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
        var alreadyDone = !!(state.currentDetail && state.currentDetail.active && state.currentDetail.active.answered);
        lockModalInputs(alreadyDone ? '' : '已截止');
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
    var expired = !!(item.expired || isItemExpired(item.endTime));
    var card = doc.createElement('div');
    card.className = 'cx-inter-card' + (item.answered ? ' is-done' : (expired ? ' is-expired' : ''));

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
    var meta = formatActivityMeta(item);
    var subParts = [];
    if (showCourse && item.courseName) subParts.push(item.courseName);
    if (meta) subParts.push(meta);
    sub.textContent = subParts.join(' · ');
    info.appendChild(title);
    if (sub.textContent) { info.appendChild(sub); }

    var btn = doc.createElement('button');
    btn.type = 'button';
    btn.className = 'cx-inter-open';
    if (item.type === 11) {
      btn.textContent = '查看点名';
    } else if (item.type === 5) {
      btn.textContent = item.answered ? '已回复' : (expired ? '已截止' : '去讨论');
    } else {
      btn.textContent = item.answered ? '已提交' : (expired ? '已截止' : '去作答');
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
      // 同课程内进行中排前，已提交/已截止排后
      grp.items.sort(function (a, b) {
        var aOff = (a.answered || a.expired || isItemExpired(a.endTime)) ? 1 : 0;
        var bOff = (b.answered || b.expired || isItemExpired(b.endTime)) ? 1 : 0;
        if (aOff !== bOff) return aOff - bOff;
        return activityTimeMs(b) - activityTimeMs(a);
      });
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
    if (autoBtn) {
      autoBtn.hidden = true;
      autoBtn.textContent = '填入参考答案';
    }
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
      // P2-3：过期响应或弹窗已提前关闭时直接丢弃
      if (_seq !== state.reqSeq || !isModalOpen()) {
        return;
      }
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
      var endMs = (data.active && data.active.endTime) ? data.active.endTime : item.endTime;
      var answered = !!(data.active && data.active.answered);
      var expired = isItemExpired(endMs) || (data.active && Number(data.active.status) === 2);
      var locked = answered || expired;

      if (item.type === 5) {
        renderTopic(data, locked);
      } else {
        renderQuestions(data, locked);
      }
      startCountdown(endMs);
      if (autoBtn) {
        autoBtn.hidden = locked || !(item.type === 42 && data.hasCorrectAnswers);
      }
      if (submitBtn) {
        if (item.type === 5 && data.topic && !data.topic.canReply) {
          submitBtn.hidden = true;
        } else {
          submitBtn.hidden = false;
          submitBtn.disabled = locked;
          submitBtn.textContent = answered ? (item.type === 5 ? '已回复' : '已参与') : (expired ? '已截止' : (item.type === 5 ? '发表回复' : '提交'));
        }
      }
    });
  }

  function renderTopic(detail, locked) {
    var bodyEl = $('cxInteractBody');
    if (!bodyEl) return;
    bodyEl.innerHTML = '';
    var topic = detail.topic || {};
    var box = doc.createElement('div');
    box.className = 'cx-topic-box';

    var content = doc.createElement('div');
    content.className = 'cx-topic-content';
    if (topic.contentHtml) {
      content.innerHTML = topic.contentHtml;
    } else {
      content.textContent = topic.title || '主题讨论（暂无正文说明）';
    }
    box.appendChild(content);

    if (topic.canReply) {
      var ta = doc.createElement('textarea');
      ta.id = 'cxTopicReply';
      ta.className = 'cx-q-textarea';
      ta.rows = 4;
      ta.placeholder = locked ? '当前讨论已结束或已回复' : '输入你的讨论观点...';
      ta.disabled = !!locked;
      box.appendChild(ta);
    } else {
      var tip = doc.createElement('div');
      tip.className = 'cx-q-unsup';
      tip.textContent = '已检测到主题讨论；当前课程讨论需前往学习通 App 回复';
      box.appendChild(tip);
    }
    bodyEl.appendChild(box);
  }

  function renderQuestions(detail, locked) {
    var bodyEl = $('cxInteractBody');
    if (!bodyEl) return;
    bodyEl.innerHTML = '';
    var isLocked = !!locked || !!(detail.active && detail.active.answered);

    var qs = detail.questions || [];
    if (qs.length === 0) {
      bodyEl.textContent = '暂无题目内容';
      return;
    }
    var autoAt = Number(detail.autoSubmitAt || 0);
    if (!isLocked && autoAt > Date.now()) {
      var ad = new Date(autoAt);
      var autoHint = doc.createElement('div');
      autoHint.className = 'cx-q-unsup';
      autoHint.textContent = '后台预计 ' + pad2(ad.getHours()) + ':' + pad2(ad.getMinutes()) + ':' + pad2(ad.getSeconds()) + ' 自动提交（提前手动提交后，后台将不再自动提交）';
      bodyEl.appendChild(autoHint);
    }

    function refreshBlankRows(listEl) {
      var rows = listEl.querySelectorAll('.cx-q-blank-row');
      for (var rIdx = 0; rIdx < rows.length; rIdx++) {
        var lbl = rows[rIdx].querySelector('.cx-q-blank-label');
        if (lbl) {
          lbl.textContent = '第 ' + (rIdx + 1) + ' 空';
          lbl.hidden = (rows.length <= 1);
        }
        var inpEl = rows[rIdx].querySelector('input.cx-q-blank-input');
        if (inpEl) { inpEl.setAttribute('data-bidx', String(rIdx)); }
        var delEl = rows[rIdx].querySelector('.cx-q-blank-del');
        if (delEl) { delEl.hidden = (rows.length <= 1); }
      }
    }

    function appendBlankRow(listEl, qidVal, valStr, allowDel) {
      var brow = doc.createElement('div');
      brow.className = 'cx-q-blank-row';
      var blab = doc.createElement('span');
      blab.className = 'cx-q-blank-label';
      brow.appendChild(blab);
      var binp = doc.createElement('input');
      binp.type = 'text';
      binp.className = 'cx-q-blank-input';
      binp.placeholder = isLocked ? '已结束或已作答' : '请输入填空答案...';
      binp.setAttribute('data-qid', String(qidVal));
      if (valStr) { binp.value = String(valStr); }
      binp.disabled = isLocked;
      brow.appendChild(binp);
      if (allowDel) {
        var delBtn = doc.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'cx-q-blank-del';
        delBtn.textContent = '×';
        delBtn.setAttribute('aria-label', '删除此空');
        delBtn.onclick = function () {
          if (listEl.querySelectorAll('.cx-q-blank-row').length <= 1) { return; }
          listEl.removeChild(brow);
          refreshBlankRows(listEl);
        };
        brow.appendChild(delBtn);
      }
      listEl.appendChild(brow);
      refreshBlankRows(listEl);
    }

    var typeNames = { 0: '单选', 1: '多选', 2: '填空', 4: '简答', 16: '判断' };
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
      idxSpan.textContent = (i + 1) + '.';
      var stemWrap = doc.createElement('div');
      stemWrap.className = 'cx-q-stem-wrap';
      var tags = doc.createElement('div');
      tags.className = 'cx-q-tags';
      var tBadge = doc.createElement('span');
      tBadge.className = 'cx-q-type' + (q.type === 4 ? ' is-subj' : '');
      tBadge.textContent = typeNames[q.type] || '题目';
      tags.appendChild(tBadge);
      if (q.required) {
        var rBadge = doc.createElement('span');
        rBadge.className = 'cx-q-req';
        rBadge.textContent = '必答';
        tags.appendChild(rBadge);
      }
      var stem = doc.createElement('div');
      stem.className = 'cx-q-stem';
      stem.innerHTML = q.contentHtml || '';
      stemWrap.appendChild(tags);
      stemWrap.appendChild(stem);
      hd.appendChild(idxSpan);
      hd.appendChild(stemWrap);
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
        ta.placeholder = isLocked ? '已结束或已作答' : '请输入回答内容...';
        ta.setAttribute('data-qid', String(q.id));
        if (typeof q.studentAnswer === 'string' && q.studentAnswer) {
          ta.value = q.studentAnswer;
        }
        ta.disabled = isLocked;
        block.appendChild(ta);
      } else if (q.type === 2) {
        var blanks = (q.blanks && q.blanks.length > 0) ? q.blanks : [{ name: '1', suggested: '' }];
        var stuBlanks = Array.isArray(q.studentAnswer)
          ? q.studentAnswer
          : (typeof q.studentAnswer === 'string' && q.studentAnswer ? [q.studentAnswer] : []);
        var initCount = Math.max(blanks.length, stuBlanks.length);
        var blist = doc.createElement('div');
        blist.className = 'cx-q-blank-list';
        var canAdjustBlanks = !!(q.blanksInferred && !isLocked);

        for (var bi = 0; bi < initCount; bi++) {
          var preVal = (bi < stuBlanks.length && stuBlanks[bi]) ? stuBlanks[bi] : '';
          appendBlankRow(blist, q.id, preVal, canAdjustBlanks);
        }
        block.appendChild(blist);
        if (canAdjustBlanks) {
          var addWrap = doc.createElement('div');
          addWrap.className = 'cx-q-blank-tools';
          var addBtn = doc.createElement('button');
          addBtn.type = 'button';
          addBtn.className = 'cx-q-blank-add';
          addBtn.textContent = '+ 添加一空';
          addBtn.onclick = (function (listRef, qidRef) {
            return function () {
              if (listRef.querySelectorAll('.cx-q-blank-row').length >= 20) { return; }
              appendBlankRow(listRef, qidRef, '', true);
            };
          })(blist, q.id);
          addWrap.appendChild(addBtn);
          block.appendChild(addWrap);
        }
      } else {
        var isMulti = (q.type === 1);
        var opts = q.options || [];
        var stuOptArr = Array.isArray(q.studentAnswer)
          ? q.studentAnswer
          : (typeof q.studentAnswer === 'string' && q.studentAnswer ? [q.studentAnswer] : []);
        var list = doc.createElement('div');
        list.className = 'cx-q-opts';
        for (var j = 0; j < opts.length; j++) {
          var opt = opts[j];
          var optVal = String(opt.name || '');
          var preChecked = (optVal && stuOptArr.indexOf(optVal) !== -1);
          var label = doc.createElement('label');
          label.className = 'cx-q-opt' + (isLocked ? ' is-disabled' : '') + (preChecked ? ' is-selected' : '');
          var inp = doc.createElement('input');
          inp.type = isMulti ? 'checkbox' : 'radio';
          inp.name = 'cx_q_' + q.id;
          inp.value = optVal;
          inp.checked = preChecked;
          inp.setAttribute('data-qid', String(q.id));
          inp.disabled = isLocked;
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

  var SUBJ_PLACEHOLDER_RE = /^(?:答案略|略|无|无标准答案|见教材|参考教材|言之有理即可|酌情给分|开放题|开放性题目|自主作答)[。！!.\s]*$/;

  function markAutofilledField(el) {
    if (!el) return;
    if (el.className.indexOf('is-autofilled') === -1) {
      el.className += ' is-autofilled';
    }
    if (!el.getAttribute('data-af-wired')) {
      el.setAttribute('data-af-wired', '1');
      el.addEventListener('input', function () {
        this.className = this.className.replace(/\s*is-autofilled\b/g, '');
      });
    }
  }

  function autoFillCorrect() {
    if (!state.currentDetail || !state.currentDetail.questions || !state.currentItem) return;
    var endMs = (state.currentDetail.active && state.currentDetail.active.endTime) ? state.currentDetail.active.endTime : state.currentItem.endTime;
    if ((state.currentDetail.active && state.currentDetail.active.answered) || isItemExpired(endMs)) {
      toast('当前活动已截止或已作答', true);
      return;
    }
    var qs = state.currentDetail.questions;
    var filled = 0;
    var hasUnsupportedReq = false;
    var missingReq = false;
    var firstMissingEl = null;
    for (var i = 0; i < qs.length; i++) {
      var q = qs[i];
      var qBlock = doc.querySelector('.cx-q-item[data-qid="' + q.id + '"]');
      if (!q.supported) {
        if (q.required) {
          hasUnsupportedReq = true;
          if (!firstMissingEl) firstMissingEl = qBlock;
        }
        continue;
      }
      if (q.type === 4) {
        var stxt = String(q.suggestedText || '').trim();
        var ta = doc.querySelector('textarea[data-qid="' + q.id + '"]');
        if (stxt && !SUBJ_PLACEHOLDER_RE.test(stxt)) {
          if (ta) {
            ta.value = stxt;
            markAutofilledField(ta);
            filled++;
          }
        } else if (q.required) {
          missingReq = true;
          if (!firstMissingEl) firstMissingEl = ta || qBlock;
        }
      } else if (q.type === 2) {
        var sblanks = q.suggestedBlanks || [];
        var binps = doc.querySelectorAll('input.cx-q-blank-input[data-qid="' + q.id + '"]');
        // 只核对有参考线索的空位；用户手动新增的空行没有参考值，不参与缺失判定
        var checkCount = Math.min(binps.length, sblanks.length);
        var allBlankOk = checkCount > 0;
        var firstEmptyBlank = null;
        for (var bi = 0; bi < checkCount; bi++) {
          var bval = sblanks[bi] ? String(sblanks[bi]).replace(/\u00a0/g, ' ').trim() : '';
          if (bval && !SUBJ_PLACEHOLDER_RE.test(bval)) {
            binps[bi].value = bval;
            markAutofilledField(binps[bi]);
          } else {
            allBlankOk = false;
            if (!firstEmptyBlank) firstEmptyBlank = binps[bi];
          }
        }
        if (allBlankOk) {
          filled++;
        } else {
          missingReq = true;
          if (!firstMissingEl) firstMissingEl = firstEmptyBlank || qBlock;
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
      } else if (q.required) {
        missingReq = true;
        if (!firstMissingEl) firstMissingEl = qBlock;
      }
    }
    if (filled === 0) {
      toast('未检测到有效参考答案', true);
      return;
    }
    var autoBtn = $('cxInteractAutoFill');
    if (autoBtn) { autoBtn.textContent = '已填入参考答案'; }
    if (hasUnsupportedReq || missingReq) {
      if (firstMissingEl && typeof firstMissingEl.scrollIntoView === 'function') {
        firstMissingEl.scrollIntoView({ behavior: 'smooth', block: 'center' });
        if (typeof firstMissingEl.focus === 'function' && (firstMissingEl.tagName === 'TEXTAREA' || firstMissingEl.tagName === 'INPUT')) {
          try { firstMissingEl.focus(); } catch (e) {}
        }
      }
      toast('已填入 ' + filled + ' 题，已定位到待补全的必答题', false);
      return;
    }
    toast('已填入 ' + filled + ' 题参考答案，请核对后点击提交', false);
  }

  function collectAnswers() {
    var answers = {};
    var detail = state.currentDetail;
    if (!detail) return { ok: false, msg: '内容未加载' };
    if (state.currentItem && state.currentItem.type === 5) {
      var replyEl = $('cxTopicReply');
      var rtxt = replyEl ? String(replyEl.value || '').trim() : '';
      if (!rtxt) return { ok: false, msg: '请输入讨论回复内容' };
      return { ok: true, answers: { reply: rtxt } };
    }
    if (!detail.questions) return { ok: false, msg: '题目未加载' };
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
      } else if (q.type === 2) {
        var binps = doc.querySelectorAll('input.cx-q-blank-input[data-qid="' + qid + '"]');
        var bvals = [];
        var anyFilled = false;
        var anyEmpty = false;
        for (var bi = 0; bi < binps.length; bi++) {
          var bv = String(binps[bi].value || '').trim();
          bvals.push(bv);
          if (bv) anyFilled = true;
          else anyEmpty = true;
        }
        if (q.required && anyEmpty) {
          return { ok: false, msg: '第 ' + (i + 1) + ' 题为必答填空题，请填写完整' };
        }
        if (anyFilled) answers[qid] = bvals;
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
    var endMs = (state.currentDetail && state.currentDetail.active && state.currentDetail.active.endTime) ? state.currentDetail.active.endTime : state.currentItem.endTime;
    if (isItemExpired(endMs)) {
      lockModalInputs('已截止');
      toast('该互动已截止，无法提交', true);
      return;
    }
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
          submitBtn.textContent = (state.currentItem && state.currentItem.type === 5) ? '发表回复' : '提交';
        }
        toast('提交失败，请检查网络', true, !stillSame);
        return;
      }
      if (data.ok) {
        toast(data.msg || '提交成功', false, !stillSame);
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
        // 只按后端返回的机器码 code 分支，不依赖 msg 中文文案
        var code = String(data.code || '');
        var errMsg = String(data.msg || '提交失败');
        if (code === 'already_submitted') {
          refreshList();
          if (stillSame) {
            lockModalInputs('已提交');
          }
          // 固定友好文案，避免上游 msg 形如「提交失败：您已提交过」时绿字显示「提交失败」；
          // 已切换弹窗时走全局提示，不污染当前正在作答的新弹窗
          toast('该互动已提交，无需重复提交', false, !stillSame);
          return;
        }
        if (code === 'ended') {
          refreshList();
          if (stillSame) {
            lockModalInputs('已截止');
          }
          toast(errMsg, true, !stillSame);
          return;
        }
        if (code === 'maybe_submitted') {
          refreshList();
          if (stillSame && submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = (state.currentItem && state.currentItem.type === 5) ? '发表回复' : '提交';
          }
          var maybeTip = (errMsg.indexOf('核实') >= 0 || errMsg.indexOf('确认') >= 0)
            ? errMsg
            : (errMsg + '（请核实是否已提交，可刷新后再试）');
          toast(maybeTip, true, !stillSame);
          return;
        }
        if (stillSame && submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = (state.currentItem && state.currentItem.type === 5) ? '发表回复' : '提交';
        }
        toast(errMsg, true, !stillSame);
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

