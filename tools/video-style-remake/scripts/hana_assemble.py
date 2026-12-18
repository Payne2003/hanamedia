r"""Bước ghép video HanaMedia theo nhịp Style DNA:
  python hana_assemble.py --job "D:\Edit\Kịch bản\<dự án>\hana_job.json" preview [--dna "D:\Edit\Style\<mẫu>\style_dna.json"]
  python hana_assemble.py --job "D:\Edit\Kịch bản\<dự án>\hana_job.json" approve
  python hana_assemble.py --job "D:\Edit\Kịch bản\<dự án>\hana_job.json" render [--dna "D:\Edit\Style\<mẫu>\style_dna.json"]

Tính năng:
- Đọc hana_job.json + Style\<mẫu>\style_dna.json (CHỈ ĐỌC nguồn, không sửa Video Mẫu / Soucre / Hana).
- Vẽ chữ / nhãn / CTA thành lớp PNG nền trong suốt từ HTML bằng Playwright (`omit_background=True`).
- Chồng lớp bằng FFmpeg, cắt/nối clip theo nhịp mẫu.
- DỪNG ở ảnh xem trước (`Final\<dự án>\preview\`) cho tới khi chạy `approve`.
- Trộn lời thoại + nhạc nền thương mại (ducking + `loudnorm -14 LUFS`).
- Xuất `Final\<dự án>\<tên>_v01.mp4` (tăng số phiên bản, không bao giờ ghi đè).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if (_REPO_ROOT / "runner" / "style_remake.py").is_file() and str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from runner.style_remake import approve_preview, assemble_final, generate_previews  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="Ghép video HanaMedia theo nhịp video mẫu (video-style-remake).")
    ap.add_argument("--job", required=True, help="Đường dẫn Kịch bản\\<dự án>\\hana_job.json")
    ap.add_argument("stage", choices=["preview", "approve", "render"], help="Bước chạy: preview | approve | render")
    ap.add_argument("--dna", help="Đường dẫn Style\\<mẫu>\\style_dna.json (tùy chọn)")
    ap.add_argument("--root", help="Thư mục làm việc gốc (mặc định suy từ --job)")
    ap.add_argument("--name", default="", help="Tên file xuất (mặc định tên dự án -> <tên>_v01.mp4)")
    a = ap.parse_args()

    if a.stage == "preview":
        res = generate_previews(a.job, work_root=a.root, style_dna=a.dna)
        print(json.dumps({
            "project": res["project"],
            "preview_dir": res["preview_dir"],
            "previews_count": len(res["previews"]),
            "contact_sheet": res["contact_sheet"],
            "overlay_renderer": res["overlay_renderer"],
            "next_step": "Xem ảnh trong preview_dir rồi mới chạy: approve -> render",
        }, ensure_ascii=False, indent=2))
    elif a.stage == "approve":
        marker = approve_preview(a.job, work_root=a.root)
        print(f"Đã duyệt preview: {marker}")
    elif a.stage == "render":
        res = assemble_final(a.job, work_root=a.root, style_dna=a.dna, output_name=a.name)
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
