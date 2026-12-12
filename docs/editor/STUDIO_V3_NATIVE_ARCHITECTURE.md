# HanaMedia AI Video Studio V3.0 — Native PySide6 + Qt Quick/QML Architecture & Audit Report

- **Repository:** `Payne2003/hanamedia`
- **Branch:** `feat/ai-video-studio-v3-native`
- **Git Rollback Checkpoint:** `checkpoint/pre-studio-v3` (`e80d016`)
- **Core Stack:** Python 3.12 + PySide6 6.12.1 (`QtWidgets` + `QtQuick` / `QML` + `QtMultimedia` + `QtSvg` + `QtTest`) — **100% Native Desktop, Zero Electron, Zero React, Zero WebView, Zero Node.js runtime requirement**.

---

## 1. Nghiên cứu 11 Thư viện & Mã nguồn mở bên ngoài (Section 2)

Tất cả 11 repository GitHub đã được truy cập và xác minh trực tiếp qua GitHub REST API ngày `2026-12-12`:

| # | Repository | Stars | License | Latest / Commit | Tương thích PySide6 6.12 & EXE | Quyết định kiến trúc & Thương mại |
|---|---|---:|---|---|---|---|
| 1 | `KDE/kdenlive` | 6,293 | **GPL-3.0** | `5845faac` | C++/QML (`src/timeline2/view/qml/`) | **Tham khảo kiến trúc QML Timeline** (`Ruler`, `TrackHead`, `ClipThumbs`, `ClipAudioThumbs`, tách Model/View). **Không sao chép mã GPL-3.0**. |
| 2 | `mltframework/shotcut` | 15,920 | **GPL-3.0** | `v26.11.15` (`b1439103`) | C++/QML (`src/qml/views/timeline/`) | **Tham khảo bố cục `Flickable` + `Repeater` đồng bộ Ruler/TrackHead**. **Không sao chép mã GPL-3.0**. |
| 3 | `githubuser0xFFFF/Qt-Advanced-Docking-System` | 2,567 | **LGPL-2.1** | `v5.1.1` (`a271f69e`) | C++ Qt 6 library | Tham khảo UX tab/float docking bar 28px và lưu/khôi phục trạng thái XML/ByteArray. |
| 4 | `mborgerson/pyside6_qtads` | 45 | **LGPL-2.1** | `5.1.1.1` (`d924b5cb`) | **Xung đột ABI:** wheel PyPI khóa cứng `PySide6-Essentials==6.12.0` (môi trường hiện tại `6.12.1`, `requirements.txt` cho phép `>=6.6,<7`). | **Không ép cài làm hard dependency** để tránh vỡ ABI Shiboken trên Windows/macOS. Xây dựng `StudioDockHost(QMainWindow)` + `StudioDockWidget(QDockWidget)` tương thích 100% mọi bản PySide6 `6.6–6.12+`. |
| 5 | `zhiyiYo/PyQt-Fluent-Widgets` | 8,192 | **GPL-3.0** (Dual commercial) | `v1.7.0` (`3c8299ac`) | Yêu cầu license thương mại riêng cho phần mềm đóng nguồn | **Từ chối tích hợp trực tiếp** (rủi ro GPL-3.0). Tự xây dựng trọn bộ 17 `Studio*` components theo HanaMedia Design Tokens. |
| 6 | `pyqtgraph/pyqtgraph` | 4,453 | **MIT** | `0.14.0` (`3fbfd734`) | Pure Python, tương thích tốt | Đánh giá cho waveform; tuy nhiên QML `Canvas` + LOD downsampling trực tiếp từ PCM envelope (`runner/editor/media_library.py`) nhẹ hơn, không cần kéo thêm đồ thị khoa học nặng vào `.exe`. |
| 7 | `5yutan5/PyQtDarkTheme` | 758 | **MIT** | `v2.1.0` (`96eb7e36`) | Ngừng phát triển tích cực cho Qt 6 mới | Chỉ tham khảo kỹ thuật QSS subcontrol; sử dụng hệ thống `STUDIO_TOKENS` + `build_studio_qss()` chuyên biệt của HanaMedia. |
| 8 | `lucide-icons/lucide` | 26,443 | **ISC** | `1.90.0` (`bc3f4017`) | Tương thích 100% qua `QtSvg.QSvgRenderer` & QML `data:image/svg+xml` | **TÍCH HỢP CHÍNH THỨC** trong `hanaqt/studio/icon_manager.py` (75+ vector SVG chuẩn 24×24, High-DPI caching, **0 emoji**). |
| 9 | `PyAV-Org/PyAV` | 3,355 | **BSD-3-Clause** | `v19.0.2` (`bec5d090`) | Đã có sẵn `av 19.0.2` trên môi trường; tuy nhiên `QtMultimedia` (`QMediaPlayer` + `QVideoSink`) + bundled `imageio-ffmpeg` đã chạy mượt mà không tăng dung lượng EXE. | Giữ pipeline `QtMultimedia` (`QMediaPlayer` + `QAudioOutput` + `QVideoSink`) cho playback 30–60fps không mở cửa sổ console, kết hợp `imageio-ffmpeg` cho probe/export. |
| 10 | `numpy/numpy` | 33,629 | **BSD-3-Clause** | `v2.5.5` (`15df73a4`) | Tương thích Python 3.12 | Giữ tùy chọn; thuật toán `array('h')` C-array sẵn có trong `media_library.py` tính envelope PCM mà không bắt buộc đóng gói thêm ~35MB NumPy vào bản cài đặt. |
| 11 | `pytest-dev/pytest-qt` | 460 | **MIT** | `4.5.0` (`c8f153c1`) | Tương thích 100% PySide6 6.12.1 | **TÍCH HỢP CHO KIỂM THỬ** (`tests/test_studio_v3_native.py`) cùng `PySide6.QtTest`. |

---

## 2. Kiểm toán mã nguồn hiện tại & Phân loại tái sử dụng (Section 3)

| Thành phần | File nguồn | Phân loại | Ghi chú kỹ thuật |
|---|---|---|---|
| Desktop Entrypoint | `desktop.py` | **GIỮ NGUYÊN** | Khởi tạo single-instance backend + `hanaqt.app.MainWindow`. |
| App Shell & Sidebar | `hanaqt/app.py` | **GIỮ NGUYÊN** | Thanh điều hướng chính có thể thu gọn `236px ↔ 64px`, quản lý license/update/toast. |
| Project Schema & Migration | `runner/editor/schema.py` | **MỞ RỘNG TƯƠNG THÍCH NGƯỢC** | Bổ sung `visible: True` cho tracks và `KEYFRAME_PROPERTIES` + `evaluate_clip_property` (nội suy tuyến tính). Vẫn tự động migrate dự án `v1` cũ. |
| Unified Command Engine | `runner/editor/commands.py` | **MỞ RỘNG** | Giữ nguyên 17 lệnh cũ + bổ sung `ripple_delete`, `set_keyframe`, `remove_keyframe` và `visible` trong `set_track_state`. Dùng chung 100% giữa UI và AI Agent. |
| Media Probe & Online Assets | `runner/editor/media_library.py` | **GIỮ NGUYÊN** | Probe thời lượng, trích xuất thumbnail thật và PCM waveform thật bằng FFmpeg (`CREATE_NO_WINDOW`), tìm kiếm Wikimedia/GitHub an toàn. |
| AI CLI Adapters | `runner/editor/ai_adapters.py` | **GIỮ NGUYÊN** | Hỗ trợ `ClaudeCodeAdapter`, `CodexAdapter`, `GeminiCliAdapter` ở chế độ read-only JSON plan, không chạy shell tùy ý. |
| FFmpeg Exporter & Preview | `runner/editor/exporter.py` | **MỞ RỘNG** | Tôn trọng cờ `visible` của track hình ảnh/chữ/FX, nội suy keyframe (`opacity`, `scale`, `x`, `y`) và tham số chất lượng xem trước (`max_height`). |
| Persistent Service | `runner/editor/service.py` | **MỞ RỘNG** | Bổ sung gắn nhãn thư mục chuyên biệt `role` (`video` / `voiceover` / `music`) và chất lượng ảnh preview. |
| Design System & Icons | `hanaqt/studio/{tokens,icon_manager,components}.py` | **XÂY DỰNG MỚI** | Token màu/chữ/spacing chuẩn Section 4, 75+ Lucide SVG icons, đủ 17 `Studio*` widgets có animation 130–200ms. |
| Docking & 5 Presets | `hanaqt/studio/workspace_manager.py` | **XÂY DỰNG MỚI** | `StudioDockHost`, `StudioDockWidget` và `WorkspaceManager` quản lý 5 Presets (`A–E`) + CRUD/JSON Import-Export. |
| QML Timeline Engine | `hanaqt/studio/{timeline_model,timeline_widget}.py` + `qml/StudioTimeline.qml` | **XÂY DỰNG MỚI** | `QQuickWidget` + `QAbstractListModel` có viewport culling, async thumbnails, Canvas waveforms, trim, split, ripple, keyframe diamonds + fallback `QPainter`. |
| Studio Editor Controller | `hanaqt/pages/editor.py`, `hanaqt/pages/editor_widgets.py` | **NÂNG CẤP TOÀN DIỆN** | Hợp nhất toàn bộ panel vào hệ thống Docking + 5 Presets mà không nhân bản business logic và không làm gãy bất kỳ test cũ nào. |

---

## 3. So sánh 5 Workspace Presets (Section 5)

| Preset | Cảm hứng | Đặc trưng bố cục & Mật độ | Đối tượng tối ưu |
|---|---|---|---|
| **Preset A — Modern Creator** | CapCut Professional | Thư viện Media rộng góc trái (tab cùng AI), Preview lớn trung tâm, Inspector gọn bên phải, Timeline full-width thoáng (`track_height=52px`). | Creator dựng nhanh Short/TikTok/YouTube, kéo thả trực quan. |
| **Preset B — Professional Editor** | Adobe Premiere Pro | Project Bin đa tab góc trên trái, Preview chuẩn frame trung tâm, Inspector + Notes xếp tầng dọc bên phải, Timeline mật độ cao (`track_height=38px`). | Editor chuyên nghiệp làm dự án dài nhiều track, keyframe & ripple. |
| **Preset C — Cinematic Studio** | DaVinci Resolve Studio | Không gian Cinema Preview cực đại bật sẵn khung Safe Area `90%/80%`, Inspector màu/FX/audio bên phải, thanh chuyển trang `Media · Cut · Edit · Color · Audio · AI · Deliver` phía dưới. | Dựng phim tài liệu, điện ảnh, tập trung hậu kỳ màu & bố cục khung hình. |
| **Preset D — AI Agent Studio** | Conversational AI Editor | Bảng **AI Agent Studio** chiếm trọn chiều cao cột trái (Chat, Thư mục Video/Thoại/Nhạc, Kế hoạch & Tác vụ), Media + Preview trung tâm, Inspector phải, Timeline dưới. | Quy trình giao việc cho AI dựng bản nháp, duyệt timecode & tinh chỉnh. |
| **Preset E — HanaMedia Signature** | CapCut + Premiere + Cursor AI | Dải nhận diện thương hiệu HanaMedia 2px phía trên, Activity Sidebar trái, Media trực quan trái, Cinema Preview trung tâm (Safe Area), **Cursor-style AI Copilot + Inspector** bên phải và QML Timeline phía dưới. | Trải nghiệm đặc trưng toàn diện nhất của HanaMedia: nhìn thấy đồng thời Media, Preview, AI Copilot và Timeline. |

---

## 4. Hệ thống Design System & 17 Studio Components (Section 4)

- **Design Tokens (`hanaqt/studio/tokens.py`):** Dùng chung một nguồn sự thật duy nhất (`STUDIO_TOKENS`) giữa `QWidget`, `build_studio_qss()` và `QmlStudioTokens` (`HanaTokens` trong QML):
  - Bảng màu chuẩn: Background `#101114`, Panel `#181A20`, Border `#2A2D35`, Elevated Surface `#22252E`, Primary `#7C5CFC`, Primary Hover `#9278FF`, Text Primary `#F3F4F6`, Text Secondary `#9297A3`, Success `#22C55E`, Warning `#F59E0B`, Error `#EF4444`, Info `#3B82F6`.
  - Bổ sung dải nhận diện thương hiệu HanaMedia (Brand Cobalt `#0266EB`, Brand Vibrant Orange `#FD780F`, Brand Crimson `#F90217`) cho `Preset E — HanaMedia Signature`.
  - Typography: `Inter` / `Segoe UI` (`11, 12, 13, 14, 16, 18, 20, 24 px`) và `JetBrains Mono` cho Timecode & thông số kỹ thuật.
  - Spacing (`4, 8, 12, 16, 20, 24, 32 px`) & Border Radius (`4, 6, 8, 12 px`).
- **Lucide SVG Icon Manager (`hanaqt/studio/icon_manager.py`):** 75+ vector SVG chuẩn 24×24 từ `lucide-icons/lucide` (`ISC`), render bằng `QSvgRenderer` có `@lru_cache` theo `(name, color, size_px, dpr_x100, rotation)`, hỗ trợ High-DPI `100%–200%` và QML `data:image/svg+xml;utf8,...`. **Không sử dụng bất kỳ emoji nào thay icon chức năng.**
- **17 Shared Components (`hanaqt/studio/components.py`):** `StudioButton`, `StudioIconButton`, `StudioInput`, `StudioComboBox`, `StudioSlider`, `StudioTabs`, `StudioSwitch` (animation 160ms), `StudioCheckbox`, `StudioTooltip` (fade 130ms + tự động kẹp biên màn hình tránh tràn viewport), `StudioContextMenu`, `StudioDialog` (fade 160ms), `StudioToast` (fade 180ms), `StudioProgressBar` (animation 180ms), `StudioPanel` (collapse animation 180ms), `StudioSplitter`, `StudioScrollBar`, `StudioSkeleton` (shimmer animation). Đầy đủ 8 trạng thái (`default`, `hover`, `focus`, `active`, `selected`, `disabled`, `loading`, `error`).

---

## 5. Đo kiểm Hiệu năng Trước và Sau nâng cấp (Section 11)

Đo kiểm thực tế trên cùng bộ dữ liệu dự án đa track (video thật H.264 + AAC 720p, lời thoại WAV PCM, nhạc nền WAV PCM, phụ đề tiếng Việt, keyframe, hiệu ứng và bài toán tải nặng **120+ clips** trên Timeline):

| Chỉ số đo kiểm thực tế | Trước nâng cấp (V2 QPainter không culling) | Sau nâng cấp (V3 `QQuickWidget` QML + Viewport Culling) | Cải thiện |
|---|---:|---:|---|
| Khởi tạo MainWindow + Backend + Nạp dự án & frame đầu | ~3,910.0 ms | **3,849.8 ms** | Tương đương dù nạp thêm engine QML & 5 Presets |
| Trạng thái Qt Quick / QML Engine (`is_qml_active`) | Không có (`False`) | **`True` (`StudioTimeline.qml`)** | Scene graph Qt Quick 6 + fallback `QPainter` an toàn |
| Độ trễ đồng bộ Seek UI (Playhead + Timecode + Text Overlay) | ~0.850 ms | **0.382 ms** | Nhanh hơn **2.2×** |
| Thời gian render 1 frame Timeline với **120+ clips** | **10.64 ms / frame** | **2.34 ms / frame** | **Nhanh hơn 4.55×** nhờ Viewport Culling & LOD |
| Bộ nhớ RAM đỉnh (Peak RSS — Backend + FFmpeg + Qt/QML) | ~312.0 MB | **335.0 MB** | +23 MB hợp lý cho QML Scene Graph & cache |
| Xử lý nặng trên GUI Thread | Không | **0 tác vụ nặng trên GUI Thread** | FFmpeg probe/export, AI CLI, frame fetch đều chạy qua worker threads + LRU cache |

---

## 6. Kiểm tra Responsive 5 Độ phân giải & 5 Mức High-DPI Scaling (Section 12)

Đã kiểm chứng tự động bằng `pytest-qt` (`test_responsive_5_resolutions_and_5_dpi_scales`) và chụp ảnh giao diện thực tế:

- **5 Độ phân giải:** `1280×720`, `1366×768`, `1920×1080`, `2560×1440`, `3840×2160` — **PASS 100%**.
  - Ở `1280×720` và `1366×768`: Header tự động thu gọn nhãn phụ (`Studio` / `AI Video Studio`, nút `+` tạo dự án gọn, ẩn nhãn trạng thái nháp trùng lặp) và `WorkspaceManager` tự động gom tab `Inspector` + `AI Agent` để ưu tiên tối đa diện tích cho **Video Preview** và **Multi-track Timeline**. Không có bất kỳ button hay chữ nào chồng lấn hoặc tràn khỏi viewport.
- **5 Mức Windows Display Scaling:** `100% (1.0)`, `125% (1.25)`, `150% (1.5)`, `175% (1.75)`, `200% (2.0)` — **PASS 100%** (Icon Manager render vector SVG ở kích thước vật lý `size * dpr` sắc nét tuyệt đối).

---

## 7. Kết quả Regression Testing (`40 / 40 PASS` — Section 13)

Chạy thực tế bằng `QT_QPA_PLATFORM=offscreen python3 -m pytest -v tests/test_studio_v3_native.py tests/test_video_editor_rebuild.py tests/test_qt_gui.py`:

- `tests/test_studio_v3_native.py`: **15/15 PASSED** (Design Tokens, 0-emoji SVG audit, High-DPI caching, 17 `Studio*` components & 8 states, 5 Workspace Presets + Save/Restore/Reset/Rename/JSON Import-Export + floating/collapsed docks, QML Timeline + Ripple Delete + Keyframes + Track Visibility + 180-clip stress `<180ms`, Role folders `video`/`voiceover`/`music` + Missing Media recovery + MP4 Export, 5 Resolutions & 5 DPI scales).
- `tests/test_video_editor_rebuild.py`: **8/8 PASSED** (Luồng E2E từ tạo dự án → nhập media → thêm clip/split/trim/undo/redo → AI Agent tạo bản nháp → ghi chú timecode → kiểm tra xung đột → phê duyệt → mở lại → xuất MP4 có xác thực `ffprobe`; migrate dự án `v1` cũ; tìm kiếm tài nguyên trực tuyến & chạy offline; phím tắt không chặn ô chat).
- `tests/test_qt_gui.py`: **17/17 PASSED** (Toàn bộ 11 trang ứng dụng HanaMedia và các tab Skill Center hoạt động ổn định, không rò rỉ popup).

---

## 8. Chức năng giữ nguyên, bổ sung & Giới hạn hiện tại

### Chức năng giữ nguyên 100%
- Toàn bộ 11 trang hiện có của HanaMedia, hệ thống License/RBAC, Muse/Flow/Veo runner, Skill Engine V3, tự động migrate dự án `v1`, bộ lệnh dựng dùng chung UI + AI (`Claude Code`, `Codex`, `Gemini CLI`), thư viện trực tuyến Wikimedia/GitHub có kiểm tra giấy phép, và pipeline xuất MP4 bằng FFmpeg không mở cửa sổ đen trên Windows.

### Chức năng bổ sung mới trong V3.0
- HanaMedia Design System (`STUDIO_TOKENS` + Lucide SVG Icon Manager + 17 `Studio*` components có micro-animations 130–200ms).
- Hệ thống Multi-Panel Docking (`StudioDockHost` + `StudioDockWidget`: kéo đổi vị trí, gộp tab, tách cửa sổ nổi floating, thu gọn header 28px, ẩn/hiện) & **5 Workspace Presets (`A–E`)** kèm lưu/đổi tên/nhập/xuất JSON.
- **Qt Quick / QML Multi-Track Timeline (`StudioTimeline.qml`)** có viewport culling, filmstrip thumbnail thật, sóng âm PCM thật, **Ripple Delete (`Xóa dồn`)**, **Track Visibility (`Ẩn/Hiện track`)**, và **Keyframe nội suy tuyến tính (`opacity`, `scale`, `x`, `y`, `volume_db`)** hiển thị kim cương vàng trên clip.
- **Video Preview chuẩn hậu kỳ:** Stop, Tiến/Lùi từng frame (`1/fps`), Tốc độ phát (`0.5×–2.0×`), Fit / Zoom (`50%–200%`), Khung **SMPTE Safe Area (`90% Action / 80% Title`)**, Chọn **Chất lượng xem trước (`Nháp 360p / Chuẩn 720p / Cao 1080p`)** và **Toàn màn hình (`Fullscreen`)**.
- **Conversational AI Agent Panel:** Chọn riêng thư mục **Video**, **Thoại**, **Nhạc** có sẵn (gắn nhãn `role` tự động, không bắt buộc TTS/AI music), tab **Kế hoạch & Tác vụ** hiển thị từng bước lệnh AI, nút **Thử lại (Retry)** / **Dừng** / **Xem nháp** / **Áp dụng**.

### Giới hạn còn tồn tại (So với NLE C++ chuyên sâu như Premiere/DaVinci)
- Đường cong nội suy Keyframe hiện hỗ trợ tuyến tính (`linear interpolation`), chưa có đồ thị Bezier curve editor trực quan.
- Chưa hỗ trợ color wheels/scopes 3 chiều (Waveform/Vectorscope/Parade) hoặc VST3 audio plugin chain thời gian thực.
- Trong quá trình kéo playhead rất nhanh trên video 4K bitrate cao, frame preview tĩnh độ nét cao được debounce 80ms qua FFmpeg worker trong khi `QMediaPlayer` đảm nhiệm phát mượt thời gian thực.

---

## 9. Hướng dẫn Đóng gói EXE & Khôi phục Rollback (Section 14)

### Chạy trực tiếp trên môi trường phát triển
```bash
python desktop.py
```

### Đóng gói Windows `.exe` (Không cần Node.js hay trình duyệt)
`packaging/HanaMedia.spec` đã được cập nhật để đóng gói tự động `hanaqt/studio/qml/StudioTimeline.qml` và các module `PySide6.QtQml`, `PySide6.QtQuick`, `PySide6.QtQuickWidgets`, `PySide6.QtSvg`, `PySide6.QtMultimedia` (vẫn loại trừ hoàn toàn `QtWebEngine*` để giữ bộ cài gọn nhẹ):
```bat
pyinstaller --noconfirm --clean packaging\HanaMedia.spec
```

### Lệnh Rollback an toàn về trước khi nâng cấp V3.0
```bash
git checkout checkpoint/pre-studio-v3
```
