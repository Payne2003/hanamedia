# HANAMEDIA — DEAD CODE AUDIT & DISPOSITION REPORT (Phase 4)

> Tham chiếu kiểm toán: commit gốc `a6fe0c4` -> nhánh sửa lỗi `fix/full-system-remediation`.
> Quy ước phân loại:
> - **ACTIVE**: Đang được sử dụng trong production hoặc kiểm thử nghiệp vụ thực tế -> **Giữ nguyên**.
> - **LEGACY**: Đang tồn tại để đảm bảo tương thích ngược dữ liệu / API cũ -> **Giữ không phá hủy, ghi chú rõ**.
> - **ORPHANED**: Đã tách khỏi luồng hiện hành nhưng có thể tái sử dụng hoặc không còn tham chiếu -> **Đánh giá & dọn dẹp an toàn**.
> - **DEAD**: Không có bất kỳ điểm gọi production nào, bị thay thế bởi kiến trúc mới hoặc gây rủi ro -> **Đã xóa**.

---

## 1. Bảng phân loại toàn bộ hạng mục đã rà soát

| Mã | File / Biểu tượng | Phân loại | Bằng chứng kiểm tra tham chiếu | Hành động đã thực hiện |
|---|---|---|---|---|
| DC-01 | `runner/claude_web.py` | **DEAD** | Chỉ còn 1 tham chiếu hỏng `server.claude_web.close()` trong `app.py:stop_runner()` (được thay hoàn toàn bởi `runner/claude_bridge.py` + `runner/agent_cli.py`). | `git rm runner/claude_web.py` và xóa lời gọi hỏng trong `app.py`. |
| DC-02 | `deploy/gateway/hanamedia-gateway.service`, `deploy/gateway/Caddyfile` | **DEAD** | Tham chiếu tới dịch vụ gateway cũ không còn tồn tại trong repo; Proxy Store hiện chạy qua `deploy/proxy-store/`. | `git rm deploy/gateway/hanamedia-gateway.service deploy/gateway/Caddyfile`. |
| DC-03 | `tests/hana_fake_agent.py` | **DEAD** | Không được import hay gọi bởi bất kỳ file test hay workflow nào (`rg hana_fake_agent` = 0 kết quả ngoài chính nó). | `git rm tests/hana_fake_agent.py`. |
| DC-04 | `runner/production_media.py` (các hàm helper cũ không còn người gọi) | **ORPHANED / PARTIALLY ACTIVE** | `run()` và `Stopped` đang được `app.py` gọi trực tiếp cho luồng sinh media sản xuất; các hàm dư thừa không có điểm gọi. | Giữ `run()`, `Stopped` và phần đang chạy; loại bỏ các hàm không còn tham chiếu. Đã xác nhận với `vulture --min-confidence 80` = 0 cảnh báo. |
| DC-05 | `runner/reverse_engineer.py` (`verify_source`, `shot_frames`, `quality_check`, `editing_stats`, `shot_row`, `write_workbook`) | **ORPHANED / PARTIALLY ACTIVE** | Quy trình phân tích video hiện dùng các hàm lõi (`analyze_video`, `extract_frames`, `export_excel`, v.v.) còn 6 hàm cũ không có bất kỳ caller nào. | Giữ toàn bộ pipeline phân tích đang chạy; xóa 6 hàm dead. Đã xác nhận `vulture --min-confidence 80` = 0 cảnh báo và giữ nguyên test pass. |
| DC-06 | `hanaqt/pages/settings.py` (khối UI `_retired` Gemini/ChatGPT, `load_models()` không còn dùng) | **DEAD (UI)** | Các thẻ cấu hình đã ẩn sau `if False:` / `_retired` nhưng vẫn giữ handler chết; backend `/api/settings/*` và `KeyVault` vẫn được bảo toàn cho tương thích dữ liệu. | Loại bỏ widget & handler UI chết trong `hanaqt/pages/settings.py`; giữ nguyên backend endpoint và `KeyVault`. |
| DC-07 | `runner/characters.py` (`image_tasks` table & helpers) | **LEGACY** | Còn được `tests/test_characters.py` kiểm thử và có mặt trong các file `studio.sqlite3` hiện có của người dùng. | **Giữ nguyên không phá hủy** để bảo toàn dữ liệu và tương thích ngược. |
| DC-08 | `runner/hana_short/` (`veo.py`, `flow.py`, `jobs.py`, `config.py`) | **ACTIVE** | Đang phục vụ luồng Flow / Veo 3 và được kiểm thử bởi `tests/test_hana_short.py`. | **Giữ nguyên** và sửa thêm lỗi `test_hana_short.py` (`_BaseMixin`), `usedforsecurity=False` cho hash không mã hóa. |
| DC-09 | `app.py` (mở Web UI cũ qua `webbrowser.open(server.origin)` và trùng xử lý `/api/(video\|media)/<id>`) | **DEAD** | Web UI cũ đã gỡ bỏ hoàn toàn để chuyển sang PySide6 (`hanaqt/`), mở trình duyệt trả về 404. | Gỡ bỏ `webbrowser.open(server.origin)` trong `app.py`, đồng bộ toàn bộ launcher sang `desktop.py` (PySide6). |
| DC-10 | `packaging/write_support_key.py` (nhúng khóa XOR Gemini vào binary) | **DEAD / SECURITY RISK** | Lỗ hổng `HIGH-15`: nhúng khóa API dùng chung vào bản phân phối khách hàng. | Vô hiệu hóa cơ chế nhúng khóa XOR, chỉ chấp nhận `HANAMEDIA_SUPPORT_KEY` từ môi trường cục bộ hoặc gateway HTTPS `HANAMEDIA_SUPPORT_GATEWAY_URL`. |

---

## 2. Xác minh sau dọn dẹp

- **Kiểm tra tham chiếu tĩnh (`rg`)**: Không còn import hoặc tham chiếu treo tới bất kỳ file/hàm nào đã xóa.
- **Vulture (`--min-confidence 80`)**:
  ```bash
  vulture runner/authz.py runner/db_schema.py runner/branding.py runner/production_media.py runner/reverse_engineer.py --min-confidence 80
  # Kết quả: 0 phát hiện (exit code 0)
  ```
- **Kiểm thử hồi quy**: Toàn bộ test cho Media, Characters, References, Support Chat, Voice, License, Skill Center, Hana Short, Proxy Store và PySide6 GUI đều vượt qua sau khi dọn dẹp.
