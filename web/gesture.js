/* 学习通手势签到：九宫格画板。
 *
 * 为什么要有它：老师设的是「手势」，服务端要的只是一串数字（左上 1 → 右下 9）。
 * 让用户对着输入框抄数字，等于把「照着画」变成「背密码」—— 老师演示一遍、
 * 同学在九宫格上划一遍，才是这个签到类型原本的样子。
 *
 * 画板只负责产生那串数字，提交路径与以前完全一样（signOne 的 pattern 参数），
 * 后端一行都不用改。
 *
 * 手输数字作为兜底保留：手抖、画错、或者老师直接报了数字序列时还能用。
 */
(function () {
  'use strict';

  var backdrop = document.getElementById('cxGestureBackdrop');
  var board = document.getElementById('cxGestureBoard');
  if (!backdrop || !board) { return; }

  var dotsBox = document.getElementById('cxGestureDots');
  var svg = document.getElementById('cxGestureLines');
  var seqEl = document.getElementById('cxGestureSeq');
  var msgEl = document.getElementById('cxGestureMsg');
  var leadEl = document.getElementById('cxGestureLead');
  var titleEl = document.getElementById('cxGestureTitle');
  var submitBtn = document.getElementById('cxGestureSubmit');
  var clearBtn = document.getElementById('cxGestureClear');
  var manualBtn = document.getElementById('cxGestureManual');

  // 九宫格：左上 1，右下 9。位置用百分比，容器尺寸变了不用重算。
  var POS = [];
  for (var r = 0; r < 3; r++) {
    for (var c = 0; c < 3; c++) {
      POS.push({ n: r * 3 + c + 1, x: 16.7 + c * 33.3, y: 16.7 + r * 33.3 });
    }
  }

  var seq = [];
  var drawing = false;
  var onOk = null;
  var onManual = null;

  // 建点（只建一次）
  if (dotsBox && !dotsBox.getElementsByClassName('gesture-dot').length) {
    for (var i = 0; i < POS.length; i++) {
      var d = document.createElement('span');
      d.className = 'gesture-dot';
      d.setAttribute('data-n', String(POS[i].n));
      d.style.left = POS[i].x + '%';
      d.style.top = POS[i].y + '%';
      dotsBox.appendChild(d);
    }
  }

  function fit() {
    // Chromium 87 不认 aspect-ratio，按当前宽度把高度顶出来
    if (board.clientWidth) { board.style.height = board.clientWidth + 'px'; }
  }

  function dotAt(ev) {
    var box = board.getBoundingClientRect();
    if (!box.width || !box.height) { return null; }
    var x = (ev.clientX - box.left) / box.width * 100;
    var y = (ev.clientY - box.top) / box.height * 100;
    var best = null;
    var bestD = 1e9;
    for (var j = 0; j < POS.length; j++) {
      var dx = POS[j].x - x;
      var dy = POS[j].y - y;
      var dd = Math.sqrt(dx * dx + dy * dy);
      if (dd < bestD) { bestD = dd; best = POS[j]; }
    }
    return bestD <= 14 ? best : null;      // 14% 半径：手指比圆点粗
  }

  function repaint() {
    var attr = '';
    for (var j = 0; j < seq.length; j++) {
      var p = POS[seq[j] - 1];
      attr += (j ? ' ' : '') + p.x.toFixed(2) + ',' + p.y.toFixed(2);
    }
    if (svg) {
      svg.innerHTML = seq.length > 1
        ? '<polyline points="' + attr + '"></polyline>'
        : '';
    }
    var dots = dotsBox ? dotsBox.getElementsByClassName('gesture-dot') : [];
    for (var k = 0; k < dots.length; k++) {
      var n = parseInt(dots[k].getAttribute('data-n'), 10);
      if (seq.indexOf(n) >= 0) { dots[k].classList.add('is-on'); }
      else { dots[k].classList.remove('is-on'); }
    }
    if (seqEl) { seqEl.textContent = seq.length ? ('已选：' + seq.join('')) : '已选：—'; }
  }

  function close() { backdrop.classList.remove('open'); }

  // 画：手指/鼠标按下的那一刻重新开始一条轨迹，经过的点依次入列。
  // 同一个点只算一次（和系统手势锁一致）；碰到重复经过就不追加，
  // 但轨迹不断——视觉上仍然是一条线。
  board.addEventListener('pointerdown', function (ev) {
    ev.preventDefault();
    drawing = true;
    seq = [];
    try { board.setPointerCapture(ev.pointerId); } catch (e) { /* 老实现没有 */ }
    var p = dotAt(ev);
    if (p) { seq.push(p.n); }
    if (msgEl) { msgEl.textContent = ''; }
    repaint();
  });

  board.addEventListener('pointermove', function (ev) {
    if (!drawing) { return; }
    ev.preventDefault();
    var p = dotAt(ev);
    if (p && seq.indexOf(p.n) < 0) {
      seq.push(p.n);
      repaint();
    }
  });

  function endDraw() { drawing = false; }
  board.addEventListener('pointerup', endDraw);
  board.addEventListener('pointercancel', endDraw);
  board.addEventListener('pointerleave', endDraw);

  if (clearBtn) {
    clearBtn.onclick = function () {
      seq = [];
      if (msgEl) { msgEl.textContent = ''; }
      repaint();
    };
  }

  if (submitBtn) {
    submitBtn.onclick = function () {
      if (seq.length < 2) {
        if (msgEl) { msgEl.textContent = '至少连两个点'; }
        return;
      }
      close();
      if (onOk) { onOk(seq.join('')); }
    };
  }

  if (manualBtn) {
    manualBtn.onclick = function () {
      close();
      if (onManual) { onManual(); }
    };
  }

  backdrop.addEventListener('click', function (ev) {
    if (ev.target === backdrop) { close(); }
  });

  if (window.addEventListener) {
    window.addEventListener('resize', fit);
  }

  /**
   * 打开画板。
   * opts = { name, lead, onOk(pattern), onManual() }
   * 老 WebView 不认 Pointer Events 时直接走 onManual，别给一块画不动的板子。
   */
  function ask(opts) {
    opts = opts || {};
    if (!window.PointerEvent) {
      if (opts.onManual) { opts.onManual(); }
      return;
    }
    titleEl.textContent = '手势签到';
    var who = opts.name ? opts.name + ' · ' : '';
    leadEl.textContent = who + (opts.lead || '按住圆点，按老师给的手势依次划过（同一点只算一次）。');
    seq = [];
    drawing = false;
    onOk = opts.onOk || null;
    onManual = opts.onManual || null;
    if (msgEl) { msgEl.textContent = ''; }
    backdrop.classList.add('open');
    setTimeout(fit, 0);
    repaint();
  }

  window.CxGesture = { ask: ask };
})();