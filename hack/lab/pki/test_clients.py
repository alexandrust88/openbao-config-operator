"""Offline regressions for credential-safe lab transports."""
import http.server
import io
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('LAB_CONTEXT', 'kind-unit-test')
os.environ.setdefault('LAB_NAMESPACE', 'obco-lab')
os.environ.setdefault('LAB_CONNECTION', 'lab-openbao')
import bootstrap
from protocols import API


class ClientSafetyTests(unittest.TestCase):
    def api(self):
        with patch('protocols.lab.kubectl', return_value=json.dumps({'data': {'ca.crt': 'test-ca'}})), \
                patch('protocols.identity.read_secret', return_value={'token': 'test-token'}), \
                patch('protocols.ssl.create_default_context', return_value=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)):
            return API(8200)

    def test_redirect_does_not_forward_token(self):
        requests = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append((self.path, self.headers.get('X-Vault-Token')))
                self.send_response(302)
                self.send_header('Location', '/destination')
                self.end_headers()

            def log_message(self, *_args):
                pass

        with http.server.HTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                client = self.api()
                client.base = f'http://127.0.0.1:{server.server_port}/'
                with self.assertRaisesRegex(RuntimeError, 'refused an HTTP redirect'):
                    client.raw('source')
                self.assertEqual(requests, [('/source', 'test-token')])
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def test_api_error_is_closed_and_redacted(self):
        client = self.api()
        body = io.BytesIO(b'private-key-material')
        error = urllib.error.HTTPError('https://localhost', 403, 'private-key-material', {}, body)
        client.opener = Mock()
        client.opener.open.side_effect = error
        with self.assertRaisesRegex(RuntimeError, '^OpenBao PKI request failed with HTTP 403; response withheld$'):
            client.raw('test')
        self.assertTrue(body.closed)

    def test_nonce_probe_requires_header_and_sends_no_token(self):
        for headers, missing in [({'Replay-Nonce': 'nonce'}, False), ({}, True)]:
            with self.subTest(missing=missing):
                client = self.api()
                response = Mock()
                response.headers = headers
                client.opener = Mock()
                client.opener.open.return_value.__enter__ = Mock(return_value=response)
                client.opener.open.return_value.__exit__ = Mock(return_value=False)
                if missing:
                    with self.assertRaisesRegex(RuntimeError, 'Replay-Nonce header missing'):
                        client.require_acme_nonce('pki-acme')
                else:
                    client.require_acme_nonce('pki-acme')
                request = client.opener.open.call_args.args[0]
                self.assertEqual(request.method, 'HEAD')
                self.assertEqual(request.headers, {})

    def test_kubectl_errors_never_echo_secret_payloads(self):
        result = subprocess.CompletedProcess(['kubectl'], 1, stdout=b'private-key', stderr=b'private-key')
        with patch.object(bootstrap.subprocess, 'run', return_value=result) as execute:
            with self.assertRaisesRegex(RuntimeError, '^kubectl failed with exit status 1; command payload withheld$'):
                bootstrap.kubectl('apply', '-f', '-', data={'secret': 'private-key'})
        self.assertEqual(execute.call_args.kwargs['stderr'], subprocess.PIPE)
        self.assertEqual(execute.call_args.kwargs['stdout'], subprocess.PIPE)

    def test_kubectl_timeout_does_not_echo_command(self):
        with patch.object(bootstrap.subprocess, 'run', side_effect=subprocess.TimeoutExpired(['secret-command'], 360)):
            with self.assertRaisesRegex(RuntimeError, '^kubectl timed out; command payload withheld$'):
                bootstrap.kubectl('get', 'secret')

    def test_kubectl_success_preserves_response_bytes(self):
        with patch.object(bootstrap.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, b'payload', b'')):
            self.assertEqual(bootstrap.kubectl('get', 'configmap'), b'payload')


if __name__ == '__main__':
    unittest.main()
