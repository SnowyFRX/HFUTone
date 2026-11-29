/* 学习通位置签到：地址 + 纬度 + 经度三格，外加一格里粘整段。

 * 为什么不再用一行「地址,纬度,经度」：中文输入法打出来的是全角逗号，手抄
 * 还容易漏一段，校验只能回一句「格式不对」。三格各管一件事，分隔符的问题
 * 从根上消失；手里真有现成文字（地图复制、群里发的）就丢进「粘贴」那格，
 * 中英文逗号、顿号、分号、空格都能拆。
 *
 * 地点下拉是「校园地点库」的入口：常去的教学楼都存在设置里，签到失败时
 * 换一个就行，不用重新抠经纬度。
 */
(function () {
  'use strict';

  var backdrop = document.getElementById('cxLocBackdrop');
  if (!backdrop) { return; }

  var titleEl = document.getElementById('cxLocTitle');
  var leadEl = document.getElementById('cxLocLead');
  var pickWrap = document.getElementById('cxLocPickWrap');
  var pickEl = document.getElementById('cxLocPick');
  var addrEl = document.getElementById('cxLocAddr');
  var latEl = document.getElementById('cxLocLat');
  var lngEl = document.getElementById('cxLocLng');
  var pasteEl = document.getElementById('cxLocPaste');
  var msgEl = document.getElementById('cxLocMsg');
  var rememberEl = document.getElementById('cxLocRemember');
  var rememberWrap = document.getElementById('cxLocRememberWrap');
  var probeBtn = document.getElementById('cxLocProbe');
  var submitBtn = document.getElementById('cxLocSubmit');
  var cancelBtn = document.getElementById('cxLocCancel');

  var onOk = null;

  function num(v) {
    var s = String(v == null ? '' : v).trim();
    if (!s) { return NaN; }
    return Number(s);
  }

  function fmt(v) {
    return isFinite(v) ? v.toFixed(6) : '';
  }

  /* 中英文逗号、顿号、分号、竖线、斜杠、空白都当分隔。
     取头两个数字当纬经度，其余文字当地点描述。 */
  function splitLoose(text) {
    var raw = String(text || '').trim();
    if (!raw) { return null; }
    var parts = raw.replace(/[，、；;|/]+/g, ',').split(/[\s,]+/).filter(Boolean);
    var nums = [];
    var words = [];
    for (var i = 0; i < parts.length; i++) {
      if (/^-?\d+(?:\.\d+)?$/.test(parts[i])) { nums.push(Number(parts[i])); }
      else { words.push(parts[i]); }
    }
    if (nums.length < 2) { return null; }
    return { address: words.join(' '), lat: nums[0], lng: nums[1] };
  }

  function fill(addr, lat, lng) {
    if (addrEl) { addrEl.value = addr || ''; }
    if (latEl) {
      latEl.value = (lat === undefined || lat === null || lat === ''
                     || Number(lat) === 0) ? '' : fmt(Number(lat));
    }
    if (lngEl) {
      lngEl.value = (lng === undefined || lng === null || lng === ''
                     || Number(lng) === 0) ? '' : fmt(Number(lng));
    }
  }

  function validate() {
    var addr = (addrEl && addrEl.value || '').trim();
    var lat = num(latEl && latEl.value);
    var lng = num(lngEl && lngEl.value);
    if (!addr) { return { error: '地点描述不能空，老师看到的就是这行字' }; }
    if (!isFinite(lat) || lat < -90 || lat > 90) { return { error: '纬度要在 -90 ~ 90 之间' }; }
    if (!isFinite(lng) || lng < -180 || lng > 180) { return { error: '经度要在 -180 ~ 180 之间' }; }
    if (Math.abs(lat) < 1e-6 && Math.abs(lng) < 1e-6) { return { error: '经纬度看起来还没填' }; }
    return { address: addr, lat: lat, lng: lng };
  }

  function readPaste() {
    var hit = splitLoose(pasteEl && pasteEl.value);
    if (!hit) {
      if (msgEl) { msgEl.textContent = '这段里没认出两个数字，检查一下'; }
      return;
    }
    if (hit.address) { addrEl.value = hit.address; }
    latEl.value = fmt(hit.lat);
    lngEl.value = fmt(hit.lng);
    if (msgEl) { msgEl.textContent = ''; }
  }

  if (pasteEl) {
    pasteEl.addEventListener('change', readPaste);
    pasteEl.addEventListener('blur', readPaste);
    pasteEl.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); readPaste(); }
    });
  }

  if (pickEl) {
    pickEl.addEventListener('change', function () {
      var opt = pickEl.options[pickEl.selectedIndex];
      if (!opt || !opt.value) { return; }
      fill(opt.getAttribute('data-addr') || '',
           Number(opt.getAttribute('data-lat')),
           Number(opt.getAttribute('data-lng')));
      if (msgEl) { msgEl.textContent = ''; }
    });
  }

  function close() { backdrop.classList.remove('open'); }

  if (cancelBtn) { cancelBtn.onclick = close; }
  backdrop.addEventListener('click', function (e) {
    if (e.target === backdrop) { close(); }
  });

  if (submitBtn) {
    submitBtn.onclick = function () {
      var v = validate();
      if (v.error) { if (msgEl) { msgEl.textContent = v.error; } return; }
      var remember = !!(rememberEl && rememberEl.checked);
      close();
      if (onOk) {
        onOk({ address: v.address, lat: v.lat, lng: v.lng, probe: false, remember: remember });
      }
    };
  }

  if (probeBtn) {
    probeBtn.onclick = function () {
      var v = validate();
      if (v.error) { if (msgEl) { msgEl.textContent = v.error; } return; }
      close();
      if (onOk) {
        onOk({ address: v.address, lat: v.lat, lng: v.lng, probe: true, remember: false });
      }
    };
  }

  /**
   * opts = { mode:'need'|'retry', item, defaults, memory, locations, currentId,
   *          reason, probeAvailable, probeHint, onOk({address,lat,lng,probe,remember}) }
   */
  function ask(opts) {
    opts = opts || {};
    onOk = opts.onOk || null;

    if (titleEl) {
      titleEl.textContent = opts.mode === 'retry' ? '位置不对，再试一次' : '位置签到';
    }
    if (leadEl) {
      var who = [(opts.item && opts.item.courseName) || '',
                 (opts.item && opts.item.name) || ''].filter(Boolean).join(' · ');
      var bits = [];
      if (who) { bits.push(who); }
      bits.push(opts.reason || '老师看到的是「地点描述」那一行，坐标只影响判定。');
      if (opts.probeHint) { bits.push(opts.probeHint); }
      leadEl.textContent = bits.join(' · ');
    }

    var locs = opts.locations || [];
    if (pickEl) {
      pickEl.innerHTML = '';
      var head = document.createElement('option');
      head.value = '';
      head.textContent = locs.length ? '— 选一个已存地点 —' : '还没有存过地点';
      pickEl.appendChild(head);
      for (var i = 0; i < locs.length; i++) {
        var o = document.createElement('option');
        o.value = locs[i].id;
        o.textContent = locs[i].name + (locs[i].address ? ' · ' + locs[i].address : '');
        o.setAttribute('data-addr', locs[i].address || '');
        o.setAttribute('data-lat', locs[i].lat);
        o.setAttribute('data-lng', locs[i].lng);
        pickEl.appendChild(o);
      }
      if (opts.currentId) { pickEl.value = opts.currentId; }
    }
    if (pickWrap) { pickWrap.hidden = !locs.length; }

    var d = opts.memory && opts.memory.address ? opts.memory : (opts.defaults || {});
    fill(d.address, d.lat, d.lng);
    if (pasteEl) { pasteEl.value = ''; }
    if (msgEl) { msgEl.textContent = ''; }
    if (rememberWrap) { rememberWrap.hidden = false; }
    if (rememberEl) { rememberEl.checked = true; }

    if (probeBtn) {
      probeBtn.hidden = !opts.probeAvailable;
      probeBtn.textContent = '重新自动定位';
    }

    backdrop.classList.add('open');
  }

  window.CxLocation = { ask: ask, split: splitLoose };
})();