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
