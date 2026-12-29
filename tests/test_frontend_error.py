"""tests/test_frontend_error.py —— 前端异常本地日志接口单测（脱敏 / 限流 / 轮转 / 本机校验）。"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path


def _mktmp(tag: str = 'fe') -> Path:
    p = Path(tempfile.mkdtemp(prefix=f'hfutone-{tag}-'))
    atexit.register(shutil.rmtree, p, True)
    return p


# 必须在 import yktcore / server 之前隔离配置目录，防止在仓库根 .config/ 生成文件
_BOOT_CFG = _mktmp('fe-boot')
os.environ['YKT_CONFIG_DIR'] = str(_BOOT_CFG)
os.environ['HFUTLIVE_HOME'] = str(_BOOT_CFG)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'web'))
sys.path.insert(0, str(ROOT / 'tools'))

import release_check                                   # noqa: E402
import server as sv                                  # noqa: E402
import yktcore as core                               # noqa: E402
from routes import system as system_routes           # noqa: E402


class TestFrontendErrorEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = _mktmp('frontend-log')
        cls.orig_cfg = core.CONFIG_DIR
        core.CONFIG_DIR = cls.tmp
        cls.srv = ThreadingHTTPServer(('127.0.0.1', 0), sv.Handler)
        cls.port = cls.srv.server_address[1]
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f'http://127.0.0.1:{cls.port}'

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        core.CONFIG_DIR = cls.orig_cfg

    def _post(self, path: str, payload, headers: dict | None = None) -> tuple[int, dict]:
        raw = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(self.base + path, data=raw, method='POST')
        req.add_header('Content-Type', 'application/json')
        req.add_header('Origin', self.base)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode('utf-8'))

    def test_writes_redacted_jsonl_to_logs_dir(self):
        # 故意构造含假凭据的消息、堆栈与 URL，验证落盘前全部脱敏
        fake_jwt = 'eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyIjoiZHVtbXkifQ.fakeSig12345'
        code, body = self._post(
            '/api/frontend/error',
            {
                'kind': 'error',
                'message': f'Boom sessionid=dummy_secret_value_1234567890 Bearer dummy_bearer_token_99 {fake_jwt}',
                'stack': 'Error at http://127.0.0.1:8765/?token=fake_tok_987654321&password=dummy_pwd_123',
                'source': 'http://127.0.0.1:8765/app.js?cookie=fake_cookie_value_12345',
                'line': 42,
                'col': 7,
                'href': 'http://127.0.0.1:8765/?apiKey=sample_key_abc123456',
                'extraSecret': 'must-be-dropped',
            },
            headers={'Cookie': 'sessionid=dummy_header_cookie_1234567890'},
        )
        self.assertEqual(code, 200)
        self.assertTrue(body.get('ok'))

        log_file = self.tmp / 'logs' / 'frontend.log'
        self.assertTrue(log_file.is_file(), '应写入 .config/logs/frontend.log')
        rows = [json.loads(ln) for ln in log_file.read_text('utf-8').splitlines() if ln.strip()]
        last = rows[-1]
        self.assertEqual(last['kind'], 'error')
        self.assertEqual(last['line'], 42)
        self.assertEqual(last['col'], 7)
        self.assertNotIn('extraSecret', last)

        dumped = json.dumps(last, ensure_ascii=False)
        for leak in (
            'dummy_secret_value_1234567890',
            'dummy_bearer_token_99',
            'fakeSig12345',
            'fake_tok_987654321',
            'dummy_pwd_123',
            'fake_cookie_value_12345',
            'sample_key_abc123456',
            'dummy_header_cookie_1234567890',
        ):
            self.assertNotIn(leak, dumped, f'敏感字段 {leak} 不应落盘')
        self.assertIn('[REDACTED]', dumped)

        # 确认落盘路径位于 release_check 隐私排除范围内
        hits = release_check.check_dir(self.tmp, quiet=True)
        self.assertTrue(any('frontend.log' in h for h in hits), 'frontend.log 必须被 release_check 拦住')

    def test_redacts_json_quoted_and_basic_auth_secrets(self):
        samples = [
            ('{"token": "dummy_json_tok_111", "ok": true}', 'dummy_json_tok_111'),
            ('sessionid="dummy_quoted_sid_222"', 'dummy_quoted_sid_222'),
            ("'password': 'dummy_single_pwd_333'", 'dummy_single_pwd_333'),
            ('cookie: "sid=dummy_cookie_444"', 'dummy_cookie_444'),
            (r'{\"apiKey\": \"dummy_escaped_key_555\"}', 'dummy_escaped_key_555'),
            ('Authorization: Basic dXNlcjpkdW1teV9wYXNzXzY2Ng==', 'dXNlcjpkdW1teV9wYXNzXzY2Ng=='),
            ('{"lessonToken": "dummy_ltok_777", "auth_token": "dummy_atok_888", "x-auth-token": "dummy_xhat_999", "tgc": "dummy_tgc_000"}', 'dummy_ltok_777'),
            ('{"auth_token": "dummy_atok_888"}', 'dummy_atok_888'),
            ('{"x-auth-token": "dummy_xhat_999"}', 'dummy_xhat_999'),
            ('{"tgc": "dummy_tgc_000"}', 'dummy_tgc_000'),
            ('{"token": "dummy_unclosed_secret_12345', 'dummy_unclosed_secret_12345'),
            ("{'password': 'dummy_unclosed_single_999", 'dummy_unclosed_single_999'),
            (r'{\"token\": \"dummy_escaped_unclosed_777', 'dummy_escaped_unclosed_777'),
            (r'{"password": "abc\"dummy_after_esc_666"}', 'dummy_after_esc_666'),
            ('错误token="dummy_cn_prefix_111"', 'dummy_cn_prefix_111'),
        ]
        for raw, secret in samples:
            out = system_routes.sanitize_frontend_text(raw, 500)
            self.assertNotIn(secret, out, f'未脱敏：{raw} -> {out}')
            self.assertIn('[REDACTED]', out, f'缺少脱敏标记：{raw} -> {out}')

        # 截断边界测试：先脱敏再截断，凭据跨 limit 边界时也不得泄露明文
        edge_tok = ('x' * 970) + ' {"token": "dummy_boundary_secret_9876543210"}'
        out_tok = system_routes.sanitize_frontend_text(edge_tok, 1000)
        self.assertNotIn('dummy_boundary_secret', out_tok)

        edge_jwt = ('x' * 955) + ' eyJhbGciOiJIUzI1NiJ9.eyJ1c2VyX2lkIjoxMjM0NTZ9.dummySig123456'
        out_jwt = system_routes.sanitize_frontend_text(edge_jwt, 1000)
        self.assertNotIn('eyJ1c2VyX2lk', out_jwt)

    def test_accepts_large_chinese_stack_and_rejects_oversized_payload(self):
        # 约 18 KB UTF-8 合法中文堆栈（>16 KB 且 <32 KB）应正常落盘
        cn_ok = {'kind': 'error', 'message': '中文异常' * 200, 'stack': '堆栈中文行\n' * 1000}
        code_ok, body_ok = self._post('/api/frontend/error', cn_ok)
        self.assertEqual(code_ok, 200)
        self.assertTrue(body_ok.get('ok'))

        big = {'kind': 'error', 'message': 'x' * (system_routes.FRONTEND_LOG_MAX_PAYLOAD_BYTES + 200)}
        code, body = self._post('/api/frontend/error', big)
        self.assertEqual(code, 413)
        self.assertFalse(body.get('ok'))

    def test_rejects_cross_site_and_non_loopback(self):
        code, _ = self._post('/api/frontend/error', {'kind': 'error', 'message': 'x'},
                             headers={'Origin': 'https://evil.example'})
        self.assertEqual(code, 403)

        class _FakeHandler:
            client_address = ('192.168.1.50', 55555)
            headers = {'Content-Length': '20'}
            resp = None

            def _json(self, obj, code=200):
                self.resp = (code, obj)

        fh = _FakeHandler()
        handled = system_routes.handle_post(fh, '/api/frontend/error', {'message': 'hi'}, sv=sv)
        self.assertTrue(handled)
        self.assertEqual(fh.resp[0], 403)

    def test_log_rotation_caps_file_size(self):
        rot_dir = _mktmp('fe-rot')
        prev = core.CONFIG_DIR
        core.CONFIG_DIR = rot_dir
        orig_limit = system_routes.FRONTEND_LOG_ROTATE_BYTES
        try:
            system_routes.FRONTEND_LOG_ROTATE_BYTES = 1024
            for i in range(12):
                system_routes.append_frontend_error({
                    'kind': 'error',
                    'message': f'burst-{i}-' + ('A' * 180),
                })
            cur = rot_dir / 'logs' / 'frontend.log'
            bak = rot_dir / 'logs' / 'frontend.log.1'
            self.assertTrue(cur.is_file())
            self.assertTrue(bak.is_file(), '超出上限后应轮转生成 frontend.log.1')
            self.assertLessEqual(cur.stat().st_size, 1024)
        finally:
            system_routes.FRONTEND_LOG_ROTATE_BYTES = orig_limit
            core.CONFIG_DIR = prev


if __name__ == '__main__':
    unittest.main()
