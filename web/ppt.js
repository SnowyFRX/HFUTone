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

  function toast(msg, kind) {
    var wrap = $('toasts');
    if (!wrap) { return; }
    var el = document.createElement('div');
    el.className = 'toast' + (kind ? ' is-' + kind : '');
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(function () { el.classList.add('is-out'); }, 2600);
    setTimeout(function () { el.remove(); }, 3100);
  }

  var S = {
    cfg: null, st: null, ws: null, retry: 0,
    wasRunning: false, got: 0, t0: 0, fps: 0, drew: false, lag: 0, lagN: 0
  };

  /* ------------------------------------------------------------ 设置 */
  var backdrop = $('settingsBackdrop');

  var cxLocations = [];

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
    if ($('setYktAiAuto')) { $('setYktAiAuto').checked = !!yktcfg.aiAutoAnswer; }

    // 学习通签到自动化
    var cxcfg = (s.cx || {});
    if ($('setCxScanInactive') && !$('setCxScanInactive').dataset.wired) {
      $('setCxScanInactive').dataset.wired = '1';
      $('setCxScanInactive').addEventListener('change', function () {
        saveSettings({ cx: { scanInactive: this.checked } },
                     this.checked ? '会连未激活课程一起扫' : '已跳过未激活课程，刷新更快');
      });
    }
    if ($('setCxAutoScan')) { $('setCxAutoScan').checked = cxcfg.autoScan !== false; }
    if ($('setCxAutoSign')) { $('setCxAutoSign').checked = !!cxcfg.autoSign; }
    if ($('setCxAutoLiveQr')) { $('setCxAutoLiveQr').checked = cxcfg.autoLiveQr !== false; }
    if ($('setCxScanInactive')) { $('setCxScanInactive').checked = cxcfg.scanInactive !== false; }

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
      deepseek: { protocol: 'openai', baseUrl: 'https://api.deepseek.com/v1', model: 'deepseek-chat' },
      qwen: { protocol: 'openai', baseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus' },
      zhipu: { protocol: 'openai', baseUrl: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-flash' },
      siliconflow: { protocol: 'openai', baseUrl: 'https://api.siliconflow.cn/v1', model: 'Qwen/Qwen2.5-7B-Instruct' },
      openai: { protocol: 'openai', baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini' },
      anthropic: { protocol: 'anthropic', baseUrl: 'https://api.anthropic.com/v1', model: 'claude-3-5-haiku-latest' },
      gemini: { protocol: 'gemini', baseUrl: 'https://generativelanguage.googleapis.com/v1beta', model: 'gemini-2.5-flash' }
    };
    var aiPlaceholders = {
      openai: { baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini', key: 'sk-...' },
      anthropic: { baseUrl: 'https://api.anthropic.com/v1', model: 'claude-3-5-haiku-latest', key: 'sk-ant-...' },
      gemini: { baseUrl: 'https://generativelanguage.googleapis.com/v1beta', model: 'gemini-2.5-flash', key: 'AIza...' },
      'openai-responses': { baseUrl: 'https://api.openai.com/v1', model: 'gpt-4o-mini', key: 'sk-...' }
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
    if ($('setAiKey')) { $('setAiKey').value = aiCfg.apiKey || ''; }
    if ($('setAiSub')) {
      $('setAiSub').textContent = aiCfg.apiKey
        ? ('已配置 · ' + (aiCfg.model || '未选模型'))
        : '未配置 API Key';
    }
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
      });
    }
    if ($('setAiProtocol') && !$('setAiProtocol').dataset.wired) {
      $('setAiProtocol').dataset.wired = '1';
      $('setAiProtocol').addEventListener('change', function () {
        clearAiModelPick();
        syncAiPlaceholders(this.value);
      });
    }
    if ($('setAiSave') && !$('setAiSave').dataset.wired) {
      $('setAiSave').dataset.wired = '1';
      $('setAiSave').addEventListener('click', function () {
        var patch = {
          ai: {
            provider: ($('setAiProvider') && $('setAiProvider').value) || 'deepseek',
            protocol: ($('setAiProtocol') && $('setAiProtocol').value) || 'openai',
            baseUrl: ($('setAiBaseUrl') && $('setAiBaseUrl').value.trim()) || '',
            model: ($('setAiModel') && $('setAiModel').value.trim()) || '',
            apiKey: ($('setAiKey') && $('setAiKey').value.trim()) || ''
          }
        };
        saveSettings(patch, 'AI 配置已保存');
        if ($('setAiSub')) {
          $('setAiSub').textContent = patch.ai.apiKey ? ('已配置 · ' + (patch.ai.model || '已就绪')) : '未配置 API Key';
        }
      });
    }
    if ($('setAiTest') && !$('setAiTest').dataset.wired) {
      $('setAiTest').dataset.wired = '1';
      $('setAiTest').addEventListener('click', function () {
        var btn = $('setAiTest');
        var st = $('setAiStatus');
        btn.disabled = true;
        btn.textContent = '测试中…';
        if (st) { st.className = 'set-hint'; st.textContent = '正在测试接口连通性…'; }
        api('/api/ai/test', {
          protocol: ($('setAiProtocol') && $('setAiProtocol').value) || 'openai',
          baseUrl: ($('setAiBaseUrl') && $('setAiBaseUrl').value.trim()) || '',
          model: ($('setAiModel') && $('setAiModel').value.trim()) || '',
          apiKey: ($('setAiKey') && $('setAiKey').value.trim()) || ''
        }).then(function (d) {
          btn.disabled = false;
          btn.textContent = '测试连通';
          if (d && d.ok) {
            if (st) { st.className = 'set-hint is-ok'; st.textContent = '✓ 连接正常（模型：' + (d.model || '') + '，回复：' + (d.reply || 'ok') + '）'; }
            toast('AI 接口连接正常', 'ok');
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
  }

  var cachedCourseOpts = null;
  function loadCourseOptions() {
    var sel = $('setRuleCourse');
    if (!sel) { return; }
    if (cachedCourseOpts && cachedCourseOpts.length) { return; }
    fetch('/api/cx/courses?force=1', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        var list = (d && d.ok && d.courses) ? d.courses : [];
        cachedCourseOpts = list;
        while (sel.firstChild) { sel.removeChild(sel.firstChild); }
        var ph = document.createElement('option');
        ph.value = '';
        ph.textContent = list.length ? '选择要定制策略的课程…' : '请先登录学习通以加载课程';
        sel.appendChild(ph);
        list.forEach(function (c) {
          var opt = document.createElement('option');
          opt.value = c.courseId;
          opt.textContent = c.name + (c.inactive ? '（未激活）' : '')
            + (c.from === 'ykt' ? '（雨课堂）' : (c.from === 'jw' ? '（教务课表）' : ''))
            + (c.teacher ? (' · ' + c.teacher) : '');
          opt.dataset.name = c.name;
          sel.appendChild(opt);
        });
      })
      .catch(function () {});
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
        var opt = courseSel.options[courseSel.selectedIndex];
        var cname = (opt && opt.dataset && opt.dataset.name) || (opt ? opt.textContent : cid);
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
        $('settingsMsg').textContent = '没能写入配置';
      }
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
        } else {
          faceMetaCache = '';
          if (img) { img.removeAttribute('src'); img.hidden = true; }
          if (none) { none.hidden = false; }
          if (viewBtn) { viewBtn.classList.remove('has-img'); }
          if (statusEl) { statusEl.textContent = '未保存本机人脸底图'; }
          if (metaEl) { metaEl.textContent = '刷脸签到时勾选「存为本机底图」，或直接点下方按钮上传/拍照保存'; }
          if (zoomBtn) { zoomBtn.hidden = true; }
          if (clearBtn) { clearBtn.hidden = true; }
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

  function openSettings() {
    loadSettings();
    refreshFaceSetting();
    refreshAndroidPerms();
    backdrop.classList.add('open');
    // 有未装的新版就落到「其他」档——「关于」在那儿，别让人自己翻
    if (window.__updatePending) {
      var tab = document.querySelector('.set-tab[data-pane="misc"]');
      if (tab && !tab.classList.contains('is-on')) { tab.click(); }
    }
    setTimeout(function () { var f = $('setAutoPlay'); if (f) { f.focus(); } }, 30);
  }

  function closeSettings() {
    backdrop.classList.remove('open');
  }

  if (backdrop) {
    backdrop.addEventListener('click', function (e) {
      if (e.target === backdrop) { closeSettings(); }
    });
    $('settingsDone').addEventListener('click', closeSettings);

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

    // 设置分档：直播 / 签到 / 其他。安卓没有直播那档，按钮由 CSS 隐藏。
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
        saveSettings({ ykt: { autoSign: this.checked } },
          this.checked ? '已开启雨课堂自动签到' : '已关闭雨课堂自动签到');
      });
    }
    if ($('setYktAiAuto')) {
      $('setYktAiAuto').addEventListener('change', function () {
        saveSettings({ ykt: { aiAutoAnswer: this.checked } },
          this.checked ? '已开启雨课堂 AI 自动作答（按时限自动提交，至少留 30 秒）' : '已关闭雨课堂 AI 自动作答');
      });
    }
    if ($('setCxAutoScan')) {
      $('setCxAutoScan').addEventListener('change', function () {
        saveSettings({ cx: { autoScan: this.checked } },
          this.checked ? '已开启自动刷新签到' : '已关闭自动刷新签到');
      });
    }
    if ($('setCxAutoSign')) {
      $('setCxAutoSign').addEventListener('change', function () {
        var on = this.checked;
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
          if (d && d.state) { renderAutoSign(d.state); }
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
    var faceClear = $('setCxFaceClear');
    var faceInput = $('setCxFaceInput');
    var zoomBd = $('cxFaceZoomBackdrop');
    var zoomClose = $('cxFaceZoomClose');
    if (faceView) { faceView.addEventListener('click', openFaceZoom); }
    if (faceZoom) { faceZoom.addEventListener('click', openFaceZoom); }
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
    if (e.key === 'Escape' && backdrop && backdrop.classList.contains('open')) {
      closeSettings();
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
    streamUrl: '',
    streams: [],
    stoppedByUser: false,
    scripts: {}
  };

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
    if (NV.player) {
      try { NV.player.pause(); } catch (_) {}
      try { NV.player.unload(); } catch (_) {}
      try { NV.player.detachMediaElement(); } catch (_) {}
      try { NV.player.destroy(); } catch (_) {}
      NV.player = null;
    }
    if (NV.hlsRetryTimer) {
      clearTimeout(NV.hlsRetryTimer);
      NV.hlsRetryTimer = 0;
    }
    if (NV.hls) {
      try { NV.hls.destroy(); } catch (_) {}
      NV.hls = null;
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
  }

  function updateNativeMetrics() {
    if (!NV.active || !videoEl || !videoEl.videoWidth) { return; }
    if (!S.drew) {
      S.drew = true;
      if (stage) { stage.classList.add('is-live'); }
      setEmpty('', false);
    }
    if (stat) {
      var tag = NV.mode === 'flv' ? 'FLV 低延迟' : 'HLS 兜底';
      stat.textContent = tag + ' · ' + videoEl.videoWidth + '×' + videoEl.videoHeight;
    }
    if (lagEl && videoEl.buffered && videoEl.buffered.length) {
      var end = videoEl.buffered.end(videoEl.buffered.length - 1);
      var lagMs = Math.max(0, Math.round((end - videoEl.currentTime) * 1000));
      lagEl.hidden = false;
      lagEl.textContent = '缓冲 ' + lagMs + ' ms';
      window.__pptLatency = { ms: lagMs, n: 1, mode: NV.mode };
    }
  }

  if (videoEl) {
    videoEl.addEventListener('playing', updateNativeMetrics);
    videoEl.addEventListener('timeupdate', updateNativeMetrics);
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
        renderChannelPills(NV.streams);
        var hasFf = !!(S.st && S.st.hub && S.st.hub.hasFfmpeg);
        startNativeStream(st, hasFf);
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
    videoEl.muted = !st.withAudio;
    NV.active = true;
    NV.mode = 'hls';
    NV.streamUrl = st.hls;
    if (channelsBar && NV.streams.length > 1) { channelsBar.hidden = false; }
    if (btnStop) { btnStop.hidden = false; }
    if (liveTitleEl) { liveTitleEl.textContent = formatLiveTitle(st.name || 'PPT'); }
    loadVendorScript('vendor/hls.light.min.js', 'Hls', function (ok) {
      if (!NV.active || NV.streamUrl !== st.hls) { return; }
      if (ok && window.Hls && window.Hls.isSupported()) {
        var hls = new window.Hls({
          lowLatencyMode: true,
          liveSyncDurationCount: 2,
          liveMaxLatencyDurationCount: 4
        });
        var hlsRetries = 0;
        NV.hls = hls;
        hls.loadSource(proxyUrl);
        hls.attachMedia(videoEl);
        hls.on(window.Hls.Events.MANIFEST_PARSED, function () {
          hlsRetries = 0;
          NV.lastError = '';
          videoEl.play().catch(function () {});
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
          S.drew = false;
          setEmpty(NV.lastError, true);
        });
      } else if (videoEl.canPlayType && videoEl.canPlayType('application/vnd.apple.mpegurl')) {
        videoEl.src = proxyUrl;
        videoEl.play().catch(function () {});
      }
    });
  }

  function startNativeStream(st, hasFfmpeg) {
    if (!videoEl || !st || !canPlayNativeVideo) { return false; }
    var target = (canPlayH264Mse && hasFfmpeg && st.rtmp) ? st.rtmp : (st.hls || '');
    if (!target) { return false; }
    if (NV.active && NV.streamUrl === target) { return true; }
    teardown(true);
    if (channelsBar && NV.streams.length > 1) { channelsBar.hidden = false; }
    if (btnStop) { btnStop.hidden = false; }
    if (canPlayH264Mse && hasFfmpeg && st.rtmp) {
      var flvUrl = '/api/live/flv?channel=' + encodeURIComponent(st.key || 'ppt')
        + '&audio=' + (st.withAudio ? '1' : '0')
        + '&url=' + encodeURIComponent(st.rtmp);
      if (canvas) { canvas.hidden = true; }
      videoEl.hidden = false;
      videoEl.muted = !st.withAudio;
      NV.active = true;
      NV.mode = 'flv';
      NV.streamUrl = st.rtmp;
      if (liveTitleEl) { liveTitleEl.textContent = formatLiveTitle(st.name || 'PPT'); }
      loadVendorScript('vendor/mpegts.min.js', 'mpegts', function (ok) {
        if (!NV.active || NV.streamUrl !== st.rtmp) { return; }
        if (!ok || !window.mpegts || !window.mpegts.isSupported()) {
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
          liveBufferLatencyMaxLatency: 1.8,
          liveBufferLatencyMinRemain: 0.4
        });
        NV.player = p;
        p.attachMediaElement(videoEl);
        p.load();
        var playPromise = p.play();
        if (playPromise && playPromise.catch) {
          playPromise.catch(function () {
            videoEl.muted = true;
            videoEl.play().catch(function () {});
          });
        }
        p.on(window.mpegts.Events.ERROR, function () {
          if (st.hls) { startHlsFallback(st); }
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
    var cv = document.createElement('canvas');
    cv.width = w;
    cv.height = h;
    cv.getContext('2d').drawImage(src, 0, 0, w, h);
    try { return cv.toDataURL('image/jpeg', 0.9); } catch (_) { return ''; }
  };

  function sideOpen() {
    var el = $('viewYkt');
    return !!el && el.classList.contains('is-open');
  }

  function setEmpty(text, showButton) {
    if (emptyText && text) { emptyText.textContent = text; }
    if (btnStart) { btnStart.hidden = !showButton; }
  }

  // 点画面放大：卡片只有 310px 宽，1080p 的 PPT 小字要铺满窗口才看得清。
  // canvas 本身搬到放大层里（同一块画布，搬运不丢像素），关掉再搬回卡片。
  var zoomLayer = $('liveZoom');
  var zoomCanvas = $('liveZoomCanvas');

  function setZoom(on) {
    if (!zoomLayer) { return; }
    zoomOn = !!on;
    if (NV.active && videoEl) {
      if (zoomOn) {
        if (zoomCanvas) { zoomCanvas.hidden = true; }
        zoomLayer.hidden = false;
        zoomLayer.appendChild(videoEl);
        zoomLayer.classList.add('is-on');
      } else {
        if (stage && videoEl.parentNode !== stage) { stage.insertBefore(videoEl, stage.firstChild); }
        if (zoomCanvas) { zoomCanvas.hidden = false; }
        zoomLayer.hidden = true;
        zoomLayer.classList.remove('is-on');
      }
      return;
    }
    if (!canvas) { return; }
    if (zoomOn) {
      zoomLayer.hidden = false;
      zoomCanvas.width = canvas.width;
      zoomCanvas.height = canvas.height;
      zoomCtx.drawImage(canvas, 0, 0);
      zoomLayer.classList.add('is-on');
    } else {
      zoomLayer.hidden = true;
      zoomLayer.classList.remove('is-on');
    }
  }

  if (stage) {
    stage.addEventListener('click', function () {
      if (!stage.classList.contains('is-live')) { return; }
      setZoom(!zoomOn);
    });
  }
  if (zoomLayer) {
    zoomLayer.addEventListener('click', function () { setZoom(false); });
  }

  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && zoomOn) { setZoom(false); }
  }, true);

  function paintFrame(buf) {
    if (!buf || !buf.byteLength) { return; }

    // 服务端在每帧前面塞了 8 字节小端 double：这帧从 ffmpeg 管道出来的时刻。
    // 拿它减当前时间，就是"ffmpeg 出图 → 画到 canvas 上"的真实延迟。
    var lagMs = -1;
    var img = buf;
    if (buf.byteLength > 8) {
      try {
        var stamp = new DataView(buf, 0, 8).getFloat64(0, true);
        if (stamp > 1e9) {
          lagMs = (Date.now() / 1000 - stamp) * 1000;
          img = buf.slice(8);
        }
      } catch (err) { lagMs = -1; }
    }
    var blob = new Blob([img], { type: 'image/jpeg' });

    function put(bmp, w, h, close) {
      if (!w || !h) { return; }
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
      } catch (err) { return; }
      if (close && bmp.close) { bmp.close(); }
      if (!S.drew) {
        S.drew = true;
        stage.classList.add('is-live');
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
        put(bmp, bmp.width, bmp.height, true);
      }).catch(function () { viaImage(blob, put); });
    } else {
      viaImage(blob, put);
    }
  }

  function viaImage(blob, put) {
    var url = URL.createObjectURL(blob);
    var img = new Image();
    img.onload = function () {
      put(img, img.naturalWidth, img.naturalHeight, false);
      URL.revokeObjectURL(url);
    };
    img.onerror = function () { URL.revokeObjectURL(url); };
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
    if (zoomOn) { setZoom(false); }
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
    if (stat) { stat.textContent = '—'; }
    if (lagEl) { lagEl.hidden = true; lagEl.textContent = '—'; }
    S.lag = 0;
    S.lagN = 0;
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
    ws.onmessage = function (ev) { paintFrame(ev.data); };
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
    var hasFf = !!(d.hub && d.hub.hasFfmpeg);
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
        startNativeStream(chosen, hasFf);
      }
      if (!S.wasRunning && !sideOpen() && window.HFUTYkt && window.HFUTYkt.setSide) {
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
      // 第一次真的接上画面时，把侧栏打开——卡片在里面
      if (!S.wasRunning && !sideOpen() && window.HFUTYkt && window.HFUTYkt.setSide) {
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
        if (canPlayNativeVideo && d.streams && d.streams.length) {
          renderChannelPills(d.streams);
          var chosen = d.streams.filter(function (x) { return x.key === NV.channelKey; })[0] || d.streams[0];
          startNativeStream(chosen, !!(d.hub && d.hub.hasFfmpeg));
          if (btnStop) { btnStop.hidden = false; }
          if (meta) { meta.textContent = '直播中'; }
        }
        if (!isAndroidUa) { poll(); }
      } else {
        var errMsg = (d && d.error) || '没有可拉取的画面';
        NV.lastError = errMsg;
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
    isPlaying: function () { return NV.active; },
    getLastError: function () { return NV.lastError || ''; },
    enterFullscreen: function () {
      var target = (NV.active && videoEl) ? videoEl : stage;
      if (!target) { return; }
      var req = target.requestFullscreen || target.webkitRequestFullscreen;
      if (typeof req === 'function') {
        try {
          var p = req.call(target);
          if (p && p.then) {
            p.then(function () {
              if (screen.orientation && screen.orientation.lock) {
                screen.orientation.lock('landscape').catch(function () {});
              }
            }).catch(function () { setZoom(true); });
            return;
          }
          if (screen.orientation && screen.orientation.lock) {
            screen.orientation.lock('landscape').catch(function () {});
          }
          return;
        } catch (_) {}
      }
      setZoom(true);
    }
  };

  var isAndroidUa = document.body.classList.contains('is-android')
    || /Android/i.test(navigator.userAgent || '');
  if (card && !isAndroidUa) {
    poll();
    setInterval(function () {
      if (!document.hidden) { poll(); }
    }, 3000);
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
    }
  }
  window.HFUTRefreshPerms = refreshAndroidPerms;

  /* ------------------------------------------------ 自动签到守护状态条 */
  var asPanel = $('autoSignPanel');
  var asLastId = 0;
  var asInit = false;
  var asQuickEvent = null;

  function openNeedAction(ev) {
    if (!ev || !ev.refId) { return; }
    if (ev.platform === 'cx') {
      if (window.HFUTCx && window.HFUTCx.signById) {
        window.HFUTCx.signById(ev.refId, ev.item || null);
      }
    } else if (ev.platform === 'ykt') {
      var tabYkt = $('tabYkt');
      if (tabYkt) { tabYkt.click(); }
    }
  }

  function renderAutoSign(d) {
    if (!asPanel || !d || d.ok === false) { return; }
    var dot = $('autoSignDot');
    var title = $('autoSignTitle');
    var meta = $('autoSignMeta');
    var box = $('autoSignEvents');
    var quickBtn = $('autoSignQuickBtn');
    var active = !!(d.cxAutoSign || d.yktAutoSign);
    var st = d.stats || {};

    if (dot) {
      dot.className = 'dot' + (active ? ' ok' : '');
    }
    if (window.HFUTMobileSyncGuard) {
      window.HFUTMobileSyncGuard(d);
    }
    if (title) {
      title.textContent = '';
      title.appendChild(document.createTextNode(active ? '签到守护 · 已开启' : '签到守护 · 未开启'));
      if (st.needAction) {
        var cnt = document.createElement('span');
        cnt.className = 'autosign-need-pill';
        cnt.textContent = st.needAction + ' 待处理';
        title.appendChild(cnt);
      }
    }
    if (meta) {
      var effSec = d.effectiveCxPollSec || d.pollIntervalSec || 180;
      var parts = [
        '学习通：' + (d.cxAutoSign ? '开' : '关'),
        '雨课堂：' + (d.yktAutoSign ? '开' : '关'),
        d.imConnected ? ('后端IM在线 · 兜底 ' + effSec + 's') : ('IM重连中 · 降级 ' + effSec + 's'),
        '已签 ' + (st.signed || 0)
      ];
      if (d.scheduleLabel) { parts.push(d.scheduleLabel); }
      if (st.imTriggered) { parts.push('IM 秒签 ' + st.imTriggered); }
      if (d.webhookConfigured) { parts.push('推送已配'); }
      meta.textContent = parts.join(' · ');
    }

    var events = d.events || [];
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
          toast('[AI作答] ' + latest.name + (latest.detail ? (' · ' + latest.detail) : ''), 'ok');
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
          else if (nTr.indexOf('AI') >= 0 || nNm.indexOf('新题') >= 0 || nDt.indexOf('新题') >= 0 || nDt.indexOf('主观题') >= 0 || nDt.indexOf('作答') >= 0) { nHead = '随堂题提醒'; }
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
      if (ev.status === 'notice') {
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
    setInterval(function () {
      if (!document.hidden) { refreshAutoSignState(); }
    }, 12000);
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden) { refreshAutoSignState(); }
    });
  }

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
  setInterval(function () {
    if (!document.hidden) { reportOnlineState(); }
  }, 30000);

  window.refreshAutoSignState = refreshAutoSignState;
  window.HFUTLivePpt = { openSettings: openSettings, poll: poll };
})();