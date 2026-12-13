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

import base64
import hashlib
import hmac
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, BinaryIO

from ..paths import SOURCE_ROOT, frozen, resource_root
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


def clean_extension_id(extension_id: str) -> str:
    """Normalize and validate a 32-char Chrome Extension ID (`a`–`p`), accepting bare IDs or `chrome-extension://<id>/`."""
    ext_clean = str(extension_id or "").strip().lower()
    if ext_clean.startswith("chrome-extension://"):
        ext_clean = ext_clean[len("chrome-extension://"):]
    ext_clean = ext_clean.strip("/").strip()
    if len(ext_clean) != 32 or not all("a" <= ch <= "p" for ch in ext_clean):
        raise ValueError("Chrome Extension ID phải gồm đúng 32 ký tự chữ thường từ 'a' đến 'p'.")
    return ext_clean


def compute_extension_id_from_public_der(der_spki: bytes) -> str:
    """Compute Chrome's deterministic 32-char Extension ID (`crx_file::id_util`) from DER SubjectPublicKeyInfo."""
    digest = hashlib.sha256(der_spki).hexdigest()[:32]
    return "".join(chr(ord("a") + int(ch, 16)) for ch in digest)


def extension_bundle_dir() -> Path:
    """Return bundled read-only `extensions/hanamedia_assistant` template directory."""
    return (resource_root() / "extensions" / "hanamedia_assistant").resolve()


def prepare_user_extension_dir(store, data_dir: str | Path) -> dict[str, str]:
    """Export `hanamedia_assistant` into persistent `<data_dir>/chrome_extension/hanamedia_assistant` with a stable per-install public key."""
    src_dir = extension_bundle_dir()
    if not (src_dir / "manifest.json").is_file():
        raise FileNotFoundError(f"Không tìm thấy gói tiện ích mẫu tại: {src_dir}")

    target_dir = Path(data_dir).expanduser().resolve() / "chrome_extension" / "hanamedia_assistant"
    target_dir.mkdir(parents=True, exist_ok=True)
    for asset_name in ("background.js", "content.js"):
        src_file = src_dir / asset_name
        if src_file.is_file():
            shutil.copy2(src_file, target_dir / asset_name)

    pub_b64 = str(store.setting("automation_extension_pub_b64", "") or "").strip()
    der_spki = b""
    if pub_b64:
        try:
            der_spki = base64.b64decode(pub_b64, validate=True)
        except Exception:  # noqa: BLE001
            der_spki = b""
    if not der_spki:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        der_spki = priv.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        del priv
        pub_b64 = base64.b64encode(der_spki).decode("ascii")
        store.save_setting("automation_extension_pub_b64", pub_b64)

    derived_id = compute_extension_id_from_public_der(der_spki)
    manifest_data = json.loads((src_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest_data["key"] = pub_b64
    (target_dir / "manifest.json").write_text(
        json.dumps(manifest_data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return {
        "extension_dir": str(target_dir),
        "derived_extension_id": derived_id,
    }


def generate_native_host_manifest(
    host_executable_path: str | Path,
    extension_id: str,
    *,
    extra_extension_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Generate Chrome Native Messaging Host registration manifest for explicit user opt-in installation."""
    ext_clean = clean_extension_id(extension_id)
    origins = [f"chrome-extension://{ext_clean}/"]
    for extra in extra_extension_ids or []:
        if not extra:
            continue
        extra_clean = clean_extension_id(extra)
        uri = f"chrome-extension://{extra_clean}/"
        if uri not in origins:
            origins.append(uri)
    return {
        "name": NATIVE_HOST_NAME,
        "description": "HanaMedia Hybrid Automation Native Messaging Host v2.0",
        "path": str(Path(host_executable_path).expanduser().resolve()),
        "type": "stdio",
        "allowed_origins": origins,
    }


def _native_host_executable_for_manifest(host_dir: Path) -> Path:
    """Resolve executable path for Chrome Native Messaging manifest without console popup in frozen builds."""
    if frozen():
        return Path(sys.executable).resolve()
    desktop_py = (SOURCE_ROOT / "desktop.py").resolve()
    if os.name == "nt":
        wrapper = host_dir / "hanamedia_native_host.cmd"
        wrapper.write_text(
            f'@echo off\r\n"{sys.executable}" "{desktop_py}" --native-messaging-host %*\r\n',
            encoding="utf-8",
        )
        return wrapper
    wrapper = host_dir / "hanamedia_native_host.sh"
    wrapper.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "{desktop_py}" --native-messaging-host "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return wrapper


def install_native_messaging_host(
    store,
    data_dir: str | Path,
    extension_id: str = "",
    *,
    skip_os_registration: bool = False,
) -> dict[str, Any]:
    """Prepare unpacked extension folder, write Native Messaging Host manifest, and register with Chrome/Edge/Brave."""
    base_dir = Path(data_dir).expanduser().resolve()
    prep = prepare_user_extension_dir(store, base_dir)
    derived_id = prep["derived_extension_id"]
    chosen_id = clean_extension_id(extension_id) if str(extension_id or "").strip() else derived_id

    host_dir = base_dir / "native_host"
    host_dir.mkdir(parents=True, exist_ok=True)
    host_exec = _native_host_executable_for_manifest(host_dir)
    manifest = generate_native_host_manifest(
        host_exec,
        chosen_id,
        extra_extension_ids=[derived_id] if derived_id != chosen_id else None,
    )
    manifest_path = host_dir / f"{NATIVE_HOST_NAME}.json"
    manifest_json = json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
    manifest_path.write_text(manifest_json, encoding="utf-8")

    registered_targets: list[str] = []
    if not skip_os_registration:
        if os.name == "nt":
            import winreg

            reg_roots = (
                rf"Software\Google\Chrome\NativeMessagingHosts\{NATIVE_HOST_NAME}",
                rf"Software\Chromium\NativeMessagingHosts\{NATIVE_HOST_NAME}",
                rf"Software\Microsoft\Edge\NativeMessagingHosts\{NATIVE_HOST_NAME}",
                rf"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts\{NATIVE_HOST_NAME}",
            )
            for subkey in reg_roots:
                try:
                    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, subkey) as key:
                        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))
                    registered_targets.append(f"HKCU\\{subkey}")
                except OSError:
                    continue
        elif sys.platform == "darwin":
            app_sup = Path.home() / "Library" / "Application Support"
            for browser_sub in (
                "Google/Chrome/NativeMessagingHosts",
                "Chromium/NativeMessagingHosts",
                "BraveSoftware/Brave-Browser/NativeMessagingHosts",
                "Microsoft Edge/NativeMessagingHosts",
            ):
                dest_dir = app_sup / browser_sub
                if browser_sub.startswith("Google/Chrome") or dest_dir.parent.is_dir():
                    try:
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest_file = dest_dir / f"{NATIVE_HOST_NAME}.json"
                        dest_file.write_text(manifest_json, encoding="utf-8")
                        registered_targets.append(str(dest_file))
                    except OSError:
                        continue
        else:
            cfg_root = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
            for browser_sub in (
                "google-chrome/NativeMessagingHosts",
                "chromium/NativeMessagingHosts",
                "BraveSoftware/Brave-Browser/NativeMessagingHosts",
                "microsoft-edge/NativeMessagingHosts",
            ):
                dest_dir = cfg_root / browser_sub
                if browser_sub.startswith("google-chrome") or dest_dir.parent.is_dir():
                    try:
                        dest_dir.mkdir(parents=True, exist_ok=True)
                        dest_file = dest_dir / f"{NATIVE_HOST_NAME}.json"
                        dest_file.write_text(manifest_json, encoding="utf-8")
                        registered_targets.append(str(dest_file))
                    except OSError:
                        continue

    store.save_setting("automation_extension_id", chosen_id)
    store.save_setting("automation_extension_manifest", str(manifest_path))
    return {
        "ok": True,
        "extension_id": chosen_id,
        "derived_extension_id": derived_id,
        "extension_dir": prep["extension_dir"],
        "manifest_path": str(manifest_path),
        "host_path": str(host_exec),
        "registered_targets": registered_targets,
    }


def open_extension_folder(
    store,
    data_dir: str | Path,
    *,
    launch_file_manager: bool = True,
    skip_os_registration: bool = False,
) -> dict[str, Any]:
    """Ensure extension & Native Host are installed, then reveal `<data_dir>/chrome_extension/hanamedia_assistant`."""
    existing_id = str(store.setting("automation_extension_id", "") or "").strip()
    info = install_native_messaging_host(
        store,
        data_dir,
        existing_id,
        skip_os_registration=skip_os_registration,
    )
    folder = info["extension_dir"]
    opened = False
    if launch_file_manager:
        try:
            if os.name == "nt" and hasattr(os, "startfile"):
                os.startfile(folder)  # type: ignore[attr-defined]
                opened = True
            elif sys.platform == "darwin":
                subprocess.Popen(["open", folder])
                opened = True
            elif os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
                opener = shutil.which("xdg-open")
                if opener:
                    subprocess.Popen([opener, folder])
                    opened = True
        except OSError:
            opened = False
    return {**info, "opened_in_explorer": opened}


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return bytes(buf)
        buf.extend(chunk)
    return bytes(buf)


class ExtensionEngine(BrowserAutomationEngine):
    """Optional `BrowserAutomationEngine` backed by user-installed HanaMedia Chrome Extension."""

    engine_id = "extension"

    def __init__(
        self,
        transport_in: BinaryIO | None = None,
        transport_out: BinaryIO | None = None,
        *,
        store=None,
        data_dir: str | Path | None = None,
    ):
        self._store = store
        self._data_dir = Path(data_dir).expanduser().resolve() if data_dir else None
        self._in = transport_in
        self._out = transport_out
        self._client_sock: socket.socket | None = None
        self._bridge_srv: socket.socket | None = None
        self._bridge_thread: threading.Thread | None = None
        self._bridge_token = ""
        self._bridge_port = 0
        self._bridge_stop = threading.Event()
        self._lock = threading.RLock()
        self._connected = transport_in is not None and transport_out is not None

        if self._store is not None and self._data_dir is not None and self.is_registered():
            self.ensure_bridge_started(self._data_dir)

    def is_registered(self) -> bool:
        if self._store is None:
            return False
        ext_id = str(self._store.setting("automation_extension_id", "") or "").strip()
        manifest_p = str(self._store.setting("automation_extension_manifest", "") or "").strip()
        if not ext_id:
            return False
        return bool(manifest_p and Path(manifest_p).is_file())

    def ensure_bridge_started(self, data_dir: str | Path | None = None) -> int:
        """Start local `127.0.0.1` authenticated IPC bridge so Chrome's stdio Native Host connects into this process."""
        with self._lock:
            if self._bridge_srv is not None and self._bridge_port > 0:
                return self._bridge_port
            base_dir = Path(data_dir or self._data_dir or ".").expanduser().resolve()
            self._data_dir = base_dir
            host_dir = base_dir / "native_host"
            host_dir.mkdir(parents=True, exist_ok=True)
            self._bridge_token = secrets.token_hex(32)
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0))
            srv.listen(4)
            srv.settimeout(1.0)
            self._bridge_srv = srv
            self._bridge_port = int(srv.getsockname()[1])
            self._bridge_stop.clear()

            ep_file = host_dir / "bridge_endpoint.json"
            ep_file.write_text(
                json.dumps(
                    {
                        "host": "127.0.0.1",
                        "port": self._bridge_port,
                        "token": self._bridge_token,
                        "pid": os.getpid(),
                    }
                ),
                encoding="utf-8",
            )
            if os.name != "nt":
                try:
                    ep_file.chmod(0o600)
                except OSError:
                    pass

            self._bridge_thread = threading.Thread(
                target=self._bridge_accept_loop,
                name="hanamedia-ext-native-bridge",
                daemon=True,
            )
            self._bridge_thread.start()
            return self._bridge_port

    def _bridge_accept_loop(self) -> None:
        while not self._bridge_stop.is_set():
            srv = self._bridge_srv
            if srv is None:
                break
            try:
                conn, _addr = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            try:
                conn.settimeout(5.0)
                supplied = _recv_exact(conn, 64).decode("ascii", errors="ignore")
                if len(supplied) != 64 or not hmac.compare_digest(supplied, self._bridge_token):
                    conn.close()
                    continue
                conn.sendall(b"OK\n")
                conn.settimeout(15.0)
                rfile = conn.makefile("rb")
                wfile = conn.makefile("wb")
                self.attach_streams(rfile, wfile, sock=conn)
                if self._data_dir is not None:
                    hb_file = self._data_dir / "native_host" / "last_heartbeat.json"
                    try:
                        hb_file.write_text(json.dumps({"connected": True, "ts": time.time()}), encoding="utf-8")
                    except OSError:
                        pass
            except OSError:
                try:
                    conn.close()
                except OSError:
                    pass

    def attach_streams(self, transport_in: BinaryIO, transport_out: BinaryIO, *, sock: socket.socket | None = None) -> None:
        with self._lock:
            old_sock = self._client_sock
            if old_sock is not None and old_sock is not sock:
                try:
                    old_sock.close()
                except OSError:
                    pass
            self._client_sock = sock
            self._in = transport_in
            self._out = transport_out
            self._connected = True

    def is_connected(self) -> bool:
        return bool(self._connected and self._in is not None and self._out is not None)

    def _mark_disconnected(self) -> None:
        self._connected = False
        sock, self._client_sock = self._client_sock, None
        self._in = None
        self._out = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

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
            try:
                assert self._out is not None and self._in is not None  # nosec B101
                self._out.write(frame)
                self._out.flush()
                resp = None
                for _ in range(4):
                    candidate = NativeMessagingProtocol.decode_frame(self._in)
                    if candidate is None:
                        resp = None
                        break
                    if not candidate.get("request_id") or candidate.get("request_id") == req_id:
                        resp = candidate
                        break
            except OSError:
                self._mark_disconnected()
                return {"ok": False, "error": "Kết nối Native Messaging tới Chrome bị ngắt."}
            if resp is None:
                self._mark_disconnected()
                return {"ok": False, "error": "Extension đóng kết nối Native Messaging."}
            return resp

    def initialize(self) -> dict[str, Any]:
        return {
            "ok": self.is_connected(),
            "engine": self.engine_id,
            "connected": self.is_connected(),
            "registered": self.is_registered(),
        }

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
            return {"ok": False, "engine": self.engine_id, "connected": False, "registered": self.is_registered()}
        pong = self._rpc("ping")
        return {
            "ok": bool(pong.get("ok")),
            "engine": self.engine_id,
            "connected": bool(pong.get("ok")),
            "registered": self.is_registered(),
        }

    def close(self) -> None:
        self._bridge_stop.set()
        with self._lock:
            self._mark_disconnected()
            srv, self._bridge_srv = self._bridge_srv, None
            self._bridge_port = 0
            if srv is not None:
                try:
                    srv.close()
                except OSError:
                    pass
            if self._data_dir is not None:
                ep_file = self._data_dir / "native_host" / "bridge_endpoint.json"
                ep_file.unlink(missing_ok=True)
        thread = self._bridge_thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=2.0)


def _connect_to_app_bridge(data_dir: Path) -> socket.socket | None:
    ep_file = data_dir / "native_host" / "bridge_endpoint.json"
    if not ep_file.is_file():
        return None
    try:
        meta = json.loads(ep_file.read_text(encoding="utf-8"))
        port = int(meta.get("port") or 0)
        token = str(meta.get("token") or "")
        if port <= 0 or len(token) != 64:
            return None
        sock = socket.create_connection(("127.0.0.1", port), timeout=3.0)
        sock.sendall(token.encode("ascii"))
        ack = sock.recv(3)
        if ack != b"OK\n":
            sock.close()
            return None
        sock.settimeout(None)
        return sock
    except Exception:  # noqa: BLE001
        return None


def run_stdio_native_host(
    data_dir: str | Path,
    *,
    stdin_stream: BinaryIO | None = None,
    stdout_stream: BinaryIO | None = None,
) -> int:
    """Entrypoint executed when Chrome launches HanaMedia as a Native Messaging Host (`chrome-extension://...`)."""
    base_dir = Path(data_dir).expanduser().resolve()
    if os.name == "nt" and stdin_stream is None and stdout_stream is None:
        try:
            import msvcrt

            if sys.stdin is not None:
                msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
            if sys.stdout is not None:
                msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
        except Exception:  # noqa: BLE001
            pass

    in_s = stdin_stream if stdin_stream is not None else (sys.stdin.buffer if sys.stdin is not None else None)
    out_s = stdout_stream if stdout_stream is not None else (sys.stdout.buffer if sys.stdout is not None else None)
    if in_s is None or out_s is None:
        return 1

    sock = _connect_to_app_bridge(base_dir)
    if sock is not None:
        sock_r = sock.makefile("rb")
        sock_w = sock.makefile("wb")
        done = threading.Event()

        def _app_to_chrome() -> None:
            try:
                while not done.is_set():
                    msg = NativeMessagingProtocol.decode_frame(sock_r)
                    if msg is None:
                        break
                    raw = NativeMessagingProtocol.encode_frame(
                        {k: v for k, v in msg.items() if k != "protocol"}
                    )
                    out_s.write(raw)
                    out_s.flush()
            except Exception:  # noqa: BLE001
                pass
            finally:
                done.set()

        t_down = threading.Thread(target=_app_to_chrome, name="native-host-app-to-chrome", daemon=True)
        t_down.start()
        try:
            while not done.is_set():
                msg = NativeMessagingProtocol.decode_frame(in_s)
                if msg is None:
                    break
                raw = NativeMessagingProtocol.encode_frame(
                    {k: v for k, v in msg.items() if k != "protocol"}
                )
                sock_w.write(raw)
                sock_w.flush()
        except Exception:  # noqa: BLE001
            pass
        finally:
            done.set()
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
            t_down.join(timeout=1.5)
        return 0

    # Standalone fallback when Chrome opens before HanaMedia GUI starts
    try:
        while True:
            msg = NativeMessagingProtocol.decode_frame(in_s)
            if msg is None:
                break
            if msg.get("type") == "ping":
                reply = NativeMessagingProtocol.encode_frame({
                    "request_id": str(msg.get("request_id") or ""),
                    "type": "pong",
                    "ok": True,
                })
                out_s.write(reply)
                out_s.flush()
    except Exception:  # noqa: BLE001
        return 1
    return 0

