"""Cầu nối với workflow "hanamedia-wildlife-workflow" chạy trong Claude desktop (không dùng Gemini / ChatGPT).

Workflow trao đổi qua một thư mục chung (mặc định ~/HanaMedia), được kết nối với Claude desktop:
- Tool chép video gốc vào  input/<ten-ngan>.mp4  (kèm  input/<ten-ngan>_cuts.txt  = điểm cắt FFmpeg của tool).
- Claude chạy workflow, ghi kết quả vào  output/<ten-ngan>/hanamedia_<ten-ngan>.json  (+ Wildlife_Prompts_EN_<ten-ngan>.txt).
- Tool đọc kết quả, đưa từng prompt vào hàng đợi Studio đúng thứ tự cảnh, đúng số giây từng cảnh.
Tool không gửi gì lên mạng ở bước này; chỉ đọc / ghi tệp trong thư mục chung.
"""
import hashlib
import json
import re
import shutil
import time
import unicodedata
import uuid
from pathlib import Path

VIDEO_TYPES = (".mp4", ".mov", ".mkv", ".webm")
MAX_SCENES = 2000
MAX_JSON = 20_000_000
_NAMESPACE = uuid.UUID("6f1c2b8e-4d1a-4c55-9a0e-6a2f3c1b9d70")


class BridgeError(ValueError):
    pass


def default_folder():
    return Path.home() / "HanaMedia"


def short_name(filename, strip_ext=True):
    """<ten-ngan> theo đúng quy ước của workflow: tên file bỏ đuôi, viết thường, không dấu, khoảng trắng → '-'."""
    raw = str(filename)
    stem = Path(raw).stem if strip_ext else raw
    stem = stem.replace("đ", "d").replace("Đ", "D")
    stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode("ascii").lower()
    stem = re.sub(r"\s+", "-", stem.strip())
    stem = re.sub(r"[^a-z0-9._-]", "", stem).strip(".-_")
    return stem[:80] or "video"


AGENTS_TEXT = """# Thư mục HanaMedia (dùng chung với tool HanaMedia)

Dành cho Claude hoặc Codex khi được yêu cầu "Chạy hanamedia-wildlife-workflow":
- Video cần làm nằm trong input/ (<ten-ngan>.mp4), kèm <ten-ngan>_cuts.txt (điểm cắt tool đo) nếu có.
- Nếu có thư mục input/<ten-ngan>_pack/ thì tool đã đo sẵn: shots.txt, sheets/*.jpg + sheets.txt (3 khung mỗi cảnh),
  sheet_matrix_manifest.json (ma trận tờ ảnh: cứ 3 ảnh liên tiếp cột 1–3 rồi cột 4–6, từng hàng từ trên xuống dưới = 1 cảnh / 1 prompt),
  motion.txt, groups.json (gộp cảnh 8–10 giây đúng script Lock 01). Dùng luôn các file này, không cần cài Python /
  opencv. Xem đủ TẤT CẢ các tờ ảnh trong sheets/. Khi chạy chế độ Ma trận Tờ ảnh (3 ảnh = 1 prompt), tạo ĐỦ 1 prompt cho mỗi cụm 3 ảnh không đen trong sheet_matrix_manifest.json, không bỏ sót cụm nào.
- Ghi kết quả BẮT BUỘC vào output/<ten-ngan>/: hanamedia_<ten-ngan>.json (+ Wildlife_Prompts_EN_<ten-ngan>.txt nếu cần).
  Mọi dự án trong output/ mặc định ở trạng thái CHƯA DUYỆT và đi vào trang Duyệt kịch bản trước khi đưa sang Studio.
  KHÔNG ghi kết quả (phân tích, prompt, hanamedia_*.json, kịch bản) vào input/ — input/ chỉ để đọc video và gói _pack của tool.
  KHÔNG tạo thêm thư mục thừa bên ngoài input/ và output/<ten-ngan>/.
- CHỈ TẠO PROMPT — KHÔNG TẠO ẢNH: Các workflow CHỈ phân tích video / tờ ảnh và xuất prompt văn bản (.json, .txt, .md, .srt).
  TUYỆT ĐỐI KHÔNG tự tạo hình ảnh, KHÔNG gọi công cụ tạo ảnh (AI/MCP/API), KHÔNG chạy Python/Pillow/FFmpeg/ImageMagick để vẽ hay cắt xuất file ảnh (.png, .jpg, .webp) và KHÔNG tạo thư mục anh-tham-chieu/ trong output/.
- hanamedia_<ten-ngan>.json: ghi rõ "aspect" (tỷ lệ khung hình video gốc từ input/<ten-ngan>_pack/video_spec.json, vd "16:9" hoặc "9:16") và mỗi cảnh trong "scenes" PHẢI có "scene", "aspect", "duration" (số giây) và "prompt" (tiếng Anh).
- THÔNG SỐ VIDEO TRONG TỪNG PROMPT (bắt buộc): Cuối mỗi prompt (cả trong JSON và file .txt) PHẢI ghi kèm tỷ lệ khung hình và thời lượng theo mẫu tiếng Anh tự nhiên: «Aspect ratio <16:9|9:16|1:1>, duration <số> seconds.» (ví dụ: «Aspect ratio 16:9, duration 8 seconds.»).
- Cảnh khó (hai con áp sát / giao nhau / bị che / chưa rõ chủ thể, hướng, kết quả tiếp xúc): XIN XEM KỸ, đừng đoán. Đọc
  input/<ten-ngan>_pack/REVIEW.md: ghi review_request.json → HanaMedia trích dải khung liên tiếp (ảnh lớn có giây thật) vào
  review/ + review_status.json → bạn ghi review_conclusions.json (kèm mức chắc chắn). Phân biệt "lao về phía" / "chạm" / "bắt
  giữ"; điểm tiếp xúc bị che = "chưa xác định tiếp xúc". Agent Viết prompt đọc review_handoff.md và giữ đúng mức chắc chắn đó.
- Trong hanamedia_<ten-ngan>.json thêm "character": tên nhân vật chính (tiếng Việt, vd "Báo mẹ và đàn con") — tool
  dùng để đặt tên thư mục kết quả.
- Khi dự án xong hoặc có video mới đưa vào, tool tự XÓA HẲN dự án cũ khỏi input/ (không giữ thư mục input-done/). Input/ có thể có NHIỀU
  video khi người dùng gửi hàng loạt: nếu người dùng nêu tên dự án (vd "cho dự án X") thì CHỈ làm video input/X.* và ghi
  kết quả vào output/X/, không đụng các video khác; không nêu tên thì làm video đang có trong input/ (nếu có nhiều video, hỏi lại).
"""


def ensure(folder):
    root = Path(folder).expanduser()
    for sub in ("input", "output"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    agents = root / "AGENTS.md"
    try:
        old = agents.read_text(encoding="utf-8") if agents.exists() else ""
    except OSError:
        old = AGENTS_TEXT
    if not old or (old != AGENTS_TEXT and old.startswith("# Thư mục HanaMedia (dùng chung")):  # bản cũ của tool → cập nhật
        try:
            agents.write_text(AGENTS_TEXT, encoding="utf-8", newline="\n")
        except OSError:
            pass
    return root


def write_cuts(target, cuts):
    """Bảng điểm cắt: mỗi dòng một số giây (dấu chấm thập phân)."""
    values = sorted({round(float(c), 3) for c in cuts if float(c) > 0})
    text = "# Điểm cắt cảnh do HanaMedia đo bằng FFmpeg (giây)\n" + "".join(f"{v:g}\n" for v in values)
    Path(target).write_text(text, encoding="utf-8", newline="\n")
    return len(values)


def plan_input_names(videos):
    """Sinh danh sách <ten-ngan> không trùng nhau cho một đợt nhiều video (tránh 'Đảo.mp4' ghi đè 'Dao.mp4')."""
    used = set()
    planned = []
    for video in videos:
        base = short_name(Path(str(video)).name)
        candidate = base
        index = 2
        while candidate in used:
            suffix = f"-{index}"
            candidate = f"{base[:max(1, 80 - len(suffix))]}{suffix}"
            index += 1
        used.add(candidate)
        planned.append(candidate)
    return planned


def send(folder, video, cuts=None, duration=None, pack=False, stop=None, status=lambda text: None, keep=None, precomputed=None, name=None):
    """Chép video vào input/ (tên chuẩn của workflow). cuts: danh sách giây đổi cảnh (None = để Claude tự dò).
    pack=True (cần cuts + duration): làm thêm input/<ten>_pack/ (tờ ảnh, shots, motion) cho Claude / Codex dùng luôn."""
    source = Path(video)
    if not source.is_file():
        raise BridgeError("Không thấy file video đã chọn.")
    if source.suffix.lower() not in VIDEO_TYPES:
        raise BridgeError("Workflow nhận video " + ", ".join(VIDEO_TYPES) + ".")
    root = ensure(folder)
    if name:
        raw_name = str(name)
        base = short_name(raw_name, strip_ext=Path(raw_name).suffix.lower() in VIDEO_TYPES)
    else:
        base = short_name(source.name)
    resolved_name = base
    if keep is not None or name:
        try:
            source_resolved = source.resolve()
        except OSError:
            source_resolved = None
        if keep is not None or name:
            idx = 2
            while True:
                existing_videos = [
                    p for p in (root / "input").glob(f"{resolved_name}.*")
                    if p.suffix.lower() in VIDEO_TYPES
                ]
                conflict = False
                for existing in existing_videos:
                    try:
                        if source_resolved is None or existing.resolve() != source_resolved:
                            conflict = True
                            break
                    except OSError:
                        conflict = True
                        break
                if not conflict:
                    break
                suffix = f"-{idx}"
                resolved_name = f"{base[:max(1, 80 - len(suffix))]}{suffix}"
                idx += 1
    target = root / "input" / f"{resolved_name}{source.suffix.lower()}"
    effective_keep = (set(keep) | {resolved_name}) if keep is not None else resolved_name
    archive_inputs(root, keep=effective_keep, source=source)  # keep: các video khác của cùng đợt gửi
    try:
        same = target.exists() and target.resolve() == source.resolve()
    except OSError:
        same = False
    if not same:
        for old in root.glob(f"input/{resolved_name}.*"):  # bản cũ cùng tên (đuôi khác) → bỏ để workflow không chạy trùng
            if old.suffix.lower() in VIDEO_TYPES and old != target:
                old.unlink(missing_ok=True)
        temporary = target.with_name(target.name + ".copying")
        shutil.copyfile(source, temporary)
        temporary.replace(target)
    cuts_file = root / "input" / f"{resolved_name}_cuts.txt"
    count = None
    if cuts is not None:
        count = write_cuts(cuts_file, cuts)
    else:
        cuts_file.unlink(missing_ok=True)
    packed = None
    pack_dir = root / "input" / f"{resolved_name}_pack"
    if pack and cuts is not None and duration:
        packed = build_pack(target, pack_dir, cuts, float(duration), stop, status, precomputed=precomputed)
    elif pack_dir.exists():
        shutil.rmtree(pack_dir, ignore_errors=True)
    return {"name": resolved_name, "video": str(target), "cuts": count, "folder": str(root), "pack": packed}


def input_group(path):
    """Dự án của một mục trong input/: <ten>.mp4, <ten>_cuts.txt/.csv, <ten>_pack/ → <ten>."""
    name = path.name
    if path.is_dir():
        return short_name(name[:-5] if name.endswith("_pack") else name)
    for tail in ("_cuts.txt", "_cuts.csv"):
        if name.endswith(tail):
            return short_name(name[:-len(tail)])
    if name.endswith(".copying"):
        return short_name(name[:-len(".copying")])
    return short_name(name)


def archive_inputs(root, keep=None, source=None, only=None):
    """Xóa hẳn các dự án cũ / đã hoàn thành khỏi input/ (KHÔNG tạo hay lưu lại trong thư mục input-done/)."""
    root = Path(root)
    removed = []
    try:
        items = list((root / "input").iterdir())
    except OSError:
        return removed
    for path in items:
        group = input_group(path)
        keeping = group in keep if isinstance(keep, (set, frozenset, list, tuple)) else group == keep
        if keeping or path.name.startswith(".") or (only is not None and group != only):
            continue
        try:
            if source is not None and path.resolve() == Path(source).resolve():
                continue  # người dùng chọn chính file trong input/: không xóa
        except OSError:
            pass
        try:
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
            if not path.exists():
                removed.append(group)
        except OSError:
            continue
    # Dọn thư mục input-done cũ nếu đang rỗng (không tạo lại bao giờ)
    legacy_done = root / "input-done"
    if legacy_done.is_dir():
        try:
            if not any(legacy_done.iterdir()):
                legacy_done.rmdir()
        except OSError:
            pass
    return sorted(set(removed))


MARKER = ".hanamedia-source"


def source_name(out_dir):
    """<ten-ngan> gốc của một thư mục output (thư mục đã đổi tên theo nhân vật giữ tên gốc trong .hanamedia-source)."""
    try:
        value = (Path(out_dir) / MARKER).read_text(encoding="utf-8").strip()
        if value:
            return value
    except OSError:
        pass
    return Path(out_dir).name


def _clean_label(text):
    text = re.sub(r"[*_`#|\[\]]+", " ", str(text or ""))
    text = re.sub(r'[<>:"/\\?*\x00-\x1f]+', " ", text)
    return re.sub(r"\s+", " ", text).strip(" .,-;")


def character(out_dir):
    """Tên nhân vật chính: "character" trong hanamedia_*.json, không có thì lấy từ bảng Bible nhân vật của bản phân tích."""
    out_dir = Path(out_dir)
    for file in sorted(out_dir.glob("hanamedia_*.json")):
        try:
            info = json.loads(file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if isinstance(info, dict):
            for key in ("character", "characters", "main_character", "animal", "species"):
                value = info.get(key)
                if isinstance(value, list):
                    value = ", ".join(str(v.get("name") if isinstance(v, dict) else v) for v in value[:3])
                label = _clean_label(value)
                if label:
                    return label[:60].rstrip(" ,")
    for file in sorted(out_dir.glob("phan-tich-canh_*.md")):
        try:
            lines = file.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        except OSError:
            continue
        names, inside, header = [], False, False
        for line in lines:
            if re.match(r"\s*#+\s|\s*\d+\.\s*\*\*|\s*\*\*\d", line) and "nhân vật" in line.lower():
                inside, header = True, False
                continue
            if inside and re.match(r"\s*#+\s", line):
                break
            if inside and line.strip().startswith("|"):
                cells = [c.strip() for c in line.strip().strip("|").split("|")]
                if not header:
                    header = True  # dòng tiêu đề bảng
                    continue
                if not cells or set(cells[0]) <= set("-: "):
                    continue
                label = _clean_label(cells[0])
                if label and label.lower() not in ("tên", "tên cố định", "nhân vật"):
                    names.append(label)
            elif inside and names and not line.strip():
                break
        if names:
            label = ", ".join(names[:3]) + (" …" if len(names) > 3 else "")
            return label[:60].rstrip(" ,")
    return ""


def label_outputs(folder, imported=None, settle=30):
    """Kết quả đã xong (có hanamedia_*.json, không ghi thêm trong settle giây) và chưa vào Studio: đổi tên thư mục
    output/<ten-ngan>/ thành "<Nhân vật> - <ten-ngan>" để dễ nhận ra dự án."""
    from .store import folder_name
    imported = imported or {}
    root = Path(folder).expanduser() / "output"
    renamed = []
    if not root.is_dir():
        return renamed
    for sub in sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))):
        if (sub / MARKER).exists():
            continue
        finals = sorted(sub.glob("hanamedia_*.json"))
        if not finals:
            continue
        try:
            newest = max(p.stat().st_mtime for p in sub.iterdir())
        except (OSError, ValueError):
            continue
        if time.time() - newest < settle:
            continue
        results = [p for p in [finals[0], *sorted(sub.glob("Wildlife_Prompts_EN_*.txt"))]]
        if any(imported.get(signature(p)) for p in results) or imported.get(folder_key(finals[0])):
            continue  # đã vào Studio: giữ tên để không nhập trùng
        label = character(sub)
        if not label or label.lower() in sub.name.lower():
            continue
        target = root / folder_name(f"{label} - {sub.name}")
        if target.exists():
            continue
        try:
            (sub / MARKER).write_text(sub.name, encoding="utf-8")
            sub.rename(target)
            renamed.append(target.name)
            archive_inputs(root.parent, only=sub.name)  # dự án đã xong: dọn khỏi input/ để lần chạy sau không làm lại
        except OSError:
            (sub / MARKER).unlink(missing_ok=True)
    return renamed


# File kết quả Agent đôi khi ghi nhầm vào input/ (hoặc input/<ten>_pack/): tool chuyển sang output/<ten>/.
RESULT_PATTERNS = (("hanamedia_", ".json"), ("Wildlife_Prompts_EN_", ".txt"), ("phan-tich-canh_", ".md"),
                   ("kich-ban_", ".md"), ("groups_", ".json"))


def _result_name(path):
    for head, tail in RESULT_PATTERNS:
        if path.name.startswith(head) and path.name.endswith(tail) and len(path.name) > len(head) + len(tail):
            return short_name(path.name[len(head):-len(tail)])
    return ""


def rescue_results(folder, settle=30):
    """Chuyển file kết quả Agent ghi nhầm vào input/ sang output/<ten>/ (không ghi đè bản mới hơn ở output). Trả về tên đã chuyển."""
    root = Path(folder).expanduser()
    inbox = root / "input"
    moved = []
    try:
        candidates = [p for p in inbox.iterdir() if p.is_file()]
        candidates += [p for d in inbox.iterdir() if d.is_dir() and d.name.endswith("_pack") for p in d.iterdir() if p.is_file()]
    except OSError:
        return moved
    now = time.time()
    for path in candidates:
        name = _result_name(path)
        if not name:
            continue
        try:
            if now - path.stat().st_mtime < settle:
                continue  # Agent có thể đang ghi dở
            target_dir = next((d for d in (root / "output").glob("*") if d.is_dir() and source_name(d) == name),
                              root / "output" / name)
            target = target_dir / path.name
            if target.exists() and target.stat().st_mtime >= path.stat().st_mtime:
                path.unlink()  # output đã có bản mới hơn: bỏ bản thừa ở input
                continue
            target_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(target))
            moved.append(name)
        except OSError:
            continue
    return sorted(set(moved))


def has_prompts(path):
    """Kết quả có ít nhất một prompt đọc được (không tính file JSON rỗng / sai mẫu)."""
    try:
        return bool(parse(path)["scene_count"])
    except (OSError, BridgeError):
        return False


def archive_finished(folder, settle=60):
    """Dự án đã có kết quả ở output/ (có prompt, không ghi thêm trong settle giây, không còn yêu cầu xem kỹ) → xóa hẳn các file của
    dự án đó khỏi input/ (KHÔNG chuyển sang input-done/). Trả về tên dự án đã xóa khỏi input/."""
    root = Path(folder).expanduser()
    try:
        groups = {input_group(p) for p in (root / "input").iterdir() if not p.name.startswith(".")}
    except OSError:
        return []
    done = []
    for path in result_files(root):
        name = source_name(path.parent)
        if name not in groups or review_pending(root, name):
            continue
        try:
            newest = max(p.stat().st_mtime for p in path.parent.iterdir())
        except (OSError, ValueError):
            continue
        if time.time() - newest < settle or not has_prompts(path):
            continue
        if archive_inputs(root, only=name):
            done.append(name)
    return done


SHEET_SCENES = 14   # 14 cảnh một tờ, mỗi cảnh 3 khung (đầu / giữa / cuối) giống sheets.py của kỹ năng phân tích
FRAME_W, FRAME_H = 256, 144


def scenes_from_cuts(cuts, duration):
    # 3 chữ số thập phân (mốc khung hình thật): làm tròn 2 chữ số có thể đẩy khung đầu cảnh sau sang cảnh trước
    bounds = [0.0] + sorted({round(float(c), 3) for c in cuts if 0.05 < float(c) < duration - 0.05}) + [round(duration, 3)]
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]


def motion_label(value):
    from .reverse_engineer import MOTION_FAST, MOTION_MEDIUM
    if value is None:
        return "không rõ"
    return "nhanh" if value >= MOTION_FAST else "vừa" if value >= MOTION_MEDIUM else "chậm" if value >= MOTION_MEDIUM / 3 else "tĩnh"


def group_shots(shots):
    """Gộp cảnh thành prompt 8–10 giây (prompt cuối tối đa 12, ngắn hơn 8 thì kéo cho đủ 8) — đúng thuật toán script
    Lock 01 của kỹ năng wildlife-motion-prompt-meta, để Codex trên máy không có Python dùng luôn groups.json."""
    shots = [(n + 1, float(a), float(b)) for n, (a, b) in enumerate(shots)]
    if not shots:
        return []
    total = shots[-1][2]
    bounds = sorted({a for _, a, _ in shots} | {total})

    def pick(start, low, high, target):
        candidates = [x for x in bounds if start + low - 1e-6 <= x <= start + high + 1e-6]
        return min(candidates, key=lambda x: abs(x - target)) if candidates else None
    groups, start = [], 0.0
    while True:
        rest = total - start
        if rest <= 12:
            groups.append((start, total))
            break
        if rest < 16:
            end = pick(start, 8, 10, start + 8) or start + 8
        elif rest < 18:
            end = pick(start, 8, rest - 8, start + 8) or start + 8
        elif rest <= 20:
            end = pick(start, 8, 10, start + rest / 2) or start + rest / 2
        else:
            end = pick(start, 8, 10, start + 10) or start + 10
        groups.append((start, end))
        start = end
    out = []
    for index, (gs, ge) in enumerate(groups, 1):
        segments = []
        for n, a, b in shots:
            a2, b2 = max(a, gs), min(b, ge)
            if b2 - a2 > 0.05:
                segments.append({"shot": n, "from": round(a2 - gs, 1), "to": round(b2 - gs, 1),
                                 "split": a < gs - 1e-6 or b > ge + 1e-6})
        real = round(ge - gs, 1)
        duration = max(real, 8.0)
        if duration > real and segments:
            segments[-1]["to"] = duration
        out.append({"prompt": index, "start": round(gs, 2), "end": round(ge, 2), "real_seconds": real, "duration": duration,
                    "padded_seconds": round(duration - real, 1), "source_shots": [x["shot"] for x in segments],
                    "segments": segments})
    return out


def build_pack(source, target, cuts, duration, stop=None, status=lambda text: None, precomputed=None):
    """Gói dữ liệu máy đo sẵn cho Claude / Codex (máy khách không cần Python, opencv):
    shots.txt (cảnh · đầu · cuối · dài), allcuts.txt, sheets/sNN.jpg + sheets.txt (vị trí từng cảnh trên tờ ảnh),
    frames.txt / frames.json (số cảnh + giây THẬT của từng ảnh), frame_pts.json, REVIEW.md (cách xin xem kỹ cảnh khó),
    motion.txt (độ chuyển động trong khung của từng cảnh, đo bằng sai khác khung hình).

    Khung hình lấy theo mốc hiển thị THẬT của từng khung (runner/frames.py), không theo "giây danh nghĩa": mỗi cảnh tối đa 3
    khung khác nhau theo thứ tự thời gian, đều nằm trong cảnh; cảnh chỉ có 1–2 khung thì ghi đúng số khung có được."""
    import concurrent.futures
    import os
    from . import frames as framelib
    from . import scene_review
    from . import video_tools as video
    from .reverse_engineer import frame_differences
    target = Path(target)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    (target / "sheets").mkdir(parents=True, exist_ok=True)
    frames = target / "frames"
    frames.mkdir()
    shots = scenes_from_cuts(cuts, duration)
    (target / "allcuts.txt").write_text("".join(f"{s:g}\n" for s, _ in shots[1:]), encoding="utf-8", newline="\n")
    (target / "shots.txt").write_text("\n".join(f"{i + 1}\t{s:.2f}\t{e:.2f}\t{e - s:.2f}" for i, (s, e) in enumerate(shots)) + "\n",
                                      encoding="utf-8", newline="\n")
    (target / "groups.json").write_text(json.dumps(group_shots(shots), ensure_ascii=False, indent=1), encoding="utf-8",
                                        newline="\n")
    pre_scores, pre_times = (precomputed if isinstance(precomputed, tuple) and len(precomputed) == 2 else (None, None))
    if pre_times:
        times = sorted(float(t) for t in pre_times if float(t) >= 0)
    else:
        status("Đọc mốc thời gian từng khung hình…")
        times = framelib.frame_pts(source, stop)
    if times:
        scene_review.write_json(target / scene_review.PTS_FILE, {"video": scene_review.video_signature(source), "times": times})

    index = []
    frame_rows = []   # mỗi cảnh: các khung thật đã chọn
    total = len(shots)
    shot_plans = []
    extract_jobs = []
    for number, (start, end) in enumerate(shots):
        if stop is not None and stop.is_set():
            raise BridgeError("Đã dừng.")
        if times:
            moments = framelib.pick_overview(times, start, end)
            valid = len(framelib.scene_frames_in(times, start, end))
        else:  # không đọc được mốc khung hình: lấy ba điểm khác nhau theo thời lượng (ghi rõ trong frames.json)
            span = max(end - start, 0.0)
            moments = sorted({round(start + span * f, 3) for f in ((.1, .5, .9) if span > .3 else (.5,))})
            valid = None
        shot_plans.append((number, start, end, moments, valid))
        for slot in range(3):
            out = frames / f"{number * 3 + slot:05d}.jpg"
            if slot < len(moments):
                extract_jobs.append((number, slot, moments[slot], out))

    extracted = {}
    if extract_jobs:
        workers = min(6, max(2, os.cpu_count() or 2))
        completed_count = 0
        total_jobs = len(extract_jobs)
        status(f"Trích {total_jobs} khung hình cho {total} cảnh…")

        def _extract_one(item):
            number, slot, moment, out = item
            if stop is not None and stop.is_set():
                return number, slot, out, None
            real = framelib.extract(source, moment, out, FRAME_W, FRAME_H)
            if real is not None:
                framelib.label(out, f"C{number + 1} {real:.2f}s", size=11)
            return number, slot, out, real

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_extract_one, job) for job in extract_jobs]
            for fut in concurrent.futures.as_completed(futs):
                if stop is not None and stop.is_set():
                    raise BridgeError("Đã dừng.")
                number, slot, out, real = fut.result()
                extracted[(number, slot)] = real
                completed_count += 1
                if completed_count % 24 == 0:
                    status(f"Trích khung hình {completed_count}/{total_jobs}…")

    for number, start, end, moments, valid in shot_plans:
        row = []
        for slot in range(3):
            out = frames / f"{number * 3 + slot:05d}.jpg"
            real = extracted.get((number, slot))
            if real is not None:
                row.append({"time": round(real, 3), "wanted": round(moments[slot], 3),
                            "verified": bool(times) and start - framelib.EPS <= real < end - framelib.EPS})
            elif not out.exists():  # cảnh ít khung (hoặc khung không đọc được): ô đen, KHÔNG nhân bản khung khác
                framelib.black_tile(out, FRAME_W, FRAME_H)
        names = {1: ("duy nhất",), 2: ("đầu", "cuối"), 3: ("đầu", "giữa", "cuối")}.get(len(row), ())
        for item, name in zip(row, names):
            item["slot"] = name
        frame_rows.append({"scene": number + 1, "start": start, "end": end, "valid_frames": valid, "frames": row})

    for sheet, first in enumerate(range(0, total, SHEET_SCENES)):
        group = shots[first:first + SHEET_SCENES]
        name = f"s{sheet + 1:02d}.jpg"
        sheet_out = target / "sheets" / name
        sheet_res = video.run(
            [
                video.ffmpeg(), "-v", "error", "-y", "-start_number", str(first * 3), "-i", str(frames / "%05d.jpg"),
                "-frames:v", "1", "-vf", f"tile=6x{(len(group) + 1) // 2}:padding=4:color=black", "-q:v", "4",
                str(sheet_out),
            ],
            120,
        )
        if sheet_res.returncode != 0 or not sheet_out.is_file() or sheet_out.stat().st_size == 0:
            raise BridgeError(f"FFmpeg không tạo được tờ ảnh {name}.")
        for offset, (start, end) in enumerate(group):
            row, half = divmod(offset, 2)
            index.append(f"{first + offset + 1}\t{name}\thàng {row + 1}\t{'cột 1–3 (trái)' if half == 0 else 'cột 4–6 (phải)'}"
                         f"\t{start:.2f}-{end:.2f}s")
    (target / "sheets.txt").write_text(
        "# Mỗi tờ: 2 cảnh một hàng, mỗi cảnh tối đa 3 khung khác nhau theo thứ tự thời gian (đầu · giữa · cuối cảnh; cảnh chỉ có "
        "1–2 khung thì ô còn lại để đen). Cột: cảnh · tờ · hàng · vị trí · giây. Giây THẬT của từng ảnh: xem frames.txt.\n"
        + "\n".join(index) + "\n", encoding="utf-8", newline="\n")
    # frames.txt / frames.json: số cảnh + giây thật + vị trí ô của TỪNG ảnh (gói cũ không có hai file này: vẫn đọc được bằng sheets.txt)
    text_rows = ["# cảnh · khung · giây thật (mốc hiển thị của khung) · tờ · hàng · cột · đã kiểm tra thuộc đúng cảnh · số khung hợp lệ của cảnh"]
    for number, entry in enumerate(frame_rows):
        sheet, offset = divmod(number, SHEET_SCENES)
        row, half = divmod(offset, 2)
        for slot, item in enumerate(entry["frames"]):
            item.update(sheet=f"s{sheet + 1:02d}.jpg", row=row + 1, col=1 + half * 3 + slot)
            text_rows.append(f"{entry['scene']}\t{item.get('slot', '?')}\t{item['time']:.3f}\ts{sheet + 1:02d}.jpg\thàng {row + 1}"
                             f"\tcột {item['col']}\t{'có' if item['verified'] else 'KHÔNG'}\t"
                             f"{'?' if entry['valid_frames'] is None else entry['valid_frames']}")
        if len(entry["frames"]) < 3:
            text_rows.append(f"{entry['scene']}\t(chỉ có {len(entry['frames'])} khung hợp lệ; ô còn lại trên tờ ảnh để đen)\t-\t-\t-\t-\t-\t"
                             f"{'?' if entry['valid_frames'] is None else entry['valid_frames']}")
    (target / "frames.txt").write_text("\n".join(text_rows) + "\n", encoding="utf-8", newline="\n")
    (target / "frames.json").write_text(json.dumps({"source": "pts" if times else "nominal", "scenes": frame_rows},
                                                   ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    shutil.rmtree(frames, ignore_errors=True)
    if pre_scores is not None and pre_times is not None:
        scores, mtimes = list(pre_scores), list(pre_times)
    else:
        status("Đo độ chuyển động từng cảnh…")
        try:
            scores, mtimes = frame_differences(source, stop)
        except Exception:
            scores, mtimes = [], []
    times = mtimes
    if scores and len(times) < len(scores) + 1:  # không đọc được mốc thời gian: chia đều theo thời lượng
        step = float(duration) / (len(scores) + 1)
        times = [i * step for i in range(len(scores) + 1)]
    lines = ["# cảnh · giây · chuyển động trong khung (sai khác khung hình trung bình / lớn nhất) · mức. Cắt cảnh không tính."]
    for number, (start, end) in enumerate(shots):
        values = [scores[i] for i in range(min(len(scores), len(times) - 1))
                  if start + 0.15 < times[i + 1] < end - 0.15]
        mean = sum(values) / len(values) if values else None
        peak = max(values) if values else None
        lines.append(f"{number + 1}\t{start:.1f}-{end:.1f}\t" + (f"tb={mean:.3f} max={peak:.3f}" if values else "na")
                     + f"\t{motion_label(mean)}")
    (target / "motion.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    from .sheet_matrix import build_pack_matrix_manifest
    try:
        vinfo = video.probe(source)
        vw, vh = int(vinfo.get("width") or 0), int(vinfo.get("height") or 0)
        vaspect = video.detect_aspect(vw, vh)
    except Exception:
        vw, vh, vaspect = 0, 0, "16:9"
    (target / "video_spec.json").write_text(
        json.dumps({"width": vw, "height": vh, "aspect": vaspect, "duration": round(float(duration), 2)}, ensure_ascii=False, indent=1),
        encoding="utf-8",
        newline="\n",
    )
    (target / "sheet_matrix_manifest.json").write_text(
        json.dumps(build_pack_matrix_manifest(shots, sheet_scenes=SHEET_SCENES, aspect=vaspect), ensure_ascii=False, indent=1),
        encoding="utf-8",
        newline="\n",
    )
    (target / "README.txt").write_text(
        "Dữ liệu HanaMedia đo sẵn cho video này (không cần Python / opencv):\n"
        f"- video_spec.json: thông số video gốc (tỷ lệ khung hình {vaspect}, kích thước {vw}x{vh}, tổng thời lượng {float(duration):.2f}s) — BẮT BUỘC đưa thông số tỷ lệ khung hình & thời lượng từng cảnh vào cuối mỗi prompt!\n"
        "- shots.txt: cảnh, giây đầu, giây cuối, độ dài (thay cho Bước 2–3 của kỹ năng phân tích).\n"
        "- sheets/*.jpg + sheets.txt: tờ ảnh liên hoàn, mỗi cảnh tối đa 3 khung KHÁC NHAU (đầu/giữa/cuối), mỗi ô có nhãn «C<cảnh> giây». Xem TẤT CẢ các tờ.\n"
        "- sheet_matrix_manifest.json: bảng ma trận tờ ảnh (cứ 3 ảnh liên tiếp: cột 1–3 rồi cột 4–6, hết hàng trên xuống hàng dưới = 1 prompt tạo video).\n"
        "- frames.txt / frames.json: số cảnh + giây thật + vị trí ô của từng ảnh (để đối chiếu diễn biến theo thứ tự thời gian).\n"
        "- motion.txt: độ chuyển động trong khung từng cảnh (tĩnh / chậm / vừa / nhanh). CHỈ là gợi ý chỗ cần xem: máy lia / rung làm cả khung đổi,\n"
        "  con vật động nhỏ vẫn có thể quan trọng dù điểm thấp.\n"
        "- groups.json: bảng gộp cảnh thành prompt 8–10 giây, tính đúng script Lock 01 (dùng khi máy không có Python).\n"
        "- REVIEW.md: cách xin HanaMedia trích ảnh liên tiếp để XEM KỸ một cảnh khó (ghi review_request.json), rồi ghi review_conclusions.json.\n",
        encoding="utf-8", newline="\n")
    try:
        (target / "REVIEW.md").write_text(scene_review.protocol(target.name, Path(source).name, video.ffmpeg()),
                                          encoding="utf-8", newline="\n")
    except Exception:
        pass
    return {"scenes": total, "sheets": (total + SHEET_SCENES - 1) // SHEET_SCENES}


def pending(folder):
    """Video đang chờ Claude xử lý (có trong input/ mà chưa có kết quả trong output/)."""
    root = Path(folder).expanduser()
    items = []
    outputs = {}
    if (root / "output").is_dir():
        for sub in (root / "output").iterdir():
            if sub.is_dir():
                outputs[source_name(sub)] = sub
    for path in sorted((root / "input").glob("*")) if (root / "input").is_dir() else []:
        if path.is_file() and path.suffix.lower() in VIDEO_TYPES:
            name = short_name(path.name)
            if not (outputs.get(name, root / "output" / name) / f"hanamedia_{name}.json").is_file():
                items.append({"name": name, "video": path.name, "cuts": (root / "input" / f"{name}_cuts.txt").is_file()})
    return items


def _number(value):
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) < 1e7 else None


def _prompt_lines(text):
    return [line.strip() for line in str(text).replace("\r\n", "\n").split("\n") if line.strip()]


def pack_lengths(shots_file):
    """Độ dài từng cảnh trong shots.txt do tool làm (dùng khi Claude / Codex chỉ trả file prompt .txt)."""
    try:
        rows = Path(shots_file).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for row in rows:
        parts = row.split("\t")
        if len(parts) >= 4 and _number(parts[3]) is not None:
            out.append(round(_number(parts[3]), 1))
    return out


def group_lengths(folder, pattern="groups_*.json"):
    """Độ dài từng prompt trong groups_<ten>.json (danh sách, hoặc {"groups": [...]}; mỗi phần tử có duration
    hoặc start/end)."""
    for file in sorted(Path(folder).glob(pattern)):
        try:
            data = json.loads(file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        items = data.get("groups") if isinstance(data, dict) else data
        if not isinstance(items, list):
            continue
        out = []
        for item in items:
            if not isinstance(item, dict):
                return []
            value = _number(item.get("duration"))
            if value is None and _number(item.get("start")) is not None and _number(item.get("end")) is not None:
                value = _number(item.get("end")) - _number(item.get("start"))
            out.append(round(value, 1) if value and value > 0 else None)
        return out
    return []


PROMPT_KEYS = ("prompt", "prompt_en", "english_prompt", "video_prompt", "muse_prompt", "prompt_text",
               "final_prompt", "en_prompt", "scene_prompt", "text", "visual_prompt", "veo_prompt",
               "prompt_vi", "vietnamese_prompt", "script", "noi_dung")
DURATION_KEYS = ("duration", "seconds", "duration_seconds", "duration_s", "length", "length_seconds", "secs")
TITLE_KEYS = ("title", "name", "title_vi", "scene_title", "heading")
TEXT_KEYS = ("description", "description_vi", "summary", "action", "content", "noi_dung")
IMAGE_KEYS = ("images", "reference_images", "ref_images", "refs", "image", "reference_image", "ref_image", "anh_tham_chieu")


def _first(item, keys):
    for key in keys:
        value = item.get(key)
        if isinstance(value, dict):  # vd "prompt": {"en": "...", "vi": "..."}
            value = value.get("en") or value.get("text") or value.get("prompt") or value.get("vi") or ""
        elif isinstance(value, list) and all(isinstance(x, str) for x in value):
            value = " ".join(x.strip() for x in value if x.strip())
        if value not in (None, "", [], {}):
            return value
    return None


def _image_entries(value):
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, dict):
        for key in ("token", "image", "path", "file", "src"):
            if isinstance(value.get(key), str) and value[key].strip():
                return [value[key].strip()]
        return []
    if isinstance(value, list):
        out = []
        for entry in value:
            out.extend(_image_entries(entry))
        return out
    return []


def extract_scene_images(item):
    """Lấy danh sách ảnh tham chiếu gắn riêng cho từng prompt (tối đa 10 ảnh: token 32 hex hoặc đường dẫn tương đối)."""
    if not isinstance(item, dict):
        return []
    found = []
    for key in IMAGE_KEYS:
        if key in item:
            found.extend(_image_entries(item.get(key)))
    ref = item.get("scene_ref")
    if isinstance(ref, dict) and ref.get("image"):
        found.extend(_image_entries(ref.get("image")))
    clean = []
    for entry in found:
        entry = re.sub(r"[\x00-\x1f]", "", str(entry)).strip()[:400]
        if entry and entry not in clean:
            clean.append(entry)
        if len(clean) >= 10:
            break
    return clean


def scene_list_from_json(data):
    """Đọc danh sách prompt từ JSON kết quả: hỗ trợ {"scenes": [...]}, {"prompts": [...]}, mảng trực tiếp [...],
    hoặc lồng trong data/script/acts."""
    if isinstance(data, list):
        return data, {}
    if isinstance(data, dict):
        for key in ("scenes", "prompts", "items", "shots"):
            if isinstance(data.get(key), list):
                return data[key], data
        for wrap in ("data", "script", "result"):
            nested = data.get(wrap)
            if isinstance(nested, dict):
                scenes, _ = scene_list_from_json(nested)
                if scenes is not None:
                    return scenes, data
        if isinstance(data.get("acts"), list):
            flat = []
            for act in data["acts"]:
                if isinstance(act, dict):
                    sub = act.get("scenes") or act.get("prompts")
                    if isinstance(sub, list):
                        flat.extend(sub)
            if flat:
                return flat, data
    return None, {}


def _range_seconds(value):
    """"0-8s", "00:00–00:08", "3.5 - 11" → số giây."""
    def sec(part):
        bits = [b for b in re.split(r":", part.strip()) if b]
        try:
            total = 0.0
            for bit in bits:
                total = total * 60 + float(bit.replace(",", "."))
            return total
        except ValueError:
            return None
    match = re.fullmatch(r"\s*([\d:.,]+)\s*s?\s*[-–—~]\s*([\d:.,]+)\s*s?\s*", str(value or ""))
    if not match:
        return None
    a, b = sec(match.group(1)), sec(match.group(2))
    return b - a if a is not None and b is not None and b > a else None


def normalize_scene(item):
    """Cảnh Agent viết với tên trường khác (hoặc chỉ là chuỗi prompt) → chuẩn hóa prompt + ảnh tham chiếu (images),
    không bắt buộc các trường phụ (duration, title, camera, description…)."""
    if isinstance(item, str):
        return {"prompt": item.strip(), "images": []}
    if not isinstance(item, dict):
        return item
    out = dict(item)
    explicit_empty_prompt = "prompt" in item and isinstance(item.get("prompt"), str) and not item.get("prompt").strip()
    for key, keys in (("prompt", PROMPT_KEYS), ("title", TITLE_KEYS), ("description", TEXT_KEYS)):
        if key == "prompt" and explicit_empty_prompt:
            continue
        if not str(out.get(key) or "").strip() or isinstance(out.get(key), (dict, list)):
            value = _first(item, keys)
            if value is not None:
                out[key] = value if isinstance(value, str) else str(value)
    if not explicit_empty_prompt and not str(out.get("prompt") or "").strip():
        fallback = _first(item, TEXT_KEYS)
        if fallback is not None:
            out["prompt"] = fallback if isinstance(fallback, str) else str(fallback)
    if _number(out.get("duration")) is None:
        value = _first(item, DURATION_KEYS)
        number = _number(value) if value is not None else None
        if number is None:
            number = _range_seconds(value) if value is not None else None
        if number is None:
            number = _range_seconds(item.get("time") or item.get("timecode") or item.get("range") or "")
        if number is not None:
            out["duration"] = round(number, 1)
    images = extract_scene_images(out)
    if images or "images" in out:
        out["images"] = images
    return out


def _clean_aspect(value):
    from .video_tools import ASPECTS
    text = str(value or "").strip()
    return text if text in ASPECTS else ""


def _pack_aspect(result_path):
    path = Path(result_path)
    if len(path.parents) <= 2:
        return ""
    spec_file = path.parents[2] / "input" / f"{source_name(path.parent)}_pack" / "video_spec.json"
    if not spec_file.is_file():
        return ""
    try:
        data = json.loads(spec_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return _clean_aspect(data.get("aspect")) if isinstance(data, dict) else ""


def parse(path):
    """Đọc hanamedia_<ten>.json (hoặc Wildlife_Prompts_EN_<ten>.txt). Mỗi prompt chỉ bắt buộc có prompt và tùy chọn
    ảnh tham chiếu (images). Trả về {name, aspect, scenes:[{scene, aspect, duration, prompt, images, …}], …}."""
    from .store import prompt_aspect
    path = Path(path)
    if path.stat().st_size > MAX_JSON:
        raise BridgeError("File kết quả quá lớn.")
    try:
        raw = path.read_text(encoding="utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise BridgeError(f"{path.name} không phải tệp UTF-8 hợp lệ ({exc.reason}).") from None
    scenes = []
    info = {}
    pack_aspect = _pack_aspect(path)
    doc_aspect = pack_aspect
    if path.suffix.lower() == ".json":
        try:
            loaded = json.loads(raw)
        except ValueError:
            raise BridgeError(f"{path.name} không phải JSON hợp lệ (có thể Claude đang ghi dở).") from None
        raw_scenes, info = scene_list_from_json(loaded)
        if raw_scenes is None:
            raise BridgeError(f"{path.name} thiếu danh sách scenes/prompts.")
        doc_aspect = _clean_aspect(info.get("aspect") or info.get("aspect_ratio")) or pack_aspect
        for index, item in enumerate(raw_scenes[:MAX_SCENES]):
            if not isinstance(item, (dict, str)):
                continue
            item = normalize_scene(item)
            prompt = " ".join(str(item.get("prompt") or "").split())
            if not prompt:
                continue
            duration = _number(item.get("duration"))
            if duration is None:
                start, end = _number(item.get("start")), _number(item.get("end"))
                duration = end - start if start is not None and end is not None else None
            scene_aspect = _clean_aspect(item.get("aspect") or item.get("aspect_ratio")) or prompt_aspect(prompt) or doc_aspect
            scene = item.get("scene")
            codes = item.get("characters") if isinstance(item.get("characters"), list) else []
            ref = item.get("scene_ref") if isinstance(item.get("scene_ref"), dict) else {}
            images = extract_scene_images(item)
            scenes.append({"scene": scene if isinstance(scene, int) else index + 1,
                           "aspect": scene_aspect,
                           "duration": round(duration, 1) if duration and duration > 0 else None, "prompt": prompt,
                           "images": images,
                           "characters": [c for c in dict.fromkeys(str(x).strip() for x in codes[:20]) if c],
                           # Reference Studio: mã cảnh ổn định + prompt / ảnh mở đầu riêng của cảnh (không bắt buộc)
                           "scene_code": " ".join(str(item.get("scene_code") or "").split())[:40],
                           "title": " ".join(str(item.get("title") or item.get("name") or "").split())[:200],
                           "scene_ref": {"prompt": " ".join(str(ref.get("prompt") or "").split())[:5000],
                                         "image": str(ref.get("image") or "").strip()[:400]}})
    else:
        lines = _prompt_lines(raw)[:MAX_SCENES]
        # Số giây từng dòng: groups_<ten>.json (workflow gộp cảnh thành prompt 8–10 giây) → shots.txt của gói tool,
        # nhưng chỉ khi số dòng khớp (không gán số giây của từng góc máy cho prompt đã gộp nhiều cảnh).
        lengths = group_lengths(path.parent)
        if len(lengths) != len(lines) and len(path.parents) > 2:
            lengths = group_lengths(path.parents[2] / "input" / f"{source_name(path.parent)}_pack", "groups.json")
        if len(lengths) != len(lines):
            lengths = pack_lengths(path.parents[2] / "input" / f"{source_name(path.parent)}_pack" / "shots.txt") \
                if len(path.parents) > 2 else []
        if len(lengths) != len(lines):
            lengths = []
        for index, line in enumerate(lines):
            scenes.append({"scene": index + 1, "aspect": prompt_aspect(line) or doc_aspect,
                           "duration": lengths[index] if index < len(lengths) else None,
                           "prompt": line, "images": []})
    if not scenes:
        raise BridgeError(f"{path.name} không có prompt nào.")
    if not doc_aspect:
        doc_aspect = next((s.get("aspect") for s in scenes if s.get("aspect")), "")
    name = path.parent.name
    characters = []
    for item in (info.get("characters") if isinstance(info.get("characters"), list) else [])[:60]:
        if isinstance(item, dict) and str(item.get("code") or item.get("name") or "").strip():
            characters.append({k: " ".join(str(item.get(k) or "").split())[:2000] for k in ("code", "name", "description", "image_prompt", "image")})
    return {"name": name, "file": str(path), "video": str(info.get("video") or ""), "aspect": doc_aspect,
            "scene_count": len(scenes),
            "duration": _number(info.get("duration")), "cut_source": str(info.get("cut_source") or ""), "scenes": scenes,
            "characters": characters}


IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp")


def resolve_scene_images(result_path, items, folder, limit=10):
    """Giải các mục ảnh tham chiếu của một prompt thành [('token', hex32) | ('path', Path)].
    Chặn path traversal: đường dẫn file phải nằm trong thư mục HanaMedia, định dạng ảnh hợp lệ, ≤ 10 MB."""
    root = Path(result_path).parent
    base = Path(folder).expanduser().resolve()
    resolved, seen = [], set()
    for entry in items or []:
        text = str(entry or "").strip()
        if not text:
            continue
        if re.fullmatch(r"[a-f0-9]{32}", text):
            key = ("token", text)
            if key not in seen:
                seen.add(key)
                resolved.append(key)
        else:
            for candidate in (root / text, root / "anh-tham-chieu" / text, base / text):
                try:
                    path = candidate.resolve()
                    ok = (path.is_file() and path.suffix.lower() in IMAGE_TYPES
                          and path.is_relative_to(base) and path.stat().st_size <= 10_000_000)
                except OSError:
                    ok = False
                if ok:
                    key = ("path", path)
                    if key not in seen:
                        seen.add(key)
                        resolved.append(key)
                    break
        if len(resolved) >= limit:
            break
    return resolved


def reference_files(result_path, characters, folder, limit=200):
    """Ảnh tham chiếu mà workflow đã tạo cho kết quả này: đường dẫn ghi trong characters[].image (tương đối với file JSON)
    và mọi ảnh trong thư mục anh-tham-chieu/ cạnh file JSON. Chỉ nhận file nằm trong thư mục HanaMedia, ≤ 10 MB.
    Trả về [(Path, mã nhân vật gợi ý hoặc None)]."""
    root = Path(result_path).parent
    base = Path(folder).expanduser().resolve()
    found, seen = [], set()

    def add(path, code=None):
        try:
            path = Path(path).resolve()
            ok = path.is_file() and path.suffix.lower() in IMAGE_TYPES and path.is_relative_to(base) and path.stat().st_size <= 10_000_000
        except OSError:
            return
        if ok and path not in seen and len(found) < limit:
            seen.add(path)
            found.append((path, code))
    for item in characters or []:
        if item.get("image"):
            add(root / item["image"], item.get("code") or item.get("name"))
    for sub in (root / "anh-tham-chieu", root):
        try:
            names = sorted(sub.iterdir()) if sub.is_dir() else []
        except OSError:
            names = []
        for path in names:
            add(path)
    return found


def result_files(folder):
    """Mỗi thư mục output/<ten>/: ưu tiên hanamedia_<ten>.json, không có thì Wildlife_Prompts_EN_<ten>.txt."""
    root = Path(folder).expanduser() / "output"
    found = []
    if not root.is_dir():
        return found
    for sub in sorted(p for p in root.iterdir() if p.is_dir()):
        jsons, texts = sorted(sub.glob("hanamedia_*.json")), sorted(sub.glob("Wildlife_Prompts_EN_*.txt"))
        if jsons and texts and not has_prompts(jsons[0]):
            found.append(texts[0])  # JSON không có prompt nào (sai mẫu): dùng bản prompt .txt cùng thư mục
        elif jsons or texts:
            found.append((jsons or texts)[0])
    return found


def signature(path):
    stat = Path(path).stat()
    return hashlib.sha1(f"{Path(path).resolve()}|{stat.st_size}|{int(stat.st_mtime)}".encode(), usedforsecurity=False).hexdigest()[:20]


def folder_key(path):
    """Khóa theo thư mục kết quả output/<ten>/: đã đưa một file của thư mục này (vd .txt) thì không tự đưa thêm file
    khác của cùng thư mục (vd .json ghi sau) → không nhân đôi prompt trong Studio."""
    return "d" + hashlib.sha1(str(Path(path).resolve().parent).encode(), usedforsecurity=False).hexdigest()[:19]


def batch_id(path):
    """Mã lượt Studio cố định theo file kết quả (cùng file → cùng mã: đưa lại không bị nhân đôi)."""
    return str(uuid.uuid5(_NAMESPACE, signature(path)))


def studio_prompt(scene, default_aspect="", default_duration=0):
    """Prompt đưa vào Studio: đảm bảo gắn đủ thông số video (tỷ lệ khung hình, thời lượng) khi có cấu hình / JSON.
    Với prompt cũ dạng «SCENE 1 | …» không có aspect thì giữ nguyên kiểu «SCENE 1 | Duration X seconds | …»."""
    from .store import ensure_prompt_video_spec, prompt_seconds
    prompt = scene["prompt"]
    aspect = _clean_aspect(scene.get("aspect") or default_aspect)
    duration = scene.get("duration") or default_duration
    match = re.match(r"(\s*SCENE\s+\d+\s*\|)", prompt, re.IGNORECASE)
    if match and not aspect:
        if duration and 1 <= duration <= 10 and not prompt_seconds(prompt):
            text = f"{duration:g}"
            prompt = match.group(1) + f" Duration {text} seconds |" + prompt[match.end():]
        return prompt
    return ensure_prompt_video_spec(prompt, aspect=aspect, duration=duration)


def results(folder, imported=None):
    """Danh sách kết quả của Claude (mới nhất trước) để hiện trên giao diện."""
    imported = imported or {}
    items = []
    for step in (rescue_results, lambda f: label_outputs(f, imported), archive_finished):
        try:
            step(folder)
        except OSError:
            pass
    for path in result_files(folder):
        review_state = script_review_state(path)
        approved = path.parent / "_review" / "approved.json"
        effective = approved if (review_state == "Approved" and approved.is_file()) else path
        try:
            data = parse(effective)
            data["name"] = path.parent.name
            error = ""
        except (OSError, BridgeError) as problem:
            data, error = {"name": path.parent.name, "scene_count": 0, "duration": None, "cut_source": ""}, str(problem)
        stat = effective.stat()
        sig = signature(effective)
        pending_reviews = review_pending(folder, source_name(path.parent))
        items.append({"name": data["name"], "file": path.name, "path": str(path), "scenes": data["scene_count"],
                      "review_pending": len(pending_reviews), "script_review": review_state,
                      "duration": data.get("duration"), "cut_source": data.get("cut_source", ""), "error": error,
                      "updated": stat.st_mtime, "signature": sig, "folder_key": folder_key(path),
                      "imported": bool(imported.get(sig)), "folder_imported": bool(imported.get(folder_key(path)))})
    items.sort(key=lambda item: -item["updated"])
    return items


def script_review_state(path):
    """Trạng thái «Duyệt kịch bản» (Skill Center) của một kết quả: "" (chưa mở bản duyệt) | "Reviewing" | "Approved"."""
    try:
        state = json.loads((Path(path).parent / "_review" / "state.json").read_text(encoding="utf-8"))
        return str(state.get("state") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def inside(folder, path):
    """Chỉ đọc file nằm trong output/ của thư mục chung."""
    root = (Path(folder).expanduser() / "output").resolve()
    target = Path(path).resolve()
    return target.is_file() and target.is_relative_to(root)


# ---- Không gian Agent 3D: tiến độ từng video qua các agent (đọc từ tệp trong input/ và output/) ----
AGENTS = (
    {"id": "tool", "name": "HanaMedia Tool", "role": "Chuẩn bị: chép video, đo điểm cắt, tờ ảnh, chuyển động, bảng gộp"},
    {"id": "analyst", "name": "Agent Phân tích", "skill": "phan-tich-video-doi-thu", "role": "Video gốc → bảng cảnh tiếng Việt"},
    {"id": "writer", "name": "Agent Viết prompt", "skill": "wildlife-motion-prompt-meta", "role": "Bảng cảnh → prompt 8–10 giây cho Meta Muse"},
    {"id": "conductor", "name": "Agent Điều phối", "skill": "hanamedia-wildlife-workflow", "role": "Nối hai agent, xuất file cho tool"},
    {"id": "studio", "name": "Studio · Muse", "role": "Hàng đợi tạo video trên Muse"},
)


def review_pending(folder, name):
    """Mã các yêu cầu xem kỹ cảnh khó của dự án <name> chưa có kết luận ([] nếu không có / gói cũ không có yêu cầu nào)."""
    from . import scene_review
    try:
        return scene_review.pending(Path(folder).expanduser() / "input" / f"{name}_pack")
    except Exception:
        return []


def progress(folder, imported=None, jobs=None):
    """Mỗi video: trạng thái từng agent (waiting / working / done / error). jobs: {batch: {status: số}} của Studio."""
    root = Path(folder).expanduser()
    imported, jobs = imported or {}, jobs or {}
    names = {}
    if (root / "input").is_dir():
        for path in (root / "input").iterdir():
            if path.is_file() and path.suffix.lower() in VIDEO_TYPES:
                names.setdefault(short_name(path.name), {})["video"] = path
    if (root / "output").is_dir():
        for path in (root / "output").iterdir():
            if path.is_dir() and not path.name.startswith(("_", ".")):
                names.setdefault(source_name(path), {})["out"] = path
    board = []
    for name, found in names.items():
        video, out = found.get("video"), found.get("out") or root / "output" / name
        has = lambda pattern: out.is_dir() and any(out.glob(pattern))
        analysis = has("phan-tich-canh_*.md")
        prompts = has("Wildlife_Prompts_EN_*.txt")
        final = has("hanamedia_*.json")
        started = out.is_dir() and any(out.iterdir())
        stages = {}
        stages["tool"] = "done" if video or analysis else "waiting"
        open_reviews = review_pending(root, name)
        # Bước phân tích chỉ xong khi mọi yêu cầu xem kỹ cảnh khó đã có kết luận (Agent Viết prompt đợi bản bàn giao đó)
        stages["analyst"] = ("working" if open_reviews and (analysis or started) else "done" if analysis
                             else "working" if started else "waiting")
        stages["writer"] = "done" if prompts else "working" if (analysis and not open_reviews) or has("groups_*.json") else "waiting"
        stages["conductor"] = "done" if final or (prompts and not video) else "working" if started else "waiting"
        files = result_files(root)
        result = next((f for f in files if f.parent == out), None)
        studio = {"total": 0, "done": 0, "running": 0, "error": 0, "waiting": 0}
        if result is not None:
            counts = jobs.get(batch_id(result), {})
            for key in studio:
                studio[key] = sum(counts.values()) if key == "total" else counts.get(key, 0)
            sig_done = imported.get(signature(result)) or imported.get(folder_key(result))
            if studio["total"] and studio["done"] + studio["error"] >= studio["total"]:
                stages["studio"] = "error" if studio["error"] and not studio["done"] else "done"
            elif studio["running"] or studio["total"]:
                stages["studio"] = "working"
            else:
                stages["studio"] = "working" if sig_done else "waiting"
        else:
            stages["studio"] = "waiting"
        updated = max((p.stat().st_mtime for p in [video, out] if p and p.exists()), default=0)
        order = ["tool", "analyst", "writer", "conductor", "studio"]
        done = sum(1 for k in order if stages[k] == "done")
        board.append({"name": out.name if out.is_dir() else name, "video": video.name if video else "", "stages": stages, "studio": studio,
                      "percent": round(100 * (done + 0.5 * sum(1 for k in order if stages[k] == "working")) / len(order)),
                      "updated": updated})
    board.sort(key=lambda item: -item["updated"])
    return board[:40]


def outline_source(folder, name):
    """File kịch bản của dự án <name> để tách sườn theo hồi: ưu tiên kich-ban_*.md, rồi hanamedia_*.json."""
    root = Path(folder).expanduser() / "output"
    if not root.is_dir():
        return None
    for sub in sorted(root.iterdir()):
        if not sub.is_dir() or sub.name.startswith(("_", ".")) or source_name(sub) != name:
            continue
        for pattern in ("kich-ban_*.md", "kich_ban_*.md", "hanamedia_*.json"):
            files = sorted(f for f in sub.glob(pattern) if f.is_file())
            if files:
                return files[0]
    return None


def project_done(folder, name, slug="wildlife", settle=20):
    """Workflow đã ghi xong kết quả cho dự án <name> chưa (dùng khi chạy trong cửa sổ trò chuyện, tool không biết lúc
    nào Claude / Codex xong): có file kết quả cuối và không ghi thêm trong settle giây."""
    root = Path(folder).expanduser() / "output"
    patterns = {"wildlife": ("hanamedia_*.json",), "universal": ("hanamedia_*.json",),
                "thoai-phim": ("thoai_*.json",)}.get(slug, ("*",))
    if not root.is_dir():
        return False
    for sub in root.iterdir():
        if not sub.is_dir() or sub.name.startswith(("_", ".")) or source_name(sub) != name:
            continue
        files = [f for pattern in patterns for f in sub.glob(pattern) if f.is_file() and f.name != "thoai_voice.json"]
        if not files or review_pending(folder, name):
            continue  # còn yêu cầu xem kỹ chưa có kết luận: chưa coi là xong
        try:
            newest = max(f.stat().st_mtime for f in sub.iterdir())
        except (OSError, ValueError):
            continue
        if time.time() - newest >= settle:
            return True
    return False
