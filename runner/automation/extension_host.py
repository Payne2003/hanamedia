"""Chrome Extension Native Messaging Host & Optional `ExtensionEngine` (Section XXI).

Security Architecture:
- Standard Chrome Native Messaging binary framing: 4-byte little-endian unsigned length + UTF-8 JSON (max 1 MiB).
- Protocol version verification (`hanamedia.ext.v2`).
- Strict origin allowlist (`https://www.muse.ai`, `https://muse.ai`, `https://flow.google.com`).
- Strict message-type allowlist (`ping`, `pong`, `inspect_dom`, `discover_models`, `fill_prompt`,
  `click_selector`, `check_status`, `trigger_download`).
- Zero shell command execution, zero arbitrary JS `eval`, zero cookie extraction.
"""
from __future__ import annotations

import json
import struct
import threading
import uuid
from pathlib import Path
from typing import Any, BinaryIO

from .interfaces import (
    BrowserAutomationEngine,
    BrowserLaunchConfig,
    LocatorSpec,
    unsupported_capability,
)

PROTOCOL_VERSION = "hanamedia.ext.v2"
NATIVE_HOST_NAME = "com.hanamedia.automation_host"
MAX_FRAME_BYTES = 1024 * 1024  # 1 MiB Chrome Native Messaging ceiling

ALLOWED_EXTENSION_ORIGINS = frozenset({
    "https://www.muse.ai",
    "https://muse.ai",
    "https://flow.google.com",
})

ALLOWED_MESSAGE_TYPES = frozenset({
    "ping",
    "pong",
    "inspect_dom",
    "discover_models",
    "fill_prompt",
    "click_selector",
    "check_status",
    "trigger_download",
})


class NativeMessagingSecurityError(PermissionError):
    """Raised when a Native Messaging frame violates protocol, size, origin, or action policy."""


class NativeMessagingProtocol:
    """Reads and writes length-prefixed Chrome Native Messaging JSON frames with strict validation."""

    @staticmethod
    def encode_frame(message: dict[str, Any]) -> bytes:
        msg_type = str(message.get("type") or "")
        if msg_type and msg_type not in ALLOWED_MESSAGE_TYPES:
            raise NativeMessagingSecurityError(f"Disallowed Native Messaging command type: '{msg_type}'")
        envelope = {
            "protocol": PROTOCOL_VERSION,
            **message,
        }
        raw = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        if len(raw) > MAX_FRAME_BYTES:
            raise NativeMessagingSecurityError(f"Native Messaging frame exceeds 1 MiB ({len(raw)} bytes).")
        return struct.pack("<I", len(raw)) + raw

    @staticmethod
    def decode_frame(stream: BinaryIO) -> dict[str, Any] | None:
        header = stream.read(4)
        if not header:
            return None
        if len(header) < 4:
            raise NativeMessagingSecurityError("Truncated 4-byte Native Messaging length header.")
        (length,) = struct.unpack("<I", header)
        if length <= 0 or length > MAX_FRAME_BYTES:
            raise NativeMessagingSecurityError(f"Invalid Native Messaging payload size: {length}")
        body = stream.read(length)
        if len(body) != length:
            raise NativeMessagingSecurityError("Truncated Native Messaging JSON body.")
        payload = json.loads(body.decode("utf-8"))
        if not isinstance(payload, dict):
            raise NativeMessagingSecurityError("Native Messaging payload must be a JSON object.")
        if payload.get("protocol") != PROTOCOL_VERSION:
            raise NativeMessagingSecurityError(f"Unsupported extension protocol: {payload.get('protocol')!r}")
        origin = str(payload.get("origin") or "").strip().rstrip("/")
        if origin and origin not in ALLOWED_EXTENSION_ORIGINS:
            raise NativeMessagingSecurityError(f"Untrusted extension origin rejected: {origin!r}")
        msg_type = str(payload.get("type") or "")
        if msg_type and msg_type not in ALLOWED_MESSAGE_TYPES:
            raise NativeMessagingSecurityError(f"Disallowed incoming message type: {msg_type!r}")
        # Explicitly reject any suspicious shell/eval fields
        for forbidden_key in ("shell", "cmd", "exec", "eval", "cookies"):
            if forbidden_key in payload:
                raise NativeMessagingSecurityError(f"Forbidden key '{forbidden_key}' rejected by Native Host.")
        return payload


def generate_native_host_manifest(host_executable_path: str | Path, extension_id: str) -> dict[str, Any]:
    """Generate Chrome Native Messaging Host registration manifest for explicit user opt-in installation."""
    ext_clean = str(extension_id or "").strip().lower()
    if not ext_clean or len(ext_clean) != 32 or not ext_clean.isalpha():
        raise ValueError("Chrome Extension ID phải gồm đúng 32 ký tự chữ thường (a-p).")
    return {
        "name": NATIVE_HOST_NAME,
        "description": "HanaMedia Hybrid Automation Native Messaging Host v2.0",
        "path": str(Path(host_executable_path).expanduser().resolve()),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{ext_clean}/"],
    }


class ExtensionEngine(BrowserAutomationEngine):
    """Optional `BrowserAutomationEngine` backed by user-installed HanaMedia Chrome Extension."""

    engine_id = "extension"

    def __init__(self, transport_in: BinaryIO | None = None, transport_out: BinaryIO | None = None):
        self._in = transport_in
        self._out = transport_out
        self._lock = threading.RLock()
        self._connected = transport_in is not None and transport_out is not None

    def attach_streams(self, transport_in: BinaryIO, transport_out: BinaryIO) -> None:
        with self._lock:
            self._in = transport_in
            self._out = transport_out
            self._connected = True

    def is_connected(self) -> bool:
        return bool(self._connected and self._in is not None and self._out is not None)

    def _rpc(self, msg_type: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            if not self.is_connected():
                return {"ok": False, "error": "Chrome Extension Native Host chưa kết nối."}
            req_id = "ext_" + uuid.uuid4().hex[:12]
            frame = NativeMessagingProtocol.encode_frame({
                "request_id": req_id,
                "type": msg_type,
                "payload": payload or {},
            })
            self._out.write(frame)
            self._out.flush()
            resp = NativeMessagingProtocol.decode_frame(self._in)
            if resp is None:
                self._connected = False
                return {"ok": False, "error": "Extension đóng kết nối Native Messaging."}
            return resp

    def initialize(self) -> dict[str, Any]:
        return {"ok": self.is_connected(), "engine": self.engine_id, "connected": self.is_connected()}

    def launch_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        return self.connect_browser(config)

    def connect_browser(self, config: BrowserLaunchConfig) -> dict[str, Any]:
        if not self.is_connected():
            return {"ok": False, "engine": self.engine_id, "error": "Extension chưa được người dùng kết nối."}
        pong = self._rpc("ping")
        return {"ok": bool(pong.get("ok")), "engine": self.engine_id, **pong}

    def navigate(self, url: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        return unsupported_capability("navigate", "extension", "Extension chỉ làm việc trên tab Muse/Flow người dùng đang mở.")

    def find_element(self, locator: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        dom = self._rpc("inspect_dom")
        return {"ok": bool(dom.get("ok")), **dom}

    def click(self, target: LocatorSpec | dict[str, Any], *, timeout_ms: int | None = None) -> dict[str, Any]:
        spec = target if isinstance(target, LocatorSpec) else LocatorSpec.from_dict(target)
        return self._rpc("click_selector", {"selector": spec.value})

    def fill(self, target: LocatorSpec | dict[str, Any], value: str, *, clear: bool = True, timeout_ms: int | None = None) -> dict[str, Any]:
        return self._rpc("fill_prompt", {"prompt": value})

    def upload_files(self, target: LocatorSpec | dict[str, Any], files: list[str | Path], *, timeout_ms: int | None = None) -> dict[str, Any]:
        return unsupported_capability("upload_files", "extension", "Trình duyệt chặn Extension tự đọc đường dẫn file cục bộ.")

    def select_option(self, target: LocatorSpec | dict[str, Any], value: str, *, timeout_ms: int | None = None) -> dict[str, Any]:
        return unsupported_capability("select_option", "extension")

    def read_text(self, target: LocatorSpec | dict[str, Any] | None = None) -> str:
        dom = self._rpc("inspect_dom")
        return json.dumps(dom.get("controls") or [], ensure_ascii=False)

    def wait_for(self, condition: dict[str, Any], *, timeout_ms: int = 15_000) -> dict[str, Any]:
        return self._rpc("check_status")

    def evaluate_js(self, script: str, *args: Any) -> Any:
        # Arbitrary JS execution over Native Messaging is intentionally forbidden by security policy
        raise NativeMessagingSecurityError("ExtensionEngine forbids arbitrary evaluate_js() calls.")

    def screenshot(self, output_path: str | Path | None = None) -> bytes:
        return b""

    def download(self, trigger: LocatorSpec | dict[str, Any], output_path: str | Path, *, timeout_ms: int = 120_000) -> dict[str, Any]:
        spec = trigger if isinstance(trigger, LocatorSpec) else LocatorSpec.from_dict(trigger)
        return self._rpc("trigger_download", {"url": spec.value})

    def health_check(self) -> dict[str, Any]:
        if not self.is_connected():
            return {"ok": False, "engine": self.engine_id, "connected": False}
        pong = self._rpc("ping")
        return {"ok": bool(pong.get("ok")), "engine": self.engine_id, "connected": bool(pong.get("ok"))}

    def close(self) -> None:
        with self._lock:
            self._connected = False
            self._in = None
            self._out = None
