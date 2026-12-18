# Graphify — Knowledge Graph cho lập trình viên HanaMedia

[Graphify](https://github.com/Graphify-Labs/graphify) biến mã nguồn HanaMedia thành một
**Knowledge Graph** (đồ thị tri thức): mỗi hàm, lớp, module là một nút; lời gọi hàm, import,
kế thừa là các cạnh, có kèm `file:dòng`. AI coding agent (Claude Code, Codex, Cursor…) truy vấn
đồ thị này thay vì grep và đọc cả trăm file, nên trả lời nhanh hơn, tốn ít token hơn và biết chính
xác chỗ nào bị ảnh hưởng khi sửa mã.

> Graphify là **công cụ phát triển**. Nó không thuộc ứng dụng HanaMedia: không có trong
> `requirements*.txt`, không được import trong mã, không được đóng gói vào bộ cài
> (`packaging/HanaMedia.spec` chỉ lấy các thư mục được liệt kê rõ). Kích thước bản cài không đổi.

## 1. Cài đặt (một lần cho mỗi máy)

Cần [uv](https://docs.astral.sh/uv/) (Windows: `winget install astral-sh.uv`).

```bat
tools\graphify\setup.cmd
```

macOS / Linux / Git Bash:

```bash
sh tools/graphify/setup.sh
```

Script sẽ:

1. Cài gói chính thức **`graphifyy`** (hai chữ y; lệnh vẫn là `graphify`) bằng `uv tool install`,
   vào môi trường riêng của uv, không đụng tới `.venv` của HanaMedia. Phiên bản được ghim
   (mặc định `0.9.131`); đổi bằng biến `GRAPHIFY_VERSION`.
2. Dựng Knowledge Graph vào `graphify-out/` bằng `graphify update .`: phân tích AST cục bộ,
   **không gọi AI, không cần API key**, mất khoảng 10 giây.
3. Cài git hook (`post-commit`, `post-checkout`, `post-merge`, `post-rewrite`) để đồ thị
   **tự cập nhật** sau mỗi commit, đổi nhánh, merge hoặc rebase.

## 2. Dùng với AI coding agent

| Agent | Cấu hình đã có trong repo | Cách hoạt động |
| --- | --- | --- |
| Claude Code | `CLAUDE.md`, `.claude/skills/graphify/`, `.claude/settings.json` | Quy tắc "hỏi đồ thị trước" + hook nhắc agent dùng đồ thị trước khi grep/đọc file. Gõ `/graphify` để dùng skill. Hook tự dựng đồ thị khi mở phiên nếu chưa có. |
| Codex, Cursor, Aider, OpenCode… | `AGENTS.md` | Cùng bộ quy tắc ở dạng file hướng dẫn. |

Các hook trong `.claude/settings.json` **không báo lỗi** trên máy chưa cài Graphify: chúng chỉ chạy
khi có lệnh `graphify`, nếu không thì im lặng bỏ qua.

## 3. Lệnh hay dùng

```bash
graphify query "luồng tạo video Veo"        # tính năng trải trên nhiều file
graphify def FlowVeo                         # định nghĩa ở đâu (file:dòng)
graphify callers run_task --depth 3          # ai gọi hàm này (kèm kiểm tra chéo bằng rg)
graphify callees FlowVeo                     # hàm này gọi tới đâu
graphify affected "FlowVeo"                  # sửa nó thì ảnh hưởng tới đâu
graphify tests FlowVeo                       # test nào kiểm tra nó
graphify importers runner/veo_batch.py       # file nào import module này
graphify outline runner/veo_batch.py         # mục lục ký hiệu của một file
graphify path "MainWindow" "AppServer"       # đường nối giữa hai thành phần
graphify god-nodes                           # các "nút trung tâm" của kiến trúc
graphify cycles                              # import vòng
```

Tổng quan kiến trúc: `graphify-out/GRAPH_REPORT.md`. Xem trực quan: mở `graphify-out/graph.html`.

## 4. Giữ đồ thị luôn mới

| Khi nào | Cái gì cập nhật |
| --- | --- |
| Sau mỗi commit / checkout / merge / rebase | Git hook tự chạy (đã cài ở bước 1) |
| Mở phiên Claude Code mà chưa có đồ thị | Hook `SessionStart` tự dựng |
| Sửa mã mà chưa commit, hoặc sau `git pull` | Chạy tay: `graphify update .` |

`graphify update .` chỉ phân tích lại các file đã đổi. Nếu đổi tên/xoá nhiều mã khiến đồ thị nhỏ
đi đáng kể, dùng `graphify update . --force`.

## 5. Vì sao `graphify-out/` không được commit

Đồ thị nặng khoảng 30 MB và được ghi lại toàn bộ ở mỗi lần dựng, nên mỗi commit sẽ kéo theo một diff
lớn. Đồ thị dựng lại chỉ mất khoảng 10 giây và cho kết quả như nhau trên mọi máy, nên được xử lý giống `build/`:
nằm trong `.gitignore`, mỗi máy tự dựng.

## 6. Bảo mật

- `.graphifyignore` (cú pháp như `.gitignore`) loại khỏi đồ thị: `.env*`, khóa và chứng chỉ,
  file token/secret/credential, cookies, hồ sơ trình duyệt (Chrome/Playwright/Selenium), `data/`
  (SQLite `studio.sqlite3`, KeyVault), file tải xuống và media, `build/`, `dist/`, `.venv/`, cache.
  Graphify cũng tôn trọng `.gitignore`.
- Chế độ dùng ở đây là **AST cục bộ**: mã nguồn không gửi đi đâu. Đừng chạy
  `graphify extract . --backend …` hay `/graphify .` có phân tích ngữ nghĩa trên tài liệu nội bộ
  nếu không muốn gửi nội dung tài liệu tới nhà cung cấp AI.
- Khi thêm loại dữ liệu nhạy cảm mới (thư mục hồ sơ, file khóa…), thêm mẫu tương ứng vào
  `.graphifyignore`. Kiểm tra nhanh: `graphify extract . --code-only` in ra các đường dẫn bị bỏ qua.

## 7. Lưu ý

- **Đừng chạy lại** `graphify install --project` hay `graphify claude install`: chúng ghi đè
  `.claude/settings.json` bằng đường dẫn tuyệt đối của máy bạn (hook sẽ hỏng trên máy khác). Cấu
  hình trong repo đã được chỉnh để chạy trên mọi máy.
- Nâng cấp Graphify: đổi phiên bản mặc định trong `tools/graphify/setup.*`, chạy lại script, rồi
  chạy `graphify install --project` **trong một bản sao tạm** để lấy skill mới và chép riêng thư mục
  `.claude/skills/graphify/` sang repo.
- Gỡ bỏ: `graphify hook uninstall` (git hook), `uv tool uninstall graphifyy`, xoá `graphify-out/`.
