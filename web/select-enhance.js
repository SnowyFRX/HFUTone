/* 原生 <select> 美化 —— 把所有下拉换成统一的底部弹层。
 *
 * 为什么：安卓 WebView 里原生 select 展开是系统选择器，样式不可控、又长又丑。
 * 这里不动 HTML 结构，只在运行时给每个 select 套一个按钮 + 复用课程选择器的
 * 底部弹层样式。原 select 仍然存在（视觉隐藏），value / change 事件照常工作，
 * 所以所有既有逻辑零改动。
 *
 * 排除项：加 class="no-enhance" 的 select（例如学习通地点搜索）保持原样。
 */
(function () {
  'use strict';

  var SHEET_ID = 'selectPickBackdrop';

  function ensureSheet() {
    var bd = document.getElementById(SHEET_ID);
    if (bd) { return bd; }
    bd = document.createElement('div');
    bd.className = 'backdrop';
    bd.id = SHEET_ID;
    bd.setAttribute('role', 'dialog');
    bd.setAttribute('aria-modal', 'true');
    bd.innerHTML = '<div class="sheet rule-picker-sheet">'
      + '<div class="rule-picker-head"><h2></h2>'
      + '<button type="button" class="rule-picker-close" aria-label="关闭">×</button></div>'
      + '<div class="rule-picker-list" role="listbox"></div>'
      + '</div>';
    document.body.appendChild(bd);
    bd.addEventListener('click', function (e) {
      if (e.target === bd) { bd.classList.remove('open'); }
    });
    bd.querySelector('.rule-picker-close').addEventListener('click', function () {
      bd.classList.remove('open');
    });
    return bd;
  }

  function openSheet(sel, sync) {
    var bd = ensureSheet();
    var title = sel.getAttribute('aria-label') || sel.getAttribute('data-label') || '请选择';
    bd.querySelector('h2').textContent = title;
    var list = bd.querySelector('.rule-picker-list');
    while (list.firstChild) { list.removeChild(list.firstChild); }
    var opts = Array.prototype.slice.call(sel.options);
    if (!opts.length) {
      var p = document.createElement('p');
      p.className = 'rule-picker-empty';
      p.textContent = '暂无可选项';
      list.appendChild(p);
    } else {
      opts.forEach(function (opt) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'rule-pick-row' + (opt.selected ? ' is-on' : '');
        btn.setAttribute('role', 'option');
        btn.setAttribute('aria-selected', opt.selected ? 'true' : 'false');
        var sp = document.createElement('span');
        sp.className = 'rule-pick-name';
        sp.textContent = opt.textContent;
        btn.appendChild(sp);
        btn.addEventListener('click', function () {
          sel.value = opt.value;
          try {
            sel.dispatchEvent(new Event('change', { bubbles: true }));
          } catch (e) { /* 老内核不支持构造 Event 时忽略 */ }
          bd.classList.remove('open');
          sync();
        });
        list.appendChild(btn);
      });
    }
    bd.classList.add('open');
  }

  function enhanceOne(sel) {
    if (!sel || sel.dataset.enhanced) { return; }
    if (sel.classList.contains('no-enhance')) { return; }
    sel.dataset.enhanced = '1';

    var wrap = document.createElement('div');
    wrap.className = 'sel-wrap';
    sel.parentNode.insertBefore(wrap, sel);
    wrap.appendChild(sel);
    sel.classList.add('sel-native-hidden');

    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'sel-pick';
    var txt = document.createElement('span');
    var arrow = document.createElement('em');
    arrow.textContent = '▾';
    btn.appendChild(txt);
    btn.appendChild(arrow);
    wrap.appendChild(btn);

    function sync() {
      var opt = sel.options[sel.selectedIndex];
      txt.textContent = opt ? opt.textContent : '';
      // 原生 select 被 hidden 时（如「延迟时间」只在 delay 模式下出现），按钮一并藏
      btn.hidden = !!sel.hidden;
      wrap.hidden = !!sel.hidden;
    }

    // 程序化回填：fillSettings 等地方直接 sel.value = 'ai_answer' 不触发 change，
    // 按钮文案会一直停在初始第一项（表现就是重启后设置显示回默认）。
    // 拦截实例上的 value / selectedIndex 赋值，调完原生 setter 后立刻同步显示。
    var selProto = window.HTMLSelectElement && HTMLSelectElement.prototype;
    ['value', 'selectedIndex'].forEach(function (prop) {
      var desc = (selProto && Object.getOwnPropertyDescriptor(selProto, prop))
        || Object.getOwnPropertyDescriptor(sel, prop);
      if (!desc || !desc.get || !desc.set) { return; }
      try {
        Object.defineProperty(sel, prop, {
          configurable: true,
          enumerable: desc.enumerable,
          get: function () { return desc.get.call(sel); },
          set: function (v) { desc.set.call(sel, v); sync(); }
        });
      } catch (e) { /* 老内核不支持实例覆盖时退回 change/MutationObserver 同步 */ }
    });

    btn.addEventListener('click', function () { openSheet(sel, sync); });
    sel.addEventListener('change', sync);
    // 动态填充 option、切换 hidden 都要跟着更新按钮文案
    if (window.MutationObserver) {
      var mo = new MutationObserver(sync);
      mo.observe(sel, { childList: true, attributes: true, attributeFilter: ['hidden'] });
    }
    sync();
  }

  function enhanceAll() {
    var all = document.querySelectorAll('select');
    for (var i = 0; i < all.length; i++) { enhanceOne(all[i]); }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', enhanceAll);
  } else {
    enhanceAll();
  }
  window.HFUTEnhanceSelects = enhanceAll;
})();
