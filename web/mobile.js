/* ============================================================================
   mobile.js —— HFUTone Android 3.0 原生感四栏底部导航 + 行为适配

   桌面端完全不执行（首行判定退出）。核心能力：
     1. 优先由原生桥 window.HFUTAndroid 判定安卓环境（UA 兜底）；
     2. 常驻底部四栏主导航（课堂 / 教务 / 守护 / 设置），与 jw.js / ppt.js 100% 同步；
     3. 课堂首屏朱砂 Hero 优先卡（待处理签到 > 正在上课/下节课）+ 双行守护条；
     4. 教室 PPT 直播折叠条（/api/live/campus 校园网门控 → 确认态 → 手动拉流 → 收起即停流）；
     5. 非内联弹层（.backdrop:not(.inline-subpage)）Bottom Sheet 滚锁 + 软键盘高度适配。
   ========================================================================== */
(function () {
  'use strict';

  var isAndroid = !!(window.HFUTAndroid || /Android/i.test(navigator.userAgent || ''));
  if (!isAndroid) {
    return;
  }

  if (document.documentElement) {
    document.documentElement.classList.add('is-android');
  }
  var body = document.body;
  if (body) {
    body.classList.add('is-android');
    body.classList.add('android-tab-classroom');
    var sub = document.getElementById('brandSub');
    if (sub) { sub.textContent = '雨课堂 · 学习通 · 教务'; }
    var urlRow = document.querySelector('.set-url-android');
    if (urlRow) { urlRow.hidden = false; }
  }

  function $(id) { return document.getElementById(id); }

  function showToast(msg, kind, id) {
    if (typeof window.HFUTToast === 'function') {
      return window.HFUTToast(msg, kind, id);
    }
    var wrap = $('toasts');
    if (!wrap) { return null; }
    var norm = kind ? String(kind).replace(/^is-/, '') : '';
    var el = document.createElement('div');
    el.className = 'toast' + (norm ? ' ' + norm : '');
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(function () { el.classList.add('out'); }, 2600);
    setTimeout(function () { el.remove(); }, 2960);
    return el;
  }

  /* ---------- 跨平台未签到红点聚合（雨课堂 + 学习通） ---------- */
  var unread = { ykt: 0, cx: 0 };
  window.HFUTSyncUnread = function (plat, n) {
    var cnt = Math.max(0, Number(n) || 0);
    if (plat === 'ykt') { unread.ykt = cnt; }
    else if (plat === 'cx') { unread.cx = cnt; }

    var yEl = $('yktTabCount');
    if (yEl) {
      yEl.textContent = String(unread.ykt);
      yEl.hidden = unread.ykt <= 0;
    }
    var cEl = $('cxTabCount');
    if (cEl) {
      cEl.textContent = String(unread.cx);
      cEl.hidden = unread.cx <= 0;
    }
    var total = unread.ykt + unread.cx;
    var topBadge = $('androidPendingBadge');
    if (topBadge) {
      topBadge.textContent = String(total);
      topBadge.hidden = total <= 0;
    }
    refreshHeroCard();
  };

  /* ---------- 底部四栏常驻主导航（课堂 / 教务 / 守护 / 设置） ---------- */
  var currentTab = 'classroom';
  var switchingTab = false;

  function setActiveNavVisual(tab) {
    currentTab = tab;
    if (body) {
      body.classList.toggle('android-tab-classroom', tab === 'classroom');
      body.classList.toggle('android-tab-jw', tab === 'jw');
      body.classList.toggle('android-tab-card', tab === 'card');
      body.classList.toggle('android-tab-guard', tab === 'guard');
      body.classList.toggle('android-tab-settings', tab === 'settings');
    }
    var btns = document.querySelectorAll('#androidBottomNav .android-nav-btn');
    Array.prototype.forEach.call(btns, function (b) {
      var on = b.getAttribute('data-android-tab') === tab;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-current', on ? 'page' : 'false');
    });
  }

  function closeInlineSubpages(exceptId) {
    var ids = ['settingsBackdrop', 'aboutBackdrop', 'funReportBackdrop', 'yktQBackdrop', 'yktPresBackdrop'];
    ids.forEach(function (id) {
      if (id === exceptId) { return; }
      var el = $(id);
      if (el && el.classList.contains('open')) { el.classList.remove('open'); }
    });
  }

  var cachedJwState = null;
  var cachedReport = null;

  function fetchHeroAuxData() {
    fetch('/api/jw/state', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d) {
          cachedJwState = d;
          refreshHeroCard();
        }
      })
      .catch(function () {});
    fetch('/api/autosign/report', { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d && d.ok !== false) {
          cachedReport = d;
          var sEl = $('androidKpiSigned');
          if (sEl) { sEl.textContent = String(d.totalSigned || 0); }
          var imEl = $('androidKpiIm');
          if (imEl) {
            var need = Number(imEl.getAttribute('data-need') || 0);
            imEl.textContent = String(d.imSigned || 0) + ' / ' + String(need);
          }
          refreshHeroCard();
        }
      })
      .catch(function () {});
  }

  function refreshGuardKpi() {
    fetchHeroAuxData();
  }

  function goAndroidTab(tab) {
    var sameTab = (tab === currentTab) && !document.querySelector('.backdrop.inline-subpage.open');
    if (sameTab && tab !== 'settings') {
      window.scrollTo({ top: 0, behavior: 'smooth' });
      return;
    }
    switchingTab = true;
    try {
      if (tab !== 'card' && window.HFUTCard && typeof window.HFUTCard.close === 'function'
          && body && body.classList.contains('mode-card')) {
        window.HFUTCard.close();
      }
      if (tab === 'classroom') {
        closeInlineSubpages('');
        if (window.HFUTJw && typeof window.HFUTJw.close === 'function'
            && body && body.classList.contains('mode-jw')) {
          window.HFUTJw.close();
        }
        setActiveNavVisual('classroom');
        fetchHeroAuxData();
      } else if (tab === 'jw') {
        closeInlineSubpages('');
        setActiveNavVisual('jw');
        if (window.HFUTJw && typeof window.HFUTJw.open === 'function') {
          window.HFUTJw.open('timetable');
        }
      } else if (tab === 'card') {
        closeInlineSubpages('');
        if (window.HFUTJw && typeof window.HFUTJw.close === 'function'
            && body && body.classList.contains('mode-jw')) {
          window.HFUTJw.close();
        }
        setActiveNavVisual('card');
        if (window.HFUTCard && typeof window.HFUTCard.open === 'function') {
          window.HFUTCard.open();
        }
      } else if (tab === 'guard') {
        closeInlineSubpages('');
        if (window.HFUTJw && typeof window.HFUTJw.close === 'function'
            && body && body.classList.contains('mode-jw')) {
          window.HFUTJw.close();
        }
        setActiveNavVisual('guard');
        var drawer = $('autoSignDrawer');
        if (drawer) { drawer.hidden = false; }
        if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
        refreshGuardKpi();
        if (window.HFUTMotion && window.HFUTMotion.cascade) {
          requestAnimationFrame(function () {
            window.HFUTMotion.cascade($('androidGuardKpi'), '.android-kpi-card');
            window.HFUTMotion.cascade($('autoSignEvents'), '.autosign-row, .autosign-ev');
          });
        }
      } else if (tab === 'settings') {
        if (window.HFUTJw && typeof window.HFUTJw.close === 'function'
            && body && body.classList.contains('mode-jw')) {
          window.HFUTJw.close();
        }
        closeInlineSubpages('settingsBackdrop');
        setActiveNavVisual('settings');
        if (window.HFUTLivePpt && typeof window.HFUTLivePpt.openSettings === 'function') {
          window.HFUTLivePpt.openSettings();
        } else if ($('settingsBackdrop')) {
          $('settingsBackdrop').classList.add('open');
        }
        if (typeof window.HFUTYktReloadAccounts === 'function') {
          window.HFUTYktReloadAccounts();
        }
        if (window.HFUTMotion && window.HFUTMotion.cascade) {
          requestAnimationFrame(function () {
            window.HFUTMotion.cascade($('settingsBackdrop'), '.set-group');
          });
        }
      }
      window.scrollTo({ top: 0, behavior: 'auto' });
    } finally {
      setTimeout(function () { switchingTab = false; }, 120);
    }
  }

  window.HFUTMobileTab = goAndroidTab;

  /* ---------- 同步守护摘要条与 KPI ---------- */
  window.HFUTMobileSyncGuard = function (d) {
    if (!d) { return; }
    var active = !!(d.cxAutoSign || d.cxAutoQuiz || d.yktAutoSign);
    var st = d.stats || {};
    var need = Number(st.needAction || 0);
    var lq = d.liveQr || {};
    var lqList = Array.isArray(lq.list) ? lq.list : [];
    var watching = lqList.length > 0;
    var firstWatch = watching ? (lqList[0] || {}) : null;
    var dotCls = watching ? 'is-watching' : (need > 0 ? 'is-err' : (active ? 'is-on' : ''));

    var gDot = $('androidGuardDot');
    var gTxt = $('androidGuardText');
    if (gDot) { gDot.className = 'android-guard-dot' + (dotCls ? ' ' + dotCls : ''); }
    if (gTxt) {
      gTxt.textContent = watching ? '截码中' : (d.sleeping && active ? '休眠中' : (active ? '守护中' : '待命'));
    }

    var sDot = $('androidStripDot');
    var sTitle = $('androidStripTitle');
    var sPill = $('androidStripPill');
    if (sDot) { sDot.className = 'android-guard-dot' + (dotCls ? ' ' + dotCls : ''); }
    if (sTitle) {
      if (watching) {
        var cName = firstWatch && firstWatch.course ? ('「' + firstWatch.course + '」') : 'PPT 直播';
        sTitle.textContent = '签到守护 · 正在盯' + cName;
      } else {
        var label = d.scheduleLabel ? (' · ' + d.scheduleLabel) : '';
        sTitle.textContent = active ? ('签到守护' + label) : '签到守护 · 未开启';
      }
    }
    if (sPill) {
      if (watching) {
        sPill.textContent = '已扫 ' + ((firstWatch && firstWatch.frames) || 0) + ' 帧';
        sPill.className = 'android-pill is-watch';
      } else if (need > 0) {
        sPill.textContent = need + ' 待办';
        sPill.className = 'android-pill is-err';
      } else if (active) {
        sPill.textContent = '已签 ' + (st.signed || 0);
        sPill.className = 'android-pill is-ok';
      } else {
        sPill.textContent = '未开启';
        sPill.className = 'android-pill is-idle';
      }
    }

    var navDot = $('androidNavGuardDot');
    if (navDot) { navDot.hidden = need <= 0; }

    var imEl = $('androidKpiIm');
    if (imEl) {
      imEl.setAttribute('data-need', String(need));
      var repIm = Number((cachedReport && cachedReport.imSigned) || 0);
      var curIm = Math.max(repIm, Number(st.imTriggered || 0));
      imEl.textContent = curIm + ' / ' + need;
    }
    var sEl = $('androidKpiSigned');
    if (sEl && (!sEl.textContent || sEl.textContent === '0') && st.signed) {
      sEl.textContent = String(st.signed);
    }
  };

  /* ---------- 首屏智能 Hero 优先卡（5 层递进，永远不浪费版面） ----------
     1) 学习通待处理签到（朱砂紧急态）
     2) 雨课堂未签课堂（朱砂紧急态）
     3) 今日正在上课 / 下一节课（朱砂活跃态）
     4) 今日无剩余课 → 近期考试倒计时（海蓝考前态）或 下一教学日首节课预告（松烟沉稳态）
     5) 兜底 → 今日校园黄历 + 近 30 天签到战报摘要（松烟沉稳态） */
  var heroActionMain = null;
  var heroActionSub = null;

  function parseHhmm(s) {
    var m = /^(\d{1,2}):(\d{2})$/.exec(String(s || '').trim());
    return m ? (Number(m[1]) * 60 + Number(m[2])) : -1;
  }

  function computeWeekNum(week1Monday) {
    if (!week1Monday) { return 1; }
    var p = String(week1Monday).split('-');
    if (p.length !== 3) { return 1; }
    var base = new Date(Number(p[0]), Number(p[1]) - 1, Number(p[2]));
    if (isNaN(base.getTime())) { return 1; }
    var diff = Math.floor((Date.now() - base.getTime()) / 86400000);
    return Math.max(1, Math.min(25, Math.floor(diff / 7) + 1));
  }

  function findNextScheduleSummary(data) {
    if (!data || !Array.isArray(data.courses) || !data.courses.length) { return null; }
    var now = new Date();
    var todayDow = now.getDay() === 0 ? 7 : now.getDay();
    var curMin = now.getHours() * 60 + now.getMinutes();
    var curWeek = computeWeekNum(data.week1Monday);
    var layout = Array.isArray(data.layout) ? data.layout : [];
    var dayNames = ['', '周一', '周二', '周三', '周四', '周五', '周六', '周日'];

    function mapCoursesFor(dow, week) {
      return data.courses.filter(function (c) {
        if (Number(c.weekday) !== dow) { return false; }
        if (Array.isArray(c.weeks) && c.weeks.length && c.weeks.indexOf(week) < 0) { return false; }
        return true;
      }).map(function (c) {
        var su = Number(c.startUnit) || 1;
        var eu = Number(c.endUnit) || su;
        var u1 = layout[su - 1] || {};
        var u2 = layout[eu - 1] || {};
        var st = c.startTime || u1.startTime || '';
        var et = c.endTime || u2.endTime || '';
        var sMin = parseHhmm(st);
        var eMin = parseHhmm(et);
        if (sMin >= 0 && eMin < sMin) { eMin = sMin + 50; }
        return {
          name: c.name || '课程', room: c.room || '', teachers: c.teachers || '',
          st: st, et: et, sMin: sMin, eMin: eMin
        };
      }).filter(function (c) { return c.sMin >= 0; })
        .sort(function (a, b) { return a.sMin - b.sMin; });
    }

    var todays = mapCoursesFor(todayDow, curWeek);
    for (var i = 0; i < todays.length; i++) {
      var tc = todays[i];
      if (curMin >= tc.sMin && curMin <= tc.eMin) {
        return { kind: 'ongoing', course: tc, week: curWeek, leftMin: Math.max(1, tc.eMin - curMin) };
      }
      if (tc.sMin > curMin) {
        return { kind: 'later_today', course: tc, week: curWeek, waitMin: tc.sMin - curMin };
      }
    }
    // 今天没课或今天的课已上完 → 往后找 1~7 天内最近的一节课
    for (var offset = 1; offset <= 7; offset++) {
      var nd = new Date(now.getTime() + offset * 86400000);
      var dow = nd.getDay() === 0 ? 7 : nd.getDay();
      var wOffset = Math.floor((todayDow - 1 + offset) / 7);
      var list = mapCoursesFor(dow, curWeek + wOffset);
      if (list.length) {
        var dayLabel = offset === 1 ? '明日' : (offset === 2 ? '后天' : dayNames[dow]);
        return { kind: 'future', course: list[0], week: curWeek + wOffset, dayLabel: dayLabel, total: list.length };
      }
    }
    return null;
  }

  function findNearestExam(data) {
    if (!data || !Array.isArray(data.exams)) { return null; }
    var upcoming = data.exams.filter(function (ex) {
      return ex && typeof ex.daysLeft === 'number' && ex.daysLeft >= 0;
    }).sort(function (a, b) { return a.daysLeft - b.daysLeft; });
    return upcoming.length ? upcoming[0] : null;
  }

  function refreshHeroCard() {
    var card = $('androidHeroCard');
    if (!card) { return; }
    var chip = $('androidHeroChip');
    var right = $('androidHeroRight');
    var title = $('androidHeroTitle');
    var sub = $('androidHeroSub');
    var cdBox = $('androidHeroCountdown');
    var cdNum = $('androidHeroCdNum');
    var cdUnit = $('androidHeroCdUnit');
    var mainBtn = $('androidHeroMainBtn');
    var subBtn = $('androidHeroSubBtn');

    function setCardTone(tone) {
      card.hidden = false;
      // 参考稿：hero-card 统一炭黑底，状态不再靠整卡渐变区分，
      // 而是靠 hero-chip 的颜色（urgent=橙 / calm=灰 / exam=蓝）。
      // 原来这里加 is-calm / is-exam 会让卡片变成暖棕/蓝渐变，
      // 和参考稿的纯炭黑对不上，所以去掉；倒计时逻辑仍按 tone 判断。
      card.classList.remove('is-calm', 'is-exam');
      // 保留语义色调属性供 motion.js 同步底部呼吸弥散背光，不改变炭黑卡面本身
      card.setAttribute('data-tone', tone || 'calm');
      if (chip) {
        chip.classList.toggle('muted', tone === 'calm');
        chip.classList.toggle('ok', tone === 'ok');
        chip.classList.toggle('red', tone === 'urgent');
        chip.classList.toggle('blue', tone === 'exam');
      }
      if (cdBox && tone !== 'exam') {
        cdBox.hidden = true;
        cdBox.classList.remove('is-soon', 'is-today');
      }
    }

    // 1) 优先展示学习通待处理签到
    var cxState = (window.HFUTCx && typeof window.HFUTCx.state === 'function')
      ? window.HFUTCx.state() : null;
    if (cxState && cxState.loggedIn && Array.isArray(cxState.signs)) {
      var now = Date.now();
      var pendingCx = cxState.signs.filter(function (x) {
        if (!x || x.signed || x.ended) { return false; }
        if (x.endTime && now > x.endTime) { return false; }
        return true;
      });
      if (pendingCx.length) {
        var it = pendingCx[0];
        var typeMap = {
          normal: '普通签到', qrcode: '二维码签到', pattern: '手势签到',
          code: '签到码', location: '位置签到', photo: '拍照签到'
        };
        var tName = typeMap[it.signType] || '签到';
        setCardTone('urgent');
        if (chip) { chip.textContent = it.fromChat ? '待处理 · 群聊通知发现' : '待处理 · 学习通签到'; }
        if (right) { right.textContent = pendingCx.length > 1 ? ('共 ' + pendingCx.length + ' 条') : tName; }
        if (title) { title.textContent = (it.courseName || '学习通') + ' · ' + tName; }
        if (sub) {
          sub.textContent = (it.missing && it.missing.length)
            ? ('待补充：' + it.missing.join(' / '))
            : (it.place || '一键即可完成提交');
        }
        if (mainBtn) { mainBtn.textContent = (it.missing && it.missing.length) ? '立即处理' : '立即签到'; }
        heroActionMain = function () {
          if ($('tabCx')) { $('tabCx').click(); }
          if (window.HFUTCx && window.HFUTCx.signById) {
            window.HFUTCx.signById(it.activeId, it);
          }
        };
        if (subBtn) {
          var hasLiveCap = !(body && (body.classList.contains('school-ahu') || body.classList.contains('school-none')));
          if (it.signType === 'qrcode' && hasLiveCap) {
            subBtn.hidden = false;
            subBtn.textContent = '直播截码';
            heroActionSub = function () {
              if (window.HFUTCx && window.HFUTCx.grabLiveNow) {
                window.HFUTCx.grabLiveNow();
              }
            };
          } else {
            subBtn.hidden = true;
            heroActionSub = null;
          }
        }
        return;
      }
    }

    // 2) 其次展示雨课堂待签课堂
    if (unread.ykt > 0) {
      setCardTone('urgent');
      if (chip) { chip.textContent = '待签到 · 长江雨课堂'; }
      if (right) { right.textContent = unread.ykt + ' 节未签'; }
      if (title) { title.textContent = '雨课堂有 ' + unread.ykt + ' 节进行中的课堂'; }
      if (sub) { sub.textContent = 'App 凭据免扫码，点下方即可一键完成签到'; }
      if (mainBtn) { mainBtn.textContent = '立即一键签到'; }
      heroActionMain = function () {
        if ($('tabYkt')) { $('tabYkt').click(); }
        if ($('yktCheckAll') && !$('yktCheckAll').disabled) { $('yktCheckAll').click(); }
      };
      if (subBtn) { subBtn.hidden = true; heroActionSub = null; }
      return;
    }

    // 3) 今日正在上课 / 即将上课（免教务模式跳过）
    var isSchoolNone = !!(body && body.classList.contains('school-none'));
    var sched = isSchoolNone ? null : findNextScheduleSummary(cachedJwState);
    if (sched && (sched.kind === 'ongoing' || sched.kind === 'later_today')) {
      var c0 = sched.course;
      setCardTone('urgent');
      if (chip) {
        if (sched.kind === 'ongoing') {
          chip.textContent = '正在上课 · 距下课 ' + sched.leftMin + ' 分钟';
        } else {
          chip.textContent = sched.waitMin >= 60
            ? ('今日下节 · ' + Math.floor(sched.waitMin / 60) + '小时' + (sched.waitMin % 60) + '分后')
            : ('即将上课 · 还有 ' + sched.waitMin + ' 分钟');
        }
      }
      if (right) { right.textContent = '第 ' + sched.week + ' 周'; }
      if (title) { title.textContent = c0.name; }
      if (sub) {
        sub.textContent = [c0.st + (c0.et ? ('–' + c0.et) : ''), c0.room, c0.teachers].filter(Boolean).join(' · ');
      }
      if (mainBtn) { mainBtn.textContent = '查看周课表'; }
      heroActionMain = function () { goAndroidTab('jw'); };
      if (subBtn) {
        var canLive = !(body && (body.classList.contains('school-ahu') || body.classList.contains('school-none')));
        if (canLive) {
          subBtn.hidden = false;
          subBtn.textContent = '教室直播';
          heroActionSub = function () {
            var lb = $('androidLiveBtn');
            var lc = $('androidLiveCard');
            if (lb && !LIVE.open) { lb.click(); }
            if (lc && lc.scrollIntoView) {
              setTimeout(function () {
                try { lc.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (_) {}
              }, 60);
            }
          };
        } else {
          subBtn.hidden = true;
          heroActionSub = null;
        }
      }
      return;
    }

    // 4a) 今天没课 / 今日课程已结束 → 优先展示 30 天内最近考试倒计时（免教务模式跳过）
    var nextExam = isSchoolNone ? null : findNearestExam(cachedJwState);
    if (nextExam && nextExam.daysLeft <= 30) {
      setCardTone('exam');
      if (chip) { chip.textContent = '今日无课 · 考前倒计时'; }
      if (right) {
        right.textContent = nextExam.daysLeft === 0
          ? '就在今天'
          : (nextExam.daysLeft <= 7 ? '本周开考' : '距开考还有');
      }
      if (title) { title.textContent = nextExam.name || '近期考试'; }
      if (sub) {
        sub.textContent = [nextExam.dateTime, nextExam.place].filter(Boolean).join(' · ') || '提前规划复习节奏';
      }
      if (cdBox) {
        cdBox.hidden = false;
        cdBox.classList.toggle('is-today', nextExam.daysLeft === 0);
        cdBox.classList.toggle('is-soon', nextExam.daysLeft <= 3);
      }
      if (cdNum) { cdNum.textContent = nextExam.daysLeft === 0 ? '今天' : String(nextExam.daysLeft); }
      if (cdUnit) { cdUnit.textContent = nextExam.daysLeft === 0 ? '开考' : '天'; }
      if (mainBtn) { mainBtn.textContent = '查看考试安排'; }
      heroActionMain = function () {
        goAndroidTab('jw');
        setTimeout(function () {
          var exTab = document.querySelector('#viewJw .jw-tab[data-jw-tab="exams"]');
          if (exTab) { exTab.click(); }
        }, 60);
      };
      if (subBtn) {
        subBtn.hidden = false;
        subBtn.textContent = '查看周课表';
        heroActionSub = function () { goAndroidTab('jw'); };
      }
      return;
    }

    // 4b) 今天没课且近期无考试 → 展示下一个有课日的首节课预告
    if (sched && sched.kind === 'future') {
      var fc = sched.course;
      setCardTone('calm');
      if (chip) { chip.textContent = '今日已无课 · ' + sched.dayLabel + '预告'; }
      if (right) { right.textContent = sched.dayLabel + '共 ' + sched.total + ' 节'; }
      if (title) { title.textContent = sched.dayLabel + ' ' + fc.st + ' · ' + fc.name; }
      if (sub) {
        var almHint = ($('funAlmanac') && $('funAlmanac').textContent || '').trim();
        var metaLine = [fc.room, fc.teachers].filter(Boolean).join(' · ');
        sub.textContent = metaLine ? (metaLine + (almHint ? (' · ' + almHint) : '')) : (almHint || '无课时光，安心自习');
      }
      if (mainBtn) { mainBtn.textContent = '查看完整课表'; }
      heroActionMain = function () { goAndroidTab('jw'); };
      if (subBtn) {
        subBtn.hidden = true;
        heroActionSub = null;
      }
      return;
    }

    // 5) 兜底：今日校园黄历 + 守护状态摘要（不放多余战报入口，战报统一收口在「守护」页）
    var alm = ($('funAlmanac') && $('funAlmanac').textContent || '').trim();
    var totalSigned = (cachedReport && cachedReport.totalSigned) || 0;
    var rankTitle = (cachedReport && cachedReport.title) || '静待开课';
    setCardTone('calm');
    if (chip) { chip.textContent = '今日无课 · 校园黄历'; }
    if (right) { right.textContent = rankTitle; }
    if (title) { title.textContent = alm || '今日暂无课程安排，安心自习'; }
    if (sub) {
      sub.textContent = totalSigned > 0
        ? ('近 30 天已累计签到 ' + totalSigned + ' 次 · 后台守护随时待命')
        : (isSchoolNone ? '雨课堂与学习通后台守护待命中' : '同步校内教务课表后，这里会自动预告下一节课与考试倒计时');
    }
    if (mainBtn) { mainBtn.textContent = isSchoolNone ? '查看自动签到守护' : '查看周课表'; }
    heroActionMain = function () { goAndroidTab(isSchoolNone ? 'guard' : 'jw'); };
    if (subBtn) {
      subBtn.hidden = false;
      subBtn.textContent = '换一签';
      heroActionSub = function () {
        var almEl = $('funAlmanac');
        if (almEl) { almEl.click(); }
        refreshHeroCard();
      };
    }
  }

  /* ---------- 首屏主动拉取雨课堂课程 ---------- */
  function primeYkt() {
    fetch('/api/ykt/refresh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).catch(function () {});

    setTimeout(function () {
      if (window.HFUTYkt && typeof window.HFUTYkt.refresh === 'function') {
        try { window.HFUTYkt.refresh(false); } catch (_) {}
      }
    }, 900);
  }

  /* ---------- 教室 PPT 直播折叠条（校园网门控 + 展开先确认 + 收起即停流） ---------- */
  var LIVE = { open: false, playing: false, campus: null, checking: false };

  function setLiveSub(text, dotCls) {
    var subEl = $('androidLiveSub');
    var dotEl = $('androidLiveDot');
    if (subEl && text !== undefined) { subEl.textContent = text; }
    if (dotEl && dotCls !== undefined) {
      dotEl.className = 'android-live-dot' + (dotCls ? (' ' + dotCls) : '');
    }
  }

  function renderLiveCardState() {
    var liveBody = $('androidLiveBody');
    var btn = $('androidLiveBtn');
    var chk = $('androidLiveChecking');
    var off = $('androidLiveOffCampus');
    var conf = $('androidLiveConfirmBox');

    if (body) {
      body.classList.toggle('android-live-open', LIVE.open);
      body.classList.toggle('android-live-playing', LIVE.open && LIVE.playing);
    }
    if (btn) { btn.setAttribute('aria-expanded', LIVE.open ? 'true' : 'false'); }

    if (!LIVE.open) {
      if (liveBody) { liveBody.hidden = true; }
      return;
    }
    if (LIVE.playing) {
      if (liveBody) { liveBody.hidden = true; }
      var liveMode = (window.HFUTLivePlayer && typeof window.HFUTLivePlayer.getMode === 'function')
        ? window.HFUTLivePlayer.getMode() : '';
      var liveErr = (window.HFUTLivePlayer && typeof window.HFUTLivePlayer.getLastError === 'function')
        ? window.HFUTLivePlayer.getLastError() : '';
      // 四态：精确同步 FLV / HLS / 失败报错 / 建连中，避免无课或断流时顶条仍写「播放中」。
      if (liveMode === 'flv') {
        setLiveSub('播放中 · FLV 低延迟', '');
      } else if (liveMode === 'hls') {
        setLiveSub('播放中 · HLS 兜底', '');
      } else if (liveErr) {
        setLiveSub('画面未就绪 · 点开重拉', 'is-err');
      } else {
        setLiveSub('正在连接画面…', '');
      }
      return;
    }
    if (liveBody) { liveBody.hidden = false; }
    if (chk) { chk.hidden = !LIVE.checking; }
    if (off) { off.hidden = LIVE.checking || LIVE.campus !== false; }
    if (conf) { conf.hidden = LIVE.checking || LIVE.campus !== true; }

    if (LIVE.checking) {
      setLiveSub('正在检测校园网…', 'is-idle');
    } else if (LIVE.campus === false) {
      setLiveSub('校外网络 · 不可达', 'is-err');
    } else {
      setLiveSub('待手动拉取', '');
    }
  }

  function probeCampus(force, cb) {
    LIVE.checking = true;
    renderLiveCardState();
    var path = force ? '/api/live/campus?force=1' : '/api/live/campus';
    fetch(path, { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        LIVE.checking = false;
        LIVE.campus = !!(d && d.reachable);
        renderLiveCardState();
        if (cb) { cb(LIVE.campus); }
      })
      .catch(function () {
        LIVE.checking = false;
        LIVE.campus = false;
        renderLiveCardState();
        if (cb) { cb(false); }
      });
  }

  var bgLivePauseTimer = 0;
  var liveModeSyncTimer = 0;

  function startPullingLive() {
    LIVE.open = true;
    LIVE.playing = true;
    renderLiveCardState();
    var card = $('liveCard');
    if (card && card.scrollIntoView) {
      setTimeout(function () {
        try { card.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (_) {}
      }, 90);
    }
    if (window.HFUTLivePlayer && window.HFUTLivePlayer.openMobile) {
      window.HFUTLivePlayer.openMobile();
    }
    if (liveModeSyncTimer) { clearTimeout(liveModeSyncTimer); }
    liveModeSyncTimer = setTimeout(function () {
      liveModeSyncTimer = 0;
      if (LIVE.playing) { renderLiveCardState(); }
    }, 1800);
  }

  function collapseLive(customNote) {
    var wasPlaying = LIVE.playing;
    if (liveModeSyncTimer) { clearTimeout(liveModeSyncTimer); liveModeSyncTimer = 0; }
    LIVE.open = false;
    LIVE.playing = false;
    LIVE.checking = false;
    renderLiveCardState();
    if (wasPlaying) {
      if (window.HFUTLivePlayer && window.HFUTLivePlayer.stop) {
        window.HFUTLivePlayer.stop();
      }
      setLiveSub(typeof customNote === 'string' && customNote ? customNote : '已收起 · 画面已停止', 'is-idle');
    } else {
      setLiveSub(LIVE.campus === false ? '校外网络 · 需校园网' : '已折叠 · 零流量',
                 LIVE.campus === false ? 'is-err' : 'is-idle');
    }
  }

  window.HFUTMobileLive = {
    openAndPull: function (onFail) {
      LIVE.open = true;
      probeCampus(false, function (ok) {
        if (!ok) {
          if (onFail) { onFail('校外网络：截码需要校园网或 EasyConnect VPN'); }
          return;
        }
        startPullingLive();
      });
    },
    collapse: collapseLive,
    syncMode: function () {
      if (LIVE.playing) {
        renderLiveCardState();
      }
    }
  };

  function wireAndroidLive() {
    var btn = $('androidLiveBtn');
    var pullBtn = $('androidLivePullBtn');
    var recheckBtn = $('androidLiveRecheck');
    var grabBtn = $('androidLiveGrabBtn');
    var fullBtn = $('androidLiveFullBtn');

    if (btn) {
      setLiveSub('已折叠 · 零流量', 'is-idle');
      btn.addEventListener('click', function () {
        if (LIVE.open) {
          collapseLive();
        } else {
          LIVE.open = true;
          probeCampus(false);
        }
      });
    }
    if (recheckBtn) {
      recheckBtn.addEventListener('click', function () { probeCampus(true); });
    }
    if (pullBtn) {
      pullBtn.addEventListener('click', function () { startPullingLive(); });
    }
    if (grabBtn) {
      grabBtn.addEventListener('click', function () {
        if (window.HFUTLivePlayer && typeof window.HFUTLivePlayer.grabQrNow === 'function') {
          window.HFUTLivePlayer.grabQrNow();
        } else if (window.HFUTCx && typeof window.HFUTCx.grabLiveNow === 'function') {
          window.HFUTCx.grabLiveNow();
        }
      });
    }
    if (fullBtn) {
      fullBtn.addEventListener('click', function () {
        if (window.HFUTLivePlayer && typeof window.HFUTLivePlayer.enterFullscreen === 'function') {
          window.HFUTLivePlayer.enterFullscreen();
        }
      });
    }

    // 锁屏/退后台满 8 秒时自动收起前台观赏视频流省电（后台自动截码由 Python 独立按需拉流，完全不受影响）
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) {
        if (LIVE.playing && !bgLivePauseTimer) {
          bgLivePauseTimer = setTimeout(function () {
            bgLivePauseTimer = 0;
            if (document.hidden && LIVE.playing) {
              collapseLive('已后台收起省电 · 不影响后台自动截码');
            }
          }, 8000);
        }
      } else if (bgLivePauseTimer) {
        clearTimeout(bgLivePauseTimer);
        bgLivePauseTimer = 0;
      }
    });
  }

  /* ---------- Bottom Sheet 滚锁（仅锁真弹层，不锁 inline-subpage）+ 软键盘适配 ---------- */
  function syncSheetLock() {
    if (!body) { return; }
    var anyModal = !!document.querySelector('.backdrop.open:not(.inline-subpage)');
    body.classList.toggle('sheet-locked', anyModal);
    // 同步底部导航高亮：外部代码打开/关闭教务或设置时保持一致
    if (!switchingTab) {
      if (body.classList.contains('mode-card')) {
        setActiveNavVisual('card');
      } else if (body.classList.contains('mode-jw')) {
        setActiveNavVisual('jw');
      } else if (body.classList.contains('mode-settings') || body.classList.contains('mode-about')) {
        setActiveNavVisual('settings');
      } else if (currentTab === 'jw' || currentTab === 'card' || currentTab === 'settings') {
        setActiveNavVisual('classroom');
      }
    }
  }

  function wireSheetGuards() {
    var backs = document.querySelectorAll('.backdrop');
    if (window.MutationObserver) {
      var obs = new MutationObserver(syncSheetLock);
      Array.prototype.forEach.call(backs, function (el) {
        obs.observe(el, { attributes: true, attributeFilter: ['class'] });
      });
      if (body) {
        obs.observe(body, { attributes: true, attributeFilter: ['class'] });
      }
      var homeToday = $('homeTodaySchedule');
      if (homeToday) {
        new MutationObserver(refreshHeroCard).observe(homeToday, {
          attributes: true, childList: true, subtree: true
        });
      }
    }
    if (window.visualViewport && document.documentElement) {
      var onVp = function () {
        var h = window.visualViewport.height || window.innerHeight || 0;
        if (h > 180) {
          var maxPx = Math.max(240, Math.round(h - 24));
          document.documentElement.style.setProperty('--kb-sheet-max', maxPx + 'px');
        }
      };
      window.visualViewport.addEventListener('resize', onVp);
      onVp();
    }
  }

  function triggerFullPoll() {
    var refBtn = $('androidRefreshBtn');
    if (refBtn) {
      refBtn.classList.remove('is-spinning');
      void refBtn.offsetWidth;
      refBtn.classList.add('is-spinning');
      setTimeout(function () { refBtn.classList.remove('is-spinning'); }, 650);
    }
    if (window.HFUTYkt && typeof window.HFUTYkt.refresh === 'function') {
      try { window.HFUTYkt.refresh(true); } catch (_) {}
    }
    if (window.HFUTCx && typeof window.HFUTCx.scan === 'function') {
      try { window.HFUTCx.scan(false); } catch (_) {}
    }
    fetch('/api/autosign/trigger', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).then(function () {
      if (window.refreshAutoSignState) { window.refreshAutoSignState(); }
      refreshGuardKpi();
    }).catch(function () {});
    showToast('已触发双平台与守护巡检', 'ok');
  }

  function wireNavAndActions() {
    var navBtns = document.querySelectorAll('#androidBottomNav .android-nav-btn');
    Array.prototype.forEach.call(navBtns, function (b) {
      b.addEventListener('click', function () {
        var tab = b.getAttribute('data-android-tab') || 'classroom';
        goAndroidTab(tab);
      });
    });

    var pill = $('androidGuardPill');
    if (pill) {
      pill.addEventListener('click', function () { goAndroidTab('guard'); });
    }
    var refBtn = $('androidRefreshBtn');
    if (refBtn) {
      refBtn.addEventListener('click', triggerFullPoll);
    }
    var pollBtn = $('androidManualPollBtn');
    if (pollBtn) {
      pollBtn.addEventListener('click', triggerFullPoll);
    }
    var jumpSetSign = $('androidJumpSetSignBtn');
    if (jumpSetSign) {
      jumpSetSign.addEventListener('click', function () {
        goAndroidTab('settings');
        setTimeout(function () {
          var sTab = document.querySelector('#settingsBackdrop .set-tab[data-pane="sign"]');
          if (sTab) { sTab.click(); }
        }, 60);
      });
    }
    var heroMain = $('androidHeroMainBtn');
    if (heroMain) {
      heroMain.addEventListener('click', function () {
        if (typeof heroActionMain === 'function') { heroActionMain(); }
      });
    }
    var heroSub = $('androidHeroSubBtn');
    if (heroSub) {
      heroSub.addEventListener('click', function () {
        if (typeof heroActionSub === 'function') { heroActionSub(); }
      });
    }
    var openAbout = $('androidOpenAboutBtn');
    if (openAbout) {
      openAbout.addEventListener('click', function () {
        var box = $('aboutBackdrop');
        if (box) { box.classList.add('open'); }
      });
    }
    var replayOb = $('androidReplayOnboardingBtn');
    if (replayOb && !replayOb.dataset.wired) {
      replayOb.dataset.wired = '1';
      replayOb.addEventListener('click', function () {
        closeInlineSubpages('');
        if (window.HFUTOnboarding && typeof window.HFUTOnboarding.open === 'function') {
          window.HFUTOnboarding.open(true);
        }
      });
    }
    var closeAbout = $('aboutClose');
    var boxAbout = $('aboutBackdrop');
    if (closeAbout && boxAbout) {
      closeAbout.addEventListener('click', function () { boxAbout.classList.remove('open'); });
    }
  }

  /* 供原生通知/悬浮横幅点击与守护页「手动签到」跨 Tab 直达指定页面 */
  window.HFUTMobileJump = function (tab, subTab) {
    var exec = function () {
      var scanBd = $('scanBackdrop');
      if (scanBd && scanBd.classList.contains('open')) {
        if (window.HFUTScan && typeof window.HFUTScan.stop === 'function') {
          window.HFUTScan.stop();
        } else {
          scanBd.classList.remove('open');
        }
      }
      var faceBd = $('cxFaceBackdrop');
      if (faceBd && faceBd.classList.contains('open')) {
        faceBd.click();
      }
      var yktAppBd = $('yktAppBackdrop');
      if (yktAppBd && yktAppBd.classList.contains('open') && $('yktAppCancel')) {
        $('yktAppCancel').click();
      }
      var openModals = document.querySelectorAll('.backdrop.open:not(.inline-subpage)');
      Array.prototype.forEach.call(openModals, function (m) {
        m.classList.remove('open');
      });
      var target = tab || 'classroom';
      goAndroidTab(target);
      if (target === 'classroom') {
        if (subTab === 'cx') {
          var tabCx = $('tabCx');
          if (tabCx) { tabCx.click(); }
        } else if (subTab === 'ykt') {
          var tabYkt = $('tabYkt');
          if (tabYkt) { tabYkt.click(); }
        }
        if (window.refreshAutoSignState) {
          try {
            window.refreshAutoSignState();
          } catch (err) {
            if (window.console && console.warn) {
              console.warn('[mobile] 跳转后刷新守护态失败:', err);
            }
          }
        }
      }
    };
    if (document.readyState === 'loading') {
      ready(exec);
    } else {
      exec();
    }
  };

  /* ---------- 登录/退出按钮原位替换（桌面端不受影响，安卓彻底消除底部冗余栏） ---------- */
  function wireInlineLogoutSwap() {
    var yktActs = document.querySelector('#panelYkt .ykt-actions');
    var yktAppBtn = $('yktAppBtn');
    var yktLogout = $('yktLogout');
    var yktRef = $('yktRefreshBtn');
    if (yktActs && yktLogout) {
      yktActs.insertBefore(yktLogout, yktRef || null);
      var syncYktLoginSlot = function () {
        if (yktAppBtn) { yktAppBtn.hidden = !yktLogout.hidden; }
      };
      syncYktLoginSlot();
      if (window.MutationObserver) {
        new MutationObserver(syncYktLoginSlot).observe(yktLogout, {
          attributes: true, attributeFilter: ['hidden']
        });
      }
    }

    var cxActs = document.querySelector('#panelCx .ykt-actions');
    var cxLogout = $('cxLogout');
    var cxScan = $('cxScanBtn');
    if (cxActs && cxLogout) {
      // cx.js 已自动互斥切换 cxLoginBtn.hidden = loggedIn / cxLogout.hidden = !loggedIn，
      // 把 cxLogout 移进顶部操作行即可无缝原位替换「登录」按钮！
      cxActs.insertBefore(cxLogout, cxScan || null);
    }
  }

  function ready(fn) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', fn);
    } else {
      fn();
    }
  }

  ready(function () {
    var side = $('viewYkt');
    if (side) {
      side.classList.add('is-open');
      side.setAttribute('aria-hidden', 'false');
    }
    wireInlineLogoutSwap();
    wireNavAndActions();
    wireAndroidLive();
    wireSheetGuards();
    setActiveNavVisual('classroom');

    // 接入 Android 系统返回键：先退出全屏视频，再关弹层/二级子页，再切回「课堂」Tab，最后才退后台保活
    var prevBack = window.HFUTBack;
    window.HFUTBack = function () {
      var modeBd = $('scanModeBackdrop');
      if (modeBd && modeBd.classList.contains('open')) {
        if ($('scanModeClose')) { $('scanModeClose').click(); }
        else { modeBd.classList.remove('open'); }
        return true;
      }
      var liveZoom = $('liveZoom');
      if (liveZoom && !liveZoom.hidden) {
        liveZoom.click();
        return true;
      }
      var scanBd = $('scanBackdrop');
      if (scanBd && scanBd.classList.contains('open')) {
        if (window.HFUTScan && typeof window.HFUTScan.stop === 'function') {
          window.HFUTScan.stop();
        } else {
          scanBd.classList.remove('open');
        }
        return true;
      }
      var modal = document.querySelector('.backdrop.open:not(.inline-subpage)');
      if (modal) {
        if (modal.id === 'yktAppBackdrop' && $('yktAppCancel')) {
          $('yktAppCancel').click();
        } else if (modal.id === 'cardPayBackdrop' && window.HFUTCard && typeof window.HFUTCard.closePay === 'function') {
          window.HFUTCard.closePay();
        } else {
          modal.classList.remove('open');
        }
        return true;
      }
      var about = $('aboutBackdrop');
      if (about && about.classList.contains('open')) {
        about.classList.remove('open');
        return true;
      }
      var funRep = $('funReportBackdrop');
      if (funRep && funRep.classList.contains('open')) {
        funRep.classList.remove('open');
        return true;
      }
      if (typeof prevBack === 'function' && prevBack()) {
        return true;
      }
      if (currentTab !== 'classroom') {
        goAndroidTab('classroom');
        return true;
      }
      return false;
    };

    setTimeout(primeYkt, 60);
    setTimeout(fetchHeroAuxData, 250);
    window.addEventListener('hfut:school-change', function (ev) {
      cachedJwState = null;
      refreshHeroCard();
      var sc = (ev && ev.detail && ev.detail.school) || 'hfut';
      if ((currentTab === 'card' && sc !== 'ahu') || (currentTab === 'jw' && sc === 'none')) {
        goAndroidTab('classroom');
      }
      if (sc && sc !== 'none') {
        fetchHeroAuxData();
      }
    });
    setTimeout(refreshHeroCard, 750);
    TimerHub.every('mobile.hero', 60000, refreshHeroCard, { pauseOffline: false });
  });
})();
