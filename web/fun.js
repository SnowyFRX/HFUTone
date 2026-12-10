/* ============================================================================
   fun.js —— HFUTone 趣味彩蛋模块（零外部依赖，绝不干扰核心签到主流程）

   包含 5 个克制灵动的小功能：
     1. 签到战报 & 复古车票风 PNG 导出（吃 /api/autosign/report）
     2. 签到成功提示音（Web Audio API 纯代码合成：电子木鱼「功德+1」/ 风铃 / 8-bit 金币）
     3. 签到成就徽章（6 枚成就，解锁状态随战报展示）
     4. 今日早八黄历（每日固定一条，点击可换一签）
     5. 桌面端「本节下课进度条」（按合工大作息时间表实时显示本节进度）
   ========================================================================== */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var SOUND_KEY = 'hfutone.signSound';
  var audioCtx = null;
  var lastReport = null;

  /* ------------------------------------------------------ 1. Web Audio 音效 */
  function getSoundMode() {
    try { return localStorage.getItem(SOUND_KEY) || 'off'; } catch (e) { return 'off'; }
  }

  function setSoundMode(mode) {
    try { localStorage.setItem(SOUND_KEY, mode || 'off'); } catch (e) {}
  }

  function ensureAudio() {
    var AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) { return null; }
    if (!audioCtx) { audioCtx = new AC(); }
    if (audioCtx.state === 'suspended') {
      try { audioCtx.resume(); } catch (e) {}
    }
    return audioCtx;
  }

  function floatMerit() {
    var el = document.createElement('div');
    el.className = 'fun-merit-float';
    el.textContent = '功德 +1';
    document.body.appendChild(el);
    setTimeout(function () { el.remove(); }, 1050);
  }

  function playSound(forceMode) {
    var mode = forceMode || getSoundMode();
    if (!mode || mode === 'off') { return; }
    var ctx = ensureAudio();
    if (!ctx) { return; }
    var now = ctx.currentTime;

    if (mode === 'woodfish') {
      // 电子木鱼：空灵木质双谐波敲击 + 轻柔泛音
      var osc = ctx.createOscillator();
      var osc2 = ctx.createOscillator();
      var g = ctx.createGain();
      osc.type = 'sine';
      osc2.type = 'triangle';
      osc.frequency.setValueAtTime(520, now);
      osc.frequency.exponentialRampToValueAtTime(215, now + 0.09);
      osc2.frequency.setValueAtTime(1040, now);
      osc2.frequency.exponentialRampToValueAtTime(420, now + 0.06);
      g.gain.setValueAtTime(0.001, now);
      g.gain.linearRampToValueAtTime(0.32, now + 0.008);
      g.gain.exponentialRampToValueAtTime(0.001, now + 0.24);
      osc.connect(g);
      osc2.connect(g);
      g.connect(ctx.destination);
      osc.start(now);
      osc2.start(now);
      osc.stop(now + 0.26);
      osc2.stop(now + 0.26);
      floatMerit();
      return;
    }

    if (mode === 'chime') {
      // 清脆风铃：大三和弦双音轻敲
      [880, 1318.5].forEach(function (freq, idx) {
        var o = ctx.createOscillator();
        var g = ctx.createGain();
        o.type = 'sine';
        var t = now + idx * 0.09;
        o.frequency.setValueAtTime(freq, t);
        g.gain.setValueAtTime(0.001, t);
        g.gain.linearRampToValueAtTime(0.20, t + 0.01);
        g.gain.exponentialRampToValueAtTime(0.001, t + 0.45);
        o.connect(g);
        g.connect(ctx.destination);
        o.start(t);
        o.stop(t + 0.48);
      });
      return;
    }

    if (mode === 'coin') {
      // 复古 8-bit 吃金币：B5 -> E6 方波双音
      var o = ctx.createOscillator();
      var g = ctx.createGain();
      o.type = 'square';
      o.frequency.setValueAtTime(987.77, now);
      o.frequency.setValueAtTime(1318.51, now + 0.08);
      g.gain.setValueAtTime(0.001, now);
      g.gain.linearRampToValueAtTime(0.12, now + 0.008);
      g.gain.exponentialRampToValueAtTime(0.001, now + 0.34);
      o.connect(g);
      g.connect(ctx.destination);
      o.start(now);
      o.stop(now + 0.36);
    }
  }

  /* ------------------------------------------------------ 2. 今日早八黄历 */
  var ALMANAC = [
    { yi: '开启自动守护、坐后排', ji: '手滑清理后台进程' },
    { yi: '提前十分钟热好咖啡', ji: '裸奔进教室不看群' },
    { yi: '信任 IM 实时秒签', ji: '早八闹钟设成静音' },
    { yi: '顺手清一遍过期记忆', ji: '在信号死角刷新课表' },
    { yi: '把手机放进电池白名单', ji: '上完课忘记看战报' },
    { yi: '带充电宝去西二教', ji: '临时抱佛脚找二维码' },
    { yi: '静心听讲、偶尔摸鱼', ji: '以为这节课不点名' },
    { yi: '早睡二十分钟', ji: '凌晨两点调教务系统' }
  ];
  var almanacOffset = 0;

  function pickAlmanac() {
    var d = new Date();
    var seed = d.getFullYear() * 10000 + (d.getMonth() + 1) * 100 + d.getDate();
    return ALMANAC[(seed + almanacOffset) % ALMANAC.length];
  }

  function renderAlmanac() {
    var el = $('funAlmanac');
    if (!el) { return; }
    var a = pickAlmanac();
    el.textContent = '今日黄历 · 宜：' + a.yi + ' · 忌：' + a.ji;
  }

  /* ------------------------------------------------ 3. 桌面端本节下课进度条 */
  // 直接读桌面端真实课表的 startTime，默认课长 100 分钟（无 endTime 时按 startTime + 100min）
  var CLASS_DURATION_MS = 100 * 60 * 1000;

  function parseCourseTime(raw) {
    if (!raw) { return 0; }
    if (typeof raw === 'number' && isFinite(raw)) {
      return raw > 1e12 ? raw : raw * 1000;
    }
    var s = String(raw).trim();
    if (/^\d{10,13}$/.test(s)) {
      var n = Number(s);
      return n > 1e12 ? n : n * 1000;
    }
    var m = s.match(/(\d{4})[-/](\d{1,2})[-/](\d{1,2})[T\s]+(\d{1,2}):(\d{2})(?::(\d{2}))?/);
    if (m) {
      return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]),
                      Number(m[4]), Number(m[5]), Number(m[6] || 0)).getTime();
    }
    var t = Date.parse(s);
    return isNaN(t) ? 0 : t;
  }

  function tickClassProgress() {
    var wrap = $('funClassProg');
    if (!wrap || document.body.classList.contains('is-android')) { return; }
    var courses = (window.HFUTLive && window.HFUTLive.getCourses)
      ? window.HFUTLive.getCourses() : [];
    var now = Date.now();
    var cur = null;
    for (var i = 0; i < courses.length; i++) {
      var c = courses[i];
      if (!c) { continue; }
      var st = parseCourseTime(c.startTime);
      if (!st) { continue; }
      var ed = parseCourseTime(c.endTime) || (st + CLASS_DURATION_MS);
      if (now >= st && now < ed) {
        cur = { name: String(c.name || '当前课程').slice(0, 14), start: st, end: ed };
        break;
      }
    }
    if (!cur) {
      wrap.hidden = true;
      return;
    }
    var pct = Math.max(0, Math.min(100, Math.round((now - cur.start) * 100 / (cur.end - cur.start))));
    var left = Math.max(1, Math.ceil((cur.end - now) / 60000));
    wrap.hidden = false;
    var bar = $('funClassProgBar');
    var txt = $('funClassProgText');
    if (bar) { bar.style.width = pct + '%'; }
    if (txt) {
      txt.textContent = cur.name + ' · 已过 ' + pct + '% · 距下课 ' + left + ' 分钟';
    }
  }

  /* ------------------------------------------- 4. 签到战报 & 成就徽章弹层 */
  function renderReport(d) {
    lastReport = d;
    var titleEl = $('funRepTitle');
    var subEl = $('funRepSub');
    if (titleEl) { titleEl.textContent = d.title || '静待开课'; }
    if (subEl) {
      subEl.textContent = '近 30 天持久化记录 · 已解锁 ' + (d.unlockedCount || 0)
        + '/' + ((d.badges && d.badges.length) || 6) + ' 枚徽章';
    }

    var metrics = $('funRepMetrics');
    if (metrics) {
      while (metrics.firstChild) { metrics.removeChild(metrics.firstChild); }
      var items = [
        { k: '累计签上', v: String(d.totalSigned || 0) + ' 次' },
        { k: '签到成功率', v: String(d.successRate != null ? d.successRate : 100) + '%' },
        { k: '守住早八', v: String(d.earlyEight || 0) + ' 节' },
        { k: 'IM 秒签', v: String(d.imSigned || 0) + ' 次' }
      ];
      items.forEach(function (it) {
        var card = document.createElement('div');
        card.className = 'fun-metric';
        var v = document.createElement('b');
        v.textContent = it.v;
        var k = document.createElement('span');
        k.textContent = it.k;
        card.appendChild(v);
        card.appendChild(k);
        metrics.appendChild(card);
      });
    }

    var topBox = $('funRepTop');
    if (topBox) {
      while (topBox.firstChild) { topBox.removeChild(topBox.firstChild); }
      var list = d.topCourses || [];
      if (!list.length) {
        var empty = document.createElement('p');
        empty.className = 'set-hint';
        empty.textContent = '还没有签到记录，开启自动守护后这里会自动统计最爱点名的课。';
        topBox.appendChild(empty);
      } else {
        var maxC = Math.max(1, list[0].count || 1);
        list.forEach(function (c, idx) {
          var row = document.createElement('div');
          row.className = 'fun-top-row';
          var head = document.createElement('div');
          head.className = 'fun-top-head';
          var nm = document.createElement('span');
          nm.textContent = (idx + 1) + '. ' + c.name;
          var ct = document.createElement('em');
          ct.textContent = c.count + ' 次';
          head.appendChild(nm);
          head.appendChild(ct);

          var track = document.createElement('div');
          track.className = 'fun-top-track';
          var fill = document.createElement('div');
          fill.className = 'fun-top-fill';
          fill.style.width = Math.max(14, Math.round(c.count * 100 / maxC)) + '%';
          track.appendChild(fill);

          row.appendChild(head);
          row.appendChild(track);
          topBox.appendChild(row);
        });
      }
    }

    var badgeBox = $('funRepBadges');
    if (badgeBox) {
      while (badgeBox.firstChild) { badgeBox.removeChild(badgeBox.firstChild); }
      (d.badges || []).forEach(function (b) {
        var tile = document.createElement('div');
        tile.className = 'fun-badge' + (b.unlocked ? ' is-on' : '');
        var ico = document.createElement('span');
        ico.className = 'fun-badge-ico';
        ico.textContent = b.icon || '✦';
        var nm = document.createElement('b');
        nm.textContent = b.name || '';
        var desc = document.createElement('em');
        desc.textContent = b.desc || '';
        tile.appendChild(ico);
        tile.appendChild(nm);
        tile.appendChild(desc);
        badgeBox.appendChild(tile);
      });
    }
  }

  function exportReportPng() {
    if (!lastReport) { return; }
    var d = lastReport;
    var W = 720, H = 900;
    var cv = document.createElement('canvas');
    cv.width = W;
    cv.height = H;
    var g = cv.getContext('2d');
    if (!g) { return; }

    // 暖奶油纸面底色 + 顶部珊瑚晨光
    g.fillStyle = '#f7f4ed';
    g.fillRect(0, 0, W, H);
    var grad = g.createRadialGradient(140, 60, 10, 140, 60, 420);
    grad.addColorStop(0, 'rgba(204, 120, 92, 0.18)');
    grad.addColorStop(1, 'rgba(204, 120, 92, 0)');
    g.fillStyle = grad;
    g.fillRect(0, 0, W, H);

    // 外框
    g.strokeStyle = 'rgba(28, 28, 28, 0.12)';
    g.lineWidth = 2;
    g.strokeRect(32, 32, W - 64, H - 64);

    g.fillStyle = '#a9583e';
    g.font = '600 18px "Segoe UI", "PingFang SC", sans-serif';
    g.fillText('HFUTONE · SIGN-IN REPORT', 64, 92);

    g.fillStyle = '#1c1c1c';
    g.font = '700 44px "Segoe UI", "PingFang SC", sans-serif';
    g.fillText(d.title || '签到战报', 64, 152);

    g.fillStyle = '#8a8578';
    g.font = '400 20px "Segoe UI", "PingFang SC", sans-serif';
    var totalBadges = (d.badges && d.badges.length) || 6;
    g.fillText('近 30 天签到成绩单 · 解锁 ' + (d.unlockedCount || 0) + '/' + totalBadges + ' 枚徽章', 64, 192);

    // 4 格核心指标
    var cards = [
      ['累计签上', (d.totalSigned || 0) + ' 次'],
      ['成功率', (d.successRate != null ? d.successRate : 100) + '%'],
      ['守住早八', (d.earlyEight || 0) + ' 节'],
      ['IM 秒签', (d.imSigned || 0) + ' 次']
    ];
    for (var i = 0; i < cards.length; i++) {
      var col = i % 2, row = Math.floor(i / 2);
      var x = 64 + col * 304, y = 232 + row * 124;
      g.fillStyle = 'rgba(255, 255, 255, 0.85)';
      g.fillRect(x, y, 284, 104);
      g.strokeStyle = 'rgba(28, 28, 28, 0.08)';
      g.lineWidth = 1.5;
      g.strokeRect(x, y, 284, 104);
      g.fillStyle = '#1c1c1c';
      g.font = '700 34px Consolas, monospace';
      g.fillText(cards[i][1], x + 22, y + 54);
      g.fillStyle = '#8a8578';
      g.font = '400 18px "Segoe UI", "PingFang SC", sans-serif';
      g.fillText(cards[i][0], x + 22, y + 84);
    }

    // 最爱点名课程
    g.fillStyle = '#1c1c1c';
    g.font = '600 22px "Segoe UI", "PingFang SC", sans-serif';
    g.fillText('高频签到课程', 64, 526);
    var top = d.topCourses || [];
    if (!top.length) {
      g.fillStyle = '#8a8578';
      g.font = '400 18px "Segoe UI", "PingFang SC", sans-serif';
      g.fillText('暂无记录，开启守护后自动生成', 64, 566);
    } else {
      top.forEach(function (c, idx) {
        var yy = 568 + idx * 46;
        g.fillStyle = '#3d3d3a';
        g.font = '500 20px "Segoe UI", "PingFang SC", sans-serif';
        g.fillText((idx + 1) + '. ' + String(c.name || '').slice(0, 18), 64, yy);
        g.fillStyle = '#a9583e';
        g.font = '600 20px Consolas, monospace';
        g.fillText(c.count + ' 次', 575, yy);
      });
    }

    // 底部印章
    g.strokeStyle = 'rgba(28, 28, 28, 0.10)';
    g.beginPath();
    g.moveTo(64, 750);
    g.lineTo(W - 64, 750);
    g.stroke();
    g.fillStyle = '#8a8578';
    g.font = '400 17px "Segoe UI", "PingFang SC", sans-serif';
    var a = pickAlmanac();
    g.fillText('宜：' + a.yi + '  ·  忌：' + a.ji, 64, 796);
    g.fillText('Generated by HFUTone · ' + new Date().toISOString().slice(0, 10), 64, 832);

    var dataUrl = cv.toDataURL('image/png');
    var saveBtn = $('funRepSave');
    var msgEl = $('funRepSaveMsg');
    if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = '保存中…'; }
    if (msgEl) { msgEl.hidden = true; }
    fetch('/api/autosign/report/save', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ image: dataUrl })
    }).then(function (r) { return r.json(); })
      .then(function (res) {
        if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = '保存战报图片'; }
        if (res && res.ok) {
          if (res.scheme) {
            window.location.href = res.scheme;
          }
          if (msgEl) {
            msgEl.textContent = res.platform === 'android'
              ? '已保存到手机相册（Pictures/HFUTone）'
              : ('已保存至桌面并打开位置：' + (res.name || ''));
            msgEl.hidden = false;
          }
        } else if (msgEl) {
          msgEl.textContent = (res && res.error) || '保存失败';
          msgEl.hidden = false;
        }
      }, function () {
        if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = '保存战报图片'; }
        if (msgEl) { msgEl.textContent = '保存失败（本地服务未响应）'; msgEl.hidden = false; }
      });
  }

  function openReport() {
    var bd = $('funReportBackdrop');
    if (!bd) { return; }
    bd.classList.add('open');
    var saveBtn = $('funRepSave');
    var msgEl = $('funRepSaveMsg');
    if (msgEl) { msgEl.hidden = true; }
    if (saveBtn && !lastReport) { saveBtn.disabled = true; }
    // 先补录今天漏记的雨课堂签到，再读去重后的战报
    fetch('/api/autosign/backfill', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).catch(function () {})
      .then(function () {
        return fetch('/api/autosign/report', { cache: 'no-store' });
      })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d && d.ok) {
          renderReport(d);
          if (saveBtn) { saveBtn.disabled = false; }
        }
      })
      .catch(function () {
        if (saveBtn && lastReport) { saveBtn.disabled = false; }
      });
  }

  function closeReport() {
    var bd = $('funReportBackdrop');
    if (bd) { bd.classList.remove('open'); }
  }

  function boot() {
    // 黄历初始化 + 点击换一签
    renderAlmanac();
    var alm = $('funAlmanac');
    if (alm) {
      alm.addEventListener('click', function () {
        almanacOffset += 1;
        renderAlmanac();
      });
    }

    // 音效设置绑定
    var sel = $('setSignSound');
    if (sel) {
      sel.value = getSoundMode();
      sel.addEventListener('change', function () {
        setSoundMode(sel.value);
        if (sel.value !== 'off') { playSound(sel.value); }
      });
    }
    var testBtn = $('setSignSoundTest');
    if (testBtn) {
      testBtn.addEventListener('click', function () {
        var m = (sel && sel.value) || getSoundMode();
        playSound(m === 'off' ? 'woodfish' : m);
      });
    }

    // 战报弹层绑定
    var openBtns = [$('btnOpenFunReport'), $('autoSignReportBtn')];
    openBtns.forEach(function (b) {
      if (b) { b.addEventListener('click', openReport); }
    });
    var bd = $('funReportBackdrop');
    if (bd) {
      bd.addEventListener('click', function (e) {
        if (e.target === bd) { closeReport(); }
      });
    }
    if ($('funRepClose')) { $('funRepClose').addEventListener('click', closeReport); }
    if ($('funRepSave')) { $('funRepSave').addEventListener('click', exportReportPng); }

    // 桌面端本节下课进度条（课表异步加载完成后及时显现，此后每 15 秒更新）
    tickClassProgress();
    setTimeout(tickClassProgress, 2500);
    TimerHub.every('fun.classProgress', 15000, tickClassProgress, { pauseOffline: false });
  }

  window.HFUTFun = {
    playSignSound: function () { playSound(); },
    openReport: openReport
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
