# PyInstaller: đóng gói HANA MEDIA.
# - Windows: thư mục dist/HanaMedia (HanaMedia.exe + thư viện); dạng thư mục để khởi động nhanh, ít bị diệt virus báo nhầm.
# - macOS: dist/HanaMedia.app (đóng thành .dmg trong workflow).
import re
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

root = Path(SPECPATH).parent
mac = sys.platform == "darwin"
icon = root / "packaging" / ("hanamedia.icns" if mac else "hanamedia.ico")
version = re.search(r'APP_VERSION = "([^"]+)"', (root / "runner" / "version.py").read_text(encoding="utf-8")).group(1)

a = Analysis(
    [str(root / "desktop.py")],
    pathex=[str(root)],
    # hanaqt/assets: logo; selenium: gồm selenium-manager.exe để tự tải ChromeDriver khớp với Chrome trên máy.
    # imageio_ffmpeg: ffmpeg.exe để nâng độ phân giải và ghép video trên máy.
    datas=[(str(root / "hanaqt" / "assets"), "hanaqt/assets"), (str(root / "runner" / "prompt_library_data"), "runner/prompt_library_data"), (str(root / "extensions" / "hanamedia_assistant"), "extensions/hanamedia_assistant")] + collect_data_files("selenium") + collect_data_files("imageio_ffmpeg") + collect_data_files("certifi"),
    # Selenium nạp các phần con khi cần (lazy import) nên PyInstaller không tự thấy: gom hết để Chrome mở được trong bản .exe.
    # hanaqt: giao diện PySide6 mặc định. Không đặt tên "qtgui": ổ đĩa macOS không phân biệt hoa/thường nên trùng với
    # framework QtGui của Qt trong bản .app (lỗi "No module named 'qtgui.app'"). Liệt kê mô-đun theo thư mục, không dùng
    # collect_submodules (hàm này không thấy gói khi thư mục gốc chưa nằm trong sys.path).
    hiddenimports=["app", "folder_picker", "PySide6.QtMultimedia", "PySide6.QtSvg", "imageio_ffmpeg", "cryptography.hazmat.primitives.asymmetric.ed25519", "certifi", "openpyxl", "PIL", "httpx", "httpcore", "anyio", "h11", "sniffio", "av", "pydantic", "pydantic_core", "playwright", "playwright.async_api", "playwright.sync_api", "greenlet", "greenlet._greenlet", "pyee", "pyee.asyncio", "pyee.base", "runner.playwright_driver", "runner.smart_download", "runner.prompt_library", "runner.authz", "runner.branding", "runner.db_schema", "runner.ai_providers", "runner.image_assistant", "runner.schemas", "runner.semantic_memory", "runner.silero_vad", "runner.mcp_server", "runner.delta_updater", "runner.release_notes", "runner.niche_guides", "runner.style_remake", "runner.autopilot", "runner.muse_network", "runner.batch_image_store", "runner.batch_image_engine", "runner.muse_video_network", "runner.automation", "runner.skillcenter.v3"] + sorted("runner.automation." + p.stem for p in (root / "runner" / "automation").glob("*.py") if p.name != "__init__.py") + sorted("runner.skillcenter.v3." + p.stem for p in (root / "runner" / "skillcenter" / "v3").glob("*.py") if p.name != "__init__.py") + collect_submodules("httpx") + collect_submodules("httpcore") + collect_submodules("anyio") + collect_submodules("pydantic") + collect_submodules("selenium") + collect_submodules("yt_dlp") + ["hanaqt"] + sorted("hanaqt." + str(p.relative_to(root / "hanaqt").with_suffix("")).replace("/", ".").replace("\\", ".")
                       for p in (root / "hanaqt").rglob("*.py") if p.name != "__init__.py") + ["hanaqt.pages"],
    # GUI Qt không dùng trình duyệt nhúng hay QML: bỏ QtWebEngine, QtQml/QtQuick và cv2 tùy chọn nặng cho gọn bản cài.
    excludes=["pytest", "unittest.mock", "cv2", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
              "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets", "PySide6.QtQuick3D", "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtPdf"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="HanaMedia",
    console=False,
    icon=str(icon) if icon.exists() else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="HanaMedia")
if mac:
    app = BUNDLE(
        coll,
        name="HanaMedia.app",
        icon=str(icon) if icon.exists() else None,
        bundle_identifier="media.hana.studio",
        version=version,
        info_plist={
            "CFBundleDisplayName": "Reelix",
            "CFBundleName": "Reelix",
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "LSMinimumSystemVersion": "12.0",
            "NSHighResolutionCapable": True,
            # Tool điều khiển Chrome và mở cửa sổ chọn file/thư mục.
            "NSAppleEventsUsageDescription": "HANA MEDIA điều khiển Chrome để tạo video và mở hộp chọn file.",
        },
    )
