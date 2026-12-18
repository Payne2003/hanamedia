r"""Chế độ HanaMedia (bản nâng cấp cho skill video-style-remake):
Gom 5 đầu vào để dựng lại clip Hana theo nhịp & phong cách video mẫu.

Đầu vào:
  --sample     video mẫu (.mp4)
  --hana       thư mục dự án đã xong trong HanaMedia\output\<dự án> (có hanamedia_*.json)
  --clips      thư mục chứa clip Studio đã tải về (.mp4). Bỏ trống -> tìm .mp4 ngay trong --hana
  --voice      thư mục lời thoại (.mp3/.wav/.m4a)
  --music      thư mục nhạc (.mp3/.wav/.m4a) — CHỈ dùng nhạc có bản quyền thương mại
  --dna        (tùy chọn) đường dẫn Style\<mẫu>\style_dna.json
  --label      (tùy chọn) chữ nhãn góc trên (HTML overlay trong suốt)
  --cta        (tùy chọn) chữ CTA cuối video (HTML overlay trong suốt)
  --root       thư mục làm việc (mặc định D:/Edit)

Ghi: Kịch bản\<dự án>\hana_job.json (CHỈ ĐỌC các thư mục nguồn, không sửa/xóa nguồn).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "runner" / "style_remake.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from runner.style_remake import setup_hana_job  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="Tạo Kịch bản/<dự-án>/hana_job.json từ 5 đầu vào HanaMedia.")
    ap.add_argument("--sample", required=True, help="Video mẫu (.mp4)")
    ap.add_argument("--hana", required=True, help="Thư mục dự án trong HanaMedia\\output\\<dự án>")
    ap.add_argument("--clips", help="Thư mục clip Studio (.mp4)")
    ap.add_argument("--voice", help="Thư mục lời thoại (.mp3/.wav)")
    ap.add_argument("--music", help="Thư mục nhạc thương mại (.mp3/.wav)")
    ap.add_argument("--dna", help="Đường dẫn Style\\<mẫu>\\style_dna.json (tùy chọn)")
    ap.add_argument("--label", default="", help="Nhãn góc trên (tùy chọn)")
    ap.add_argument("--cta", default="", help="CTA cuối video (tùy chọn)")
    ap.add_argument("--root", default="D:/Edit", help="Thư mục làm việc gốc (mặc định D:/Edit)")
    a = ap.parse_args()

    res = setup_hana_job(
        sample=a.sample,
        hana_dir=a.hana,
        clips_dir=a.clips,
        voice_dir=a.voice,
        music_dir=a.music,
        work_root=a.root,
        style_dna=a.dna,
        overlay_label=a.label,
        overlay_cta=a.cta,
    )
    print(f"Dự án: {res['project']}")
    print(f"  Cảnh: {res['total_scenes']}, khớp clip: {res['matched_scenes']}")
    if res["missing_scenes"]:
        print("  THIẾU clip cho cảnh:", res["missing_scenes"])
    print(f"  Lời thoại: {res['voice_count']} file, nhạc: {res['music_count']} file")
    print(f"  Style DNA: {res['style_dna'] or '(tự đo bằng FFmpeg khi preview)'}")
    print("  Đã ghi:", res["job_path"])
    print("\nCâu giao cho Claude Code:")
    print(" ", res["claude_prompt"])


if __name__ == "__main__":
    main()
