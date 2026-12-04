"""Tùy chọn cục bộ của giao diện (thay localStorage của bản web) bằng QSettings.

Chỉ lưu bản nháp / lựa chọn hiển thị. KHÔNG lưu API key, khóa phiên X-Runner-Key hay mật khẩu:
`set` từ chối các khóa có tên giống thông tin bí mật.
"""
import json

from PySide6.QtCore import QSettings

_FORBIDDEN = ("key", "token", "secret", "password", "otp")


class Prefs:
    def __init__(self):
        self._s = None

    @property
    def s(self):
        if self._s is None:
            self._s = QSettings("HANA MEDIA", "HanaMediaQt")
        return self._s

    @staticmethod
    def _check(name):
        low = name.lower()
        if any(word in low.replace("hana-", "") for word in _FORBIDDEN):
            raise ValueError(f"Không lưu thông tin bí mật vào tùy chọn giao diện: {name}")

    def get(self, name, default=""):
        value = self.s.value(name, default)
        return default if value is None else value

    def set(self, name, value):
        self._check(name)
        self.s.setValue(name, value)

    def get_json(self, name, default=None):
        try:
            value = json.loads(self.s.value(name, "") or "null")
        except (TypeError, ValueError):
            return default
        return default if value is None else value

    def set_json(self, name, value):
        self.set(name, json.dumps(value, ensure_ascii=False))

    def remove(self, name):
        self.s.remove(name)


prefs = Prefs()
