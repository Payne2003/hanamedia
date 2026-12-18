# HanaMedia — hướng dẫn cho AI coding agent

## Knowledge Graph (Graphify)

Dự án dùng [Graphify](https://github.com/Graphify-Labs/graphify) làm bản đồ mã nguồn cho AI agent.
Graphify là **công cụ phát triển**, không thuộc ứng dụng HanaMedia: không thêm `graphifyy` vào
`requirements*.txt`, không import trong mã ứng dụng, không đưa `graphify-out/` hay `.claude/` vào
`packaging/HanaMedia.spec`.

Ưu tiên truy vấn đồ thị khi phân tích kiến trúc và trước khi sửa mã:

- Hiểu một tính năng trải qua nhiều file: `graphify query "<câu hỏi>"` (vd `"luồng tạo video Veo"`).
- Định vị chính xác: `graphify def NAME`, `graphify callers NAME`, `graphify callees NAME`,
  `graphify importers FILE`, `graphify outline FILE`, `graphify tests NAME`.
- **Trước khi đổi chữ ký hàm/lớp**: `graphify affected "NAME"` và `graphify callers NAME --depth 3`
  để biết mọi nơi bị ảnh hưởng; sau đó chạy các test liên quan (`graphify tests NAME`).
- Tổng quan kiến trúc: `graphify-out/GRAPH_REPORT.md`, `graphify god-nodes`.
- Chỉ đọc file nguồn ở đúng các dòng mà đồ thị trỏ tới.

`graphify-out/` được **gitignore** và dựng lại cục bộ trong ~10 giây (AST, không gọi AI, không cần
API key). Nếu `graphify-out/graph.json` chưa có hoặc đã cũ, chạy `graphify update .`. Sau khi sửa mã,
chạy `graphify update .` (git hook do `tools/graphify/setup.*` cài cũng tự làm việc này sau mỗi commit).
Nếu máy chưa có lệnh `graphify`, chạy `tools/graphify/setup.cmd` (Windows) hoặc
`sh tools/graphify/setup.sh`, hoặc bỏ qua và làm việc như bình thường.

Đồ thị không chứa dữ liệu người dùng: `.graphifyignore` loại `.env`, khóa/token, cookies, hồ sơ
trình duyệt, `data/` (SQLite, KeyVault), file tải xuống và thư mục build. Khi thêm loại dữ liệu nhạy
cảm mới, cập nhật `.graphifyignore`.

Đừng chạy lại `graphify install --project` hay `graphify claude install`: chúng ghi đè
`.claude/settings.json` bằng đường dẫn tuyệt đối của máy bạn. Hướng dẫn đầy đủ: `docs/graphify.md`.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

When the user types `/graphify`, use the installed graphify skill or instructions before doing anything else.

Rules:
- When graphify-out/graph.json exists, use the graph before your first grep, search or source-file read for a codebase question, and put this rule in every subagent prompt that explores code. For a precise structural lookup, run a terse `file:line` command — `graphify def NAME`, `graphify callers NAME` / `graphify callees NAME` (add `--depth 3` for callers of callers), `graphify chain FROM TO`, `graphify importers FILE`, `graphify tests NAME`, or `graphify outline FILE`; `callers` already cross-checks with rg, so do not grep again to confirm. Use `graphify query "<question>"` for a broad question about how a feature spans files. Read raw files only for the lines these commands point to. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. When the answer is under a Markdown heading, `graphify section "<heading>"` prints that section's text, so the .md need not be opened. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- Dirty graphify-out/ files are expected after hooks or incremental updates; dirty graph files are not a reason to skip graphify. Only skip graphify if the task is about stale or incorrect graph output, or the user explicitly says not to use it.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
- A committed graphify-out/graph.json is rewritten whole on every build, so a large diff to it in a pull request is expected. Do not flag it as churn or suggest skipping the graph rebuild or its hooks.
