"""tools/release.py 发布验收（附件核对 + jsDelivr version.json 回读断言）离线自测。"""
from __future__ import annotations

import base64
import importlib.util
import json
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location('release_script', ROOT / 'tools' / 'release.py')
rel = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(rel)


class TestReleaseVerify(unittest.TestCase):
    def test_verify_release_assets(self):
        expected = {'a.apk': 100, 'b.zip': 200, 'SHA256SUMS.txt': 40}
        good = {
            'assets': [
                {'name': 'a.apk', 'size': 100, 'state': 'uploaded'},
                {'name': 'b.zip', 'size': 200, 'state': 'uploaded'},
                {'name': 'SHA256SUMS.txt', 'size': 40, 'state': 'uploaded'},
            ]
        }
        self.assertEqual(rel.verify_release_assets(good, expected), [])

        missing = {'assets': good['assets'][:2]}
        self.assertTrue(any('缺少附件 SHA256SUMS.txt' in e
                            for e in rel.verify_release_assets(missing, expected)))

        starter = {'assets': [
            {'name': 'a.apk', 'size': 100, 'state': 'starter'},
            {'name': 'b.zip', 'size': 199, 'state': 'uploaded'},
            {'name': 'SHA256SUMS.txt', 'size': 40, 'state': 'uploaded'},
        ]}
        errs = rel.verify_release_assets(starter, expected)
        self.assertTrue(any('非 uploaded' in e for e in errs))
        self.assertTrue(any('大小不符' in e for e in errs))

        # 重复附件名与非数字/布尔 size 均不得漏报或抛异常
        dup = {'assets': [
            {'name': 'a.apk', 'size': 100, 'state': 'starter'},
            {'name': 'a.apk', 'size': 100, 'state': 'uploaded'},
        ]}
        dup_errs = rel.verify_release_assets(dup, {'a.apk': 100})
        self.assertTrue(any('重复' in e for e in dup_errs))
        self.assertTrue(any('starter' in e for e in dup_errs))
        bad_size = {'assets': [{'name': 'a.apk', 'size': 'abc', 'state': 'uploaded'}]}
        self.assertTrue(any('大小不符' in e for e in rel.verify_release_assets(bad_size, {'a.apk': 100})))
        bool_size = {'assets': [{'name': 'a.apk', 'size': True, 'state': 'uploaded'}]}
        self.assertTrue(any('大小不符' in e for e in rel.verify_release_assets(bool_size, {'a.apk': 1})))

    def test_verify_cdn_retries_until_new_version(self):
        calls = []
        seen_urls = []
        old = json.dumps({'version': '3.3.5', 'code': 69}).encode('utf-8')
        new = json.dumps({'version': '3.3.6', 'code': 70}).encode('utf-8')

        class _FakeResp:
            def __init__(self, body):
                self._b = body

            def read(self):
                return self._b

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def fake_open(req, timeout=0):
            seen_urls.append(req.full_url)
            calls.append(1)
            # 第一轮两个源都还是旧版本，第二轮才变成新版本（模拟 purge 后 CDN 生效延迟）
            body = old if len(calls) <= 2 else new
            return _FakeResp(body)

        with mock.patch.object(rel.urllib.request, 'urlopen', side_effect=fake_open):
            ok = rel.verify_cdn_version('3.3.6', code=70, timeout_sec=10,
                                        interval_sec=0.01, sleep_fn=lambda _s: None)
        self.assertTrue(ok)
        self.assertGreaterEqual(len(seen_urls), 4)
        self.assertTrue(any('@latest' in u for u in seen_urls))
        self.assertTrue(any('@main' in u for u in seen_urls))
        # 必须用与客户端一致的裸 URL，不带任何随机 query（防止绕过 CDN 缓存造成假通过）
        for u in seen_urls:
            self.assertIn('cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@', u)
            self.assertNotIn('?', u)

    def test_verify_cdn_requires_both_latest_and_main(self):
        """@latest 已新但 @main 仍旧时必须判失败（杀死只查 @latest 的突变）。"""
        def fake_fetch(url, timeout=15.0):
            if '@latest' in url:
                return {'version': '3.3.6', 'code': 70}, ''
            return {'version': '3.3.5', 'code': 69}, ''

        clock = {'t': 0.0}

        def fake_sleep(sec):
            clock['t'] += sec

        with mock.patch.object(rel, '_fetch_json_url', side_effect=fake_fetch), \
                mock.patch.object(rel.time, 'monotonic', side_effect=lambda: clock['t']):
            self.assertFalse(rel.verify_cdn_version('3.3.6', code=70, timeout_sec=5.0,
                                                    interval_sec=3.0, sleep_fn=fake_sleep))

    def test_verify_cdn_fails_on_stale_cache_or_bad_code_or_http_error(self):
        """每条失败用例都必须实际访问 @latest 与 @main 两条 URL，禁止 timeout_sec=0 造成恒假通过。"""
        stale = json.dumps({'version': '3.3.5', 'code': 69}).encode('utf-8')
        wrong_code = json.dumps({'version': '3.3.6', 'code': 69}).encode('utf-8')

        def run_case(payload=None, exc=None):
            seen = []
            clock = {'t': 0.0}

            class _R:
                def read(self_inner):
                    return payload or b''

                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, *a):
                    return False

            def _open(req, timeout=0):
                seen.append(req.full_url)
                if exc is not None:
                    raise exc
                return _R()

            def _sleep(sec):
                clock['t'] += sec

            with mock.patch.object(rel.urllib.request, 'urlopen', side_effect=_open), \
                    mock.patch.object(rel.time, 'monotonic', side_effect=lambda: clock['t']):
                ok = rel.verify_cdn_version('3.3.6', code=70, timeout_sec=2.0,
                                            interval_sec=5.0, sleep_fn=_sleep)
            self.assertFalse(ok)
            self.assertTrue(any('@latest' in u for u in seen), seen)
            self.assertTrue(any('@main' in u for u in seen), seen)

        run_case(payload=stale)
        run_case(payload=wrong_code)
        run_case(exc=urllib.error.HTTPError('https://x', 502, 'Bad Gateway', {}, None))

    def test_verify_cdn_refuses_to_skip_code_check_when_local_code_invalid(self):
        # 本地 versionCode 读不出/为 0 时绝不能退化成只比 version 字符串，且不发任何请求
        with mock.patch.object(rel, 'expected_version_code', return_value=0), \
                mock.patch.object(rel, '_fetch_json_url') as fetch_mock:
            self.assertFalse(rel.verify_cdn_version('3.3.6', code=None, timeout_sec=0))
            self.assertFalse(rel.verify_cdn_version('3.3.6', code=0, timeout_sec=0))
            self.assertFalse(rel.verify_cdn_version('3.3.6', code=True, timeout_sec=0))
            fetch_mock.assert_not_called()

    def test_verify_cdn_timeout_is_hard_cap(self):
        # 用非 15 整数倍的 timeout_sec（如 10.0）与残余 <1.0s 场景，真正杀死缺少 min(15, remain) 或 max(1.0) 越界突变
        clock = {'t': 1000.0}
        seen_timeouts = []

        def fake_fetch(url, timeout=15.0):
            seen_timeouts.append(timeout)
            clock['t'] += timeout
            return None, 'timeout'

        def fake_sleep(sec):
            clock['t'] += sec

        with mock.patch.object(rel, '_fetch_json_url', side_effect=fake_fetch), \
                mock.patch.object(rel.time, 'monotonic', side_effect=lambda: clock['t']):
            ok = rel.verify_cdn_version('3.3.6', code=70, timeout_sec=10.0,
                                        interval_sec=6.0, sleep_fn=fake_sleep)
        self.assertFalse(ok)
        self.assertLessEqual(clock['t'] - 1000.0, 10.0 + 1e-6)
        self.assertEqual(seen_timeouts, [10.0])

        # 首请求耗掉 9.7s，剩余 0.3s → 第二次请求 timeout 必须严格 <= 0.3s
        clock['t'] = 0.0
        seen2 = []

        def fake_fetch2(url, timeout=15.0):
            seen2.append(timeout)
            clock['t'] += (9.7 if len(seen2) == 1 else timeout)
            return None, 'slow'

        with mock.patch.object(rel, '_fetch_json_url', side_effect=fake_fetch2), \
                mock.patch.object(rel.time, 'monotonic', side_effect=lambda: clock['t']):
            ok2 = rel.verify_cdn_version('3.3.6', code=70, timeout_sec=10.0,
                                         interval_sec=6.0, sleep_fn=fake_sleep)
        self.assertFalse(ok2)
        self.assertLessEqual(clock['t'], 10.0 + 1e-6)
        self.assertEqual(len(seen2), 2)
        self.assertAlmostEqual(seen2[1], 0.3, places=5)

    def test_verify_cdn_deadline_recomputed_per_request(self):
        # 第一个请求耗尽预算后，第二个请求不得再拿首轮的旧剩余时间继续发
        clock = {'t': 0.0}
        timeouts = []

        def fake_fetch(url, timeout=15.0):
            timeouts.append(timeout)
            clock['t'] += min(timeout, 10.0)
            return None, 'slow'

        with mock.patch.object(rel, '_fetch_json_url', side_effect=fake_fetch), \
                mock.patch.object(rel.time, 'monotonic', side_effect=lambda: clock['t']):
            ok = rel.verify_cdn_version('3.3.6', code=70, timeout_sec=10.0, sleep_fn=lambda _s: None)
        self.assertFalse(ok)
        self.assertEqual(len(timeouts), 1)

    def test_expected_version_code_reads_gradle_single_source_of_truth(self):
        """expected_version_code 与 check_version_consistency 必须剔除注释、严格校验整数类型。"""
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'android' / 'app').mkdir(parents=True)
            (root / 'web').mkdir(parents=True)
            (root / 'android' / 'app' / 'build.gradle').write_text(
                "// old versionCode 69\n/* versionName '3.3.5' */\nversionCode 71\nversionName '3.3.7'\n",
                encoding='utf-8',
            )
            (root / 'web' / 'version.json').write_text(
                json.dumps({'version': '3.3.7', 'code': 70}), encoding='utf-8'
            )
            with mock.patch.object(rel, 'HERE', root):
                self.assertEqual(rel.version(), '3.3.7')
                self.assertEqual(rel.expected_version_code(), 71)
                self.assertTrue(any('versionCode 不一致' in e for e in rel.check_version_consistency()))

                (root / 'web' / 'version.json').write_text(
                    json.dumps({'version': '3.3.6', 'code': 71}), encoding='utf-8'
                )
                self.assertTrue(any('版本号不一致' in e for e in rel.check_version_consistency()))

                # bool / float code 必须拦截
                (root / 'web' / 'version.json').write_text(
                    json.dumps({'version': '3.3.7', 'code': 71.9}), encoding='utf-8'
                )
                self.assertTrue(rel.check_version_consistency())
                (root / 'web' / 'version.json').write_text(
                    json.dumps({'version': '3.3.7', 'code': True}), encoding='utf-8'
                )
                self.assertTrue(rel.check_version_consistency())

                # 四项完全对齐才放行
                (root / 'web' / 'version.json').write_text(
                    json.dumps({'version': '3.3.7', 'code': 71}), encoding='utf-8'
                )
                self.assertEqual(rel.check_version_consistency(), [])

    def test_main_fail_fast_and_exit_codes(self):
        """覆盖：版本不一致(4)、--tag 错位(4)、--asset 重名(4)、git 未推(5)、上传失败不 purge(2)、--skip-cdn-verify 文案、CDN 失败(3)。"""
        import io
        import tempfile
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / 'android' / 'app' / 'build' / 'outputs' / 'apk' / 'release').mkdir(parents=True)
            (root / 'web').mkdir(parents=True)
            (root / 'docs').mkdir(parents=True)
            (root / 'android' / 'app' / 'build.gradle').write_text(
                "versionCode 71\nversionName '3.3.7'\n", encoding='utf-8'
            )
            (root / 'web' / 'version.json').write_text(
                json.dumps({'version': '3.3.6', 'code': 70}), encoding='utf-8'
            )
            apk = root / 'android' / 'app' / 'build' / 'outputs' / 'apk' / 'release' / 'app-release.apk'
            zp = root / 'HFUTone-3.3.7-win64.zip'
            apk.write_bytes(b'apk')
            zp.write_bytes(b'zip')
            with mock.patch.object(rel, 'HERE', root), \
                    mock.patch.object(rel, 'token', side_effect=AssertionError('不应提前读 token')), \
                    mock.patch.object(rel, 'call', side_effect=AssertionError('不应调 GitHub API')):
                with mock.patch.object(sys, 'argv', ['release.py', '--dry-run']):
                    self.assertEqual(rel.main(), 4)
                (root / 'web' / 'version.json').write_text(
                    json.dumps({'version': '3.3.7', 'code': 71}), encoding='utf-8'
                )
                with mock.patch.object(sys, 'argv', ['release.py', '--dry-run']):
                    self.assertEqual(rel.main(), 0)
                with mock.patch.object(sys, 'argv', ['release.py', '--dry-run', '--tag', 'v3.3.6']):
                    self.assertEqual(rel.main(), 4)
                with mock.patch.object(sys, 'argv', ['release.py', '--dry-run', '--asset', str(root / 'SHA256SUMS.txt')]):
                    self.assertEqual(rel.main(), 4)

            # 远端 git 检查失败 → 退出码 5 且不创建 release
            with mock.patch.object(rel, 'HERE', root), \
                    mock.patch.object(rel, 'token', return_value='tok'), \
                    mock.patch.object(rel, 'verify_git_release_state', return_value=['未推送']), \
                    mock.patch.object(rel, 'call', side_effect=AssertionError('未过 git 校验不得调 API')), \
                    mock.patch.object(sys, 'argv', ['release.py']):
                self.assertEqual(rel.main(), 5)

            # 上传失败 → 退出码 2 且绝不调用 purge()
            def fake_call(method, path, body=None, token_='', raw=None):
                if path.endswith('/releases/tags/v3.3.7'):
                    return {'id': 42, 'html_url': 'https://example/r'}
                if path.endswith('/assets'):
                    return []
                if path.endswith('/releases/42'):
                    return {'id': 42, 'html_url': 'https://example/r', 'assets': []}
                return {}

            with mock.patch.object(rel, 'HERE', root), \
                    mock.patch.object(rel, 'token', return_value='tok'), \
                    mock.patch.object(rel, 'verify_git_release_state', return_value=[]), \
                    mock.patch.object(rel, 'call', side_effect=fake_call), \
                    mock.patch.object(rel, 'upload_asset', side_effect=SystemExit('HTTP 422')), \
                    mock.patch.object(rel, 'purge', side_effect=AssertionError('上传失败不得 purge CDN')), \
                    mock.patch.object(sys, 'argv', ['release.py']):
                self.assertEqual(rel.main(), 2)

            # 正常上传后先校验附件再 purge；--skip-cdn-verify 文案不得宣称「CDN 已生效」
            events = []
            def ok_call(method, path, body=None, token_='', raw=None):
                events.append(f'{method}:{path}')
                if path.endswith('/releases/tags/v3.3.7'):
                    return {'id': 42, 'html_url': 'https://example/r'}
                if path.endswith('/assets'):
                    return []
                if path.endswith('/releases/42'):
                    sums_size = next(s for s in (events,) if True)
                    return {'id': 42, 'html_url': 'https://example/r', 'assets': [
                        {'name': 'HFUTone-3.3.7.apk', 'size': 3, 'state': 'uploaded'},
                        {'name': 'HFUTone-3.3.7-win64.zip', 'size': 3, 'state': 'uploaded'},
                        {'name': 'SHA256SUMS.txt', 'size': 167, 'state': 'uploaded'},
                    ]}
                return {}

            def ok_upload(rid, path, name, tok):
                events.append(f'upload:{name}')
                return {'state': 'uploaded', 'size': path.stat().st_size}

            buf = io.StringIO()
            with mock.patch.object(rel, 'HERE', root), \
                    mock.patch.object(rel, 'token', return_value='tok'), \
                    mock.patch.object(rel, 'verify_git_release_state', return_value=[]), \
                    mock.patch.object(rel, 'call', side_effect=ok_call), \
                    mock.patch.object(rel, 'upload_asset', side_effect=ok_upload), \
                    mock.patch.object(rel, 'verify_release_assets', return_value=[]), \
                    mock.patch.object(rel, 'purge', side_effect=lambda: events.append('purge')), \
                    mock.patch.object(sys, 'argv', ['release.py', '--skip-cdn-verify']), \
                    redirect_stdout(buf):
                self.assertEqual(rel.main(), 0)
            out_txt = buf.getvalue()
            self.assertNotIn('CDN version.json 已生效', out_txt)
            self.assertIn('已跳过 CDN', out_txt)
            self.assertLess(events.index('GET:/repos/SnowyFRX/HFUTone/releases/42'), events.index('purge'))

            # CDN 回读失败 → 退出码 3
            with mock.patch.object(rel, 'HERE', root), \
                    mock.patch.object(rel, 'token', return_value='tok'), \
                    mock.patch.object(rel, 'verify_git_release_state', return_value=[]), \
                    mock.patch.object(rel, 'call', side_effect=ok_call), \
                    mock.patch.object(rel, 'upload_asset', side_effect=ok_upload), \
                    mock.patch.object(rel, 'verify_release_assets', return_value=[]), \
                    mock.patch.object(rel, 'purge'), \
                    mock.patch.object(rel, 'verify_cdn_version', return_value=False), \
                    mock.patch.object(sys, 'argv', ['release.py']):
                self.assertEqual(rel.main(), 3)

    def test_upload_asset_checks_http_status_and_state(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'a.apk'
            p.write_bytes(b'hello')

            class _Out:
                def __init__(self, stdout, rc=0):
                    self.returncode = rc
                    self.stdout = stdout
                    self.stderr = ''

            with mock.patch.object(rel.subprocess, 'run',
                                   return_value=_Out('{"message":"Validation Failed"}\n422')):
                with self.assertRaises(SystemExit) as cm:
                    rel.upload_asset(1, p, 'a.apk', 'tok')
                self.assertIn('422', str(cm.exception))

            with mock.patch.object(rel.subprocess, 'run',
                                   return_value=_Out('{"state":"starter","size":5}\n201')):
                with self.assertRaises(SystemExit):
                    rel.upload_asset(1, p, 'a.apk', 'tok')

            with mock.patch.object(rel.subprocess, 'run',
                                   return_value=_Out('{"state":"uploaded","size":5}\n201')):
                got = rel.upload_asset(1, p, 'a.apk', 'tok')
                self.assertEqual(got['state'], 'uploaded')

    def test_fetch_json_curl_fallback_follows_redirects_and_handles_errors(self):
        """无 _ssl 回落 curl 时必须带 -L、向上取整正数超时、校验 200 并捕获 FileNotFoundError。"""
        seen_cmd = []
        seen_kw = {}

        class _Out:
            def __init__(self, stdout, rc=0):
                self.returncode = rc
                self.stdout = stdout
                self.stderr = ''

        def fake_run(cmd, **kw):
            seen_cmd.extend(cmd)
            seen_kw.update(kw)
            return _Out('{"version":"3.3.6","code":70}\n200')

        with mock.patch.object(
                rel.urllib.request, 'urlopen',
                side_effect=urllib.error.URLError('unknown url type: https')), \
                mock.patch.object(rel.subprocess, 'run', side_effect=fake_run):
            data, err = rel._fetch_json_url('https://cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json', 0.4)
        self.assertEqual(err, '')
        self.assertEqual(data, {'version': '3.3.6', 'code': 70})
        self.assertTrue(any(arg == '-L' or (arg.startswith('-') and 'L' in arg) for arg in seen_cmd))
        # 小数超时 0.4 必须向上取整为 >=1，绝不能变成 --max-time 0（禁用超时）
        idx = seen_cmd.index('--max-time')
        self.assertEqual(seen_cmd[idx + 1], '1')
        self.assertEqual(seen_kw.get('timeout'), 6)

        # HTTP 非 200 必须报错
        with mock.patch.object(
                rel.urllib.request, 'urlopen',
                side_effect=urllib.error.URLError('unknown url type: https')), \
                mock.patch.object(rel.subprocess, 'run', return_value=_Out('bad\n502')):
            d2, e2 = rel._fetch_json_url('https://cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json', 5.0)
            self.assertIsNone(d2)
            self.assertIn('502', e2)

        # 系统缺失 curl 不得抛裸异常
        with mock.patch.object(
                rel.urllib.request, 'urlopen',
                side_effect=urllib.error.URLError('unknown url type: https')), \
                mock.patch.object(rel.subprocess, 'run', side_effect=FileNotFoundError('curl')):
            d3, e3 = rel._fetch_json_url('https://cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@latest/web/version.json', 5.0)
            self.assertIsNone(d3)
            self.assertIn('curl', e3)

    def test_verify_backfill_state(self):
        """历史补传前必须校验远端 tag 存在且 tag 内 version.json 与 tag 版本一致。"""
        empty = type('R', (), {'returncode': 0, 'stdout': '', 'stderr': ''})()
        with mock.patch.object(rel.subprocess, 'run', return_value=empty):
            errs = rel.verify_backfill_state('v3.3.5', '3.3.5', tok='tok')
            self.assertTrue(any('不存在' in e for e in errs))

        tag_exists = type('R', (), {'returncode': 0, 'stdout': 'abc\trefs/tags/v3.3.5\n', 'stderr': ''})()
        good = {'content': base64.b64encode(json.dumps({'version': '3.3.5', 'code': 69}).encode()).decode()}
        with mock.patch.object(rel.subprocess, 'run', return_value=tag_exists), \
                mock.patch.object(rel, 'call', return_value=good):
            self.assertEqual(rel.verify_backfill_state('v3.3.5', '3.3.5', tok='tok'), [])

        bad = {'content': base64.b64encode(json.dumps({'version': '3.3.4', 'code': 68}).encode()).decode()}
        with mock.patch.object(rel.subprocess, 'run', return_value=tag_exists), \
                mock.patch.object(rel, 'call', return_value=bad):
            errs = rel.verify_backfill_state('v3.3.5', '3.3.5', tok='tok')
            self.assertTrue(any('不一致' in e for e in errs))

        with mock.patch.object(rel.subprocess, 'run', return_value=tag_exists), \
                mock.patch.object(rel, 'call', return_value={}):
            errs = rel.verify_backfill_state('v3.3.5', '3.3.5', tok='tok')
            self.assertTrue(any('content' in e for e in errs))

    def test_backfill_main_updates_existing_release_without_patch_purge_or_cdn(self):
        """--backfill 只更新已有 Release 附件：不改标题/正文/latest，不 purge，不回读 CDN。"""
        import io
        import tempfile
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            asset = root / 'HFUTone-3.3.5-win64.zip'
            asset.write_bytes(b'zip')
            events = []

            def fake_call(method, path, body=None, token_='', raw=None):
                events.append(f'{method}:{path}')
                if path.endswith('/releases/tags/v3.3.5'):
                    return {'id': 77, 'html_url': 'https://example/r77'}
                if path.endswith('/assets'):
                    return []
                if path.endswith('/releases/77'):
                    return {'id': 77, 'html_url': 'https://example/r77', 'assets': []}
                return {}

            def fake_upload(rid, path, name, tok):
                events.append(f'upload:{name}')
                return {'state': 'uploaded', 'size': path.stat().st_size}

            buf = io.StringIO()
            with mock.patch.object(rel, 'HERE', root), \
                    mock.patch.object(rel, 'token', return_value='tok'), \
                    mock.patch.object(rel, 'verify_backfill_state', return_value=[]), \
                    mock.patch.object(rel, 'verify_git_release_state',
                                      side_effect=AssertionError('backfill 不应走正常 git 校验')), \
                    mock.patch.object(rel, 'call', side_effect=fake_call), \
                    mock.patch.object(rel, 'upload_asset', side_effect=fake_upload), \
                    mock.patch.object(rel, 'verify_release_assets', return_value=[]), \
                    mock.patch.object(rel, 'purge', side_effect=AssertionError('backfill 不得 purge')), \
                    mock.patch.object(rel, 'verify_cdn_version', side_effect=AssertionError('backfill 不得回读 CDN')), \
                    mock.patch.object(sys, 'argv', ['release.py', '--backfill', '--tag', 'v3.3.5',
                                                    '--asset', str(asset)]), \
                    redirect_stdout(buf):
                self.assertEqual(rel.main(), 0)
            out = buf.getvalue()
            self.assertIn('历史版本补传完成', out)
            joined = ' '.join(events)
            self.assertNotIn('PATCH:', joined)
            self.assertNotIn('POST:/repos/SnowyFRX/HFUTone/releases', joined)
            self.assertIn('upload:HFUTone-3.3.5-win64.zip', events)
            self.assertIn('upload:SHA256SUMS.txt', events)

            # 参数校验：缺 --tag / 缺 --asset / 带 --replace 均返回 4
            with mock.patch.object(rel, 'HERE', root):
                for argv in (['release.py', '--backfill', '--asset', str(asset)],
                             ['release.py', '--backfill', '--tag', 'v3.3.5'],
                             ['release.py', '--backfill', '--tag', 'v3.3.5', '--asset', str(asset),
                              '--replace', 'v3.3.4']):
                    with mock.patch.object(sys, 'argv', argv), redirect_stdout(io.StringIO()):
                        self.assertEqual(rel.main(), 4)
                # dry-run 在读取 token 之前返回 0
                with mock.patch.object(sys, 'argv', ['release.py', '--backfill', '--tag', 'v3.3.5',
                                                     '--asset', str(asset), '--dry-run']), \
                        mock.patch.object(rel, 'token', side_effect=AssertionError('dry-run 不应读 token')), \
                        redirect_stdout(io.StringIO()):
                    self.assertEqual(rel.main(), 0)

            # 已有 tag 但无 Release 页面 → 返回 5，不新建
            with mock.patch.object(rel, 'HERE', root), \
                    mock.patch.object(rel, 'token', return_value='tok'), \
                    mock.patch.object(rel, 'verify_backfill_state', return_value=[]), \
                    mock.patch.object(rel, 'call', return_value=None), \
                    mock.patch.object(sys, 'argv', ['release.py', '--backfill', '--tag', 'v3.3.5',
                                                    '--asset', str(asset)]), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(rel.main(), 5)

    def test_cdn_urls_cover_latest_and_main(self):
        self.assertEqual(set(rel.CDN_CHECK_URLS), {'@latest', '@main'})
        for u in rel.CDN_CHECK_URLS.values():
            self.assertTrue(u.startswith('https://cdn.jsdelivr.net/gh/SnowyFRX/HFUTone@'))
            self.assertTrue(u.endswith('/web/version.json'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
