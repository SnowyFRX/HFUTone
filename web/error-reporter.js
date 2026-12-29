/* web/error-reporter.js —— 前端全局异常捕获与本地日志静默上报（兼容 Chromium 83）。
 *
 * 在所有业务脚本之前加载：
 *   1. 监听 window error（含资源加载错误捕获阶段）与 unhandledrejection；
 *   2. 维护 window.HFUTLiveBoot 兼容对象（version / errors / onError / report）；
 *   3. 防风暴去重（同指纹 30s 抑制）与滑动窗口节流（60s 最多 10 条、单页上限 50 条）；
 *   4. 上报前前端侧脱敏（不携带 cookie/token/Bearer/JWT），静默走 sendBeacon / fetch，
 *      不弹窗、不打扰用户，且忽略自身上报端点错误防死循环。
 */
(function (root) {
  'use strict';

  var ENDPOINT = '/api/frontend/error';
  var VERSION = '2026.11.16.7';
  var DEDUPE_MS = 30000;
  var RATE_WINDOW_MS = 60000;
  var RATE_MAX = 10;
  var SESSION_MAX = 50;

  var RE_KV_SECRET = /(\\?["']?)\b(cookie|set-cookie|sessionid|session_id|jsessionid|csrftoken|token|lessontoken|auth_token|x-auth-token|id_token|access_token|refresh_token|authorization|apikey|api_key|app_cookie|password|passwd|pwd|secret|ticket|tgc|vc3|_d|uf|fid|uid_token)\b\1\s*([=:])\s*(?:\\"(?:[^"\r\n]*?)(?:\\"|$)|"(?:\\.|[^"\\\r\n])*(?:"|$)|'(?:\\.|[^'\\\r\n])*(?:'|$)|[^\s&;,"'\r\n]+)/gi;
  var RE_AUTH_SCHEME = /\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}/gi;
  var RE_JWT = /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]*)?/g;

  function sanitizeText(val, maxLen) {
    var s = String(val == null ? '' : val);
    s = s.replace(/\r/g, ' ').replace(/\u0000/g, '');
    var preCap = maxLen * 4;
    if (preCap < 16384) preCap = 16384;
    if (s.length > preCap) {
      s = s.slice(0, preCap);
    }
    s = s.replace(RE_AUTH_SCHEME, '$1 [REDACTED]');
    s = s.replace(RE_JWT, '[REDACTED_JWT]');
    s = s.replace(RE_KV_SECRET, '$1$2$1$3[REDACTED]');
    if (s.length > maxLen) {
      s = s.slice(0, maxLen);
    }
    return s;
  }

  function createReporter(env) {
    var win = env && env.window ? env.window : root;
    var nav = env && env.navigator ? env.navigator : (win.navigator || {});
    var loc = env && env.location ? env.location : (win.location || { href: '' });
    var nowFn = (env && typeof env.now === 'function') ? env.now : function () { return Date.now(); };
    var fetchFn = (env && typeof env.fetch === 'function')
      ? env.fetch
      : (typeof win.fetch === 'function' ? function (u, opt) { return win.fetch(u, opt); } : null);

    var recentKeys = {};
    var sentTimes = [];
    var sessionSent = 0;

    var boot = {
      version: VERSION,
      errors: [],
      onError: null,
      report: report,
      sanitize: sanitizeText
    };

    function pruneState(now) {
      while (sentTimes.length && (now - sentTimes[0]) >= RATE_WINDOW_MS) {
        sentTimes.shift();
      }
      var keys = Object.keys(recentKeys);
      if (keys.length > 100) {
        for (var i = 0; i < keys.length; i++) {
          if ((now - recentKeys[keys[i]]) >= DEDUPE_MS) {
            delete recentKeys[keys[i]];
          }
        }
      }
    }

    function sendPayload(item) {
      var jsonStr = '';
      try {
        jsonStr = JSON.stringify(item);
      } catch (_) {
        return 'none';
      }
      try {
        if (nav && typeof nav.sendBeacon === 'function' && typeof win.Blob === 'function') {
          var blob = new win.Blob([jsonStr], { type: 'application/json' });
          if (nav.sendBeacon(ENDPOINT, blob)) {
            return 'beacon';
          }
        }
      } catch (_) {}
      try {
        if (fetchFn) {
          var p = fetchFn(ENDPOINT, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: jsonStr,
            keepalive: true
          });
          if (p && typeof p.catch === 'function') {
            p.catch(function () {});
          }
          return 'fetch';
        }
      } catch (_) {}
      return 'none';
    }

    function report(kind, detail) {
      detail = detail || {};
      var errObj = detail.error || detail.reason || null;
      var target = detail.target || null;
      var resource = target && (target.src || target.href) ? String(target.src || target.href) : '';

      var rawMsg = detail.message
        || (errObj && typeof errObj === 'object' && errObj.message)
        || (typeof errObj === 'string' ? errObj : '')
        || (resource ? ('资源加载失败：' + resource) : '未知错误');
      var rawStack = (errObj && typeof errObj === 'object' && errObj.stack) ? errObj.stack : (detail.stack || '');
      var rawSrc = detail.filename || detail.source || resource || '';

      // 防止自身上报失败触发递归风暴
      if (String(rawSrc).indexOf(ENDPOINT) !== -1
          || String(rawMsg).indexOf(ENDPOINT) !== -1
          || String(rawSrc).indexOf('/api/client_log') !== -1) {
        return false;
      }

      var lineNo = Number(detail.lineno || detail.line || 0) || 0;
      var colNo = Number(detail.colno || detail.col || 0) || 0;
      var now = nowFn();

      var item = {
        kind: sanitizeText(kind || 'error', 32) || 'error',
        message: sanitizeText(rawMsg, 1000),
        stack: sanitizeText(rawStack, 4000),
        source: sanitizeText(rawSrc, 500),
        line: lineNo,
        col: colNo,
        version: boot.version,
        href: sanitizeText(loc && loc.href ? loc.href : '', 500),
        at: new Date(now).toISOString()
      };

      var fp = item.kind + '|' + item.message + '|' + item.source + '|' + item.line + '|' + item.col;
      pruneState(now);
      if (recentKeys[fp] && (now - recentKeys[fp]) < DEDUPE_MS) {
        return false;
      }
      if (sessionSent >= SESSION_MAX || sentTimes.length >= RATE_MAX) {
        return false;
      }

      recentKeys[fp] = now;
      sentTimes.push(now);
      sessionSent += 1;

      boot.errors.push(item);
      if (boot.errors.length > 10) {
        boot.errors.shift();
      }

      sendPayload(item);
      if (typeof boot.onError === 'function') {
        try {
          boot.onError(item);
        } catch (_) {}
      }
      return true;
    }

    function attach() {
      if (win && typeof win.addEventListener === 'function') {
        win.addEventListener('error', function (e) {
          report('error', e);
        }, true);
        win.addEventListener('unhandledrejection', function (e) {
          report('unhandledrejection', e);
        });
      }
    }

    return {
      boot: boot,
      attach: attach,
      report: report,
      sanitizeText: sanitizeText
    };
  }

  var instance = createReporter({
    window: root,
    navigator: root.navigator,
    location: root.location
  });
  instance.attach();

  root.HFUTLiveBoot = instance.boot;
  root.HFUTErrorReporter = {
    ENDPOINT: ENDPOINT,
    createReporter: createReporter,
    sanitizeText: sanitizeText
  };
})(typeof window !== 'undefined' ? window : globalThis);
