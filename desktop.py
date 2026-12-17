"""HANA MEDIA dạng app Windows (điểm khởi động của HanaMedia.exe).

Mở bộ chạy (app.py) ở luồng nền và hiện giao diện PySide6 (thư mục hanaqt/). Đóng cửa sổ = tắt tool: dừng nhận tác vụ
mới, đóng mọi Chrome của tool.
Lần đầu chạy, tự chép dữ liệu cũ của bản mã nguồn (ví dụ D:\\Huy-Muse-Runner\\data) sang
%LOCALAPPDATA%\\HanaMedia\\data, gồm cả các hồ sơ Chrome đã đăng nhập.

Chạy thử chỉ bộ chạy, không có cửa sổ (CI kiểm tra khởi động): HanaMedia.exe --server-only (Ctrl+C để tắt).
"""
import os
import sys
import threading

from runner.paths import DISPLAY_NAME


def message(text, title=DISPLAY_NAME, question=False):
    """Hộp thông báo của Windows (bản .exe không có cửa sổ dòng lệnh để in lỗi)."""
    if sys.platform == "darwin":  # macOS: hộp thoại của hệ thống qua AppleScript
        try:
            import subprocess
            escape = lambda value: str(value).replace("\\", "\\\\").replace('"', '\\"')
            buttons = '{"Không", "Có"} default button "Có"' if question else '{"OK"} default button "OK"'
            result = subprocess.run(["osascript", "-e", f'display dialog "{escape(text)}" with title "{escape(title)}" '
                                     f"buttons {buttons}"], capture_output=True, text=True, timeout=600)
            return "Có" in result.stdout
        except Exception:
            print(text)
            return False
    try:
        import ctypes
        flags = 0x40 | (0x04 if question else 0x00) | 0x40000  # thông tin | Có/Không | luôn ở trên
        return ctypes.windll.user32.MessageBoxW(None, text, title, flags) == 6
    except Exception:
        print(text)
        return False


def self_check():
    """HanaMedia.exe --self-check <file>: nạp mọi thư viện cần để điều khiển Chrome và mở cửa sổ app, ghi kết quả ra file.
    Dùng sau khi đóng gói để bắt lỗi thiếu thư viện (chạy được giao diện nhưng không mở được Chrome)."""
    import traceback
    index = sys.argv.index("--self-check")
    output = sys.argv[index + 1] if len(sys.argv) > index + 1 else None
    try:
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service
        from selenium.webdriver.common.action_chains import ActionChains  # noqa: F401
        from selenium.webdriver.common.keys import Keys  # noqa: F401
        options = webdriver.ChromeOptions()
        options.add_argument("--headless=new")
        Service(log_output=None)
        from selenium.webdriver.common.selenium_manager import SeleniumManager
        manager = SeleniumManager()._get_binary()
        if not manager.exists():
            raise RuntimeError(f"Thiếu selenium-manager: {manager}")
        import openpyxl  # noqa: F401 — xuất Excel báo cáo phân tích ngược video
        import yt_dlp  # noqa: F401 — tải video gốc từ link
        import certifi  # bộ chứng chỉ dự phòng cho HTTPS (cập nhật app, thu hồi bản quyền)
        if not os.path.isfile(certifi.where()):
            raise RuntimeError("thiếu bộ chứng chỉ certifi")
        from runner.video_tools import ffmpeg, run
        if run([ffmpeg(), "-version"], 30).returncode != 0:  # nâng 4K / ghép video cần ffmpeg chạy được
            raise RuntimeError("ffmpeg không chạy được")
        from runner import license as licensing  # bản quyền: ký và kiểm tra key Ed25519 phải chạy được trong .exe
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        raw = Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                                          serialization.NoEncryption())
        public = licensing.public_from_private(raw)
        token = licensing.sign(raw, {"kid": licensing.key_id(public), "id": "self-check", "expires": "2099-12-31"})
        licensing.verify(token, {licensing.key_id(public): public})
        import tkinter  # noqa: F401  hộp chọn thư mục
        from PySide6.QtWidgets import QApplication  # noqa: F401  giao diện mặc định (PySide6)
        import hanaqt.app  # noqa: F401
        import hanaqt.pages.automation_panel  # noqa: F401
        import app  # noqa: F401
        import httpx  # noqa: F401
        import av  # noqa: F401
        import pydantic  # noqa: F401
        from runner import automation, characters, delta_updater, engine, gemini_web, mcp_server, muse, playwright_driver, schemas, semantic_memory, silero_vad, smart_download  # noqa: F401
        import playwright.async_api  # noqa: F401
        pw_drv = automation.ensure_playwright_driver()
        if not pw_drv or not automation.is_playwright_available():
            raise RuntimeError("Thiếu Playwright hoặc Playwright CLI driver trong bản đóng gói")
        pw_node, pw_cli = pw_drv
        if run([pw_node, pw_cli, "--version"], 30).returncode != 0:
            raise RuntimeError(f"Playwright driver không chạy được: {pw_node} {pw_cli}")
        result, code = "ok", 0
    except Exception:
        result, code = traceback.format_exc(), 1
    if output:
        from pathlib import Path
        Path(output).write_text(result, encoding="utf-8")
    else:
        print(result)
    return code


PICK_FLAGS = ("--pick-folder", "--pick-video", "--pick-plugin")  # phải khớp với app.main()


def _is_native_messaging_invocation(argv) -> bool:
    return "--native-messaging-host" in argv or any(
        str(arg).lower().startswith("chrome-extension://") for arg in argv[1:]
    )


def main(port=8765):
    if _is_native_messaging_invocation(sys.argv):
        from runner.automation.extension_host import run_stdio_native_host
        from runner.paths import data_root
        return run_stdio_native_host(data_root())
    if "--mcp-server" in sys.argv:
        from runner.mcp_server import run_stdio_mcp_server
        from runner.paths import data_root, load_dotenv
        load_dotenv()
        target_data = data_root()
        if "--data-dir" in sys.argv:
            idx = sys.argv.index("--data-dir")
            if idx + 1 < len(sys.argv):
                target_data = sys.argv[idx + 1]
        return run_stdio_mcp_server(target_data)
    if "--self-check" in sys.argv:
        return self_check()
    if any(flag in sys.argv for flag in PICK_FLAGS):  # hộp chọn thư mục / video / plugin (tiến trình riêng)
        import app
        return app.main()
    server_only = "--server-only" in sys.argv
    if not server_only:
        try:
            from hanaqt.app import run as run_qt
        except Exception as error:  # noqa: BLE001 - thiếu PySide6 / thư viện hệ thống
            hint = ("Chạy lại CAI_DAT_WINDOWS.cmd để cài đủ thư viện (PySide6, certifi, selenium)."
                    if not getattr(sys, "frozen", False) else "Cài lại bản mới nhất từ trang tải về.")
            message(f"Không mở được giao diện {DISPLAY_NAME}:\n{error}\n\n{hint}")
            return 1
    import app
    from runner.paths import data_root, frozen, import_old_data, load_dotenv, resource_root
    from runner.version import APP_VERSION

    load_dotenv()

    if frozen():
        source = import_old_data(data_root())
        if source:
            message(f"Đã chép dữ liệu cũ từ:\n{source}\n\nTài khoản, hàng đợi và các Chrome đã đăng nhập được giữ nguyên.\n"
                    f"Dữ liệu mới nằm ở:\n{data_root()}")
    try:
        server, engine, instance = app.start_runner(port)
    except RuntimeError as error:
        message(str(error))
        return 1
    except OSError:
        message("Không mở được bộ chạy. Kiểm tra quyền ghi thư mục dữ liệu:\n" + str(data_root()))
        return 1
    threading.Thread(target=server.serve_forever, daemon=True, name="http-server").start()
    title = f"{DISPLAY_NAME} {APP_VERSION}"
    try:
        if server_only:
            print(f"{title}: {server.origin} · dữ liệu {data_root()} · Ctrl+C để tắt")
            threading.Event().wait()
        else:
            icon = resource_root() / "hanaqt" / "assets" / "logo.png"
            run_qt(server.origin, title, str(icon) if icon.exists() else None)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        app.stop_runner(server, engine, instance, wait=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
