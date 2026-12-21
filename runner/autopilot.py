r"""AI Autopilot từ Link Video:
- Nhận 1 link video (YouTube, TikTok, Reels, Shorts, Facebook, link .mp4) hoặc file .mp4 trên máy.
- Tải video bằng `yt_dlp` tích hợp sẵn, đo thông số (độ phân giải, tỉ lệ khung, FPS, nhịp cắt FFmpeg).
- Ghi cấu hình `.mcp.json` kết nối AI Agent CLI (Claude Code / Codex / Gemini CLI) trực tiếp vào
  MCP Server nội bộ của HanaMedia đang chạy (`127.0.0.1`).
- Mở cửa sổ AI Agent CLI với câu lệnh chuẩn để AI tự thực thi trọn quy trình (kiểm tra Proxy Pool,
  tài khoản Muse, viết kịch bản & prompt chuẩn đa ngách, nạp Tạo video hàng loạt & chạy ngay, AI Voice,
  và ghép video theo nhịp mẫu).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import agent_cli, style_remake
from .mcp_server import write_workspace_mcp_config

RUNTIME_BRIDGE_FILE = ".runtime_api.json"
ALLOWED_URL_SCHEMES = ("http", "https")


def write_runtime_bridge(data_dir: Path | str, origin: str, secret: str) -> Path:
    """Ghi thông tin loopback nội bộ (127.0.0.1) để MCP Server điều khiển app đang chạy. Không ghi ra log."""
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / RUNTIME_BRIDGE_FILE
    payload = {
        "origin": str(origin or "").rstrip("/"),
        "secret": str(secret or ""),
        "pid": os.getpid(),
        "updated_at": _dt.datetime.now().isoformat(),
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return path


def clear_runtime_bridge(data_dir: Path | str) -> None:
    try:
        (Path(data_dir) / RUNTIME_BRIDGE_FILE).unlink(missing_ok=True)
    except OSError:
        pass


def read_runtime_bridge(data_dir: Path | str) -> dict[str, Any] | None:
    path = Path(data_dir) / RUNTIME_BRIDGE_FILE
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    origin = str(data.get("origin") or "").rstrip("/")
    parsed = urlsplit(origin)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        return None
    if not data.get("secret"):
        return None
    return {"origin": origin, "secret": str(data["secret"]), "pid": data.get("pid")}


def validate_video_url(url: str) -> str:
    cleaned = str(url or "").strip()
    if not cleaned:
        raise ValueError("Chưa nhập link video.")
    if any(ch in cleaned for ch in ("\n", "\r", "\x00")):
        raise ValueError("Link video chứa ký tự không hợp lệ.")
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() not in ALLOWED_URL_SCHEMES or not parsed.netloc:
        raise ValueError("Chỉ hỗ trợ link video bắt đầu bằng http:// hoặc https://.")
    return cleaned


def download_video_url(url: str, out_dir: Path | str) -> dict[str, Any]:
    """Tải video từ URL (YouTube, TikTok, Reels, Shorts, Facebook, .mp4…) bằng yt_dlp + FFmpeg."""
    clean_url = validate_video_url(url)
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        import yt_dlp
    except ImportError as err:
        raise RuntimeError("Thiếu thư viện yt-dlp để tải video từ link.") from err

    ff = None
    try:
        ff = style_remake.find_ffmpeg()
    except RuntimeError:
        ff = None

    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    outtmpl = str(target_dir / f"source_{stamp}_%(id).32s.%(ext)s")
    ydl_opts: dict[str, Any] = {
        "outtmpl": outtmpl,
        "format": "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 30,
        "retries": 3,
    }
    if ff:
        ydl_opts["ffmpeg_location"] = str(Path(ff).parent)

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(clean_url, download=True)
            if not isinstance(info, dict):
                raise RuntimeError("Không đọc được thông tin video từ link.")
            if info.get("entries"):
                info = next((e for e in info["entries"] if isinstance(e, dict)), info)
            expected = Path(ydl.prepare_filename(info))
    except Exception as err:
        raise RuntimeError(f"Không tải được video từ link ({err}). Hãy kiểm tra link công khai hoặc mạng/VPN.") from err

    candidates = [
        expected,
        expected.with_suffix(".mp4"),
        *sorted(target_dir.glob(f"source_{stamp}_*"), key=lambda p: p.stat().st_mtime, reverse=True),
    ]
    downloaded = next((p for p in candidates if p.is_file() and p.suffix.lower() in style_remake.VID_EXTS), None)
    if not downloaded:
        raise RuntimeError("yt-dlp chạy xong nhưng không tìm thấy file video đầu ra.")

    title = str(info.get("title") or downloaded.stem).strip()[:120]
    dna = style_remake.detect_sample_cuts_ffmpeg(downloaded)
    vid = dna.get("video") or {}
    cuts = dna.get("cuts") or {}
    return {
        "path": str(downloaded),
        "title": title,
        "source_url": clean_url,
        "duration_s": vid.get("duration_s"),
        "width": vid.get("width"),
        "height": vid.get("height"),
        "fps": vid.get("fps"),
        "aspect": vid.get("aspect_ratio") or "16:9",
        "cuts_s": cuts.get("times_s") or [],
        "shot_lengths_s": cuts.get("shot_lengths_s") or [],
        "mean_shot_s": cuts.get("mean_shot_s"),
    }


def analyze_local_video(video_path: Path | str) -> dict[str, Any]:
    p = Path(video_path)
    if not p.is_file():
        raise FileNotFoundError(f"Không tìm thấy file video: {p}")
    dna = style_remake.detect_sample_cuts_ffmpeg(p)
    vid = dna.get("video") or {}
    cuts = dna.get("cuts") or {}
    return {
        "path": str(p.resolve()),
        "title": p.stem,
        "source_url": "",
        "duration_s": vid.get("duration_s"),
        "width": vid.get("width"),
        "height": vid.get("height"),
        "fps": vid.get("fps"),
        "aspect": vid.get("aspect_ratio") or "16:9",
        "cuts_s": cuts.get("times_s") or [],
        "shot_lengths_s": cuts.get("shot_lengths_s") or [],
        "mean_shot_s": cuts.get("mean_shot_s"),
    }


def build_autopilot_prompt(spec: dict[str, Any]) -> str:
    """Tạo câu lệnh điều phối tổng cho Claude Code / Codex / Gemini CLI nối MCP HanaMedia."""
    niche = str(spec.get("niche") or "dong-vat")
    aspect = str(spec.get("aspect") or "16:9")
    idea = str(spec.get("idea") or "").strip()
    project = str(spec.get("project") or "autopilot-video")
    video_info = spec.get("video") or {}
    shots = video_info.get("shot_lengths_s") or []
    shot_preview = ", ".join(f"{x}s" for x in shots[:20]) + ("…" if len(shots) > 20 else "")
    auto_run = bool(spec.get("auto_run_studio", True))
    auto_voice = bool(spec.get("auto_voice", False))
    auto_remake = bool(spec.get("auto_style_remake", False))
    pause_review = bool(spec.get("pause_for_review", False))

    lines = [
        f"Bạn là AI Agent điều khiển trực tiếp ứng dụng HanaMedia thông qua bộ MCP server `hanamedia`.",
        f"Nhiệm vụ trọn gói cho dự án `{project}` (ngách `{niche}`, tỉ lệ `{aspect}`):",
        f"- Video nguồn đã tải sẵn tại: {video_info.get('path')}",
    ]
    if video_info.get("source_url"):
        lines.append(f"- Link gốc: {video_info['source_url']}")
    lines.append(
        f"- Thông số video gốc: {video_info.get('width')}x{video_info.get('height')}, "
        f"{video_info.get('fps')} fps, dài {video_info.get('duration_s')}s, "
        f"{len(shots)} đoạn cắt ({shot_preview or 'chưa rõ'})."
    )
    if idea:
        lines.append(f"- Ý tưởng biến tấu của người dùng: {idea}")
    lines.extend([
        "",
        "Hãy lần lượt thực hiện bằng các công cụ MCP của `hanamedia`:",
        "1. Gọi `get_app_status` và `get_niche_guide` (niche_id=`" + niche + "`) để kiểm tra tài khoản Muse, Proxy Pool và quy trình chuẩn.",
        "   - Nếu có danh sách proxy sống mà chưa bật Chạy theo lượt, gợi ý người dùng bật «Chạy theo lượt» ở trang Tài khoản Muse (mỗi lượt 1 proxy, hết hạn mức tự chuyển proxy).",
        "   - Nếu không có tài khoản Muse nào ở trạng thái sẵn sàng (cần đăng nhập OTP), báo rõ email cần đăng nhập để người dùng tự nhập OTP trong Chrome.",
        "2. Gọi `list_characters` và `search_prompt_memory` để giữ đồng nhất phong cách & nhân vật. Phân tích diễn biến từng hồi của video nguồn, viết kịch bản mới theo ý tưởng người dùng và bộ prompt tiếng Anh chuẩn từng cảnh (khớp nhịp cắt video nguồn, không dùng nhãn 'SCENE N |').",
        "3. Gọi `validate_prompts` để kiểm tra toàn bộ prompt trước khi gửi sang Tạo video hàng loạt.",
    ])
    if pause_review:
        lines.append("4. DỪNG LẠI trình bày tóm tắt kịch bản và danh sách prompt để người dùng duyệt trước khi chạy Muse.")
    if auto_run:
        lines.append(
            f"5. Gọi `queue_and_run_studio_videos` với project=`{project}`, aspect=`{aspect}`, "
            "duration='', resolution='', merge=true (Tự ghép video dài), start_now=true (Xoay vòng nick Muse) để tạo hàng loạt video."
        )
    else:
        lines.append(
            f"5. Gọi `queue_and_run_studio_videos` với project=`{project}`, aspect=`{aspect}`, "
            "merge=true, start_now=false (chỉ nạp hàng đợi để người dùng tự bấm Chạy)."
        )
    if auto_voice:
        lines.append(f"6. Tách lời đọc tiếng Việt theo từng câu ngắn và gọi `generate_voice_lines` (title=`{project}`, start=true) để xuất MP3 thoại.")
    if auto_remake:
        lines.append(
            "7. Sau khi các clip Studio tải xong, gọi `style_remake_action` lần lượt: `setup` → `preview` "
            "(DỪNG ở ảnh xem trước chờ người dùng duyệt) → khi người dùng đồng ý mới gọi `approve` và `render` (-14 LUFS, _v01.mp4)."
        )
    lines.append("Quy tắc an toàn: Không sửa/xóa video gốc, không in khóa API/mật khẩu, không vượt OTP.")
    return "\n".join(lines)


def _write_extra_cli_mcp_configs(workspace: Path, mcp_path: Path) -> None:
    """Ghi thêm cấu hình MCP cho Gemini CLI (.gemini/settings.json) và Codex CLI (.codex/config.toml)."""
    try:
        data = json.loads(mcp_path.read_text(encoding="utf-8"))
        hana = (data.get("mcpServers") or {}).get("hanamedia")
        if not isinstance(hana, dict) or not hana.get("command"):
            return
    except (OSError, ValueError):
        return
    # Gemini CLI: .gemini/settings.json dùng chung cấu trúc mcpServers
    try:
        g_dir = workspace / ".gemini"
        g_dir.mkdir(parents=True, exist_ok=True)
        g_file = g_dir / "settings.json"
        g_existing = json.loads(g_file.read_text(encoding="utf-8")) if g_file.is_file() else {}
        if not isinstance(g_existing, dict):
            g_existing = {}
        g_servers = g_existing.get("mcpServers") if isinstance(g_existing.get("mcpServers"), dict) else {}
        g_servers["hanamedia"] = {"command": hana["command"], "args": list(hana.get("args") or [])}
        g_existing["mcpServers"] = g_servers
        g_file.write_text(json.dumps(g_existing, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    # Codex CLI: .codex/config.toml
    try:
        c_dir = workspace / ".codex"
        c_dir.mkdir(parents=True, exist_ok=True)
        cmd_json = json.dumps(str(hana["command"]), ensure_ascii=False)
        args_json = json.dumps([str(a) for a in (hana.get("args") or [])], ensure_ascii=False)
        toml_text = f"[mcp_servers.hanamedia]\ncommand = {cmd_json}\nargs = {args_json}\n"
        (c_dir / "config.toml").write_text(toml_text, encoding="utf-8")
    except OSError:
        pass


def launch_agent_cli(engine: str, workspace: Path | str, prompt: str) -> dict[str, Any]:
    """Mở cửa sổ dòng lệnh tương tác chạy Claude Code / Codex / Gemini CLI tại workspace đã gắn MCP."""
    import shlex

    ws = Path(workspace).resolve()
    ws.mkdir(parents=True, exist_ok=True)
    chosen = agent_cli.pick(engine or "auto")
    if not chosen:
        return {
            "opened": False,
            "engine": "",
            "engine_name": "",
            "note": "Máy chưa cài Claude Code, Codex hay Gemini CLI. Hãy sao chép câu lệnh bên dưới hoặc cài CLI ở AI Skill Center.",
        }
    exe = agent_cli.find(chosen)
    if not exe:
        return {
            "opened": False,
            "engine": chosen,
            "engine_name": agent_cli.ENGINE_NAMES.get(chosen, chosen),
            "note": f"Không tìm thấy lệnh {chosen} trên máy.",
        }
    prompt_file = ws / "AUTOPILOT_PROMPT.txt"
    prompt_file.write_text(prompt, encoding="utf-8")
    short_kick = "Read AUTOPILOT_PROMPT.txt in the current folder and execute all steps using the hanamedia MCP server."
    cli_args = [exe, "-i", short_kick] if chosen == "gemini" else [exe, short_kick]
    opened = False
    note_msg = ""
    try:
        if sys.platform == "win32":
            ps_ws = str(ws).replace("'", "''")
            ps_exe = str(exe).replace("'", "''")
            ps_kick = short_kick.replace("'", "''")
            if chosen == "gemini":
                invoke = f"& '{ps_exe}' -i '{ps_kick}'"
            else:
                invoke = f"& '{ps_exe}' '{ps_kick}'"
            ps_cmd = (
                f"[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
                f"Set-Location -LiteralPath '{ps_ws}'; {invoke}"
            )
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NoExit", "-Command", ps_cmd],
                cwd=str(ws),
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            opened = True
        elif sys.platform == "darwin":
            shell_cmd = f"cd {shlex.quote(str(ws))} && {shlex.join(cli_args)}"
            escaped = shell_cmd.replace("\\", "\\\\").replace('"', '\\"')
            subprocess.Popen([
                "osascript",
                "-e", f'tell application "Terminal" to do script "{escaped}"',
                "-e", 'tell application "Terminal" to activate',
            ])
            opened = True
        else:
            term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal")
            if term:
                subprocess.Popen([term, "-e", *cli_args], cwd=str(ws))
                opened = True
            else:
                note_msg = f"Đã sẵn sàng lệnh cho {agent_cli.ENGINE_NAMES.get(chosen, chosen)} (không có terminal đồ họa để tự mở)."
    except Exception as err:
        note_msg = f"Không tự mở được cửa sổ {agent_cli.ENGINE_NAMES.get(chosen, chosen)} ({err}); hãy sao chép lệnh để dán."
    return {
        "opened": opened,
        "engine": chosen,
        "engine_name": agent_cli.ENGINE_NAMES.get(chosen, chosen),
        "exe": exe,
        "prompt_file": str(prompt_file),
        "note": note_msg,
    }


def prepare_and_launch_autopilot(
    *,
    data_dir: Path | str,
    workspace_root: Path | str,
    video_url: str = "",
    local_video: str = "",
    niche: str = "dong-vat",
    aspect: str = "auto",
    idea: str = "",
    engine: str = "auto",
    auto_run_studio: bool = True,
    auto_voice: bool = False,
    auto_style_remake: bool = False,
    pause_for_review: bool = False,
    launch_cli: bool = True,
) -> dict[str, Any]:
    """Tải video từ link (hoặc đọc file .mp4), đo cắt cảnh, gắn `.mcp.json` và gọi AI Agent CLI làm trọn gói."""
    url = str(video_url or "").strip()
    local = str(local_video or "").strip()
    if not url and not local:
        raise ValueError("Hãy dán link video (YouTube/TikTok/Reels/MP4) hoặc chọn file video trên máy.")

    base_ws = Path(workspace_root)
    stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    proj_slug = style_remake.slugify_project(idea[:40] if idea else f"link-{stamp}", maxlen=48)
    proj_dir = base_ws / "autopilot" / f"{stamp}_{proj_slug}"
    proj_dir.mkdir(parents=True, exist_ok=True)

    if url:
        video_info = download_video_url(url, proj_dir / "source")
    else:
        video_info = analyze_local_video(local)

    chosen_aspect = str(aspect or "auto").strip()
    if chosen_aspect not in ("16:9", "9:16", "1:1"):
        chosen_aspect = str(video_info.get("aspect") or "16:9")

    title_slug = style_remake.slugify_project(video_info.get("title") or proj_slug, maxlen=48)
    mcp_path = write_workspace_mcp_config(proj_dir, data_dir)
    _write_extra_cli_mcp_configs(proj_dir, mcp_path)

    spec = {
        "project": title_slug,
        "workspace": str(proj_dir),
        "mcp_config": str(mcp_path),
        "niche": niche or "dong-vat",
        "aspect": chosen_aspect,
        "idea": str(idea or "").strip(),
        "video": video_info,
        "auto_run_studio": bool(auto_run_studio),
        "auto_voice": bool(auto_voice),
        "auto_style_remake": bool(auto_style_remake),
        "pause_for_review": bool(pause_for_review),
        "created_at": _dt.datetime.now().isoformat(),
    }
    prompt = build_autopilot_prompt(spec)
    brief_path = proj_dir / "autopilot_brief.json"
    brief_path.write_text(json.dumps({**spec, "prompt": prompt}, ensure_ascii=False, indent=2), encoding="utf-8")

    cli_res = (
        launch_agent_cli(engine, proj_dir, prompt)
        if launch_cli
        else {"opened": False, "engine": agent_cli.pick(engine or "auto") or "", "engine_name": "", "note": ""}
    )
    return {
        "project": title_slug,
        "workspace": str(proj_dir),
        "mcp_config": str(mcp_path),
        "brief_path": str(brief_path),
        "video": video_info,
        "aspect": chosen_aspect,
        "prompt": prompt,
        "cli": cli_res,
    }
