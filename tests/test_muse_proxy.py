import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runner.muse import MuseBrowser, validate_proxy


class MuseProxyTests(unittest.TestCase):
    def test_proxy_validation(self):
        for proxy in ('http://127.0.0.1:8080', 'socks5://proxy.example:1080', 'https://[::1]:443'):
            self.assertEqual(validate_proxy(proxy), proxy)
        self.assertEqual(validate_proxy(''), '')
        for proxy in ('http://user:pass@proxy:8080', 'http://proxy', 'http://proxy:99/path',
                      'http://proxy:1234?x=1', 'file:///tmp/file', 'http://proxy:99999'):
            with self.subTest(proxy=proxy), self.assertRaises(ValueError):
                validate_proxy(proxy)

    def test_chrome_receives_proxy_only_when_configured(self):
        with tempfile.TemporaryDirectory() as root, patch('selenium.webdriver.Chrome') as chrome:
            MuseBrowser(Path(root) / 'profile', Path(root) / 'downloads', False, proxy='socks5://127.0.0.1:1080')
            arguments = chrome.call_args.kwargs['options'].arguments
            self.assertIn('--proxy-server=socks5://127.0.0.1:1080', arguments)
            MuseBrowser(Path(root) / 'profile2', Path(root) / 'downloads', False)
            arguments = chrome.call_args.kwargs['options'].arguments
            self.assertFalse(any(argument.startswith('--proxy-server=') for argument in arguments))

class AuthenticatedProxyTests(unittest.TestCase):
    def test_chrome_proxy_tunnel_sends_credentials_only_to_upstream(self):
        import base64
        import socket
        import socketserver
        import threading
        from runner.proxy_bridge import ProxyBridge

        received = []
        class Upstream(socketserver.BaseRequestHandler):
            def handle(self):
                message = b''
                while b'\r\n\r\n' not in message:
                    message += self.request.recv(4096)
                received.append(message)
                self.request.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
                self.request.sendall(self.request.recv(4096))
        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        with Server(('127.0.0.1', 0), Upstream) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            bridge = ProxyBridge('http://127.0.0.1:%d' % server.server_address[1], 'sample-user', 'sample-password')
            try:
                port = int(bridge.chrome_url.rsplit(':', 1)[1])
                with socket.create_connection(('127.0.0.1', port), timeout=5) as client:
                    client.sendall(b'CONNECT muse.ai:443 HTTP/1.1\r\nHost: muse.ai:443\r\n\r\n')
                    self.assertIn(b'200', client.recv(1024))
                    client.sendall(b'tunnel-data')
                    self.assertEqual(client.recv(1024), b'tunnel-data')
                expected = base64.b64encode(b'sample-user:sample-password')
                self.assertIn(b'Proxy-Authorization: Basic ' + expected, received[0])
                self.assertNotIn('sample-user', bridge.chrome_url)
            finally:
                bridge.close()
                server.shutdown()
                thread.join()
