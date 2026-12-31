/* ============================================================================
   jw.js —— HFUT 教务面板前端交互（阶段 1：CAS 课表 + 作息时间 + WebVPN 工具）
   全程使用 DOM API，零 innerHTML 拼接。
   ========================================================================== */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var DAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
  var NEWS_CATS = {
    jwc: [
      ['tzgg/jxbzl', '教学布置'],
      ['tzgg/cxcyl', '创新创业'],
      ['tzgg/qt', '其他通知'],
      ['wdxz', '文档下载']
    ],
    xcjwb: [
      ['714', '通知公告'],
      ['1177', '教学安排'],
      ['1178', '考试信息'],
      ['1179', '学籍管理'],
      ['1183', '创新创业'],
      ['1184', '学科竞赛'],
      ['573', '新闻公告'],
      ['1180', '校历']
    ],
    xc: []
  };
  var state = null;
  var currentSchool = 'hfut';
  var currentCaps = { hasJw: true, hasLive: true, hasCard: false, hasNews: true, hasWebvpn: true, hasUniapp: true };
  var activeTab = 'timetable';
  var lastAcademicTab = 'exams';
  var newsLoadedOnce = false;
  var pendingActionAfterCaptcha = '';
  var newsPage = 1;
  var newsTotalPage = 1;
  var lastNewsItems = [];
  var selectedWeek = -1; // -1 表示自动定位到当前周；0 表示全部周次；1..22 表示指定周
  var userPickedWeek = false;
  var userToggledWebvpn = false;
  var lastOpenedDate = '';
  var schoolSwitchSeq = 0;

  function defaultCapsFor(sc) {
    if (sc === 'ahu') {
      return { hasJw: true, hasLive: false, hasCard: true, hasNews: false, hasWebvpn: false, hasUniapp: false };
    }
    if (sc === 'none') {
      return { hasJw: false, hasLive: false, hasCard: false, hasNews: false, hasWebvpn: false, hasUniapp: false };
    }
    return { hasJw: true, hasLive: true, hasCard: false, hasNews: true, hasWebvpn: true, hasUniapp: true };
  }

  function mergeCaps(sc, caps) {
    var base = defaultCapsFor(sc);
    if (caps && typeof caps === 'object') {
      for (var k in caps) {
        if (Object.prototype.hasOwnProperty.call(caps, k) && caps[k] !== undefined) {
          base[k] = !!caps[k];
        }
      }
    }
    return base;
  }

  function applySchoolUI(school, caps) {
    var sc = (school === 'ahu' || school === 'none') ? school : 'hfut';
    currentSchool = sc;
    currentCaps = mergeCaps(sc, caps);
    var b = document.body;
    if (b) {
      b.classList.toggle('school-hfut', sc === 'hfut');
      b.classList.toggle('school-ahu', sc === 'ahu');
      b.classList.toggle('school-none', sc === 'none');
      b.classList.toggle('has-live', !!currentCaps.hasLive);
      b.classList.toggle('has-card', !!currentCaps.hasCard);
    }

    var btnCard = $('btnCard');
    if (btnCard) { btnCard.hidden = !currentCaps.hasCard; }
    var btnTt = $('btnTimetable');
    if (btnTt) { btnTt.hidden = !currentCaps.hasJw; }
    var navCard = $('androidNavCard');
    if (navCard) { navCard.hidden = !currentCaps.hasCard; }
    var navJw = document.querySelector('#androidBottomNav [data-android-tab="jw"]');
    if (navJw) { navJw.hidden = !currentCaps.hasJw; }
    if (!currentCaps.hasCard && window.HFUTCard && typeof window.HFUTCard.reset === 'function') {
      window.HFUTCard.reset();
    }
    if (!currentCaps.hasLive && window.HFUTMobileLive && typeof window.HFUTMobileLive.collapse === 'function') {
      window.HFUTMobileLive.collapse();
    }

    ['setYktQrAutoSignRow', 'setCxAutoLiveQrRow', 'setPreLiveQrWatchRow', 'setBreakQrWatchRow', 'setLiveGroup'].forEach(function (id) {
      var el = $(id);
      if (el) { el.hidden = !currentCaps.hasLive; }
    });
    ['setScheduleSmartPollRow', 'setClassRemindRow', 'setExamRemindRow'].forEach(function (id) {
      var el = $(id);
      if (el) { el.hidden = !currentCaps.hasJw; }
    });

    document.title = sc === 'ahu'
      ? 'HFUTone · 安大教务、校园卡与课堂'
      : (sc === 'none' ? 'HFUTone · 雨课堂与学习通' : 'HFUTone · 工大直播课堂与雨课堂');
    var brandSub = $('brandSub');
    if (brandSub) {
      brandSub.textContent = sc === 'ahu'
        ? '安大教务 · 校园卡 · 雨课堂 · 学习通'
        : (sc === 'none' ? '雨课堂 · 学习通 · 课堂守护' : '直播课堂 · 雨课堂 · 学习通 · 教务');
    }
    var btnJw = $('btnJw');
    if (btnJw) {
      btnJw.title = sc === 'ahu' ? '安大教务与课表' : (sc === 'none' ? '校内教务（未绑定）' : '工大教务与课表');
    }
    var btnAccount = $('btnAccount');
    if (btnAccount) { btnAccount.hidden = !currentCaps.hasLive; }
    var viewJw = $('viewJw');
    if (viewJw) {
      viewJw.setAttribute('aria-label', sc === 'ahu' ? '安大教务' : (sc === 'none' ? '校内教务' : '工大教务'));
    }
    var aboutLead = $('aboutLead');
    if (aboutLead) {
      aboutLead.textContent = sc === 'ahu'
        ? 'HFUTone 把安大教务、校园卡与雨课堂 / 学习通收进同一个本机客户端——先了解它的能力边界，用起来会更顺手。'
        : (sc === 'none'
          ? 'HFUTone 把雨课堂与学习通的自动签到、随堂题与守护提醒收进同一个本机客户端——先了解它的能力边界，用起来会更顺手。'
          : 'HFUTone 把合工大日常上课最常用的功能收进同一个本机客户端——先了解它的能力边界，用起来会更顺手。');
    }
    var readyHint = $('setLiveQrReadyHint');
    if (readyHint && !currentCaps.hasLive) { readyHint.hidden = true; }

    var kicker = $('jwKicker');
    if (kicker) {
      kicker.textContent = sc === 'ahu' ? 'AHU ACADEMIC' : (sc === 'none' ? 'ACADEMIC' : 'HFUT ACADEMIC');
    }
    var titleEl = $('jwModalTitle');
    if (titleEl && !(b && b.classList.contains('mode-tt'))) {
      titleEl.textContent = sc === 'ahu' ? '安大教务' : (sc === 'none' ? '校内教务' : '工大教务');
    }
    var acctBtn = $('jwAcctBtn');
    if (acctBtn) { acctBtn.textContent = sc === 'ahu' ? '安大教务账号' : '统一认证账号'; }
    var credsHd = document.querySelector('#jwCredsBox .jw-creds-hd span');
    if (credsHd) {
      credsHd.textContent = sc === 'ahu'
        ? '安大教务账号（jw.ahu.edu.cn，非智慧安大密码，仅保存在本机）'
        : '工大统一身份认证账号（仅保存在本机）';
    }
    var userInp = $('jwUserInput');
    if (userInp) { userInp.placeholder = sc === 'ahu' ? '安大学号' : '工大学号'; }
    var passInp = $('jwPassInput');
    if (passInp) { passInp.placeholder = sc === 'ahu' ? '安大教务系统密码' : '统一认证密码'; }
    var capLabel = document.querySelector('#jwCaptchaBox .jw-captcha-label');
    if (capLabel) {
      capLabel.textContent = sc === 'ahu' ? '安大教务图形验证码（点图换一张）' : '统一认证图形验证码（点图换一张）';
    }

    var heroActs = $('jwHeroActions');
    if (heroActs) { heroActs.hidden = !currentCaps.hasJw; }
    var tabsNav = $('jwTabsNav');
    if (tabsNav) { tabsNav.hidden = !currentCaps.hasJw; }
    var noneCard = $('jwNoneCard');
    if (noneCard) { noneCard.hidden = !!currentCaps.hasJw; }

    var newsTab = document.querySelector('#viewJw .jw-tab[data-jw-tab="news"]');
    if (newsTab) { newsTab.hidden = !currentCaps.hasNews; }
    var vpnTab = document.querySelector('#viewJw .jw-tab[data-jw-tab="webvpn"]');
    if (vpnTab) { vpnTab.hidden = !currentCaps.hasWebvpn; }

    if (!currentCaps.hasNews && lastAcademicTab === 'news') { lastAcademicTab = 'exams'; }
    if (!currentCaps.hasWebvpn && lastAcademicTab === 'webvpn') { lastAcademicTab = 'exams'; }
    if (!currentCaps.hasJw) {
      hideCaptcha();
      if ($('jwCredsBox')) { $('jwCredsBox').hidden = true; }
      document.querySelectorAll('#viewJw .jw-pane').forEach(function (p) { p.hidden = true; });
    } else if ((activeTab === 'news' && !currentCaps.hasNews) || (activeTab === 'webvpn' && !currentCaps.hasWebvpn)) {
      switchTab('timetable');
    } else {
      document.querySelectorAll('#viewJw .jw-pane').forEach(function (p) {
        p.hidden = p.getAttribute('data-jw-pane') !== activeTab;
      });
    }

    // 学校切换入口统一收敛到设置页与免教务空态卡
    document.querySelectorAll('#setSchoolSeg [data-set-school]').forEach(function (btn) {
      var on = btn.getAttribute('data-set-school') === sc;
      btn.classList.toggle('on', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    var capHint = $('setSchoolCapHint');
    if (capHint) {
      if (sc === 'ahu') {
        capHint.textContent = '当前：安徽大学 · 支持安大教务课表/考试/方案/档案 + 独立校园卡板块；不拉取合工大教室直播与通知';
      } else if (sc === 'none') {
        capHint.textContent = '当前：免教务模式 · 仅启用雨课堂与学习通课堂签到，不连接任何学校教务、校园卡或教室直播';
      } else {
        capHint.textContent = '当前：合肥工业大学 · 支持教务课表、教室直播、直播截码、教务通知与 WebVPN 工具';
      }
    }
    var schoolSig = sc + ':' + JSON.stringify(currentCaps);
    if (applySchoolUI._lastSig !== schoolSig) {
      applySchoolUI._lastSig = schoolSig;
      try {
        window.dispatchEvent(new CustomEvent('hfut:school-change', { detail: { school: sc, caps: currentCaps } }));
      } catch (_) {}
    }
  }

  function switchSchool(target) {
    var sc = (target === 'ahu' || target === 'none') ? target : 'hfut';
    var seq = ++schoolSwitchSeq;
    setMsg('正在切换学校模式…', true);
    return jwApi('/api/jw/school', { school: sc }).then(function (d) {
      if (seq !== schoolSwitchSeq) { return d; }
      if (!d || !d.ok) {
        setMsg((d && d.error) || '切换学校失败');
        return d;
      }
      state = null;
      savedCreds.username = '';
      savedCreds.hasPassword = false;
      savedCreds.loaded = false;
      var uInp0 = $('jwUserInput');
      var pInp0 = $('jwPassInput');
      if (uInp0) { uInp0.value = ''; }
      if (pInp0) { pInp0.value = ''; pInp0.removeAttribute('data-saved-mask'); }
      selectedWeek = -1;
      userPickedWeek = false;
      hideCaptcha();
      hideCredsBox();
      applySchoolUI(d.school, d.capabilities);
      if (d.school === 'none') {
        if ($('homeTodaySchedule')) { $('homeTodaySchedule').hidden = true; }
        if ($('homeUpcomingExams')) { $('homeUpcomingExams').hidden = true; }
        if ($('jwHomeStrip')) { $('jwHomeStrip').hidden = true; }
        setMsg('已切换为免教务模式', true);
        return d;
      }
      setMsg('已切换为' + (d.school === 'ahu' ? '安徽大学' : '合肥工业大学') + '教务', true);
      return loadCachedState().then(function () { return d; });
    });
  }

  function getExplicitWebvpn() {
    if (!currentCaps.hasWebvpn) { return undefined; }
    var vpnChk = $('jwWebvpnToggle');
    return (userToggledWebvpn && vpnChk) ? !!vpnChk.checked : undefined;
  }

  function inferUnitsFromTime(st, et, fallbackSu, fallbackEu) {
    function toMin(s) {
      var m = /^(\d{1,2}):(\d{2})$/.exec(String(s || '').trim());
      return m ? (Number(m[1]) * 60 + Number(m[2])) : -1;
    }
    var sm = toMin(st);
    if (sm < 0) {
      var su0 = Math.max(1, Number(fallbackSu) || 1);
      return [su0, Math.max(su0, Number(fallbackEu) || su0)];
    }
    var starts = [
      [1, 480], [2, 535], [3, 600], [4, 655],
      [5, 840], [6, 895], [7, 950], [8, 1005],
      [9, 1160], [10, 1215], [11, 1270]
    ];
    if (state && state.layout && state.layout.length) {
      var dyn = [];
      for (var k = 0; k < state.layout.length; k++) {
        var u = state.layout[k];
        var um = toMin(u && u.startTime);
        if (um >= 0 && u.index) { dyn.push([Number(u.index), um]); }
      }
      if (dyn.length >= 4) { starts = dyn; }
    }
    var bestU = 1;
    var bestDiff = 9999;
    for (var i = 0; i < starts.length; i++) {
      var df = Math.abs(starts[i][1] - sm);
      if (df < bestDiff) { bestDiff = df; bestU = starts[i][0]; }
    }
    var em = toMin(et);
    var span = (em > sm) ? Math.max(1, Math.min(4, Math.round((em - sm) / 55))) : 2;
    return [bestU, Math.min(11, bestU + span - 1)];
  }

  function jwApi(path, body) {
    var opt = body !== undefined ? {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    } : { method: 'GET' };
    return fetch(path, opt).then(function (r) {
      return r.json().catch(function () { return { ok: false, error: 'HTTP ' + r.status }; });
    }).catch(function () {
      return { ok: false, error: '本地服务未响应' };
    });
  }

  function setMsg(text, isOk) {
    var el = $('jwMsg');
    if (!el) { return; }
    if (!text) {
      el.hidden = true;
      el.textContent = '';
      el.classList.remove('is-ok');
      return;
    }
    el.hidden = false;
    el.textContent = text;
    el.classList.toggle('is-ok', !!isOk);
  }

  function showCaptcha(imgUrl) {
    var box = $('jwCaptchaBox');
    var img = $('jwCaptchaImg');
    var inp = $('jwCaptchaInput');
    if (!box || !img) { return; }
    img.src = imgUrl || '';
    if (inp) { inp.value = ''; }
    box.hidden = false;
    if (inp) { inp.focus(); }
  }

  function hideCaptcha() {
    var box = $('jwCaptchaBox');
    if (box) { box.hidden = true; }
  }

  function hashColor(name) {
    var h = 0;
    var s = String(name || '');
    for (var i = 0; i < s.length; i++) {
      h = (h * 31 + s.charCodeAt(i)) % 6;
    }
    return 'jw-c' + Math.abs(h);
  }

  function renderSemesters(d) {
    var sel = $('jwSemesterSelect');
    if (!sel) { return; }
    while (sel.firstChild) { sel.removeChild(sel.firstChild); }
    var list = (d && d.semesters) || [];
    var cur = String((d && d.semesterId) || '');
    list.forEach(function (s) {
      var o = document.createElement('option');
      o.value = String(s.id);
      o.textContent = s.name || String(s.id);
      if (String(s.id) === cur) { o.selected = true; }
      sel.appendChild(o);
    });
  }

  function renderLayoutFold(layout, layoutName) {
    var box = $('jwLayoutList');
    if (!box) { return; }
    var sum = box.parentNode ? box.parentNode.querySelector('summary') : null;
    if (sum) {
      var nm = String(layoutName || '').trim();
      if (nm) {
        sum.textContent = /时间表$/.test(nm) ? nm : (nm + '时间表');
      } else {
        sum.textContent = '校区作息时间表';
      }
    }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    (layout || []).forEach(function (u) {
      var div = document.createElement('div');
      div.textContent = (u.name || ('第' + u.index + '节')) + '  ' + (u.startTime || '') + '-' + (u.endTime || '');
      box.appendChild(div);
    });
  }

  function showCourseDetail(c, layout) {
    var box = $('jwCourseDetail');
    if (!box || !c) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var left = document.createElement('div');
    var title = document.createElement('strong');
    title.textContent = c.name || '课程详情';
    left.appendChild(title);
    var u1 = (layout && layout[(Number(c.startUnit) || 1) - 1]) || {};
    var u2 = (layout && layout[(Number(c.endUnit) || Number(c.startUnit) || 1) - 1]) || {};
    var timeRange = (c.startTime || u1.startTime || '') + (c.endTime || u2.endTime ? ('–' + (c.endTime || u2.endTime)) : '');
    var parts = [
      DAYS[(Math.max(1, Math.min(7, Number(c.weekday) || 1))) - 1] + ' 第' + c.startUnit + (c.endUnit > c.startUnit ? ('-' + c.endUnit) : '') + '节' + (timeRange ? ('（' + timeRange + '）') : ''),
      c.room ? ('教室：' + c.room) : '',
      c.teachers ? ('教师：' + c.teachers) : '',
      c.weekText ? ('周次：' + c.weekText) : '',
      c.credit ? ('学分：' + c.credit) : '',
      c.code ? ('课号：' + c.code) : ''
    ].filter(Boolean);
    var info = document.createElement('div');
    info.textContent = parts.join(' · ');
    left.appendChild(info);
    box.appendChild(left);
    var cls = document.createElement('button');
    cls.type = 'button';
    cls.className = 'jw-detail-close';
    cls.textContent = '收起';
    cls.addEventListener('click', function () { box.hidden = true; });
    box.appendChild(cls);
    box.hidden = false;
  }

  function renderTodayStrip(courses, layout, todayDow) {
    var strip = $('jwTodayStrip');
    if (!strip) { return; }
    while (strip.firstChild) { strip.removeChild(strip.firstChild); }
    var todays = (courses || []).filter(function (c) { return Number(c.weekday) === todayDow; });
    if (!todays.length) {
      strip.hidden = true;
      return;
    }
    var hd = document.createElement('div');
    hd.className = 'jw-today-hd';
    hd.textContent = '今日课程（' + DAYS[todayDow - 1] + ' · 共 ' + todays.length + ' 节次）';
    strip.appendChild(hd);
    var row = document.createElement('div');
    row.className = 'jw-today-items';
    todays.forEach(function (c) {
      var u1 = (layout && layout[(Number(c.startUnit) || 1) - 1]) || {};
      var chip = document.createElement('span');
      chip.className = 'jw-today-chip';
      chip.textContent = (c.startTime || u1.startTime || ('第' + c.startUnit + '节')) + ' ' + (c.name || '') + (c.room ? (' · ' + c.room) : '');
      chip.style.cursor = 'pointer';
      chip.addEventListener('click', function () { showCourseDetail(c, layout); });
      row.appendChild(chip);
    });
    strip.appendChild(row);
    strip.hidden = false;
  }

  function pad2(n) { return n < 10 ? ('0' + n) : String(n); }

  function fallbackWeek1Monday(semId) {
    // 兜底：若旧缓存尚无 week1Monday，按合工大校历推算（秋季学期 9 月第 1 个周一，春季学期 2 月最后一个周一）
    var now = new Date();
    var y = now.getFullYear();
    var m = now.getMonth() + 1;
    var anchor;
    if (m >= 8 || m === 1) {
      var sy = (m === 1) ? (y - 1) : y;
      anchor = new Date(sy, 8, 1); // Sep 1
      var d0 = (anchor.getDay() + 6) % 7; // 0=Mon..6=Sun
      var delta = (d0 === 0) ? 0 : (7 - d0);
      anchor = new Date(sy, 8, 1 + delta);
    } else {
      anchor = new Date(y, 1, 24);
      var d1 = (anchor.getDay() + 6) % 7;
      anchor = new Date(y, 1, 24 - d1);
    }
    return anchor.getFullYear() + '-' + pad2(anchor.getMonth() + 1) + '-' + pad2(anchor.getDate());
  }

  function computeCurrentWeek(w1Iso, semId) {
    var iso = w1Iso || fallbackWeek1Monday(semId);
    var parts = String(iso).split('-');
    if (parts.length < 3) { return 1; }
    var start = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]));
    var now = new Date();
    var today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    var diffDays = Math.floor((today.getTime() - start.getTime()) / 86400000);
    var wk = Math.floor(diffDays / 7) + 1;
    if (wk < 1) { return 1; }
    if (wk > 22) { return 22; }
    return wk;
  }

  function weekDates(w1Iso, weekNum) {
    var base;
    if (w1Iso && weekNum >= 1) {
      var parts = String(w1Iso).split('-');
      base = new Date(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2]) + (weekNum - 1) * 7);
    } else {
      var now = new Date();
      var dow = (now.getDay() + 6) % 7;
      base = new Date(now.getFullYear(), now.getMonth(), now.getDate() - dow);
    }
    var arr = [];
    for (var i = 0; i < 7; i++) {
      var d = new Date(base.getFullYear(), base.getMonth(), base.getDate() + i);
      arr.push(pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()));
    }
    return arr;
  }

  function updateStatusPill(d) {
    var st = d || state || {};
    var pill = $('jwStatusPill');
    if (pill) {
      // loggedIn 只看本地时间窗，可能假在线；sessionAlive 是真实探活结果
      // 探活确认失效时会清空 session_at（loggedIn=false, sessionAlive=false）
      var alive = st.sessionAlive;
      var probeAt = Number(st.lastProbeAt) || 0;
      var probeAge = probeAt ? Math.floor((Date.now() / 1000 - probeAt) / 60) : -1;
      if (!st.loggedIn && alive === false) {
        pill.textContent = '已断连 · 请重新登录';
        pill.classList.remove('is-ok');
        pill.classList.add('is-bad');
      } else if (st.loggedIn && alive === true) {
        var ageText = probeAge === 0 ? ' · 刚刚探活' : (probeAge > 0 ? ' · ' + probeAge + ' 分钟前探活' : '');
        pill.textContent = (st.useWebvpn ? '已连接（WebVPN）' : '已连接教务') + ageText;
        pill.classList.add('is-ok');
        pill.classList.remove('is-bad');
      } else if (st.loggedIn) {
        pill.textContent = st.useWebvpn ? '已连接（WebVPN）' : '已连接教务';
        pill.classList.add('is-ok');
        pill.classList.remove('is-bad');
      } else if ((st.courses || []).length) {
        pill.textContent = '离线缓存';
        pill.classList.remove('is-ok');
        pill.classList.remove('is-bad');
      } else {
        pill.textContent = '未同步';
        pill.classList.remove('is-ok');
        pill.classList.remove('is-bad');
      }
    }
    var vpnChk = $('jwWebvpnToggle');
    if (vpnChk && typeof st.useWebvpn === 'boolean') {
      vpnChk.checked = st.useWebvpn;
    }
  }

  function refreshJwStatusOnly() {
    jwApi('/api/jw/state').then(function (st) {
      if (st) {
        state = st;
        updateStatusPill(st);
      }
    });
  }

  function renderTimetable(d) {
    state = d || state || {};
    updateStatusPill(state);
    renderSemesters(state);
    var layout = (state.layout && state.layout.length) ? state.layout : [];
    renderLayoutFold(layout, state.layoutName || (state.profile && state.profile.campus ? (state.profile.campus + '作息') : ''));

    var wrap = $('jwGridWrap');
    var pillBar = $('jwWeekPillBar');
    var curBtn = $('jwWeekCurBtn');
    var allBtn = $('jwWeekAllBtn');
    var titleEl = $('jwTtDateTitle');
    if (!wrap) { return; }
    while (wrap.firstChild) { wrap.removeChild(wrap.firstChild); }

    var courses = state.courses || [];
    var detailBox = $('jwCourseDetail');
    if (detailBox) { detailBox.hidden = true; }

    var curWeek = computeCurrentWeek(state.week1Monday, state.semesterId);
    if (selectedWeek < 0 || !userPickedWeek) { selectedWeek = curWeek; }
    var now = new Date();
    var todayMmDd = pad2(now.getMonth() + 1) + '-' + pad2(now.getDate());
    var todayDow = (now.getDay() + 6) % 7 + 1;

    if (titleEl) {
      titleEl.textContent = todayMmDd + ' ' + (selectedWeek > 0 ? ('第' + selectedWeek + '周 ') : '全学期 ') + DAYS[todayDow - 1];
    }
    if (allBtn) {
      allBtn.classList.toggle('is-active', selectedWeek === 0);
    }

    if (!courses.length) {
      if (pillBar) { pillBar.hidden = true; }
      var emp = document.createElement('div');
      emp.className = 'jw-empty';
      var p = document.createElement('p');
      p.textContent = currentSchool === 'ahu'
        ? '点下方按钮登录安大教务（jw.ahu.edu.cn）即可拉取本学期课表、考试与学籍档案；也可直接返回「课堂」页使用雨课堂与学习通。'
        : '点下方按钮登录工大统一认证即可拉取本学期课表（自动识别校内直连 / WebVPN）；也可直接返回「课堂」页使用雨课堂与学习通。';
      emp.appendChild(p);
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'primary';
      btn.textContent = '立即同步本学期课表';
      btn.addEventListener('click', function () { syncTimetable(true); });
      emp.appendChild(btn);
      wrap.appendChild(emp);
      renderHomeTodaySchedule(state);
      return;
    }

    if (pillBar) { pillBar.hidden = false; }
    if (curBtn) {
      curBtn.textContent = selectedWeek > 0 ? ('第 ' + selectedWeek + ' 周') : '全部周次';
    }

    var filtered = selectedWeek > 0 ? courses.filter(function (c) {
      return !c.weeks || !c.weeks.length || c.weeks.indexOf(selectedWeek) >= 0;
    }) : courses;

    var effW1 = state.week1Monday || fallbackWeek1Monday(state.semesterId);
    var dates = weekDates(effW1, selectedWeek > 0 ? selectedWeek : curWeek);
    var grid = document.createElement('div');
    grid.className = 'jw-grid-7';

    var shortDays = ['一', '二', '三', '四', '五', '六', '日'];
    for (var day = 1; day <= 7; day++) {
      var dh = document.createElement('div');
      var isTd = dates[day - 1] === todayMmDd && (selectedWeek === 0 || selectedWeek === curWeek);
      dh.className = 'jw-day-col-hd' + (isTd ? ' is-today' : '');
      dh.style.gridColumn = String(day);
      dh.style.gridRow = '1';
      var dtSp = document.createElement('span');
      dtSp.className = 'jw-dh-dt';
      dtSp.textContent = dates[day - 1];
      var wkSp = document.createElement('span');
      wkSp.className = 'jw-dh-wk';
      wkSp.textContent = shortDays[day - 1];
      dh.appendChild(dtSp);
      dh.appendChild(wkSp);
      grid.appendChild(dh);
    }

    var maxUnits = 11;
    filtered.forEach(function (c) {
      if (c.endUnit > maxUnits) { maxUnits = c.endUnit; }
    });

    // 背景 7 列虚线轨道
    for (var u = 1; u <= maxUnits; u++) {
      for (var dIdx = 1; dIdx <= 7; dIdx++) {
        var bg = document.createElement('div');
        bg.className = 'jw-slot-line';
        bg.style.gridColumn = String(dIdx);
        bg.style.gridRow = String(u + 1);
        grid.appendChild(bg);
      }
    }

    if (!filtered.length) {
      var empW = document.createElement('div');
      empW.className = 'jw-empty';
      empW.style.gridColumn = '1 / 8';
      empW.style.gridRow = '2 / 6';
      var pw = document.createElement('p');
      pw.textContent = '第 ' + selectedWeek + ' 周暂无课程安排';
      empW.appendChild(pw);
      grid.appendChild(empW);
    } else {
      filtered.forEach(function (c) {
        var wd = Math.max(1, Math.min(7, Number(c.weekday) || 1));
        var units = inferUnitsFromTime(c.startTime, c.endTime, c.startUnit, c.endUnit);
        var su = units[0];
        var eu = units[1];
        var u1 = layout[su - 1] || {};
        var u2 = layout[eu - 1] || {};
        var stTxt = c.startTime || u1.startTime || '';
        var etTxt = c.endTime || u2.endTime || '';

        var card = document.createElement('div');
        card.className = 'jw-course-card ' + hashColor(c.name);
        card.style.gridColumn = String(wd);
        card.style.gridRow = (su + 1) + ' / ' + (eu + 2);
        card.style.zIndex = '1';

        if (stTxt) {
          var t1 = document.createElement('div');
          t1.className = 'jw-cc-time';
          t1.textContent = stTxt;
          card.appendChild(t1);
        }

        var main = document.createElement('div');
        main.className = 'jw-cc-main';
        main.textContent = (c.name || '课程') + (c.teachers ? ('\n@' + c.teachers.split('、')[0]) : '');
        main.style.whiteSpace = 'pre-line';
        card.appendChild(main);

        var foot = document.createElement('div');
        foot.className = 'jw-cc-room';
        foot.textContent = [c.room, etTxt].filter(Boolean).join('\n');
        foot.style.whiteSpace = 'pre-line';
        card.appendChild(foot);

        card.addEventListener('click', function () { showCourseDetail(c, layout); });
        grid.appendChild(card);
      });
    }

    wrap.appendChild(grid);
    renderHomeTodaySchedule(state);
  }

  function hhmmToMin(s) {
    var m = /^(\d{1,2}):(\d{2})$/.exec(String(s || '').trim());
    return m ? (Number(m[1]) * 60 + Number(m[2])) : -1;
  }

  function syncHomeStrip() {
    var strip = $('jwHomeStrip');
    if (!strip) { return; }
    var isAndroid = document.body.classList.contains('is-android');
    var todayBox = $('homeTodaySchedule');
    var examBox = $('homeUpcomingExams');
    var hasToday = !!(todayBox && !todayBox.hidden && !isAndroid);
    var hasExams = !!(examBox && !examBox.hidden);
    strip.hidden = !(hasToday || hasExams);
  }

  function renderHomeTodaySchedule(d) {
    var box = $('homeTodaySchedule');
    if (!box) { return; }
    var data = d || state || {};
    // 课表页正在浏览历史/未来学期时，首页「今日课程」仍只使用当前学期的课表与 week1Monday
    var courses = (data.browsingOtherSemester && Array.isArray(data.homeCourses))
      ? data.homeCourses
      : (data.courses || []);
    var effW1Iso = data.browsingOtherSemester ? (data.homeWeek1Monday || '') : data.week1Monday;
    var effSemId = data.browsingOtherSemester ? (data.homeSemesterId || data.semesterId) : data.semesterId;
    while (box.firstChild) { box.removeChild(box.firstChild); }
    box.classList.remove('is-live');
    if (!courses.length) { box.hidden = true; syncHomeStrip(); return; }

    var now = new Date();
    var todayDow = (now.getDay() === 0) ? 7 : now.getDay();
    var curWeek = computeCurrentWeek(effW1Iso, effSemId);
    var layout = (data.layout && data.layout.length) ? data.layout : [];
    var curMin = now.getHours() * 60 + now.getMinutes();

    var todays = courses.filter(function (c) {
      if (Number(c.weekday) !== todayDow) { return false; }
      if (Array.isArray(c.weeks) && c.weeks.length && c.weeks.indexOf(curWeek) < 0) { return false; }
      return true;
    }).map(function (c) {
      var su = Number(c.startUnit) || 1;
      var eu = Number(c.endUnit) || su;
      var u1 = layout[su - 1] || {};
      var u2 = layout[eu - 1] || {};
      var st = c.startTime || u1.startTime || '';
      var et = c.endTime || u2.endTime || '';
      var sMin = hhmmToMin(st);
      var eMin = hhmmToMin(et);
      if (sMin >= 0 && eMin < sMin) { eMin = sMin + 50; }
      return { name: c.name || '课程', room: c.room || '', teachers: c.teachers || '',
               st: st, et: et, sMin: sMin, eMin: eMin };
    }).filter(function (c) {
      return c.sMin >= 0;
    }).sort(function (a, b) {
      return a.sMin - b.sMin;
    });

    if (!todays.length) { box.hidden = true; syncHomeStrip(); return; }

    var ongoing = null, nextC = null;
    for (var i = 0; i < todays.length; i++) {
      var c = todays[i];
      if (!ongoing && curMin >= c.sMin && curMin <= c.eMin) { ongoing = c; }
      if (!nextC && c.sMin > curMin) { nextC = c; }
    }

    var hd = document.createElement('div');
    hd.className = 'jw-home-today-hd';
    var tl = document.createElement('span');
    tl.className = 'jw-home-today-title';
    var mr = document.createElement('span');
    mr.className = 'jw-home-exams-more';
    mr.textContent = '完整课表 →';

    if (ongoing) {
      box.classList.add('is-live');
      var leftMin = Math.max(1, ongoing.eMin - curMin);
      tl.textContent = '正在上课 · 第 ' + curWeek + ' 周 · 距下课 ' + leftMin + ' 分钟';
    } else if (nextC) {
      var waitMin = nextC.sMin - curMin;
      tl.textContent = waitMin >= 60
        ? ('今日课表 · ' + Math.floor(waitMin / 60) + ' 小时 ' + (waitMin % 60) + ' 分后上课')
        : ('即将上课 · 还有 ' + waitMin + ' 分钟');
    } else {
      tl.textContent = '今日课表 · 共 ' + todays.length + ' 节已全部结束';
    }
    hd.appendChild(tl);
    hd.appendChild(mr);
    box.appendChild(hd);

    var focus = ongoing || nextC;
    if (focus) {
      var nowRow = document.createElement('div');
      nowRow.className = 'jw-home-today-now';
      var nm = document.createElement('span');
      nm.className = 'jw-home-today-name';
      nm.textContent = focus.name;
      var mt = document.createElement('span');
      mt.className = 'jw-home-today-meta';
      mt.textContent = [focus.st + (focus.et ? ('-' + focus.et) : ''), focus.room, focus.teachers].filter(Boolean).join(' · ');
      nowRow.appendChild(nm);
      nowRow.appendChild(mt);
      box.appendChild(nowRow);

      if (ongoing && ongoing.eMin > ongoing.sMin) {
        var pct = Math.max(4, Math.min(100, Math.round(((curMin - ongoing.sMin) / (ongoing.eMin - ongoing.sMin)) * 100)));
        var prog = document.createElement('div');
        prog.className = 'jw-home-today-prog';
        var bar = document.createElement('div');
        bar.className = 'jw-home-today-bar';
        bar.style.width = pct + '%';
        prog.appendChild(bar);
        box.appendChild(prog);
      }
    }

    var chips = document.createElement('div');
    chips.className = 'jw-home-today-chips';
    todays.forEach(function (c) {
      var sp = document.createElement('span');
      sp.className = 'jw-home-today-chip'
        + (c === ongoing ? ' is-now' : (curMin > c.eMin ? ' is-done' : ''));
      sp.textContent = c.st + ' ' + c.name + (c.room ? (' · ' + c.room) : '');
      chips.appendChild(sp);
    });
    box.appendChild(chips);
    box.hidden = false;
    syncHomeStrip();
  }

  function renderHomeUpcomingExams(list) {
    var box = $('homeUpcomingExams');
    if (!box) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var upcoming = (Array.isArray(list) ? list : []).filter(function (ex) {
      return typeof ex.daysLeft === 'number' && ex.daysLeft >= 0;
    });
    if (!upcoming.length) {
      box.hidden = true;
      syncHomeStrip();
      return;
    }
    var hd = document.createElement('div');
    hd.className = 'jw-home-exams-hd';
    var tl = document.createElement('span');
    tl.className = 'jw-home-exams-title';
    tl.textContent = '即将到来的考试（' + upcoming.length + ' 场）';
    var mr = document.createElement('span');
    mr.className = 'jw-home-exams-more';
    mr.textContent = '查看全部 →';
    hd.appendChild(tl);
    hd.appendChild(mr);
    box.appendChild(hd);

    var wrap = document.createElement('div');
    wrap.className = 'jw-home-exams-list';
    upcoming.slice(0, 4).forEach(function (ex) {
      var row = document.createElement('div');
      row.className = 'jw-home-exam-row';
      var left = document.createElement('div');
      left.className = 'jw-home-exam-left';
      var nm = document.createElement('span');
      nm.className = 'jw-home-exam-name';
      nm.textContent = ex.name || '考试';
      var mt = document.createElement('span');
      mt.className = 'jw-home-exam-meta';
      mt.textContent = [ex.dateTime, ex.place].filter(Boolean).join(' · ');
      left.appendChild(nm);
      left.appendChild(mt);
      var cd = document.createElement('span');
      cd.className = 'jw-exam-cd' + (ex.daysLeft === 0 ? ' is-today' : '');
      cd.textContent = ex.daysLeft === 0 ? '今天开考' : ('还有 ' + ex.daysLeft + ' 天');
      row.appendChild(left);
      row.appendChild(cd);
      wrap.appendChild(row);
    });
    box.appendChild(wrap);
    box.hidden = false;
    syncHomeStrip();
  }

  function renderExams(list) {
    renderHomeUpcomingExams(list);
    var box = $('jwExamList');
    var cnt = $('jwExamCount');
    var bar = $('jwExamBar');
    if (!box) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var exams = Array.isArray(list) ? list : [];
    if (cnt) {
      cnt.textContent = exams.length ? ('共 ' + exams.length + ' 场考试') : '';
    }
    if (bar) { bar.hidden = !exams.length; }
    if (!exams.length) {
      var emp = document.createElement('div');
      emp.className = 'jw-empty';
      emp.style.gridColumn = '1 / -1';
      var p = document.createElement('p');
      p.textContent = '暂无考试安排缓存。点击上方「刷新考试安排」即可从教务系统拉取。';
      emp.appendChild(p);
      box.appendChild(emp);
      return;
    }
    exams.forEach(function (ex) {
      var card = document.createElement('div');
      var dl = (typeof ex.daysLeft === 'number') ? ex.daysLeft : null;
      card.className = 'jw-exam-card' + (dl !== null && dl < 0 ? ' is-past' : '');
      var top = document.createElement('div');
      top.className = 'jw-exam-top';
      var nm = document.createElement('div');
      nm.className = 'jw-exam-name';
      nm.textContent = ex.name || '未命名科目';
      top.appendChild(nm);
      if (dl !== null) {
        var cd = document.createElement('span');
        cd.className = 'jw-exam-cd' + (dl === 0 ? ' is-today' : (dl < 0 ? ' is-past' : ''));
        cd.textContent = dl === 0 ? '今天开考' : (dl > 0 ? ('还有 ' + dl + ' 天') : '已结束');
        top.appendChild(cd);
      }
      card.appendChild(top);
      var meta = document.createElement('div');
      meta.className = 'jw-exam-meta';
      var lines = [];
      if (ex.dateTime) { lines.push('时间：' + ex.dateTime); }
      if (ex.place) { lines.push('地点：' + ex.place); }
      if (ex.type) { lines.push('类型：' + ex.type); }
      if (ex.status) { lines.push('状态：' + ex.status); }
      meta.textContent = lines.join('\n');
      meta.style.whiteSpace = 'pre-line';
      card.appendChild(meta);
      box.appendChild(card);
    });
  }

  function renderProfile(prof) {
    var box = $('jwProfileBox');
    if (!box) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var p = prof || {};
    var hasAny = !!(p.name || p.studentNo || p.department || p.major);
    if (!hasAny) {
      var emp = document.createElement('div');
      emp.className = 'jw-empty';
      var tp = document.createElement('p');
      tp.textContent = '暂无个人学籍档案缓存。点击上方「刷新个人档案」即可从教务系统拉取。';
      emp.appendChild(tp);
      box.appendChild(emp);
      return;
    }
    var card = document.createElement('div');
    card.className = 'jw-profile-card';
    var hero = document.createElement('div');
    hero.className = 'jw-profile-hero';
    var nm = document.createElement('div');
    nm.className = 'jw-profile-name';
    nm.textContent = p.name || '学生档案';
    hero.appendChild(nm);
    var no = document.createElement('div');
    no.className = 'jw-profile-no';
    no.textContent = [p.studentNo, p.campus, p.status].filter(Boolean).join(' · ');
    hero.appendChild(no);
    card.appendChild(hero);

    var grid = document.createElement('div');
    grid.className = 'jw-profile-grid';
    var fields = [
      ['培养层次', p.type],
      ['院系', p.department],
      ['专业', p.major],
      ['专业方向', p.direction],
      ['班级', p.className],
      ['校区', p.campus],
      ['学籍状态', p.status],
      ['学制', p.duration],
      ['入学时间', p.enrollDate],
      ['预计毕业', p.graduateDate],
      ['培养方案', p.programTitle],
      ['生源地', p.origin],
      ['证件号', p.idNo]
    ];
    fields.forEach(function (pair) {
      if (!pair[1]) { return; }
      var kv = document.createElement('div');
      kv.className = 'jw-profile-kv';
      var k = document.createElement('span');
      k.className = 'jw-profile-k';
      k.textContent = pair[0];
      var v = document.createElement('span');
      v.className = 'jw-profile-v';
      v.textContent = String(pair[1]);
      kv.appendChild(k);
      kv.appendChild(v);
      grid.appendChild(kv);
    });
    card.appendChild(grid);
    box.appendChild(card);
  }

  var savedCreds = { username: '', hasPassword: false, loaded: false };
  var SAVED_PASS_MASK = '••••••••';

  function updateSavedCredsFromState(d) {
    if (!d) { return; }
    savedCreds.loaded = true;
    if (typeof d.savedUsername === 'string') {
      savedCreds.username = d.savedUsername.trim();
    } else if (d.profile && d.profile.studentNo && !savedCreds.username) {
      savedCreds.username = String(d.profile.studentNo).trim();
    }
    if (typeof d.hasSavedPassword === 'boolean') {
      savedCreds.hasPassword = d.hasSavedPassword;
    }
  }

  function fillCredsInputs() {
    var uInp = $('jwUserInput');
    var pInp = $('jwPassInput');
    if (uInp && savedCreds.username && !uInp.value.trim()) {
      uInp.value = savedCreds.username;
    }
    if (pInp && savedCreds.hasPassword && !pInp.value) {
      pInp.value = SAVED_PASS_MASK;
      pInp.setAttribute('data-saved-mask', '1');
      pInp.placeholder = '已保存密码（直接保存沿用，输入可修改）';
    }
  }

  function loadCachedState() {
    return jwApi('/api/jw/state').then(function (d) {
      if (d) {
        if (d.school) { applySchoolUI(d.school, d.capabilities); }
        updateSavedCredsFromState(d);
        renderTimetable(d);
        renderExams(d.exams);
        renderProfile(d.profile);
        renderProgram(d.program);
      }
    });
  }

  function renderNewsCats() {
    var srcSel = $('jwNewsSource');
    var catSel = $('jwNewsCat');
    if (!srcSel || !catSel) { return; }
    var src = srcSel.value || 'jwc';
    var list = NEWS_CATS[src] || [];
    while (catSel.firstChild) { catSel.removeChild(catSel.firstChild); }
    catSel.hidden = !list.length;
    list.forEach(function (pair) {
      var o = document.createElement('option');
      o.value = pair[0];
      o.textContent = pair[1];
      catSel.appendChild(o);
    });
  }

  function loadNews(page) {
    var btn = $('jwNewsLoadBtn');
    var src = ($('jwNewsSource') && $('jwNewsSource').value) || 'jwc';
    var cat = ($('jwNewsCat') && !$('jwNewsCat').hidden && $('jwNewsCat').value) || '';
    var kw = ($('jwNewsKw') && $('jwNewsKw').value || '').trim();
    newsPage = Math.max(1, Number(page || 1));
    if (btn) { btn.disabled = true; btn.textContent = '加载中…'; }
    setMsg('');
    var qs = '?source=' + encodeURIComponent(src)
      + '&category=' + encodeURIComponent(cat)
      + '&page=' + encodeURIComponent(String(newsPage))
      + (kw ? '&keyword=' + encodeURIComponent(kw) : '');
    jwApi('/api/jw/news' + qs).then(function (d) {
      var listBox = $('jwNewsList');
      var pager = $('jwNewsPager');
      var pgInfo = $('jwNewsPageInfo');
      if (!listBox) { return; }
      while (listBox.firstChild) { listBox.removeChild(listBox.firstChild); }
      if (!d || !d.ok) {
        setMsg((d && d.error) || '加载通知失败');
        if (pager) { pager.hidden = true; }
        return;
      }
      var items = d.news || [];
      lastNewsItems = items;
      newsTotalPage = Math.max(1, Number(d.totalPage || 1));
      if (!items.length) {
        var emp = document.createElement('div');
        emp.className = 'jw-empty';
        var p = document.createElement('p');
        p.textContent = '未找到通知公告。';
        emp.appendChild(p);
        listBox.appendChild(emp);
        if (pager) { pager.hidden = true; }
        return;
      }
      var useVpn = !!(state && state.useWebvpn);
      items.forEach(function (it) {
        var a = document.createElement('a');
        a.className = 'jw-news-item';
        a.href = (useVpn && it.vpnLink) ? it.vpnLink : (it.link || '#');
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        var t = document.createElement('span');
        t.className = 'jw-news-title';
        t.textContent = it.title || '';
        a.appendChild(t);
        if (it.date) {
          var dt = document.createElement('span');
          dt.className = 'jw-news-date';
          dt.textContent = it.date;
          a.appendChild(dt);
        }
        listBox.appendChild(a);
      });
      if (pager) {
        pager.hidden = newsTotalPage <= 1 && newsPage <= 1;
        if (pgInfo) { pgInfo.textContent = '第 ' + newsPage + ' / ' + newsTotalPage + ' 页'; }
        var prev = $('jwNewsPrev');
        var next = $('jwNewsNext');
        if (prev) { prev.disabled = newsPage <= 1; }
        if (next) { next.disabled = newsPage >= newsTotalPage; }
      }
    }).finally(function () {
      if (btn) { btn.disabled = false; btn.textContent = '加载'; }
    });
  }

  function renderProgram(prog) {
    var box = $('jwProgBox');
    if (!box) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var p = prog || {};
    var mods = Array.isArray(p.modules) ? p.modules : [];
    if (!mods.length) {
      var emp = document.createElement('div');
      emp.className = 'jw-empty';
      var tp = document.createElement('p');
      tp.textContent = '暂无培养方案缓存。点击右上角「同步方案」拉取后将按模块懒加载展示。';
      emp.appendChild(tp);
      box.appendChild(emp);
      return;
    }
    var hero = document.createElement('div');
    hero.className = 'jw-prog-hero';
    var top = document.createElement('div');
    top.className = 'jw-prog-top';
    var l = document.createElement('span');
    l.textContent = '培养方案总学分要求：' + (p.totalRequired || 0) + ' 学分';
    var r = document.createElement('span');
    r.className = 'jw-prog-mod-meta';
    r.textContent = '共 ' + mods.length + ' 个模块';
    top.appendChild(l);
    top.appendChild(r);
    hero.appendChild(top);
    box.appendChild(hero);

    mods.forEach(function (m) {
      var det = document.createElement('details');
      det.className = 'jw-prog-mod';
      var sum = document.createElement('summary');
      var nm = document.createElement('span');
      nm.textContent = m.name || '未命名模块';
      var mt = document.createElement('span');
      mt.className = 'jw-prog-mod-meta';
      mt.textContent = (m.required || 0) + ' 学分 · ' + (m.totalCourses || 0) + ' 门';
      sum.appendChild(nm);
      sum.appendChild(mt);
      det.appendChild(sum);

      var body = document.createElement('div');
      body.className = 'jw-prog-courses';
      det.appendChild(body);

      var loaded = false;
      det.addEventListener('toggle', function () {
        if (!det.open || loaded) { return; }
        loaded = true;
        body.textContent = '正在加载模块课程…';
        jwApi('/api/jw/program/module', { moduleId: m.id }).then(function (res) {
          while (body.firstChild) { body.removeChild(body.firstChild); }
          var cs = (res && res.courses) || [];
          if (!cs.length) {
            body.textContent = '该模块下暂无明细课程';
            return;
          }
          cs.forEach(function (c) {
            var row = document.createElement('div');
            row.className = 'jw-prog-row';
            var left = document.createElement('span');
            left.textContent = (c.name || '') + '（' + (c.credits || 0) + ' 学分' + (c.code ? (' · ' + c.code) : '') + '）';
            var tag = document.createElement('span');
            tag.className = 'jw-prog-tag' + (c.compulsory ? ' is-req' : '');
            tag.textContent = c.compulsory ? '必修' : '选修';
            row.appendChild(left);
            row.appendChild(tag);
            body.appendChild(row);
          });
        });
      });
      box.appendChild(det);
    });
  }

  function syncProgram(force) {
    var btn = $('jwProgSyncBtn');
    var useVpn = getExplicitWebvpn();
    if (btn) { btn.disabled = true; btn.textContent = '同步中…'; }

    ensureJwLoginThen('program', useVpn, function () {
      return jwApi('/api/jw/program', { force: !!force, useWebvpn: useVpn });
    }).then(function (pr) {
      if (!pr) { return; }
      renderProgram(pr.program);
      if (pr.ok) {
        if (state) { state.program = pr.program; }
        refreshJwStatusOnly();
        setMsg('培养方案已同步（共 ' + ((pr.program && pr.program.modules) || []).length + ' 个模块）', true);
      } else {
        setMsg(pr.error || '拉取培养方案失败');
      }
    }).finally(function () {
      if (btn) { btn.disabled = false; btn.textContent = '同步培养方案'; }
    });
  }

  var credsInputsWired = false;
  function wireCredsInputHelpers() {
    if (credsInputsWired) { return; }
    credsInputsWired = true;
    var pInp = $('jwPassInput');
    if (pInp) {
      pInp.addEventListener('focus', function () {
        if (pInp.getAttribute('data-saved-mask') === '1') {
          try { pInp.select(); } catch (_) {}
        }
      });
      pInp.addEventListener('input', function () {
        if (pInp.getAttribute('data-saved-mask') === '1' && pInp.value !== SAVED_PASS_MASK) {
          pInp.removeAttribute('data-saved-mask');
        }
      });
    }
  }

  var ahuAuthTab = 'qr';
  var ahuQrMode = 'cas';
  var ahuQrTimer = 0;
  var ahuQrSeq = 0;
  var ahuQrUrl = '';
  var ahuQrActive = false;
  var ahuQrPollInflight = false;

  function copyPlainText(txt, onOk, onErr) {
    if (!txt) { return; }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(onOk, function () { fallbackCopy(txt, onOk, onErr); });
    } else {
      fallbackCopy(txt, onOk, onErr);
    }
  }
  function fallbackCopy(txt, onOk, onErr) {
    try {
      var ta = document.createElement('textarea');
      ta.value = txt;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      if (ok) { if (onOk) { onOk(); } }
      else if (onErr) { onErr(); }
    } catch (_) {
      if (onErr) { onErr(); }
    }
  }

  function stopAhuQr(cancelServer) {
    ahuQrSeq++;
    ahuQrPollInflight = false;
    if (ahuQrTimer) { clearInterval(ahuQrTimer); ahuQrTimer = 0; }
    if (cancelServer && ahuQrActive && currentSchool === 'ahu') {
      ahuQrActive = false;
      jwApi('/api/jw/ahu_qr/cancel', {}).catch(function () {});
    } else if (cancelServer) {
      ahuQrActive = false;
    }
  }

  function setAhuQrStale(on, label) {
    var frame = $('jwAhuQrFrame');
    var stale = $('jwAhuQrStale');
    var txt = $('jwAhuQrStaleText');
    if (frame) { frame.classList.toggle('is-stale', !!on); }
    if (stale) { stale.hidden = !on; }
    if (txt && label) { txt.textContent = label; }
  }

  function setAhuQrLoading(on, label) {
    var ph = $('jwAhuQrPlaceholder');
    if (!ph) { return; }
    ph.hidden = !on;
    if (on) {
      ph.innerHTML = '<span class="jw-qr-spin" aria-hidden="true"></span><span>' + (label || '正在获取二维码…') + '</span>';
    }
  }

  function setAhuQrStatus(text, tone) {
    var el = $('jwAhuQrStatus');
    if (!el) { return; }
    el.textContent = text || '';
    el.classList.toggle('is-ok', tone === 'ok');
    el.classList.toggle('is-warn', tone === 'warn');
  }

  function syncAhuAuthUi() {
    var isAhu = currentSchool === 'ahu';
    var seg = $('jwAhuAuthSeg');
    var qrPane = $('jwAhuQrPane');
    var row = $('jwCredsRow');
    if (seg) {
      seg.hidden = !isAhu;
      seg.querySelectorAll('[data-ahu-auth]').forEach(function (b) {
        var on = b.getAttribute('data-ahu-auth') === ahuAuthTab;
        b.classList.toggle('is-on', on);
        b.setAttribute('aria-selected', on ? 'true' : 'false');
      });
    }
    var showQr = isAhu && ahuAuthTab === 'qr';
    if (qrPane) { qrPane.hidden = !showQr; }
    if (row) { row.hidden = showQr; }
    var modes = $('jwAhuQrModes');
    if (modes) {
      modes.querySelectorAll('[data-qr-mode]').forEach(function (b) {
        var on = b.getAttribute('data-qr-mode') === ahuQrMode;
        b.classList.toggle('is-on', on);
        b.setAttribute('aria-selected', on ? 'true' : 'false');
      });
    }
    var tip = $('jwAhuQrTip');
    if (tip) {
      tip.textContent = ahuQrMode === 'wechat'
        ? '使用已绑定安大教务的微信扫一扫，支持实时回显扫码状态（仅登录教务）。'
        : '微信或钉钉扫码确认，免输密码无滑块，并顺手同步登录安大校园卡；手机单机可点「复制授权链接」发给自己微信打开。';
    }
  }

  function pollAhuQrOnce(mySeq) {
    if (mySeq !== ahuQrSeq || ahuQrPollInflight) { return; }
    ahuQrPollInflight = true;
    jwApi('/api/jw/ahu_qr/poll').then(function (p) {
      ahuQrPollInflight = false;
      if (mySeq !== ahuQrSeq || !p) { return; }
      var st = p.status || 'idle';
      if (st === 'scanned') {
        setAhuQrStatus(p.message || '已扫码，请在微信确认登录', 'ok');
      } else if (st === 'confirming') {
        setAhuQrStatus(p.message || '已确认，正在进入安大教务…', 'ok');
      } else if (st === 'ok') {
        ahuQrActive = false;
        stopAhuQr(false);
        setAhuQrStale(false);
        // 扫码可能已切换账号并清理后端保存凭据，重置前端缓存避免下次展示旧密码掩码
        savedCreds.username = '';
        savedCreds.hasPassword = false;
        savedCreds.loaded = false;
        if ($('jwUserInput')) { $('jwUserInput').value = p.username || ''; }
        if ($('jwPassInput')) {
          $('jwPassInput').value = '';
          $('jwPassInput').removeAttribute('data-saved-mask');
        }
        setAhuQrStatus(p.message || '登录成功！', 'ok');
        hideCredsBox();
        setMsg(p.cardSynced ? '扫码登录成功，教务与校园卡已同步，正在拉取课表…' : '扫码登录成功，正在拉取课表…', true);
        if (p.cardSynced && window.HFUTCard && typeof window.HFUTCard.reload === 'function') {
          try { window.HFUTCard.reload(); } catch (_) {}
        }
        var act = pendingActionAfterCaptcha || activeTab || 'timetable';
        pendingActionAfterCaptcha = null;
        if (act === 'exams') { syncExams(true); }
        else if (act === 'profile') { syncProfile(true); }
        else if (act === 'program') { syncProgram(true); }
        else { syncTimetable(true); }
      } else if (st === 'idle' || st === 'expired' || st === 'cancelled' || st === 'error') {
        ahuQrActive = false;
        stopAhuQr(false);
        var staleLabel = st === 'expired' ? '已过期，点此刷新' : (st === 'cancelled' ? '已取消，点此刷新' : '已失效，点此刷新');
        setAhuQrStale(true, staleLabel);
        setAhuQrStatus(
          st === 'idle' ? '二维码会话已失效，请点击刷新' : (p.message || '扫码未完成，请点击刷新重试'),
          'warn'
        );
      }
    }).catch(function () {
      ahuQrPollInflight = false;
    });
  }

  function startAhuQr(mode) {
    if (currentSchool !== 'ahu') { return; }
    if (mode) { ahuQrMode = mode; }
    stopAhuQr(false);
    syncAhuAuthUi();
    var mySeq = ++ahuQrSeq;
    ahuQrUrl = '';
    var img = $('jwAhuQrImg');
    var copyBtn = $('jwAhuQrCopy');
    if (img) { img.hidden = true; img.removeAttribute('src'); }
    setAhuQrStale(false);
    setAhuQrLoading(true, '正在获取二维码…');
    if (copyBtn) { copyBtn.hidden = true; }
    setAhuQrStatus('正在向安大认证服务请求二维码…', '');
    ahuQrActive = true;

    jwApi('/api/jw/ahu_qr/start', { mode: ahuQrMode }).then(function (d) {
      if (mySeq !== ahuQrSeq) { return; }
      if (!d || !d.ok || !d.qrImage) {
        ahuQrActive = false;
        setAhuQrLoading(false);
        setAhuQrStale(true, '获取失败，点此重试');
        setAhuQrStatus((d && d.error) || '获取二维码失败', 'warn');
        return;
      }
      if (img) { img.src = d.qrImage; img.hidden = false; }
      setAhuQrLoading(false);
      setAhuQrStale(false);
      ahuQrUrl = d.qrUrl || '';
      if (copyBtn) { copyBtn.hidden = !ahuQrUrl; }
      setAhuQrStatus(d.message || '请扫码确认登录', '');

      ahuQrTimer = setInterval(function () {
        if (mySeq !== ahuQrSeq) { stopAhuQr(false); return; }
        pollAhuQrOnce(mySeq);
      }, 1500);
    }).catch(function () {
      if (mySeq !== ahuQrSeq) { return; }
      ahuQrActive = false;
      setAhuQrLoading(false);
      setAhuQrStale(true, '网络异常，点此重试');
      setAhuQrStatus('连接本地服务失败，请重试', 'warn');
    });
  }

  function showCredsBox(focusUser, preferTab) {
    var box = $('jwCredsBox');
    if (!box) { return; }
    wireCredsInputHelpers();
    box.hidden = false;
    if (currentSchool === 'ahu') {
      if (preferTab === 'qr' || preferTab === 'pwd') { ahuAuthTab = preferTab; }
      else if (!savedCreds.hasPassword) { ahuAuthTab = 'qr'; }
    }
    syncAhuAuthUi();
    fillCredsInputs();
    if (!savedCreds.loaded || (!savedCreds.username && !savedCreds.hasPassword)) {
      jwApi('/api/jw/state').then(function (d) {
        if (d) {
          updateSavedCredsFromState(d);
          fillCredsInputs();
        }
      });
    }
    if (currentSchool === 'ahu' && ahuAuthTab === 'qr') {
      startAhuQr(ahuQrMode);
      return;
    }
    var u = $('jwUserInput');
    var p = $('jwPassInput');
    if (focusUser && u) {
      if (u.value.trim() && p && !p.value) { p.focus(); }
      else { u.focus(); }
    }
  }

  function hideCredsBox() {
    stopAhuQr(true);
    var box = $('jwCredsBox');
    if (box) { box.hidden = true; }
  }

  function ensureJwLoginThen(actionName, useVpn, nextFn) {
    setMsg('');
    hideCaptcha();
    var isAhu = currentSchool === 'ahu';
    return jwApi('/api/jw/login', { useWebvpn: useVpn }).then(function (lr) {
      if (lr && lr.needCreds) {
        pendingActionAfterCaptcha = actionName;
        showCredsBox(true);
        setMsg(lr.error || (isAhu ? '请先填写安大学号与教务密码' : '请先填写工大学号与统一认证密码'));
        return null;
      }
      if (lr && lr.needCaptcha) {
        if (lr.captchaImage) {
          pendingActionAfterCaptcha = actionName;
          showCaptcha(lr.captchaImage);
          setMsg(lr.error || (isAhu ? '请输入安大教务图形验证码' : '请输入统一认证图形验证码'));
        } else {
          hideCaptcha();
          if (isAhu) {
            pendingActionAfterCaptcha = actionName;
            showCredsBox(false, 'qr');
            setMsg('教务触发滑块风控，可直接用下方扫码登录（免滑块）');
          } else {
            setMsg(lr.error || '教务需要人机验证，请稍后重试');
          }
        }
        return null;
      }
      if (!lr || !lr.ok) {
        setMsg((lr && lr.error) || '教务登录失败');
        return null;
      }
      hideCredsBox();
      return nextFn();
    });
  }

  function saveCredsAndLogin() {
    var uInp = $('jwUserInput');
    var pInp = $('jwPassInput');
    var saveBtn = $('jwCredsSave');
    var u = (uInp && uInp.value || '').trim();
    var p = (pInp && pInp.value || '');
    var isAhu = currentSchool === 'ahu';
    var pwdName = isAhu ? '安大教务密码' : '统一认证密码';
    var usingMask = !!(pInp && pInp.getAttribute('data-saved-mask') === '1' && p === SAVED_PASS_MASK);
    if (!u) {
      setMsg(isAhu ? '请填写安大学号' : '请填写工大学号');
      if (uInp) { uInp.focus(); }
      return;
    }
    var canReuseSaved = savedCreds.hasPassword && savedCreds.username && u === savedCreds.username;
    if (usingMask) {
      if (!canReuseSaved) {
        setMsg('切换新学号时请重新输入对应的' + pwdName);
        if (pInp) {
          pInp.value = '';
          pInp.removeAttribute('data-saved-mask');
          pInp.focus();
        }
        return;
      }
      p = '';
    } else if (!p && !canReuseSaved) {
      setMsg('请同时填写学号和' + pwdName);
      if (pInp) { pInp.focus(); }
      return;
    }
    var useVpn = getExplicitWebvpn();
    if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = '登录中…'; }
    setMsg('');
    jwApi('/api/jw/login', {
      username: u,
      password: p,
      useWebvpn: useVpn,
      force: true
    }).then(function (lr) {
      if (lr && (lr.ok || (!isAhu && lr.needCaptcha))) {
        savedCreds.username = u;
        savedCreds.hasPassword = true;
        savedCreds.loaded = true;
      }
      if (lr && lr.needCaptcha) {
        if (lr.captchaImage) {
          hideCredsBox();
          showCaptcha(lr.captchaImage);
          setMsg(lr.error || '账号已保存，请输入图形验证码完成登录');
        } else if (isAhu) {
          hideCaptcha();
          showCredsBox(false, 'qr');
          setMsg('安大教务触发滑块风控，请直接用下方扫码登录（免滑块）');
        } else {
          hideCredsBox();
          hideCaptcha();
          setMsg(lr.error || '账号已保存，但教务需要人机验证，请稍后重试');
        }
        return;
      }
      if (!lr || !lr.ok) {
        setMsg((lr && lr.error) || '登录失败');
        return;
      }
      hideCredsBox();
      setMsg((isAhu ? '安大教务' : '统一认证') + '登录成功，正在同步数据…', true);
      var act = pendingActionAfterCaptcha || activeTab || 'timetable';
      pendingActionAfterCaptcha = '';
      if (act === 'exams') { syncExams(true); }
      else if (act === 'profile') { syncProfile(true); }
      else if (act === 'program') { syncProgram(true); }
      else { syncTimetable(true); }
    }).finally(function () {
      if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = '保存并同步'; }
    });
  }

  function syncTimetable(force) {
    var btn = $('jwSyncBtn');
    var semSel = $('jwSemesterSelect');
    var semId = semSel && semSel.value ? Number(semSel.value) : null;
    var useVpn = getExplicitWebvpn();
    if (btn) { btn.disabled = true; btn.textContent = '同步中…'; }

    ensureJwLoginThen('timetable', useVpn, function () {
      return jwApi('/api/jw/timetable', {
        semesterId: semId,
        force: !!force,
        useWebvpn: useVpn
      });
    }).then(function (tr) {
      if (!tr) { return; }
      renderTimetable(tr);
      if (tr.ok) {
        setMsg('课表已同步（共 ' + (tr.courses || []).length + ' 门次）', true);
      } else {
        setMsg(tr.error || '同步课表失败');
      }
    }).finally(function () {
      if (btn) { btn.disabled = false; btn.textContent = '同步课表'; }
    });
  }

  function syncExams(force) {
    var btn = $('jwExamSyncBtn');
    var useVpn = getExplicitWebvpn();
    if (btn) { btn.disabled = true; btn.textContent = '查询中…'; }

    ensureJwLoginThen('exams', useVpn, function () {
      return jwApi('/api/jw/exams', { force: !!force, useWebvpn: useVpn });
    }).then(function (er) {
      if (!er) { return; }
      renderExams(er.exams);
      if (er.ok) {
        if (state) { state.exams = er.exams || []; }
        renderHomeUpcomingExams(er.exams || []);
        refreshJwStatusOnly();
        setMsg('考试安排已更新（共 ' + (er.exams || []).length + ' 场）', true);
      } else {
        setMsg(er.error || '拉取考试安排失败');
      }
    }).finally(function () {
      if (btn) { btn.disabled = false; btn.textContent = '刷新考试安排'; }
    });
  }

  function syncProfile(force) {
    var btn = $('jwProfileSyncBtn');
    var useVpn = getExplicitWebvpn();
    if (btn) { btn.disabled = true; btn.textContent = '查询中…'; }

    ensureJwLoginThen('profile', useVpn, function () {
      return jwApi('/api/jw/profile', { force: !!force, useWebvpn: useVpn });
    }).then(function (pr) {
      if (!pr) { return; }
      renderProfile(pr.profile);
      if (pr.ok) {
        if (state) { state.profile = pr.profile || {}; }
        refreshJwStatusOnly();
        setMsg('个人学籍档案已更新', true);
      } else {
        setMsg(pr.error || '拉取个人信息失败');
      }
    }).finally(function () {
      if (btn) { btn.disabled = false; btn.textContent = '刷新个人档案'; }
    });
  }

  function submitCaptcha() {
    var inp = $('jwCaptchaInput');
    var subBtn = $('jwCaptchaSubmit');
    var isAhu = (currentSchool === 'ahu');
    var code = (inp && inp.value || '').trim();
    if (!code) { setMsg('请输入 4 位图形验证码'); return; }
    if (subBtn) { subBtn.disabled = true; subBtn.textContent = '验证中…'; }
    jwApi('/api/jw/login', {
      captcha: code,
      useWebvpn: getExplicitWebvpn(),
      force: true
    }).then(function (lr) {
      if (lr && lr.needCaptcha) {
        if (lr.captchaImage) {
          showCaptcha(lr.captchaImage);
          setMsg(lr.error || '请重新输入验证码');
        } else {
          hideCaptcha();
          if (isAhu) {
            showCredsBox(false, 'qr');
            setMsg('教务触发滑块风控，可直接用下方扫码登录（免滑块）');
          } else {
            setMsg(lr.error || '教务需要人机验证，请稍后重试');
          }
        }
        return;
      }
      if (!lr || !lr.ok) {
        var err = (lr && lr.error) || '登录失败';
        if (err.indexOf('验证码') >= 0) {
          // 后端已消费本次 CAS 会话，自动换新验证码避免二次提交撞空会话
          refreshCaptcha('验证码错误，已自动刷新，请重新输入');
        } else {
          setMsg(err);
        }
        return;
      }
      hideCaptcha();
      setMsg('教务登录成功，正在同步数据…', true);
      var act = pendingActionAfterCaptcha;
      pendingActionAfterCaptcha = '';
      if (act === 'exams') { syncExams(true); }
      else if (act === 'profile') { syncProfile(true); }
      else if (act === 'program') { syncProgram(true); }
      else if (act === 'timetable') { syncTimetable(true); }
    }).finally(function () {
      if (subBtn) { subBtn.disabled = false; subBtn.textContent = '提交验证'; }
    });
  }

  function convertWebVpn(action) {
    var inp = $('jwVpnInput');
    var outBox = $('jwVpnOutput');
    var copyBtn = $('jwVpnCopy');
    var url = (inp && inp.value || '').trim();
    if (!url) { setMsg('请先粘贴需要转换的链接'); return; }
    setMsg('');
    jwApi('/api/jw/webvpn', { url: url, action: action || 'auto' }).then(function (d) {
      if (!d || !d.ok) {
        setMsg((d && d.error) || '转换失败');
        return;
      }
      if (outBox) {
        outBox.hidden = false;
        outBox.textContent = d.output || '';
      }
      if (copyBtn) { copyBtn.hidden = !d.output; }
      setMsg(d.mode === 'decoded' ? '已还原为校内原始链接' : '已转换为 WebVPN 加密链接', true);
    });
  }

  function syncTopButtonForTab(name) {
    var btn = $('jwSyncBtn');
    if (!btn) { return; }
    var labels = {
      timetable: '同步课表',
      exams: '刷新考试',
      news: '刷新通知',
      program: '同步方案',
      profile: '刷新档案'
    };
    if (name === 'webvpn') {
      btn.hidden = true;
    } else {
      btn.hidden = false;
      btn.textContent = labels[name] || '同步课表';
    }
  }

  function runActiveTabSync() {
    if (activeTab === 'exams') { syncExams(true); }
    else if (activeTab === 'news') { loadNews(1); }
    else if (activeTab === 'program') { syncProgram(true); }
    else if (activeTab === 'profile') { syncProfile(true); }
    else if (activeTab === 'timetable') { syncTimetable(true); }
  }

  function switchTab(name) {
    if (!currentCaps.hasJw) {
      document.querySelectorAll('#viewJw .jw-pane').forEach(function (p) { p.hidden = true; });
      return;
    }
    var target = name || 'timetable';
    if ((target === 'news' && !currentCaps.hasNews) || (target === 'webvpn' && !currentCaps.hasWebvpn)) {
      target = 'exams';
    }
    activeTab = target;
    if (activeTab !== 'timetable') {
      lastAcademicTab = activeTab;
    }
    document.querySelectorAll('#viewJw .jw-tab').forEach(function (t) {
      var on = t.getAttribute('data-jw-tab') === activeTab;
      t.classList.toggle('is-active', on);
      t.setAttribute('aria-selected', on ? 'true' : 'false');
      if (on && t.scrollIntoView) {
        try { t.scrollIntoView({ inline: 'center', block: 'nearest', behavior: 'smooth' }); } catch (_) {}
      }
    });
    document.querySelectorAll('#viewJw .jw-pane').forEach(function (p) {
      p.hidden = p.getAttribute('data-jw-pane') !== activeTab;
    });
    syncTopButtonForTab(activeTab);
    if (activeTab === 'news' && currentCaps.hasNews && !newsLoadedOnce) {
      newsLoadedOnce = true;
      loadNews(1);
    } else if (state && state.loggedIn) {
      if (activeTab === 'exams' && !(state.exams && state.exams.length)) {
        syncExams(false);
      } else if (activeTab === 'profile' && !(state.profile && state.profile.name)) {
        syncProfile(false);
      } else if (activeTab === 'program' && !(state.program && state.program.modules && state.program.modules.length)) {
        syncProgram(false);
      }
    }
  }

  function closeOtherFullPages() {
    if (document.body.classList.contains('mode-card') && window.HFUTCard && typeof window.HFUTCard.close === 'function') {
      window.HFUTCard.close();
    }
    ['settingsBackdrop', 'aboutBackdrop', 'funReportBackdrop'].forEach(function (id) {
      var el = $(id);
      if (el) { el.classList.remove('open'); }
    });
  }

  function openJw(mode) {
    var view = $('viewJw');
    var btnJw = $('btnJw');
    var btnTt = $('btnTimetable');
    var titleEl = $('jwModalTitle');
    if (!view) { return; }
    closeOtherFullPages();
    var isTt = (mode === 'timetable');
    var now = new Date();
    var todayKey = now.getFullYear() + '-' + (now.getMonth() + 1) + '-' + now.getDate();
    if (lastOpenedDate && lastOpenedDate !== todayKey) {
      selectedWeek = -1;
      userPickedWeek = false;
    }
    lastOpenedDate = todayKey;
    document.body.classList.add('mode-jw');
    document.body.classList.toggle('mode-tt', isTt);
    view.hidden = false;
    if (btnJw) { btnJw.setAttribute('aria-pressed', isTt ? 'false' : 'true'); }
    if (btnTt) { btnTt.setAttribute('aria-pressed', isTt ? 'true' : 'false'); }
    if (titleEl) {
      var scTitle = currentSchool === 'ahu' ? '安大教务' : (currentSchool === 'none' ? '校内教务' : '工大教务');
      titleEl.textContent = isTt ? '我的课表' : scTitle;
    }
    switchTab(isTt ? 'timetable' : (lastAcademicTab || 'exams'));
    // 每次打开板块都重新拉 state：探活结果（sessionAlive）随时间变化，
    // 只在启动时读一次会把「已断连」状态卡死在旧值上。
    loadCachedState();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  function closeJw() {
    hideCredsBox();
    var view = $('viewJw');
    var btnJw = $('btnJw');
    var btnTt = $('btnTimetable');
    document.body.classList.remove('mode-jw');
    document.body.classList.remove('mode-tt');
    if (view) { view.hidden = true; }
    if (btnJw) { btnJw.setAttribute('aria-pressed', 'false'); }
    if (btnTt) { btnTt.setAttribute('aria-pressed', 'false'); }
  }

  function toggleTimetable() {
    if (document.body.classList.contains('mode-jw') && document.body.classList.contains('mode-tt')) {
      closeJw();
    } else {
      openJw('timetable');
    }
  }

  function toggleAcademic() {
    if (document.body.classList.contains('mode-jw') && !document.body.classList.contains('mode-tt')) {
      closeJw();
    } else {
      openJw('academic');
    }
  }

  /**
   * 统一物理返回键 / 侧滑返回处理（供 Android MainActivity.onBackPressed 调用）：
   * 按层级从最顶层浮层 -> 弹层 -> 全窗口 -> 教务/课表逐级返回，不再直接退出应用。
   */
  function handleSystemBack() {
    var liveZoom = $('liveZoom');
    if (liveZoom && !liveZoom.hidden) {
      if (window.HFUTLivePlayer && typeof window.HFUTLivePlayer.closeZoom === 'function') {
        window.HFUTLivePlayer.closeZoom();
      } else {
        var lzClose = $('liveZoomClose');
        if (lzClose) { lzClose.click(); }
      }
      return true;
    }
    var presZoom = $('yktPresZoom');
    if (presZoom && !presZoom.hidden) {
      var pzClose = $('yktPzClose');
      if (pzClose) { pzClose.click(); } else { presZoom.hidden = true; }
      return true;
    }
    // 优先点击各弹层自身的关闭/取消按钮，确保定时器、摄像头流与安卓 mode-* 状态被干净回收
    var overlays = [
      ['ruleCourseBackdrop', 'ruleCourseClose'],
      ['cxFaceZoomBackdrop', 'cxFaceZoomClose'],
      ['cxCapBackdrop', 'cxCapCancel'],
      ['cxGestureBackdrop', ''],
      ['cxInputBackdrop', 'cxInputCancel'],
      ['cxLocBackdrop', 'cxLocCancel'],
      ['yktLiveQrBackdrop', 'yktLiveQrClose'],
      ['yktQBackdrop', 'yktQClose'],
      ['yktPresBackdrop', 'yktPresClose'],
      ['diagBackdrop', 'diagClose'],
      ['yktAppBackdrop', 'yktAppCancel'],
      ['updateBackdrop', 'updateLater'],
      ['loginBackdrop', 'btnCancel'],
      ['cxLoginBackdrop', 'cxLoginCancel'],
      ['cxFaceBackdrop', 'cxFaceCancel'],
      ['settingsBackdrop', 'settingsDone'],
      ['aboutBackdrop', 'aboutClose'],
      ['funReportBackdrop', 'funRepClose'],
      ['cardPayBackdrop', 'cardPayClose']
    ];
    for (var i = 0; i < overlays.length; i++) {
      var id = overlays[i][0];
      var closeId = overlays[i][1];
      var el = $(id);
      if (el && el.classList.contains('open')) {
        if (closeId) {
          var cbtn = $(closeId);
          if (cbtn && !cbtn.hidden) { cbtn.click(); return true; }
        }
        el.classList.remove('open');
        if (id === 'settingsBackdrop') { document.body.classList.remove('mode-settings'); }
        if (id === 'aboutBackdrop') { document.body.classList.remove('mode-about'); }
        return true;
      }
    }
    if (document.body.classList.contains('mode-card') && window.HFUTCard && typeof window.HFUTCard.close === 'function') {
      window.HFUTCard.close();
      return true;
    }
    if (document.body.classList.contains('mode-jw')) {
      var det = $('jwCourseDetail');
      if (det && !det.hidden) { det.hidden = true; return true; }
      var crd = $('jwCredsBox');
      if (crd && !crd.hidden) { hideCredsBox(); return true; }
      var cap = $('jwCaptchaBox');
      if (cap && !cap.hidden) { cap.hidden = true; return true; }
      closeJw();
      return true;
    }
    return false;
  }
  window.HFUTBack = handleSystemBack;

  function refreshCaptcha(customMsg) {
    var useVpn = getExplicitWebvpn();
    jwApi('/api/jw/login', { useWebvpn: useVpn, force: true }).then(function (lr) {
      if (lr && lr.needCaptcha && lr.captchaImage) {
        showCaptcha(lr.captchaImage);
        setMsg(typeof customMsg === 'string' && customMsg ? customMsg : '已刷新图形验证码', !(typeof customMsg === 'string' && customMsg));
      } else if (lr && lr.error) {
        setMsg(lr.error);
      }
    });
  }

  function syncInlineSubpages() {
    var ids = [
      ['settingsBackdrop', 'mode-settings', 'btnSettings'],
      ['aboutBackdrop', 'mode-about', 'btnAbout'],
      ['funReportBackdrop', 'mode-fun', 'btnOpenFunReport'],
      ['yktQBackdrop', 'mode-ykt-q', ''],
      ['yktPresBackdrop', 'mode-ykt-pres', '']
    ];
    var anyOpen = false;
    ids.forEach(function (item) {
      var el = $(item[0]);
      var open = !!(el && el.classList.contains('open'));
      document.body.classList.toggle(item[1], open);
      var btn = $(item[2]);
      if (btn) { btn.classList.toggle('is-nav-active', open); }
      if (open) { anyOpen = true; }
    });
    document.body.classList.toggle('mode-subpage', anyOpen);
  }

  function mountInlineSubpages() {
    var appEl = document.querySelector('.app');
    var jwEl = $('viewJw');
    if (!appEl) { return; }
    var ids = ['settingsBackdrop', 'aboutBackdrop', 'funReportBackdrop', 'yktQBackdrop', 'yktPresBackdrop'];
    ids.forEach(function (id) {
      var el = $(id);
      if (!el) { return; }
      el.classList.add('inline-subpage');
      // 迁入 .app 内部、紧跟顶栏和主区之后，实现与「课表 / 教务」完全一致的页内全局切换
      if (jwEl && jwEl.parentNode === appEl) {
        appEl.insertBefore(el, jwEl.nextSibling);
      } else {
        appEl.appendChild(el);
      }
      if (typeof MutationObserver !== 'undefined') {
        new MutationObserver(function () {
          if (el.classList.contains('open')) {
            // 互斥关闭其他页内大板块（含课表/教务/校园卡及其他子页）
            if (document.body.classList.contains('mode-jw')) { closeJw(); }
            if (document.body.classList.contains('mode-card') && window.HFUTCard && typeof window.HFUTCard.close === 'function') {
              window.HFUTCard.close();
            }
            ids.forEach(function (other) {
              if (other !== id) {
                var oel = $(other);
                if (oel && oel.classList.contains('open')) { oel.classList.remove('open'); }
              }
            });
            window.scrollTo({ top: 0, behavior: 'smooth' });
          }
          syncInlineSubpages();
        }).observe(el, { attributes: true, attributeFilter: ['class'] });
      }
    });
    // 点击已激活的设置 / 说明 / 成就顶栏按钮时，再次点击直接切回主界面
    [
      ['btnSettings', 'settingsBackdrop'],
      ['btnAbout', 'aboutBackdrop'],
      ['btnOpenFunReport', 'funReportBackdrop']
    ].forEach(function (pair) {
      var btn = $(pair[0]);
      var bd = $(pair[1]);
      if (!btn || !bd) { return; }
      btn.addEventListener('click', function (e) {
        if (bd.classList.contains('open')) {
          e.preventDefault();
          e.stopImmediatePropagation();
          bd.classList.remove('open');
          syncInlineSubpages();
        }
      }, true);
    });
    syncInlineSubpages();
  }

  function init() {
    mountInlineSubpages();
    var btnOpen = $('btnJw');
    var btnTt = $('btnTimetable');
    var btnClose = $('jwCloseBtn');
    if (btnOpen) { btnOpen.addEventListener('click', toggleAcademic); }
    if (btnTt) { btnTt.addEventListener('click', toggleTimetable); }
    if (btnClose) { btnClose.addEventListener('click', closeJw); }
    // 点击顶栏品牌文字或在线课堂按钮也可顺手切回课堂主区
    var brandH1 = document.querySelector('.brand h1');
    if (brandH1) {
      brandH1.style.cursor = 'pointer';
      brandH1.addEventListener('click', function () {
        if (document.body.classList.contains('mode-jw')) { closeJw(); }
        if (document.body.classList.contains('mode-card') && window.HFUTCard && typeof window.HFUTCard.close === 'function') {
          window.HFUTCard.close();
        }
      });
    }
    var btnYkt = $('btnYkt');
    if (btnYkt) {
      btnYkt.addEventListener('click', function () {
        if (document.body.classList.contains('mode-jw')) { closeJw(); }
        if (document.body.classList.contains('mode-card') && window.HFUTCard && typeof window.HFUTCard.close === 'function') {
          window.HFUTCard.close();
        }
      });
    }
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        if (e.defaultPrevented) { return; }
        // 付款码弹层或其它顶层弹层 / 放大浮层 / 引导页打开时 Esc 只关最上层，别连底层教务/卡片页一起退出
        var payBd = $('cardPayBackdrop');
        if (payBd && payBd.classList.contains('open')) { return; }
        if (document.querySelector('.backdrop.open')) { return; }
        var lz = $('liveZoom');
        if (lz && !lz.hidden) { return; }
        var pz = $('yktPresZoom');
        if (pz && !pz.hidden) { return; }
        if (window.HFUTOnboarding && typeof window.HFUTOnboarding.isOpen === 'function' && window.HFUTOnboarding.isOpen()) {
          return;
        }
        if (document.body.classList.contains('mode-jw')) { closeJw(); }
        if (document.body.classList.contains('mode-card') && window.HFUTCard && typeof window.HFUTCard.close === 'function') {
          window.HFUTCard.close();
        }
      }
    });

    document.querySelectorAll('#viewJw .jw-tab').forEach(function (t) {
      t.addEventListener('click', function () {
        switchTab(t.getAttribute('data-jw-tab') || 'timetable');
      });
    });

    var capImg = $('jwCaptchaImg');
    if (capImg) { capImg.addEventListener('click', refreshCaptcha); }

    var homeToday = $('homeTodaySchedule');
    if (homeToday) {
      homeToday.addEventListener('click', function () {
        openJw('timetable');
      });
    }
    var homeEx = $('homeUpcomingExams');
    if (homeEx) {
      homeEx.addEventListener('click', function () {
        lastAcademicTab = 'exams';
        openJw('academic');
      });
    }
    // 绑定教务页与设置页的双校运行时切换入口
    document.querySelectorAll('#jwNoneCard [data-jw-school]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var sc = btn.getAttribute('data-jw-school') || 'hfut';
        if (sc !== currentSchool) { switchSchool(sc); }
      });
    });
    document.querySelectorAll('#setSchoolSeg [data-set-school]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var sc = btn.getAttribute('data-set-school') || 'hfut';
        if (sc !== currentSchool) { switchSchool(sc); }
      });
    });

    // 启动时静默读一次本地缓存，同步当前学校能力集并挂上今日课表与考试卡片
    jwApi('/api/jw/state').then(function (d) {
      if (d) {
        state = d;
        if (d.school) { applySchoolUI(d.school, d.capabilities); }
        if (d.courses) { renderHomeTodaySchedule(d); }
        if (d.exams) { renderHomeUpcomingExams(d.exams); }
      }
    });
    TimerHub.every('jw.homeToday', 60000, function () {
      if (state && state.courses) { renderHomeTodaySchedule(state); }
    }, { pauseOffline: false });

    window.HFUTJw = { open: openJw, close: closeJw, toggle: toggleAcademic, openTimetable: toggleTimetable };
    window.HFUTSchool = {
      current: function () { return currentSchool; },
      capabilities: function () { return currentCaps; },
      caps: function () { return currentCaps; },
      apply: applySchoolUI,
      switchTo: switchSchool
    };

    var syncBtn = $('jwSyncBtn');
    if (syncBtn) { syncBtn.addEventListener('click', runActiveTabSync); }
    var acctBtn = $('jwAcctBtn');
    if (acctBtn) {
      acctBtn.addEventListener('click', function () {
        var box = $('jwCredsBox');
        if (box && !box.hidden) { hideCredsBox(); }
        else { showCredsBox(true); }
      });
    }
    var credsCancel = $('jwCredsCancel');
    if (credsCancel) { credsCancel.addEventListener('click', hideCredsBox); }
    var ahuAuthSeg = $('jwAhuAuthSeg');
    if (ahuAuthSeg) {
      ahuAuthSeg.addEventListener('click', function (e) {
        var btn = e.target && e.target.closest ? e.target.closest('[data-ahu-auth]') : null;
        if (!btn) { return; }
        var tab = btn.getAttribute('data-ahu-auth') || 'qr';
        if (tab === ahuAuthTab) { return; }
        ahuAuthTab = tab;
        syncAhuAuthUi();
        if (tab === 'qr') {
          startAhuQr(ahuQrMode);
        } else {
          stopAhuQr(true);
          var u = $('jwUserInput');
          if (u) { u.focus(); }
        }
      });
    }
    var ahuQrModes = $('jwAhuQrModes');
    if (ahuQrModes) {
      ahuQrModes.addEventListener('click', function (e) {
        var btn = e.target && e.target.closest ? e.target.closest('[data-qr-mode]') : null;
        if (!btn) { return; }
        var m = btn.getAttribute('data-qr-mode') || 'cas';
        if (m === ahuQrMode && ahuQrTimer) { return; }
        startAhuQr(m);
      });
    }
    var ahuQrRefresh = $('jwAhuQrRefresh');
    if (ahuQrRefresh) { ahuQrRefresh.addEventListener('click', function () { startAhuQr(ahuQrMode); }); }
    var ahuQrFrame = $('jwAhuQrFrame');
    if (ahuQrFrame) {
      ahuQrFrame.addEventListener('click', function () { startAhuQr(ahuQrMode); });
      ahuQrFrame.addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          startAhuQr(ahuQrMode);
        }
      });
    }
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden && ahuQrTimer && currentSchool === 'ahu') {
        pollAhuQrOnce(ahuQrSeq);
      }
    });
    var ahuQrCopy = $('jwAhuQrCopy');
    if (ahuQrCopy) {
      ahuQrCopy.addEventListener('click', function () {
        if (!ahuQrUrl) { return; }
        copyPlainText(ahuQrUrl, function () {
          setAhuQrStatus('已复制授权链接，去微信粘贴打开确认即可', 'ok');
          setMsg('已复制智慧安大授权链接，可在微信中打开确认', true);
        }, function () {
          setMsg('复制失败，请截屏二维码到微信扫一扫');
        });
      });
    }
    var credsSave = $('jwCredsSave');
    if (credsSave) { credsSave.addEventListener('click', saveCredsAndLogin); }
    var passInp = $('jwPassInput');
    if (passInp) {
      passInp.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { saveCredsAndLogin(); }
      });
    }
    var examBtn = $('jwExamSyncBtn');
    if (examBtn) { examBtn.addEventListener('click', function () { syncExams(true); }); }
    var profBtn = $('jwProfileSyncBtn');
    if (profBtn) { profBtn.addEventListener('click', function () { syncProfile(true); }); }
    var progBtn = $('jwProgSyncBtn');
    if (progBtn) { progBtn.addEventListener('click', function () { syncProgram(true); }); }

    renderNewsCats();
    var newsSrc = $('jwNewsSource');
    if (newsSrc) {
      newsSrc.addEventListener('change', function () {
        renderNewsCats();
        if ($('jwNewsKw')) { $('jwNewsKw').value = ''; }
        loadNews(1);
      });
    }
    var newsCat = $('jwNewsCat');
    if (newsCat) { newsCat.addEventListener('change', function () { loadNews(1); }); }
    var newsLoad = $('jwNewsLoadBtn');
    if (newsLoad) { newsLoad.addEventListener('click', function () { loadNews(1); }); }
    var newsKw = $('jwNewsKw');
    if (newsKw) {
      newsKw.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { loadNews(1); }
      });
    }
    var newsPrev = $('jwNewsPrev');
    if (newsPrev) { newsPrev.addEventListener('click', function () { loadNews(newsPage - 1); }); }
    var newsNext = $('jwNewsNext');
    if (newsNext) { newsNext.addEventListener('click', function () { loadNews(newsPage + 1); }); }

    var semSel = $('jwSemesterSelect');
    if (semSel) {
      semSel.addEventListener('change', function () { syncTimetable(true); });
    }

    var wPrev = $('jwWeekPrev');
    var wNext = $('jwWeekNext');
    var wCur = $('jwWeekCurBtn');
    var wAll = $('jwWeekAllBtn');
    if (wPrev) {
      wPrev.addEventListener('click', function () {
        var base = selectedWeek > 0 ? selectedWeek : computeCurrentWeek(state && state.week1Monday, state && state.semesterId);
        selectedWeek = Math.max(1, base - 1);
        userPickedWeek = true;
        renderTimetable(state);
      });
    }
    if (wNext) {
      wNext.addEventListener('click', function () {
        var base = selectedWeek > 0 ? selectedWeek : computeCurrentWeek(state && state.week1Monday, state && state.semesterId);
        selectedWeek = Math.min(22, base + 1);
        userPickedWeek = true;
        renderTimetable(state);
      });
    }
    if (wCur) {
      wCur.addEventListener('click', function () {
        selectedWeek = computeCurrentWeek(state && state.week1Monday, state && state.semesterId);
        userPickedWeek = false;
        renderTimetable(state);
      });
    }
    if (wAll) {
      wAll.addEventListener('click', function () {
        if (selectedWeek === 0) {
          selectedWeek = computeCurrentWeek(state && state.week1Monday, state && state.semesterId);
          userPickedWeek = false;
        } else {
          selectedWeek = 0;
          userPickedWeek = true;
        }
        renderTimetable(state);
      });
    }

    var vpnChk = $('jwWebvpnToggle');
    if (vpnChk) {
      vpnChk.addEventListener('change', function () {
        var on = !!vpnChk.checked;
        userToggledWebvpn = true;
        jwApi('/api/settings', { jw: { webVpn: on } });
        // 同步切换已渲染通知列表的外链通道
        if (lastNewsItems.length) {
          document.querySelectorAll('#jwNewsList .jw-news-item').forEach(function (a, i) {
            var it = lastNewsItems[i];
            if (it) { a.href = (on && it.vpnLink) ? it.vpnLink : (it.link || '#'); }
          });
        }
        setMsg(on ? '已切换为校外 WebVPN 通道' : '已切换为校园网直连通道', true);
      });
    }

    var capSub = $('jwCaptchaSubmit');
    if (capSub) { capSub.addEventListener('click', submitCaptcha); }
    var capInp = $('jwCaptchaInput');
    if (capInp) {
      capInp.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { submitCaptcha(); }
      });
    }

    var vpnInp = $('jwVpnInput');
    if (vpnInp) {
      vpnInp.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') { convertWebVpn('auto'); }
      });
    }
    document.querySelectorAll('#viewJw .jw-preset-chip').forEach(function (chip) {
      chip.addEventListener('click', function () {
        var u = chip.getAttribute('data-vpn-url') || '';
        if (vpnInp) { vpnInp.value = u; }
        convertWebVpn('encode');
      });
    });

    var vpnAuto = $('jwVpnAuto');
    var vpnEnc = $('jwVpnEncode');
    var vpnDec = $('jwVpnDecode');
    var vpnCopy = $('jwVpnCopy');
    if (vpnAuto) { vpnAuto.addEventListener('click', function () { convertWebVpn('auto'); }); }
    if (vpnEnc) { vpnEnc.addEventListener('click', function () { convertWebVpn('encode'); }); }
    if (vpnDec) { vpnDec.addEventListener('click', function () { convertWebVpn('decode'); }); }
    if (vpnCopy) {
      vpnCopy.addEventListener('click', function () {
        var outBox = $('jwVpnOutput');
        var txt = (outBox && outBox.textContent || '').trim();
        if (!txt) { return; }
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(txt).then(function () {
            setMsg('已复制到剪贴板', true);
          }).catch(function () { setMsg('复制失败，请手动选中复制'); });
        }
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
