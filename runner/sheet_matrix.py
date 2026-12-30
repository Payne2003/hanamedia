"""Sheet Matrix Prompt Engine — đọc tờ ảnh theo ma trận (mặc định cứ 3 ảnh = 1 prompt tạo video)
+ tự động lấy khung ảnh nét nhất trong cụm làm ảnh tham chiếu (`anh-tham-chieu/scene_NNN.jpg`).

Luồng chuẩn gọn thư mục:
- Quét ma trận (`inspect_sheets`) hoàn toàn trong bộ nhớ khi chỉ xem trước — KHÔNG sinh thư mục rác.
- Khi tạo prompt (`start_generate`):
  1. Cắt tạm 3 khung của từng cụm (đầu · giữa · cuối) vào thư mục làm việc tạm rồi xóa sạch ngay sau khi xong.
  2. Gửi dải 3 khung qua Vision AI / CLI thực tế để phân tích chính xác chủ thể, số lượng, góc máy,
     chuyển động 1→2→3, ánh sáng, phản lực vật lý và chọn khung nét nhất (`best_ref_frame`: 1/2/3).
  3. Xuất BẮT BUỘC vào `<workspace>/output/<slug>/`:
     - `hanamedia_<slug>.json` (mỗi cảnh có `prompt` + `images: ["anh-tham-chieu/scene_NNN.jpg"]`)
     - `<slug>_prompts.txt`
     - `anh-tham-chieu/scene_NNN.jpg`
  4. Tự động đăng ký trạng thái **Chưa duyệt (`Reviewing`)** để đưa vào Trang Duyệt Kịch Bản.
  5. Nếu nguồn tờ ảnh nằm trong `<workspace>/input/`, tự động **xóa hẳn** thư mục/file dự án đó khỏi `input/`
     (KHÔNG tạo hay chuyển sang `input-done/`).
"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageStat

from . import claude_bridge as bridge
from . import simple_prompt
from .ai_providers import ProviderAdapterRegistry

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

SYSTEM_PROMPT = (
    "You are a Master Film Director and AI Video Prompt Engineer for HanaMedia (Meta Muse / Google Veo / Seedance).\n"
    "You are given a 3-frame horizontal strip sliced from a contact sheet representing ONE continuous video shot:\n"
    "  - Frame 1 (LEFT): Opening state, subject placement, posture, camera framing.\n"
    "  - Frame 2 (MIDDLE): Peak mid-action motion, trajectory, subject/object interaction, camera tracking.\n"
    "  - Frame 3 (RIGHT): Climax / final state, physical reaction (dust, water spray, recoil, momentum).\n\n"
    "CRITICAL ANALYSIS RULES (OBSERVE ONLY WHAT IS VISIBLE — NEVER HALLUCINATE):\n"
    "1. Count and identify EVERY visible subject accurately (exact species/person/vehicle, colors, markings, size, orientation).\n"
    "2. Identify exact environment (terrain, foliage, weather, time of day, natural lighting) and shot framing (close-up / medium / wide + camera angle & motion).\n"
    "3. Trace the exact kinetic progression from Frame 1 -> Frame 2 -> Frame 3 (direction left-to-right / right-to-left / toward camera, speed, contact & physical reaction).\n"
    "4. If a frame is black padding (short scene with 1–2 frames), ignore the black tile and describe only the visible frames.\n"
    "5. Choose `best_ref_frame` (1, 2, or 3): pick the sharpest, clearest non-black frame showing the main subject(s) cleanly for Image-to-Video / Reference-to-Video.\n\n"
    "OUTPUT FORMAT (HanaMedia Simple Prompt — MUST FOLLOW STRICTLY):\n"
    "- Write ONE vivid, natural English prompt:\n"
    "  [One concise context sentence: exact subject(s) & count, setting, shot size & camera motion, realistic documentary/cinematic natural lighting, no color cast.] "
    "1. [Clear opening action from Frame 1.] 2. [Clear kinetic transition from Frame 2.] 3. [Clear climax/reaction from Frame 3.] "
    "Aspect ratio <16:9|9:16|1:1>, duration <N> seconds.\n"
    "- STRICTLY FORBIDDEN in `prompt`: NO 'SCENE 1', NO 'Setting:', NO 'Camera:', NO 'Action:', NO 'Style:', NO '|' pipes.\n"
    "- Return ONLY valid JSON:\n"
    "  {\"prompt\": \"...\", \"best_ref_frame\": 1, \"subject\": \"...\", \"action_summary\": \"...\", \"camera\": \"...\"}"
)


def _natural_key(path: Path) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", path.name)]


def collect_sheet_files(paths: list[str | Path]) -> tuple[list[Path], Path | None]:
    """Resolve user-supplied image files or folders (including `_pack` or `_pack/sheets`) into sorted sheet image paths."""
    found: list[Path] = []
    seen: set[str] = set()
    pack_dir: Path | None = None

    for raw in paths or []:
        s = str(raw or "").strip()
        if not s:
            continue
        p = Path(s).expanduser()
        if p.is_dir():
            sheets_sub = p / "sheets"
            scan_dir = sheets_sub if sheets_sub.is_dir() else p
            if sheets_sub.is_dir():
                pack_dir = p.resolve()
            elif (p.parent / "sheets.txt").is_file() or (p.parent / "shots.txt").is_file():
                pack_dir = p.parent.resolve()
            for child in sorted(scan_dir.iterdir(), key=_natural_key):
                if child.is_file() and child.suffix.lower() in IMAGE_EXTS:
                    key = str(child.resolve()).lower()
                    if key not in seen:
                        seen.add(key)
                        found.append(child.resolve())
        elif p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            rp = p.resolve()
            key = str(rp).lower()
            if key not in seen:
                seen.add(key)
                found.append(rp)
            if pack_dir is None:
                if (rp.parent / "sheets.txt").is_file() or (rp.parent / "shots.txt").is_file():
                    pack_dir = rp.parent
                elif (rp.parent.parent / "sheets.txt").is_file() or (rp.parent.parent / "shots.txt").is_file():
                    pack_dir = rp.parent.parent

    found.sort(key=_natural_key)
    return found, pack_dir


def _load_pack_metadata(pack_dir: Path | None) -> tuple[dict[str, int], dict[int, tuple[float, float, float]]]:
    """Read optional `sheets.txt` (max rows per sheet) and `shots.txt` (scene -> start, end, duration)."""
    sheet_rows: dict[str, int] = {}
    shots_map: dict[int, tuple[float, float, float]] = {}
    if not pack_dir:
        return sheet_rows, shots_map

    sheets_txt = pack_dir / "sheets.txt"
    if sheets_txt.is_file():
        try:
            for line in sheets_txt.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip() or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 3:
                    sname = parts[1].strip()
                    m = re.search(r"(\d+)", parts[2])
                    if sname and m:
                        r = int(m.group(1))
                        sheet_rows[sname] = max(sheet_rows.get(sname, 0), r)
        except OSError:
            pass

    shots_txt = pack_dir / "shots.txt"
    if shots_txt.is_file():
        try:
            for line in shots_txt.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip() or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 4:
                    try:
                        sc = int(parts[0])
                        st = float(parts[1])
                        en = float(parts[2])
                        dur = float(parts[3])
                        shots_map[sc] = (st, en, dur)
                    except ValueError:
                        continue
        except OSError:
            pass

    return sheet_rows, shots_map


def _detect_rows_from_image(img: Image.Image, cols: int) -> tuple[int, int]:
    """Detect row count & padding_px cleanly for both HanaMedia sheets (256x144 + 4px black pad) and general grids."""
    w, h = img.size
    if w <= 0 or h <= 0:
        return 1, 0

    for pad in (4, 2, 0):
        cell_w = (w - (cols - 1) * pad) / float(cols)
        if abs(cell_w - 256.0) <= 2.0:
            est_r = (h + pad) / (144.0 + pad)
            if abs(est_r - round(est_r)) <= 0.12 and round(est_r) >= 1:
                return int(round(est_r)), pad

    gray = img.convert("L")
    px = gray.load()
    if px is not None and h >= 60:
        sample_xs = [int(w * f) for f in (0.1, 0.25, 0.4, 0.55, 0.7, 0.85)]
        dark_ys = [
            y for y in range(2, h - 2)
            if max(px[x, y] for x in sample_xs) <= 14
        ]
        bands: list[tuple[int, int]] = []
        for y in dark_ys:
            if bands and y == bands[-1][1] + 1:
                bands[-1] = (bands[-1][0], y)
            else:
                bands.append((y, y))
        inner_bands = [b for b in bands if b[0] > 12 and b[1] < h - 12 and (b[1] - b[0] + 1) <= 14]
        if 1 <= len(inner_bands) <= 20:
            centers = [(a + b) / 2.0 for a, b in inner_bands]
            est_rows = len(centers) + 1
            step = h / float(est_rows)
            if all(abs(c - step * (i + 1)) <= step * 0.14 for i, c in enumerate(centers)):
                pad_px = max(0, int(round(sum(b - a + 1 for a, b in inner_bands) / len(inner_bands))))
                return est_rows, pad_px

    cell_w = w / float(max(1, cols))
    cell_h_16_9 = cell_w * 9.0 / 16.0
    rows = max(1, int(round(h / max(1.0, cell_h_16_9))))
    return rows, 0


def _is_black_tile(tile: Image.Image) -> bool:
    """Detect pure-black / empty padding tiles created when a scene has < 3 frames or trailing grid slots."""
    gray = tile.convert("L")
    stat = ImageStat.Stat(gray)
    mean_luma = float(stat.mean[0]) if stat.mean else 0.0
    extrema = gray.getextrema()
    max_luma = int(extrema[1]) if isinstance(extrema, tuple) else 0
    return mean_luma < 4.5 and max_luma < 24


def _crop_cell(img: Image.Image, row_idx: int, col_idx: int, rows: int, cols: int, pad: int) -> Image.Image:
    w, h = img.size
    cell_w = (w - max(0, cols - 1) * pad) / float(cols)
    cell_h = (h - max(0, rows - 1) * pad) / float(rows)
    x0 = max(0, int(round(col_idx * (cell_w + pad))))
    y0 = max(0, int(round(row_idx * (cell_h + pad))))
    x1 = min(w, int(round(x0 + cell_w)))
    y1 = min(h, int(round(y0 + cell_h)))
    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return Image.new("RGB", (max(4, int(cell_w)), max(4, int(cell_h))), (0, 0, 0))
    return img.crop((x0, y0, x1, y1)).convert("RGB")


def _stitch_horizontal_strip(tiles: list[Image.Image], pad: int = 4) -> Image.Image:
    if not tiles:
        return Image.new("RGB", (320, 180), (0, 0, 0))
    tw = max(t.width for t in tiles)
    th = max(t.height for t in tiles)
    total_w = tw * len(tiles) + pad * max(0, len(tiles) - 1)
    canvas = Image.new("RGB", (total_w, th), (0, 0, 0))
    for i, tile in enumerate(tiles):
        resized = tile if (tile.width == tw and tile.height == th) else tile.resize((tw, th), Image.Resampling.LANCZOS)
        canvas.paste(resized, (i * (tw + pad), 0))
    return canvas


def inspect_sheets(
    paths: list[str | Path],
    *,
    cols: int = 6,
    rows: int = 0,
    frames_per_prompt: int = 3,
    default_duration: float = 8.0,
    slice_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect contact sheets and partition every `frames_per_prompt` (default 3) consecutive tiles into 1 video prompt slot.

    When `slice_dir` is None, inspection runs purely in memory (creates ZERO temporary folders on disk).
    """
    cols = max(1, min(24, int(cols or 6)))
    frames_per_prompt = max(1, min(12, int(frames_per_prompt or 3)))
    rows_override = max(0, min(60, int(rows or 0)))
    default_dur = max(1.0, min(30.0, float(default_duration or 8.0)))

    sheet_files, pack_dir = collect_sheet_files(paths)
    if not sheet_files:
        raise ValueError("Chưa tìm thấy ảnh tờ ảnh hợp lệ (.jpg, .png, .webp) trong lựa chọn.")

    sheet_rows_meta, shots_meta = _load_pack_metadata(pack_dir)
    out_slice_dir = Path(slice_dir).expanduser().resolve() if slice_dir else None
    if out_slice_dir:
        out_slice_dir.mkdir(parents=True, exist_ok=True)

    sheet_summaries: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    prompt_idx = 0

    for sf in sheet_files:
        with Image.open(sf) as raw_img:
            img = raw_img.convert("RGB")
            w, h = img.size
            if rows_override > 0:
                detected_rows = rows_override
                pad_px = 4 if (cols == 6 and abs((w - 20) / 6.0 - 256.0) <= 2.0) else 0
            elif sf.name in sheet_rows_meta and sheet_rows_meta[sf.name] > 0:
                detected_rows = sheet_rows_meta[sf.name]
                pad_px = 4 if (cols == 6 and abs((w - 20) / 6.0 - 256.0) <= 2.0) else 0
            else:
                detected_rows, pad_px = _detect_rows_from_image(img, cols)

            cells: list[tuple[int, int]] = [
                (r, c) for r in range(detected_rows) for c in range(cols)
            ]

            sheet_group_count = 0
            for offset in range(0, len(cells), frames_per_prompt):
                chunk_coords = cells[offset:offset + frames_per_prompt]
                if not chunk_coords:
                    continue
                tiles = [_crop_cell(img, r, c, detected_rows, cols, pad_px) for r, c in chunk_coords]
                valid_tiles = [(idx + 1, t) for idx, t in enumerate(tiles) if not _is_black_tile(t)]
                if not valid_tiles:
                    continue

                prompt_idx += 1
                sheet_group_count += 1
                r_first, c_first = chunk_coords[0]
                r_last, c_last = chunk_coords[-1]
                if r_first == r_last:
                    pos_label = f"{sf.name} · Hàng {r_first + 1} · Ô {c_first + 1}–{c_last + 1}"
                else:
                    pos_label = f"{sf.name} · H{r_first + 1}:Ô{c_first + 1} → H{r_last + 1}:Ô{c_last + 1}"

                shot_info = shots_meta.get(prompt_idx)
                start_sec = round(shot_info[0], 2) if shot_info else None
                end_sec = round(shot_info[1], 2) if shot_info else None
                dur_sec = round(max(1.0, shot_info[2]), 1) if shot_info else round(default_dur, 1)

                strip_path = ""
                frame_paths: dict[int, str] = {}
                first_frame_path = ""
                if out_slice_dir is not None:
                    strip_img = _stitch_horizontal_strip(tiles, pad=4)
                    sp = out_slice_dir / f"prompt_{prompt_idx:04d}_strip.jpg"
                    strip_img.save(sp, format="JPEG", quality=92)
                    strip_path = str(sp)
                    for slot_num, tile_img in valid_tiles:
                        fp = out_slice_dir / f"prompt_{prompt_idx:04d}_frame{slot_num}.jpg"
                        tile_img.save(fp, format="JPEG", quality=92)
                        frame_paths[slot_num] = str(fp)
                    first_frame_path = frame_paths[valid_tiles[0][0]]

                groups.append({
                    "index": prompt_idx,
                    "scene": prompt_idx,
                    "sheet": sf.name,
                    "sheet_path": str(sf),
                    "row": r_first + 1,
                    "row_end": r_last + 1,
                    "col_start": c_first + 1,
                    "col_end": c_last + 1,
                    "frames_expected": len(chunk_coords),
                    "valid_frames": len(valid_tiles),
                    "label": pos_label,
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "duration": dur_sec,
                    "strip_path": strip_path,
                    "first_frame_path": first_frame_path,
                    "frame_paths": frame_paths,
                })

            sheet_summaries.append({
                "file": str(sf),
                "name": sf.name,
                "width": w,
                "height": h,
                "cols": cols,
                "rows": detected_rows,
                "padding_px": pad_px,
                "groups": sheet_group_count,
            })

    return {
        "schema_version": "1.0",
        "rule": f"{frames_per_prompt}_frames_per_prompt",
        "cols": cols,
        "rows_override": rows_override,
        "frames_per_prompt": frames_per_prompt,
        "pack_dir": str(pack_dir) if pack_dir else "",
        "sheets": sheet_summaries,
        "total_sheets": len(sheet_summaries),
        "total_groups": len(groups),
        "groups": groups,
    }


def build_pack_matrix_manifest(
    shots: list[tuple[float, float]],
    *,
    sheet_scenes: int = 14,
    frames_per_prompt: int = 3,
    cols: int = 6,
    aspect: str = "16:9",
) -> dict[str, Any]:
    """Generate `sheet_matrix_manifest.json` inside `input/<name>_pack/` so Agents know the exact 3-image matrix & video specs."""
    groups: list[dict[str, Any]] = []
    for idx, (start, end) in enumerate(shots):
        sheet_num, offset = divmod(idx, sheet_scenes)
        row_idx, half = divmod(offset, 2)
        c_start = 1 + half * frames_per_prompt
        c_end = c_start + frames_per_prompt - 1
        sname = f"s{sheet_num + 1:02d}.jpg"
        groups.append({
            "index": idx + 1,
            "scene": idx + 1,
            "sheet": sname,
            "row": row_idx + 1,
            "col_start": c_start,
            "col_end": c_end,
            "label": f"{sname} · Hàng {row_idx + 1} · Ô {c_start}–{c_end}",
            "start_sec": round(float(start), 3),
            "end_sec": round(float(end), 3),
            "aspect": aspect or "16:9",
            "duration": round(max(1.0, float(end) - float(start)), 1),
        })
    return {
        "schema_version": "1.0",
        "rule": f"{frames_per_prompt}_frames_per_prompt",
        "aspect": aspect or "16:9",
        "cols": cols,
        "frames_per_prompt": frames_per_prompt,
        "total_groups": len(groups),
        "groups": groups,
    }


def _clean_generated_prompt(
    raw_text: str,
    parsed: dict[str, Any],
    *,
    aspect: str = "16:9",
    duration: float = 0,
) -> tuple[str, str, str, int]:
    """Extract & sanitize the video prompt + best reference frame index (1/2/3) per HanaMedia simple_prompt rules."""
    from .store import ensure_prompt_video_spec
    prompt_val = ""
    subject_val = ""
    summary_val = ""
    best_frame = 1

    def _parse_best(obj: dict[str, Any]) -> int:
        try:
            v = int(obj.get("best_ref_frame") or 1)
            return v if 1 <= v <= 12 else 1
        except (TypeError, ValueError):
            return 1

    if isinstance(parsed, dict):
        prompt_val = str(parsed.get("prompt") or "").strip()
        subject_val = str(parsed.get("subject") or "").strip()
        summary_val = str(parsed.get("action_summary") or "").strip()
        best_frame = _parse_best(parsed)

    if not prompt_val:
        txt = str(raw_text or "").strip()
        txt = re.sub(r"^```(?:json|text)?\s*", "", txt, flags=re.I)
        txt = re.sub(r"\s*```$", "", txt)
        if txt.startswith("{") and txt.endswith("}"):
            try:
                obj = json.loads(txt)
                if isinstance(obj, dict):
                    prompt_val = str(obj.get("prompt") or "").strip()
                    subject_val = str(obj.get("subject") or subject_val).strip()
                    summary_val = str(obj.get("action_summary") or summary_val).strip()
                    best_frame = _parse_best(obj)
            except ValueError:
                pass
        if not prompt_val:
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip() and not ln.strip().startswith(("{", "}", '"subject"', '"camera"', '"best_ref_frame"'))]
            prompt_val = " ".join(lines).strip()

    prompt_val = simple_prompt.strip_header(prompt_val)
    prompt_val = re.sub(r"\s+", " ", prompt_val).strip()
    if prompt_val:
        prompt_val = simple_prompt.apply_style(prompt_val)
        prompt_val = ensure_prompt_video_spec(prompt_val, aspect=aspect, duration=duration)
        prompt_val = simple_prompt.english(prompt_val)
    return prompt_val, subject_val, summary_val, best_frame


def _select_vision_provider(registry: ProviderAdapterRegistry, requested: str = "auto") -> tuple[str, str]:
    """Pick a real configured AI provider capable of reading images (Vision API or CLI). Returns (provider_id, error_msg)."""
    req = str(requested or "auto").strip().lower()
    avail = {item["provider_id"]: item for item in registry.list_providers()}

    if req and req != "auto":
        info = avail.get(req)
        if info and info.get("available"):
            return req, ""
        return "", f"Provider '{req}' chưa sẵn sàng hoặc chưa cấu hình API key / CLI."

    for cand in ("gemini", "openai", "claude", "local_vision", "gemini_cli", "cli"):
        info = avail.get(cand)
        if info and info.get("available"):
            return cand, ""
    return "", (
        "Chưa có AI Provider có khả năng đọc ảnh nào sẵn sàng. "
        "Hãy cấu hình API Key (Gemini / OpenAI / Claude) trong Cài đặt, hoặc cài Gemini CLI / Claude Code / Codex."
    )


def _detect_input_group(paths: list[str | Path], workspace_root: Path | None) -> str:
    """If the sheets came from `<workspace>/input/<name>_pack/...`, return `<name>` so it can be deleted cleanly after completion."""
    if not workspace_root:
        return ""
    inbox = (workspace_root / "input").resolve()
    for raw in paths or []:
        try:
            p = Path(str(raw)).expanduser().resolve()
            rel = p.relative_to(inbox)
        except (OSError, ValueError):
            continue
        if rel.parts:
            return bridge.input_group(inbox / rel.parts[0])
    return ""


class SheetMatrixManager:
    """Thread-safe controller for inspecting contact sheets and generating all 3-frame matrix video prompts.

    - Writes cleanly ONLY to `<workspace>/output/<slug>/` (`hanamedia_<slug>.json`, `<slug>_prompts.txt`, `anh-tham-chieu/scene_NNN.jpg`).
    - Registers every finished output into Script Review (`Reviewing` / Chưa duyệt) via `on_review_register`.
    - Deletes temporary working slice directories immediately upon completion and cleans processed projects out of `input/`.
    """

    def __init__(self, data_dir: str | Path, provider_registry: ProviderAdapterRegistry | None = None):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.providers = provider_registry or ProviderAdapterRegistry(self.data_dir)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {
            "status": "idle",
            "job_id": "",
            "project_name": "",
            "provider": "auto",
            "active_provider": "",
            "style_hint": "",
            "total": 0,
            "done": 0,
            "failed": 0,
            "current_index": 0,
            "current_label": "",
            "error": "",
            "manifest": None,
            "results": [],
            "output_json": "",
            "output_txt": "",
            "review_state": "",
            "cleaned_input": [],
            "started_at": 0.0,
            "finished_at": 0.0,
        }

    def available_providers(self) -> list[dict[str, Any]]:
        out = []
        for item in self.providers.list_providers():
            pid = item.get("provider_id")
            if pid == "local_deterministic":
                continue
            out.append({
                "provider_id": pid,
                "name": item.get("name", pid),
                "available": bool(item.get("available")),
                "model": item.get("model", ""),
            })
        return out

    def status(self) -> dict[str, Any]:
        with self._lock:
            snap = dict(self._state)
            snap["results"] = [dict(r) for r in self._state.get("results") or []]
            snap["providers"] = self.available_providers()
            return snap

    def inspect(
        self,
        paths: list[str | Path],
        *,
        cols: int = 6,
        rows: int = 0,
        frames_per_prompt: int = 3,
        default_duration: float = 8.0,
    ) -> dict[str, Any]:
        # Pure in-memory inspection: never leaves temporary directories on disk!
        manifest = inspect_sheets(
            paths,
            cols=cols,
            rows=rows,
            frames_per_prompt=frames_per_prompt,
            default_duration=default_duration,
            slice_dir=None,
        )
        with self._lock:
            if self._state.get("status") != "running":
                self._state["manifest"] = manifest
                self._state["total"] = manifest["total_groups"]
                self._state["error"] = ""
        return manifest

    def stop(self) -> dict[str, Any]:
        self._stop.set()
        with self._lock:
            if self._state.get("status") == "running":
                self._state["status"] = "stopping"
        return self.status()

    def start_generate(
        self,
        paths: list[str | Path],
        *,
        cols: int = 6,
        rows: int = 0,
        frames_per_prompt: int = 3,
        provider: str = "auto",
        style_hint: str = "",
        default_duration: float = 8.0,
        project_name: str = "",
        output_root: str | Path | None = None,
        workspace_root: str | Path | None = None,
        on_review_register: Callable[[Path], str] | None = None,
        background: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise ValueError("Đang có một lượt tạo prompt từ tờ ảnh đang chạy. Hãy đợi xong hoặc bấm Dừng.")

        chosen_provider, err = _select_vision_provider(self.providers, provider)
        if err:
            raise ValueError(err)

        job_id = f"sm_{uuid.uuid4().hex[:10]}"
        ws_root = Path(workspace_root).expanduser().resolve() if workspace_root else None
        out_base = (
            Path(output_root).expanduser().resolve()
            if output_root
            else ((ws_root / "output") if ws_root else (bridge.default_folder() / "output"))
        )
        if ws_root is None and out_base.name == "output":
            ws_root = out_base.parent

        tmp_slice_dir = Path(tempfile.mkdtemp(prefix=f"hana_sm_{job_id}_"))
        try:
            manifest = inspect_sheets(
                paths,
                cols=cols,
                rows=rows,
                frames_per_prompt=frames_per_prompt,
                default_duration=default_duration,
                slice_dir=tmp_slice_dir,
            )
        except Exception:
            shutil.rmtree(tmp_slice_dir, ignore_errors=True)
            raise

        if manifest["total_groups"] == 0:
            shutil.rmtree(tmp_slice_dir, ignore_errors=True)
            raise ValueError("Không tìm thấy cụm ảnh hợp lệ (khác ô đen) nào trong tờ ảnh đã chọn.")

        first_sheet = Path(manifest["sheets"][0]["file"])
        # Derive clean project slug (prefer pack name if sheet is inside `<name>_pack/sheets/`)
        derived_name = ""
        if manifest.get("pack_dir"):
            pd_name = Path(manifest["pack_dir"]).name
            derived_name = pd_name[:-5] if pd_name.endswith("_pack") else pd_name
        proj_slug = bridge.short_name(project_name or derived_name or first_sheet.stem or f"sheet-{job_id}")
        base_slug, n = proj_slug, 2
        while (out_base / proj_slug / f"hanamedia_{proj_slug}.json").exists():
            proj_slug, n = f"{base_slug}-{n}", n + 1  # đã có kết quả cùng tên: không ghi đè
        out_dir = out_base / proj_slug
        input_group_to_clean = _detect_input_group(paths, ws_root)

        self._stop.clear()
        initial_results = [
            {
                "index": g["index"],
                "scene": g["scene"],
                "label": g["label"],
                "sheet": g["sheet"],
                "row": g["row"],
                "col_start": g["col_start"],
                "col_end": g["col_end"],
                "valid_frames": g["valid_frames"],
                "duration": g["duration"],
                "first_frame_path": "",
                "ref_image_rel": "",
                "best_ref_frame": 1,
                "status": "pending",
                "prompt": "",
                "subject": "",
                "action_summary": "",
                "error": "",
            }
            for g in manifest["groups"]
        ]

        with self._lock:
            self._state = {
                "status": "running",
                "job_id": job_id,
                "project_name": proj_slug,
                "provider": provider or "auto",
                "active_provider": chosen_provider,
                "style_hint": str(style_hint or "").strip(),
                "total": len(initial_results),
                "done": 0,
                "failed": 0,
                "current_index": 0,
                "current_label": "",
                "error": "",
                "manifest": manifest,
                "results": initial_results,
                "output_json": "",
                "output_txt": "",
                "review_state": "",
                "cleaned_input": [],
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _worker() -> None:
            prev_context = ""
            done_cnt = 0
            fail_cnt = 0
            ref_dir = out_dir / "anh-tham-chieu"
            try:
                for i, group in enumerate(manifest["groups"]):
                    if self._stop.is_set():
                        break
                    with self._lock:
                        self._state["current_index"] = group["index"]
                        self._state["current_label"] = group["label"]
                        self._state["results"][i]["status"] = "running"

                    strip_file = Path(group["strip_path"])
                    strip_bytes = strip_file.read_bytes() if strip_file.is_file() else b""
                    user_prompt = self._build_cell_prompt(
                        group=group,
                        total=manifest["total_groups"],
                        frames_per_prompt=frames_per_prompt,
                        style_hint=str(style_hint or "").strip(),
                        prev_context=prev_context,
                        strip_path=str(strip_file),
                        is_cli=chosen_provider in ("cli", "gemini_cli"),
                    )

                    resp: dict[str, Any] = {}
                    prompt_text = ""
                    subject = ""
                    summary = ""
                    best_frame = 1
                    last_err = ""
                    for attempt in range(2):
                        if self._stop.is_set():
                            break
                        resp = self.providers.invoke_structured(
                            "video_analysis",
                            system_prompt=SYSTEM_PROMPT,
                            user_prompt=user_prompt,
                            image_bytes=strip_bytes if chosen_provider not in ("cli", "gemini_cli") else None,
                            timeout_sec=75,
                            allow_network=True,
                            provider_override=chosen_provider,
                        )
                        if resp.get("ok"):
                            pack_aspect = "16:9"
                            if manifest.get("pack_dir"):
                                try:
                                    vspec = json.loads((Path(manifest["pack_dir"]) / "video_spec.json").read_text(encoding="utf-8"))
                                    if isinstance(vspec, dict) and vspec.get("aspect"):
                                        pack_aspect = str(vspec["aspect"])
                                except (OSError, ValueError):
                                    pass
                            prompt_text, subject, summary, best_frame = _clean_generated_prompt(
                                str(resp.get("content") or ""),
                                resp.get("parsed") if isinstance(resp.get("parsed"), dict) else {},
                                aspect=pack_aspect,
                                duration=float(group.get("duration") or 8),
                            )
                            if prompt_text:
                                break
                            last_err = "AI trả về nội dung rỗng."
                        else:
                            last_err = str(resp.get("error") or "Lỗi gọi AI provider.")
                        if attempt == 0 and not self._stop.is_set():
                            time.sleep(0.8)

                    # Copy the AI-selected sharpest frame (best_ref_frame) straight into output/<slug>/anh-tham-chieu/scene_NNN.jpg
                    saved_ref_abs = ""
                    saved_ref_rel = ""
                    if prompt_text:
                        fmap = group.get("frame_paths") or {}
                        chosen_src = fmap.get(best_frame) or group.get("first_frame_path") or ""
                        if chosen_src and Path(chosen_src).is_file():
                            ref_dir.mkdir(parents=True, exist_ok=True)
                            ref_name = f"scene_{int(group['scene']):03d}.jpg"
                            dest_ref = ref_dir / ref_name
                            shutil.copyfile(chosen_src, dest_ref)
                            saved_ref_abs = str(dest_ref)
                            saved_ref_rel = f"anh-tham-chieu/{ref_name}"

                    with self._lock:
                        row = self._state["results"][i]
                        if prompt_text:
                            row["status"] = "done"
                            row["prompt"] = prompt_text
                            row["subject"] = subject
                            row["action_summary"] = summary
                            row["best_ref_frame"] = best_frame
                            row["first_frame_path"] = saved_ref_abs
                            row["ref_image_rel"] = saved_ref_rel
                            row["error"] = ""
                            done_cnt += 1
                            prev_context = f"Scene {group['index']}: subject={subject or 'same'}; action={summary or prompt_text[:140]}"
                        else:
                            row["status"] = "failed"
                            row["error"] = last_err or "Không sinh được prompt cho cụm ảnh này."
                            fail_cnt += 1
                        self._state["done"] = done_cnt
                        self._state["failed"] = fail_cnt

                out_json, out_txt = self._write_outputs(out_dir, proj_slug, manifest)
                review_state = ""
                if out_json is not None and on_review_register is not None:
                    try:
                        review_state = str(on_review_register(out_json) or "Reviewing")
                    except Exception:
                        review_state = ""
                cleaned_input: list[str] = []
                if out_json is not None and not self._stop.is_set() and input_group_to_clean and ws_root:
                    cleaned_input = bridge.archive_inputs(ws_root, only=input_group_to_clean)

                with self._lock:
                    self._state["output_json"] = str(out_json) if out_json else ""
                    self._state["output_txt"] = str(out_txt) if out_txt else ""
                    self._state["review_state"] = review_state
                    self._state["cleaned_input"] = cleaned_input
                    self._state["finished_at"] = time.time()
                    if self._stop.is_set():
                        self._state["status"] = "stopped"
                    elif done_cnt == 0 and fail_cnt > 0:
                        self._state["status"] = "failed"
                        self._state["error"] = "Không tạo được prompt nào — kiểm tra API key / kết nối AI provider."
                    elif fail_cnt > 0:
                        self._state["status"] = "completed_with_errors"
                    else:
                        self._state["status"] = "completed"
            except Exception as exc:
                with self._lock:
                    self._state["status"] = "failed"
                    self._state["error"] = str(exc)[:300]
                    self._state["finished_at"] = time.time()
            finally:
                # Always remove temporary slice folder — never leave junk directories behind!
                shutil.rmtree(tmp_slice_dir, ignore_errors=True)

        if background:
            t = threading.Thread(target=_worker, name=f"sheet-matrix-{job_id}", daemon=True)
            with self._lock:
                self._thread = t
            t.start()
        else:
            _worker()
        return self.status()

    @staticmethod
    def _build_cell_prompt(
        *,
        group: dict[str, Any],
        total: int,
        frames_per_prompt: int,
        style_hint: str,
        prev_context: str,
        strip_path: str,
        is_cli: bool,
    ) -> str:
        lines = [
            f"Matrix Cell: Prompt {group['index']} of {total} ({group['label']}).",
            f"This strip contains {group['valid_frames']} visible frame(s) out of {frames_per_prompt} slots (Frame 1 LEFT = start, Frame 2 MIDDLE = mid-action, Frame 3 RIGHT = end).",
            f"Target video clip duration: {group['duration']} seconds.",
        ]
        if group.get("start_sec") is not None and group.get("end_sec") is not None:
            lines.append(f"Source time range: {group['start_sec']:.2f}s - {group['end_sec']:.2f}s.")
        if style_hint:
            lines.append(f"User style guidance: {style_hint}")
        if prev_context:
            lines.append(f"Continuity from previous scene (keep matching species/characters & environment when same scene continues): {prev_context}")
        if is_cli and strip_path:
            lines.append(f"IMPORTANT: Open and inspect the local 3-frame strip image at path: {strip_path}")
        lines.append(
            "Write ONE high-precision English video generation prompt in HanaMedia Simple Prompt format "
            "(1 vivid context sentence + 2-3 numbered action beats '1. ... 2. ... 3. ...') and pick `best_ref_frame` (1, 2, or 3). "
            "Return JSON: {\"prompt\": \"...\", \"best_ref_frame\": 1, \"subject\": \"...\", \"action_summary\": \"...\", \"camera\": \"...\"}."
        )
        return "\n".join(lines)

    def _write_outputs(self, out_dir: Path, proj_slug: str, manifest: dict[str, Any]) -> tuple[Path | None, Path | None]:
        with self._lock:
            results = [dict(r) for r in self._state.get("results") or []]
        completed = [r for r in results if r.get("prompt")]
        if not completed:
            return None, None
        out_dir.mkdir(parents=True, exist_ok=True)

        scenes = []
        for r in completed:
            ref_rel = str(r.get("ref_image_rel") or "").strip()
            scenes.append({
                "scene": r["scene"],
                "duration": r["duration"],
                "prompt": r["prompt"],
                "images": [ref_rel] if ref_rel else [],
                "matrix_cell": r["label"],
                "best_ref_frame": int(r.get("best_ref_frame") or 1),
            })
        payload = {
            "name": proj_slug,
            "source": "sheet_matrix",
            "rule": manifest.get("rule", "3_frames_per_prompt"),
            "frames_per_prompt": manifest.get("frames_per_prompt", 3),
            "total_sheets": manifest.get("total_sheets", 0),
            "scenes": scenes,
        }
        out_json = out_dir / f"hanamedia_{proj_slug}.json"
        out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")

        out_txt = out_dir / f"{proj_slug}_prompts.txt"
        out_txt.write_text("\n".join(r["prompt"].replace("\n", " ").strip() for r in completed) + "\n", encoding="utf-8", newline="\n")
        return out_json, out_txt
