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
  var TIMER = 0;
  var CLOSE_TIMER = 0;
  var running = false;
  var submitting = false;
  var onFound = null;
  var lastText = '';          // 同一个码不重复回调
  var attempts = 0;

  var FRAME_GAP_MS = 200;

  function $(id) { return document.getElementById(id); }

  function isYktQr(text) {
    var t = String(text || '').trim();
    if (!t) { return false; }
    // 与后端 src/yktqr.py YKT_HOSTS 对齐：支持短链、动态码与各类雨课堂域
    return /yuketang\.(cn|com)|changjiang\.yuketang/i.test(t);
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

  function releaseCamera() {
    running = false;
    submitting = false;
    if (TIMER) { clearTimeout(TIMER); TIMER = 0; }
    if (CLOSE_TIMER) { clearTimeout(CLOSE_TIMER); CLOSE_TIMER = 0; }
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
    }
  }

  function stop() {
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
    setTimeout(function () {
      if (running && !submitting) {
        setVisualState('scanning');
      }
    }, 1500);
  }

  function grabFrameBase64() {
    var v = VIDEO;
    if (!v || !v.videoWidth) { return ''; }
    // 缩到 1280 宽以内：再大解码更慢，二维码在 1280 下足够清晰
    var w = v.videoWidth;
    var h = v.videoHeight;
    var maxW = 1280;
    if (w > maxW) {
      h = Math.round(h * maxW / w);
      w = maxW;
    }
    var cv = document.createElement('canvas');
    cv.width = w;
    cv.height = h;
    var ctx = cv.getContext('2d');
    if (!ctx) { return ''; }
    ctx.drawImage(v, 0, 0, w, h);
    var url = cv.toDataURL('image/jpeg', 0.85);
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

    for (var i = 0; i < texts.length; i++) {
      var t = String(texts[i] || '');
      if (isYktQr(t) && t !== lastText) {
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

  function start(callback, metaText) {
    releaseCamera();
    onFound = callback || null;
    lastText = '';
    attempts = 0;
    showRetry(false);

    var bd = $('scanBackdrop');
    if (bd) { bd.classList.add('open'); }
    if (metaText) { setMeta(metaText); }
    setStatus('正在唤醒后置摄像头…', 'busy');

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setStatus('当前设备不支持网页摄像头', 'warn');
      showRetry(false);
      return Promise.reject(new Error('no getUserMedia'));
    }

    return navigator.mediaDevices.getUserMedia({
      video: {
        facingMode: { ideal: 'environment' },   // 后置
        width: { ideal: 1280 },
        height: { ideal: 720 }
      },
      audio: false
    }).then(function (stream) {
      STREAM = stream;
      VIDEO = $('scanVideo');
      if (!VIDEO) { throw new Error('缺少 scanVideo'); }
      VIDEO.srcObject = stream;
      return VIDEO.play();
    }).then(function () {
      running = true;
      setStatus('请将二维码置于取景框内', 'scanning');
      tick();
    }).catch(function (err) {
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

  function wire() {
    var close = $('scanClose');
    if (close) { close.addEventListener('click', stop); }
    var closeX = $('scanCloseX');
    if (closeX) { closeX.addEventListener('click', stop); }
    var retry = $('scanRetry');
    if (retry) {
      retry.addEventListener('click', function () {
        if (onFound) {
          start(onFound).catch(function () { /* 已在面板提示 */ });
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
