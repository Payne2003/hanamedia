#!/usr/bin/env sh
# Cài Graphify cho lập trình viên HanaMedia (macOS / Linux / Git Bash).
# Graphify là công cụ phát triển: KHÔNG thuộc ứng dụng, không vào requirements*.txt hay bộ cài.
#   sh tools/graphify/setup.sh            # cài + dựng Knowledge Graph + git hook tự cập nhật
#   GRAPHIFY_VERSION=0.9.140 sh tools/graphify/setup.sh   # đổi phiên bản
set -eu
GRAPHIFY_VERSION="${GRAPHIFY_VERSION:-0.9.131}"
ROOT=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$ROOT"

if ! command -v uv >/dev/null 2>&1; then
    echo "Chưa có uv. Cài theo https://docs.astral.sh/uv/ rồi chạy lại:"
    echo "  curl -LsSf https://astral.sh/uv/install.sh | sh"
    exit 1
fi

echo "==> Cài graphifyy==$GRAPHIFY_VERSION (gói chính thức, môi trường riêng của uv)"
uv tool install --upgrade "graphifyy==$GRAPHIFY_VERSION"
GRAPHIFY=$(command -v graphify || true)
[ -n "$GRAPHIFY" ] || GRAPHIFY="$(uv tool dir --bin)/graphify"
[ -x "$GRAPHIFY" ] || { echo "Không tìm thấy lệnh graphify. Chạy: uv tool update-shell rồi mở terminal mới."; exit 1; }

echo "==> Dựng Knowledge Graph (AST cục bộ, không gọi AI, không cần API key)"
"$GRAPHIFY" update .

echo "==> Cài git hook: tự cập nhật đồ thị sau commit / checkout / merge"
had_attrs=0; git ls-files --error-unmatch .gitattributes >/dev/null 2>&1 && had_attrs=1
"$GRAPHIFY" hook install
# graph.json không được commit nên không cần merge driver của Graphify
if [ "$had_attrs" = 0 ] && [ -f .gitattributes ] && ! grep -qv 'merge=graphify' .gitattributes; then
    rm -f .gitattributes
fi
git config --local --remove-section merge.graphify 2>/dev/null || true

echo
echo "Xong. Đồ thị nằm ở graphify-out/ (đã gitignore). Thử:"
echo "  graphify query \"luồng tạo video Veo\""
echo "  graphify def FlowVeo"
