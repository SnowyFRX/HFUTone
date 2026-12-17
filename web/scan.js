/* scan.js —— 安卓端摄像头扫码（暖纸质感 × 精密光学取景框，对齐学习通刷脸体验）。
 *
 * 链路：开后置摄像头 → 光学扫描光束 + 四角取景框呼吸 → 每 200ms 抓一帧
 * → 原生 QrDecode 本地解码 → 锁焦快门闪光 + 回调提交 → 成功绿色对勾后平滑收起。
 *
 * Chromium 83 兼容：不用 ?. / ?? / 原生 flex gap。
 */
(function () {
  'use strict';

  var VIDEO = null;
  var STREAM = null;
  var TRACK = null;
  var TIMER = 0;
  var CLOSE_TIMER = 0;
  var ERR_TIMER = 0;
  var running = false;
  var submitting = false;
  var onFound = null;
  var lastText = '';          // 同一个码不重复回调
  var attempts = 0;
  var activeMatcher = null;
  var lastOpts = null;
  var zoomCur = 1.0;
  var zoomMin = 1.0;
  var zoomMax = 5.0;
  var hwZoomMin = 1.0;
  var hwZoomMax = 1.0;
  var digitalScale = 1.0;
  var lastHwZoom = 1.0;
  var hwZoomTimer = 0;
  var pendingHwZoom = null;
  var torchSupported = false;
  var torchOn = false;
  var pinchStartDist = 0;
  var pinchStartZoom = 1.0;
  var pinchEndedAt = 0;
  var lastTapAt = 0;
  var pausedByHide = false;
  var startSeq = 0;
  var FRAME_CANVAS = null;

  var FRAME_GAP_MS = 200;

  function $(id) { return document.getElementById(id); }

  function isYktQr(text) {
    var t = String(text || '').trim();
    if (!t) { return false; }
    // 与后端 src/yktqr.py YKT_HOSTS 对齐：支持短链、动态码与各类雨课堂域
    return /yuketang\.(cn|com)|changjiang\.yuketang/i.test(t);
  }

  function isCxQr(text) {
    var t = String(text || '').trim();
    if (!t) { return false; }
    if (/chaoxing\.com|SIGNIN:/i.test(t)) { return true; }
    return /[?&]enc=[0-9a-f]{16,}/i.test(t);
  }

  function setVisualState(mode) {
    // mode: 'idle' | 'scanning' | 'locked' | 'busy' | 'ok' | 'warn'
    var wrap = $('scanStageWrap');
    var pill = $('scanPill');
    if (wrap) {
      wrap.classList.remove('is-scanning', 'is-locked', 'is-busy', 'is-ok');
      if (mode === 'scanning') { wrap.classList.add('is-scanning'); }
      else if (mode === 'locked') { wrap.classList.add('is-locked'); }
      else if (mode === 'busy') { wrap.classList.add('is-locked', 'is-busy'); }
      else if (mode === 'ok') { wrap.classList.add('is-ok'); }
    }
    if (pill) {
      pill.classList.remove('is-warn', 'is-busy', 'is-ok');
      if (mode === 'warn') { pill.classList.add('is-warn'); }
      else if (mode === 'busy' || mode === 'locked') { pill.classList.add('is-busy'); }
      else if (mode === 'ok') { pill.classList.add('is-ok'); }
    }
  }

  function triggerFlash() {
    var fl = $('scanFlash');
    if (!fl) { return; }
    fl.classList.remove('is-flash');
    void fl.offsetWidth;
    fl.classList.add('is-flash');
    setTimeout(function () { fl.classList.remove('is-flash'); }, 220);
  }

  function setStatus(msg, mode) {
    var el = $('scanStatus');
    if (el) { el.textContent = msg || ''; }
    if (mode) { setVisualState(mode); }
  }

  function setMeta(msg) {
    var el = $('scanMeta');
    if (el && msg) { el.textContent = msg; }
  }

  function showRetry(show) {
    var btn = $('scanRetry');
    if (btn) { btn.hidden = !show; }
  }

  function syncZoomUI() {
    var badge = $('scanZoomBadge');
    if (badge) {
      badge.textContent = zoomCur.toFixed(1) + '×';
      badge.classList.toggle('is-zoomed', zoomCur > 1.05);
    }
    var slider = $('scanZoomSlider');
    if (slider) {
      slider.min = String(zoomMin);
      slider.max = String(zoomMax);
      slider.value = String(zoomCur);
    }
    var maxLbl = $('scanZoomMaxLabel');
    if (maxLbl) { maxLbl.textContent = Math.round(zoomMax) + '×'; }
    var pillsBox = $('scanZoomPills');
    if (pillsBox) {
      var btns = pillsBox.querySelectorAll('button[data-zoom]');
      for (var i = 0; i < btns.length; i++) {
        var zv = parseFloat(btns[i].getAttribute('data-zoom') || '1');
        btns[i].classList.toggle('is-on', Math.abs(zv - zoomCur) < 0.25);
      }
    }
  }

  function syncTorchUI() {
    var btn = $('scanTorchBtn');
    if (!btn) { return; }
    btn.hidden = !torchSupported;
    btn.classList.toggle('is-on', !!torchOn);
    btn.setAttribute('aria-pressed', torchOn ? 'true' : 'false');
  }

  function flushHwZoom() {
    hwZoomTimer = 0;
    if (pendingHwZoom === null) { return; }
    var zv = pendingHwZoom;
    pendingHwZoom = null;
    if (!TRACK || hwZoomMax <= 1.0 || typeof TRACK.applyConstraints !== 'function') { return; }
    if (Math.abs(zv - lastHwZoom) < 0.05) { return; }
    lastHwZoom = zv;
    try {
      var p = TRACK.applyConstraints({ advanced: [{ zoom: zv }] });
      if (p && typeof p.catch === 'function') { p.catch(function () {}); }
    } catch (e) { /* 忽略不支持的约束 */ }
  }

  function applyZoom(target) {
    var v = parseFloat(target);
    if (isNaN(v)) { v = 1.0; }
    if (v < zoomMin) { v = zoomMin; }
    if (v > zoomMax) { v = zoomMax; }
    v = Math.round(v * 10) / 10;
    zoomCur = v;
    var hwVal = (hwZoomMax > 1.0) ? Math.min(hwZoomMax, Math.max(hwZoomMin, v)) : 1.0;
    digitalScale = hwVal > 0 ? Math.max(1.0, v / hwVal) : 1.0;
    if (TRACK && hwZoomMax > 1.0) {
      pendingHwZoom = hwVal;
      if (!hwZoomTimer) {
        flushHwZoom();
        hwZoomTimer = setTimeout(flushHwZoom, 60);
      }
    }
    if (VIDEO) {
      VIDEO.style.transform = digitalScale > 1.01 ? ('scale(' + digitalScale.toFixed(3) + ')') : '';
    }
    syncZoomUI();
  }

  function setTorch(on) {
    torchOn = !!(on && torchSupported);
    if (TRACK && torchSupported && typeof TRACK.applyConstraints === 'function') {
      try {
        var p = TRACK.applyConstraints({ advanced: [{ torch: torchOn }] });
        if (p && typeof p.catch === 'function') { p.catch(function () {}); }
      } catch (e) { /* 忽略 */ }
    }
    syncTorchUI();
  }

  function detectCameraCaps(stream) {
    TRACK = null;
    hwZoomMin = 1.0;
    hwZoomMax = 1.0;
    zoomMin = 1.0;
    zoomMax = 5.0;
    digitalScale = 1.0;
    torchSupported = false;
    torchOn = false;
    try {
      var tracks = stream && stream.getVideoTracks ? stream.getVideoTracks() : [];
      if (tracks && tracks.length) {
        TRACK = tracks[0];
        if (typeof TRACK.getCapabilities === 'function') {
          var caps = TRACK.getCapabilities() || {};
          if (caps.zoom && typeof caps.zoom.max === 'number' && caps.zoom.max > 1.0) {
            hwZoomMin = Math.max(1.0, Number(caps.zoom.min) || 1.0);
            hwZoomMax = Math.min(8.0, Number(caps.zoom.max) || 1.0);
            zoomMax = Math.max(5.0, Math.min(8.0, Math.round(hwZoomMax * 10) / 10));
          }
          torchSupported = !!caps.torch;
        }
      }
    } catch (e) { /* 降级纯数字变焦 */ }
    syncTorchUI();
    applyZoom(1.0);
  }

  function showFocusRing(clientX, clientY) {
    var stage = $('scanStage');
    var ring = $('scanFocusRing');
    if (!stage || !ring) { return; }
    var rect = stage.getBoundingClientRect();
    if (!rect.width || !rect.height) { return; }
    var x = Math.max(28, Math.min(rect.width - 28, clientX - rect.left));
    var y = Math.max(28, Math.min(rect.height - 28, clientY - rect.top));
    ring.style.left = x + 'px';
    ring.style.top = y + 'px';
    ring.classList.remove('is-show');
    void ring.offsetWidth;
    ring.classList.add('is-show');
    if (TRACK && typeof TRACK.getCapabilities === 'function' && typeof TRACK.applyConstraints === 'function') {
      try {
        var caps = TRACK.getCapabilities() || {};
        if (Array.isArray(caps.focusMode) && caps.focusMode.indexOf('continuous') >= 0) {
          var fp = TRACK.applyConstraints({ advanced: [{ focusMode: 'continuous' }] });
          if (fp && typeof fp.catch === 'function') { fp.catch(function () {}); }
        }
      } catch (e) { /* 忽略 */ }
    }
  }

  function releaseCamera() {
    startSeq += 1;
    running = false;
    submitting = false;
    if (TIMER) { clearTimeout(TIMER); TIMER = 0; }
    if (CLOSE_TIMER) { clearTimeout(CLOSE_TIMER); CLOSE_TIMER = 0; }
    if (ERR_TIMER) { clearTimeout(ERR_TIMER); ERR_TIMER = 0; }
    if (hwZoomTimer) { clearTimeout(hwZoomTimer); hwZoomTimer = 0; }
    pendingHwZoom = null;
    lastHwZoom = 1.0;
    if (torchOn) { setTorch(false); }
    TRACK = null;
    torchSupported = false;
    syncTorchUI();
    if (STREAM) {
      try {
        var tracks = STREAM.getTracks();
        for (var i = 0; i < tracks.length; i++) { tracks[i].stop(); }
      } catch (e) { /* 忽略 */ }
      STREAM = null;
    }
    if (VIDEO) {
      try { VIDEO.pause(); } catch (e) { /* 忽略 */ }
      VIDEO.srcObject = null;
      VIDEO.style.transform = '';
    }
    digitalScale = 1.0;
  }

  function stop() {
    pausedByHide = false;
    releaseCamera();
    setVisualState('idle');
    showRetry(false);
    var bd = $('scanBackdrop');
    if (bd) { bd.classList.remove('open'); }
  }

  function markSuccess(msg) {
    running = false;
    submitting = false;
    if (TIMER) { clearTimeout(TIMER); TIMER = 0; }
    if (ERR_TIMER) { clearTimeout(ERR_TIMER); ERR_TIMER = 0; }
    setStatus(msg || '签到成功', 'ok');
    if (CLOSE_TIMER) { clearTimeout(CLOSE_TIMER); }
    CLOSE_TIMER = setTimeout(function () {
      CLOSE_TIMER = 0;
      stop();
    }, 620);
  }

  function markError(msg) {
    submitting = false;
    setStatus(msg || '未成功，请对准新二维码重试', 'warn');
    // 短暂提示后恢复光学扫描态，方便对准下一张动态码
    if (ERR_TIMER) { clearTimeout(ERR_TIMER); }
    ERR_TIMER = setTimeout(function () {
      ERR_TIMER = 0;
      if (running && !submitting) {
        setVisualState('scanning');
      }
    }, 1500);
  }

  function grabFrameBase64() {
    var v = VIDEO;
    if (!v || !v.videoWidth) { return ''; }
    var vw = v.videoWidth;
    var vh = v.videoHeight;
    // 数字变焦时裁剪画面中心高分辨率区域送解，避免把远处小码缩成马赛克
    var sx = 0, sy = 0, sw = vw, sh = vh;
    if (digitalScale > 1.02) {
      sw = Math.max(240, Math.round(vw / digitalScale));
      sh = Math.max(240, Math.round(vh / digitalScale));
      sx = Math.max(0, Math.round((vw - sw) / 2));
      sy = Math.max(0, Math.round((vh - sh) / 2));
    }
    var w = sw;
    var h = sh;
    var maxW = 1280;
    if (w > maxW) {
      h = Math.round(h * maxW / w);
      w = maxW;
    }
    if (!FRAME_CANVAS) { FRAME_CANVAS = document.createElement('canvas'); }
    if (FRAME_CANVAS.width !== w) { FRAME_CANVAS.width = w; }
    if (FRAME_CANVAS.height !== h) { FRAME_CANVAS.height = h; }
    var ctx = FRAME_CANVAS.getContext('2d');
    if (!ctx) { return ''; }
    ctx.drawImage(v, sx, sy, sw, sh, 0, 0, w, h);
    var url = FRAME_CANVAS.toDataURL('image/jpeg', 0.85);
    var comma = url.indexOf(',');
    return comma >= 0 ? url.slice(comma + 1) : '';
  }

  function tick() {
    if (!running) { return; }
    if (submitting) {
      TIMER = setTimeout(tick, FRAME_GAP_MS);
      return;
    }
    attempts += 1;
    var b64 = '';
    try { b64 = grabFrameBase64(); } catch (e) { b64 = ''; }
    if (!b64) {
      TIMER = setTimeout(tick, FRAME_GAP_MS);
      return;
    }
    var texts = [];
    try {
      var raw = window.HFUTAndroid && window.HFUTAndroid.decodeQrFrame
        ? window.HFUTAndroid.decodeQrFrame(b64) : '[]';
      texts = JSON.parse(raw || '[]');
    } catch (e) { texts = []; }

    var matchFn = typeof activeMatcher === 'function' ? activeMatcher : isYktQr;
    for (var i = 0; i < texts.length; i++) {
      var t = String(texts[i] || '');
      if (matchFn(t) && t !== lastText) {
        lastText = t;
        triggerFlash();
        setStatus('已锁定动态码，正在提交…', 'busy');
        if (onFound) {
          submitting = true;
          var ret;
          try {
            ret = onFound(t);
          } catch (e) {
            submitting = false;
            ret = null;
          }
          if (ret && typeof ret.then === 'function') {
            ret.then(function () { submitting = false; },
                     function () { submitting = false; });
          } else {
            submitting = false;
          }
        }
        TIMER = setTimeout(tick, FRAME_GAP_MS);
        return;
      }
    }
    if (attempts % 25 === 0) {
      setStatus('扫描中（已检测 ' + attempts + ' 帧）…', 'scanning');
    }
    TIMER = setTimeout(tick, FRAME_GAP_MS);
  }

  function start(callback, metaText, opts) {
    pausedByHide = false;
    releaseCamera();
    onFound = callback || null;
    lastOpts = opts || null;
    var plat = (opts && opts.platform === 'cx') ? 'cx' : 'ykt';
    if (opts && typeof opts.matcher === 'function') {
      activeMatcher = opts.matcher;
    } else if (plat === 'cx') {
      activeMatcher = isCxQr;
    } else {
      activeMatcher = isYktQr;
    }
    var kicker = document.querySelector('#scanBackdrop .scan-kicker');
    if (kicker) { kicker.textContent = plat === 'cx' ? 'CX QR CHECK-IN' : 'YKT QR CHECK-IN'; }
    var ttl = $('scanTitle');
    if (ttl) { ttl.textContent = plat === 'cx' ? '学习通动态码扫描' : '雨课堂动态码扫描'; }
    lastText = '';
    attempts = 0;
    showRetry(false);
    zoomCur = 1.0;
    syncZoomUI();

    var bd = $('scanBackdrop');
    if (bd) { bd.classList.add('open'); }
    if (metaText) { setMeta(metaText); }
    setStatus('正在唤醒后置摄像头…', 'busy');

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setStatus('当前设备不支持网页摄像头', 'warn');
      showRetry(false);
      return Promise.reject(new Error('no getUserMedia'));
    }

    var mySeq = startSeq;
    return navigator.mediaDevices.getUserMedia({
      video: {
        facingMode: { ideal: 'environment' },   // 后置
        width: { ideal: 1920 },
        height: { ideal: 1080 }
      },
      audio: false
    }).then(function (stream) {
      var openBd = $('scanBackdrop');
      if (mySeq !== startSeq || !openBd || !openBd.classList.contains('open') || document.hidden) {
        try {
          var stale = stream.getTracks();
          for (var j = 0; j < stale.length; j++) { stale[j].stop(); }
        } catch (e) { /* 忽略 */ }
        if (document.hidden && openBd && openBd.classList.contains('open')) {
          pausedByHide = true;
        }
        return;
      }
      STREAM = stream;
      VIDEO = $('scanVideo');
      if (!VIDEO) { throw new Error('缺少 scanVideo'); }
      VIDEO.srcObject = stream;
      return VIDEO.play();
    }).then(function () {
      if (mySeq !== startSeq) { return; }
      detectCameraCaps(STREAM);
      running = true;
      setStatus('请将二维码置于取景框内', 'scanning');
      tick();
    }).catch(function (err) {
      if (mySeq !== startSeq) { return; }
      // 仅释放摄像头资源，保留弹层让用户看清失败原因并可点击重试
      releaseCamera();
      setStatus('摄像头打不开：' + (err && err.message ? err.message : err), 'warn');
      showRetry(true);
      throw err;
    });
  }

  function resetLast() {
    lastText = '';
  }

  function touchDist(t1, t2) {
    var dx = t1.clientX - t2.clientX;
    var dy = t1.clientY - t2.clientY;
    return Math.sqrt(dx * dx + dy * dy);
  }

  function wire() {
    var close = $('scanClose');
    if (close) { close.addEventListener('click', stop); }
    var closeX = $('scanCloseX');
    if (closeX) { closeX.addEventListener('click', stop); }
    var retry = $('scanRetry');
    if (retry) {
      retry.addEventListener('click', function () {
        if (onFound) {
          start(onFound, undefined, lastOpts).catch(function () { /* 已在面板提示 */ });
        }
      });
    }
    var pillsBox = $('scanZoomPills');
    if (pillsBox) {
      pillsBox.addEventListener('click', function (e) {
        var btn = e.target.closest ? e.target.closest('button[data-zoom]') : null;
        if (!btn) { return; }
        applyZoom(parseFloat(btn.getAttribute('data-zoom') || '1'));
      });
    }
    var slider = $('scanZoomSlider');
    if (slider) {
      slider.addEventListener('input', function () {
        applyZoom(parseFloat(slider.value || '1'));
      });
    }
    var torchBtn = $('scanTorchBtn');
    if (torchBtn) {
      torchBtn.addEventListener('click', function () {
        setTorch(!torchOn);
      });
    }
    var stage = $('scanStage');
    if (stage) {
      stage.addEventListener('touchstart', function (e) {
        if (e.touches && e.touches.length === 2) {
          pinchStartDist = touchDist(e.touches[0], e.touches[1]);
          pinchStartZoom = zoomCur;
        }
      }, { passive: true });
      stage.addEventListener('touchmove', function (e) {
        if (e.touches && e.touches.length === 2 && pinchStartDist > 10) {
          e.preventDefault();
          var dist = touchDist(e.touches[0], e.touches[1]);
          applyZoom(pinchStartZoom * (dist / pinchStartDist));
        }
      }, { passive: false });
      stage.addEventListener('touchend', function (e) {
        if (pinchStartDist > 0 && (!e.touches || e.touches.length < 2)) {
          pinchStartDist = 0;
          pinchEndedAt = Date.now();
        }
      }, { passive: true });
      stage.addEventListener('click', function (e) {
        var now = Date.now();
        if (now - pinchEndedAt < 350) { return; }
        showFocusRing(e.clientX, e.clientY);
        if (now - lastTapAt < 300) {
          lastTapAt = 0;
          applyZoom(zoomCur > 1.25 ? 1.0 : 2.5);
        } else {
          lastTapAt = now;
        }
      });
    }
    var bd = $('scanBackdrop');
    if (bd) {
      bd.addEventListener('click', function (e) {
        if (e.target === bd) { stop(); }
      });
    }
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && bd && bd.classList.contains('open')) {
        e.preventDefault();
        stop();
      }
    });
    document.addEventListener('visibilitychange', function () {
      if (!bd || !bd.classList.contains('open')) { return; }
      if (document.hidden) {
        if (running || STREAM) {
          pausedByHide = true;
          releaseCamera();
        }
      } else if (pausedByHide && onFound) {
        pausedByHide = false;
        start(onFound, undefined, lastOpts).catch(function () {});
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', wire);
  } else {
    wire();
  }

  window.HFUTScan = {
    start: start,
    stop: stop,
    resetLast: resetLast,
    setMeta: setMeta,
    markSuccess: markSuccess,
    markError: markError,
    isRunning: function () { return running; }
  };
})();
