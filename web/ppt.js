/* ============================================================================
   HFUTone · 设置 与 直播画面
   —— PPT 流用 ffmpeg 抽成 JPEG、WebSocket 推过来、canvas 逐帧画。
   页面里为什么没有 <video>：这台机器的 QtWebEngine 是 Chromium 83，
   没有 H.264/AAC（canPlayType 空串、MSE 不认 avc1），m3u8/rtmp 播不了。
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

  var S = {
    cfg: null, st: null, ws: null, retry: 0,
    wasRunning: false, got: 0, t0: 0, fps: 0, drew: false, lag: 0, lagN: 0
  };

  /* ------------------------------------------------------------ 设置 */
  var backdrop = $('settingsBackdrop');

  var cxLocations = [];

  /* 全站统一的确认弹层，替代 window.confirm（原生弹窗和暖纸风格不搭）。 */
  // 同一时间只允许一个确认框：上一次没关就来了新的，先把旧的按「取消」结束，
  // 否则它的 Promise 永远挂着，调用方的 .then 再也不会执行。
  var _confirmResolve = null;

  function confirmSheet(title, message) {
    return new Promise(function (resolve) {
      if (_confirmResolve) {
        try { _confirmResolve(false); } catch (e) { /* 忽略 */ }
        _confirmResolve = null;
      }
      _confirmResolve = resolve;
      var bd = $('hfutConfirmBackdrop');
      if (!bd) {
        bd = document.createElement('div');
        bd.className = 'backdrop';
        bd.id = 'hfutConfirmBackdrop';
        bd.setAttribute('role', 'dialog');
        bd.setAttribute('aria-modal', 'true');
        bd.innerHTML = '<div class="sheet confirm-sheet">'
          + '<h2 class="confirm-title"></h2>'
          + '<p class="confirm-text"></p>'
          + '<div class="confirm-actions">'
          + '<button type="button" class="confirm-cancel">取消</button>'
          + '<button type="button" class="primary confirm-ok">确定</button>'
          + '</div></div>';
        document.body.appendChild(bd);
      }
      bd.querySelector('.confirm-title').textContent = title || '确认';
      bd.querySelector('.confirm-text').textContent = message || '';
      var okBtn = bd.querySelector('.confirm-ok');
      var cancelBtn = bd.querySelector('.confirm-cancel');
      function close(ok) {
        bd.classList.remove('open');
        bd.onclick = null;
        okBtn.onclick = null;
        cancelBtn.onclick = null;
        if (_confirmResolve === resolve) { _confirmResolve = null; }
        resolve(ok);
      }
      okBtn.onclick = function () { close(true); };
      cancelBtn.onclick = function () { close(false); };
      bd.onclick = function (e) { if (e.target === bd) { close(false); } };
      bd.classList.add('open');
    });
  }

  /* 「不限时题」子选项：随「AI 自动作答」总开关展开；仅选「发题后 N 分钟」时显示分钟数 */
  function syncUnlimitedRow() {
    var aiOn = !!($('setYktAiAuto') && $('setYktAiAuto').checked);
    var modeRow = $('setYktUnlimitedModeRow');
    var mode = ($('setYktUnlimitedMode') && $('setYktUnlimitedMode').value) || 'notice';
    var delayRow = $('setYktUnlimitedDelayRow');
    if (modeRow) { modeRow.hidden = !aiOn; }
    if (delayRow) { delayRow.hidden = !aiOn || (mode !== 'delay'); }
  }

  /* 子开关视觉弱化：父开关关闭时，子开关保持可预配置但视觉弱化表达从属关系 */
  function isAiReadyInForm() {
    var base = ($('setAiBaseUrl') && $('setAiBaseUrl').value.trim()) || '';
    var model = ($('setAiModel') && $('setAiModel').value.trim()) || '';
    var key = ($('setAiKey') && $('setAiKey').value.trim()) || '';
    if (!base || !model) { return false; }
    if (!key && base.indexOf('localhost') < 0 && base.indexOf('127.0.0.1') < 0) { return false; }
    return true;
  }

  function syncCxAutoQuizSubjHint() {
    var sel = $('setCxAutoQuizSubj');
    var hint = $('setCxAutoQuizSubjHint');
    var jumpBtn = $('setCxAutoQuizSubjAiJump');
    if (!sel || !hint) { return; }
    var mode = sel.value || 'skip_notify';
    var warn = false;
    if (mode === 'ref_direct') {
      hint.textContent = '简答题自带参考答案时直接提交，无答案则跳过并提醒';
    } else if (mode === 'ai_answer') {
      if (isAiReadyInForm()) {
        var mdl = ($('setAiModel') && $('setAiModel').value.trim()) || '已配置模型';
        hint.textContent = '已关联 AI（' + mdl + '），自动改写参考答案或直接作答';
      } else {
        warn = true;
        hint.textContent = '尚未配置 AI，遇简答题将自动降级为「跳过并提醒」';
      }
    } else {
      hint.textContent = '含简答题时跳过自动提交并推送提醒';
    }
    hint.classList.toggle('is-warn', warn);
    if (jumpBtn) {
      jumpBtn.hidden = !warn;
      if (!jumpBtn.dataset.wired) {
        jumpBtn.dataset.wired = '1';
        jumpBtn.addEventListener('click', function () {
          navigateSetting('ai', 'setAiGroup');
        });
      }
    }
  }

  function syncSubSwitches() {
    var cxOn = !!($('setCxAutoSign') && $('setCxAutoSign').checked);
    var quizOn = !!($('setCxAutoQuiz') && $('setCxAutoQuiz').checked);
    var yktOn = !!($('setYktAutoSign') && $('setYktAutoSign').checked);
    var cxRow = $('setCxAutoLiveQrRow');
    var quizSubjRow = $('setCxAutoQuizSubjRow');
    var yktRow = $('setYktQrAutoSignRow');
    if (cxRow) { cxRow.classList.toggle('is-dim', !cxOn); }
    if (quizSubjRow) { quizSubjRow.classList.toggle('is-dim', !quizOn); }
    if (yktRow) { yktRow.classList.toggle('is-dim', !yktOn); }
    syncCxAutoQuizSubjHint();
  }

  /* 刷新顶部全局状态速览条与各折叠卡片实时摘要 */
  function refreshSetOverview() {
    var cxOn = !!($('setCxAutoSign') && $('setCxAutoSign').checked);
    var yktOn = !!($('setYktAutoSign') && $('setYktAutoSign').checked);
    var aiReady = isAiReadyInForm();
    var aiModel = ($('setAiModel') && $('setAiModel').value.trim()) || '';
    var webhook = ($('setAutoWebhook') && $('setAutoWebhook').value.trim()) || '';
    var mapKey = ($('setCxMapKey') && $('setCxMapKey').value.trim()) || '';

    var pCx = $('setStatCx'), vCx = $('setStatCxVal');
    if (pCx) { pCx.classList.toggle('is-on', cxOn); }
    if (vCx) { vCx.textContent = cxOn ? '已开启' : '未开启'; }

    var pYkt = $('setStatYkt'), vYkt = $('setStatYktVal');
    if (pYkt) { pYkt.classList.toggle('is-on', yktOn); }
    if (vYkt) { vYkt.textContent = yktOn ? '已开启' : '未开启'; }

    var pAi = $('setStatAi'), vAi = $('setStatAiVal');
    if (pAi) { pAi.classList.toggle('is-on', aiReady); }
    if (vAi) { vAi.textContent = aiReady ? '已就绪' : '未配置'; }

    var aiSub = $('setAiSub');
    if (aiSub) {
      aiSub.textContent = aiReady ? ('已配置 · ' + (aiModel || '已选模型')) : '未配置完整';
      aiSub.classList.toggle('is-ok', aiReady);
    }
    syncCxAutoQuizSubjHint();

    var whSub = $('setWebhookSub');
    if (whSub) {
      whSub.textContent = webhook ? '已配置' : '未配置';
      whSub.classList.toggle('is-ok', !!webhook);
    }

    var mkSub = $('setMapKeySub');
    if (mkSub) {
      mkSub.textContent = mapKey ? '已使用自定义 Key' : '内置腾讯 + 高德双路';
      mkSub.classList.toggle('is-ok', !!mapKey);
    }

    var schedSub = $('setSchedSub');
    if (schedSub) {
      var parts = [];
      if ($('setNightSleep') && $('setNightSleep').checked) { parts.push('夜间休眠'); }
      if ($('setScheduleSmartPoll') && $('setScheduleSmartPoll').checked) { parts.push('智能轮询'); }
      if ($('setPreLiveQrWatch') && $('setPreLiveQrWatch').checked) { parts.push('预盯流'); }
      schedSub.textContent = parts.length ? parts.join(' · ') : '已全关闭';
    }
  }
  window.HFUTRefreshSetOverview = refreshSetOverview;

  /* 设置面板跨 Tab 定位并平滑柔光高亮目标卡片 */
  function navigateSetting(pane, focusId) {
    if (pane) {
      var tab = document.querySelector('#settingsBackdrop .set-tab[data-pane="' + pane + '"]');
      if (tab && !tab.classList.contains('is-on')) { tab.click(); }
    }
    if (!focusId) { return; }
    var el = $(focusId);
    if (!el) { return; }
    if (el.tagName === 'DETAILS') {
      el.open = true;
    } else if (el.closest) {
      var fold = el.closest('details.set-fold');
      if (fold) { fold.open = true; }
    }
    setTimeout(function () {
      try {
        el.scrollIntoView({ block: 'center', behavior: 'smooth' });
      } catch (e) {
        try { el.scrollIntoView(); } catch (_) {}
      }
      el.classList.remove('set-highlight');
      void el.offsetWidth;
      el.classList.add('set-highlight');
      setTimeout(function () { el.classList.remove('set-highlight'); }, 1350);
    }, 70);
  }
  window.HFUTSetNav = navigateSetting;

  function fillSettings(cfg) {
    S.cfg = cfg || {};
    var s = S.cfg;
    if ($('setAutoPlay')) { $('setAutoPlay').checked = s.autoPlay !== false; }
    var st = (s.streams || {});
    if ($('setTeacher')) { $('setTeacher').checked = st.teacher !== false; }
    if ($('setStudent')) { $('setStudent').checked = !!st.student; }
    if ($('setPpt')) { $('setPpt').checked = !!st.ppt; }

    // 雨课堂签到通道与自动签到
    var yktcfg = (s.ykt || {});
    var mode = (yktcfg.signMode || 'both');
    ['both', 'scan', 'app'].forEach(function (m) {
      var el = $('setSign' + m.charAt(0).toUpperCase() + m.slice(1));
      if (el) { el.checked = (m === mode); }
    });
    if ($('setYktAutoSign')) { $('setYktAutoSign').checked = !!yktcfg.autoSign; }
    if ($('setYktQrAutoSign')) { $('setYktQrAutoSign').checked = yktcfg.qrAutoSign !== false; }
    if ($('setYktScanFreeFirst')) { $('setYktScanFreeFirst').checked = !!yktcfg.scanFreeFirst; }
    if ($('setYktAiAuto')) { $('setYktAiAuto').checked = !!yktcfg.aiAutoAnswer; }
    if ($('setYktUnlimitedMode')) { $('setYktUnlimitedMode').value = yktcfg.unlimitedMode || 'notice'; }
    if ($('setYktUnlimitedDelay')) { $('setYktUnlimitedDelay').value = yktcfg.unlimitedDelayMin || 5; }
    syncUnlimitedRow();

    // 学习通签到自动化
    var cxcfg = (s.cx || {});
    if ($('setCxScanInactive') && !$('setCxScanInactive').dataset.wired) {
      $('setCxScanInactive').dataset.wired = '1';
      $('setCxScanInactive').addEventListener('change', function () {
        saveSettings({ cx: { scanInactive: this.checked } },
                     this.checked ? '会连未激活课程一起扫' : '已跳过未激活课程，刷新更快');
      });
    }
    if ($('setCxAutoQuiz') && !$('setCxAutoQuiz').dataset.wired) {
      $('setCxAutoQuiz').dataset.wired = '1';
      $('setCxAutoQuiz').addEventListener('change', function () {
        syncSubSwitches();
        saveSettings({ cx: { autoQuiz: this.checked } },
                     this.checked ? '已开启随堂练习自动交题' : '已关闭随堂练习自动交题');
      });
    }
    if ($('setCxAutoQuizSubj') && !$('setCxAutoQuizSubj').dataset.wired) {
      $('setCxAutoQuizSubj').dataset.wired = '1';
      $('setCxAutoQuizSubj').addEventListener('change', function () {
        var mode = this.value || 'skip_notify';
        syncCxAutoQuizSubjHint();
        var msg = '已设为：简答题跳过并提醒';
        if (mode === 'ref_direct') {
          msg = '已设为：简答题有参考答案时直交';
        } else if (mode === 'ai_answer') {
          msg = isAiReadyInForm()
            ? '已设为：简答题由 AI 改写 / 代答'
            : '已预选 AI 改写/代答（当前未配置 AI，将自动降级为跳过并提醒）';
        }
        saveSettings({ cx: { autoQuizSubjective: mode } }, msg);
      });
    }
    if ($('setCxAutoFanout') && !$('setCxAutoFanout').dataset.wired) {
      $('setCxAutoFanout').dataset.wired = '1';
      $('setCxAutoFanout').addEventListener('change', function () {
        saveSettings({ cx: { autoFanout: this.checked } },
                     this.checked ? '已开启学习通动态码错峰帮签' : '已关闭学习通动态码错峰帮签');
      });
    }
    if ($('setCxAutoSign')) { $('setCxAutoSign').checked = !!cxcfg.autoSign; }
    if ($('setCxAutoLiveQr')) { $('setCxAutoLiveQr').checked = cxcfg.autoLiveQr !== false; }
    if ($('setCxAutoQuiz')) { $('setCxAutoQuiz').checked = !!cxcfg.autoQuiz; }
    if ($('setCxAutoQuizSubj')) { $('setCxAutoQuizSubj').value = cxcfg.autoQuizSubjective || 'skip_notify'; }
    if ($('setCxAutoFanout')) { $('setCxAutoFanout').checked = !!cxcfg.autoFanout; }
    if ($('setCxScanInactive')) { $('setCxScanInactive').checked = cxcfg.scanInactive !== false; }
    syncSubSwitches();

    // 自动签到调度与 Webhook 推送
    var acfg = (s.autoSign || {});
    if ($('setAutoPollSec')) { $('setAutoPollSec').value = String(acfg.pollIntervalSec || 180); }
    if ($('setAutoWebhook')) { $('setAutoWebhook').value = acfg.webhookUrl || ''; }
    if ($('setNightSleep')) {
      $('setNightSleep').checked = acfg.nightSleep !== false;
      if (!$('setNightSleep').dataset.wired) {
        $('setNightSleep').dataset.wired = '1';
        $('setNightSleep').addEventListener('change', function () {
          saveSettings({ autoSign: { nightSleep: this.checked } },
                       this.checked ? '已开启深夜自动休眠（23:30~07:00）' : '已关闭深夜休眠');
        });
      }
    }
    if ($('setScheduleSmartPoll')) {
      $('setScheduleSmartPoll').checked = acfg.scheduleSmartPoll !== false;
      if (!$('setScheduleSmartPoll').dataset.wired) {
        $('setScheduleSmartPoll').dataset.wired = '1';
        $('setScheduleSmartPoll').addEventListener('change', function () {
          saveSettings({ autoSign: { scheduleSmartPoll: this.checked } },
                       this.checked ? '已开启课表驱动智能轮询（上课 15s / 课间 120s）' : '已关闭课表智能调频，固定 30s 轮询');
        });
      }
    }
    if ($('setPreLiveQrWatch')) {
      $('setPreLiveQrWatch').checked = acfg.preLiveQrWatch !== false;
      if (!$('setPreLiveQrWatch').dataset.wired) {
        $('setPreLiveQrWatch').dataset.wired = '1';
        $('setPreLiveQrWatch').addEventListener('change', function () {
          saveSettings({ autoSign: { preLiveQrWatch: this.checked } },
                       this.checked ? '已开启课前 1 分钟预盯流截码' : '已关闭课前预盯流截码');
        });
      }
    }
    if ($('setBreakQrWatch')) {
      $('setBreakQrWatch').checked = acfg.breakQrWatch !== false;
      if (!$('setBreakQrWatch').dataset.wired) {
        $('setBreakQrWatch').dataset.wired = '1';
        $('setBreakQrWatch').addEventListener('change', function () {
          saveSettings({ autoSign: { breakQrWatch: this.checked } },
                       this.checked ? '已开启课间条件补盯' : '已关闭课间条件补盯');
        });
      }
    }
    if ($('setClassRemind')) {
      $('setClassRemind').checked = acfg.classRemind !== false;
      if (!$('setClassRemind').dataset.wired) {
        $('setClassRemind').dataset.wired = '1';
        $('setClassRemind').addEventListener('change', function () {
          saveSettings({ autoSign: { classRemind: this.checked } },
                       this.checked ? '已开启课前 10 分钟教室提醒' : '已关闭课前教室提醒');
        });
      }
    }
    if ($('setExamRemind')) {
      $('setExamRemind').checked = acfg.examRemind !== false;
      if (!$('setExamRemind').dataset.wired) {
        $('setExamRemind').dataset.wired = '1';
        $('setExamRemind').addEventListener('change', function () {
          saveSettings({ autoSign: { examRemind: this.checked } },
                       this.checked ? '已开启考前自动提醒' : '已关闭考前自动提醒');
        });
      }
    }
    renderCourseRules(acfg.courseRules || {});

    // AI 随堂题辅助配置
    var aiCfg = (cfg && cfg.ai) || {};
    var aiPresets = {
      deepseek: { protocol: 'openai', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-reasoner' },
      qwen: { protocol: 'openai', baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwq-plus' },
      zhipu: { protocol: 'openai', baseUrl: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-z1-flash' },
      siliconflow: { protocol: 'openai', baseUrl: 'https://api.siliconflow.cn/v1', model: 'deepseek-ai/DeepSeek-R1' },
      openai: { protocol: 'openai', baseUrl: 'https://api.openai.com/v1', model: 'o4-mini' },
      anthropic: { protocol: 'anthropic', baseUrl: 'https://api.anthropic.com/v1', model: 'claude-sonnet-4-20250514' },
      gemini: { protocol: 'gemini', baseUrl: 'https://generativelanguage.googleapis.com/v1beta', model: 'gemini-2.5-flash' }
    };
    var aiPlaceholders = {
      openai: { baseUrl: 'https://api.openai.com/v1', model: 'deepseek-reasoner / o4-mini', key: 'sk-...' },
      anthropic: { baseUrl: 'https://api.anthropic.com/v1', model: 'claude-sonnet-4-20250514', key: 'sk-ant-...' },
      gemini: { baseUrl: 'https://generativelanguage.googleapis.com/v1beta', model: 'gemini-2.5-flash', key: 'AIza...' },
      'openai-responses': { baseUrl: 'https://api.openai.com/v1', model: 'o4-mini / o3', key: 'sk-...' }
    };
    function syncAiPlaceholders(proto) {
      var ph = aiPlaceholders[proto] || aiPlaceholders.openai;
      if ($('setAiBaseUrl')) { $('setAiBaseUrl').placeholder = ph.baseUrl; }
      if ($('setAiModel')) { $('setAiModel').placeholder = ph.model; }
      if ($('setAiKey')) { $('setAiKey').placeholder = ph.key; }
    }
    if ($('setAiProvider')) { $('setAiProvider').value = aiCfg.provider || 'deepseek'; }
    if ($('setAiProtocol')) { $('setAiProtocol').value = aiCfg.protocol || 'openai'; }
    syncAiPlaceholders(aiCfg.protocol || 'openai');
    if ($('setAiBaseUrl')) { $('setAiBaseUrl').value = aiCfg.baseUrl || ''; }
    if ($('setAiModel')) { $('setAiModel').value = aiCfg.model || ''; }
    if ($('setAiEffort')) { $('setAiEffort').value = aiCfg.reasoningEffort || 'high'; }
    if ($('setAiKey')) { $('setAiKey').value = aiCfg.apiKey || ''; }
    markAiSavedSnapshot();
    ['setAiProvider', 'setAiProtocol', 'setAiBaseUrl', 'setAiModel', 'setAiEffort', 'setAiKey'].forEach(function (id) {
      var el = $(id);
      if (!el || el.dataset.dirtyWired) { return; }
      el.dataset.dirtyWired = '1';
      el.addEventListener('input', syncAiDirtyHint);
      el.addEventListener('change', syncAiDirtyHint);
    });
    if ($('setAiFetchModels') && !$('setAiFetchModels').dataset.wired) {
      $('setAiFetchModels').dataset.wired = '1';
      $('setAiFetchModels').addEventListener('click', function () {
        var btn = $('setAiFetchModels');
        var st = $('setAiStatus');
        var pick = $('setAiModelPick');
        btn.disabled = true;
        btn.textContent = '拉取中…';
        if (st) { st.className = 'set-hint'; st.textContent = '正在拉取可用模型列表…'; }
        api('/api/ai/models', {
          protocol: ($('setAiProtocol') && $('setAiProtocol').value) || 'openai',
          baseUrl: ($('setAiBaseUrl') && $('setAiBaseUrl').value.trim()) || '',
          apiKey: ($('setAiKey') && $('setAiKey').value.trim()) || ''
        }).then(function (d) {
          btn.disabled = false;
          btn.textContent = '拉取模型';
          if (!d || !d.ok || !Array.isArray(d.models) || !d.models.length) {
            var lmErr = (d && d.error) || '拉取模型列表失败';
            if (d && d.hint) { lmErr += '（' + d.hint + '）'; }
            if (st) { st.className = 'set-hint is-err'; st.textContent = '× ' + lmErr; }
            return;
          }
          if (pick) {
            var cur = ($('setAiModel') && $('setAiModel').value.trim()) || '';
            pick.textContent = '';
            var headOpt = document.createElement('option');
            headOpt.value = '';
            headOpt.textContent = '— 选择模型（共 ' + d.models.length + ' 个）—';
            pick.appendChild(headOpt);
            d.models.forEach(function (m) {
              var opt = document.createElement('option');
              opt.value = m;
              opt.textContent = m;
              if (m === cur) { opt.selected = true; }
              pick.appendChild(opt);
            });
            pick.hidden = false;
          }
          if (st) { st.className = 'set-hint is-ok'; st.textContent = '✓ 已拉取 ' + d.models.length + ' 个模型，请在下方下拉框选择后保存'; }
          toast('已拉取 ' + d.models.length + ' 个可用模型', 'ok');
        });
      });
    }
    if ($('setAiModelPick') && !$('setAiModelPick').dataset.wired) {
      $('setAiModelPick').dataset.wired = '1';
      $('setAiModelPick').addEventListener('change', function () {
        if (this.value && $('setAiModel')) {
          $('setAiModel').value = this.value;
          syncAiDirtyHint();
        }
      });
    }
    function clearAiModelPick() {
      var pick = $('setAiModelPick');
      if (pick) { pick.hidden = true; pick.textContent = ''; }
    }
    if ($('setAiProvider') && !$('setAiProvider').dataset.wired) {
      $('setAiProvider').dataset.wired = '1';
      $('setAiProvider').addEventListener('change', function () {
        clearAiModelPick();
        var pr = aiPresets[this.value];
        if (pr) {
          if ($('setAiProtocol')) { $('setAiProtocol').value = pr.protocol; }
          syncAiPlaceholders(pr.protocol);
          if ($('setAiBaseUrl')) { $('setAiBaseUrl').value = pr.baseUrl; }
          if ($('setAiModel')) { $('setAiModel').value = pr.model; }
        }
        syncAiDirtyHint();
      });
    }
    if ($('setAiProtocol') && !$('setAiProtocol').dataset.wired) {
      $('setAiProtocol').dataset.wired = '1';
      $('setAiProtocol').addEventListener('change', function () {
        clearAiModelPick();
        syncAiPlaceholders(this.value);
        syncAiDirtyHint();
      });
    }
    if ($('setAiSave') && !$('setAiSave').dataset.wired) {
      $('setAiSave').dataset.wired = '1';
      $('setAiSave').addEventListener('click', function () {
        var st = $('setAiStatus');
        var patch = {
          ai: {
            provider: ($('setAiProvider') && $('setAiProvider').value) || 'deepseek',
            protocol: ($('setAiProtocol') && $('setAiProtocol').value) || 'openai',
            baseUrl: ($('setAiBaseUrl') && $('setAiBaseUrl').value.trim()) || '',
            model: ($('setAiModel') && $('setAiModel').value.trim()) || '',
            apiKey: ($('setAiKey') && $('setAiKey').value.trim()) || '',
            reasoningEffort: ($('setAiEffort') && $('setAiEffort').value) || 'high'
          }
        };
        saveSettings(patch, 'AI 配置已保存').then(function (d) {
          if (d && d.ok) {
            markAiSavedSnapshot();
            if (st) { st.className = 'set-hint is-ok'; st.textContent = '✓ AI 配置已保存'; }
            syncCxAutoQuizSubjHint();
            return;
          }
          var errMsg = (d && d.error) || 'AI 配置未能保存';
          // 模型不在「已知支持思考」的白名单里：后端返回 needConfirm，
          // 弹一次确认，用户认可后带 forceThinking 重发。
          if (d && d.needConfirm) {
            confirmSheet('模型不在已知支持列表', errMsg + '\n\n仍要保存吗？').then(function (ok) {
              if (!ok) { return; }
              patch.forceThinking = true;
              saveSettings(patch, 'AI 配置已保存').then(function (d2) {
                if (st && d2 && d2.ok) {
                  markAiSavedSnapshot();
                  st.className = 'set-hint is-ok';
                  st.textContent = '✓ AI 配置已保存（已跳过模型校验）';
                  syncCxAutoQuizSubjHint();
                }
              });
            });
            return;
          }
          if (st) { st.className = 'set-hint is-err'; st.textContent = '× ' + errMsg; }
        });
      });
    }
    if ($('setAiTest') && !$('setAiTest').dataset.wired) {
      $('setAiTest').dataset.wired = '1';
      $('setAiTest').addEventListener('click', function () {
        var btn = $('setAiTest');
        var st = $('setAiStatus');
        btn.disabled = true;
        btn.textContent = '测试中…';
        if (st) { st.className = 'set-hint'; st.textContent = '正在测试接口连通性与看图能力…'; }
        api('/api/ai/test', {
          protocol: ($('setAiProtocol') && $('setAiProtocol').value) || 'openai',
          baseUrl: ($('setAiBaseUrl') && $('setAiBaseUrl').value.trim()) || '',
          model: ($('setAiModel') && $('setAiModel').value.trim()) || '',
          apiKey: ($('setAiKey') && $('setAiKey').value.trim()) || '',
          reasoningEffort: ($('setAiEffort') && $('setAiEffort').value) || 'high'
        }).then(function (d) {
          btn.disabled = false;
          btn.textContent = '测试连通';
          if (d && d.ok) {
            if (d.vision === true) {
              if (st) { st.className = 'set-hint is-ok'; st.textContent = '✓ 连接正常 · 支持看图（模型：' + (d.model || '') + '，可识别公式/题图）'; }
              toast('AI 连接正常，支持看图', 'ok');
            } else if (d.vision === false) {
              if (st) { st.className = 'set-hint is-err'; st.textContent = '✓ 文本连通正常 · ⚠ 不支持看图（模型：' + (d.model || '') + '，遇公式/图片题会暂停自动提交并提醒）'; }
              toast('文本连通正常，但当前模型不支持看图', 'err');
            } else {
              var extra = d.visionNote ? ('；' + d.visionNote) : '';
              if (st) { st.className = 'set-hint is-ok'; st.textContent = '✓ 连接正常（模型：' + (d.model || '') + '，回复：' + (d.reply || 'ok') + extra + '）'; }
              toast('AI 接口连接正常', 'ok');
            }
          } else {
            var tcErr = (d && d.error) || '连接失败';
            if (d && d.hint) { tcErr += '（' + d.hint + '）'; }
            if (st) { st.className = 'set-hint is-err'; st.textContent = '× ' + tcErr; }
          }
        });
      });
    }

    // 配置备份与迁移（电脑 ⇄ 手机）
    function setCfgMsg(msg, cls) {
      var el = $('setCfgStatus');
      if (!el) { return; }
      el.className = 'set-hint' + (cls ? (' ' + cls) : '');
      el.textContent = msg;
    }
    function applyImportedCfgText(text) {
      var parsed;
      try {
        parsed = JSON.parse(String(text || '').trim());
      } catch (err) {
        setCfgMsg('× JSON 格式有误：' + (err && err.message || '无法解析'), 'is-err');
        return;
      }
      setCfgMsg('正在导入配置…', '');
      api('/api/settings/import', parsed).then(function (d) {
        if (!d || !d.ok) {
          setCfgMsg('× ' + ((d && d.error) || '导入失败'), 'is-err');
          return;
        }
        fillSettings(d.settings || {});
        setCfgMsg('✓ 配置已导入并生效（脱敏备份不会覆盖本机已填密钥）', 'is-ok');
        toast('配置已导入', 'ok');
      });
    }
    if ($('btnCfgExportCopy') && !$('btnCfgExportCopy').dataset.wired) {
      $('btnCfgExportCopy').dataset.wired = '1';
      $('btnCfgExportCopy').addEventListener('click', function () {
        var inc = ($('setCfgIncludeSecrets') && $('setCfgIncludeSecrets').checked) ? '1' : '0';
        setCfgMsg('正在生成配置…', '');
        api('/api/settings/export?secrets=' + inc).then(function (d) {
          if (!d || !d.ok) { setCfgMsg('× 导出失败', 'is-err'); return; }
          var text = JSON.stringify(d, null, 2);
          if ($('setCfgJson')) { $('setCfgJson').value = text; }
          var copied = false;
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(function () {
              setCfgMsg('✓ 配置 JSON 已复制到剪贴板', 'is-ok');
              toast('配置已复制', 'ok');
            }, function () {
              setCfgMsg('已填入上方文本框，请全选复制', 'is-ok');
            });
            return;
          }
          if ($('setCfgJson')) {
            $('setCfgJson').select();
            try { copied = document.execCommand('copy'); } catch (e) { copied = false; }
          }
          setCfgMsg(copied ? '✓ 配置 JSON 已复制到剪贴板' : '已填入上方文本框，请全选复制', 'is-ok');
          if (copied) { toast('配置已复制', 'ok'); }
        });
      });
    }
    if ($('btnCfgExportFile') && !$('btnCfgExportFile').dataset.wired) {
      $('btnCfgExportFile').dataset.wired = '1';
      $('btnCfgExportFile').addEventListener('click', function () {
        var inc = ($('setCfgIncludeSecrets') && $('setCfgIncludeSecrets').checked) ? '1' : '0';
        api('/api/settings/export?secrets=' + inc).then(function (d) {
          if (!d || !d.ok) { setCfgMsg('× 导出失败', 'is-err'); return; }
          var text = JSON.stringify(d, null, 2);
          if ($('setCfgJson')) { $('setCfgJson').value = text; }
          try {
            var blob = new Blob([text], { type: 'application/json' });
            var url = URL.createObjectURL(blob);
            var a = document.createElement('a');
            a.href = url;
            a.download = 'hfutone-settings.json';
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
            setCfgMsg('✓ 已导出 hfutone-settings.json（同时已填入上方文本框）', 'is-ok');
          } catch (e) {
            setCfgMsg('已填入上方文本框，可直接复制保存', 'is-ok');
          }
        });
      });
    }
    if ($('btnCfgImportFile') && $('setCfgFile') && !$('btnCfgImportFile').dataset.wired) {
      $('btnCfgImportFile').dataset.wired = '1';
      $('btnCfgImportFile').addEventListener('click', function () {
        $('setCfgFile').value = '';
        $('setCfgFile').click();
      });
      $('setCfgFile').addEventListener('change', function () {
        var f = this.files && this.files[0];
        if (!f) { return; }
        var reader = new FileReader();
        reader.onload = function () {
          if ($('setCfgJson')) { $('setCfgJson').value = String(reader.result || ''); }
          applyImportedCfgText(reader.result);
        };
        reader.readAsText(f, 'utf-8');
      });
    }
    if ($('btnCfgImportPaste') && !$('btnCfgImportPaste').dataset.wired) {
      $('btnCfgImportPaste').dataset.wired = '1';
      $('btnCfgImportPaste').addEventListener('click', function () {
        applyImportedCfgText($('setCfgJson') ? $('setCfgJson').value : '');
      });
    }

    // 腾讯地图：key / 搜索城市 / 主次地点 / 已记忆的课程位置
    cxLocations = (s.cx || {}).locations || [];
    if ($('setCxMapKey')) { $('setCxMapKey').value = cxcfg.mapKey || ''; }
    updatePlaceDist(cxcfg);
    renderLocationMemory(cxcfg.locationMemory || {});
    refreshSetOverview();
  }

  var cachedCourseOpts = null;

  function syncCoursePickLabel(loading) {
    var hidden = $('setRuleCourse');
    var label = $('setRuleCourseLabel');
    var btn = $('setRuleCourseBtn');
    if (!label) { return; }
    var pickedName = (hidden && hidden.value && hidden.dataset && hidden.dataset.name) || (hidden && hidden.value) || '';
    if (pickedName) {
      label.textContent = pickedName;
      if (btn) { btn.classList.add('has-val'); }
      return;
    }
    if (btn) { btn.classList.remove('has-val'); }
    if (loading) {
      label.textContent = '加载课程列表中…';
    } else if (cachedCourseOpts && cachedCourseOpts.length) {
      label.textContent = '选择要定制策略的课程…';
    } else if (cachedCourseOpts) {
      label.textContent = '请先登录学习通以加载课程';
    } else {
      label.textContent = '选择要定制策略的课程…';
    }
  }

  /* 课程选择器：原生 <select> 在安卓 WebView 展开时是系统弹窗，又长又丑且
     无法改样式。这里改成自定义底部弹层：搜索框 + 紧凑单行列表。 */
  function loadCourseOptions() {
    if (!$('ruleCourseList')) { return; }
    if (cachedCourseOpts && cachedCourseOpts.length) {
      syncCoursePickLabel(false);
      renderCoursePicker();
      return;
    }
    syncCoursePickLabel(true);
    fetch('/api/cx/courses?force=1', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        cachedCourseOpts = (d && d.ok && d.courses) ? d.courses : [];
        syncCoursePickLabel(false);
        renderCoursePicker();
      })
      .catch(function () {
        cachedCourseOpts = cachedCourseOpts || [];
        syncCoursePickLabel(false);
        renderCoursePicker();
      });
  }

  function renderCoursePicker() {
    var list = $('ruleCourseList');
    if (!list) { return; }
    while (list.firstChild) { list.removeChild(list.firstChild); }
    var q = ($('ruleCourseSearch') && $('ruleCourseSearch').value || '').trim().toLowerCase();
    var rows = (cachedCourseOpts || []).filter(function (c) {
      if (!q) { return true; }
      return String(c.name || '').toLowerCase().indexOf(q) >= 0
        || String(c.teacher || '').toLowerCase().indexOf(q) >= 0;
    });
    if (!rows.length) {
      var empty = document.createElement('p');
      empty.className = 'rule-picker-empty';
      empty.textContent = (cachedCourseOpts && cachedCourseOpts.length)
        ? '没有匹配的课程' : '请先登录学习通以加载课程';
      list.appendChild(empty);
      return;
    }
    var cur = ($('setRuleCourse') && $('setRuleCourse').value) || '';
    var srcLabel = { ykt: '雨课堂', jw: '教务课表' };
    rows.forEach(function (c) {
      var isOn = String(c.courseId) === String(cur);
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'rule-pick-row' + (isOn ? ' is-on' : '');
      btn.setAttribute('role', 'option');
      btn.setAttribute('aria-selected', isOn ? 'true' : 'false');
      btn.dataset.cid = String(c.courseId || '');
      btn.dataset.name = String(c.name || '');

      var main = document.createElement('span');
      main.className = 'rule-pick-main';
      var name = document.createElement('span');
      name.className = 'rule-pick-name';
      name.textContent = c.name || c.courseId;
      main.appendChild(name);
      if (c.teacher) {
        var tea = document.createElement('span');
        tea.className = 'rule-pick-teacher';
        tea.textContent = c.teacher;
        main.appendChild(tea);
      }
      btn.appendChild(main);

      if (c.from && srcLabel[c.from]) {
        var srcTag = document.createElement('em');
        srcTag.className = 'rule-pick-tag is-src';
        srcTag.textContent = srcLabel[c.from];
        btn.appendChild(srcTag);
      }
      if (c.inactive) {
        var tag = document.createElement('em');
        tag.className = 'rule-pick-tag';
        tag.textContent = '未激活';
        btn.appendChild(tag);
      }
      if (isOn) {
        var chk = document.createElement('span');
        chk.className = 'rule-pick-check';
        chk.setAttribute('aria-hidden', 'true');
        chk.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"></polyline></svg>';
        btn.appendChild(chk);
      }
      list.appendChild(btn);
    });
  }

  function wireCoursePicker() {
    var openBtn = $('setRuleCourseBtn');
    var bd = $('ruleCourseBackdrop');
    if (openBtn && !openBtn.dataset.wired) {
      openBtn.dataset.wired = '1';
      openBtn.addEventListener('click', function () {
        loadCourseOptions();
        if (bd) { bd.classList.add('open'); }
        var sInput = $('ruleCourseSearch');
        if (sInput) { sInput.value = ''; setTimeout(function () { sInput.focus(); }, 60); }
        var list = $('ruleCourseList');
        if (list && window.HFUTMotion && typeof window.HFUTMotion.cascade === 'function') {
          window.HFUTMotion.cascade(list, '.rule-pick-row');
        }
      });
    }
    if (bd && !bd.dataset.wired) {
      bd.dataset.wired = '1';
      bd.addEventListener('click', function (e) {
        if (e.target === bd) { bd.classList.remove('open'); }
      });
    }
    var closeBtn = $('ruleCourseClose');
    if (closeBtn && !closeBtn.dataset.wired) {
      closeBtn.dataset.wired = '1';
      closeBtn.addEventListener('click', function () {
        if (bd) { bd.classList.remove('open'); }
      });
    }
    var search = $('ruleCourseSearch');
    if (search && !search.dataset.wired) {
      search.dataset.wired = '1';
      search.addEventListener('input', renderCoursePicker);
    }
    var list = $('ruleCourseList');
    if (list && !list.dataset.wired) {
      list.dataset.wired = '1';
      list.addEventListener('click', function (e) {
        var row = e.target.closest ? e.target.closest('.rule-pick-row') : null;
        if (!row) { return; }
        var hidden = $('setRuleCourse');
        if (hidden) {
          hidden.value = row.dataset.cid || '';
          hidden.dataset.name = row.dataset.name || '';
        }
        syncCoursePickLabel(false);
        if (bd) { bd.classList.remove('open'); }
        renderCoursePicker();
      });
    }
  }

  function renderCourseRules(rules) {
    var box = $('setRuleList');
    var countEl = $('setCourseRuleCount');
    var fold = $('setCourseRuleFold');
    var modeSel = $('setRuleMode');
    var delaySel = $('setRuleDelay');
    var saveBtn = $('setRuleSave');
    var courseSel = $('setRuleCourse');

    if (fold && !fold.dataset.wired) {
      fold.dataset.wired = '1';
      fold.addEventListener('toggle', function () {
        if (fold.open) { loadCourseOptions(); }
      });
    }
    wireCoursePicker();
    if (modeSel && delaySel && !modeSel.dataset.wired) {
      modeSel.dataset.wired = '1';
      var syncDelay = function () { delaySel.hidden = (modeSel.value !== 'delay'); };
      modeSel.addEventListener('change', syncDelay);
      syncDelay();
    }
    if (saveBtn && !saveBtn.dataset.wired) {
      saveBtn.dataset.wired = '1';
      saveBtn.addEventListener('click', function () {
        var cid = courseSel ? courseSel.value : '';
        if (!cid) { toast('先选择一门课程', 'warn'); return; }
        var cname = (courseSel && courseSel.dataset && courseSel.dataset.name) || cid;
        var mode = modeSel ? modeSel.value : 'instant';
        var dsec = (mode === 'delay' && delaySel) ? Number(delaySel.value || 180) : 0;
        if (mode === 'instant') {
          saveSettings({ autoSign: { courseRulesDelete: [cid] } }, '已恢复该课默认（立即自动签）');
        } else {
          var patch = {};
          patch[cid] = { mode: mode, delaySec: dsec, courseName: cname };
          saveSettings({ autoSign: { courseRules: patch } }, '已保存课程策略：' + cname);
        }
      });
    }

    var keys = Object.keys(rules || {}).filter(function (k) {
      return rules[k] && rules[k].mode && rules[k].mode !== 'instant';
    });
    if (countEl) {
      countEl.textContent = keys.length ? ('已定制 ' + keys.length + ' 门') : '默认全立即签';
      countEl.classList.toggle('is-ok', keys.length > 0);
    }
    if (!box) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    if (!keys.length) {
      var empty = document.createElement('p');
      empty.className = 'set-hint';
      empty.style.padding = '0';
      empty.textContent = '当前所有课程均按「立即自动签」执行。';
      box.appendChild(empty);
      return;
    }
    keys.forEach(function (cid) {
      var r = rules[cid] || {};
      var row = document.createElement('div');
      row.className = 'loc-mem-row';
      var info = document.createElement('div');
      info.className = 'loc-mem-info';
      var b = document.createElement('b');
      b.textContent = r.courseName || ('课程 ' + cid);
      var em = document.createElement('em');
      if (r.mode === 'manual') {
        em.textContent = '仅提醒（手动签到）';
      } else {
        var mins = Math.round((Number(r.delaySec) || 60) / 60);
        em.textContent = '延迟约 ' + (mins >= 1 ? (mins + ' 分钟') : (r.delaySec + ' 秒')) + '后自动签';
      }
      info.appendChild(b);
      info.appendChild(em);

      var del = document.createElement('button');
      del.type = 'button';
      del.className = 'loc-mem-del';
      del.textContent = '恢复默认';
      del.addEventListener('click', function () {
        saveSettings({ autoSign: { courseRulesDelete: [cid] } }, '已恢复默认（立即自动签）');
      });
      row.appendChild(info);
      row.appendChild(del);
      box.appendChild(row);
    });
  }

  function renderLocationMemory(mem) {
    var box = $('setCxMemList');
    var clearBtn = $('setCxMemClear');
    var countEl = $('setCxMemCount');
    if (!box) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var keys = Object.keys(mem || {});
    if (countEl) {
      countEl.textContent = keys.length ? ('已记 ' + keys.length + ' 门') : '暂无';
      countEl.classList.toggle('is-ok', keys.length > 0);
    }
    if (clearBtn) {
      clearBtn.hidden = !keys.length;
      if (!clearBtn.dataset.wired) {
        clearBtn.dataset.wired = '1';
        clearBtn.addEventListener('click', function () {
          saveSettings({ cx: { locationMemoryDelete: '__all__' } }, '已清空所有课程位置记忆');
          renderLocationMemory({});
        });
      }
    }
    if (!keys.length) {
      var empty = document.createElement('p');
      empty.className = 'set-hint';
      empty.textContent = '暂无已记忆的课程位置。';
      box.appendChild(empty);
      return;
    }
    keys.forEach(function (k) {
      var v = mem[k] || {};
      var row = document.createElement('div');
      row.className = 'loc-mem-row';

      var info = document.createElement('div');
      info.className = 'loc-mem-info';
      var title = document.createElement('b');
      title.textContent = v.courseName || ('课程 ' + k);
      var sub = document.createElement('em');
      var coords = (v.lat != null && v.lng != null)
        ? (Number(v.lat).toFixed(4) + ', ' + Number(v.lng).toFixed(4)) : '';
      var bits = [];
      if (v.address) { bits.push(v.address); }
      if (coords) { bits.push(coords); }
      if (v.at) { bits.push(v.at); }
      sub.textContent = bits.join(' · ') || '已保存坐标';
      info.appendChild(title);
      info.appendChild(sub);

      var del = document.createElement('button');
      del.type = 'button';
      del.className = 'loc-mem-del';
      del.textContent = '删除';
      del.addEventListener('click', function () {
        saveSettings({ cx: { locationMemoryDelete: [k] } }, '已删除该课程位置记忆');
        var next = {};
        Object.keys(mem).forEach(function (kk) { if (kk !== k) { next[kk] = mem[kk]; } });
        renderLocationMemory(next);
      });

      row.appendChild(info);
      row.appendChild(del);
      box.appendChild(row);
    });
  }

  function placeById(cx, id) {
    var locs = (cx && cx.locations) || [];
    for (var i = 0; i < locs.length; i++) {
      if (locs[i].id === id) { return locs[i]; }
    }
    return null;
  }

  function havKm(a, b) {
    if (!a || !b) { return null; }
    var r = 6371;
    var dLat = (Number(b.lat) - Number(a.lat)) * Math.PI / 180;
    var dLng = (Number(b.lng) - Number(a.lng)) * Math.PI / 180;
    var la1 = Number(a.lat) * Math.PI / 180;
    var la2 = Number(b.lat) * Math.PI / 180;
    var h = Math.sin(dLat / 2) * Math.sin(dLat / 2)
          + Math.cos(la1) * Math.cos(la2) * Math.sin(dLng / 2) * Math.sin(dLng / 2);
    return 2 * r * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  function updatePlaceDist(cx) {
    var el = $('setCxPlaceDist');
    if (!el) { return; }
    var a = placeById(cx, cx.primaryId);
    var b = placeById(cx, cx.secondaryId);
    var bits = ['主地点：' + (a ? a.name : '—'), '次地点：' + (b ? b.name : '—')];
    if (a && b) {
      var km = havKm(a, b);
      bits.push('相距 ' + km.toFixed(1) + ' 公里'
        + (km < 10 ? '（太近了，建议换一个更远的）' : ''));
    }
    el.textContent = bits.join(' · ');
  }

  function loadSettings() {
    return api('/api/settings').then(function (d) {
      if (d && d.settings) { fillSettings(d.settings); }
    });
  }

  function saveSettings(patch, note) {
    return api('/api/settings', patch).then(function (d) {
      if (d && d.ok) {
        fillSettings(d.settings);
        if (window.cxApplySettings) { window.cxApplySettings(d.settings); }
        if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
        $('settingsMsg').textContent = note || '';
        setTimeout(function () { $('settingsMsg').textContent = ''; }, 1600);
      } else {
        var errMsg = (d && d.error) || '没能写入配置';
        $('settingsMsg').textContent = errMsg;
        toast(errMsg, 'warn');
      }
      return d || { ok: false };
    });
  }

  var faceMetaCache = '';

  function refreshFaceSetting() {
    fetch('/api/cx/face')
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var saved = !!(d && d.saved);
        var img = $('setCxFaceImg');
        var none = $('setCxFaceNone');
        var viewBtn = $('setCxFaceView');
        var statusEl = $('setCxFaceStatus');
        var metaEl = $('setCxFaceMeta');
        var zoomBtn = $('setCxFaceZoom');
        var clearBtn = $('setCxFaceClear');
        if (window.HFUTCx && window.HFUTCx.setLocalFace) {
          window.HFUTCx.setLocalFace(saved);
        }
        if (saved) {
          var kb = Math.max(1, Math.round((d.size || 0) / 1024));
          faceMetaCache = '本机私有目录 .config/cx-face.jpg · ' + kb + ' KB'
            + (d.updatedAt ? (' · ' + d.updatedAt + ' 更新') : '');
          var srcUrl = '/api/cx/face?img=1&t=' + Date.now();
          if (img) { img.src = srcUrl; img.hidden = false; }
          if (none) { none.hidden = true; }
          if (viewBtn) { viewBtn.classList.add('has-img'); }
          if (statusEl) { statusEl.textContent = '已保存本机人脸底图'; }
          if (metaEl) { metaEl.textContent = faceMetaCache; }
          if (zoomBtn) { zoomBtn.hidden = false; }
          if (clearBtn) { clearBtn.hidden = false; }
          if ($('setCxFaceSub')) {
            $('setCxFaceSub').textContent = '已存底图 · ' + kb + ' KB';
            $('setCxFaceSub').classList.add('is-ok');
          }
        } else {
          faceMetaCache = '';
          if (img) { img.removeAttribute('src'); img.hidden = true; }
          if (none) { none.hidden = false; }
          if (viewBtn) { viewBtn.classList.remove('has-img'); }
          if (statusEl) { statusEl.textContent = '未保存本机人脸底图'; }
          if (metaEl) { metaEl.textContent = '刷脸签到时勾选「存为本机底图」，或直接点下方按钮上传/拍照保存'; }
          if (zoomBtn) { zoomBtn.hidden = true; }
          if (clearBtn) { clearBtn.hidden = true; }
          if ($('setCxFaceSub')) {
            $('setCxFaceSub').textContent = '未保存';
            $('setCxFaceSub').classList.remove('is-ok');
          }
        }
      })
      .catch(function () {});
  }

  function openFaceZoom() {
    var img = $('setCxFaceImg');
    if (!img || img.hidden || !img.src) { return; }
    var zb = $('cxFaceZoomBackdrop');
    var zi = $('cxFaceZoomImg');
    var zm = $('cxFaceZoomMeta');
    if (!zb || !zi) { return; }
    zi.src = '/api/cx/face?img=1&t=' + Date.now();
    if (zm) { zm.textContent = faceMetaCache || '仅保存在本机 .config/cx-face.jpg'; }
    zb.classList.add('open');
  }

  var aiSavedSnapshot = null;

  function readAiFormSnapshot() {
    return JSON.stringify({
      provider: ($('setAiProvider') && $('setAiProvider').value) || 'deepseek',
      protocol: ($('setAiProtocol') && $('setAiProtocol').value) || 'openai',
      baseUrl: ($('setAiBaseUrl') && $('setAiBaseUrl').value.trim()) || '',
      model: ($('setAiModel') && $('setAiModel').value.trim()) || '',
      apiKey: ($('setAiKey') && $('setAiKey').value.trim()) || '',
      reasoningEffort: ($('setAiEffort') && $('setAiEffort').value) || 'high'
    });
  }

  function markAiSavedSnapshot() {
    aiSavedSnapshot = readAiFormSnapshot();
    syncAiDirtyHint();
  }

  function isAiDirty() {
    return aiSavedSnapshot !== null && readAiFormSnapshot() !== aiSavedSnapshot;
  }

  function syncAiDirtyHint() {
    var st = $('setAiStatus');
    if (!st) { return; }
    if (isAiDirty()) {
      st.className = 'set-hint is-warn';
      st.textContent = '有未保存的改动，请点击「保存 AI 配置」生效';
    } else if (st.classList && st.classList.contains('is-warn')) {
      st.className = 'set-hint';
      st.textContent = '';
    }
  }

  function openSettings() {
    loadSettings();
    refreshFaceSetting();
    refreshAndroidPerms();
    backdrop.classList.add('open');
    // 有未装的新版就落到「通用」档——「关于与更新」在那儿，别让人自己翻
    if (window.__updatePending) {
      var tab = document.querySelector('.set-tab[data-pane="misc"]');
      if (tab && !tab.classList.contains('is-on')) { tab.click(); }
    }
    setTimeout(function () {
      var activeTab = document.querySelector('#settingsBackdrop .set-tab.is-on');
      if (activeTab && activeTab.focus) { try { activeTab.focus(); } catch (e) {} }
    }, 30);
  }

  function closeSettings(force) {
    if (!backdrop) { return; }
    if (!force && backdrop.classList.contains('open') && isAiDirty()) {
      confirmSheet(
        'AI 配置尚未保存',
        '你修改了 AI 接口配置，但还没有点击「保存 AI 配置」。直接关闭将放弃这些修改，确认离开吗？'
      ).then(function (ok) {
        if (ok) {
          aiSavedSnapshot = null;
          syncAiDirtyHint();
          backdrop.classList.remove('open');
          return;
        }
        // 留在设置里并跳到 AI 配置区，方便用户直接点保存
        if (typeof window.HFUTSetNav === 'function') {
          window.HFUTSetNav('ai', 'setAiGroup');
        } else {
          var tab = document.querySelector('.set-tab[data-pane="ai"]');
          if (tab && !tab.classList.contains('is-on')) { tab.click(); }
          var grp = $('setAiGroup');
          if (grp) { grp.open = true; }
        }
      });
      return;
    }
    if (force) {
      aiSavedSnapshot = null;
      syncAiDirtyHint();
    }
    backdrop.classList.remove('open');
  }

  if (backdrop) {
    backdrop.addEventListener('click', function (e) {
      if (e.target === backdrop) { closeSettings(false); }
    });
    $('settingsDone').addEventListener('click', function () { closeSettings(false); });

    var replayObBtn = $('androidReplayOnboardingBtn');
    if (replayObBtn && !replayObBtn.dataset.wired) {
      replayObBtn.dataset.wired = '1';
      replayObBtn.addEventListener('click', function () {
        closeSettings(true);
        if (window.HFUTOnboarding && typeof window.HFUTOnboarding.open === 'function') {
          window.HFUTOnboarding.open(true);
        }
      });
    }

    // 关于与更新：先显示随包发布的版本，再按需检查
    (function wireUpdate() {
      var ver = $('updateCurrent');
      var line = $('updateLine');
      var btn = $('btnCheckUpdate');
      if (!ver || !btn) { return; }

      fetch('/version.json').then(function (r) { return r.json(); }).then(function (d) {
        if (d && d.version) { ver.textContent = 'HFUTone ' + d.version; }
      }).catch(function () { /* 读不到就保持占位 */ });

      btn.addEventListener('click', function () {
        btn.disabled = true;
        line.className = 'update-line';
        line.textContent = '检查中…';
        var runCheck = window.HFUTUpdate
          ? window.HFUTUpdate.check(true, true)
          : fetch('/api/update/check?force=1').then(function (r) { return r.json(); });
        runCheck.then(function (d) {
          btn.disabled = false;
          if (!d || !d.ok) {
            line.textContent = '检查失败，稍后再试';
            return;
          }
          if (!window.HFUTUpdate) {
            line.textContent = d.hasNew ? ('v' + d.latest + ' 可用') : '已是最新';
          }
        }, function () {
          btn.disabled = false;
          line.textContent = '检查失败，稍后再试';
        });
      });
    })();

    // 诊断导出：一点就把报告落到 Downloads（安卓落到应用外部私有目录），
    // 路径直接显示出来——用户把这条路径的文件发过来就够了。
    (function wireDiag() {
      if (wireDiag.done) { return; }
      wireDiag.done = true;
      var btn = $('btnExportDiag');
      var line = $('diagLine');
      var bd = $('diagBackdrop');
      var pre = $('diagText');
      if (!btn || !bd || !pre) { return; }

      btn.addEventListener('click', function () {
        btn.disabled = true;
        if (line) { line.className = 'update-line'; line.textContent = '生成中…'; }
        var secs = [];
        var box = $('diagSections');
        if (box) {
          var cbs = box.querySelectorAll('input[data-sec]');
          for (var i = 0; i < cbs.length; i++) {
            if (cbs[i].checked) { secs.push(cbs[i].getAttribute('data-sec')); }
          }
        }
        var url = '/api/diag/text';
        // 一段都没勾就给 header（至少带版本平台），别退回成全量
        url += '?sections=' + encodeURIComponent(secs.length ? secs.join(',') : 'header');
        fetch(url).then(function (r) { return r.json(); })
          .then(function (d) {
            btn.disabled = false;
            if (!d || !d.ok) {
              if (line) { line.textContent = (d && d.error) || '生成失败'; }
              toast((d && d.error) || '生成失败');
              return;
            }
            pre.textContent = d.text || '';
            if (line) { line.textContent = ''; }
            bd.classList.add('open');
          }, function () {
            btn.disabled = false;
            if (line) { line.textContent = '生成失败（本地服务没响应）'; }
          });
      });

      if ($('diagClose')) {
        $('diagClose').onclick = function () { bd.classList.remove('open'); };
      }
      if ($('diagCopy')) {
        $('diagCopy').onclick = function () {
          var text = pre.textContent || '';
          var done = function () { toast('已复制'); };
          var fallback = function () {
            try {
              var range = document.createRange();
              range.selectNodeContents(pre);
              var sel = window.getSelection();
              sel.removeAllRanges();
              sel.addRange(range);
              document.execCommand('copy');
              done();
            } catch (e) {
              toast('复制失败：长按选中后手动复制');
            }
          };
          if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(text).then(done, fallback);
          } else {
            fallback();
          }
        };
      }
    })();

    // 设置分档：自动化 / 账号地点 / AI 与提醒 / 通用（桌面与安卓统一 4 档）
    var setTabs = document.querySelectorAll('.set-tab');
    Array.prototype.forEach.call(setTabs, function (btn) {
      btn.addEventListener('click', function () {
        var want = btn.getAttribute('data-pane');
        Array.prototype.forEach.call(setTabs, function (b) {
          var on = b.getAttribute('data-pane') === want;
          b.classList.toggle('is-on', on);
          b.setAttribute('aria-selected', on ? 'true' : 'false');
        });
        Array.prototype.forEach.call(document.querySelectorAll('.set-pane'), function (p) {
          p.hidden = p.getAttribute('data-pane') !== want;
        });
        var grid = backdrop.querySelector('.set-grid');
        if (grid) { grid.scrollTop = 0; }
      });
    });
    // 顶部全局状态胶囊 & 跨页快捷入口点击直达
    var jumpBtns = backdrop.querySelectorAll('[data-set-jump]');
    Array.prototype.forEach.call(jumpBtns, function (jb) {
      jb.addEventListener('click', function () {
        navigateSetting(jb.getAttribute('data-set-jump'), jb.getAttribute('data-set-focus'));
      });
    });

    $('setAutoPlay').addEventListener('change', function () {
      saveSettings({ autoPlay: this.checked },
        this.checked ? '已开启自动推流' : '已关闭自动推流');
    });
    $('setTeacher').addEventListener('change', function () {
      saveSettings({ streams: { teacher: this.checked } },
        this.checked ? '老师流：开' : '老师流：关');
    });
    $('setStudent').addEventListener('change', function () {
      saveSettings({ streams: { student: this.checked } },
        this.checked ? '学生流：开' : '学生流：关');
    });
    if ($('setPpt')) {
      $('setPpt').addEventListener('change', function () {
        var on = this.checked;
        saveSettings({ streams: { ppt: on } },
          on ? 'PPT 也开独立窗口：开（下一轮自动补开）' : 'PPT 独立窗口：关');
      });
    }

    // 雨课堂签到通道：三选一，点完立刻存
    ['both', 'scan', 'app'].forEach(function (m) {
      var el = $('setSign' + m.charAt(0).toUpperCase() + m.slice(1));
      if (!el) { return; }
      el.addEventListener('change', function () {
        if (!this.checked) { return; }
        var label = { both: '两条都试', scan: '只走扫码', app: '只走 App 头' }[m];
        saveSettings({ ykt: { signMode: m } }, '雨课堂签到：' + label);
      });
    });

    if ($('setYktAutoSign')) {
      $('setYktAutoSign').addEventListener('change', function () {
        syncSubSwitches();
        refreshSetOverview();
        saveSettings({ ykt: { autoSign: this.checked } },
          this.checked ? '已开启雨课堂自动签到' : '已关闭雨课堂自动签到');
      });
    }
    if ($('setYktQrAutoSign')) {
      $('setYktQrAutoSign').addEventListener('change', function () {
        saveSettings({ ykt: { qrAutoSign: this.checked } },
          this.checked ? '已开启动态码自动签到（截到码直接提交）'
                       : '已关闭动态码自动签到（只放大二维码给你扫）');
      });
    }
    if ($('setYktScanFreeFirst')) {
      $('setYktScanFreeFirst').addEventListener('change', function () {
        saveSettings({ ykt: { scanFreeFirst: this.checked } },
          this.checked ? '已开启免扫码签到（实验性）：签到时优先尝试免扫码通道'
                       : '已关闭免扫码签到（实验性）');
      });
    }
    if ($('setYktAiAuto')) {
      $('setYktAiAuto').addEventListener('change', function () {
        syncUnlimitedRow();
        saveSettings({ ykt: { aiAutoAnswer: this.checked } },
          this.checked ? '已开启雨课堂 AI 自动作答（按时限自动提交，至少留 30 秒）' : '已关闭雨课堂 AI 自动作答');
      });
    }
    if ($('setYktUnlimitedMode') && !$('setYktUnlimitedMode').dataset.wired) {
      $('setYktUnlimitedMode').dataset.wired = '1';
      $('setYktUnlimitedMode').addEventListener('change', function () {
        syncUnlimitedRow();
        saveSettings({ ykt: { unlimitedMode: this.value } },
          this.value === 'notice' ? '不限时题：仅提醒'
            : (this.value === 'delay' ? '不限时题：发题后按设定分钟数提交'
              : '不限时题：由 AI 估算完成时间后提交'));
      });
    }
    if ($('setYktUnlimitedDelay') && !$('setYktUnlimitedDelay').dataset.wired) {
      $('setYktUnlimitedDelay').dataset.wired = '1';
      $('setYktUnlimitedDelay').addEventListener('change', function () {
        var v = parseInt(this.value, 10) || 5;
        v = Math.max(1, Math.min(180, v));
        this.value = v;
        saveSettings({ ykt: { unlimitedDelayMin: v } }, '已设置不限时题等待 ' + v + ' 分钟');
      });
    }
    if ($('setCxAutoSign')) {
      $('setCxAutoSign').addEventListener('change', function () {
        var on = this.checked;
        syncSubSwitches();
        refreshSetOverview();
        saveSettings({ cx: { autoSign: on } },
          on ? '已开启学习通自动签到（IM 秒签 + 低频兜底）' : '已关闭学习通自动签到');
        if (on && window.HFUToneIM) {
          try { window.HFUToneIM.connect(false); } catch (e) { /* 忽略 */ }
        }
      });
    }
    if ($('setCxAutoLiveQr')) {
      $('setCxAutoLiveQr').addEventListener('change', function () {
        saveSettings({ cx: { autoLiveQr: this.checked } },
          this.checked ? '已开启学习通直播自动截码' : '已关闭学习通直播自动截码（仅提醒）');
      });
    }

    var autoCfgTimer = null;
    if ($('setAutoPollSec')) {
      $('setAutoPollSec').addEventListener('change', function () {
        var sec = parseInt(this.value, 10);
        if (!isFinite(sec)) { sec = 180; }
        sec = Math.max(60, Math.min(600, sec));
        this.value = String(sec);
        saveSettings({ autoSign: { pollIntervalSec: sec } },
          '低频轮询间隔已设为 ' + sec + ' 秒');
      });
    }
    if ($('setAutoWebhook')) {
      var saveWebhook = function () {
        var u = ($('setAutoWebhook').value || '').trim();
        if (u && !/^https?:\/\//i.test(u)) {
          var m = $('webhookTestMsg');
          if (m) { m.textContent = '地址需以 http:// 或 https:// 开头'; }
          return;
        }
        saveSettings({ autoSign: { webhookUrl: u } },
          u ? 'Webhook 推送地址已保存' : '已清除 Webhook 推送地址');
      };
      $('setAutoWebhook').addEventListener('input', function () {
        if (autoCfgTimer) { clearTimeout(autoCfgTimer); }
        autoCfgTimer = setTimeout(saveWebhook, 600);
      });
      $('setAutoWebhook').addEventListener('change', saveWebhook);
    }
    if ($('btnTestWebhook')) {
      $('btnTestWebhook').addEventListener('click', function () {
        var btn = this;
        var msg = $('webhookTestMsg');
        var u = $('setAutoWebhook') ? $('setAutoWebhook').value.trim() : '';
        btn.disabled = true;
        if (msg) { msg.textContent = '发送中…'; }
        api('/api/autosign/test_webhook', { url: u }).then(function (d) {
          btn.disabled = false;
          if (msg) {
            msg.textContent = (d && d.ok)
              ? ('推送成功（' + (d.detail || 'OK') + '）')
              : ('推送失败：' + ((d && d.detail) || '未知错误'));
          }
        });
      });
    }

    function wireNotifyTestBtn(btnId, mode) {
      var b = $(btnId);
      if (!b || b.dataset.wired) { return; }
      b.dataset.wired = '1';
      b.addEventListener('click', function () {
        var msg = $('notifyTestMsg');
        b.disabled = true;
        if (msg) { msg.textContent = '发送中…'; }
        api('/api/autosign/test_notify', { mode: mode }).then(function (d) {
          b.disabled = false;
          if (d && d.state && window.renderAutoSign) { window.renderAutoSign(d.state); }
          if (window.HFUTAndroid && window.HFUTAndroid.pollNow) {
            try { window.HFUTAndroid.pollNow(); } catch (_) {}
          }
          if (msg) {
            msg.textContent = (d && d.ok)
              ? (mode === 'banner'
                  ? '已发送系统横幅测试（请看通知栏弹出提示）'
                  : '已触发全端通知测试（留意悬浮窗 / 系统横幅 / 桌面托盘）')
              : '测试发送失败';
          }
        });
      });
    }
    wireNotifyTestBtn('btnTestNotifyAll', 'all');
    wireNotifyTestBtn('btnTestNotifyBanner', 'banner');

    // 学习通位置坐标：三个字段一起存，输入停 500ms 再写盘，
    // 免得每敲一个数字就打一次请求
    var locTimer = null;

    /* 坐标防呆。真实踩过的坑：纬度和经度被填成同一个值（31.847218 / 31.847218），
       签到提交后才从上距里看到「距教师指定签到地点 7820504.0 米」——那是 7800 公里。
       填错时宁可当场拒绝写盘，也别让它悄悄生效。 */

    /* 安卓 WebView 里，手指在可滚动容器上抬起时浏览器经常不派发 click
       （判定成滚动），表现就是「按钮点不动、长按却有反应」。这里统一挂
       touchstart/move/end：位移小于 10px 就当点击，并阻止随后的合成 click。 */
    function attachTap(el, fn) {
      if (!el) { return; }
      var sx = 0, sy = 0, moved = false;
      var lastFire = 0;
      // touchend 之后部分 WebView 仍会补一个 click，80ms 内只认一次
      var fire = function () {
        var now = Date.now();
        if (now - lastFire < 80) { return; }
        lastFire = now;
        fn();
      };
      el.addEventListener('touchstart', function (e) {
        var t = e.touches[0];
        if (!t) { return; }
        sx = t.clientX; sy = t.clientY; moved = false;
      }, { passive: true });
      el.addEventListener('touchmove', function (e) {
        var t = e.touches[0];
        if (!t) { return; }
        if (Math.abs(t.clientX - sx) > 10 || Math.abs(t.clientY - sy) > 10) {
          moved = true;
        }
      }, { passive: true });
      el.addEventListener('touchend', function (e) {
        if (moved) { return; }
        e.preventDefault();
        e.stopPropagation();
        fire();
      }, { passive: false });
      el.addEventListener('click', fire);
    }

    var pickedPlace = null;

    function fillPlaceResults(places) {
      var box = $('setCxPlaceResults');
      if (!box || !places) { return; }
      box.innerHTML = '';
      pickedPlace = null;
      places.forEach(function (p, i) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'cx-place-item';
        var title = document.createElement('b');
        title.textContent = p.title || '(无名地点)';
        b.appendChild(title);
        if (p.address) {
          var addr = document.createElement('em');
          addr.textContent = p.address;
          b.appendChild(addr);
        }
        attachTap(b, function () {
          // 点选后把名字写回搜索框，并主动 blur —— 否则安卓会把握焦的
          // 输入框重新拉起来，键盘挡住列表
          var kwEl = $('setCxPlaceKw');
          if (kwEl) {
            kwEl.value = p.title || '';
            try { kwEl.blur(); } catch (e) { /* 老 WebView 没有也正常 */ }
          }
          pickedPlace = { name: p.title || '', address: p.address || '',
                          lat: p.lat, lng: p.lng };
          var items = box.getElementsByClassName('cx-place-item');
          for (var k = 0; k < items.length; k++) {
            items[k].classList.toggle('is-on', items[k] === b);
          }
        });
        box.appendChild(b);
        if (i === 0) {
          // 第一条通常最匹配：默认选中，省一次点击
          pickedPlace = { name: p.title || '', address: p.address || '',
                          lat: p.lat, lng: p.lng };
          b.classList.add('is-on');
        }
      });
      box.hidden = false;
      if ($('setCxPlacePrimary')) { $('setCxPlacePrimary').hidden = false; }
      if ($('setCxPlaceSecondary')) { $('setCxPlaceSecondary').hidden = false; }
    }

    function clearPlaceResults() {
      var box = $('setCxPlaceResults');
      if (box) {
        box.innerHTML = '';
        box.hidden = true;
      }
      pickedPlace = null;
      if ($('setCxPlacePrimary')) { $('setCxPlacePrimary').hidden = true; }
      if ($('setCxPlaceSecondary')) { $('setCxPlaceSecondary').hidden = true; }
    }

    function savePickedPlace(role) {
      if (!pickedPlace) { toast('先搜索并选一个结果', 'warn'); return; }
      var lat = parseFloat(pickedPlace.lat);
      var lng = parseFloat(pickedPlace.lng);
      if (!isFinite(lat) || !isFinite(lng)) { toast('这个结果没有坐标', 'warn'); return; }
      var list = cxLocations.slice();
      var id = 'p' + Date.now().toString(36);
      var savedName = pickedPlace.name || '未命名地点';
      list.push({ id: id, name: savedName,
                  address: pickedPlace.address || '', lat: lat, lng: lng });
      var patch = { locations: list };
      if (role === 'primary') { patch.primaryId = id; } else { patch.secondaryId = id; }
      saveSettings({ cx: patch },
                   '已存为' + (role === 'primary' ? '主' : '次') + '地点：' + savedName);
      clearPlaceResults();
      if ($('setCxPlaceKw')) { $('setCxPlaceKw').value = ''; }
    }

    var placeSearch = $('setCxPlaceSearch');
    if (placeSearch) {
      attachTap(placeSearch, function () {
        var kw = ($('setCxPlaceKw') && $('setCxPlaceKw').value.trim()) || '';
        if (!kw) { toast('先输入地名', 'warn'); return; }
        placeSearch.disabled = true;
        api('/api/cx/place/suggest?kw=' + encodeURIComponent(kw)).then(function (d) {
          placeSearch.disabled = false;
          if (!d || !d.ok) { toast((d && d.error) || '搜索失败', 'warn'); return; }
          if (!d.places || !d.places.length) { toast('没搜到，换个关键词', 'warn'); return; }
          fillPlaceResults(d.places);
        }, function () {
          placeSearch.disabled = false;
          toast('搜索失败（本地服务没响应）', 'warn');
        });
      });
    }
    var placeKw = $('setCxPlaceKw');
    if (placeKw) {
      var kwTimer = null;
      placeKw.addEventListener('input', function () {
        if (kwTimer) { clearTimeout(kwTimer); }
        kwTimer = setTimeout(function () {
          var kw = placeKw.value.trim();
          if (!kw) { clearPlaceResults(); return; }
          if (kw.length < 2) { return; }
          api('/api/cx/place/suggest?kw=' + encodeURIComponent(kw)).then(function (d) {
            if (!d || !d.ok || !d.places || !d.places.length) { return; }
            fillPlaceResults(d.places);
          }, function () { /* 联想失败不打扰 */ });
        }, 350);
      });
    }

    attachTap($('setCxPlacePrimary'), function () { savePickedPlace('primary'); });
    attachTap($('setCxPlaceSecondary'), function () { savePickedPlace('secondary'); });

    var keySave = $('setCxKeySave');
    if (keySave) {
      attachTap(keySave, function () {
        var key = ($('setCxMapKey') && $('setCxMapKey').value.trim()) || '';
        if (!key) { toast('先把 key 填上', 'warn'); return; }
        saveSettings({ cx: { mapKey: key } }, '地图 key 已保存');
      });
    }

    var keyHelp = $('setCxKeyHelp');
    var keyHelpBox = $('setCxKeyHelpBox');
    if (keyHelp && keyHelpBox) {
      keyHelp.addEventListener('click', function () {
        keyHelpBox.hidden = !keyHelpBox.hidden;
      });
    }

    var faceView = $('setCxFaceView');
    var faceZoom = $('setCxFaceZoom');
    var faceCapture = $('setCxFaceCapture');
    var faceClear = $('setCxFaceClear');
    var faceInput = $('setCxFaceInput');
    var zoomBd = $('cxFaceZoomBackdrop');
    var zoomClose = $('cxFaceZoomClose');
    if (faceView) { faceView.addEventListener('click', openFaceZoom); }
    if (faceZoom) { faceZoom.addEventListener('click', openFaceZoom); }
    if (faceCapture) {
      faceCapture.addEventListener('click', function () {
        if (window.HFUTCx && typeof window.HFUTCx.openFaceEnroll === 'function') {
          window.HFUTCx.openFaceEnroll(function () { refreshFaceSetting(); });
        } else if (faceInput) {
          faceInput.click();
        }
      });
    }
    if (zoomClose && zoomBd) {
      zoomClose.addEventListener('click', function () { zoomBd.classList.remove('open'); });
      zoomBd.addEventListener('click', function (e) {
        if (e.target === zoomBd) { zoomBd.classList.remove('open'); }
      });
    }
    if (faceClear) {
      faceClear.addEventListener('click', function () {
        fetch('/api/cx/face', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action: 'clear' })
        }).then(function () {
          toast('已清除本机人脸底图', 'ok');
          refreshFaceSetting();
        }).catch(function () { toast('清除失败', 'warn'); });
      });
    }
    if (faceInput) {
      faceInput.addEventListener('change', function () {
        var f = faceInput.files && faceInput.files[0];
        if (!f) { return; }
        var fr = new FileReader();
        fr.onload = function () {
          var im = new Image();
          im.onload = function () {
            var w = im.width, h = im.height;
            var sc = Math.min(1, 720 / Math.max(w, h));
            var cv = document.createElement('canvas');
            cv.width = Math.max(1, Math.round(w * sc));
            cv.height = Math.max(1, Math.round(h * sc));
            cv.getContext('2d').drawImage(im, 0, 0, cv.width, cv.height);
            var dataUrl = cv.toDataURL('image/jpeg', 0.88);
            fetch('/api/cx/face', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ image: dataUrl })
            }).then(function (r) { return r.json(); }).then(function (d) {
              faceInput.value = '';
              if (d && d.ok) {
                toast('人脸底图已保存到本机', 'ok');
                refreshFaceSetting();
              } else {
                toast((d && d.error) || '保存失败', 'warn');
              }
            }).catch(function () { toast('保存失败', 'warn'); });
          };
          im.onerror = function () { toast('无法读取该图片', 'warn'); };
          im.src = String(fr.result || '');
        };
        fr.readAsDataURL(f);
      });
    }
  }

  var btnSettings = $('btnSettings');
  if (btnSettings) { btnSettings.addEventListener('click', openSettings); }

  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') { return; }
    var confirmBd = $('hfutConfirmBackdrop');
    if (confirmBd && confirmBd.classList.contains('open')) {
      var cancelBtn = confirmBd.querySelector('.confirm-cancel');
      if (cancelBtn) { cancelBtn.click(); } else { confirmBd.classList.remove('open'); }
      e.preventDefault();
      e.stopPropagation();
      return;
    }
    var topIds = ['diagBackdrop', 'cxFaceZoomBackdrop', 'ruleCourseBackdrop', 'aboutBackdrop', 'funReportBackdrop'];
    for (var ti = 0; ti < topIds.length; ti++) {
      var topBd = $(topIds[ti]);
      if (topBd && topBd.classList.contains('open')) {
        topBd.classList.remove('open');
        e.preventDefault();
        e.stopPropagation();
        return;
      }
    }
    if (backdrop && backdrop.classList.contains('open')) {
      closeSettings(false);
      e.preventDefault();
      e.stopPropagation();
    }
  }, true);

  /* ------------------------------------------------------------ 画面 */
  var card = $('liveCard');
  var stage = $('liveStage');
  var canvas = $('liveCanvas');
  var videoEl = $('liveVideo');
  var channelsBar = $('liveChannels');
  var liveTitleEl = $('liveTitle');
  var ctx = canvas ? canvas.getContext('2d') : null;
  var meta = $('liveMeta');
  var stat = $('liveStat');
  var emptyText = $('liveEmptyText');
  var btnStart = $('liveStart');
  var btnStop = $('liveStop');
  var lagEl = $('liveLag');
  var zoomOn = false;
  var zoomCtx = ($('liveZoomCanvas') || {}).getContext
    ? $('liveZoomCanvas').getContext('2d') : null;

  // WebView2 / 现代浏览器 / Android WebView 原生视频探测：
  // 支持 H.264 MSE 或原生 HLS 则走 <video> + HTTP-FLV(mpegts.js) / HLS(hls.js)；
  // 旧版 QtWebEngine(Chromium 83) 无 H.264 许可，自动保留原 WebSocket MJPEG canvas 兜底。
  var canPlayH264Mse = !!(window.MediaSource && typeof window.MediaSource.isTypeSupported === 'function'
    && window.MediaSource.isTypeSupported('video/mp4; codecs="avc1.42E01E"'));
  var canPlayNativeHls = !!(videoEl && videoEl.canPlayType
    && videoEl.canPlayType('application/vnd.apple.mpegurl'));
  var canPlayNativeVideo = canPlayH264Mse || canPlayNativeHls;
  var NV = {
    active: false,
    mode: '',               // 'flv' | 'hls'
    player: null,
    hls: null,
    channelKey: 'ppt',
    courseTitle: '',
    lastError: '',
    hlsRetryTimer: 0,
    flvWatchdog: 0,
    // 从「永久黑名单」改成「冷却到期时间戳」：
    // 一次 6.5 秒看门狗误判就把流永久拉黑，切回来只能走 HLS（延迟 7 秒）；
    // 冷却到期会自动重试 FLV，兼顾"真不可用"与"只是一时慢"。
    flvCool: {},
    // 无 HLS 时 FLV 自动重连计数（streamUrl -> 次数）：出画面/切流/手动拉取时清零
    flvRetry: {},
    // 降级到 HLS 时上报过的流（同一条流同一会话只报一次，避免刷爆日志）
    hlsReport: {},
    flvHardFailed: false,
    canFlv: false,
    lastSyncedMode: '',
    grabBusy: false,
    streamUrl: '',
    currentSt: null,
    lastProgressAt: 0,
    stableSince: 0,
    streams: [],
    stoppedByUser: false,
    autoplayMuted: false,
    unmuteBound: false,
    playGen: 0,
    scripts: {}
  };

  function applyVideoAudioState(wantAudio) {
    if (!videoEl) { return; }
    var want = !!wantAudio;
    videoEl.defaultMuted = !want;
    videoEl.muted = !want;
    if (want) {
      videoEl.removeAttribute('muted');
      try { videoEl.volume = 1; } catch (_) {}
    } else {
      videoEl.setAttribute('muted', '');
    }
  }

  var unmuteGestureHandler = null;

  function disarmUnmuteOnGesture() {
    if (!unmuteGestureHandler || typeof document === 'undefined') { return; }
    document.removeEventListener('click', unmuteGestureHandler, true);
    document.removeEventListener('keydown', unmuteGestureHandler, true);
    unmuteGestureHandler = null;
    NV.unmuteBound = false;
  }

  function armUnmuteOnGesture() {
    if (NV.unmuteBound || typeof document === 'undefined') { return; }
    NV.unmuteBound = true;
    function onGesture() {
      disarmUnmuteOnGesture();
      if (NV.active && NV.currentSt && NV.currentSt.withAudio && NV.autoplayMuted) {
        playNativeVideo(null, true);
      }
    }
    unmuteGestureHandler = onGesture;
    // 仅监听带合法用户激活权限的事件（click / keydown）；pointerdown 在 Chromium/触屏下不授激活且会提前拆掉 click
    document.addEventListener('click', onGesture, true);
    document.addEventListener('keydown', onGesture, true);
  }

  function playNativeVideo(playerObj, wantAudio) {
    if (!videoEl) { return; }
    var want = !!wantAudio;
    var urlAtPlay = NV.streamUrl;
    var gen = (NV.playGen || 0) + 1;
    NV.playGen = gen;
    applyVideoAudioState(want);
    if (want) {
      NV.autoplayMuted = false;
      disarmUnmuteOnGesture();
    }
    var pr;
    try {
      pr = (playerObj && typeof playerObj.play === 'function')
        ? playerObj.play()
        : videoEl.play();
    } catch (_) {
      return;
    }
    if (pr && pr.catch) {
      pr.catch(function (err) {
        // 只有浏览器因自动播放策略明确拒绝（NotAllowedError）才临时静音兜底；
        // DOM 移动 / 重载 / 并发 play() 触发的 AbortError 绝不能把老师流静默静音！
        var name = (err && err.name) ? String(err.name) : '';
        if (!want || name !== 'NotAllowedError') { return; }
        // 新一次播放/切流/重载/换播放器后，旧 play() 的迟到拒绝不得误静音新流
        if (gen !== NV.playGen) { return; }
        if (NV.streamUrl !== urlAtPlay) { return; }
        if (playerObj && NV.player !== playerObj) { return; }
        if (!NV.active || !NV.currentSt || !NV.currentSt.withAudio) { return; }
        NV.autoplayMuted = true;
        applyVideoAudioState(false);
        armUnmuteOnGesture();
        toast('浏览器拦截了有声自动播放，轻点画面即可开启声音', 'warn', 'live-unmute');
        try { videoEl.play().catch(function () {}); } catch (_) {}
      });
    }
  }

  function syncDesktopLiveState(isLive) {
    var on = !!isLive;
    if (card) { card.classList.toggle('is-live-card', on); }
    if (!document.body.classList.contains('is-android')) {
      document.body.classList.toggle('desktop-ppt-live', on);
      // 保持 DOM 顺序与视觉顺序完全一致（避免 Chromium 83 flex-gap-fallback 与 order:-1 冲突及 Tab 焦序错乱）
      var ws = $('viewLive');
      var allBox = $('allCourses');
      if (card && ws && card.parentNode === ws) {
        if (on) {
          if (ws.firstElementChild !== card) {
            ws.insertBefore(card, ws.firstElementChild);
            if (NV.active && videoEl && videoEl.paused) {
              playNativeVideo(null, !!(NV.currentSt && NV.currentSt.withAudio && !NV.autoplayMuted));
            }
          }
        } else if (allBox && allBox.parentNode === ws && card.nextElementSibling !== allBox) {
          ws.insertBefore(card, allBox);
        }
      }
    }
  }

  function mountDesktopLiveStage() {
    if (!card || document.body.classList.contains('is-android')
        || /Android/i.test(navigator.userAgent || '')) {
      return;
    }
    var ws = $('viewLive');
    var allBox = $('allCourses');
    if (!ws || card.parentNode === ws) { return; }
    if (allBox && allBox.parentNode === ws) {
      ws.insertBefore(card, allBox);
    } else {
      ws.appendChild(card);
    }
    // 展开「全部课程」时直播卡会折叠为顶条；点顶条直接收起课程列表回到宽屏画面
    var head = card.querySelector('.live-head');
    if (head && !head.__desktopFoldBound) {
      head.__desktopFoldBound = true;
      head.addEventListener('click', function () {
        if (allBox && allBox.open && card.classList.contains('is-live-card')) {
          allBox.open = false;
        }
      });
    }
  }
  mountDesktopLiveStage();

  function formatLiveTitle(channelName) {
    var ch = channelName || 'PPT';
    var raw = String(NV.courseTitle || '').trim();
    if (!raw) { return '直播画面 · ' + ch; }
    // 去掉尾部「-第X周...」等冗长后缀，让手机端单行清楚展示「PPT · 课程名」
    var clean = raw.replace(/[-－_\s]*第\d+周.*$/, '').trim() || raw;
    if (clean.length > 20) { clean = clean.slice(0, 19) + '…'; }
    return ch + ' · ' + clean;
  }

  function loadVendorScript(src, globalName, cb) {
    if (window[globalName]) { cb(true); return; }
    if (NV.scripts[src]) {
      NV.scripts[src].push(cb);
      return;
    }
    NV.scripts[src] = [cb];
    var sc = document.createElement('script');
    sc.src = src;
    sc.async = true;
    function finish(ok) {
      var list = NV.scripts[src] || [];
      delete NV.scripts[src];
      list.forEach(function (fn) { try { fn(ok); } catch (_) {} });
    }
    sc.onload = function () { finish(!!window[globalName]); };
    sc.onerror = function () { finish(false); };
    document.head.appendChild(sc);
  }

  function teardownNativeVideo(keepChannels) {
    var oldPlayer = NV.player;
    NV.player = null;
    if (oldPlayer) {
      try { oldPlayer.pause(); } catch (_) {}
      try { oldPlayer.unload(); } catch (_) {}
      try { oldPlayer.detachMediaElement(); } catch (_) {}
      try { oldPlayer.destroy(); } catch (_) {}
    }
    if (NV.hlsRetryTimer) {
      clearTimeout(NV.hlsRetryTimer);
      NV.hlsRetryTimer = 0;
    }
    if (NV.flvWatchdog) {
      clearTimeout(NV.flvWatchdog);
      NV.flvWatchdog = 0;
    }
    var oldHls = NV.hls;
    NV.hls = null;
    if (oldHls) {
      try { oldHls.destroy(); } catch (_) {}
    }
    if (videoEl) {
      try { videoEl.pause(); } catch (_) {}
      videoEl.removeAttribute('src');
      try { videoEl.load(); } catch (_) {}
      videoEl.hidden = true;
    }
    if (canvas) { canvas.hidden = false; }
    if (!keepChannels && channelsBar) { channelsBar.hidden = true; }
    NV.active = false;
    NV.mode = '';
    NV.streamUrl = '';
    NV.currentSt = null;
    NV.lastProgressAt = 0;
    NV.stableSince = 0;
    NV.autoplayMuted = false;
    NV.playGen = (NV.playGen || 0) + 1;
    disarmUnmuteOnGesture();
    notifyMobileLiveMode(true);
  }

  function notifyMobileLiveMode(force) {
    var cur = NV.mode || '';
    if (!force && cur === NV.lastSyncedMode) { return; }
    NV.lastSyncedMode = cur;
    if (window.HFUTMobileLive && typeof window.HFUTMobileLive.syncMode === 'function') {
      window.HFUTMobileLive.syncMode(cur);
    }
  }

  function updateNativeMetrics() {
    if (!NV.active || !videoEl || !videoEl.videoWidth) { return; }
    // 真正出画/有进度：清首帧看门狗
    var now = Date.now();
    var gap = NV.lastProgressAt ? (now - NV.lastProgressAt) : 0;
    NV.lastProgressAt = now;
    // 自动重连计数只在「连续稳定播放 ≥5s」后才清零：
    // 若流出一帧就卡住，timeupdate 只来一次、gap 会变大，计数保留，重试上限仍然有效；
    // 切流 / 手动拉取时已在 startNativeStream / requestStartLive 里主动清零。
    if (!NV.stableSince || gap > 3000) {
      NV.stableSince = now;
    } else if (now - NV.stableSince >= 5000 && NV.flvRetry && Object.keys(NV.flvRetry).length) {
      NV.flvRetry = {};
    }
    if (NV.flvWatchdog) {
      clearTimeout(NV.flvWatchdog);
      NV.flvWatchdog = 0;
    }
    if (!S.drew) {
      S.drew = true;
      if (stage) { stage.classList.add('is-live'); }
      syncDesktopLiveState(true);
      setEmpty('', false);
    }
    // 老师流在未被自动播放策略明确静音的情况下，若因意外重置变成 muted 则自动纠偏恢复有声
    if (NV.currentSt && NV.currentSt.withAudio && !NV.autoplayMuted && videoEl.muted) {
      applyVideoAudioState(true);
    }
    if (stat) {
      var tag = NV.mode === 'flv' ? 'FLV 低延迟' : 'HLS 兜底';
      stat.textContent = tag + ' · ' + videoEl.videoWidth + '×' + videoEl.videoHeight;
    }
    notifyMobileLiveMode();
    if (lagEl && videoEl.buffered && videoEl.buffered.length) {
      var end = videoEl.buffered.end(videoEl.buffered.length - 1);
      var lagMs = Math.max(0, Math.round((end - videoEl.currentTime) * 1000));
      lagEl.hidden = false;
      lagEl.textContent = '缓冲 ' + lagMs + ' ms';
      window.__pptLatency = { ms: lagMs, n: 1, mode: NV.mode };
    }
  }

  // 首帧就绪（loadeddata / canplay）：安卓 WebView 可能已解出第一帧但没触发 playing，
  // 这里先撤「正在获取…」遮罩并补一次 play()；但不清看门狗、不当作已顺畅播放，
  // 万一自动播放被拦（画面停在第一帧不动），首帧看门狗仍会兜底重连/降级。
  function onNativeReadyFrame() {
    if (!NV.active || !videoEl || !videoEl.videoWidth) { return; }
    // 首帧到达即刷新进度时间：否则等关键帧耗时较长时（后端最多等 12s），
    // 首帧刚解出、timeupdate 还没来，stallTick 就会拿旧的 lastProgressAt
    // 判成「停滞 8s」把刚起好的流掐掉
    NV.lastProgressAt = Date.now();
    if (!S.drew) {
      S.drew = true;
      if (stage) { stage.classList.add('is-live'); }
      syncDesktopLiveState(true);
      setEmpty('', false);
    }
    // 老师流在未被自动播放策略明确静音的情况下，若因意外重置变成 muted 则自动纠偏恢复有声
    if (NV.currentSt && NV.currentSt.withAudio && !NV.autoplayMuted && videoEl.muted) {
      applyVideoAudioState(true);
    }
    if (videoEl.paused) {
      playNativeVideo(null, !!(NV.currentSt && NV.currentSt.withAudio && !NV.autoplayMuted));
    }
  }

  if (videoEl) {
    videoEl.addEventListener('playing', updateNativeMetrics);
    videoEl.addEventListener('timeupdate', updateNativeMetrics);
    videoEl.addEventListener('loadeddata', onNativeReadyFrame);
    videoEl.addEventListener('canplay', onNativeReadyFrame);
  }

  function renderChannelPills(streams) {
    if (!channelsBar) { return; }
    NV.streams = streams || [];
    if (!canPlayNativeVideo || NV.streams.length <= 1) {
      channelsBar.hidden = true;
      return;
    }
    channelsBar.hidden = false;
    while (channelsBar.firstChild) { channelsBar.removeChild(channelsBar.firstChild); }
    NV.streams.forEach(function (st) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'live-ch-btn' + (st.key === NV.channelKey ? ' is-active' : '');
      b.textContent = st.name + (st.withAudio ? ' 🔊' : '');
      b.addEventListener('click', function () {
        NV.channelKey = st.key;
        NV.stoppedByUser = false;
        // 趁点击用户手势同步解除静音属性，避免首次异步加载 mpegts.min.js 后丢失有声权限
        applyVideoAudioState(!!st.withAudio);
        renderChannelPills(NV.streams);
        var hub = S.st && S.st.hub;
        var canFlv = hub ? !!(hub.canFlv || hub.hasFfmpeg) : !!NV.canFlv;
        startNativeStream(st, canFlv);
      });
      channelsBar.appendChild(b);
    });
  }

  function startHlsFallback(st) {
    if (!videoEl || !st || !st.hls) { return; }
    teardownNativeVideo(true);
    var proxyUrl = '/api/live/hls?url=' + encodeURIComponent(st.hls);
    if (canvas) { canvas.hidden = true; }
    videoEl.hidden = false;
    applyVideoAudioState(!!st.withAudio);
    NV.active = true;
    NV.mode = 'hls';
    NV.streamUrl = st.hls;
    NV.currentSt = st;
    NV.lastProgressAt = Date.now();
    NV.stableSince = 0;
    notifyMobileLiveMode();
    if (channelsBar && NV.streams.length > 1) { channelsBar.hidden = false; }
    if (btnStop) { btnStop.hidden = false; }
    if (liveTitleEl) { liveTitleEl.textContent = formatLiveTitle(st.name || 'PPT'); }
    loadVendorScript('vendor/hls.light.min.js', 'Hls', function (ok) {
      if (!NV.active || NV.streamUrl !== st.hls) { return; }
      if (ok && window.Hls && window.Hls.isSupported()) {
        var hls = new window.Hls({
          lowLatencyMode: true,
          liveSyncDurationCount: 1,
          liveMaxLatencyDurationCount: 2.5,
          maxLiveSyncPlaybackRate: 1.25,
          maxBufferLength: 4,
          backBufferLength: 0
        });
        var hlsRetries = 0;
        NV.hls = hls;
        hls.loadSource(proxyUrl);
        hls.attachMedia(videoEl);
        hls.on(window.Hls.Events.MANIFEST_PARSED, function () {
          hlsRetries = 0;
          NV.lastError = '';
          playNativeVideo(null, !!st.withAudio);
        });
        hls.on(window.Hls.Events.ERROR, function (_ev, data) {
          if (!data || !data.fatal || NV.hls !== hls) { return; }
          if (data.type === window.Hls.ErrorTypes.NETWORK_ERROR && hlsRetries < 3) {
            hlsRetries += 1;
            if (!S.drew) { setEmpty('直播流连接波动，正在重试（' + hlsRetries + '/3）…', false); }
            if (NV.hlsRetryTimer) { clearTimeout(NV.hlsRetryTimer); }
            NV.hlsRetryTimer = setTimeout(function () {
              NV.hlsRetryTimer = 0;
              if (NV.hls === hls && NV.active) { hls.startLoad(); }
            }, 1000);
            return;
          }
          if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR && hlsRetries < 3) {
            hlsRetries += 1;
            hls.recoverMediaError();
            return;
          }
          NV.lastError = '直播流暂时中断，请点「手动拉取」重试';
          teardownNativeVideo(true);
          if (stage) { stage.classList.remove('is-live'); }
          syncDesktopLiveState(false);
          S.drew = false;
          setEmpty(NV.lastError, true);
        });
      } else if (videoEl.canPlayType && videoEl.canPlayType('application/vnd.apple.mpegurl')) {
        videoEl.src = proxyUrl;
        playNativeVideo(null, !!st.withAudio);
      }
    });
  }

  // 首帧看门狗：15 秒。
  // 后端 rtmp2flv 等首个关键帧的超时是 12s（FIRST_KEYFRAME_TIMEOUT_SEC），前端看门狗必须
  // 比它更长：先让后端自己超时并把错误回传给播放器（用户看到的是「正在重连」），
  // 而不是前端先判死、把后端还在等的流掐掉。切流时后端还要先关旧 FFmpeg、再起新的、
  // 再和 RTMP 源重新握手，12~15 秒窗口更稳。
  var FLV_WATCHDOG_MS = 15000;
  // 无 HLS 时 FLV 自动重连上限（用户无需手动反复切流；用尽后给出「手动拉取」）
  var FLV_MAX_AUTO_RETRY = 2;
  // 已出画面后停滞判定：8s 内没有任何 timeupdate 进度视为卡死
  var FLV_STALL_MS = 8000;
  // 判失败后的冷却期：90 秒。过期后切回来还能再试 FLV。
  var FLV_COOL_MS = 90000;

  function reportHlsFallback(st, reason, extra) {
    var rk = String((st && (st.rtmp || st.key)) || 'x') + ':' + String(reason || 'auto');
    if (NV.hlsReport[rk]) { return; }
    NV.hlsReport[rk] = 1;
    try {
      api('/api/client_log', {
        kind: 'live',
        source: 'ppt.js/' + String(reason || 'fallback'),
        message: 'HLS fallback reason=' + String(reason || 'auto')
          + ' ch=' + ((st && st.key) || '?')
          + (extra ? (' ' + extra) : '')
          + ' url=' + String((st && st.rtmp) || '').slice(0, 70)
      });
    } catch (e) { /* 上报失败不影响播放 */ }
  }

  // 无 HLS 时的 FLV 恢复/重连诊断上报（与 HLS fallback 分开，避免日志里出现误导性的
  // 「HLS fallback」字样；同一条流同一原因+序号只报一次）。
  function reportLiveIssue(st, reason, extra) {
    var rk = 'issue:' + String((st && (st.rtmp || st.key)) || 'x')
      + ':' + String(reason || 'issue') + ':' + String(extra || '');
    if (NV.hlsReport[rk]) { return; }
    NV.hlsReport[rk] = 1;
    try {
      api('/api/client_log', {
        kind: 'live',
        source: 'ppt.js/' + String(reason || 'issue'),
        message: 'FLV recover reason=' + String(reason || '')
          + ' ch=' + ((st && st.key) || '?')
          + (extra ? (' ' + extra) : '')
          + ' url=' + String((st && st.rtmp) || '').slice(0, 70)
      });
    } catch (e) { /* 上报失败不影响播放 */ }
  }

  // FLV 播放异常的统一恢复入口（首帧看门狗 / 播放停滞 / mpegts ERROR 共用）：
  //   - 有 HLS：记冷却并降级 HLS；
  //   - 无 HLS：自动重连 FLV，最多 FLV_MAX_AUTO_RETRY 次；用尽后停在「手动拉取」。
  // 注意：无 HLS 重连绝不能写 NV.flvCool —— startNativeStream 会因冷却把 allowFlv 判 false，
  // target 又为空直接 return false，页面就彻底黑屏了。
  function recoverFlvPlayback(st, reason) {
    if (!NV.active || NV.mode !== 'flv' || !st) { return; }
    if (st.hls) {
      NV.flvCool[st.rtmp] = Date.now() + FLV_COOL_MS;
      reportHlsFallback(st, reason, '');
      startHlsFallback(st);
      return;
    }
    if (!canPlayH264Mse || NV.flvHardFailed || !st.rtmp) {
      reportLiveIssue(st, reason, 'giveup');
      NV.lastError = '直播流暂时中断，请点「手动拉取」重试';
      teardownNativeVideo(true);
      if (stage) { stage.classList.remove('is-live'); }
      syncDesktopLiveState(false);
      S.drew = false;
      setEmpty(NV.lastError, true);
      return;
    }
    var n = Number(NV.flvRetry[st.rtmp] || 0);
    if (n >= FLV_MAX_AUTO_RETRY) {
      reportLiveIssue(st, reason, 'giveup');
      NV.lastError = '直播流暂时中断，请点「手动拉取」重试';
      teardownNativeVideo(true);
      if (stage) { stage.classList.remove('is-live'); }
      syncDesktopLiveState(false);
      S.drew = false;
      setEmpty(NV.lastError, true);
      return;
    }
    NV.flvRetry[st.rtmp] = n + 1;
    reportLiveIssue(st, reason, 'retry=' + (n + 1));
    setEmpty('直播流连接波动，正在重连（' + (n + 1) + '/' + FLV_MAX_AUTO_RETRY + '）…', false);
    teardownNativeVideo(true);
    S.drew = false;
    if (stage) { stage.classList.remove('is-live'); }
    startNativeStream(st, true);
  }

  // 播放停滞检测：仅 FLV 模式且已出过画面（videoWidth>0）时生效；
  // 暂停/结束状态不算卡死（避免锁屏省电暂停时误重连）。
  function stallTick() {
    if (!NV.active || NV.mode !== 'flv' || !videoEl || !NV.currentSt) { return; }
    if (typeof document !== 'undefined' && document.hidden) { return; }
    if (!videoEl.videoWidth) { return; }
    if (videoEl.paused || videoEl.ended) { return; }
    var last = Number(NV.lastProgressAt || 0);
    if (!last) { return; }
    if (Date.now() - last < FLV_STALL_MS) { return; }
    recoverFlvPlayback(NV.currentSt, 'stall');
  }

  if (typeof setInterval === 'function') {
    setInterval(function () {
      try { stallTick(); } catch (_) {}
    }, 2000);
  }

  function startNativeStream(st, canFlv) {
    if (!videoEl || !st || !canPlayNativeVideo) { return false; }

    // 切到「另一个流」时，清掉这个流的 FLV 冷却，给它一次重新尝试的机会。
    // 否则用户切走再切回来，永远是 HLS 兜底（这就是"首次 FLV、切回变 HLS"的根因）。
    //
    // 但要排除「当前就是这个流的 HLS 兜底、用户又点了一下同一个流」：
    // 那种情况清冷却会让每次点击都白等 10 秒看门狗，体验更差。
    var prevUrl = NV.streamUrl || '';
    var sameStreamHls = !!(NV.mode === 'hls' && st.hls && prevUrl === st.hls);
    // 已在顺畅播放当前流的 HLS 兜底时，不要因为冷却到期就在后台轮询中强行打断重连 FLV；
    // 只有切去别的通道再切回、或手动停止重拉时才重新尝试 FLV。
    if (NV.active && sameStreamHls) { return true; }
    if (st.rtmp && prevUrl && prevUrl !== st.rtmp && !sameStreamHls) {
      delete NV.flvCool[st.rtmp];
      delete NV.flvRetry[st.rtmp];
    }

    var coolUntil = Number(NV.flvCool[st.rtmp] || 0) || 0;
    var allowFlv = !!(canPlayH264Mse && !NV.flvHardFailed && canFlv && st.rtmp && Date.now() >= coolUntil);
    var target = allowFlv ? st.rtmp : (st.hls || '');
    if (!target) { return false; }

    // 降级到 HLS 时把原因写进诊断日志（同一条流同一原因同一会话只报一次）。
    if (!allowFlv) {
      reportHlsFallback(st, 'precheck',
        'canPlay=' + !!canPlayH264Mse
        + ' hardFail=' + !!NV.flvHardFailed
        + ' canFlv=' + !!canFlv
        + ' hasRtmp=' + !!st.rtmp
        + ' rtmpProto=' + String(st.rtmp || '').split('://')[0]
        + ' coolMs=' + Math.max(0, coolUntil - Date.now()));
    }

    if (NV.active && NV.streamUrl === target) { return true; }
    teardown(true);
    if (channelsBar && NV.streams.length > 1) { channelsBar.hidden = false; }
    if (btnStop) { btnStop.hidden = false; }
    if (allowFlv) {
      var flvUrl = '/api/live/flv?channel=' + encodeURIComponent(st.key || 'ppt')
        + '&audio=' + (st.withAudio ? '1' : '0')
        + '&url=' + encodeURIComponent(st.rtmp);
      if (canvas) { canvas.hidden = true; }
      videoEl.hidden = false;
      applyVideoAudioState(!!st.withAudio);
      NV.active = true;
      NV.mode = 'flv';
      NV.streamUrl = st.rtmp;
      NV.currentSt = st;
      NV.lastProgressAt = Date.now();
      NV.stableSince = 0;
      notifyMobileLiveMode();
      if (liveTitleEl) { liveTitleEl.textContent = formatLiveTitle(st.name || 'PPT'); }
      // 首帧看门狗：无论有没有 HLS 都生效。超时仍没画面：
      //   - 有 HLS 就降级并给这个流记冷却；
      //   - 没有 HLS 就自动重连 FLV（最多 2 次），替用户完成「反复切流重试」。
      NV.flvWatchdog = setTimeout(function () {
        NV.flvWatchdog = 0;
        if (!NV.active || NV.mode !== 'flv' || NV.streamUrl !== st.rtmp) { return; }
        if (videoEl && videoEl.videoWidth && videoEl.currentTime > 0) { return; }
        recoverFlvPlayback(st, 'watchdog');
      }, FLV_WATCHDOG_MS);
      loadVendorScript('vendor/mpegts.min.js', 'mpegts', function (ok) {
        if (!NV.active || NV.streamUrl !== st.rtmp) { return; }
        if (!ok || !window.mpegts || !window.mpegts.isSupported()) {
          // 内核无 MSE / 脚本加载失败：整个会话标记硬失败，切流不再白等
          NV.flvHardFailed = true;
          reportHlsFallback(st, 'mpegts-unsupported', 'loaded=' + !!ok);
          startHlsFallback(st);
          return;
        }
        var p = window.mpegts.createPlayer({
          type: 'flv',
          isLive: true,
          hasAudio: !!st.withAudio,
          hasVideo: true,
          url: flvUrl
        }, {
          enableWorker: false,
          enableStashBuffer: false,
          stashInitialSize: 128,
          liveBufferLatencyChasing: true,
          liveBufferLatencyChasingOnPaused: true,
          liveBufferLatencyMaxLatency: 0.9,
          liveBufferLatencyMinRemain: 0.25
        });
        NV.player = p;
        p.attachMediaElement(videoEl);
        p.load();
        playNativeVideo(p, !!st.withAudio);
        p.on(window.mpegts.Events.ERROR, function (errType, errDetail) {
          // 必须校验是否为当前活跃播放器：切通道或停止时旧播放器 unload 也会吐 ERROR，
          // 不校验就会把新通道劫持回旧通道的 HLS 或在停止后复活播放。
          if (NV.player !== p || !NV.active || NV.streamUrl !== st.rtmp) { return; }
          if (NV.flvWatchdog) { clearTimeout(NV.flvWatchdog); NV.flvWatchdog = 0; }
          var errInfo = String(errType || '') + '/' + String(errDetail || '');
          reportLiveIssue(st, 'mpegts-error', 'err=' + errInfo);
          // 有 HLS 降级 HLS；无 HLS 也自动重连（最多 2 次），不直接甩给用户手动重试
          recoverFlvPlayback(st, 'mpegts-error');
        });
      });
      return true;
    }
    startHlsFallback(st);
    return true;
  }

  // 供雨课堂/学习通动态码扫码直接从 GPU <video> 截帧上传解码
  window.HFUTLiveGrabFrame = function () {
    var src = (NV.active && videoEl && videoEl.videoWidth) ? videoEl : (canvas && S.drew ? canvas : null);
    if (!src) { return ''; }
    var w = src.videoWidth || src.width || 0;
    var h = src.videoHeight || src.height || 0;
    if (!w || !h) { return ''; }
    // 长边限制 1600px：兼顾二维码清晰度与编码上传速度（安卓 QrDecode 上限也是 1600）
    var maxSide = 1600;
    var dstW = w;
    var dstH = h;
    if (w > maxSide || h > maxSide) {
      var ratio = maxSide / Math.max(w, h);
      dstW = Math.max(1, Math.round(w * ratio));
      dstH = Math.max(1, Math.round(h * ratio));
    }
    try {
      var cv = document.createElement('canvas');
      cv.width = dstW;
      cv.height = dstH;
      var ctx2 = cv.getContext('2d');
      if (!ctx2) { return ''; }
      ctx2.drawImage(src, 0, 0, dstW, dstH);
      return cv.toDataURL('image/jpeg', 0.9);
    } catch (_) {
      return '';
    }
  };

  function syncGrabButtons(extraBusy) {
    var busy = !!(NV.grabBusy || extraBusy);
    var cxHot = !!(window.HFUTCx && typeof window.HFUTCx.hasPendingQrSign === 'function'
      && window.HFUTCx.hasPendingQrSign());
    var yktHot = !!(window.HFUTYkt && typeof window.HFUTYkt.hasPendingLesson === 'function'
      && window.HFUTYkt.hasPendingLesson());
    var isHot = cxHot || yktHot;
    var label = busy ? '识别中…' : (isHot ? '截帧签到' : '截帧识码');
    var tip = isHot
      ? '检测到进行中的待签课堂（学习通 / 雨课堂），点击立即截帧识码提交'
      : '点击识别当前画面里的学习通或雨课堂签到二维码';
    ['androidLiveGrabBtn', 'liveZoomGrab'].forEach(function (id) {
      var btn = $(id);
      if (!btn) { return; }
      btn.classList.toggle('is-idle', !isHot && !busy);
      btn.classList.toggle('is-hot', isHot && !busy);
      btn.classList.toggle('is-busy', busy);
      btn.setAttribute('title', tip);
      btn.setAttribute('aria-label', label);
      var sp = btn.querySelector('span');
      if (sp) { sp.textContent = label; }
    });
  }

  function dispatchDecodedQr(d, opts, done) {
    if (d && d.ok && d.platform === 'ykt' && d.url) {
      if (window.HFUTYkt && typeof window.HFUTYkt.signLiveQr === 'function') {
        var yktOpts = opts ? { mode: opts.mode, accountIds: opts.yktIds || [] } : { mode: 'solo', accountIds: [] };
        return window.HFUTYkt.signLiveQr(d.url, yktOpts).then(done, done);
      }
      done();
      toast('识别到雨课堂签到码，但雨课堂模块尚未就绪', 'warn', 'live-grab-qr');
      return;
    }
    if (d && d.ok && d.platform === 'cx' && d.data && d.data.enc) {
      if (window.HFUTCx && typeof window.HFUTCx.handleLiveQrDecoded === 'function') {
        var cxOpts = opts ? { mode: opts.mode, fanoutUids: opts.cxUids || [] } : { mode: 'solo', fanoutUids: [] };
        return window.HFUTCx.handleLiveQrDecoded(d.data, cxOpts).then(done, done);
      }
      done();
      toast('识别到学习通签到码，但学习通模块尚未就绪', 'warn', 'live-grab-qr');
      return;
    }
    done();
    var msg = (d && (d.note || d.error)) || '当前画面暂未检测到学习通或雨课堂签到二维码';
    toast(msg, 'warn', 'live-grab-qr');
  }

  function submitLiveGrabWithRefresh(plat, initialDecoded, opts) {
    if (NV.grabBusy) { return; }
    NV.grabBusy = true;
    syncGrabButtons();
    var done = function () {
      NV.grabBusy = false;
      syncGrabButtons();
    };
    // 选人确认后优先再抓一帧最新直播画面保鲜，避免 5 秒动态码过期；若画面切换无码则自动回退首帧码
    var freshFrame = typeof window.HFUTLiveGrabFrame === 'function' ? window.HFUTLiveGrabFrame() : '';
    if (!freshFrame) {
      dispatchDecodedQr(initialDecoded, opts, done);
      return;
    }
    api('/api/live/qr_frame', { image: freshFrame, platform: plat }).then(function (fresh) {
      var useFresh = !!(fresh && fresh.ok && fresh.platform === plat && (
        (plat === 'ykt' && fresh.url) || (plat === 'cx' && fresh.data && fresh.data.enc)
      ));
      dispatchDecodedQr(useFresh ? fresh : initialDecoded, opts, done);
    }, function () {
      dispatchDecodedQr(initialDecoded, opts, done);
    });
  }

  function grabQrNow() {
    if (NV.grabBusy) { return; }
    var cxLogged = !!(window.HFUTCx && typeof window.HFUTCx.isLoggedIn === 'function'
      && window.HFUTCx.isLoggedIn());
    var yktLogged = !!(window.HFUTYkt && window.HFUTYkt.state && window.HFUTYkt.state.loggedIn);
    if (!cxLogged && !yktLogged) {
      toast('请先登录雨课堂或学习通，再使用截帧识码', 'warn', 'live-grab-qr');
      return;
    }
    var frame = typeof window.HFUTLiveGrabFrame === 'function' ? window.HFUTLiveGrabFrame() : '';
    if (!frame) {
      toast('直播画面尚未出帧，请稍候再试', 'warn', 'live-grab-qr');
      return;
    }
    NV.grabBusy = true;
    syncGrabButtons();
    toast('正在识别画面中的签到二维码…', 'ok', 'live-grab-qr');
    var done = function () {
      NV.grabBusy = false;
      syncGrabButtons();
    };
    api('/api/live/qr_frame', { image: frame, platform: 'auto' }).then(function (d) {
      var plat = (d && d.ok && d.platform) ? String(d.platform) : '';
      var hasPayload = (plat === 'ykt' && d.url) || (plat === 'cx' && d.data && d.data.enc);
      if (!hasPayload) {
        done();
        var msg = (d && (d.note || d.error)) || '当前画面暂未检测到学习通或雨课堂签到二维码';
        toast(msg, 'warn', 'live-grab-qr');
        return;
      }
      if (plat === 'ykt' && !yktLogged) {
        done();
        toast('识别到雨课堂签到码，请先登录雨课堂', 'warn', 'live-grab-qr');
        return;
      }
      if (plat === 'cx' && !cxLogged) {
        done();
        toast('识别到学习通签到码，请先登录学习通', 'warn', 'live-grab-qr');
        return;
      }
      if (window.HFUTYkt && typeof window.HFUTYkt.countLiveHelpers === 'function'
          && typeof window.HFUTYkt.openLiveGrabModeSheet === 'function') {
        return window.HFUTYkt.countLiveHelpers(plat).then(function (cnt) {
          if (!cnt) {
            // 对应平台无可用帮签副号：直接跳过弹窗一键提交
            return dispatchDecodedQr(d, { mode: 'solo', yktIds: [], cxUids: [] }, done);
          }
          done();
          window.HFUTYkt.openLiveGrabModeSheet(plat, function (opts) {
            submitLiveGrabWithRefresh(plat, d, opts);
          });
        }, function () {
          return dispatchDecodedQr(d, { mode: 'solo', yktIds: [], cxUids: [] }, done);
        });
      }
      return dispatchDecodedQr(d, { mode: 'solo', yktIds: [], cxUids: [] }, done);
    }).catch(function () {
      done();
      toast('截帧识码请求失败，请稍后重试', 'warn', 'live-grab-qr');
    });
  }

  function sideOpen() {
    var el = $('viewYkt');
    return !!el && el.classList.contains('is-open');
  }

  function setEmpty(text, showButton) {
    if (emptyText && text) { emptyText.textContent = text; }
    if (btnStart) { btnStart.hidden = !showButton; }
  }

  // 点画面放大：卡片宽度有限，1080p 的 PPT 小字要铺满窗口才看得清。
  // 落实共享元素转场（FLIP）、90° 旋转、Fluid Morph 毛玻璃工具栏与双击缩放拖拽。
  var zoomLayer = $('liveZoom');
  var zoomViewport = $('liveZoomViewport');
  var zoomStage = $('liveZoomStage');
  var zoomCanvas = $('liveZoomCanvas');
  var zoomTitle = $('liveZoomTitle');
  var zoomAngleEl = $('liveZoomAngle');
  var zoomCloseBtn = $('liveZoomClose');
  var zoomRotateBtn = $('liveZoomRotate');
  var zoomFitBtn = $('liveZoomFit');
  var zoomFitLabel = $('liveZoomFitLabel');
  var zoomScaleBtn = $('liveZoomScale');
  var zoomScaleLabel = $('liveZoomScaleLabel');
  var zoomGrabBtn = $('liveZoomGrab');

  var zoomAngle = 0;      // 归一化角度 0 | 90 | 180 | 270
  var zoomRotDeg = 0;     // 单调递增旋转角，避免 270° -> 0° 时逆时针甩回
  var zoomCover = false;  // contain vs cover
  var zoomScale = 1;      // 1 vs 1.65
  var zoomPanX = 0;
  var zoomPanY = 0;
  var zoomHudTimer = 0;
  var zoomTapTimer = 0;
  var zoomCloseTimer = 0;
  var zoomPopPushed = false;
  var zoomLastTapAt = 0;
  var zoomDrag = { active: false, moved: false, startX: 0, startY: 0, baseX: 0, baseY: 0 };

  function zoomReducedMotion() {
    try {
      return !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (_) {
      return false;
    }
  }

  function zoomBoxDims(angle) {
    var vw = window.innerWidth || document.documentElement.clientWidth || 390;
    var vh = window.innerHeight || document.documentElement.clientHeight || 844;
    var pad = document.body.classList.contains('is-android') ? 0 : 48;
    var availW = Math.max(160, vw - pad);
    var availH = Math.max(160, vh - pad);
    var swapped = (angle % 180) !== 0;
    return {
      vw: vw,
      vh: vh,
      w: swapped ? availH : availW,
      h: swapped ? availW : availH,
      radius: document.body.classList.contains('is-android') ? 0 : 16
    };
  }

  function clampZoomPan() {
    if (zoomScale <= 1) {
      zoomPanX = 0;
      zoomPanY = 0;
      return;
    }
    var vw = window.innerWidth || 390;
    var vh = window.innerHeight || 844;
    var maxX = Math.round(vw * (zoomScale - 1) * 0.55);
    var maxY = Math.round(vh * (zoomScale - 1) * 0.55);
    zoomPanX = Math.max(-maxX, Math.min(maxX, zoomPanX));
    zoomPanY = Math.max(-maxY, Math.min(maxY, zoomPanY));
  }

  function updateZoomControls() {
    if (zoomTitle && liveTitleEl) {
      zoomTitle.textContent = liveTitleEl.textContent || '直播画面 · PPT';
    }
    if (zoomAngleEl) {
      zoomAngleEl.textContent = zoomAngle + '°';
      zoomAngleEl.classList.toggle('is-rotated', zoomAngle !== 0);
    }
    if (zoomRotateBtn) { zoomRotateBtn.classList.toggle('is-active', zoomAngle !== 0); }
    if (zoomFitBtn) { zoomFitBtn.classList.toggle('is-active', zoomCover); }
    if (zoomFitLabel) { zoomFitLabel.textContent = zoomCover ? '适应' : '铺满'; }
    if (zoomScaleBtn) { zoomScaleBtn.classList.toggle('is-active', zoomScale > 1); }
    if (zoomScaleLabel) { zoomScaleLabel.textContent = zoomScale > 1 ? '1.6×' : '放大'; }
    if (zoomLayer) { zoomLayer.classList.toggle('is-cover', zoomCover); }
  }

  function zoomMediaAspect() {
    if (NV.active && videoEl && videoEl.videoWidth && videoEl.videoHeight) {
      return videoEl.videoWidth / videoEl.videoHeight;
    }
    if (canvas && canvas.width && canvas.height) {
      return canvas.width / canvas.height;
    }
    return 16 / 9;
  }

  function zoomUniformFlipScale(srcRect, d) {
    var ar = zoomMediaAspect();
    var visW = Math.min(d.w, d.h * ar);
    if (!visW || visW <= 0) { visW = d.w; }
    return Math.max(0.18, Math.min(1, srcRect.width / visW));
  }

  function applyZoomTransform(animate) {
    if (!zoomStage) { return; }
    var d = zoomBoxDims(zoomAngle);
    clampZoomPan();
    zoomStage.style.transition = (animate && !zoomReducedMotion())
      ? 'transform 380ms cubic-bezier(0.22, 1, 0.36, 1), width 360ms cubic-bezier(0.22, 1, 0.36, 1), height 360ms cubic-bezier(0.22, 1, 0.36, 1), border-radius 360ms cubic-bezier(0.22, 1, 0.36, 1)'
      : 'none';
    zoomStage.style.width = d.w + 'px';
    zoomStage.style.height = d.h + 'px';
    zoomStage.style.borderRadius = d.radius + 'px';
    zoomStage.style.transform = 'translate3d(' + zoomPanX + 'px,' + zoomPanY + 'px,0) scale(' + zoomScale + ') rotate(' + zoomRotDeg + 'deg)';
    updateZoomControls();
  }

  function rotateZoom90() {
    zoomRotDeg += 90;
    zoomAngle = ((zoomRotDeg % 360) + 360) % 360;
    zoomPanX = 0;
    zoomPanY = 0;
    applyZoomTransform(true);
    showZoomHud();
  }

  function armZoomHudTimer() {
    if (zoomHudTimer) { clearTimeout(zoomHudTimer); zoomHudTimer = 0; }
    if (!zoomLayer || !zoomOn) { return; }
    zoomHudTimer = setTimeout(function () {
      if (zoomOn && zoomLayer) { zoomLayer.classList.add('is-hud-hidden'); }
    }, 3800);
  }

  function showZoomHud() {
    if (!zoomLayer) { return; }
    zoomLayer.classList.remove('is-hud-hidden');
    armZoomHudTimer();
  }

  function finishCloseZoom() {
    if (zoomCloseTimer) { clearTimeout(zoomCloseTimer); zoomCloseTimer = 0; }
    if (zoomHudTimer) { clearTimeout(zoomHudTimer); zoomHudTimer = 0; }
    if (zoomTapTimer) { clearTimeout(zoomTapTimer); zoomTapTimer = 0; }
    if (NV.active && videoEl && stage && videoEl.parentNode !== stage) {
      stage.insertBefore(videoEl, stage.firstChild);
      if (videoEl.paused) {
        playNativeVideo(null, !!(NV.currentSt && NV.currentSt.withAudio && !NV.autoplayMuted));
      }
    }
    if (zoomCanvas) { zoomCanvas.hidden = false; }
    if (zoomStage) {
      zoomStage.style.transition = 'none';
      zoomStage.style.transform = '';
      zoomStage.style.width = '';
      zoomStage.style.height = '';
      zoomStage.style.borderRadius = '';
    }
    if (zoomLayer) {
      zoomLayer.classList.remove('is-on', 'is-hud-hidden', 'is-cover');
      zoomLayer.hidden = true;
    }
    zoomAngle = 0;
    zoomRotDeg = 0;
    zoomCover = false;
    zoomScale = 1;
    zoomPanX = 0;
    zoomPanY = 0;
  }

  function setZoom(on, opts) {
    if (!zoomLayer || !zoomStage) { return; }
    var want = !!on;
    if (zoomCloseTimer) { clearTimeout(zoomCloseTimer); zoomCloseTimer = 0; }
    if (zoomTapTimer) { clearTimeout(zoomTapTimer); zoomTapTimer = 0; }

    if (want) {
      var hasVideo = !!(NV.active && videoEl);
      if (!hasVideo && !canvas) { return; }
      var initAngle = (opts && typeof opts.angle === 'number') ? ((opts.angle % 360) + 360) % 360 : 0;
      var srcRect = stage ? stage.getBoundingClientRect() : null;

      zoomOn = true;
      zoomAngle = initAngle;
      zoomRotDeg = initAngle;
      zoomCover = false;
      zoomScale = 1;
      zoomPanX = 0;
      zoomPanY = 0;

      if (hasVideo) {
        if (zoomCanvas) { zoomCanvas.hidden = true; }
        zoomStage.appendChild(videoEl);
        if (videoEl.paused) {
          playNativeVideo(null, !!(NV.currentSt && NV.currentSt.withAudio && !NV.autoplayMuted));
        }
      } else {
        if (zoomCanvas) {
          zoomCanvas.hidden = false;
          zoomCanvas.width = canvas.width;
          zoomCanvas.height = canvas.height;
          if (zoomCtx) { zoomCtx.drawImage(canvas, 0, 0); }
        }
      }

      zoomLayer.classList.remove('is-hud-hidden', 'is-on');
      zoomLayer.hidden = false;
      updateZoomControls();

      var d = zoomBoxDims(zoomAngle);
      var canFlip = !zoomReducedMotion() && srcRect && srcRect.width > 24 && srcRect.height > 24;
      if (canFlip) {
        var dx = (srcRect.left + srcRect.width / 2) - (d.vw / 2);
        var dy = (srcRect.top + srcRect.height / 2) - (d.vh / 2);
        var uScale = zoomUniformFlipScale(srcRect, d);
        zoomStage.style.transition = 'none';
        zoomStage.style.width = d.w + 'px';
        zoomStage.style.height = d.h + 'px';
        zoomStage.style.borderRadius = '16px';
        zoomStage.style.transform = 'translate3d(' + dx + 'px,' + dy + 'px,0) scale(' + uScale + ') rotate(0deg)';
        void zoomStage.offsetWidth;
        requestAnimationFrame(function () {
          if (!zoomOn) { return; }
          zoomLayer.classList.add('is-on');
          zoomStage.style.transition = 'transform 420ms cubic-bezier(0.22, 1, 0.36, 1), border-radius 420ms cubic-bezier(0.22, 1, 0.36, 1)';
          zoomStage.style.borderRadius = d.radius + 'px';
          zoomStage.style.transform = 'translate3d(0,0,0) scale(1) rotate(' + zoomRotDeg + 'deg)';
        });
      } else {
        zoomLayer.classList.add('is-on');
        applyZoomTransform(false);
      }

      armZoomHudTimer();
      try {
        if (window.history && window.history.pushState && !zoomPopPushed) {
          window.history.pushState({ liveZoom: true }, '');
          zoomPopPushed = true;
        }
      } catch (_) {}
      return;
    }

    if (!zoomOn && zoomLayer.hidden) { return; }
    zoomOn = false;
    if (zoomHudTimer) { clearTimeout(zoomHudTimer); zoomHudTimer = 0; }
    zoomLayer.classList.remove('is-on');

    if (zoomPopPushed && !(opts && opts.fromPop)) {
      zoomPopPushed = false;
      try { window.history.back(); } catch (_) {}
    } else if (opts && opts.fromPop) {
      zoomPopPushed = false;
    }

    var backRect = stage ? stage.getBoundingClientRect() : null;
    var dBack = zoomBoxDims(zoomAngle);
    var canBackFlip = !(opts && opts.immediate) && !zoomReducedMotion() && backRect && backRect.width > 24 && backRect.height > 24
      && backRect.bottom > 0 && backRect.top < dBack.vh;
    if (canBackFlip) {
      var bdx = (backRect.left + backRect.width / 2) - (dBack.vw / 2);
      var bdy = (backRect.top + backRect.height / 2) - (dBack.vh / 2);
      var bScale = zoomUniformFlipScale(backRect, dBack);
      var nearestZero = Math.round(zoomRotDeg / 360) * 360;
      zoomStage.style.transition = 'transform 300ms cubic-bezier(0.22, 1, 0.36, 1), border-radius 300ms cubic-bezier(0.22, 1, 0.36, 1)';
      zoomStage.style.borderRadius = '16px';
      zoomStage.style.transform = 'translate3d(' + bdx + 'px,' + bdy + 'px,0) scale(' + bScale + ') rotate(' + nearestZero + 'deg)';
      zoomCloseTimer = setTimeout(finishCloseZoom, 310);
    } else {
      finishCloseZoom();
    }
  }

  if (stage) {
    stage.addEventListener('click', function () {
      if (!stage.classList.contains('is-live')) { return; }
      setZoom(!zoomOn, { angle: 0 });
    });
  }
  if (zoomCloseBtn) {
    zoomCloseBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      setZoom(false);
    });
  }
  if (zoomRotateBtn) {
    zoomRotateBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      rotateZoom90();
    });
  }
  if (zoomFitBtn) {
    zoomFitBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      zoomCover = !zoomCover;
      updateZoomControls();
      showZoomHud();
    });
  }
  if (zoomScaleBtn) {
    zoomScaleBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      zoomScale = zoomScale > 1 ? 1 : 1.65;
      if (zoomScale <= 1) { zoomPanX = 0; zoomPanY = 0; }
      applyZoomTransform(true);
      showZoomHud();
    });
  }
  if (zoomGrabBtn) {
    zoomGrabBtn.addEventListener('click', function (e) {
      e.stopPropagation();
      showZoomHud();
      grabQrNow();
    });
  }

  // 全屏预览期间若有签到验证弹窗（如滑块/人脸/二维码框）打开，立刻自动退出全屏让位
  if (typeof MutationObserver !== 'undefined') {
    var modalObs = new MutationObserver(function () {
      if (zoomOn && document.querySelector('.backdrop.open:not(.inline-subpage)')) {
        setZoom(false);
      }
    });
    Array.prototype.forEach.call(document.querySelectorAll('.backdrop'), function (bd) {
      modalObs.observe(bd, { attributes: true, attributeFilter: ['class'] });
    });
  }

  if (zoomViewport) {
    zoomViewport.addEventListener('pointerdown', function (e) {
      if (!zoomOn) { return; }
      if (zoomScale <= 1) { return; }
      zoomDrag.active = true;
      zoomDrag.moved = false;
      zoomDrag.startX = e.clientX;
      zoomDrag.startY = e.clientY;
      zoomDrag.baseX = zoomPanX;
      zoomDrag.baseY = zoomPanY;
    });
    zoomViewport.addEventListener('pointermove', function (e) {
      if (!zoomDrag.active || !zoomOn) { return; }
      var dx = e.clientX - zoomDrag.startX;
      var dy = e.clientY - zoomDrag.startY;
      if (Math.abs(dx) > 6 || Math.abs(dy) > 6) { zoomDrag.moved = true; }
      if (!zoomDrag.moved) { return; }
      zoomPanX = zoomDrag.baseX + dx;
      zoomPanY = zoomDrag.baseY + dy;
      applyZoomTransform(false);
    });
    var endDrag = function () { zoomDrag.active = false; };
    zoomViewport.addEventListener('pointerup', endDrag);
    zoomViewport.addEventListener('pointercancel', endDrag);

    zoomViewport.addEventListener('click', function () {
      if (!zoomOn) { return; }
      if (zoomDrag.moved) { zoomDrag.moved = false; return; }
      var now = Date.now();
      if (now - zoomLastTapAt < 260) {
        if (zoomTapTimer) { clearTimeout(zoomTapTimer); zoomTapTimer = 0; }
        zoomLastTapAt = 0;
        zoomScale = zoomScale > 1 ? 1 : 1.65;
        if (zoomScale <= 1) { zoomPanX = 0; zoomPanY = 0; }
        applyZoomTransform(true);
        showZoomHud();
        return;
      }
      zoomLastTapAt = now;
      if (zoomTapTimer) { clearTimeout(zoomTapTimer); }
      zoomTapTimer = setTimeout(function () {
        zoomTapTimer = 0;
        if (!zoomOn || !zoomLayer) { return; }
        if (zoomLayer.classList.contains('is-hud-hidden')) {
          showZoomHud();
        } else {
          if (zoomHudTimer) { clearTimeout(zoomHudTimer); zoomHudTimer = 0; }
          zoomLayer.classList.add('is-hud-hidden');
        }
      }, 210);
    });
  }

  window.addEventListener('resize', function () {
    if (zoomOn) { applyZoomTransform(false); }
  });
  window.addEventListener('orientationchange', function () {
    if (zoomOn) { setTimeout(function () { if (zoomOn) { applyZoomTransform(true); } }, 120); }
  });
  window.addEventListener('popstate', function () {
    if (zoomOn) { setZoom(false, { fromPop: true }); }
  });

  document.addEventListener('keydown', function (e) {
    if (!zoomOn) { return; }
    if (e.key === 'Escape') { setZoom(false); }
    else if (e.key === 'r' || e.key === 'R') {
      rotateZoom90();
    }
  }, true);

  function queueFrame(buf) {
    if (!buf || !buf.byteLength) { return; }
    // 单槽最新帧合并：若上一帧还在解码，直接丢弃中间过期帧，只保留最新一帧，杜绝排队和旧帧覆盖新帧
    if (S.decoding) {
      S.pendingBuf = buf;
      return;
    }
    paintFrame(buf);
  }

  function finishDecode() {
    S.decoding = false;
    var next = S.pendingBuf;
    S.pendingBuf = null;
    if (next && S.ws) {
      paintFrame(next);
    }
  }

  function paintFrame(buf) {
    if (!buf || !buf.byteLength || !canvas || !ctx) { return; }
    var gen = S.gen || 0;
    S.decoding = true;

    // 服务端在每帧前面塞了 8 字节小端 double：这帧从 ffmpeg 管道出来的时刻。
    // 拿它减当前时间，就是"ffmpeg 出图 → 画到 canvas 上"的真实延迟。
    var lagMs = -1;
    var img = buf;
    if (buf.byteLength > 8) {
      try {
        var stamp = new DataView(buf, 0, 8).getFloat64(0, true);
        if (stamp > 1e9) {
          lagMs = (Date.now() / 1000 - stamp) * 1000;
          // 零拷贝视图，避免每帧复制整张 1080p JPEG
          img = new Uint8Array(buf, 8);
        }
      } catch (err) { lagMs = -1; }
    }
    var blob = new Blob([img], { type: 'image/jpeg' });

    function put(bmp, w, h, close) {
      if (gen !== (S.gen || 0)) {
        if (close && bmp && bmp.close) { bmp.close(); }
        return;
      }
      if (!w || !h) {
        if (close && bmp && bmp.close) { bmp.close(); }
        return;
      }
      if (canvas.width !== w || canvas.height !== h) {
        canvas.width = w;                   // 内部分辨率 = 源分辨率，缩放到 344px 显示
        canvas.height = h;
      }
      try {
        ctx.drawImage(bmp, 0, 0, w, h);
        if (zoomOn && zoomCtx) {
          if (zoomCanvas.width !== w || zoomCanvas.height !== h) {
            zoomCanvas.width = w;
            zoomCanvas.height = h;
          }
          zoomCtx.drawImage(bmp, 0, 0, w, h);
        }
      } catch (err) {
        if (close && bmp && bmp.close) { bmp.close(); }
        return;
      }
      if (close && bmp.close) { bmp.close(); }
      if (!S.drew) {
        S.drew = true;
        stage.classList.add('is-live');
        syncDesktopLiveState(true);
        setEmpty('', false);
      }
      S.got += 1;
      if (lagMs >= 0) {
        S.lag = S.lag > 0 ? S.lag * 0.85 + lagMs * 0.15 : lagMs;   // 平滑，免得数字乱跳
        S.lagN += 1;
        paintLag();
      }
      var now = performance.now();
      if (!S.t0) { S.t0 = now; }
      if (now - S.t0 >= 1000) {
        S.fps = S.got * 1000 / (now - S.t0);
        S.got = 0;
        S.t0 = now;
        paintStat();
      }
    }

    if (window.createImageBitmap) {
      window.createImageBitmap(blob).then(function (bmp) {
        if (gen !== (S.gen || 0)) {
          if (bmp && bmp.close) { bmp.close(); }
          return;
        }
        put(bmp, bmp.width, bmp.height, true);
        finishDecode();
      }).catch(function () {
        if (gen !== (S.gen || 0)) { return; }
        viaImage(blob, put, gen);
      });
    } else {
      viaImage(blob, put, gen);
    }
  }

  function viaImage(blob, put, gen) {
    var url = URL.createObjectURL(blob);
    var img = new Image();
    img.onload = function () {
      URL.revokeObjectURL(url);
      if (gen !== (S.gen || 0)) { return; }
      put(img, img.naturalWidth, img.naturalHeight, false);
      finishDecode();
    };
    img.onerror = function () {
      URL.revokeObjectURL(url);
      if (gen !== (S.gen || 0)) { return; }
      finishDecode();
    };
    img.src = url;
  }

  function paintLag() {
    if (lagEl) {
      lagEl.hidden = false;
      lagEl.textContent = '延迟 ' + Math.round(S.lag) + ' ms';
    }
    window.__pptLatency = { ms: Math.round(S.lag), n: S.lagN };
  }

  function paintStat() {
    if (!stat) { return; }
    if (!S.drew) { stat.textContent = '—'; return; }
    var dim = canvas.width + '×' + canvas.height;
    stat.textContent = S.fps.toFixed(0) + ' fps · ' + dim;
  }

  function teardown(keepChannels) {
    if (zoomOn) { setZoom(false, { immediate: true }); }
    teardownNativeVideo(keepChannels);
    if (S.ws) {
      try { S.ws.close(); } catch (err) { /* 已经在关了 */ }
      S.ws = null;
    }
    if (S.retry) { clearTimeout(S.retry); S.retry = 0; }
    S.drew = false;
    S.got = 0;
    S.t0 = 0;
    S.fps = 0;
    if (stage) { stage.classList.remove('is-live'); }
    if (!keepChannels) { syncDesktopLiveState(false); }
    if (stat) { stat.textContent = '—'; }
    if (lagEl) { lagEl.hidden = true; lagEl.textContent = '—'; }
    S.lag = 0;
    S.lagN = 0;
    S.gen = (S.gen || 0) + 1;
    S.decoding = false;
    S.pendingBuf = null;
    if (!keepChannels && btnStop) { btnStop.hidden = true; }
  }

  function connect() {
    if (S.ws && (S.ws.readyState === 0 || S.ws.readyState === 1)) { return; }
    var proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    var ws;
    try {
      ws = new WebSocket(proto + '//' + location.host + '/api/live/ppt/ws');
    } catch (err) {
      return;
    }
    ws.binaryType = 'arraybuffer';
    S.ws = ws;
    S.drew = false;
    S.got = 0;
    S.t0 = 0;
    S.gen = (S.gen || 0) + 1;
    S.decoding = false;
    S.pendingBuf = null;
    ws.onmessage = function (ev) { queueFrame(ev.data); };
    ws.onerror = function () { /* onclose 会兜住 */ };
    ws.onclose = function () {
      if (S.ws === ws) { S.ws = null; }
      if (S.retry) { clearTimeout(S.retry); }
      S.retry = setTimeout(function () {
        if (S.st && S.st.ppt && S.st.ppt.running) { connect(); }
      }, 1500);
    };
  }

  var PHASE_TEXT = {
    waiting: '还没有课程开播。开播后画面会自动接上来。',
    starting: '画面还没推上来，正在等…',
    'no-ppt': '这堂课没有 PPT 流。',
    off: '自动推流已关闭，可以在「设置」里打开。',
    stopped: '已停止拉取画面。',
    external: 'PPT 已按设置开在独立窗口里，侧栏不再内嵌。',
    error: '画面接入失败，稍后会自动重试。'
  };

  function apply(d) {
    S.st = d;
    var ppt = d.ppt || {};
    var auto = d.auto || {};
    var streams = d.streams || [];
    var canFlv = !!(d.hub && (d.hub.canFlv || d.hub.hasFfmpeg));
    if (d.hub) { NV.canFlv = canFlv; }
    var running = !!ppt.running;
    if (auto.title) { NV.courseTitle = String(auto.title); }
    var nativeAvailable = !!(canPlayNativeVideo && streams.length && auto.phase === 'playing' && !NV.stoppedByUser);

    if (nativeAvailable) {
      renderChannelPills(streams);
      if (btnStop) { btnStop.hidden = false; }
      if (meta) { meta.textContent = '直播中'; }
      if (!S.drew) { setEmpty('正在接低延迟画面…', false); }
      var chosen = streams.filter(function (x) { return x.key === NV.channelKey; })[0] || streams[0];
      if (chosen) {
        NV.channelKey = chosen.key;
        startNativeStream(chosen, canFlv);
      }
      if (!S.wasRunning && card && card.parentNode && card.parentNode.id === 'viewYkt'
          && !sideOpen() && window.HFUTYkt && window.HFUTYkt.setSide) {
        window.HFUTYkt.setSide(true);
      }
      S.wasRunning = true;
      return;
    }

    if (btnStop) { btnStop.hidden = !(running || NV.active); }

    if (running) {
      if (meta) { meta.textContent = '直播中'; }
      if (!S.drew) { setEmpty('正在接画面…', false); }
      connect();
      // 仅当直播卡仍在右侧栏内时自动展开侧栏；桌面端已独立到左侧主区，无需强开侧栏
      if (!S.wasRunning && card && card.parentNode && card.parentNode.id === 'viewYkt'
          && !sideOpen() && window.HFUTYkt && window.HFUTYkt.setSide) {
        window.HFUTYkt.setSide(true);
      }
    } else {
      teardown();
      var phase = auto.phase || 'waiting';
      if (meta) { meta.textContent = phase === 'playing' ? '等待画面' : '未开始'; }
      // error 时有具体原因（比如三流模式下 PPT 没流），优先把它显示出来
      var text = (phase === 'error' && auto.message)
        ? auto.message : (PHASE_TEXT[phase] || '还没有直播画面。');
      setEmpty(text, phase === 'waiting' || phase === 'off'
        || phase === 'no-ppt' || phase === 'external');
    }
    S.wasRunning = running || NV.active;
  }

  function poll() {
    api('/api/live/state').then(function (d) {
      if (d && d.ok !== false) { apply(d); }
    });
  }

  function requestStartLive() {
    if (btnStart) {
      btnStart.disabled = true;
      btnStart.textContent = '拉取中…';
    }
    NV.stoppedByUser = false;
    NV.lastError = '';
    NV.flvCool = {};
    NV.flvRetry = {};
    NV.hlsReport = {};
    notifyMobileLiveMode(true);
    var payload = canPlayNativeVideo ? { mode: 'native' } : {};
    api('/api/live/ppt/start', payload).then(function (d) {
      if (btnStart) {
        btnStart.disabled = false;
        btnStart.textContent = '手动拉取';
      }
      if (NV.stoppedByUser) { return; }
      if (d && d.ok) {
        NV.lastError = '';
        if (d.title) { NV.courseTitle = String(d.title); }
        if (d.hub) {
          S.st = S.st || {};
          S.st.hub = d.hub;
          NV.canFlv = !!(d.hub.canFlv || d.hub.hasFfmpeg);
        }
        if (canPlayNativeVideo && d.streams && d.streams.length) {
          renderChannelPills(d.streams);
          var chosen = d.streams.filter(function (x) { return x.key === NV.channelKey; })[0] || d.streams[0];
          startNativeStream(chosen, NV.canFlv);
          if (btnStop) { btnStop.hidden = false; }
          if (meta) { meta.textContent = '直播中'; }
        }
        if (!isAndroidUa) { poll(); }
      } else {
        var errMsg = (d && d.error) || '没有可拉取的画面';
        NV.lastError = errMsg;
        notifyMobileLiveMode(true);
        setEmpty(errMsg, true);
        toast(errMsg);
      }
    });
  }

  function requestStopLive() {
    NV.stoppedByUser = true;
    teardown();
    api('/api/live/ppt/stop', {}).then(function () {
      if (!isAndroidUa) { poll(); }
    });
  }

  if (btnStart) {
    btnStart.addEventListener('click', requestStartLive);
  }

  if (btnStop) {
    btnStop.addEventListener('click', requestStopLive);
  }

  function unlockOrientationIfExited() {
    if (!document.fullscreenElement && !document.webkitFullscreenElement) {
      if (screen.orientation && typeof screen.orientation.unlock === 'function') {
        try { screen.orientation.unlock(); } catch (_) {}
      }
    }
  }
  document.addEventListener('fullscreenchange', unlockOrientationIfExited);
  document.addEventListener('webkitfullscreenchange', unlockOrientationIfExited);

  window.HFUTLivePlayer = {
    openMobile: function () {
      if (NV.active) { return; }
      NV.lastError = '';
      setEmpty('正在获取教室直播流…', false);
      requestStartLive();
    },
    /* 安卓折叠条展开后进入确认态：出现「手动拉取」按钮，用户点了才真正拉流 */
    confirmMobile: function () {
      NV.lastError = '';
      teardown(false);
      setEmpty('已连校园网 · 点击下方「手动拉取」开始播放', true);
      if (meta) { meta.textContent = '待手动拉取'; }
    },
    /* 在直播卡里显示一条纯提示信息（不出现拉流按钮） */
    showCardMessage: function (text) {
      NV.lastError = '';
      teardown(false);
      setEmpty(text, false);
      if (meta) { meta.textContent = '未开始'; }
    },
    stop: requestStopLive,
    grabQrNow: grabQrNow,
    syncGrabButtons: syncGrabButtons,
    isPlaying: function () { return NV.active; },
    getMode: function () { return NV.mode || ''; },
    getLastError: function () { return NV.lastError || ''; },
    enterFullscreen: function () {
      if (!stage || (!NV.active && !S.drew)) { return; }
      var vw = window.innerWidth || 390;
      var vh = window.innerHeight || 844;
      // 竖屏手机点「横屏全屏」直接以 90° 共享元素转场进入，避免 WebView 原生全屏无旋转/黑闪
      var initAngle = (document.body.classList.contains('is-android') && vh > vw) ? 90 : 0;
      setZoom(true, { angle: initAngle });
    },
    closeZoom: function () {
      if (zoomOn || (zoomLayer && !zoomLayer.hidden)) {
        setZoom(false);
      }
    }
  };

  syncGrabButtons();
  var isAndroidUa = document.body.classList.contains('is-android')
    || /Android/i.test(navigator.userAgent || '');
  if (card && !isAndroidUa) {
    poll();
    TimerHub.every('ppt.poll', 3000, poll, { pauseOffline: false });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { poll(); }
    });
  }

  /* ------------------------------------------------ 安卓通知/悬浮/保活自检 */
  function refreshAndroidPerms() {
    if (!window.HFUTAndroid || !window.HFUTAndroid.getPermissionState) { return; }
    var p;
    try {
      p = JSON.parse(window.HFUTAndroid.getPermissionState() || '{}');
    } catch (_) {
      return;
    }
    function markChip(id, ok, okTxt, warnTxt) {
      var el = $(id);
      if (!el) { return; }
      el.classList.toggle('is-ok', !!ok);
      el.classList.toggle('is-warn', !ok);
      el.textContent = ok ? ('✓ ' + okTxt) : ('! ' + warnTxt);
    }
    var notifyOk = !!(p.notificationsEnabled && p.postNotificationsGranted && p.eventChannelHigh);
    markChip('permBattery', p.batteryIgnored, '电池优化已关闭', '建议关闭电池优化');
    markChip('permOverlay', p.overlayGranted, '悬浮窗已授权', '点此开启悬浮窗');
    markChip('permNotify', notifyOk, '横幅通知已就绪', '点此检查通知通道');

    var sum = $('setPermSummary');
    if (sum) {
      var warns = [];
      if (!p.notificationsEnabled || !p.postNotificationsGranted) {
        warns.push('系统未授通知权限，常驻胶囊与横幅都无法显示');
      } else if (!p.eventChannelHigh) {
        warns.push('「签到提醒」通道重要性被调低，系统横幅可能不弹出');
      }
      if (!p.statusChannelVisible) {
        warns.push('「签到守护」常驻通知通道被关闭或折叠');
      }
      if (!p.overlayGranted) {
        warns.push('未开启悬浮窗权限（亮屏时将自动降级为系统横幅）');
      }
      if (!p.batteryIgnored) {
        warns.push('未关闭电池优化，息屏长时间运行可能被系统杀后台');
      }
      sum.className = 'set-hint ' + (warns.length ? 'is-err' : 'is-ok');
      sum.textContent = warns.length
        ? ('待检查：' + warns.join('；') + '。')
        : '✓ 通知权限、高优横幅通道、悬浮窗与电池白名单均已就绪。';
      var pPerm = $('setStatPerm'), vPerm = $('setStatPermVal');
      if (pPerm) {
        pPerm.classList.toggle('is-on', !warns.length);
        pPerm.classList.toggle('is-warn', !!warns.length);
      }
      if (vPerm) {
        vPerm.textContent = warns.length ? (warns.length + ' 项待处理') : '全部就绪';
      }
    }
  }
  window.HFUTRefreshPerms = refreshAndroidPerms;
  // 桌面端 QtWebEngine / 浏览器网络状态同步：断网退避、恢复联网瞬间重连
  function reportOnlineState() {
    try {
      fetch('/api/app/lifecycle', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ online: navigator.onLine !== false })
      }).catch(function () {});
    } catch (_) {}
  }
  window.addEventListener('online', reportOnlineState);
  window.addEventListener('offline', reportOnlineState);
  window.addEventListener('focus', reportOnlineState);
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden) { reportOnlineState(); }
  });
  // 安卓 WebView 切网时 online 事件经常不触发，前台定时补报一次兜底
  TimerHub.every('ppt.online', 30000, reportOnlineState, { pauseOffline: false });

  window.HFUTLivePpt = { openSettings: openSettings, poll: poll,
                       refreshFaceSetting: refreshFaceSetting };
})();