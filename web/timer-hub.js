/* 统一定时器调度 —— 后台暂停 / 断网跳过 / 按前缀批量停止。
 *
 * 背景：项目里散着 18 个 setInterval，每个都自己判断「切后台就暂停」
 * 「弹层关了就停」。这个模块把周期性任务收口：
 *
 *   TimerHub.every(name, ms, fn, {when, pauseHidden, pauseOffline})
 *       name          唯一名字，重复注册会先停掉旧的（幂等）
 *       when          () => boolean，返回 false 时这一轮跳过
 *       pauseHidden   默认 true：document.hidden 时跳过
 *       pauseOffline  默认 true：navigator.onLine === false 时跳过
 *
 *   TimerHub.stop(name)        停一个
 *   TimerHub.stopAll(prefix)   按前缀批量停（例如 'ykt.' / 'cx.'）
 *   TimerHub.list()            当前注册表（诊断用）
 *
 * 短时倒计时（验证码 60 秒之类）不要用它——那些需要精确计时，不该被
 * 后台暂停打断，继续用原生 setInterval。
 */
(function () {
  'use strict';

  var timers = {};

  function every(name, ms, fn, opts) {
    if (!name || typeof fn !== 'function') { return 0; }
    opts = opts || {};
    stop(name);
    var rec = { ms: ms, fn: fn, opts: opts };
    rec.id = setInterval(function () {
      if (opts.pauseHidden !== false && document.hidden) { return; }
      if (opts.pauseOffline !== false && navigator.onLine === false) { return; }
      if (opts.when && !opts.when()) { return; }
      try {
        fn();
      } catch (e) {
        if (window.console && console.warn) { console.warn('[timer]', name, e); }
      }
    }, ms);
    timers[name] = rec;
    return rec.id;
  }

  function stop(name) {
    var rec = timers[name];
    if (rec) {
      clearInterval(rec.id);
      delete timers[name];
    }
  }

  function stopAll(prefix) {
    Object.keys(timers).forEach(function (k) {
      if (!prefix || k.indexOf(prefix) === 0) { stop(k); }
    });
  }

  function list() {
    return Object.keys(timers).map(function (k) {
      return { name: k, ms: timers[k].ms };
    });
  }

  window.TimerHub = { every: every, stop: stop, stopAll: stopAll, list: list };
})();
