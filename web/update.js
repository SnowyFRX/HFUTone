/* ============================================================================
   update.js —— 检查新版本、展示完整更新内容、应用内多镜像下载与一键安装

   - 启动延迟 6 秒静默查一次，失败一律不出声，不挡签到主流程。
   - 发现新版本时：
       1. 顶栏「设置」挂红点，更新设置页「关于」摘要卡；
       2. 对每个新版本号自动弹一次更新说明弹层（点「稍后再说」后同版本不再打扰）；
       3. 支持应用内多镜像下载（实时进度条 + 速度 + 取消），下载完：
          · 安卓：拉起系统安装器安装 APK（hfutone://install-apk）
          · 桌面：资源管理器选中 zip 并提示解压覆盖（保留 .config）
   - 全程仅用 DOM API 渲染文本与 Markdown，零 innerHTML 拼接。
   ========================================================================== */
(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var SEEN_KEY = 'hfutone.seenUpdateVer';
  var pollTimer = 0;
  var currentInfo = null;
  var dlStarting = false;

  function safeHttps(url) {
    var s = String(url || '').trim();
    return /^https:\/\//i.test(s) ? s : '';
  }

  function fmtBytes(n) {
    var v = Number(n) || 0;
    if (v >= 1024 * 1024) { return (v / (1024 * 1024)).toFixed(1) + ' MB'; }
    if (v >= 1024) { return (v / 1024).toFixed(0) + ' KB'; }
    return v + ' B';
  }

  function fmtSpeed(bps) {
    var v = Number(bps) || 0;
    if (v <= 0) { return ''; }
    if (v >= 1024 * 1024) { return (v / (1024 * 1024)).toFixed(1) + ' MB/s'; }
    return (v / 1024).toFixed(0) + ' KB/s';
  }

  /** 将行内 **加粗** 与 `代码` 安全转成 DOM 节点，绝不走 innerHTML。 */
  function appendInline(parent, text) {
    var s = String(text || '');
    var re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
    var last = 0;
    var m;
    while ((m = re.exec(s)) !== null) {
      if (m.index > last) {
        parent.appendChild(document.createTextNode(s.slice(last, m.index)));
      }
      var tok = m[0];
      if (tok.slice(0, 2) === '**') {
        var b = document.createElement('strong');
        b.textContent = tok.slice(2, -2);
        parent.appendChild(b);
      } else {
        var c = document.createElement('code');
        c.textContent = tok.slice(1, -1);
        parent.appendChild(c);
      }
      last = m.index + tok.length;
    }
    if (last < s.length) {
      parent.appendChild(document.createTextNode(s.slice(last)));
    }
  }

  /** 将 release-x.y.z.md 的标题与列表安全渲染为 DOM。 */
  function renderChangelog(box, md, fallbackNotes) {
    if (!box) { return; }
    while (box.firstChild) { box.removeChild(box.firstChild); }
    var text = String(md || fallbackNotes || '').trim();
    if (!text) {
      var empty = document.createElement('p');
      empty.textContent = '暂无详细更新说明，可点击下方按钮下载体验。';
      box.appendChild(empty);
      return;
    }
    var lines = text.split(/\r?\n/);
    var ul = null;
    for (var i = 0; i < lines.length; i++) {
      var raw = lines[i].trim();
      if (!raw) { ul = null; continue; }
      if (/^#\s+/.test(raw)) {
        // 顶部大标题（如 # HFUTone 1.6.4）已在弹层标题展示，跳过
        ul = null;
        continue;
      }
      if (/^##+\s+/.test(raw)) {
        ul = null;
        var h = document.createElement('h3');
        h.textContent = raw.replace(/^##+\s+/, '');
        box.appendChild(h);
        continue;
      }
      if (/^[-*]\s+/.test(raw)) {
        if (!ul) {
          ul = document.createElement('ul');
          box.appendChild(ul);
        }
        var li = document.createElement('li');
        appendInline(li, raw.replace(/^[-*]\s+/, ''));
        ul.appendChild(li);
        continue;
      }
      ul = null;
      var p = document.createElement('p');
      appendInline(p, raw);
      box.appendChild(p);
    }
  }

  function stopPoll() {
    TimerHub.stop('update.poll');
    pollTimer = 0;
  }

  function selectedMirror() {
    var sel = $('updateMirrorSelect');
    return sel ? String(sel.value || '').trim() : '';
  }

  function populateMirrors(list) {
    var sel = $('updateMirrorSelect');
    if (!sel) { return; }
    var prev = String(sel.value || '');
    var items = (list && list.length) ? list : [
      { id: 'gh-proxy', label: 'gh-proxy 镜像' },
      { id: 'ghfast', label: 'ghfast 镜像' },
      { id: 'ghproxy-net', label: 'ghproxy.net 镜像' },
      { id: 'github', label: 'GitHub 直连' }
    ];
    while (sel.firstChild) { sel.removeChild(sel.firstChild); }
    var autoOpt = document.createElement('option');
    autoOpt.value = '';
    autoOpt.textContent = '自动测速（推荐）';
    sel.appendChild(autoOpt);
    var matched = false;
    for (var i = 0; i < items.length; i++) {
      var it = items[i];
      if (!it || !it.id) { continue; }
      var opt = document.createElement('option');
      opt.value = String(it.id);
      opt.textContent = String(it.label || it.id);
      if (opt.value === prev) { matched = true; }
      sel.appendChild(opt);
    }
    sel.value = matched ? prev : '';
  }

  function renderDownloadState(st) {
    var orb = $('updateOrb');
    var dlBox = $('updateDlBox');
    var dlStatus = $('updateDlStatus');
    var dlPct = $('updateDlPct');
    var bar = $('updateProgressBar');
    var meta = $('updateDlMeta');
    var tip = $('updateInstallTip');
    var actionBtn = $('updateActionBtn');
    var cancelBtn = $('updateCancelDl');
    var relLink = $('updateReleaseLink');
    var mirLink = $('updateMirrorLink');
    var redlBtn = $('updateRedownloadBtn');
    var recheckBtn = $('updateRecheckBtn');
    var mirSel = $('updateMirrorSelect');
    if (!actionBtn) { return; }

    var info = currentInfo || {};
    var plat = (st && st.platform) || info.platform || 'windows';
    var state = (st && st.version && info.latest && st.version !== info.latest)
      ? 'idle' : ((st && st.state) || 'idle');

    if (orb) { orb.classList.toggle('is-ready', state === 'ready'); }
    if (dlBox) {
      dlBox.classList.toggle('is-downloading', state === 'downloading');
      dlBox.classList.toggle('is-ready', state === 'ready');
    }

    if (relLink) {
      var href = safeHttps(info.release);
      if (href) {
        relLink.href = href;
        relLink.hidden = false;
      } else {
        relLink.hidden = true;
      }
    }
    if (mirLink) {
      var mHref = safeHttps(info.mirrorUrl);
      if (mHref) {
        mirLink.href = mHref;
        mirLink.hidden = false;
      } else {
        mirLink.hidden = true;
      }
    }
    if (mirSel) { mirSel.disabled = (state === 'downloading'); }
    if (recheckBtn && !recheckBtn.dataset.busy) {
      recheckBtn.disabled = (state === 'downloading');
    }
    if (redlBtn) {
      redlBtn.hidden = !(state === 'ready' || state === 'error');
    }

    if (state === 'downloading') {
      if (dlBox) { dlBox.hidden = false; }
      if (tip) { tip.hidden = true; }
      if (cancelBtn) { cancelBtn.hidden = false; }
      actionBtn.disabled = true;
      actionBtn.textContent = '下载中…';
      var pct = Number(st.percent) || 0;
      if (dlStatus) { dlStatus.textContent = st.mirror ? ('正在通过 ' + st.mirror + ' 下载') : '正在连接高速镜像…'; }
      if (dlPct) { dlPct.textContent = st.total > 0 ? (pct + '%') : '…'; }
      if (bar) { bar.style.width = (st.total > 0 ? Math.max(3, pct) : 28) + '%'; }
      var parts = [];
      if (st.total > 0) {
        parts.push(fmtBytes(st.downloaded) + ' / ' + fmtBytes(st.total));
      } else if (st.downloaded > 0) {
        parts.push('已下载 ' + fmtBytes(st.downloaded));
      } else {
        parts.push('等待响应');
      }
      var spd = fmtSpeed(st.speed);
      if (spd) { parts.push(spd); }
      if (meta) { meta.textContent = parts.join(' · '); }
      return;
    }

    stopPoll();
    if (cancelBtn) { cancelBtn.hidden = true; }
    actionBtn.disabled = false;

    if (state === 'ready') {
      if (dlBox) { dlBox.hidden = false; }
      if (dlStatus) { dlStatus.textContent = '安装包已就绪'; }
      if (dlPct) { dlPct.textContent = '100%'; }
      if (bar) { bar.style.width = '100%'; }
      if (meta) {
        meta.textContent = (st.assetName || '') +
          (st.total ? ' · ' + fmtBytes(st.total) : '');
      }
      actionBtn.textContent = plat === 'android' ? '立即安装 APK' : '打开安装包位置';
      if (tip) {
        tip.textContent = plat === 'android'
          ? '点击「立即安装 APK」拉起系统安装器覆盖升级，原登录态与配置会自动保留。'
          : '安装包已保存至下载目录，解压覆盖原程序目录即可（.config 配置不会丢失）。';
        tip.hidden = false;
      }
      return;
    }

    if (state === 'error') {
      if (dlBox) { dlBox.hidden = false; }
      if (dlStatus) { dlStatus.textContent = '下载未完成'; }
      if (dlPct) { dlPct.textContent = ''; }
      if (bar) { bar.style.width = '0%'; }
      if (meta) { meta.textContent = (st.error || '请稍后重试或点击左下角在浏览器中打开'); }
      if (tip) { tip.hidden = true; }
      actionBtn.textContent = '重试下载';
      return;
    }

    if (state === 'cancelled') {
      if (dlBox) { dlBox.hidden = false; }
      if (dlStatus) { dlStatus.textContent = '已取消下载'; }
      if (dlPct) { dlPct.textContent = ''; }
      if (bar) { bar.style.width = '0%'; }
      if (meta) { meta.textContent = '可随时重新开始下载'; }
      if (tip) { tip.hidden = true; }
      actionBtn.textContent = plat === 'android' ? '立即下载 APK' : '立即下载更新';
      return;
    }

    // idle
    if (dlBox) { dlBox.hidden = true; }
    if (tip) { tip.hidden = true; }
    actionBtn.textContent = plat === 'android' ? '立即下载 APK' : '立即下载更新';
  }

  function startPoll() {
    stopPoll();
    pollTimer = TimerHub.every('update.poll', 450, function () {
      fetch('/api/update/status', { cache: 'no-store' })
        .then(function (r) { return r.json(); })
        .then(function (d) {
          if (!d || !d.ok) { return; }
          if (currentInfo) { currentInfo.download = d; }
          renderDownloadState(d);
        })
        .catch(function () {});
    }, { pauseOffline: false });
  }

  /* 有进行中的人工流程（刷脸/滑块验证码/App 登录）时不要弹：
     强行关掉会让摄像头流不释放（隐私绿灯一直亮）、验证码进度丢失。 */
  var BLOCKING_FLOWS = '#cxFaceBackdrop.open, #cxCapBackdrop.open, #yktAppBackdrop.open';

  function hasBlockingFlow() {
    try { return !!document.querySelector(BLOCKING_FLOWS); } catch (e) { return false; }
  }

  function openModal() {
    if (!currentInfo || !currentInfo.hasNew) { return; }
    if (hasBlockingFlow()) { return; }       // 让路给用户正在做的事
    var bd = $('updateBackdrop');
    if (!bd) { return; }
    var title = $('updateModalTitle');
    var oldPill = $('updateVerOld');
    var newPill = $('updateVerNew');
    var assetTag = $('updateAssetTag');
    if (title) { title.textContent = 'HFUTone ' + currentInfo.latest + ' 已就绪'; }
    if (oldPill) { oldPill.textContent = 'v' + (currentInfo.current || '?'); }
    if (newPill) { newPill.textContent = 'v' + currentInfo.latest; }
    if (assetTag) {
      var tagText = currentInfo.platform === 'android' ? 'Android APK' : 'Windows x64';
      assetTag.textContent = tagText;
      assetTag.hidden = false;
    }
    renderChangelog($('updateChangelog'), currentInfo.changelog, currentInfo.notes);
    populateMirrors(currentInfo.mirrors);
    renderDownloadState(currentInfo.download || {});
    if (currentInfo.download && currentInfo.download.state === 'downloading') {
      startPoll();
    }
    // 弹到最前：关掉静态弹层（设置/说明/战报…）。人工流程已在入口拦住，
    // 这里再加一层白名单，防止将来新增的弹层被误关。
    var KEEP = { cxFaceBackdrop: 1, cxCapBackdrop: 1, yktAppBackdrop: 1, cxInputBackdrop: 1 };
    var others = document.querySelectorAll('.backdrop.open');
    for (var i = 0; i < others.length; i++) {
      if (others[i] === bd) { continue; }
      if (KEEP[others[i].id]) { continue; }
      others[i].classList.remove('open');
    }
    bd.classList.add('open');
  }

  function closeModal(rememberSeen) {
    var bd = $('updateBackdrop');
    if (bd) { bd.classList.remove('open'); }
    if (rememberSeen && currentInfo && currentInfo.latest) {
      try { localStorage.setItem(SEEN_KEY, String(currentInfo.latest)); } catch (e) {}
    }
  }

  function paintInline(info) {
    var dot = $('updateDot');
    var line = $('updateLine');
    var inline = $('updateInline');
    var inlineVer = $('updateInlineVer');
    var inlineNotes = $('updateInlineNotes');
    if (info && info.hasNew) {
      window.__updatePending = info;
      if (dot) { dot.hidden = false; }
      if (line) {
        line.className = 'update-line is-new';
        line.textContent = '';
      }
      if (inline) { inline.hidden = false; }
      if (inlineVer) {
        inlineVer.textContent = 'v' + info.latest + ' 新版本可用';
      }
      if (inlineNotes) {
        inlineNotes.textContent = info.notes || '包含多项修复与体验改进，点击查看完整更新内容。';
      }
    } else {
      window.__updatePending = null;
      if (dot) { dot.hidden = true; }
      if (inline) { inline.hidden = true; }
      if (line && info && info.ok) {
        line.className = 'update-line';
        line.textContent = '已是最新（v' + (info.current || '') + '）';
      }
    }
  }

  function applyResult(info, opts) {
    opts = opts || {};
    currentInfo = info;
    paintInline(info);
    if (!info || !info.hasNew) { return; }
    if (opts.openModal) {
      openModal();
      return;
    }
    // 启动静默检测到新版本：同一个新版本号自动弹出一次更新说明，点「稍后再说」后不再打扰
    if (opts.autoPrompt) {
      var seen = '';
      try { seen = localStorage.getItem(SEEN_KEY) || ''; } catch (e) {}
      if (seen !== String(info.latest)) {
        openModal();
      }
    }
  }

  function startDownloadReq(forceRedownload) {
    if (dlStarting || !currentInfo || !currentInfo.latest) { return; }
    dlStarting = true;
    var actBtn = $('updateActionBtn');
    var redlBtn = $('updateRedownloadBtn');
    if (actBtn) { actBtn.disabled = true; }
    if (redlBtn) { redlBtn.disabled = true; }
    var payload = {
      version: currentInfo.latest,
      force: !!forceRedownload,
      mirror: selectedMirror()
    };
    fetch('/api/update/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }).then(function (r) { return r.json(); })
      .then(function (d) {
        dlStarting = false;
        if (redlBtn) { redlBtn.disabled = false; }
        if (!d || !d.ok) {
          renderDownloadState({ state: 'error', error: (d && d.error) || '启动下载失败' });
          return;
        }
        currentInfo.download = d;
        renderDownloadState(d);
        if (d.state === 'downloading') { startPoll(); }
      })
      .catch(function () {
        dlStarting = false;
        if (redlBtn) { redlBtn.disabled = false; }
        renderDownloadState({ state: 'error', error: '网络请求失败' });
      });
  }

  function triggerAction() {
    if (!currentInfo || !currentInfo.latest) { return; }
    var st = (currentInfo.download && currentInfo.download.version === currentInfo.latest)
      ? currentInfo.download : {};
    if (st.state === 'ready') {
      fetch('/api/update/open', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
      }).then(function (r) { return r.json(); })
        .then(function (d) {
          if (!d || !d.ok) {
            var meta = $('updateDlMeta');
            if (meta) { meta.textContent = (d && d.error) || '打开安装包失败'; }
            return;
          }
          if (d.scheme) {
            window.location.href = d.scheme;
          }
        })
        .catch(function () {});
      return;
    }
    startDownloadReq(false);
  }

  function triggerRedownload() {
    if (!currentInfo || !currentInfo.latest) { return; }
    startDownloadReq(true);
  }

  function triggerRecheck() {
    var btn = $('updateRecheckBtn');
    var prevVer = (currentInfo && currentInfo.latest) ? String(currentInfo.latest) : '';
    if (btn) {
      btn.dataset.busy = '1';
      btn.disabled = true;
      btn.textContent = '检查中…';
    }
    check(true, false, true).then(function (d) {
      if (btn) {
        delete btn.dataset.busy;
        btn.disabled = false;
        btn.textContent = '重新检查';
      }
      var dlBox = $('updateDlBox');
      var dlStatus = $('updateDlStatus');
      var meta = $('updateDlMeta');
      if (!d || !d.ok) {
        if (dlBox) { dlBox.hidden = false; }
        if (dlStatus) { dlStatus.textContent = '重新检查失败'; }
        if (meta) { meta.textContent = (d && (d.detail || d.error)) || '请检查网络后重试'; }
        return;
      }
      if (!d.hasNew) {
        closeModal(false);
        return;
      }
      openModal();
      if (prevVer && String(d.latest) !== prevVer) {
        if (dlBox) { dlBox.hidden = false; }
        if (dlStatus) { dlStatus.textContent = '已发现更新版本 v' + d.latest; }
        if (meta) { meta.textContent = '已从 v' + prevVer + ' 切换至最新版本，可直接下载'; }
      } else if (!d.download || d.download.state === 'idle') {
        if (dlBox) { dlBox.hidden = false; }
        if (dlStatus) { dlStatus.textContent = '已是最新可下载版本'; }
        if (meta) { meta.textContent = '当前远端最新为 v' + d.latest; }
      }
    }).catch(function () {
      if (btn) {
        delete btn.dataset.busy;
        btn.disabled = false;
        btn.textContent = '重新检查';
      }
    });
  }

  function triggerCancel() {
    stopPoll();
    fetch('/api/update/cancel', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}'
    }).then(function (r) { return r.json(); })
      .then(function (d) {
        if (currentInfo) { currentInfo.download = d || { state: 'cancelled' }; }
        renderDownloadState(d || { state: 'cancelled' });
      })
      .catch(function () {});
  }

  function wireModal() {
    var bd = $('updateBackdrop');
    if (bd) {
      bd.addEventListener('click', function (e) {
        if (e.target === bd) { closeModal(true); }
      });
    }
    var later = $('updateLater');
    if (later) { later.addEventListener('click', function () { closeModal(true); }); }
    var act = $('updateActionBtn');
    if (act) { act.addEventListener('click', triggerAction); }
    var cancel = $('updateCancelDl');
    if (cancel) { cancel.addEventListener('click', triggerCancel); }
    var recheck = $('updateRecheckBtn');
    if (recheck) { recheck.addEventListener('click', triggerRecheck); }
    var redl = $('updateRedownloadBtn');
    if (redl) { redl.addEventListener('click', triggerRedownload); }
    var openBtn = $('btnOpenUpdateModal');
    if (openBtn) { openBtn.addEventListener('click', openModal); }
  }

  function check(force, openOnNew, skipAutoPrompt) {
    var url = '/api/update/check' + (force ? '?force=1' : '');
    return fetch(url, { cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (d) {
        if (d && d.ok) {
          // 启动检测一律允许自动弹：同一版本只弹一次，靠 SEEN_KEY 去重
          applyResult(d, { openModal: !!openOnNew, autoPrompt: !skipAutoPrompt });
        }
        return d;
      });
  }

  window.HFUTUpdate = {
    check: check,
    openModal: openModal,
    applyResult: applyResult
  };

  /* 冷启动判定：navigate = 应用启动/首次加载；reload = 用户按 F5 刷新。
     只有冷启动才强制绕缓存检查更新，页面刷新沿用 30 分钟缓存。 */
  function isColdStart() {
    try {
      if (performance.getEntriesByType) {
        var nav = performance.getEntriesByType('navigation');
        if (nav && nav[0] && nav[0].type) { return nav[0].type === 'navigate'; }
      }
      if (performance.navigation) { return performance.navigation.type === 0; }
    } catch (e) { /* 取不到就按冷启动处理，宁可多查一次 */ }
    return true;
  }

  function boot() {
    wireModal();
    var cold = isColdStart();
    setTimeout(function () {
      // 冷启动：force=1 绕开 30 分钟缓存；有新版本自动弹到最前
      check(cold, false).catch(function () { /* 静默失败，不打扰签到 */ });
    }, cold ? 3000 : 6000);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
