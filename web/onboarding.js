/* ============================================================================
   onboarding.js —— HFUTone 安卓首次启动全屏引导（1:1 还原 iOS / 澎湃OS 流体向导）
   桌面端首行判定退出（零执行、零 DOM 挂载）；老用户（hasExistingData 或 done）自动跳过。
   严格 ES5 兼容 Chromium 83 / Android WebView；全部对接真实本地后端与原生权限桥。
   ========================================================================== */
(function () {
  'use strict';

  var isAndroid = !!(window.HFUTAndroid || /Android/i.test(navigator.userAgent || ''));
  if (!isAndroid) {
    return;
  }

  var CRESTS = {
    hfut: 'crest-hfut.png',
    ahu: 'crest-ahu.png'
  };

  var CAMPUSES = {
    hfut: [
      { id: 'hfut_txl', label: '合肥工业大学屯溪路校区', shortName: '屯溪路校区', lat: 31.8442, lng: 117.2952 },
      { id: 'hfut_fch', label: '合肥工业大学翡翠湖校区', shortName: '翡翠湖校区', lat: 31.7715, lng: 117.2063 },
      { id: 'hfut_xc',  label: '合肥工业大学宣城校区',   shortName: '宣城校区',   lat: 30.9036, lng: 118.7109 }
    ],
    ahu: [
      { id: 'ahu_qy', label: '安徽大学磬苑校区', shortName: '磬苑校区', lat: 31.7689, lng: 117.1859 },
      { id: 'ahu_lh', label: '安徽大学龙河校区', shortName: '龙河校区', lat: 31.8468, lng: 117.2562 }
    ]
  };

  var SCHOOL_META = {
    hfut: {
      name: '合肥工业大学',
      title: '登录合工大教务',
      desc: '导入课表与考场，开启课前提醒。账号密码仅加密保存在本机。',
      cardTitle: '统一身份认证',
      host: 'cas.hfut.edu.cn',
      badge: '校内外自动登录',
      passPh: '统一认证密码',
      userPh: '例如 2024210001'
    },
    ahu: {
      name: '安徽大学',
      title: '登录安大教务',
      desc: '内置本地滑块识别，自动同步课表与考场信息。',
      cardTitle: '安大教务账号',
      host: 'jw.ahu.edu.cn',
      badge: '直连 · 本地滑块',
      passPh: '安大教务系统密码',
      userPh: '例如 E125304010'
    },
    none: {
      name: '免教务（通用版）'
    }
  };

  var state = {
    step: 0,
    school: 'hfut',
    jwVerified: false,
    jwCourseCount: 0,
    cardVerified: false,
    yktVerified: false,
    yktLoginMode: 'pwd',
    yktAutoSign: true,
    yktQrAutoSign: true,
    yktScanFreeFirst: false,
    cxVerified: false,
    cxAutoSign: true,
    cxAutoQuiz: false,
    cxSubj: 'skip_notify',
    campusKw: '合肥工业大学屯溪路校区',
    existingPlaces: [],
    jwRemind: true,
    aiProvider: 'deepseek',
    aiBaseUrl: '',
    aiModel: '',
    aiKey: '',
    aiTested: false,
    webhook: '',
    perms: { battery: false, autostart: false, overlay: false, notify: false },
    ahuAuthTab: 'qr',
    ahuQrMode: 'cas',
    busyNext: false,
    mounted: false,
    open: false
  };

  var toastTimer = null;
  var yktSmsTimer = null;
  var yktPollTimer = null;
  var yktCapCancelCb = null;
  var yktCapPollFn = null;
  var ahuQrTimer = null;
  var ahuQrSeq = 0;
  var ahuQrUrl = '';
  var ahuQrActive = false;
  var ahuQrPollInflight = false;
  var ahuCasCardFallback = false;
  var closeTimer = 0;

  var NAV_SVG = {
    classroom: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="3"/><polygon points="10 8 16 12 10 16 10 8"/></svg>',
    jw: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="18" rx="2"/><line x1="3" y1="10" x2="21" y2="10"/></svg>',
    card: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="14" rx="2.5"/><line x1="3" y1="10" x2="21" y2="10"/></svg>',
    guard: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>',
    settings: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.8 2.8"/></svg>'
  };

  function $(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function api(path, body) {
    var opt = { headers: { 'Accept': 'application/json' }, cache: 'no-store' };
    if (body !== undefined) {
      opt.method = 'POST';
      opt.headers['Content-Type'] = 'application/json';
      opt.body = JSON.stringify(body || {});
    }
    return fetch(path, opt).then(function (r) {
      return r.json().catch(function () { return { ok: false, error: 'HTTP ' + r.status }; });
    }).catch(function () {
      return { ok: false, error: '本地服务暂未响应' };
    });
  }

  function showToast(msg) {
    var el = $('ob_toast');
    if (!el) { return; }
    el.textContent = msg;
    el.classList.add('is-show');
    if (toastTimer) { clearTimeout(toastTimer); }
    toastTimer = setTimeout(function () { el.classList.remove('is-show'); }, 2200);
  }

  function shakeBtn(btn) {
    if (!btn) { return; }
    btn.classList.remove('is-shake');
    void btn.offsetWidth;
    btn.classList.add('is-shake');
  }

  function activeStepSequence() {
    return state.school === 'none' ? [1, 3, 4, 5] : [1, 2, 3, 4, 5];
  }

  function updateSegPill(track) {
    if (!track) { return; }
    var pill = track.querySelector('.seg-pill');
    var active = track.querySelector('.seg-btn.is-on');
    if (!pill || !active || !active.offsetWidth) { return; }
    pill.style.width = active.offsetWidth + 'px';
    pill.style.transform = 'translate3d(' + (active.offsetLeft - 3) + 'px, 0, 0)';
  }

  function syncAllSegPills() {
    var root = $('hfutOnboarding');
    if (!root) { return; }
    var tracks = root.querySelectorAll('.seg-track');
    for (var i = 0; i < tracks.length; i++) { updateSegPill(tracks[i]); }
  }

  function setSwitchUi(id, on) {
    var el = $(id);
    if (!el) { return; }
    el.classList.toggle('is-on', !!on);
    el.setAttribute('aria-pressed', on ? 'true' : 'false');
  }

  function setSegUi(trackId, val) {
    var track = $(trackId);
    if (!track) { return; }
    var btns = track.querySelectorAll('.seg-btn');
    for (var i = 0; i < btns.length; i++) {
      btns[i].classList.toggle('is-on', btns[i].getAttribute('data-val') === val);
    }
    updateSegPill(track);
  }

  function buildDom() {
    if (state.mounted && $('hfutOnboarding')) { return; }
    var root = document.createElement('div');
    root.id = 'hfutOnboarding';
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-modal', 'true');
    root.setAttribute('aria-label', 'HFUTone 首次启动引导');

    root.innerHTML =
      '<div class="alive-light" id="ob_aliveLight" aria-hidden="true"></div>' +
      '<div class="ob-toast" id="ob_toast"></div>' +

      '<div class="ob-topbar is-hidden" id="ob_topbar">' +
        '<button type="button" class="ob-back-btn" id="ob_btnPrev">' +
          '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"/></svg>' +
          '<span>返回</span>' +
        '</button>' +
        '<div class="ob-dots" id="ob_dots"></div>' +
        '<button type="button" class="ob-skip-btn" id="ob_btnSkip">跳过</button>' +
      '</div>' +

      '<div class="ob-viewport">' +

        /* Step 0 · 空间悬浮开屏 */
        '<section class="ob-pane is-active" data-step="0">' +
          '<div class="hero-wrap">' +
            '<div class="hero-stage" id="ob_heroStage">' +
              '<div class="float-card fc-sign stagger" data-i="2" data-depth="1.4">' +
                '<span class="fc-sign-dot"></span>' +
                '<span class="fc-sign-txt">雨课堂 · 已自动签到</span>' +
              '</div>' +
              '<div class="hero-squircle stagger" data-i="1" data-depth="0.55">' +
                '<img src="app-icon.png" alt="HFUTone">' +
              '</div>' +
              '<div class="float-card fc-card stagger" data-i="3" data-depth="1.2">' +
                '<div class="fc-card-top"><span>校园卡</span><span style="color:#d46b4b;">AHU</span></div>' +
                '<div class="fc-money">¥ 64.50</div>' +
              '</div>' +
              '<div class="float-card fc-class stagger" data-i="4" data-depth="1.5">' +
                '<div class="fc-k">下节课 · 14:00</div>' +
                '<div class="fc-v">离散数学（上）</div>' +
                '<div class="fc-s">博学北楼 B503</div>' +
              '</div>' +
            '</div>' +
            '<div class="hero-copy">' +
              '<h1 class="hero-title stagger" data-i="4">欢迎使用 HFUTone</h1>' +
              '<p class="hero-sub stagger" data-i="5">课表、课堂签到与校园卡，一站就绪</p>' +
            '</div>' +
          '</div>' +
        '</section>' +

        /* Step 1 · 官方校徽选校 */
        '<section class="ob-pane" data-step="1">' +
          '<h2 class="ob-title stagger" data-i="1">选择你的学校</h2>' +
          '<p class="ob-desc stagger" data-i="1">自动匹配教务链路、默认校区定位与底部导航栏。</p>' +
          '<div class="school-list" id="ob_schoolList">' +
            '<button type="button" class="school-card is-selected stagger" data-i="2" data-school="hfut">' +
              '<div class="school-hd">' +
                '<div class="school-id">' +
                  '<div class="crest-wrap"><img src="crest-hfut.png" alt="合肥工业大学校徽"></div>' +
                  '<div>' +
                    '<div class="school-name">合肥工业大学</div>' +
                    '<div class="school-sub">教务课表 · 教室直播 · 校园通知</div>' +
                  '</div>' +
                '</div>' +
                '<span class="school-check"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg></span>' +
              '</div>' +
              '<div class="school-tags">' +
                '<span class="mini-tag is-hi">完整套件</span>' +
                '<span class="mini-tag">经典 4 栏底栏</span>' +
              '</div>' +
            '</button>' +

            '<button type="button" class="school-card stagger" data-i="3" data-school="ahu">' +
              '<div class="school-hd">' +
                '<div class="school-id">' +
                  '<div class="crest-wrap"><img src="crest-ahu.png" alt="安徽大学校徽"></div>' +
                  '<div>' +
                    '<div class="school-name">安徽大学</div>' +
                    '<div class="school-sub">直连教务 · 本地滑块 · 校园卡底栏直达</div>' +
                  '</div>' +
                '</div>' +
                '<span class="school-check"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg></span>' +
              '</div>' +
              '<div class="school-tags">' +
                '<span class="mini-tag is-hi">校园卡一级直达</span>' +
                '<span class="mini-tag">5 栏底栏</span>' +
              '</div>' +
            '</button>' +

            '<button type="button" class="school-card stagger" data-i="4" data-school="none">' +
              '<div class="school-hd">' +
                '<div class="school-id">' +
                  '<div class="crest-wrap" style="color:#636368;">' +
                    '<svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><line x1="3" y1="12" x2="21" y2="12"/><path d="M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>' +
                  '</div>' +
                  '<div>' +
                    '<div class="school-name">暂不接入教务</div>' +
                    '<div class="school-sub">全国高校通用 · 仅用雨课堂与学习通</div>' +
                  '</div>' +
                '</div>' +
                '<span class="school-check"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg></span>' +
              '</div>' +
              '<div class="school-tags">' +
                '<span class="mini-tag">免教务模式</span>' +
                '<span class="mini-tag">随时可切换学校</span>' +
              '</div>' +
            '</button>' +
          '</div>' +
        '</section>' +

        /* Step 2 · iOS 分组式教务登录 */
        '<section class="ob-pane" data-step="2">' +
          '<h2 class="ob-title stagger" data-i="1" id="ob_jwTitle">登录合工大教务</h2>' +
          '<p class="ob-desc stagger" data-i="1" id="ob_jwDesc">导入课表与考场，开启课前提醒。账号密码仅加密保存在本机。</p>' +

          '<div class="ob-card is-flush stagger" data-i="2">' +
            '<div class="card-school-banner">' +
              '<div class="card-school-left">' +
                '<img id="ob_jwBannerCrest" src="crest-hfut.png" alt="">' +
                '<div>' +
                  '<b id="ob_jwCardTitle">统一身份认证</b>' +
                  '<span id="ob_jwCardHost">cas.hfut.edu.cn</span>' +
                '</div>' +
              '</div>' +
              '<span class="ob-badge" id="ob_jwModeBadge">校内外自动登录</span>' +
            '</div>' +
            '<div class="ob-ahu-auth-wrap" id="ob_ahuAuthWrap" hidden>' +
              '<div class="ob-ahu-auth-seg" id="ob_ahuAuthSeg" role="tablist">' +
                '<button type="button" class="is-on" data-ob-ahu-auth="qr" role="tab" aria-selected="true">扫码登录（推荐）</button>' +
                '<button type="button" data-ob-ahu-auth="pwd" role="tab" aria-selected="false">账号密码</button>' +
              '</div>' +
            '</div>' +
            '<div class="ob-ahu-qr-pane" id="ob_ahuQrPane" hidden>' +
              '<div class="ob-ahu-qr-modes" id="ob_ahuQrModes" role="tablist" aria-label="扫码通道">' +
                '<button type="button" class="is-on" data-ob-qr-mode="cas" role="tab" aria-selected="true">智慧安大（教务+校园卡）</button>' +
                '<button type="button" data-ob-qr-mode="wechat" role="tab" aria-selected="false">教务微信直扫</button>' +
              '</div>' +
              '<div class="ob-ahu-qr-frame" id="ob_ahuQrFrame" role="button" tabindex="0" aria-label="刷新安大教务登录二维码" title="点击刷新二维码">' +
                '<img id="ob_ahuQrImg" alt="安大教务登录二维码" hidden>' +
                '<div class="ob-ahu-qr-ph" id="ob_ahuQrPh"><span class="ob-qr-spin" aria-hidden="true"></span><span>正在获取二维码…</span></div>' +
                '<div class="ob-ahu-qr-stale" id="ob_ahuQrStale" hidden>' +
                  '<span class="ob-ahu-qr-stale-icon" aria-hidden="true">↻</span>' +
                  '<span class="ob-ahu-qr-stale-text" id="ob_ahuQrStaleText">已过期，点此刷新</span>' +
                '</div>' +
              '</div>' +
              '<p class="ob-ahu-qr-status" id="ob_ahuQrStatus" role="status" aria-live="polite">准备扫码中…</p>' +
              '<p class="ob-ahu-qr-tip" id="ob_ahuQrTip">微信或钉钉扫码免滑块，成功后自动同步教务与校园卡；单机可点下方复制链接发到微信打开。</p>' +
              '<div class="ob-ahu-qr-acts">' +
                '<button type="button" id="ob_ahuQrRefresh">刷新二维码</button>' +
                '<button type="button" class="is-primary" id="ob_ahuQrCopy" hidden>复制链接发微信</button>' +
              '</div>' +
            '</div>' +
            '<div id="ob_jwPwdFields">' +
              '<div class="ios-row">' +
                '<label class="ios-row-label" for="ob_inpJwUser">学号</label>' +
                '<input class="ios-inp" id="ob_inpJwUser" type="text" autocomplete="username" placeholder="例如 2024210001">' +
              '</div>' +
              '<div class="ios-row">' +
                '<label class="ios-row-label" for="ob_inpJwPass">密码</label>' +
                '<input class="ios-inp" id="ob_inpJwPass" type="password" autocomplete="current-password" placeholder="统一认证密码">' +
                '<button type="button" class="eye-btn" data-eye="ob_inpJwPass" aria-label="显示密码">' +
                  '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/><circle cx="12" cy="12" r="3"/></svg>' +
                '</button>' +
              '</div>' +
              '<div class="ios-row" id="ob_jwCapRow" hidden>' +
                '<label class="ios-row-label" for="ob_inpJwCap">验证码</label>' +
                '<input class="ios-inp" id="ob_inpJwCap" type="text" maxlength="6" autocomplete="off" placeholder="输入验证码">' +
                '<img class="ob-cap-img" id="ob_jwCapImg" alt="图形验证码" title="点击刷新">' +
              '</div>' +
              '<div class="verify-wrap">' +
                '<button type="button" class="verify-btn" id="ob_btnVerifyJw">' +
                  '<span>验证并同步课表</span>' +
                '</button>' +
              '</div>' +
            '</div>' +
          '</div>' +

          '<div class="fold-card stagger" data-i="3" id="ob_ahuCardFold" hidden>' +
            '<button type="button" class="fold-head" id="ob_ahuCardFoldBtn">' +
              '<div class="fold-head-left">' +
                '<span class="icon-tile is-coral">' +
                  '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="3"/><line x1="2" y1="10" x2="22" y2="10"/></svg>' +
                '</span>' +
                '<div>' +
                  '<div class="fold-head-title">顺手绑定安大校园卡（可选）</div>' +
                  '<div class="fold-head-sub">「智慧安大」密码与教务密码不是同一个</div>' +
                '</div>' +
              '</div>' +
              '<svg class="fold-arrow" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><polyline points="6 9 12 15 18 9"/></svg>' +
            '</button>' +
            '<div class="fold-body">' +
              '<input class="inp-soft ob-ahu-card-user" id="ob_inpCardUser" type="text" autocomplete="username" placeholder="安大学号（如 E12345678）" hidden>' +
              '<div class="ob-card-pass-wrap">' +
                '<input class="inp-soft" id="ob_inpCardPass" type="password" autocomplete="current-password" placeholder="智慧安大 CAS 密码（留空可稍后再登）">' +
                '<button type="button" class="eye-btn" data-eye="ob_inpCardPass" aria-label="显示密码">' +
                  '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/><circle cx="12" cy="12" r="3"/></svg>' +
                '</button>' +
              '</div>' +
              '<button type="button" class="verify-btn" id="ob_btnVerifyCard" style="margin-top:9px;">' +
                '<span>验证并绑定校园卡</span>' +
              '</button>' +
            '</div>' +
          '</div>' +
        '</section>' +

        /* Step 3 · 自动化与提醒 */
        '<section class="ob-pane" data-step="3">' +
          '<h2 class="ob-title stagger" data-i="1">自动化与提醒</h2>' +
          '<p class="ob-desc stagger" data-i="1">按需开启核心守护，进主界面后可按单门课程微调。</p>' +

          '<div class="grp-label stagger" data-i="2">' +
            '<span>雨课堂自动化</span>' +
            '<span style="color:var(--live);">推荐开启</span>' +
          '</div>' +
          '<div class="ob-card stagger" data-i="2">' +
            '<div class="cx-fold" id="ob_yktLoginFold">' +
              '<button type="button" class="cx-fold-head" id="ob_btnToggleYktLogin">' +
                '<div class="login-hint-left">' +
                  '<span class="icon-tile is-green" style="width:28px;height:28px;border-radius:9px;">' +
                    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/><polyline points="10 17 15 12 10 7"/><line x1="15" y1="12" x2="3" y2="12"/></svg>' +
                  '</span>' +
                  '<div class="login-hint-copy">' +
                    '<b>雨课堂 App 登录（选填）</b>' +
                    '<em>密码或短信登录，14 天免重登；也可进入后登录</em>' +
                  '</div>' +
                '</div>' +
                '<div style="display:flex;align-items:center;gap:6px;">' +
                  '<span class="login-pill" id="ob_yktLoginPill">稍后登录</span>' +
                  '<svg class="cx-chev" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>' +
                '</div>' +
              '</button>' +
              '<div class="cx-fold-body">' +
                '<div class="seg-track" id="ob_segYktLoginMode" data-seg="yktLoginMode" style="margin-top:0;margin-bottom:8px;background:rgba(28,28,28,0.06);">' +
                  '<div class="seg-pill"></div>' +
                  '<button type="button" class="seg-btn is-on" data-val="pwd">密码登录</button>' +
                  '<button type="button" class="seg-btn" data-val="sms">验证码登录</button>' +
                '</div>' +
                '<input class="inp-soft" id="ob_inpYktAccount" type="text" placeholder="手机号 / 邮箱" style="background:#fff;margin-bottom:8px;">' +
                '<div id="ob_yktPwdWrap" style="display:flex;align-items:center;gap:6px;background:#fff;border-radius:12px;padding-right:6px;">' +
                  '<input class="inp-soft" id="ob_inpYktPass" type="password" placeholder="雨课堂密码" style="background:transparent;">' +
                  '<button type="button" class="eye-btn" data-eye="ob_inpYktPass" aria-label="显示密码">' +
                    '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/><circle cx="12" cy="12" r="3"/></svg>' +
                  '</button>' +
                '</div>' +
                '<div id="ob_yktSmsWrap" style="display:none;align-items:center;gap:6px;">' +
                  '<input class="inp-soft" id="ob_inpYktCode" type="text" inputmode="numeric" placeholder="6 位短信验证码" style="background:#fff;flex:1;">' +
                  '<button type="button" id="ob_btnSendYktSms" style="flex-shrink:0;border:none;border-radius:11px;padding:10px 11px;background:#fff;color:var(--ink);font-size:12px;font-weight:600;cursor:pointer;font-family:inherit;white-space:nowrap;">获取验证码</button>' +
                '</div>' +
                '<button type="button" class="verify-btn" id="ob_btnVerifyYkt" style="margin-top:8px;">' +
                  '<span id="ob_btnVerifyYktText">验证并登录雨课堂</span>' +
                '</button>' +
                '<div style="font-size:11px;color:var(--muted);margin-top:7px;line-height:1.4;">也支持微信扫码快捷登录，可在进入后「课堂」页使用。</div>' +
              '</div>' +
            '</div>' +

            '<div class="row-switch">' +
              '<div class="row-main">' +
                '<span class="icon-tile is-green"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg></span>' +
                '<div class="row-copy"><b>雨课堂自动签到</b><em>按课表智能监测进班态，开课自动签</em></div>' +
              '</div>' +
              '<button type="button" class="sw is-on" id="ob_swYktSign" aria-pressed="true"></button>' +
            '</div>' +
            '<div class="row-switch" id="ob_rowPreLive">' +
              '<div class="row-main">' +
                '<span class="icon-tile is-blue"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="13" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg></span>' +
                '<div class="row-copy"><b>动态码自动截码</b><em>单连接盯 PPT 关键帧，换码即签、签完断流</em></div>' +
              '</div>' +
              '<button type="button" class="sw is-on" id="ob_swYktQr" aria-pressed="true"></button>' +
            '</div>' +
            '<div class="row-switch">' +
              '<div class="row-main">' +
                '<span class="icon-tile is-warn"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg></span>' +
                '<div class="row-copy"><b>免扫码签到 <span style="font-size:10px;font-weight:600;padding:1px 5px;border-radius:6px;background:rgba(204,120,92,0.14);color:var(--accent-deep);vertical-align:1px;">实验</span></b><em>优先尝试免扫码通道，失败自动回退</em></div>' +
              '</div>' +
              '<button type="button" class="sw" id="ob_swYktScanFree" aria-pressed="false"></button>' +
            '</div>' +
          '</div>' +

          '<div class="grp-label stagger" data-i="3">' +
            '<span>学习通自动化</span>' +
            '<span>默认安全档</span>' +
          '</div>' +
          '<div class="ob-card stagger" data-i="3">' +
            '<div class="cx-fold" id="ob_cxLoginFold">' +
              '<button type="button" class="cx-fold-head" id="ob_btnToggleCxLogin">' +
                '<div class="login-hint-left">' +
                  '<span class="icon-tile is-coral" style="width:28px;height:28px;border-radius:9px;">' +
                    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>' +
                  '</span>' +
                  '<div class="login-hint-copy">' +
                    '<b>学习通账号（选填）</b>' +
                    '<em>现在绑定，或进入后在「课堂」页登录</em>' +
                  '</div>' +
                '</div>' +
                '<div style="display:flex;align-items:center;gap:6px;">' +
                  '<span class="login-pill" id="ob_cxLoginPill">稍后登录</span>' +
                  '<svg class="cx-chev" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>' +
                '</div>' +
              '</button>' +
              '<div class="cx-fold-body">' +
                '<input class="inp-soft" id="ob_inpCxPhone" type="tel" placeholder="学习通手机号" style="background:#fff;margin-bottom:8px;">' +
                '<div style="display:flex;align-items:center;gap:6px;background:#fff;border-radius:12px;padding-right:6px;">' +
                  '<input class="inp-soft" id="ob_inpCxPass" type="password" placeholder="学习通密码" style="background:transparent;">' +
                  '<button type="button" class="eye-btn" data-eye="ob_inpCxPass" aria-label="显示密码">' +
                    '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/><circle cx="12" cy="12" r="3"/></svg>' +
                  '</button>' +
                '</div>' +
                '<button type="button" class="verify-btn" id="ob_btnVerifyCx" style="margin-top:8px;">' +
                  '<span id="ob_btnVerifyCxText">验证并绑定学习通</span>' +
                '</button>' +
              '</div>' +
            '</div>' +

            '<div class="row-switch">' +
              '<div class="row-main">' +
                '<span class="icon-tile is-coral"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg></span>' +
                '<div class="row-copy"><b>学习通自动签到</b><em>IM 秒签 + 低频兜底，人工环节提醒</em></div>' +
              '</div>' +
              '<button type="button" class="sw is-on" id="ob_swCxSign" aria-pressed="true"></button>' +
            '</div>' +
            '<div class="row-switch">' +
              '<div class="row-main">' +
                '<span class="icon-tile is-blue"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg></span>' +
                '<div class="row-copy"><b>自动交随堂练习</b><em>客观题按参考答案尾声提交，简答题按策略</em></div>' +
              '</div>' +
              '<button type="button" class="sw" id="ob_swCxQuiz" aria-pressed="false"></button>' +
            '</div>' +
            '<div id="ob_cxSubjWrap" style="display:none;padding-top:10px;">' +
              '<div style="font-size:12px;font-weight:600;color:var(--body-strong);">简答题处理策略</div>' +
              '<div class="seg-track" id="ob_segCxSubj" data-seg="cxSubj">' +
                '<div class="seg-pill"></div>' +
                '<button type="button" class="seg-btn is-on" data-val="skip_notify">跳过并提醒</button>' +
                '<button type="button" class="seg-btn" data-val="ref_direct">参考直交</button>' +
                '<button type="button" class="seg-btn" data-val="ai_answer">AI 改写</button>' +
              '</div>' +
            '</div>' +
            '<div style="padding-top:12px;">' +
              '<div style="display:flex;justify-content:space-between;align-items:center;">' +
                '<span style="font-size:12px;font-weight:600;color:var(--body-strong);">快捷设主地点（位置签到）</span>' +
                '<span style="font-size:11px;color:var(--muted);">可选</span>' +
              '</div>' +
              '<div class="campus-chips" id="ob_campusChips"></div>' +
              '<input class="inp-soft" id="ob_inpCampus" type="text" placeholder="或输入常用校区关键词（次地点进设置页补）">' +
            '</div>' +
          '</div>' +

          '<div class="ob-card stagger" data-i="4" id="ob_cardJwRemind">' +
            '<div class="row-switch">' +
              '<div class="row-main">' +
                '<span class="icon-tile is-warn"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg></span>' +
                '<div class="row-copy"><b>课前 10 分钟 &amp; 考前提醒</b><em>导入课表后本地准时提醒，未登录静默</em></div>' +
              '</div>' +
              '<button type="button" class="sw is-on" id="ob_swJwRemind" aria-pressed="true"></button>' +
            '</div>' +
          '</div>' +
        '</section>' +

        /* Step 4 · AI 与异地推送 */
        '<section class="ob-pane" data-step="4">' +
          '<h2 class="ob-title stagger" data-i="1">AI 与异地推送</h2>' +
          '<p class="ob-desc stagger" data-i="1">均为可选项，不需要直接点继续即可。</p>' +

          '<div class="grp-label stagger" data-i="2">' +
            '<span>AI 随堂题引擎</span>' +
            '<span>可选</span>' +
          '</div>' +
          '<div class="ob-card stagger" data-i="2">' +
            '<div class="seg-track" id="ob_segAiProv" data-seg="aiProvider" style="margin-top:0;margin-bottom:12px;">' +
              '<div class="seg-pill"></div>' +
              '<button type="button" class="seg-btn is-on" data-val="deepseek">DeepSeek</button>' +
              '<button type="button" class="seg-btn" data-val="openai">OpenAI 兼容</button>' +
              '<button type="button" class="seg-btn" data-val="none">暂不配置</button>' +
            '</div>' +
            '<div id="ob_aiKeyWrap">' +
              '<div class="ai-preset-bar" id="ob_aiDeepseekPreset">' +
                '<span>已预设 DeepSeek 官方接口</span>' +
                '<code>deepseek-reasoner</code>' +
              '</div>' +
              '<div class="ai-field-stack">' +
                '<div id="ob_aiCustomFields" style="display:none;flex-direction:column;gap:8px;">' +
                  '<div class="ai-field-label">API Base URL</div>' +
                  '<input class="inp-soft" id="ob_inpAiBaseUrl" type="url" placeholder="https://api.openai.com/v1">' +
                  '<div class="ai-field-label">模型名称（需支持深度思考）</div>' +
                  '<input class="inp-soft" id="ob_inpAiModel" type="text" placeholder="例如 o3 / deepseek-reasoner / gemini-2.5-pro">' +
                '</div>' +
                '<div class="ai-field-label">API Key（仅加密存本机）</div>' +
                '<div style="display:flex;align-items:center;gap:6px;background:#f3f2ee;border-radius:12px;padding-right:6px;">' +
                  '<input class="inp-soft" id="ob_inpAiKey" type="password" placeholder="输入 API Key（sk-...）" style="background:transparent;">' +
                  '<button type="button" class="eye-btn" data-eye="ob_inpAiKey" aria-label="显示密钥">' +
                    '<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7-11-7-11-7z"/><circle cx="12" cy="12" r="3"/></svg>' +
                  '</button>' +
                '</div>' +
              '</div>' +
              '<div class="ai-hint-note">仅用于随堂题审题解析，需使用支持深度思考的模型；协议细节（Anthropic / Gemini / Responses）可在设置页切换。</div>' +
              '<button type="button" class="verify-btn" id="ob_btnTestAi" style="margin-top:10px;">' +
                '<span>测试模型连通性</span>' +
              '</button>' +
            '</div>' +
            '<div class="ai-none-note" id="ob_aiNoneNote" style="display:none;">' +
              '暂不配置 AI 引擎。不影响自动签到与课表提醒，后续可随时在「设置 → AI 审题」中补配。' +
            '</div>' +
          '</div>' +

          '<div class="grp-label stagger" data-i="3">' +
            '<span>Webhook 异地推送</span>' +
            '<span>可选</span>' +
          '</div>' +
          '<div class="ob-card stagger" data-i="3">' +
            '<input class="inp-soft" id="ob_inpWebhook" type="url" placeholder="https://api.day.app/...（Bark / 飞书 / 钉钉）">' +
            '<button type="button" class="verify-btn" id="ob_btnTestWh" style="margin-top:10px;">' +
              '<span>发送一条测试推送</span>' +
            '</button>' +
          '</div>' +
        '</section>' +

        /* Step 5 · 安卓权限圆环自检 */
        '<section class="ob-pane" data-step="5">' +
          '<h2 class="ob-title stagger" data-i="1">开启后台保活</h2>' +
          '<p class="ob-desc stagger" data-i="1">常驻胶囊、悬浮窗与系统横幅三层兜底，建议下面 4 项保持绿色。</p>' +

          '<div class="perm-hero stagger" data-i="2">' +
            '<div class="perm-hero-left">' +
              '<div class="ring-wrap">' +
                '<svg width="44" height="44" viewBox="0 0 44 44">' +
                  '<circle class="ring-bg" cx="22" cy="22" r="18" fill="none" stroke-width="3.6"/>' +
                  '<circle class="ring-fg" id="ob_permRingFg" cx="22" cy="22" r="18" fill="none" stroke-width="3.6" stroke-dasharray="113.1" stroke-dashoffset="113.1"/>' +
                '</svg>' +
                '<span class="ring-num" id="ob_permRingNum">0/4</span>' +
              '</div>' +
              '<div class="perm-hero-copy">' +
                '<b id="ob_permHeroTitle">守护环境待检查</b>' +
                '<span id="ob_permHeroSub">点击下方按钮跳转系统设置开启权限</span>' +
              '</div>' +
            '</div>' +
            '<button type="button" class="perm-all-btn" id="ob_btnPermRefresh">刷新状态</button>' +
          '</div>' +

          '<div class="perm-card stagger" data-i="3" data-perm="battery">' +
            '<div class="perm-left">' +
              '<span class="icon-tile is-green"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="7" width="17" height="10" rx="2"/><line x1="22" y1="11" x2="22" y2="13"/></svg></span>' +
              '<div><b>关闭电池优化</b><em>防止锁屏后后台守护被系统清理</em></div>' +
            '</div>' +
            '<button type="button" class="perm-act" data-perm-act="battery">去开启</button>' +
          '</div>' +

          '<div class="perm-card stagger" data-i="4" data-perm="autostart">' +
            '<div class="perm-left">' +
              '<span class="icon-tile is-warn"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18.36 6.64a9 9 0 1 1-12.73 0"/><line x1="12" y1="2" x2="12" y2="12"/></svg></span>' +
              '<div><b>自启动管理</b><em>允许后台拉起守护，避免切后台被系统回收</em></div>' +
            '</div>' +
            '<button type="button" class="perm-act" data-perm-act="autostart">去开启</button>' +
          '</div>' +

          '<div class="perm-card stagger" data-i="5" data-perm="overlay">' +
            '<div class="perm-left">' +
              '<span class="icon-tile is-coral"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12" rx="2.5"/><line x1="7" y1="20" x2="17" y2="20"/></svg></span>' +
              '<div><b>悬浮窗提醒</b><em>亮屏时顶部弹出紧急横幅，一点直达</em></div>' +
            '</div>' +
            '<button type="button" class="perm-act" data-perm-act="overlay">去开启</button>' +
          '</div>' +

          '<div class="perm-card stagger" data-i="5" data-perm="notify">' +
            '<div class="perm-left">' +
              '<span class="icon-tile is-blue"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg></span>' +
              '<div><b>高优通知通道</b><em>确保锁屏状态下正常响铃与震动</em></div>' +
            '</div>' +
            '<button type="button" class="perm-act" data-perm-act="notify">去开启</button>' +
          '</div>' +
        '</section>' +

        /* Step 6 · 完成态 */
        '<section class="ob-pane" data-step="6">' +
          '<div class="done-wrap">' +
            '<div class="done-ring stagger" data-i="1">' +
              '<svg width="34" height="34" viewBox="0 0 34 34" fill="none">' +
                '<path d="M9 17.5L14.8 23.2L25.5 11.5" stroke="#34a853" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>' +
              '</svg>' +
            '</div>' +
            '<h2 class="ob-title stagger" data-i="2" style="margin-bottom:6px;">设置完成</h2>' +
            '<p class="ob-desc stagger" data-i="2" style="margin-bottom:4px;">随时可在「设置」里切换学校或重跑引导。</p>' +
            '<div class="done-summary stagger" data-i="3" id="ob_doneSummary"></div>' +
            '<div class="next-tip stagger" data-i="4" id="ob_doneNextTip">' +
              '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>' +
              '<div class="next-tip-text" id="ob_doneNextTipText"></div>' +
            '</div>' +
            '<div class="nav-preview-box stagger" data-i="4" style="margin-top:12px;">' +
              '<div class="nav-preview-label" id="ob_navPreviewLabel">安卓底部主导航（可点按预览）</div>' +
              '<div class="mock-bottom-nav" id="ob_mockBottomNav"></div>' +
            '</div>' +
          '</div>' +
        '</section>' +

      '</div>' +

      '<div class="ob-footer">' +
        '<button type="button" class="btn-primary" id="ob_btnNext">' +
          '<span id="ob_btnNextLabel">开始配置</span>' +
        '</button>' +
        '<button type="button" class="btn-sub-link" id="ob_btnSubSkip">跳过配置，直接进入</button>' +
      '</div>' +

      /* 雨课堂滑块人机验证弹层 */
      '<div class="ob-cap-sheet" id="ob_capSheet" hidden>' +
        '<div class="ob-cap-card">' +
          '<div class="ob-cap-head">' +
            '<b id="ob_capSheetTitle">雨课堂安全验证</b>' +
            '<button type="button" class="ob-cap-close" id="ob_capSheetClose">关闭</button>' +
          '</div>' +
          '<iframe class="ob-cap-frame" id="ob_capFrame" src="about:blank"></iframe>' +
        '</div>' +
      '</div>';

    document.body.appendChild(root);
    state.mounted = true;
    wireEvents();
  }

  function renderCampusChips(skipInput) {
    var wrap = $('ob_campusChips');
    var inp = $('ob_inpCampus');
    if (!wrap || !inp) { return; }
    var list = CAMPUSES[state.school] || [];
    wrap.innerHTML = '';
    if (!list.length) {
      wrap.hidden = true;
      inp.placeholder = '例如 某某大学主校区';
      if (!skipInput) { inp.value = state.campusKw; }
      return;
    }
    wrap.hidden = false;
    inp.placeholder = '例如 ' + list[0].label;
    for (var i = 0; i < list.length; i++) {
      (function (item) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'campus-chip' + (state.campusKw === item.label ? ' is-on' : '');
        btn.textContent = item.shortName;
        btn.addEventListener('click', function () {
          state.campusKw = item.label;
          inp.value = item.label;
          renderCampusChips(true);
        });
        wrap.appendChild(btn);
      })(list[i]);
    }
    if (!skipInput) { inp.value = state.campusKw; }
  }

  function syncSchoolContext(resetCampus) {
    var m = SCHOOL_META[state.school] || SCHOOL_META.hfut;
    var root = $('hfutOnboarding');
    if (root) {
      var cards = root.querySelectorAll('#ob_schoolList .school-card');
      for (var i = 0; i < cards.length; i++) {
        cards[i].classList.toggle('is-selected', cards[i].getAttribute('data-school') === state.school);
      }
    }
    if (state.school !== 'none') {
      if ($('ob_jwTitle')) { $('ob_jwTitle').textContent = m.title; }
      if ($('ob_jwDesc')) { $('ob_jwDesc').textContent = m.desc; }
      if ($('ob_jwCardTitle')) { $('ob_jwCardTitle').textContent = m.cardTitle; }
      if ($('ob_jwCardHost')) { $('ob_jwCardHost').textContent = m.host; }
      if ($('ob_jwModeBadge')) { $('ob_jwModeBadge').textContent = m.badge; }
      if ($('ob_inpJwUser')) { $('ob_inpJwUser').placeholder = m.userPh; }
      if ($('ob_inpJwPass')) { $('ob_inpJwPass').placeholder = m.passPh; }
      if ($('ob_jwBannerCrest')) { $('ob_jwBannerCrest').src = CRESTS[state.school] || CRESTS.hfut; }
    }
    if ($('ob_ahuCardFold')) { $('ob_ahuCardFold').hidden = (state.school !== 'ahu'); }
    syncObAhuAuthUi();
    if ($('ob_rowPreLive')) { $('ob_rowPreLive').style.display = (state.school === 'hfut') ? 'flex' : 'none'; }
    if ($('ob_cardJwRemind')) { $('ob_cardJwRemind').style.display = (state.school === 'none') ? 'none' : 'block'; }

    var list = CAMPUSES[state.school] || [];
    if (list.length) {
      var matched = false;
      for (var j = 0; j < list.length; j++) {
        if (list[j].label === state.campusKw) { matched = true; break; }
      }
      if (!matched && (resetCampus || !state.campusKw)) { state.campusKw = list[0].label; }
    } else if (resetCampus
        || state.campusKw.indexOf('合肥工业大学') === 0
        || state.campusKw.indexOf('安徽大学') === 0) {
      state.campusKw = '';
    }
    renderCampusChips();
  }

  function renderProgress() {
    var topbar = $('ob_topbar');
    if (!topbar) { return; }
    var seq = activeStepSequence();
    var idx = seq.indexOf(state.step);
    if (state.step === 0 || state.step === 6) {
      topbar.classList.add('is-hidden');
      return;
    }
    topbar.classList.remove('is-hidden');
    var dots = $('ob_dots');
    if (!dots) { return; }
    dots.innerHTML = '';
    for (var i = 0; i < seq.length; i++) {
      var d = document.createElement('span');
      d.className = 'ob-dot' + (i === idx ? ' is-active' : (i < idx ? ' is-done' : ''));
      dots.appendChild(d);
    }
  }

  function renderPerms() {
    if (window.HFUTAndroid && typeof window.HFUTAndroid.getPermissionState === 'function') {
      try {
        var raw = window.HFUTAndroid.getPermissionState();
        var ps = (typeof raw === 'string') ? JSON.parse(raw) : (raw || {});
        if (typeof ps.batteryIgnored === 'boolean') { state.perms.battery = ps.batteryIgnored; }
        else if (typeof ps.battery === 'boolean') { state.perms.battery = ps.battery; }
        if (typeof ps.overlayGranted === 'boolean') { state.perms.overlay = ps.overlayGranted; }
        else if (typeof ps.overlay === 'boolean') { state.perms.overlay = ps.overlay; }
        if (typeof ps.notificationsEnabled === 'boolean') {
          state.perms.notify = ps.notificationsEnabled && ps.postNotificationsGranted !== false && ps.eventChannelHigh !== false;
        } else if (typeof ps.notify === 'boolean') {
          state.perms.notify = ps.notify;
        }
        if (typeof ps.autostart === 'boolean') { state.perms.autostart = ps.autostart; }
      } catch (_) {}
    }
    var root = $('hfutOnboarding');
    if (!root) { return; }
    var cnt = 0;
    var cards = root.querySelectorAll('.perm-card');
    for (var i = 0; i < cards.length; i++) {
      var k = cards[i].getAttribute('data-perm');
      var ok = !!state.perms[k];
      if (ok) { cnt++; }
      cards[i].classList.toggle('is-ok', ok);
      var btn = cards[i].querySelector('.perm-act');
      if (btn) { btn.textContent = ok ? '✓ 已就绪' : '去开启'; }
    }
    var circ = 113.1;
    var fg = $('ob_permRingFg');
    if (fg) {
      fg.style.strokeDashoffset = String((circ * (1 - cnt / 4)).toFixed(1));
      fg.classList.toggle('is-full', cnt === 4);
    }
    if ($('ob_permRingNum')) { $('ob_permRingNum').textContent = cnt + '/4'; }
    if ($('ob_permHeroTitle')) {
      $('ob_permHeroTitle').textContent = (cnt === 4) ? '守护环境已全部就绪' : '守护环境待检查';
    }
    if ($('ob_permHeroSub')) {
      $('ob_permHeroSub').textContent = (cnt === 4)
        ? '电池、自启动、悬浮窗与通知均正常'
        : ('还有 ' + (4 - cnt) + ' 项建议权限待开启');
    }
  }

  function renderDoneView() {
    var sum = $('ob_doneSummary');
    if (!sum) { return; }
    var schoolName = (SCHOOL_META[state.school] || SCHOOL_META.hfut).name;
    var crestHtml = CRESTS[state.school] ? ('<img src="' + CRESTS[state.school] + '" alt="">') : '';
    var jwTxt;
    if (state.school === 'none') {
      jwTxt = '免教务模式';
    } else if (state.jwVerified && state.jwCourseCount > 0) {
      jwTxt = '已同步 ' + state.jwCourseCount + ' 门课程';
    } else if (state.jwVerified) {
      jwTxt = '已同步课表';
    } else {
      jwTxt = '稍后登录';
    }
    var okPerms = (state.perms.battery ? 1 : 0) + (state.perms.autostart ? 1 : 0) + (state.perms.overlay ? 1 : 0) + (state.perms.notify ? 1 : 0);
    var autoParts = [];
    if (state.yktAutoSign) { autoParts.push('雨课堂自动签'); }
    if (state.cxAutoSign) { autoParts.push('学习通自动签'); }
    var autoTxt = autoParts.length ? autoParts.join(' · ') : '手动签到';

    var classTxt = (state.yktVerified && state.cxVerified)
      ? '雨课堂 · 学习通均已登录'
      : (state.yktVerified
          ? '雨课堂已登录 · 学习通待登录'
          : (state.cxVerified ? '学习通已绑 · 雨课堂待登录' : '进入后在「课堂」页登录'));

    sum.innerHTML =
      '<div class="done-row"><span>所属学校</span><strong>' + crestHtml + esc(schoolName) + '</strong></div>' +
      '<div class="done-row"><span>教务状态</span><strong>' + esc(jwTxt) + '</strong></div>' +
      '<div class="done-row"><span>课堂账号</span><strong>' + esc(classTxt) + '</strong></div>' +
      '<div class="done-row"><span>自动化守护</span><strong>' + esc(autoTxt) + '</strong></div>' +
      '<div class="done-row"><span>后台权限</span><strong>已就绪 ' + okPerms + ' / 4 项</strong></div>';

    var tipEl = $('ob_doneNextTipText');
    if (tipEl) {
      if (state.yktVerified && state.cxVerified) {
        tipEl.innerHTML = '<b>已全部就绪：</b>雨课堂与学习通账号均已绑定，进入主界面即可开始自动签到守护。';
      } else if (state.yktVerified) {
        tipEl.innerHTML = '<b>进入后第一步：</b>雨课堂已就绪；如需使用学习通签到，可在底部<b>「课堂」</b>页补充登录。';
      } else if (state.cxVerified) {
        tipEl.innerHTML = '<b>进入后第一步：</b>学习通已就绪；请前往底部<b>「课堂」</b>页用 App 登录（密码/验证码）或微信扫码登录雨课堂。';
      } else {
        tipEl.innerHTML = '<b>进入后第一步：</b>前往底部<b>「课堂」</b>页登录雨课堂（密码 / 验证码 / 微信扫码）和学习通，自动签到守护才会生效。';
      }
    }

    var isAhu = (state.school === 'ahu');
    var isNone = (state.school === 'none');
    if ($('ob_navPreviewLabel')) {
      $('ob_navPreviewLabel').textContent = isAhu
        ? '安卓底部主导航 · 安大 5 栏（可点按预览）'
        : (isNone ? '安卓底部主导航 · 精简 3 栏（可点按预览）' : '安卓底部主导航 · 经典 4 栏（可点按预览）');
    }

    var items;
    if (isAhu) {
      items = [
        { key: 'classroom', label: '课堂', hi: false },
        { key: 'jw', label: '教务', hi: false },
        { key: 'card', label: '校园卡', hi: true },
        { key: 'guard', label: '守护', hi: false },
        { key: 'settings', label: '设置', hi: false }
      ];
    } else if (isNone) {
      items = [
        { key: 'classroom', label: '课堂', hi: true },
        { key: 'guard', label: '守护', hi: false },
        { key: 'settings', label: '设置', hi: false }
      ];
    } else {
      items = [
        { key: 'classroom', label: '课堂', hi: true },
        { key: 'jw', label: '教务', hi: false },
        { key: 'guard', label: '守护', hi: false },
        { key: 'settings', label: '设置', hi: false }
      ];
    }

    var nav = $('ob_mockBottomNav');
    if (!nav) { return; }
    nav.innerHTML = '';
    for (var i = 0; i < items.length; i++) {
      (function (it) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'mock-nav-item' + (it.hi ? ' is-hi' : '');
        var svgHtml = NAV_SVG[it.key] || '';
        b.innerHTML = '<span class="mock-nav-pill">' + svgHtml + '</span><span>' + esc(it.label) + '</span>';
        b.addEventListener('click', function () {
          var all = nav.querySelectorAll('.mock-nav-item');
          for (var j = 0; j < all.length; j++) { all[j].classList.remove('is-hi'); }
          b.classList.add('is-hi');
        });
        nav.appendChild(b);
      })(items[i]);
    }
  }

  function renderFooter() {
    var next = $('ob_btnNext');
    var lbl = $('ob_btnNextLabel');
    var sub = $('ob_btnSubSkip');
    if (!next || !lbl || !sub) { return; }
    next.classList.remove('is-accent');
    sub.hidden = (state.step !== 0);

    if (state.step === 0) {
      lbl.textContent = '开始配置';
    } else if (state.step === 5) {
      lbl.textContent = '完成并查看摘要';
      next.classList.add('is-accent');
    } else if (state.step === 6) {
      lbl.textContent = '进入 HFUTone';
      next.classList.add('is-accent');
    } else if (state.step === 2 && !state.jwVerified) {
      lbl.textContent = '暂不登录，继续';
    } else {
      lbl.textContent = '继续';
    }
  }

  function goToStep(target) {
    if (target === 2 && state.school === 'none') {
      target = (state.step < 2) ? 3 : 1;
    }
    var root = $('hfutOnboarding');
    if (!root) { return; }
    var panes = root.querySelectorAll('.ob-pane');
    for (var i = 0; i < panes.length; i++) {
      var p = panes[i];
      var s = Number(p.getAttribute('data-step'));
      p.classList.remove('is-active', 'is-prev');
      if (s === target) {
        p.classList.add('is-active');
        p.scrollTop = 0;
      } else if (s < target) {
        p.classList.add('is-prev');
      }
    }
    state.step = target;
    if (target === 2 && state.school === 'ahu' && state.ahuAuthTab === 'qr' && !state.jwVerified) {
      startObAhuQr(state.ahuQrMode);
    } else if (target !== 2) {
      stopObAhuQr(true);
    }

    var light = $('ob_aliveLight');
    if (light) {
      light.style.transform = 'translate3d(' + (-target * 16) + 'px, ' + (target === 0 ? 0 : -24) + 'px, 0)';
      light.style.opacity = (target === 0 || target === 6) ? '1' : '0.72';
    }

    if (target === 5) { renderPerms(); }
    if (target === 6) { renderDoneView(); }
    renderProgress();
    renderFooter();
    setTimeout(syncAllSegPills, 70);
  }

  function resetAiTestBtn() {
    state.aiTested = false;
    var b = $('ob_btnTestAi');
    if (b) {
      b.classList.remove('is-ok');
      b.innerHTML = '<span>测试模型连通性</span>';
    }
  }

  function getDeepSeekDefaultUrl() {
    var el = $('setAiBaseUrl');
    return (el && el.getAttribute('placeholder')) || 'https://api.deepseek.com/v1';
  }

  function saveStep3Settings() {
    var yktPatch = {
      autoSign: !!state.yktAutoSign,
      scanFreeFirst: !!state.yktScanFreeFirst
    };
    if (state.school === 'hfut') {
      yktPatch.qrAutoSign = !!state.yktQrAutoSign;
    }
    var patch = {
      ykt: yktPatch,
      cx: {
        autoSign: !!state.cxAutoSign,
        autoQuiz: !!state.cxAutoQuiz,
        autoQuizSubjective: state.cxSubj || 'skip_notify'
      }
    };
    if (state.school !== 'none') {
      patch.autoSign = {
        classRemind: !!state.jwRemind,
        examRemind: !!state.jwRemind
      };
    }
    var kw = (state.campusKw || '').trim();
    if (kw) {
      var list = CAMPUSES[state.school] || [];
      var matched = null;
      for (var i = 0; i < list.length; i++) {
        if (list[i].label === kw || list[i].shortName === kw) {
          matched = list[i];
          break;
        }
      }
      if (matched) {
        var merged = [];
        var found = false;
        for (var j = 0; j < state.existingPlaces.length; j++) {
          var ep = state.existingPlaces[j];
          if (!ep || !ep.id) { continue; }
          if (ep.id === matched.id) {
            merged.push({ id: matched.id, name: matched.label, address: matched.label, lat: matched.lat, lng: matched.lng });
            found = true;
          } else {
            merged.push(ep);
          }
        }
        if (!found) {
          merged.unshift({ id: matched.id, name: matched.label, address: matched.label, lat: matched.lat, lng: matched.lng });
        }
        state.existingPlaces = merged;
        patch.cx.locations = merged;
        patch.cx.locationId = matched.id;
        patch.cx.primaryId = matched.id;
      } else {
        for (var eIdx = 0; eIdx < (state.existingPlaces || []).length; eIdx++) {
          var ep = state.existingPlaces[eIdx];
          if (!ep || !ep.id) { continue; }
          if (String(ep.address || '').trim() === kw || String(ep.name || '').trim() === kw) {
            patch.cx.locationId = ep.id;
            patch.cx.primaryId = ep.id;
            break;
          }
        }
      }
    }
    return api('/api/settings', patch);
  }

  function saveStep4Settings() {
    var patch = {};
    var key = (state.aiKey || '').trim();
    if (state.aiProvider !== 'none' && key) {
      if (state.aiProvider === 'deepseek') {
        patch.ai = {
          provider: 'deepseek',
          protocol: 'openai',
          baseUrl: getDeepSeekDefaultUrl(),
          model: 'deepseek-reasoner',
          apiKey: key,
          reasoningEffort: 'high'
        };
      } else {
        var bu = (state.aiBaseUrl || '').trim();
        var md = (state.aiModel || '').trim();
        if (bu && md) {
          patch.ai = {
            provider: 'custom',
            protocol: 'openai',
            baseUrl: bu,
            model: md,
            apiKey: key,
            reasoningEffort: 'high'
          };
        }
      }
    }
    var wh = (state.webhook || '').trim();
    if (wh) {
      patch.autoSign = { webhookUrl: wh };
    }
    if (!patch.ai && !patch.autoSign) { return Promise.resolve({ ok: true }); }
    return api('/api/settings', patch);
  }

  function closeCapSheet(isCancel) {
    if (yktPollTimer) { clearInterval(yktPollTimer); yktPollTimer = null; }
    yktCapPollFn = null;
    var cancelCb = yktCapCancelCb;
    yktCapCancelCb = null;
    var sheet = $('ob_capSheet');
    var wasOpen = !!(sheet && !sheet.hidden);
    var frame = $('ob_capFrame');
    if (frame) { frame.src = 'about:blank'; }
    if (sheet) { sheet.hidden = true; }
    if (isCancel && wasOpen) {
      api('/api/ykt/applogin/cancel', {}).catch(function () {});
      if (typeof cancelCb === 'function') { cancelCb(); }
    }
  }

  function openYktCapSheet(title, pageUrl, onDone, onCancel) {
    var sheet = $('ob_capSheet');
    var frame = $('ob_capFrame');
    var ttl = $('ob_capSheetTitle');
    if (!sheet || !frame) {
      if (typeof onCancel === 'function') { onCancel(); }
      return;
    }
    closeCapSheet(false);
    yktCapCancelCb = (typeof onCancel === 'function') ? onCancel : null;
    if (ttl) { ttl.textContent = title || '雨课堂安全验证'; }
    frame.src = pageUrl + (pageUrl.indexOf('?') === -1 ? '?t=' : '&t=') + Date.now();
    sheet.hidden = false;
    var doneCalled = false;
    function pollOnce() {
      if (doneCalled) { return; }
      api('/api/ykt/applogin/state').then(function (d) {
        if (doneCalled || !d) { return; }
        if (d.state === 'sent' || d.state === 'ok' || d.state === 'fail') {
          doneCalled = true;
          closeCapSheet(false);
          if (typeof onDone === 'function') { onDone(d); }
        }
      });
    }
    yktCapPollFn = pollOnce;
    yktPollTimer = setInterval(pollOnce, 900);
  }

  function refreshYktStatus() {
    return api('/api/ykt/state').then(function (d) {
      var ok = !!(d && (d.loggedIn || (d.user && (d.user.name || d.user.userId || d.user.id))));
      if (ok) {
        state.yktVerified = true;
        var pill = $('ob_yktLoginPill');
        if (pill) {
          pill.textContent = '已登录';
          pill.classList.add('is-ok');
        }
      }
    }).catch(function () {});
  }

  function stopObAhuQr(cancelServer) {
    ahuQrSeq++;
    ahuQrPollInflight = false;
    if (ahuQrTimer) { clearInterval(ahuQrTimer); ahuQrTimer = null; }
    if (cancelServer && ahuQrActive) {
      ahuQrActive = false;
      api('/api/jw/ahu_qr/cancel', {}).catch(function () {});
    } else if (cancelServer) {
      ahuQrActive = false;
    }
  }

  function setObAhuQrStale(on, label) {
    var frame = $('ob_ahuQrFrame');
    var stale = $('ob_ahuQrStale');
    var txt = $('ob_ahuQrStaleText');
    if (frame) { frame.classList.toggle('is-stale', !!on); }
    if (stale) { stale.hidden = !on; }
    if (txt && label) { txt.textContent = label; }
  }

  function setObAhuQrLoading(on, label) {
    var ph = $('ob_ahuQrPh');
    if (!ph) { return; }
    ph.hidden = !on;
    if (on) {
      ph.innerHTML = '<span class="ob-qr-spin" aria-hidden="true"></span><span>' + (label || '正在获取二维码…') + '</span>';
    }
  }

  function setObAhuQrStatus(txt, tone) {
    var el = $('ob_ahuQrStatus');
    if (!el) { return; }
    el.textContent = txt || '';
    el.classList.toggle('is-ok', tone === 'ok');
    el.classList.toggle('is-warn', tone === 'warn');
  }

  function copyText(txt, onOk, onErr) {
    if (!txt) { return; }
    function fallback() {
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
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(onOk, fallback);
    } else {
      fallback();
    }
  }

  function getObCardUsername() {
    var cu = $('ob_inpCardUser');
    var ju = $('ob_inpJwUser');
    if (cu && !cu.hidden && (cu.value || '').trim()) {
      return cu.value.trim();
    }
    if (ju && (ju.value || '').trim()) {
      return ju.value.trim();
    }
    return (cu && cu.value || '').trim();
  }

  function syncObAhuAuthUi() {
    var isAhu = (state.school === 'ahu');
    var showQr = isAhu && state.ahuAuthTab === 'qr';
    if ($('ob_ahuAuthWrap')) { $('ob_ahuAuthWrap').hidden = !isAhu; }
    if ($('ob_ahuQrPane')) { $('ob_ahuQrPane').hidden = !showQr; }
    if ($('ob_jwPwdFields')) { $('ob_jwPwdFields').hidden = showQr; }
    if ($('ob_inpCardUser')) {
      $('ob_inpCardUser').hidden = !showQr;
      if (showQr && !$('ob_inpCardUser').value && $('ob_inpJwUser') && $('ob_inpJwUser').value) {
        $('ob_inpCardUser').value = $('ob_inpJwUser').value.trim();
      }
    }
    var seg = $('ob_ahuAuthSeg');
    if (seg) {
      var btns = seg.querySelectorAll('[data-ob-ahu-auth]');
      for (var i = 0; i < btns.length; i++) {
        var on = btns[i].getAttribute('data-ob-ahu-auth') === state.ahuAuthTab;
        btns[i].classList.toggle('is-on', on);
        btns[i].setAttribute('aria-selected', on ? 'true' : 'false');
      }
    }
    var modes = $('ob_ahuQrModes');
    if (modes) {
      var mb = modes.querySelectorAll('[data-ob-qr-mode]');
      for (var j = 0; j < mb.length; j++) {
        var mon = mb[j].getAttribute('data-ob-qr-mode') === state.ahuQrMode;
        mb[j].classList.toggle('is-on', mon);
        mb[j].setAttribute('aria-selected', mon ? 'true' : 'false');
      }
    }
    // 默认「智慧安大（教务+校园卡）」扫码已自动绑定校园卡，隐藏下方手动密码绑定避免误解；
    // 切到微信直扫、账号密码、或 CAS 扫码未同步到校园卡时再显示手动绑定入口
    if ($('ob_ahuCardFold')) {
      var hideForCasDual = showQr && state.ahuQrMode === 'cas' && !ahuCasCardFallback;
      $('ob_ahuCardFold').hidden = (!isAhu) || hideForCasDual;
    }
    var tip = $('ob_ahuQrTip');
    if (tip) {
      tip.textContent = state.ahuQrMode === 'wechat'
        ? '使用已绑定安大教务的微信扫一扫（仅登录教务，校园卡可在下方选填）。'
        : '微信或钉钉扫码免滑块，成功后自动同步教务与校园卡；单机可点「复制链接发微信」在微信内直接打开确认。';
    }
  }

  function pollObAhuQrOnce(mySeq) {
    if (mySeq !== ahuQrSeq || ahuQrPollInflight) { return; }
    ahuQrPollInflight = true;
    api('/api/jw/ahu_qr/poll').then(function (p) {
      ahuQrPollInflight = false;
      if (mySeq !== ahuQrSeq || !p) { return; }
      var st = p.status || 'idle';
      if (st === 'scanned') {
        setObAhuQrStatus(p.message || '已扫码，请在微信点确认', 'ok');
      } else if (st === 'confirming') {
        setObAhuQrStatus(p.message || '已确认，正在进入安大教务…', 'ok');
      } else if (st === 'ok') {
        ahuQrActive = false;
        stopObAhuQr(false);
        setObAhuQrStale(false);
        state.jwVerified = true;
        if (p.username) {
          if ($('ob_inpJwUser') && !$('ob_inpJwUser').value) { $('ob_inpJwUser').value = p.username; }
          if ($('ob_inpCardUser') && !$('ob_inpCardUser').value) { $('ob_inpCardUser').value = p.username; }
        }
        if (p.cardSynced) {
          state.cardVerified = true;
          ahuCasCardFallback = false;
          if ($('ob_ahuCardFold')) { $('ob_ahuCardFold').classList.remove('is-open'); }
          var sub = document.querySelector('#ob_ahuCardFold .fold-head-sub');
          if (sub) { sub.textContent = '✓ 已随智慧安大扫码自动绑定'; }
        } else if (state.ahuQrMode === 'cas') {
          ahuCasCardFallback = true;
        }
        syncObAhuAuthUi();
        setObAhuQrStatus('扫码成功，正在同步本学期课表…', 'ok');
        api('/api/jw/timetable', { force: true }).then(function (tt) {
          var cnt = (tt && tt.ok && Array.isArray(tt.courses)) ? tt.courses.length : 0;
          state.jwCourseCount = cnt;
          var msg = '✓ ' + (cnt > 0 ? ('已同步 ' + cnt + ' 门课') : '教务已登录') + (p.cardSynced ? ' · 校园卡已同步' : '');
          setObAhuQrStatus(msg, 'ok');
          renderFooter();
          showToast(p.cardSynced ? '教务与校园卡已同步就绪' : '安大教务课表同步成功');
        }).catch(function () {
          setObAhuQrStatus('✓ 教务已登录' + (p.cardSynced ? ' · 校园卡已同步' : ''), 'ok');
          renderFooter();
          showToast('安大教务登录成功');
        });
      } else if (st === 'idle' || st === 'expired' || st === 'cancelled' || st === 'error') {
        ahuQrActive = false;
        stopObAhuQr(false);
        var staleLabel = st === 'expired' ? '已过期，点此刷新' : (st === 'cancelled' ? '已取消，点此刷新' : '已失效，点此刷新');
        setObAhuQrStale(true, staleLabel);
        setObAhuQrStatus(
          st === 'idle' ? '二维码会话已失效，请点击刷新' : (p.message || '扫码未完成，点击刷新重试'),
          'warn'
        );
      }
    }).catch(function () {
      ahuQrPollInflight = false;
    });
  }

  function startObAhuQr(mode) {
    if (state.school !== 'ahu') { return; }
    if (mode) { state.ahuQrMode = mode; }
    stopObAhuQr(false);
    syncObAhuAuthUi();
    var mySeq = ++ahuQrSeq;
    ahuQrUrl = '';
    var img = $('ob_ahuQrImg');
    var copyBtn = $('ob_ahuQrCopy');
    if (img) { img.hidden = true; img.removeAttribute('src'); }
    setObAhuQrStale(false);
    setObAhuQrLoading(true, '正在获取二维码…');
    if (copyBtn) { copyBtn.hidden = true; }
    setObAhuQrStatus('正在连接安大认证服务…', '');
    ahuQrActive = true;

    api('/api/jw/ahu_qr/start', { mode: state.ahuQrMode }).then(function (d) {
      if (mySeq !== ahuQrSeq) { return; }
      if (!d || !d.ok || !d.qrImage) {
        ahuQrActive = false;
        setObAhuQrLoading(false);
        setObAhuQrStale(true, '获取失败，点此重试');
        setObAhuQrStatus((d && d.error) || '获取二维码失败', 'warn');
        return;
      }
      if (img) { img.src = d.qrImage; img.hidden = false; }
      setObAhuQrLoading(false);
      setObAhuQrStale(false);
      ahuQrUrl = d.qrUrl || '';
      if (copyBtn) { copyBtn.hidden = !ahuQrUrl; }
      setObAhuQrStatus(d.message || '请扫码确认登录', '');

      ahuQrTimer = setInterval(function () {
        if (mySeq !== ahuQrSeq) { stopObAhuQr(false); return; }
        pollObAhuQrOnce(mySeq);
      }, 1500);
    });
  }

  function finishOnboarding(skipped) {
    stopObAhuQr(true);
    closeCapSheet(true);
    api('/api/settings', {
      onboarding: { done: true, skipped: !!skipped, version: 1 }
    }).catch(function () {});
    var root = $('hfutOnboarding');
    if (closeTimer) { clearTimeout(closeTimer); closeTimer = 0; }
    if (root) {
      root.classList.add('is-closing');
      closeTimer = setTimeout(function () {
        closeTimer = 0;
        root.classList.remove('is-visible', 'is-closing');
        root.hidden = true;
        document.body.classList.remove('onboarding-open');
        state.open = false;
      }, 280);
    } else {
      document.body.classList.remove('onboarding-open');
      state.open = false;
    }
    if (window.refreshAutoSignState) {
      try { window.refreshAutoSignState(); } catch (_) {}
    }
    try {
      window.dispatchEvent(new CustomEvent('hfut:school-change', { detail: { school: state.school } }));
    } catch (_) {}
  }

  function wireEvents() {
    var root = $('hfutOnboarding');
    if (!root) { return; }

    /* Step 0 空间浮卡视差 */
    var stage = $('ob_heroStage');
    if (stage) {
      var layers = stage.querySelectorAll('[data-depth]');
      function applyTilt(nx, ny) {
        for (var i = 0; i < layers.length; i++) {
          var d = Number(layers[i].getAttribute('data-depth') || 1);
          layers[i].style.transform = 'translate3d(' + (nx * 10 * d).toFixed(1) + 'px,' + (ny * 8 * d).toFixed(1) + 'px,0)';
        }
      }
      stage.addEventListener('pointermove', function (e) {
        var r = stage.getBoundingClientRect();
        if (!r.width || !r.height) { return; }
        applyTilt(((e.clientX - r.left) / r.width - 0.5) * 2, ((e.clientY - r.top) / r.height - 0.5) * 2);
      });
      stage.addEventListener('pointerleave', function () { applyTilt(0, 0); });
    }

    /* 密码明文切换 */
    var eyes = root.querySelectorAll('.eye-btn');
    for (var eIdx = 0; eIdx < eyes.length; eIdx++) {
      eyes[eIdx].addEventListener('click', function () {
        var inp = $(this.getAttribute('data-eye'));
        if (!inp) { return; }
        inp.type = (inp.type === 'password') ? 'text' : 'password';
      });
    }

    /* Step 1 选校 */
    var schoolCards = root.querySelectorAll('#ob_schoolList .school-card');
    for (var scIdx = 0; scIdx < schoolCards.length; scIdx++) {
      schoolCards[scIdx].addEventListener('click', function () {
        var sc = this.getAttribute('data-school') || 'hfut';
        stopObAhuQr(true);
        state.school = sc;
        state.jwVerified = false;
        state.cardVerified = false;
        state.jwCourseCount = 0;
        state.ahuAuthTab = 'qr';
        state.ahuQrMode = 'cas';
        ahuCasCardFallback = false;
        var cardSub = document.querySelector('#ob_ahuCardFold .fold-head-sub');
        if (cardSub) { cardSub.textContent = '「智慧安大」密码与教务密码不是同一个'; }
        var vb = $('ob_btnVerifyJw');
        if (vb) {
          vb.classList.remove('is-ok');
          vb.innerHTML = '<span>验证并同步课表</span>';
        }
        if ($('ob_jwCapRow')) { $('ob_jwCapRow').hidden = true; }
        syncSchoolContext(true);
        renderProgress();
        showToast('已切换至 ' + (SCHOOL_META[sc] || SCHOOL_META.hfut).name);
      });
    }

    /* Step 2 安大扫码 / 账密切换与通道事件 */
    if ($('ob_ahuAuthSeg')) {
      $('ob_ahuAuthSeg').addEventListener('click', function (e) {
        var btn = e.target && e.target.closest ? e.target.closest('[data-ob-ahu-auth]') : null;
        if (!btn) { return; }
        var tab = btn.getAttribute('data-ob-ahu-auth') || 'qr';
        if (tab === state.ahuAuthTab) { return; }
        state.ahuAuthTab = tab;
        syncObAhuAuthUi();
        if (tab === 'qr') {
          if (!state.jwVerified) { startObAhuQr(state.ahuQrMode); }
        } else {
          stopObAhuQr(true);
        }
      });
    }
    if ($('ob_ahuQrModes')) {
      $('ob_ahuQrModes').addEventListener('click', function (e) {
        var btn = e.target && e.target.closest ? e.target.closest('[data-ob-qr-mode]') : null;
        if (!btn) { return; }
        var m = btn.getAttribute('data-ob-qr-mode') || 'cas';
        if (m === state.ahuQrMode && ahuQrTimer) { return; }
        startObAhuQr(m);
      });
    }
    if ($('ob_ahuQrRefresh')) {
      $('ob_ahuQrRefresh').addEventListener('click', function () { startObAhuQr(state.ahuQrMode); });
    }
    if ($('ob_ahuQrFrame')) {
      $('ob_ahuQrFrame').addEventListener('click', function () { startObAhuQr(state.ahuQrMode); });
      $('ob_ahuQrFrame').addEventListener('keydown', function (e) {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          startObAhuQr(state.ahuQrMode);
        }
      });
    }
    if ($('ob_ahuQrCopy')) {
      $('ob_ahuQrCopy').addEventListener('click', function () {
        if (!ahuQrUrl) { return; }
        copyText(ahuQrUrl, function () {
          setObAhuQrStatus('已复制授权链接，去微信粘贴打开确认即可', 'ok');
          showToast('已复制链接，去微信发给自己点开即可确认');
        }, function () {
          showToast('复制失败，请截屏二维码到微信扫一扫');
        });
      });
    }

    /* Step 2 教务登录与同步 */
    var btnJw = $('ob_btnVerifyJw');
    if (btnJw) {
      btnJw.addEventListener('click', function () {
        var u = ($('ob_inpJwUser') && $('ob_inpJwUser').value || '').trim();
        var p = ($('ob_inpJwPass') && $('ob_inpJwPass').value) || '';
        var cap = ($('ob_inpJwCap') && $('ob_inpJwCap').value || '').trim();
        if (!u || !p) {
          shakeBtn(btnJw);
          showToast('请先填写学号与密码');
          if (!u && $('ob_inpJwUser')) { $('ob_inpJwUser').focus(); }
          else if ($('ob_inpJwPass')) { $('ob_inpJwPass').focus(); }
          return;
        }
        btnJw.disabled = true;
        btnJw.classList.remove('is-ok');
        btnJw.innerHTML = '<span class="spinner"></span><span>' + (state.school === 'ahu' ? '本地滑块识别中…' : '正在连接教务…') + '</span>';
        api('/api/jw/login', {
          username: u,
          password: p,
          captcha: cap,
          save: true,
          force: true
        }).then(function (d) {
          if (d && d.needCaptcha && d.captchaImage) {
            btnJw.disabled = false;
            btnJw.innerHTML = '<span>验证并同步课表</span>';
            if ($('ob_jwCapRow')) { $('ob_jwCapRow').hidden = false; }
            if ($('ob_jwCapImg')) { $('ob_jwCapImg').src = d.captchaImage; }
            shakeBtn(btnJw);
            showToast(d.error || '请输入图形验证码后重试');
            return;
          }
          if (d && d.needCaptcha && !d.captchaImage && state.school === 'ahu') {
            btnJw.disabled = false;
            btnJw.innerHTML = '<span>验证并同步课表</span>';
            state.ahuAuthTab = 'qr';
            syncObAhuAuthUi();
            startObAhuQr(state.ahuQrMode);
            showToast('安大教务触发滑块风控，已自动切至免滑块扫码');
            return;
          }
          if (!d || !d.ok) {
            btnJw.disabled = false;
            btnJw.innerHTML = '<span>验证并同步课表</span>';
            shakeBtn(btnJw);
            showToast((d && d.error) || '登录失败，请检查学号密码');
            return;
          }
          state.jwVerified = true;
          if ($('ob_jwCapRow')) { $('ob_jwCapRow').hidden = true; }
          btnJw.innerHTML = '<span class="spinner"></span><span>验证成功，正在同步课表…</span>';
          api('/api/jw/timetable', { force: true }).then(function (tt) {
            btnJw.disabled = false;
            btnJw.classList.add('is-ok');
            var cnt = (tt && tt.ok && Array.isArray(tt.courses)) ? tt.courses.length : 0;
            state.jwCourseCount = cnt;
            btnJw.innerHTML = '<span>✓ ' + (cnt > 0 ? ('已同步 ' + cnt + ' 门本学期课程') : '教务已验证并保存') + '</span>';
            renderFooter();
            showToast(cnt > 0 ? '课表同步成功' : '教务账号已保存');
          }).catch(function () {
            btnJw.disabled = false;
            btnJw.classList.add('is-ok');
            btnJw.innerHTML = '<span>✓ 教务已验证并保存</span>';
            renderFooter();
            showToast('教务账号已保存');
          });
        });
      });
    }
    if ($('ob_jwCapImg') && btnJw) {
      $('ob_jwCapImg').addEventListener('click', function () {
        if (btnJw.disabled) { return; }
        if ($('ob_inpJwCap')) { $('ob_inpJwCap').value = ''; }
        btnJw.click();
      });
    }

    /* Step 2 安大校园卡折叠绑定 */
    if ($('ob_ahuCardFoldBtn')) {
      $('ob_ahuCardFoldBtn').addEventListener('click', function () {
        $('ob_ahuCardFold').classList.toggle('is-open');
      });
    }
    if ($('ob_btnVerifyCard')) {
      $('ob_btnVerifyCard').addEventListener('click', function () {
        var btn = this;
        var u = getObCardUsername();
        var p = ($('ob_inpCardPass') && $('ob_inpCardPass').value) || '';
        if (!u || !p) {
          shakeBtn(btn);
          showToast(!u ? '请先填写安大学号' : '请填写智慧安大 CAS 密码');
          if (!u && $('ob_inpCardUser') && !$('ob_inpCardUser').hidden) { $('ob_inpCardUser').focus(); }
          return;
        }
        btn.disabled = true;
        btn.classList.remove('is-ok');
        btn.innerHTML = '<span class="spinner"></span><span>正在绑定校园卡…</span>';
        api('/api/card/login', { username: u, password: p }).then(function (d) {
          btn.disabled = false;
          if (!d || !d.ok) {
            btn.innerHTML = '<span>验证并绑定校园卡</span>';
            shakeBtn(btn);
            showToast((d && d.error) || '绑定失败，请核对智慧安大密码');
            return;
          }
          state.cardVerified = true;
          btn.classList.add('is-ok');
          btn.innerHTML = '<span>✓ 安大校园卡已绑定</span>';
          showToast('校园卡绑定成功');
        });
      });
    }

    /* Step 3 开关 */
    function bindSwitch(id, key) {
      var el = $(id);
      if (!el) { return; }
      el.addEventListener('click', function () {
        state[key] = !state[key];
        setSwitchUi(id, state[key]);
      });
    }
    bindSwitch('ob_swYktSign', 'yktAutoSign');
    bindSwitch('ob_swYktQr', 'yktQrAutoSign');
    bindSwitch('ob_swYktScanFree', 'yktScanFreeFirst');
    bindSwitch('ob_swCxSign', 'cxAutoSign');
    bindSwitch('ob_swJwRemind', 'jwRemind');

    if ($('ob_swCxQuiz')) {
      $('ob_swCxQuiz').addEventListener('click', function () {
        state.cxAutoQuiz = !state.cxAutoQuiz;
        setSwitchUi('ob_swCxQuiz', state.cxAutoQuiz);
        if ($('ob_cxSubjWrap')) {
          $('ob_cxSubjWrap').style.display = state.cxAutoQuiz ? 'block' : 'none';
        }
        if (state.cxAutoQuiz) { setTimeout(syncAllSegPills, 25); }
      });
    }

    /* 全部流体分段胶囊 */
    var segTracks = root.querySelectorAll('.seg-track');
    for (var t = 0; t < segTracks.length; t++) {
      (function (track) {
        var key = track.getAttribute('data-seg');
        var btns = track.querySelectorAll('.seg-btn');
        for (var b = 0; b < btns.length; b++) {
          btns[b].addEventListener('click', function () {
            for (var x = 0; x < btns.length; x++) { btns[x].classList.toggle('is-on', btns[x] === this); }
            state[key] = this.getAttribute('data-val');
            updateSegPill(track);
            if (key === 'yktLoginMode') {
              var isSms = (state.yktLoginMode === 'sms');
              if ($('ob_yktPwdWrap')) { $('ob_yktPwdWrap').style.display = isSms ? 'none' : 'flex'; }
              if ($('ob_yktSmsWrap')) { $('ob_yktSmsWrap').style.display = isSms ? 'flex' : 'none'; }
              if ($('ob_inpYktAccount')) {
                $('ob_inpYktAccount').placeholder = isSms ? '绑定雨课堂的手机号' : '手机号 / 邮箱';
              }
            }
            if (key === 'aiProvider') {
              var isNone = (state.aiProvider === 'none');
              var isCustom = (state.aiProvider === 'openai');
              if ($('ob_aiKeyWrap')) { $('ob_aiKeyWrap').style.display = isNone ? 'none' : 'block'; }
              if ($('ob_aiNoneNote')) { $('ob_aiNoneNote').style.display = isNone ? 'block' : 'none'; }
              if ($('ob_aiDeepseekPreset')) { $('ob_aiDeepseekPreset').style.display = (!isNone && !isCustom) ? 'flex' : 'none'; }
              if ($('ob_aiCustomFields')) { $('ob_aiCustomFields').style.display = isCustom ? 'flex' : 'none'; }
              resetAiTestBtn();
            }
          });
        }
      })(segTracks[t]);
    }

    /* Step 3 雨课堂 App 登录（真实后端 + 内嵌滑块弹层） */
    if ($('ob_btnToggleYktLogin')) {
      $('ob_btnToggleYktLogin').addEventListener('click', function () {
        $('ob_yktLoginFold').classList.toggle('is-open');
        if ($('ob_yktLoginFold').classList.contains('is-open')) {
          setTimeout(syncAllSegPills, 25);
        }
      });
    }
    if ($('ob_capSheetClose')) {
      $('ob_capSheetClose').addEventListener('click', function () {
        closeCapSheet(true);
      });
    }
    window.addEventListener('message', function (ev) {
      var data = ev && ev.data;
      if (data && (data === 'hfutone-ykt-captcha' || data.type === 'hfutone-ykt-captcha')) {
        if (typeof yktCapPollFn === 'function') { yktCapPollFn(); }
      }
    });
    if ($('ob_btnSendYktSms')) {
      $('ob_btnSendYktSms').addEventListener('click', function () {
        var btn = this;
        var acc = ($('ob_inpYktAccount') && $('ob_inpYktAccount').value || '').trim();
        if (!acc) {
          shakeBtn(btn);
          showToast('请先输入手机号');
          if ($('ob_inpYktAccount')) { $('ob_inpYktAccount').focus(); }
          return;
        }
        if (yktSmsTimer) { return; }
        btn.disabled = true;
        btn.textContent = '校验中…';
        api('/api/ykt/applogin/sendsms', { phone: acc }).then(function (d) {
          if (!d || !d.ok || !d.page) {
            btn.disabled = false;
            btn.textContent = '获取验证码';
            shakeBtn(btn);
            showToast((d && d.error) || '发码初始化失败');
            return;
          }
          openYktCapSheet('完成滑块以发送短信验证码', d.page, function (res) {
            if (res && res.state === 'sent') {
              var sec = 60;
              btn.disabled = true;
              btn.textContent = sec + 's 后重发';
              showToast('验证码已发送至 ' + acc);
              yktSmsTimer = setInterval(function () {
                sec--;
                if (sec <= 0) {
                  clearInterval(yktSmsTimer);
                  yktSmsTimer = null;
                  btn.disabled = false;
                  btn.textContent = '获取验证码';
                } else {
                  btn.textContent = sec + 's 后重发';
                }
              }, 1000);
            } else {
              btn.disabled = false;
              btn.textContent = '获取验证码';
              showToast((res && res.message) || '验证码发送失败');
            }
          }, function () {
            btn.disabled = false;
            btn.textContent = '获取验证码';
          });
        });
      });
    }
    if ($('ob_btnVerifyYkt')) {
      $('ob_btnVerifyYkt').addEventListener('click', function () {
        var acc = ($('ob_inpYktAccount') && $('ob_inpYktAccount').value || '').trim();
        var isSms = (state.yktLoginMode === 'sms');
        var secret = isSms
          ? (($('ob_inpYktCode') && $('ob_inpYktCode').value || '').trim())
          : (($('ob_inpYktPass') && $('ob_inpYktPass').value) || '');
        var btn = $('ob_btnVerifyYkt');
        var txt = $('ob_btnVerifyYktText');
        if (!acc || !secret) {
          shakeBtn(btn);
          showToast(isSms ? '请输入手机号和 6 位验证码' : '请输入雨课堂手机号/邮箱和密码');
          return;
        }
        btn.disabled = true;
        txt.textContent = '正在启动安全验证…';
        api('/api/ykt/applogin/start', {
          account: acc,
          password: secret,
          kind: isSms ? 3 : 1
        }).then(function (d) {
          if (!d || !d.ok || !d.page) {
            btn.disabled = false;
            txt.textContent = '验证并登录雨课堂';
            shakeBtn(btn);
            showToast((d && d.error) || '登录初始化失败');
            return;
          }
          openYktCapSheet('完成滑块以登录雨课堂', d.page, function (res) {
            btn.disabled = false;
            if (res && res.state === 'ok') {
              state.yktVerified = true;
              btn.classList.add('is-ok');
              var masked = acc.length >= 7 ? (acc.slice(0, 3) + '****' + acc.slice(-4)) : acc;
              txt.textContent = '✓ 已登录雨课堂（' + masked + ' · 14天免重登）';
              var pill = $('ob_yktLoginPill');
              if (pill) {
                pill.textContent = '已登录';
                pill.classList.add('is-ok');
              }
              showToast('雨课堂 App 登录成功');
            } else {
              txt.textContent = '验证并登录雨课堂';
              shakeBtn(btn);
              showToast((res && res.message) || '雨课堂登录失败');
            }
          }, function () {
            btn.disabled = false;
            txt.textContent = '验证并登录雨课堂';
          });
        });
      });
    }

    /* Step 3 学习通登录 */
    if ($('ob_btnToggleCxLogin')) {
      $('ob_btnToggleCxLogin').addEventListener('click', function () {
        $('ob_cxLoginFold').classList.toggle('is-open');
      });
    }
    if ($('ob_btnVerifyCx')) {
      $('ob_btnVerifyCx').addEventListener('click', function () {
        var phone = ($('ob_inpCxPhone') && $('ob_inpCxPhone').value || '').trim();
        var pass = ($('ob_inpCxPass') && $('ob_inpCxPass').value) || '';
        var btn = $('ob_btnVerifyCx');
        var txt = $('ob_btnVerifyCxText');
        if (!phone || !pass) {
          shakeBtn(btn);
          showToast('请先输入学习通手机号和密码');
          return;
        }
        btn.disabled = true;
        btn.classList.remove('is-ok');
        txt.textContent = '正在验证学习通账号…';
        api('/api/cx/login', { phone: phone, password: pass }).then(function (d) {
          btn.disabled = false;
          if (!d || !d.ok) {
            txt.textContent = '验证并绑定学习通';
            shakeBtn(btn);
            showToast((d && d.error) || '登录失败，可进主界面扫码登录');
            return;
          }
          state.cxVerified = true;
          btn.classList.add('is-ok');
          var masked = phone.length >= 7 ? (phone.slice(0, 3) + '****' + phone.slice(-4)) : phone;
          txt.textContent = '✓ 已绑定学习通（' + masked + '）';
          var pill = $('ob_cxLoginPill');
          if (pill) {
            pill.textContent = '已绑定';
            pill.classList.add('is-ok');
          }
          showToast('学习通账号绑定成功');
        });
      });
    }

    if ($('ob_inpCampus')) {
      $('ob_inpCampus').addEventListener('input', function () {
        state.campusKw = this.value.trim();
        renderCampusChips(true);
      });
    }

    /* Step 4 AI 与 Webhook */
    if ($('ob_inpAiBaseUrl')) {
      $('ob_inpAiBaseUrl').addEventListener('input', function () {
        state.aiBaseUrl = this.value.trim();
        resetAiTestBtn();
      });
    }
    if ($('ob_inpAiModel')) {
      $('ob_inpAiModel').addEventListener('input', function () {
        state.aiModel = this.value.trim();
        resetAiTestBtn();
      });
    }
    if ($('ob_inpAiKey')) {
      $('ob_inpAiKey').addEventListener('input', function () {
        state.aiKey = this.value.trim();
        resetAiTestBtn();
      });
    }
    if ($('ob_inpWebhook')) {
      $('ob_inpWebhook').addEventListener('input', function () {
        state.webhook = this.value.trim();
      });
    }

    if ($('ob_btnTestAi')) {
      $('ob_btnTestAi').addEventListener('click', function () {
        var btn = this;
        var key = ($('ob_inpAiKey') && $('ob_inpAiKey').value || '').trim();
        var baseUrl = (state.aiProvider === 'openai')
          ? (($('ob_inpAiBaseUrl') && $('ob_inpAiBaseUrl').value || '').trim())
          : getDeepSeekDefaultUrl();
        var model = (state.aiProvider === 'openai')
          ? (($('ob_inpAiModel') && $('ob_inpAiModel').value || '').trim())
          : 'deepseek-reasoner';
        if (state.aiProvider === 'openai') {
          if (!baseUrl || !/^https?:\/\//i.test(baseUrl)) {
            shakeBtn(btn);
            showToast('请先填写有效的 API Base URL');
            return;
          }
          if (!model) {
            shakeBtn(btn);
            showToast('请先填写模型名称');
            return;
          }
        }
        if (!key) {
          shakeBtn(btn);
          showToast('请先填写 API Key 再测试连通性');
          return;
        }
        btn.disabled = true;
        btn.classList.remove('is-ok');
        btn.innerHTML = '<span class="spinner"></span><span>正在测试连通性…</span>';
        api('/api/ai/test', {
          protocol: 'openai',
          baseUrl: baseUrl,
          model: model,
          apiKey: key,
          reasoningEffort: 'high'
        }).then(function (d) {
          btn.disabled = false;
          if (d && d.ok) {
            state.aiTested = true;
            btn.classList.add('is-ok');
            if (d.vision === true) {
              btn.innerHTML = '<span>✓ ' + esc(d.model || model) + ' 连通 · 支持看图</span>';
              showToast('AI 引擎就绪（支持公式/图片识别）');
            } else if (d.vision === false) {
              btn.innerHTML = '<span>✓ ' + esc(d.model || model) + ' 连通 · ⚠ 不支持看图</span>';
              showToast('文本连通正常，但该模型不支持看图（遇公式图会暂停自动提交）');
            } else {
              btn.innerHTML = '<span>✓ ' + esc(d.model || model) + ' 连通正常</span>';
              showToast('AI 引擎就绪');
            }
          } else {
            btn.innerHTML = '<span>测试模型连通性</span>';
            shakeBtn(btn);
            showToast((d && d.error) || '连通测试失败');
          }
        });
      });
    }

    if ($('ob_btnTestWh')) {
      $('ob_btnTestWh').addEventListener('click', function () {
        var btn = this;
        var url = ($('ob_inpWebhook') && $('ob_inpWebhook').value || '').trim();
        if (!url || !/^https?:\/\//i.test(url)) {
          shakeBtn(btn);
          showToast('请先填写有效的 Webhook 链接（https://...）');
          return;
        }
        btn.disabled = true;
        btn.classList.remove('is-ok');
        btn.innerHTML = '<span class="spinner"></span><span>正在发送测试推送…</span>';
        api('/api/autosign/test_webhook', { url: url }).then(function (d) {
          btn.disabled = false;
          if (d && d.ok) {
            btn.classList.add('is-ok');
            btn.innerHTML = '<span>✓ 测试消息已发出</span>';
            showToast('请检查接收端是否收到通知');
          } else {
            btn.innerHTML = '<span>发送一条测试推送</span>';
            shakeBtn(btn);
            showToast('推送失败：' + ((d && d.detail) || '请检查地址'));
          }
        });
      });
    }

    /* Step 5 安卓原生权限跳转与刷新 */
    var permBtns = root.querySelectorAll('[data-perm-act]');
    for (var pIdx = 0; pIdx < permBtns.length; pIdx++) {
      permBtns[pIdx].addEventListener('click', function () {
        var k = this.getAttribute('data-perm-act');
        if (k === 'autostart') {
          state.perms.autostart = true;
        }
        try {
          window.location.href = 'hfutone://' + k;
        } catch (_) {}
        setTimeout(renderPerms, 600);
      });
    }
    if ($('ob_btnPermRefresh')) {
      $('ob_btnPermRefresh').addEventListener('click', function () {
        renderPerms();
        showToast('已刷新权限状态');
      });
    }

    /* 顶部返回 / 跳过 & 底部主按钮 */
    if ($('ob_btnPrev')) {
      $('ob_btnPrev').addEventListener('click', function () {
        var prev = state.step - 1;
        if (prev === 2 && state.school === 'none') { prev = 1; }
        if (prev >= 0) { goToStep(prev); }
      });
    }
    if ($('ob_btnSkip')) {
      $('ob_btnSkip').addEventListener('click', function () {
        if (state.step === 1 && $('ob_btnNext')) { $('ob_btnNext').click(); return; }
        if (state.step === 3 && $('ob_btnNext')) { $('ob_btnNext').click(); return; }
        var nxt = state.step + 1;
        if (nxt === 2 && state.school === 'none') { nxt = 3; }
        if (nxt > 6) { finishOnboarding(false); }
        else { goToStep(nxt); }
      });
    }
    if ($('ob_btnSubSkip')) {
      $('ob_btnSubSkip').addEventListener('click', function () {
        finishOnboarding(true);
      });
    }
    if ($('ob_btnNext')) {
      $('ob_btnNext').addEventListener('click', function () {
        if (state.busyNext) { return; }
        var nextBtn = $('ob_btnNext');
        if (state.step === 1) {
          state.busyNext = true;
          nextBtn.disabled = true;
          var applyPromise = (window.HFUTSchool && typeof window.HFUTSchool.switchTo === 'function')
            ? window.HFUTSchool.switchTo(state.school)
            : api('/api/jw/school', { school: state.school });
          applyPromise.then(function (d) {
            state.busyNext = false;
            nextBtn.disabled = false;
            if (d && d.ok === false) {
              shakeBtn(nextBtn);
              showToast((d && d.error) || '切换学校失败，请重试');
              return;
            }
            goToStep(state.school === 'none' ? 3 : 2);
          }).catch(function () {
            state.busyNext = false;
            nextBtn.disabled = false;
            shakeBtn(nextBtn);
            showToast('切换学校失败，请检查本地服务后重试');
          });
          return;
        }
        if (state.step === 2) {
          var cardPass = ($('ob_inpCardPass') && $('ob_inpCardPass').value) || '';
          var jwUser = getObCardUsername();
          if (state.school === 'ahu' && !state.cardVerified && jwUser && cardPass) {
            state.busyNext = true;
            nextBtn.disabled = true;
            api('/api/card/login', { username: jwUser, password: cardPass }).then(function (d) {
              state.busyNext = false;
              nextBtn.disabled = false;
              if (d && d.ok) {
                state.cardVerified = true;
              } else {
                showToast('校园卡暂未绑定：' + ((d && d.error) || '可稍后在校园卡页登录'));
              }
              goToStep(3);
            }).catch(function () {
              state.busyNext = false;
              nextBtn.disabled = false;
              showToast('校园卡暂未绑定，可稍后在校园卡页登录');
              goToStep(3);
            });
            return;
          }
          goToStep(3);
          return;
        }
        if (state.step === 3) {
          state.busyNext = true;
          nextBtn.disabled = true;
          saveStep3Settings().then(function (d) {
            state.busyNext = false;
            nextBtn.disabled = false;
            if (d && d.ok === false && d.error) {
              showToast(d.error);
              return;
            }
            goToStep(4);
          }).catch(function () {
            state.busyNext = false;
            nextBtn.disabled = false;
            goToStep(4);
          });
          return;
        }
        if (state.step === 4) {
          state.busyNext = true;
          nextBtn.disabled = true;
          saveStep4Settings().then(function (d) {
            state.busyNext = false;
            nextBtn.disabled = false;
            if (d && d.ok === false && d.error) {
              showToast(d.error);
              return;
            }
            goToStep(5);
          }).catch(function () {
            state.busyNext = false;
            nextBtn.disabled = false;
            goToStep(5);
          });
          return;
        }
        if (state.step === 6) {
          finishOnboarding(false);
          return;
        }
        goToStep(state.step + 1);
      });
    }

    window.addEventListener('resize', syncAllSegPills);
    window.addEventListener('focus', function () {
      if (state.open && state.step === 5) { renderPerms(); }
      if (state.open && state.step === 3) { refreshYktStatus(); }
    });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden && state.open && state.step === 5) { renderPerms(); }
      if (!document.hidden && state.open && state.step === 3) { refreshYktStatus(); }
      if (!document.hidden && state.open && state.step === 2 && ahuQrTimer && state.school === 'ahu') {
        pollObAhuQrOnce(ahuQrSeq);
      }
    });

    /* 安卓系统物理返回键接管 */
    var prevBack = window.HFUTBack;
    window.HFUTBack = function () {
      if (state.open) {
        if ($('ob_capSheet') && !$('ob_capSheet').hidden) {
          closeCapSheet(true);
          return true;
        }
        if (state.step > 0) {
          var prev = state.step - 1;
          if (prev === 2 && state.school === 'none') { prev = 1; }
          goToStep(prev);
        }
        return true;
      }
      return typeof prevBack === 'function' ? prevBack() : false;
    };
  }

  function syncAiProviderUi() {
    var isNone = (state.aiProvider === 'none');
    var isCustom = (state.aiProvider === 'openai');
    if ($('ob_aiKeyWrap')) { $('ob_aiKeyWrap').style.display = isNone ? 'none' : 'block'; }
    if ($('ob_aiNoneNote')) { $('ob_aiNoneNote').style.display = isNone ? 'block' : 'none'; }
    if ($('ob_aiDeepseekPreset')) { $('ob_aiDeepseekPreset').style.display = (!isNone && !isCustom) ? 'flex' : 'none'; }
    if ($('ob_aiCustomFields')) { $('ob_aiCustomFields').style.display = isCustom ? 'flex' : 'none'; }
    setSegUi('ob_segAiProv', state.aiProvider);
  }

  function hydrateFromSettings(cfg) {
    if (!cfg || typeof cfg !== 'object') { return; }
    var jw = cfg.jw || {};
    var ykt = cfg.ykt || {};
    var cx = cfg.cx || {};
    var as = cfg.autoSign || {};
    var ai = cfg.ai || {};
    if (jw.school) { state.school = jw.school; }
    if (Array.isArray(cx.locations)) { state.existingPlaces = cx.locations.slice(); }
    var pid = String(cx.primaryId || cx.locationId || '');
    if (pid) {
      var campList = CAMPUSES[state.school] || [];
      var matchedLabel = '';
      for (var cIdx = 0; cIdx < campList.length; cIdx++) {
        if (campList[cIdx].id === pid) { matchedLabel = campList[cIdx].label; break; }
      }
      if (!matchedLabel) {
        for (var eIdx = 0; eIdx < state.existingPlaces.length; eIdx++) {
          var ep = state.existingPlaces[eIdx];
          if (ep && String(ep.id || '') === pid) {
            matchedLabel = String(ep.address || ep.name || '').trim();
            break;
          }
        }
      }
      if (matchedLabel) { state.campusKw = matchedLabel; }
    }
    if (typeof ykt.autoSign === 'boolean') { state.yktAutoSign = ykt.autoSign; }
    if (typeof ykt.qrAutoSign === 'boolean') { state.yktQrAutoSign = ykt.qrAutoSign; }
    if (typeof ykt.scanFreeFirst === 'boolean') { state.yktScanFreeFirst = ykt.scanFreeFirst; }
    if (typeof cx.autoSign === 'boolean') { state.cxAutoSign = cx.autoSign; }
    if (typeof cx.autoQuiz === 'boolean') { state.cxAutoQuiz = cx.autoQuiz; }
    if (cx.autoQuizSubjective) { state.cxSubj = String(cx.autoQuizSubjective); }
    if (typeof as.classRemind === 'boolean') { state.jwRemind = as.classRemind; }
    if (as.webhookUrl) {
      state.webhook = String(as.webhookUrl);
      if ($('ob_inpWebhook')) { $('ob_inpWebhook').value = state.webhook; }
    }
    if (ai && typeof ai === 'object') {
      if (ai.provider === 'deepseek') { state.aiProvider = 'deepseek'; }
      else if (ai.baseUrl || ai.model || ai.apiKey) { state.aiProvider = 'openai'; }
      if (ai.baseUrl) {
        state.aiBaseUrl = String(ai.baseUrl);
        if ($('ob_inpAiBaseUrl')) { $('ob_inpAiBaseUrl').value = state.aiBaseUrl; }
      }
      if (ai.model) {
        state.aiModel = String(ai.model);
        if ($('ob_inpAiModel')) { $('ob_inpAiModel').value = state.aiModel; }
      }
      if (ai.apiKey) {
        state.aiKey = String(ai.apiKey);
        if ($('ob_inpAiKey')) { $('ob_inpAiKey').value = state.aiKey; }
      }
    }
    setSwitchUi('ob_swYktSign', state.yktAutoSign);
    setSwitchUi('ob_swYktQr', state.yktQrAutoSign);
    setSwitchUi('ob_swYktScanFree', state.yktScanFreeFirst);
    setSwitchUi('ob_swCxSign', state.cxAutoSign);
    setSwitchUi('ob_swCxQuiz', state.cxAutoQuiz);
    setSwitchUi('ob_swJwRemind', state.jwRemind);
    if ($('ob_cxSubjWrap')) { $('ob_cxSubjWrap').style.display = state.cxAutoQuiz ? 'block' : 'none'; }
    setSegUi('ob_segCxSubj', state.cxSubj);
    syncAiProviderUi();
    syncSchoolContext(false);
  }

  function openOnboarding() {
    buildDom();
    var root = $('hfutOnboarding');
    if (!root) { return; }
    if (closeTimer) { clearTimeout(closeTimer); closeTimer = 0; }
    root.classList.remove('is-closing');
    state.busyNext = false;
    state.jwVerified = false;
    state.jwCourseCount = 0;
    state.cardVerified = false;
    state.ahuAuthTab = 'qr';
    state.ahuQrMode = 'cas';
    ahuCasCardFallback = false;
    stopObAhuQr(true);
    var cardSub0 = document.querySelector('#ob_ahuCardFold .fold-head-sub');
    if (cardSub0) { cardSub0.textContent = '「智慧安大」密码与教务密码不是同一个'; }
    if ($('ob_inpCardUser')) { $('ob_inpCardUser').value = ''; }
    if ($('ob_ahuQrImg')) { $('ob_ahuQrImg').hidden = true; $('ob_ahuQrImg').removeAttribute('src'); }
    setObAhuQrStale(false);
    setObAhuQrLoading(false);
    if ($('ob_ahuQrCopy')) { $('ob_ahuQrCopy').hidden = true; }
    state.yktVerified = false;
    state.cxVerified = false;
    state.aiTested = false;
    if ($('ob_btnVerifyJw')) {
      $('ob_btnVerifyJw').classList.remove('is-ok');
      $('ob_btnVerifyJw').innerHTML = '<span>验证并同步课表</span>';
    }
    if ($('ob_jwCapRow')) { $('ob_jwCapRow').hidden = true; }
    if ($('ob_btnVerifyCard')) {
      $('ob_btnVerifyCard').classList.remove('is-ok');
      $('ob_btnVerifyCard').innerHTML = '<span>验证并绑定校园卡</span>';
    }
    if ($('ob_btnVerifyYkt')) {
      $('ob_btnVerifyYkt').classList.remove('is-ok');
      $('ob_btnVerifyYkt').disabled = false;
    }
    if ($('ob_btnVerifyYktText')) { $('ob_btnVerifyYktText').textContent = '验证并登录雨课堂'; }
    if ($('ob_yktLoginPill')) {
      $('ob_yktLoginPill').textContent = '稍后登录';
      $('ob_yktLoginPill').classList.remove('is-ok');
    }
    if ($('ob_btnVerifyCx')) {
      $('ob_btnVerifyCx').classList.remove('is-ok');
      $('ob_btnVerifyCx').disabled = false;
    }
    if ($('ob_btnVerifyCxText')) { $('ob_btnVerifyCxText').textContent = '验证并绑定学习通'; }
    if ($('ob_cxLoginPill')) {
      $('ob_cxLoginPill').textContent = '稍后登录';
      $('ob_cxLoginPill').classList.remove('is-ok');
    }
    resetAiTestBtn();
    if (window.HFUTSchool && typeof window.HFUTSchool.current === 'function') {
      state.school = window.HFUTSchool.current();
    }
    syncSchoolContext(true);
    state.open = true;
    root.hidden = false;
    document.body.classList.add('onboarding-open');
    goToStep(0);
    api('/api/settings').then(function (d) {
      if (d && d.settings) { hydrateFromSettings(d.settings); }
    }).catch(function () {});
    refreshYktStatus();
    requestAnimationFrame(function () {
      root.classList.add('is-visible');
    });
  }

  function boot() {
    api('/api/settings').then(function (d) {
      if (!d || !d.settings) { return; }
      var ob = d.settings.onboarding || {};
      var jw = d.settings.jw || {};
      var cx = d.settings.cx || {};
      if (jw.school) { state.school = jw.school; }
      if (Array.isArray(cx.locations)) { state.existingPlaces = cx.locations.slice(); }
      if (d.hasExistingData || ob.done) {
        return;
      }
      openOnboarding();
    }).catch(function () {});
  }

  window.HFUTOnboarding = {
    open: openOnboarding,
    isOpen: function () { return !!state.open; }
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    setTimeout(boot, 0);
  }
})();
