"""Sheet Matrix Prompt Engine — đọc tờ ảnh theo ma trận (mặc định cứ 3 ảnh = 1 prompt tạo video).

Hỗ trợ cả:
- Tờ ảnh chuẩn của HanaMedia (`input/<ten>_pack/sheets/s01.jpg`, `s02.jpg`, ...: 6 cột × 7 hàng,
  mỗi hàng 2 cụm × 3 khung: cột 1–3 là cảnh trái, cột 4–6 là cảnh phải).
- Bất kỳ ảnh lưới / storyboard / contact sheet nào do người dùng chọn (tự nhận diện số hàng hoặc
  cho phép chỉnh số cột, số hàng, số ảnh mỗi prompt).

Mỗi cụm 3 ảnh không đen được cắt thành dải 3 khung ngang (Khung 1 đầu · Khung 2 giữa · Khung 3 cuối)
và gửi qua Vision AI / CLI thực tế (Gemini / OpenAI / Claude / Local Vision / Gemini CLI / Claude Code / Codex)
để sinh ĐỦ 100% prompt tạo video theo kiểu đơn giản chuẩn HanaMedia (`runner/simple_prompt.py`).
Không bao giờ sinh prompt giả khi chưa cấu hình AI provider.
"""
from __future__ import annotations

import io
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

from . import claude_bridge as bridge
from . import simple_prompt
from .editor.studio_v2.providers import ProviderAdapterRegistry

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

SYSTEM_PROMPT = (
    "You are an expert AI Video Prompt Director for HanaMedia (Meta Muse / Google Veo / Seedance).\n"
    "You are given a 3-frame horizontal strip sliced from a contact sheet (Frame 1 = start, Frame 2 = middle, Frame 3 = end) "
    "representing ONE video shot.\n"
    "Observe ONLY what is actually visible across the 3 frames left-to-right and write ONE concise, vivid English video prompt "
    "in HanaMedia Simple Prompt style:\n"
    "1. Start with ONE natural context sentence: exact subject(s) and count, location/environment, shot size & camera motion, "
    "realistic natural lighting (no artificial color cast).\n"
    "2. Follow immediately with 2 to 3 numbered action beats ('1. ... 2. ... 3. ...') tracing the continuous motion from "
    "Frame 1 -> Frame 2 -> Frame 3.\n"
    "3. STRICTLY FORBIDDEN: Do NOT include 'SCENE 1', 'Duration:', 'Setting:', 'Camera:', 'Action:', 'Style:', or '|' pipes.\n"
    "4. If a frame is black padding (fewer than 3 frames exist), ignore the black tile and describe only the visible frames.\n"
    "5. Output ONLY valid JSON with keys: {\"prompt\": \"...\", \"subject\": \"...\", \"action_summary\": \"...\", \"camera\": \"...\"}."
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
            # If user picked `<name>_pack`, dive into `<name>_pack/sheets`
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

    # Exact match for HanaMedia `build_pack` tile=6xR:padding=4:color=black (FRAME_W=256, FRAME_H=144)
    # FFmpeg tile filter: total_w = cols * tile_w + (cols - 1) * pad; total_h = rows * tile_h + (rows - 1) * pad
    # (or with outer margin: total_w = cols * tile_w + (cols + 1) * pad)
    for pad in (4, 2, 0):
        cell_w = (w - (cols - 1) * pad) / float(cols)
        if abs(cell_w - 256.0) <= 2.0:
            est_r = (h + pad) / (144.0 + pad)
            if abs(est_r - round(est_r)) <= 0.12 and round(est_r) >= 1:
                return int(round(est_r)), pad

    # Try dark horizontal grid-line detection (projection of grayscale row means)
    gray = img.convert("L")
    px = gray.load()
    if px is not None and h >= 60:
        sample_xs = [int(w * f) for f in (0.1, 0.25, 0.4, 0.55, 0.7, 0.85)]
        dark_ys = [
            y for y in range(2, h - 2)
            if max(px[x, y] for x in sample_xs) <= 14
        ]
        # Group contiguous dark y lines into horizontal divider bands
        bands: list[tuple[int, int]] = []
        for y in dark_ys:
            if bands and y == bands[-1][1] + 1:
                bands[-1] = (bands[-1][0], y)
            else:
                bands.append((y, y))
        # Filter out outer borders and overly thick black regions (e.g. empty black tiles)
        inner_bands = [b for b in bands if b[0] > 12 and b[1] < h - 12 and (b[1] - b[0] + 1) <= 14]
        if 1 <= len(inner_bands) <= 20:
            centers = [(a + b) / 2.0 for a, b in inner_bands]
            est_rows = len(centers) + 1
            step = h / float(est_rows)
            if all(abs(c - step * (i + 1)) <= step * 0.14 for i, c in enumerate(centers)):
                pad_px = max(0, int(round(sum(b - a + 1 for a, b in inner_bands) / len(inner_bands))))
                return est_rows, pad_px

    # Fallback: assume standard 16:9 video frame cells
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
    """Inspect contact sheets and partition every `frames_per_prompt` (default 3) consecutive tiles into 1 video prompt slot."""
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

            # Build flat list of cell coords in reading order (row-major: left->right, top->bottom)
            cells: list[tuple[int, int]] = [
                (r, c) for r in range(detected_rows) for c in range(cols)
            ]

            sheet_group_count = 0
            for offset in range(0, len(cells), frames_per_prompt):
                chunk_coords = cells[offset:offset + frames_per_prompt]
                if not chunk_coords:
                    continue
                tiles = [_crop_cell(img, r, c, detected_rows, cols, pad_px) for r, c in chunk_coords]
                non_black = [t for t in tiles if not _is_black_tile(t)]
                if not non_black:
                    # Skip trailing all-black padding cells (e.g. odd scene count on last row)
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
                first_frame_path = ""
                if out_slice_dir is not None:
                    strip_img = _stitch_horizontal_strip(tiles, pad=4)
                    sp = out_slice_dir / f"prompt_{prompt_idx:04d}_strip.jpg"
                    strip_img.save(sp, format="JPEG", quality=92)
                    strip_path = str(sp)
                    fp = out_slice_dir / f"prompt_{prompt_idx:04d}_frame1.jpg"
                    non_black[0].save(fp, format="JPEG", quality=92)
                    first_frame_path = str(fp)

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
                    "valid_frames": len(non_black),
                    "label": pos_label,
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                    "duration": dur_sec,
                    "strip_path": strip_path,
                    "first_frame_path": first_frame_path,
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
) -> dict[str, Any]:
    """Generate `sheet_matrix_manifest.json` inside `input/<name>_pack/` so Agents know the exact 3-image matrix."""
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
            "duration": round(max(1.0, float(end) - float(start)), 1),
        })
    return {
        "schema_version": "1.0",
        "rule": f"{frames_per_prompt}_frames_per_prompt",
        "cols": cols,
        "frames_per_prompt": frames_per_prompt,
        "total_groups": len(groups),
        "groups": groups,
    }


def _clean_generated_prompt(raw_text: str, parsed: dict[str, Any]) -> tuple[str, str, str]:
    """Extract & sanitize the video prompt according to HanaMedia simple_prompt rules."""
    prompt_val = ""
    subject_val = ""
    summary_val = ""
    if isinstance(parsed, dict):
        prompt_val = str(parsed.get("prompt") or "").strip()
        subject_val = str(parsed.get("subject") or "").strip()
        summary_val = str(parsed.get("action_summary") or "").strip()

    if not prompt_val:
        txt = str(raw_text or "").strip()
        # Strip markdown fences if model wrapped JSON or text
        txt = re.sub(r"^```(?:json|text)?\s*", "", txt, flags=re.I)
        txt = re.sub(r"\s*```$", "", txt)
        if txt.startswith("{") and txt.endswith("}"):
            try:
                obj = json.loads(txt)
                if isinstance(obj, dict):
                    prompt_val = str(obj.get("prompt") or "").strip()
                    subject_val = str(obj.get("subject") or subject_val).strip()
                    summary_val = str(obj.get("action_summary") or summary_val).strip()
            except ValueError:
                pass
        if not prompt_val:
            # Take single cleaned paragraph
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip() and not ln.strip().startswith(("{", "}", '"subject"', '"camera"'))]
            prompt_val = " ".join(lines).strip()

    prompt_val = simple_prompt.strip_header(prompt_val)
    prompt_val = re.sub(r"\s+", " ", prompt_val).strip()
    if prompt_val:
        prompt_val = simple_prompt.apply_style(prompt_val)
        prompt_val = simple_prompt.english(prompt_val)
    return prompt_val, subject_val, summary_val


def _select_vision_provider(registry: ProviderAdapterRegistry, requested: str = "auto") -> tuple[str, str]:
    """Pick a real configured AI provider capable of reading images (Vision API or CLI). Returns (provider_id, error_msg)."""
    req = str(requested or "auto").strip().lower()
    avail = {item["provider_id"]: item for item in registry.list_providers()}

    if req and req != "auto":
        info = avail.get(req)
        if info and info.get("available"):
            return req, ""
        return "", f"Provider '{req}' chưa sẵn sàng hoặc chưa cấu hình API key / CLI."

    # Auto preference: fast Vision APIs first (direct image bytes), then official Agent CLIs
    for cand in ("gemini", "openai", "claude", "local_vision", "gemini_cli", "cli"):
        info = avail.get(cand)
        if info and info.get("available"):
            return cand, ""
    return "", (
        "Chưa có AI Provider có khả năng đọc ảnh nào sẵn sàng. "
        "Hãy cấu hình API Key (Gemini / OpenAI / Claude) trong Cài đặt, hoặc cài Gemini CLI / Claude Code / Codex."
    )


class SheetMatrixManager:
    """Thread-safe controller for inspecting contact sheets and generating all 3-frame matrix video prompts."""

    def __init__(self, data_dir: str | Path, provider_registry: ProviderAdapterRegistry | None = None):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.work_root = self.data_dir / "sheet_matrix"
        self.work_root.mkdir(parents=True, exist_ok=True)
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
        preview_dir = self.work_root / "last_inspect"
        manifest = inspect_sheets(
            paths,
            cols=cols,
            rows=rows,
            frames_per_prompt=frames_per_prompt,
            default_duration=default_duration,
            slice_dir=preview_dir,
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
        background: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise ValueError("Đang có một lượt tạo prompt từ tờ ảnh đang chạy. Hãy đợi xong hoặc bấm Dừng.")

        chosen_provider, err = _select_vision_provider(self.providers, provider)
        if err:
            raise ValueError(err)

        job_id = f"sm_{uuid.uuid4().hex[:10]}"
        slice_dir = self.work_root / job_id / "slices"
        manifest = inspect_sheets(
            paths,
            cols=cols,
            rows=rows,
            frames_per_prompt=frames_per_prompt,
            default_duration=default_duration,
            slice_dir=slice_dir,
        )
        if manifest["total_groups"] == 0:
            raise ValueError("Không tìm thấy cụm ảnh hợp lệ (khác ô đen) nào trong tờ ảnh đã chọn.")

        first_sheet = Path(manifest["sheets"][0]["file"])
        proj_slug = bridge.short_name(project_name or first_sheet.stem or f"sheet-{job_id}")
        out_base = Path(output_root).expanduser().resolve() if output_root else (self.work_root / "outputs")
        out_dir = out_base / proj_slug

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
                "strip_path": g["strip_path"],
                "first_frame_path": g["first_frame_path"],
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
                "started_at": time.time(),
                "finished_at": 0.0,
            }

        def _worker() -> None:
            prev_context = ""
            done_cnt = 0
            fail_cnt = 0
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
                            prompt_text, subject, summary = _clean_generated_prompt(
                                str(resp.get("content") or ""),
                                resp.get("parsed") if isinstance(resp.get("parsed"), dict) else {},
                            )
                            if prompt_text:
                                break
                            last_err = "AI trả về nội dung rỗng."
                        else:
                            last_err = str(resp.get("error") or "Lỗi gọi AI provider.")
                        if attempt == 0 and not self._stop.is_set():
                            time.sleep(0.8)

                    with self._lock:
                        row = self._state["results"][i]
                        if prompt_text:
                            row["status"] = "done"
                            row["prompt"] = prompt_text
                            row["subject"] = subject
                            row["action_summary"] = summary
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
                with self._lock:
                    self._state["output_json"] = str(out_json) if out_json else ""
                    self._state["output_txt"] = str(out_txt) if out_txt else ""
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
            f"This strip contains {group['valid_frames']} visible frame(s) out of {frames_per_prompt} slots (left = start, middle = mid-action, right = end).",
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
            "Write ONE English video generation prompt in HanaMedia Simple Prompt format (1 context sentence + 2-3 numbered action beats '1. ... 2. ... 3. ...'). "
            "Return JSON: {\"prompt\": \"...\", \"subject\": \"...\", \"action_summary\": \"...\", \"camera\": \"...\"}."
        )
        return "\n".join(lines)

    def _write_outputs(self, out_dir: Path, proj_slug: str, manifest: dict[str, Any]) -> tuple[Path | None, Path | None]:
        with self._lock:
            results = [dict(r) for r in self._state.get("results") or []]
        completed = [r for r in results if r.get("prompt")]
        if not completed:
            return None, None
        out_dir.mkdir(parents=True, exist_ok=True)

        # 1. hanamedia_<slug>.json — compatible with Studio Queue & Script Review (simple prompt + optional image)
        scenes = []
        for r in completed:
            scenes.append({
                "scene": r["scene"],
                "duration": r["duration"],
                "prompt": r["prompt"],
                "matrix_cell": r["label"],
                "sheet": r["sheet"],
                "row": r["row"],
                "cols": [r["col_start"], r["col_end"]],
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

        # 2. <slug>_prompts.txt — 1 line per prompt
        out_txt = out_dir / f"{proj_slug}_prompts.txt"
        out_txt.write_text("\n".join(r["prompt"].replace("\n", " ").strip() for r in completed) + "\n", encoding="utf-8", newline="\n")

        # 3. sheet_matrix_manifest.json
        out_manifest = out_dir / "sheet_matrix_manifest.json"
        out_manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        return out_json, out_txt
