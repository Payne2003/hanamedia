"""Local Chrome proxy that authenticates to one configured HTTP proxy."""
import base64
import select
import socket
import socketserver
import threading
from urllib.parse import urlsplit


class ProxyBridge:
    def __init__(self, endpoint, username, password):
        parsed = urlsplit(endpoint)
        if parsed.scheme != 'http':
            raise ValueError('Proxy có tên đăng nhập cần dùng giao thức HTTP.')
        self.endpoint = (parsed.hostname, parsed.port)
        self.authorization = base64.b64encode((username + ':' + password).encode('utf-8')).decode('ascii')
        bridge = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                upstream = None
                try:
                    self.request.settimeout(20)
                    initial = b''
                    while b'\r\n\r\n' not in initial and len(initial) < 65536:
                        chunk = self.request.recv(4096)
                        if not chunk:
                            return
                        initial += chunk
                    if b'\r\n\r\n' not in initial:
                        return
                    header, rest = initial.split(b'\r\n\r\n', 1)
                    lines = header.split(b'\r\n')
                    if len(lines[0].split(b' ')) != 3:
                        return
                    lines = [line for index, line in enumerate(lines) if index == 0 or
                             not line.lower().startswith((b'proxy-authorization:', b'proxy-connection:'))]
                    lines.append(b'Proxy-Authorization: Basic ' + bridge.authorization.encode('ascii'))
                    lines.append(b'Proxy-Connection: keep-alive' if lines[0].startswith(b'CONNECT ') else b'Proxy-Connection: close')
                    upstream = socket.create_connection(bridge.endpoint, timeout=20)
                    upstream.sendall(b'\r\n'.join(lines) + b'\r\n\r\n' + rest)
                    self.request.settimeout(None)
                    upstream.settimeout(None)
                    while True:
                        readable, _, _ = select.select([self.request, upstream], [], [], 120)
                        if not readable:
                            return
                        for source in readable:
                            data = source.recv(65536)
                            if not data:
                                return
                            (upstream if source is self.request else self.request).sendall(data)
                except (OSError, ValueError):
                    return
                finally:
                    if upstream:
                        upstream.close()

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = False

        self.server = Server(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.chrome_url = 'http://127.0.0.1:' + str(self.server.server_address[1])

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
