"""HanaMedia Bilingual Localization System (vi_VN / en_US).

Uses Qt QLocale + QSettings + QObject signal (`languageChanged`) so users can switch
UI language instantly in Settings without restarting the app.
Separates UI language from the 5 AI content language layers:
  1. UI Language (vi_VN / en_US)
  2. AI Chat Language
  3. Script Language
  4. Voice-over Language
  5. Image Prompt Language
  6. Video Prompt Language
"""
from __future__ import annotations

from PySide6.QtCore import QLocale, QObject, QSettings, Signal

SUPPORTED_UI_LOCALES = (
    ("vi_VN", "Tiếng Việt (vi_VN)"),
    ("en_US", "English (en_US)"),
)

CONTENT_LANGUAGES = (
    ("vi", "Tiếng Việt"),
    ("en", "English"),
    ("ja", "日本語 (Japanese)"),
    ("ko", "한국어 (Korean)"),
    ("zh", "中文 (Chinese)"),
    ("fr", "Français (French)"),
    ("es", "Español (Spanish)"),
)

TRANSLATIONS: dict[str, dict[str, str]] = {
    "vi_VN": {
        # Navigation groups
        "nav.group.production": "SẢN XUẤT NỘI DUNG",
        "nav.group.assets": "TÀI NGUYÊN & QUẢN LÝ",
        "nav.group.admin": "HỆ THỐNG",
        # Navigation items
        "nav.home": "Trang chủ",
        "nav.agents": "Viết kịch bản",
        "nav.references": "Tạo hình ảnh",
        "nav.studio": "Tạo video AI",
        "nav.media": "Thư viện",
        "nav.history": "Lịch sử",
        "nav.narration": "Thoại phim",
        "nav.voice": "AI Voice",
        "nav.accounts": "Tài khoản Muse",
        "nav.skills": "AI Skill Center",
        "nav.license": "Bản quyền",
        "nav.settings": "Cài đặt",
        # Page titles
        "title.home": "Trang chủ — AI Content Studio",
        "title.agents": "Viết kịch bản — AI Script Writing Studio",
        "title.references": "Tạo hình ảnh — Image Generation Studio",
        "title.studio": "Tạo video AI — Video Queue Studio",
        "title.media": "Thư viện — Media & Asset Library",
        "title.history": "Lịch sử — Script, Ảnh & Video",
        "title.narration": "Thoại phim",
        "title.voice": "AI Voice (F5-TTS)",
        "title.accounts": "Tài khoản Muse & Proxy",
        "title.skills": "AI Skill Center",
        "title.license": "Bản quyền",
        "title.settings": "Cài đặt",
        # Window & common controls
        "app.sidebar.expand": "Mở rộng thanh điều hướng",
        "app.sidebar.collapse": "Thu gọn thanh điều hướng",
        "app.theme.light": "Chuyển sang giao diện Sáng",
        "app.theme.dark": "Chuyển sang giao diện Tối",
        "app.help": "Hỗ trợ",
        "app.update.available": "Có bản mới",
        "app.update.now": "Cập nhật ngay",
        "app.status.connecting": "Đang kết nối…",
        "app.status.ready": "Sẵn sàng",
        "app.status.disconnected": "Mất kết nối máy chủ nội bộ",
        "common.refresh": "Làm mới",
        "common.save": "Lưu",
        "common.cancel": "Hủy",
        "common.delete": "Xóa",
        "common.duplicate": "Nhân bản",
        "common.export": "Xuất",
        "common.search": "Tìm kiếm…",
        "common.copy": "Sao chép",
        "common.apply": "Áp dụng",
        "common.open_folder": "Mở thư mục",
        "common.new_project": "Dự án mới",
        "common.loading": "Đang tải…",
        # Home page
        "home.welcome": "HanaMedia AI Content Studio",
        "home.subtitle": "Quy trình sản xuất nội dung khép kín: Ý tưởng → Viết kịch bản → Tạo hình ảnh → Tạo video AI → Thư viện.",
        "home.stat.scripts": "Dự án kịch bản",
        "home.stat.scenes": "Cảnh & Prompt",
        "home.stat.images": "Ảnh & Tham chiếu",
        "home.stat.videos": "Video AI hoàn thành",
        "home.stat.queue": "Đang chạy / Chờ",
        "home.stat.accounts": "Tài khoản Muse",
        "home.quick.title": "Quy trình sản xuất nhanh",
        "home.quick.script": "Mở Viết kịch bản",
        "home.quick.image": "Mở Tạo hình ảnh",
        "home.quick.video": "Mở Tạo video AI",
        "home.quick.library": "Mở Thư viện",
        "home.recent.title": "Hoạt động gần đây",
        # Script Writing Studio
        "script.tab.studio": "AI Script Writing Studio",
        "script.tab.cli": "Chạy Workflow CLI (Video → Kịch bản)",
        "script.projects": "Dự án kịch bản",
        "script.new": "+ Dự án mới",
        "script.preset": "Preset nội dung",
        "script.config": "Cấu hình sản xuất",
        "script.pipeline": "Quy trình 21 bước",
        "script.chat.placeholder": "Nhập ý tưởng, yêu cầu viết kịch bản, hoặc chỉnh sửa chương/cảnh cụ thể…",
        "script.chat.send": "Gửi",
        "script.chat.stop": "Dừng",
        "script.chat.continue": "Viết tiếp",
        "script.chat.regenerate": "Tạo lại",
        "script.chat.attach": "Đính kèm tham chiếu",
        "script.right.context": "Ngữ cảnh",
        "script.right.outline": "Dàn ý & Chương",
        "script.right.bible": "Nhân vật & Bối cảnh",
        "script.right.scenes": "Danh sách Cảnh",
        "script.right.versions": "Phiên bản",
        "script.send_images": "Gửi Prompt ảnh → Tạo hình ảnh",
        "script.send_videos": "Gửi Prompt video → Tạo video AI",
        "script.export_md": "Xuất Markdown",
        "script.export_json": "Xuất JSON",
        "script.quality_check": "Kiểm duyệt chất lượng",
        # Image Generation Studio
        "image.tab.studio": "Studio Tạo hình ảnh",
        "image.tab.master": "Tạo & Duyệt nhân vật",
        "image.tab.scenes": "Cảnh theo dự án",
        "image.tab.mapping": "Ghép ảnh tham chiếu",
        "image.prompt.label": "Prompt hình ảnh",
        "image.negative.label": "Negative Prompt",
        "image.assistant.title": "Trợ lý AI Prompt",
        "image.assistant.optimize": "Tối ưu Prompt",
        "image.generate": "Tạo hình ảnh",
        "image.send_video": "Gửi sang Tạo video AI",
        "image.use_ref": "Dùng làm ảnh tham chiếu",
        "image.reuse": "Dùng lại cấu hình",
        "image.fit": "Vừa khung",
        "image.fullscreen": "Toàn màn hình",
        # History page
        "history.title": "Lịch sử sản xuất nội dung",
        "history.filter.all": "Tất cả",
        "history.filter.scripts": "Kịch bản",
        "history.filter.images": "Hình ảnh",
        "history.filter.videos": "Video AI",
        "history.empty": "Chưa có lịch sử sản xuất nào phù hợp bộ lọc.",
        # Settings localization section
        "settings.lang.title": "Ngôn ngữ giao diện & Sản xuất nội dung (VI / EN)",
        "settings.lang.desc": "Tách biệt ngôn ngữ giao diện ứng dụng với ngôn ngữ hội thoại AI, kịch bản, thoại và prompt.",
        "settings.lang.ui": "Ngôn ngữ giao diện (UI)",
        "settings.lang.chat": "Ngôn ngữ Chat AI",
        "settings.lang.script": "Ngôn ngữ Kịch bản",
        "settings.lang.voice": "Ngôn ngữ Voice-over",
        "settings.lang.img_prompt": "Ngôn ngữ Image Prompt",
        "settings.lang.vid_prompt": "Ngôn ngữ Video Prompt",
        "settings.lang.saved": "Đã lưu cài đặt ngôn ngữ.",
        # Hybrid Automation Engine V2.0
        "auto.title": "Hybrid Automation Engine V2.0",
        "auto.toggle.show": "Mở bảng Hybrid Automation V2",
        "auto.toggle.hide": "Thu gọn Hybrid Automation V2",
        "auto.provider": "Nhà cung cấp (Provider)",
        "auto.engine": "Engine điều khiển",
        "auto.model": "Mô hình (Dynamic Discovery)",
        "auto.model.unsupported": "Tự động theo hệ thống (không có menu chọn model)",
        "auto.discover": "Quét Model",
        "auto.enqueue": "+ Thêm tác vụ V2",
        "auto.import_file": "Nhập Batch (.csv/.xlsx/.txt)",
        "auto.start": "Chạy V2",
        "auto.pause": "Tạm dừng",
        "auto.retry": "Thử lại (Chưa gửi)",
        "auto.retry_dl": "Chỉ tải lại file",
        "auto.resolve_unknown": "Xử lý Chưa rõ gửi",
        "auto.regenerate": "Tạo bản mới",
        "auto.diagnostics": "Chẩn đoán Trình duyệt & Selector",
        "auto.export_diag": "Xuất báo cáo chẩn đoán (Đã ẩn khóa)",
        "script.lock_prompt": "Khóa Prompt cảnh này (không cho AI ghi đè)",
        "script.send_auto_v2": "Đẩy cảnh → Hybrid Automation V2",
    },
    "en_US": {
        # Navigation groups
        "nav.group.production": "CONTENT PRODUCTION",
        "nav.group.assets": "ASSETS & WORKSPACE",
        "nav.group.admin": "SYSTEM",
        # Navigation items
        "nav.home": "Home",
        "nav.agents": "Script Writing",
        "nav.references": "Image Generation",
        "nav.studio": "AI Video Generation",
        "nav.media": "Library",
        "nav.history": "History",
        "nav.narration": "Narration",
        "nav.voice": "AI Voice",
        "nav.accounts": "Muse Accounts",
        "nav.skills": "AI Skill Center",
        "nav.license": "License",
        "nav.settings": "Settings",
        # Page titles
        "title.home": "Home — AI Content Studio",
        "title.agents": "Script Writing — AI Script Writing Studio",
        "title.references": "Image Generation — Image Generation Studio",
        "title.studio": "AI Video Generation — Video Queue Studio",
        "title.media": "Library — Media & Asset Library",
        "title.history": "History — Scripts, Images & Videos",
        "title.narration": "Narration",
        "title.voice": "AI Voice (F5-TTS)",
        "title.accounts": "Muse Accounts & Proxy",
        "title.skills": "AI Skill Center",
        "title.license": "License",
        "title.settings": "Settings",
        # Window & common controls
        "app.sidebar.expand": "Expand sidebar",
        "app.sidebar.collapse": "Collapse sidebar",
        "app.theme.light": "Switch to Light theme",
        "app.theme.dark": "Switch to Dark theme",
        "app.help": "Help",
        "app.update.available": "Update available",
        "app.update.now": "Update now",
        "app.status.connecting": "Connecting…",
        "app.status.ready": "Ready",
        "app.status.disconnected": "Local backend disconnected",
        "common.refresh": "Refresh",
        "common.save": "Save",
        "common.cancel": "Cancel",
        "common.delete": "Delete",
        "common.duplicate": "Duplicate",
        "common.export": "Export",
        "common.search": "Search…",
        "common.copy": "Copy",
        "common.apply": "Apply",
        "common.open_folder": "Open Folder",
        "common.new_project": "New Project",
        "common.loading": "Loading…",
        # Home page
        "home.welcome": "HanaMedia AI Content Studio",
        "home.subtitle": "End-to-end AI content workflow: Idea → Script Writing → Image Generation → AI Video Generation → Library.",
        "home.stat.scripts": "Script Projects",
        "home.stat.scenes": "Scenes & Prompts",
        "home.stat.images": "Images & References",
        "home.stat.videos": "Completed AI Videos",
        "home.stat.queue": "Running / Queued",
        "home.stat.accounts": "Muse Accounts",
        "home.quick.title": "Quick Production Pipeline",
        "home.quick.script": "Open Script Writing",
        "home.quick.image": "Open Image Generation",
        "home.quick.video": "Open AI Video Generation",
        "home.quick.library": "Open Library",
        "home.recent.title": "Recent Activity",
        # Script Writing Studio
        "script.tab.studio": "AI Script Writing Studio",
        "script.tab.cli": "CLI Workflow Runner (Video → Script)",
        "script.projects": "Script Projects",
        "script.new": "+ New Project",
        "script.preset": "Content Preset",
        "script.config": "Production Config",
        "script.pipeline": "21-Step Pipeline",
        "script.chat.placeholder": "Describe your topic, request a script, or ask to revise a specific chapter/scene…",
        "script.chat.send": "Send",
        "script.chat.stop": "Stop",
        "script.chat.continue": "Continue",
        "script.chat.regenerate": "Regenerate",
        "script.chat.attach": "Attach Reference",
        "script.right.context": "Context",
        "script.right.outline": "Outline & Chapters",
        "script.right.bible": "Characters & Locations",
        "script.right.scenes": "Scene List",
        "script.right.versions": "Versions",
        "script.send_images": "Send Image Prompts → Image Generation",
        "script.send_videos": "Send Video Prompts → AI Video Generation",
        "script.export_md": "Export Markdown",
        "script.export_json": "Export JSON",
        "script.quality_check": "Run Quality Check",
        # Image Generation Studio
        "image.tab.studio": "Image Generation Studio",
        "image.tab.master": "Characters & Master Sheets",
        "image.tab.scenes": "Project Scenes",
        "image.tab.mapping": "Reference Mapping",
        "image.prompt.label": "Image Prompt",
        "image.negative.label": "Negative Prompt",
        "image.assistant.title": "AI Prompt Assistant",
        "image.assistant.optimize": "Optimize Prompt",
        "image.generate": "Generate Image",
        "image.send_video": "Send to AI Video Generation",
        "image.use_ref": "Use as Reference",
        "image.reuse": "Reuse Settings",
        "image.fit": "Fit",
        "image.fullscreen": "Fullscreen",
        # History page
        "history.title": "Content Production History",
        "history.filter.all": "All",
        "history.filter.scripts": "Scripts",
        "history.filter.images": "Images",
        "history.filter.videos": "AI Videos",
        "history.empty": "No production history entries match your filter.",
        # Settings localization section
        "settings.lang.title": "Interface & Content Production Languages (VI / EN)",
        "settings.lang.desc": "Keep UI language separate from AI Chat, Script, Voice-over, Image Prompt, and Video Prompt languages.",
        "settings.lang.ui": "UI Language",
        "settings.lang.chat": "AI Chat Language",
        "settings.lang.script": "Script Language",
        "settings.lang.voice": "Voice-over Language",
        "settings.lang.img_prompt": "Image Prompt Language",
        "settings.lang.vid_prompt": "Video Prompt Language",
        "settings.lang.saved": "Language settings saved.",
        # Hybrid Automation Engine V2.0
        "auto.title": "Hybrid Automation Engine V2.0",
        "auto.toggle.show": "Open Hybrid Automation V2 Panel",
        "auto.toggle.hide": "Collapse Hybrid Automation V2 Panel",
        "auto.provider": "Provider",
        "auto.engine": "Automation Engine",
        "auto.model": "Model (Dynamic Discovery)",
        "auto.model.unsupported": "Auto-selected by provider (no fake model selector)",
        "auto.discover": "Discover Models",
        "auto.enqueue": "+ Enqueue V2 Job",
        "auto.import_file": "Import Batch (.csv/.xlsx/.txt)",
        "auto.start": "Run V2",
        "auto.pause": "Pause",
        "auto.retry": "Retry (Unsent)",
        "auto.retry_dl": "Retry Download Only",
        "auto.resolve_unknown": "Resolve Unknown Submit",
        "auto.regenerate": "Regenerate Copy",
        "auto.diagnostics": "Browser & Selector Diagnostics",
        "auto.export_diag": "Export Redacted Diagnostics",
        "script.lock_prompt": "Lock Scene Prompts (prevent AI overwrite)",
        "script.send_auto_v2": "Push Scenes → Hybrid Automation V2",
    },
}


class I18nManager(QObject):
    """Centralized Qt localization manager with persistent QSettings and live UI switching."""

    languageChanged = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._settings = QSettings("HanaMedia", "Reelix")
        saved = str(self._settings.value("ui_locale", "vi_VN") or "vi_VN")
        self._locale = saved if saved in TRANSLATIONS else "vi_VN"
        self._apply_qt_locale(self._locale)

    def _apply_qt_locale(self, locale_code: str) -> None:
        try:
            QLocale.setDefault(QLocale(locale_code))
        except Exception:  # noqa: BLE001
            pass

    @property
    def locale(self) -> str:
        return self._locale

    def set_locale(self, locale_code: str, *, persist: bool = True) -> str:
        code = "en_US" if str(locale_code or "").lower().startswith("en") else "vi_VN"
        if persist:
            self._settings.setValue("ui_locale", code)
        if code != self._locale:
            self._locale = code
            self._apply_qt_locale(code)
            self.languageChanged.emit(code)
        return self._locale

    def tr(self, key: str, default: str | None = None, **kwargs) -> str:
        table = TRANSLATIONS.get(self._locale, TRANSLATIONS["vi_VN"])
        text = table.get(key)
        if text is None:
            text = TRANSLATIONS["vi_VN"].get(key, default if default is not None else key)
        if kwargs:
            try:
                return text.format(**kwargs)
            except Exception:  # noqa: BLE001
                return text
        return text


i18n = I18nManager()


def tr(key: str, default: str | None = None, **kwargs) -> str:
    return i18n.tr(key, default=default, **kwargs)
