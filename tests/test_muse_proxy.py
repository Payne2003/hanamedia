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


class PerAccountMuseProxyTests(unittest.TestCase):
    def test_engine_resolves_default_direct_profile_and_custom_proxies_independently(self):
        import json
        from runner.ai_api import KeyVault
        from runner.engine import Engine
        from runner.muse import MuseFailure
        from runner.proxy_profiles import ProxyError, ProxyProfiles
        from runner.store import Store

        with tempfile.TemporaryDirectory() as root:
            data = Path(root)
            store = Store(data / 'studio.sqlite3')
            vault = KeyVault(data)
            profiles = ProxyProfiles(store, vault)
            store.save_setting('muse_proxy', 'http://10.0.0.1:8080')
            pid = profiles.save({'name': 'SG Proxy', 'proxy': '10.0.0.2:8080:sguser:sg:pass'})

            store.add_account('default@example.com', '', 1000)
            store.add_account('direct@example.com', '', 1000)
            store.add_account('prof@example.com', '', 1000)
            store.add_account('custom@example.com', '', 1000)
            by_email = {a['email']: a['id'] for a in store.snapshot()['accounts']}

            store.configure_account(by_email['direct@example.com'], True, 1000, proxy_mode='direct')
            store.configure_account(by_email['prof@example.com'], True, 1000, proxy_mode='profile', proxy_profile_id=pid)
            store.configure_account(by_email['custom@example.com'], True, 1000, proxy_mode='custom', proxy_endpoint='http://10.0.0.3:9090')
            vault.save_account_proxy(by_email['custom@example.com'], {
                'endpoint': 'http://10.0.0.3:9090', 'username': 'alice', 'password': 'secret:pw'
            })

            # Deleting a proxy profile currently attached to an account must be blocked
            with self.assertRaises(ProxyError):
                profiles.delete(pid)

            eng = Engine(store, data)
            try:
                self.assertEqual(eng.proxy_for_account(by_email['default@example.com']), 'http://10.0.0.1:8080')
                self.assertEqual(eng.proxy_for_account(by_email['direct@example.com']), '')

                prof_url = eng.proxy_for_account(by_email['prof@example.com'])
                cust_url = eng.proxy_for_account(by_email['custom@example.com'])
                self.assertTrue(prof_url.startswith('http://127.0.0.1:'))
                self.assertTrue(cust_url.startswith('http://127.0.0.1:'))
                self.assertNotEqual(prof_url, cust_url)
                self.assertNotIn('secret:pw', cust_url)
                self.assertNotIn('sg:pass', prof_url)

                # Snapshot must never contain plaintext proxy passwords
                snap_json = json.dumps(store.snapshot())
                self.assertNotIn('secret:pw', snap_json)
                self.assertNotIn('sg:pass', snap_json)

                # Expired/revoked profile raises MuseFailure
                items = store.setting('proxy_profiles', [])
                items[0]['expires'] = 1.0
                store.save_setting('proxy_profiles', items)
                with self.assertRaises(MuseFailure):
                    eng.proxy_for_account(by_email['prof@example.com'])

                # Removing custom account cleans up bridge & KeyVault secret
                eng.remove_account(by_email['custom@example.com'])
                self.assertNotIn(by_email['custom@example.com'], eng.account_proxy_bridges)
                self.assertEqual(vault.account_proxy(by_email['custom@example.com']), {})
            finally:
                eng.shutdown()
                eng.close_browsers()
                self.assertEqual(eng.account_proxy_bridges, {})

    def test_http_api_updates_and_masks_per_account_proxy_and_resets_idle_browser(self):
        import json
        import threading
        import urllib.request
        import app as backend
        from runner import paths

        with tempfile.TemporaryDirectory() as root:
            srv_dir = Path(root) / 'srv'
            with patch.object(backend, 'DATA', srv_dir), patch.object(paths, 'data_root', return_value=srv_dir):
                server, engine, instance = backend.start_runner(0)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    def req(method, path, body=None):
                        headers = {'Origin': server.origin, 'X-Runner-Key': server.secret}
                        data = None
                        if body is not None:
                            data = json.dumps(body).encode('utf-8')
                            headers['Content-Type'] = 'application/json'
                        r = urllib.request.Request(server.origin + path, data=data, headers=headers, method=method)
                        with urllib.request.urlopen(r, timeout=5) as resp:
                            return json.loads(resp.read().decode('utf-8'))

                    req('POST', '/api/accounts', {'email': 'nick1@example.com', 'mailbox': '', 'budget': 5000})
                    acc = req('GET', '/api/state')['accounts'][0]
                    self.assertEqual(acc['proxy_mode'], 'default')

                    closed = []
                    class FakeBrowser:
                        def close(self):
                            closed.append(True)
                    engine.browsers[acc['id']] = FakeBrowser()

                    req('POST', '/api/accounts/update', {
                        'id': acc['id'], 'enabled': True, 'budget': 5000, 'threads': 1, 'chat_mode': 'auto',
                        'proxy_mode': 'custom', 'proxy_raw': '45.10.20.30:8080:myuser:super:secret'
                    })
                    self.assertEqual(len(closed), 1)
                    self.assertNotIn(acc['id'], engine.browsers)

                    state = req('GET', '/api/state')
                    raw_state = json.dumps(state)
                    self.assertNotIn('super:secret', raw_state)
                    updated = state['accounts'][0]
                    self.assertEqual(updated['proxy_mode'], 'custom')
                    self.assertEqual(updated['proxy_endpoint'], 'http://45.10.20.30:8080')
                    self.assertTrue(updated['proxy_auth'])
                    self.assertIn('45.10.20.30:8080', updated['proxy_label'])

                    # Updating budget without re-entering proxy_raw preserves existing custom proxy & secret
                    req('POST', '/api/accounts/update', {
                        'id': acc['id'], 'enabled': True, 'budget': 7500, 'threads': 2, 'chat_mode': 'main',
                        'proxy_mode': 'custom', 'proxy_raw': ''
                    })
                    cred = server.key_vault.account_proxy(acc['id'])
                    self.assertEqual(cred.get('password'), 'super:secret')

                    # Switching to direct clears KeyVault secret
                    req('POST', '/api/accounts/update', {
                        'id': acc['id'], 'enabled': True, 'budget': 7500, 'threads': 2, 'chat_mode': 'main',
                        'proxy_mode': 'direct'
                    })
                    self.assertEqual(server.key_vault.account_proxy(acc['id']), {})
                    self.assertEqual(req('GET', '/api/state')['accounts'][0]['proxy_label'], 'Trực tiếp')
                finally:
                    server.shutdown()
                    backend.stop_runner(server, engine, instance, wait=5)

    def test_bulk_proxy_http_assign_and_engine_pool_auto_rotation(self):
        import json
        import threading
        import urllib.request
        import app as backend
        from runner import paths

        with tempfile.TemporaryDirectory() as root:
            srv_dir = Path(root) / 'srv'
            with patch.object(backend, 'DATA', srv_dir), patch.object(paths, 'data_root', return_value=srv_dir):
                server, engine, instance = backend.start_runner(0)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    def req(method, path, body=None):
                        headers = {'Origin': server.origin, 'X-Runner-Key': server.secret}
                        data = None
                        if body is not None:
                            data = json.dumps(body).encode('utf-8')
                            headers['Content-Type'] = 'application/json'
                        r = urllib.request.Request(server.origin + path, data=data, headers=headers, method=method)
                        with urllib.request.urlopen(r, timeout=5) as resp:
                            return json.loads(resp.read().decode('utf-8'))

                    req('POST', '/api/accounts', {'email': 'a1@example.com', 'mailbox': '', 'budget': 5000})
                    req('POST', '/api/accounts', {'email': 'a2@example.com', 'mailbox': '', 'budget': 5000})
                    imp = req('POST', '/api/proxies/bulk-import', {
                        'text': '10.1.0.1:8080:u1:p1\n10.1.0.2:8080:u2:p2\n10.1.0.3:8080\n',
                        'prefix': 'VN',
                    })
                    self.assertEqual(imp['added_count'], 3)

                    # 1-1 assignment across 2 accounts
                    asgn = req('POST', '/api/proxies/assign-accounts', {'mode': 'profile', 'only_default': True})
                    self.assertEqual(asgn['updated'], 2)
                    accs = req('GET', '/api/state')['accounts']
                    self.assertEqual(accs[0]['proxy_mode'], 'profile')
                    self.assertEqual(accs[1]['proxy_mode'], 'profile')
                    self.assertNotEqual(accs[0]['proxy_profile_id'], accs[1]['proxy_profile_id'])

                    # Switch both to Proxy Pool auto-rotation
                    asgn_pool = req('POST', '/api/proxies/assign-accounts', {'mode': 'pool', 'only_default': False})
                    self.assertEqual(asgn_pool['updated'], 2)
                    a1_id, a2_id = accs[0]['id'], accs[1]['id']
                    p1_first = engine.proxy_for_account(a1_id)
                    p2_first = engine.proxy_for_account(a2_id)
                    self.assertTrue(p1_first and p2_first)
                    pid1 = engine.account_pool_proxy[a1_id]
                    pid2 = engine.account_pool_proxy[a2_id]
                    self.assertNotEqual(pid1, pid2)  # distinct proxies across concurrent accounts

                    # Rotating a1 after a network failure switches a1 to a different proxy without touching a2
                    self.assertTrue(engine.rotate_account_proxy(a1_id, 'timeout'))
                    engine.proxy_for_account(a1_id)
                    pid1_after = engine.account_pool_proxy[a1_id]
                    self.assertNotEqual(pid1_after, pid1)
                    self.assertEqual(engine.account_pool_proxy[a2_id], pid2)
                    st_after = req('GET', '/api/state')
                    lbl1 = next(a['proxy_label'] for a in st_after['accounts'] if a['id'] == a1_id)
                    self.assertTrue(lbl1.startswith('Tự xoay ·'))
                finally:
                    server.shutdown()
                    backend.stop_runner(server, engine, instance, wait=5)

    def test_bulk_proxy_list_edit_delete_and_dialog_display(self):
        import json
        import os
        import threading
        import time
        import urllib.request
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication, QMessageBox
        import app as backend
        from hanaqt.api import ApiClient
        from hanaqt.app import MainWindow
        from hanaqt.pages.accounts import BulkProxyDialog
        from runner import paths

        with tempfile.TemporaryDirectory() as root:
            srv_dir = Path(root) / 'srv'
            with patch.object(backend, 'DATA', srv_dir), patch.object(paths, 'data_root', return_value=srv_dir):
                server, engine, instance = backend.start_runner(0)
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    def req(method, path, body=None):
                        headers = {'Origin': server.origin, 'X-Runner-Key': server.secret}
                        data = None
                        if body is not None:
                            data = json.dumps(body).encode('utf-8')
                            headers['Content-Type'] = 'application/json'
                        r = urllib.request.Request(server.origin + path, data=data, headers=headers, method=method)
                        with urllib.request.urlopen(r, timeout=5) as resp:
                            return json.loads(resp.read().decode('utf-8'))

                    imp = req('POST', '/api/proxies/bulk-import', {
                        'text': '10.9.0.1:8080:u1:p1\n10.9.0.2:8080:u2:p2\n10.9.0.3:3128\n',
                        'prefix': 'PoolVN',
                    })
                    self.assertEqual(imp['added_count'], 3)

                    # Both /api/proxies and backward-compatible alias /api/proxy/profiles must list all 3 proxies
                    lst = req('GET', '/api/proxies')
                    lst_alias = req('GET', '/api/proxy/profiles')
                    self.assertEqual(len(lst['items']), 3)
                    self.assertEqual(len(lst_alias['items']), 3)

                    # Edit proxy name and endpoint
                    first_id = lst['items'][0]['id']
                    saved = req('POST', '/api/proxies/save', {
                        'id': first_id,
                        'name': 'PoolVN Da Sua',
                        'proxy': '10.9.0.99:8080:newu:newp',
                    })
                    self.assertTrue(saved['ok'])
                    lst2 = req('GET', '/api/proxies')['items']
                    edited = next(i for i in lst2 if i['id'] == first_id)
                    self.assertEqual(edited['name'], 'PoolVN Da Sua')
                    self.assertEqual(edited['endpoint'], 'http://10.9.0.99:8080')

                    # Verify BulkProxyDialog populates its table from live backend
                    qt_app = QApplication.instance() or QApplication([])
                    assert qt_app is not None
                    win = MainWindow(ApiClient(server.origin))
                    try:
                        acc_page = win.pages['accounts']
                        dlg = BulkProxyDialog(acc_page)
                        try:
                            deadline = time.time() + 5.0
                            while dlg.table.rowCount() < 3 and time.time() < deadline:
                                qt_app.processEvents()
                                time.sleep(0.05)
                            self.assertEqual(dlg.table.rowCount(), 3)
                            self.assertEqual(dlg.table.item(0, 0).text(), 'PoolVN Da Sua')
                            self.assertIn('Tổng 3 proxy', dlg.summary.text())
                        finally:
                            dlg.close()
                    finally:
                        win.timer.stop()
                        win.feature_timer.stop()
                        if hasattr(win, 'events'):
                            win.events.stop()
                        with patch.object(QMessageBox, 'question', return_value=QMessageBox.Yes):
                            win.close()
                        win.deleteLater()

                    # Delete one proxy then delete all remaining
                    d1 = req('POST', '/api/proxies/delete', {'id': first_id})
                    self.assertTrue(d1['ok'])
                    self.assertEqual(len(req('GET', '/api/proxies')['items']), 2)

                    da = req('POST', '/api/proxies/delete-all', {})
                    self.assertTrue(da['ok'])
                    self.assertEqual(da['deleted'], 2)
                    self.assertEqual(len(req('GET', '/api/proxies')['items']), 0)
                finally:
                    server.shutdown()
                    backend.stop_runner(server, engine, instance, wait=5)



