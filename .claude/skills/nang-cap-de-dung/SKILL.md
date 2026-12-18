---
name: nang-cap-de-dung
description: "Nâng cấp HanaMedia cho dễ dùng hơn, tự làm từ đầu đến cuối: tìm tối đa 5 chỗ khó dùng trong giao diện, sửa các chỗ an toàn, viết test, mở PR, merge khi CI xanh và báo bản phát hành mới. Dùng khi người dùng gõ /nang-cap-de-dung hoặc nhờ «làm app dễ dùng hơn»."
---

# /nang-cap-de-dung

Tự làm một lượt nâng cấp độ dễ dùng cho HanaMedia, từ đầu đến cuối, không hỏi lại người dùng giữa chừng. Trả lời người dùng bằng tiếng Việt.

## 1. Tìm chỗ khó dùng

- Chạy `graphify update .` rồi `graphify god-nodes` và `graphify query "<chủ đề>"` để biết phần nào được dùng nhiều nhất.
- Đọc các trang giao diện trong `hanaqt/pages/` (và `hanaqt/widgets.py`, `hanaqt/api.py`).
- Tìm tối đa 5 chỗ khó dùng nhất, ưu tiên theo thứ tự:
  1. Chỗ dễ bấm nhầm làm mất dữ liệu hoặc tốn lượt (xóa không hỏi lại, chạy lại tốn lượt Muse/Veo).
  2. Thông báo lỗi không nói cách sửa, hoặc hiện chữ kỹ thuật (urlopen, WinError, traceback, «Lỗi 500»).
  3. Nút hoặc chữ khó hiểu, tiếng Anh lẫn lộn, không có chú thích.
  4. Thao tác phải bấm nhiều bước cho một việc hay làm.
- Bỏ qua những chỗ đã sửa ở các lượt trước (xem `git log --oneline -30` và các file `tests/test_ux_*.py`).

## 2. Chọn việc

- Liệt kê 5 chỗ đó cho người dùng, mỗi chỗ một dòng: chỗ nào, khó ở đâu, sửa thế nào.
- Tự chọn những chỗ an toàn, ít rủi ro để làm. Không đổi luồng tạo video, cách lưu dữ liệu, giấy phép hay bộ cài.
- Thay đổi nhỏ, đúng chỗ; giữ nguyên phong cách giao diện và cách viết tiếng Việt hiện có.

## 3. Sửa và kiểm tra

- Sửa từng chỗ. Hỏi lại trước khi xóa thì dùng `confirm()` trong `hanaqt/widgets.py`.
- Viết test cho phần đã sửa trong `tests/test_ux_<chủ đề>.py`. Kiểm tra test hỏng trên mã cũ và qua trên mã mới.
- Chạy toàn bộ test:
  `QT_QPA_PLATFORM=offscreen python3 -m unittest discover -s tests`
  Test nào lỗi thì chạy lại trên main để biết lỗi có sẵn hay do thay đổi này. Chỉ được để lại lỗi có sẵn trên main, và ghi rõ trong PR.
- Chạy `python3 -m pyflakes` trên các file đã sửa; không thêm cảnh báo mới.

## 4. PR và merge

- Tạo nhánh mới từ main, commit, push, mở PR vào main bằng `gh api repos/Payne2003/hanamedia/pulls` (không dùng `gh pr`).
- Mô tả PR: 5 chỗ tìm được, chỗ nào đã sửa, kết quả test.
- Đợi CI. Xanh thì merge. Job nào lỗi thì chạy lại các job lỗi đúng một lần
  (`gh api -X POST repos/Payne2003/hanamedia/actions/runs/<id>/rerun-failed-jobs`). Lỗi lần nữa thì dừng và báo người dùng.
  Job release-mac bị bỏ qua (skipped) là bình thường.

## 5. Báo kết quả

Đợi bản phát hành mới rồi báo người dùng bằng tiếng Việt:
- Đã sửa gì, nói theo cách người dùng thấy trên app (không nói tên hàm, tên file).
- Số phiên bản và 3 file cài đặt: `HanaMedia-Setup-<X>.exe`, `HanaMedia-<X>-mac.dmg`, `HanaMedia-<X>-mac-intel.dmg`.
- File nào còn thiếu thì nói rõ là thiếu file nào và vì sao.
