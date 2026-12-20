"""Local Model Context Protocol (MCP 2024-11-05) stdio server & workspace config helper for HanaMedia.

Allows Claude Code, Codex CLI, and Gemini CLI to query live HanaMedia Character Bibles, Scene Refs,
Semantic Prompt Memory, Skill Engine V3 instructions, and prompt rubric validation safely without shell hacks.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from .paths import frozen
from .semantic_memory import SemanticMemoryStore
from .skillcenter.v3.registry_v3 import SkillRegistryV3

PROTOCOL_VERSION = "2024-11-05"


class HanaMediaMCPTools:
    """In-process MCP tool dispatcher backed by SQLite Store, SkillRegistryV3, SemanticMemoryStore & live loopback API."""

    def __init__(self, store, home: str | Path, data_dir: str | Path | None = None):
        self.store = store
        self.home = Path(home)
        self.data_dir = Path(data_dir) if data_dir else self.home
        self.memory = SemanticMemoryStore(store)
        self.registry_v3 = SkillRegistryV3(lambda: self.home)

    def _api_call(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: int = 120) -> dict[str, Any]:
        """Gọi trực tiếp máy chủ loopback nội bộ (127.0.0.1) của ứng dụng HanaMedia đang mở."""
        import urllib.error
        import urllib.request
        from .autopilot import read_runtime_bridge

        bridge = read_runtime_bridge(self.data_dir)
        if not bridge:
            raise RuntimeError("Ứng dụng HanaMedia Desktop chưa mở (không thấy .runtime_api.json). Hãy mở app trước.")
        origin = bridge["origin"]
        headers = {"Accept": "application/json"}
        data = None
        if method.upper() != "GET":
            headers["Origin"] = origin
            headers["X-Runner-Key"] = bridge["secret"]
            headers["Content-Type"] = "application/json"
            data = json.dumps(body if body is not None else {}).encode("utf-8")
        req = urllib.request.Request(origin + path, data=data, headers=headers, method=method.upper())
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw.strip() else {"ok": True}
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
                msg = parsed.get("error") or raw[:240]
            except ValueError:
                msg = raw[:240]
            raise RuntimeError(f"HanaMedia API lỗi {err.code}: {msg}") from None

    def tool_definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "list_characters",
                "description": "Lấy danh sách Nhân vật & Character Bible đang lưu trong HanaMedia để giữ đồng nhất ngoại hình.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "Từ khóa lọc tên nhân vật (tùy chọn)."}},
                },
            },
            {
                "name": "list_scene_refs",
                "description": "Lấy danh sách ảnh tham chiếu cảnh (scene_refs) của một dự án trong HanaMedia.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"project_id": {"type": "string", "description": "Mã dự án hoặc tên ngắn (tùy chọn)."}},
                },
            },
            {
                "name": "validate_prompts",
                "description": "Kiểm tra nhanh danh sách prompt video/ảnh theo tiêu chuẩn HanaMedia V4 (độ dài, nhãn cấm của Muse, tham số).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "prompts": {"type": "array", "items": {"type": "string"}},
                        "model": {"type": "string", "default": "muse"},
                        "aspect": {"type": "string", "default": "16:9"},
                    },
                    "required": ["prompts"],
                },
            },
            {
                "name": "search_prompt_memory",
                "description": "Tìm kiếm ngữ nghĩa trong bộ nhớ Vector các nhân vật, bối cảnh và prompt thắng lớn trước đây.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string"},
                        "scope": {"type": "string", "enum": ["", "character", "prompt", "scene"], "default": ""},
                        "limit": {"type": "integer", "default": 8},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "get_skill_instructions",
                "description": "Đọc hướng dẫn & quy tắc của một kỹ năng từ HanaMedia Skill Engine V3 (Progressive Disclosure).",
                "inputSchema": {
                    "type": "object",
                    "properties": {"skill_id": {"type": "string"}},
                    "required": ["skill_id"],
                },
            },
            {
                "name": "get_app_status",
                "description": "Đọc trạng thái trực tiếp của HanaMedia: dàn tài khoản Muse (sẵn sàng / cần OTP / hết hạn mức), danh sách Proxy Pool, hàng đợi Tạo video hàng loạt và thư mục lưu.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "get_niche_guide",
                "description": "Đọc quy trình làm video chuẩn theo đa ngách (dong-vat, tai-lieu, shorts-reels, da-ngach) của HanaMedia.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "niche_id": {"type": "string", "default": "dong-vat"},
                    },
                },
            },
            {
                "name": "download_video_from_url",
                "description": "Tải video từ link (YouTube, TikTok, Reels, Shorts, Facebook, .mp4) bằng yt-dlp và đo thông số + điểm cắt cảnh FFmpeg.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Link video http:// hoặc https://"},
                        "out_dir": {"type": "string", "description": "Thư mục lưu file tải về (tùy chọn)."},
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "manage_proxies",
                "description": "Quản lý Proxy hàng loạt & Tự xoay Proxy Pool trong mục Tài khoản Muse: list | bulk_import | check_all | delete_failed | assign_pool.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["list", "bulk_import", "check_all", "delete_failed", "assign_pool"]},
                        "text": {"type": "string", "description": "Danh sách nhiều dòng proxy (cho action=bulk_import)."},
                        "prefix": {"type": "string", "default": "Proxy"},
                        "mode": {"type": "string", "enum": ["pool", "profile", "default"], "default": "pool"},
                        "only_default": {"type": "boolean", "default": False},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "manage_muse_accounts",
                "description": "Quản lý danh sách tài khoản Muse: list | add (thêm 1 hoặc nhiều email, mỗi dòng 1 mail) | check_limits (kiểm tra giới hạn ngày). Không vượt OTP.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["list", "add", "check_limits"]},
                        "emails": {"type": "array", "items": {"type": "string"}, "description": "Danh sách email Muse (cho action=add)."},
                        "budget": {"type": "number", "default": 10000},
                    },
                    "required": ["action"],
                },
            },
            {
                "name": "queue_and_run_studio_videos",
                "description": "Nạp danh sách prompt vào Tạo video hàng loạt đúng thông số chuẩn (Prompt -> video, 16:9/9:16, Xoay vòng nick, Tự ghép video dài) và tùy chọn bấm Chạy ngay.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "prompts": {"type": "array", "items": {"type": "string"}},
                        "project": {"type": "string", "description": "Tên dự án lưu trong thư mục video."},
                        "aspect": {"type": "string", "default": "16:9"},
                        "duration": {"type": "string", "default": ""},
                        "resolution": {"type": "string", "default": ""},
                        "merge": {"type": "boolean", "default": True},
                        "start_now": {"type": "boolean", "default": True},
                        "parallel": {"type": "integer", "default": 1},
                        "headless": {"type": "boolean", "default": False},
                    },
                    "required": ["prompts"],
                },
            },
            {
                "name": "generate_voice_lines",
                "description": "Tạo hàng loạt file MP3 lời thoại theo từng dòng bằng AI Voice tích hợp trong HanaMedia.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "lines": {"type": "array", "items": {"type": "string"}},
                        "title": {"type": "string", "default": "AI Voice"},
                        "profile": {"type": "string", "default": ""},
                        "start": {"type": "boolean", "default": True},
                    },
                    "required": ["lines"],
                },
            },
            {
                "name": "style_remake_action",
                "description": "Chạy pipeline nối video-style-remake: setup (tạo hana_job.json) | preview (dừng chờ người dùng duyệt ảnh) | approve | render (xuất Final _v01.mp4 -14 LUFS).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["setup", "preview", "approve", "render"]},
                        "sample": {"type": "string"},
                        "hana_dir": {"type": "string"},
                        "clips_dir": {"type": "string"},
                        "voice_dir": {"type": "string"},
                        "music_dir": {"type": "string"},
                        "style_dna": {"type": "string"},
                        "work_root": {"type": "string"},
                        "job_path": {"type": "string"},
                        "overlay_label": {"type": "string"},
                        "overlay_cta": {"type": "string"},
                    },
                    "required": ["action"],
                },
            },
        ]

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        if name == "list_characters":
            q = str(args.get("query") or "").strip().lower()
            chars = []
            with self.store.connect() as db:
                has_tbl = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='characters'").fetchone()
                if has_tbl:
                    for row in db.execute(
                        "SELECT id, project_id, code, name, description, image_prompt, status, approved_asset_id "
                        "FROM characters ORDER BY rowid DESC LIMIT 200"
                    ).fetchall():
                        item = dict(row)
                        if q and q not in f"{item.get('name', '')} {item.get('code', '')} {item.get('description', '')}".lower():
                            continue
                        chars.append(item)
            return {"count": len(chars), "characters": chars}

        if name == "list_scene_refs":
            pid = str(args.get("project_id") or "").strip()
            refs = []
            with self.store.connect() as db:
                has_tbl = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scene_refs'").fetchone()
                if has_tbl:
                    sql = "SELECT scene_id, image_token, approved FROM scene_refs"
                    params: list[Any] = []
                    if pid:
                        sql += " WHERE scene_id LIKE ?"
                        params.append(f"{pid}%")
                    sql += " ORDER BY rowid DESC LIMIT 200"
                    refs = [dict(r) for r in db.execute(sql, params).fetchall()]
            return {"count": len(refs), "scene_refs": refs}

        if name == "validate_prompts":
            prompts = [str(p or "").strip() for p in (args.get("prompts") or [])]
            model = str(args.get("model") or "muse").strip().lower()
            findings = []
            for idx, prompt in enumerate(prompts, 1):
                issues = []
                if len(prompt) < 25:
                    issues.append("Prompt quá ngắn (< 25 ký tự).")
                if model == "muse" and re.match(r"(?i)^(SCENE|SHOT)\s+\d+\b", prompt):
                    issues.append("Muse cấm nhãn 'SCENE N |' ở đầu prompt; hãy viết mô tả tự nhiên liền mạch.")
                if re.search(r"[^\x00-\x7F]", prompt) and model in ("muse", "veo"):
                    issues.append("Prompt chứa ký tự không phải tiếng Anh ASCII (khuyến nghị viết prompt tiếng Anh).")
                findings.append({"index": idx, "ok": not issues, "issues": issues})
            return {"total": len(findings), "passed": sum(1 for f in findings if f["ok"]), "results": findings}

        if name == "search_prompt_memory":
            results = self.memory.search(
                str(args.get("query") or ""),
                scope=str(args.get("scope") or ""),
                limit=int(args.get("limit") or 8),
            )
            return {"count": len(results), "results": results}

        if name == "get_skill_instructions":
            sid = str(args.get("skill_id") or "").strip()
            skill = self.registry_v3.resolve(sid, level=2)
            return {
                "skill_id": skill["skill_id"],
                "version": skill["version"],
                "instructions": skill["instructions"],
                "validation_rules": skill.get("validation_rules") or [],
            }

        if name == "get_app_status":
            state = self._api_call("GET", "/api/state")
            proxies = self._api_call("GET", "/api/proxies")
            accounts = state.get("accounts") or []
            p_items = proxies.get("items") or []
            return {
                "app_version": state.get("app_version"),
                "output_folder": (state.get("engine") or {}).get("output_folder"),
                "max_parallel": (state.get("engine") or {}).get("max_parallel"),
                "totals": state.get("totals") or {},
                "accounts": [
                    {
                        "id": a.get("id"),
                        "email": a.get("email"),
                        "state": a.get("state"),
                        "health": a.get("health"),
                        "proxy_mode": a.get("proxy_mode"),
                        "proxy_label": a.get("proxy_label"),
                        "jobs_today": a.get("jobs_today"),
                        "limited_until": a.get("limited_until"),
                    }
                    for a in accounts
                ],
                "proxy_summary": {
                    "total": len(p_items),
                    "ok": sum(1 for i in p_items if (i.get("check") or {}).get("state") == "ok"),
                    "failed": sum(1 for i in p_items if (i.get("check") or {}).get("state") == "failed"),
                },
            }

        if name == "get_niche_guide":
            from .niche_guides import DEFAULT_NICHE_ID, NICHE_GUIDES
            nid = str(args.get("niche_id") or DEFAULT_NICHE_ID).strip()
            found = next((n for n in NICHE_GUIDES if n["id"] == nid), NICHE_GUIDES[0])
            return {"niche": found, "available_niches": [n["id"] for n in NICHE_GUIDES]}

        if name == "download_video_from_url":
            from .autopilot import download_video_url
            out_dir = Path(str(args.get("out_dir") or (self.home / "autopilot" / "downloads")))
            return download_video_url(str(args.get("url") or ""), out_dir)

        if name == "manage_proxies":
            action = str(args.get("action") or "list").strip()
            if action == "list":
                return self._api_call("GET", "/api/proxies")
            if action == "bulk_import":
                return self._api_call("POST", "/api/proxies/bulk-import", {
                    "text": str(args.get("text") or ""),
                    "prefix": str(args.get("prefix") or "Proxy"),
                })
            if action == "check_all":
                return self._api_call("POST", "/api/proxies/check-all", {})
            if action == "delete_failed":
                return self._api_call("POST", "/api/proxies/delete-failed", {})
            if action == "assign_pool":
                return self._api_call("POST", "/api/proxies/assign-accounts", {
                    "mode": str(args.get("mode") or "pool"),
                    "only_default": bool(args.get("only_default", False)),
                })
            raise ValueError(f"Action proxy không hợp lệ: {action}")

        if name == "manage_muse_accounts":
            action = str(args.get("action") or "list").strip()
            if action == "list":
                st = self._api_call("GET", "/api/state")
                return {"accounts": st.get("accounts") or []}
            if action == "add":
                emails = [str(e).strip() for e in (args.get("emails") or []) if str(e).strip()]
                budget = float(args.get("budget") or 10000)
                added, errors = [], []
                for em in emails:
                    try:
                        self._api_call("POST", "/api/accounts", {"email": em, "mailbox": "", "budget": budget})
                        added.append(em)
                    except Exception as err:
                        errors.append({"email": em, "error": str(err)})
                return {"added": added, "errors": errors}
            if action == "check_limits":
                return self._api_call("POST", "/api/accounts/check-limits", {})
            raise ValueError(f"Action tài khoản không hợp lệ: {action}")

        if name == "queue_and_run_studio_videos":
            import uuid
            prompts = [str(p or "").strip() for p in (args.get("prompts") or []) if str(p or "").strip()]
            if not prompts:
                raise ValueError("Danh sách prompts đang trống.")
            batch_id = f"autopilot-{uuid.uuid4().hex[:16]}"
            options = {
                "aspect": str(args.get("aspect") or "16:9"),
                "duration": str(args.get("duration") or ""),
                "resolution": str(args.get("resolution") or ""),
                "merge": bool(args.get("merge", True)),
                "folder": str(args.get("project") or f"Autopilot-{batch_id[-6:]}"),
                "account": "",  # xoay vòng nick Muse
            }
            chunk_size = 200
            for idx in range(0, len(prompts), chunk_size):
                chunk = prompts[idx:idx + chunk_size]
                more = (idx + chunk_size) < len(prompts)
                payload: dict[str, Any] = {
                    "prompts": chunk,
                    "cost": 1,
                    "batch": batch_id,
                    "mode": "text",
                    "options": options,
                }
                if idx > 0:
                    payload["append"] = idx + 1
                if more:
                    payload["more"] = True
                self._api_call("POST", "/api/jobs", payload)
            started = False
            if args.get("start_now", True):
                parallel = max(1, int(args.get("parallel") or 1))
                self._api_call("POST", "/api/start", {
                    "parallel": parallel,
                    "headless": bool(args.get("headless", False)),
                    "automatic": True,
                })
                started = True
            return {"ok": True, "batch": batch_id, "queued": len(prompts), "started": started, "options": options}

        if name == "generate_voice_lines":
            lines = [str(x).strip() for x in (args.get("lines") or []) if str(x).strip()]
            if not lines:
                raise ValueError("Danh sách lời thoại (lines) đang trống.")
            profile = str(args.get("profile") or "").strip()
            if not profile:
                st = self._api_call("GET", "/api/voice/status")
                profs = st.get("profiles") or []
                if profs:
                    profile = str(profs[0].get("id") or "")
            return self._api_call("POST", "/api/voice/batch", {
                "profile": profile,
                "text": "\n".join(lines),
                "title": str(args.get("title") or "AI Voice"),
                "format": "mp3",
                "speed": 1.0,
                "start": bool(args.get("start", True)),
            })

        if name == "style_remake_action":
            action = str(args.get("action") or "").strip()
            if action not in ("setup", "preview", "approve", "render"):
                raise ValueError(f"Action style_remake không hợp lệ: {action}")
            body = {k: v for k, v in args.items() if k != "action" and v is not None}
            return self._api_call("POST", f"/api/style-remake/{action}", body, timeout=300)

        raise ValueError(f"MCP tool không tồn tại: {name}")


def handle_jsonrpc_message(tools: HanaMediaMCPTools, msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    method = str(msg.get("method") or "")
    msg_id = msg.get("id")
    params = msg.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "hanamedia-mcp", "version": "2.0.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": tools.tool_definitions()}}
    if method == "tools/call":
        try:
            res = tools.call_tool(str(params.get("name") or ""), params.get("arguments") or {})
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}]},
            }
        except Exception as err:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"isError": True, "content": [{"type": "text", "text": str(err)}]},
            }
    if msg_id is None:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def write_workspace_mcp_config(workspace_dir: str | Path, data_dir: str | Path, command_override: list[str] | None = None) -> Path:
    """Write `.mcp.json` inside an Agent workspace so Claude Code / Codex auto-discover HanaMedia MCP tools."""
    ws = Path(workspace_dir)
    ws.mkdir(parents=True, exist_ok=True)
    mcp_path = ws / ".mcp.json"
    if command_override:
        cmd, args = command_override[0], command_override[1:]
    elif frozen():
        cmd = str(Path(sys.executable).resolve())
        args = ["--mcp-server", "--data-dir", str(data_dir)]
    else:
        cmd = sys.executable
        args = [str(Path(__file__).resolve().parents[1] / "desktop.py"), "--mcp-server", "--data-dir", str(data_dir)]
    try:
        existing = json.loads(mcp_path.read_text(encoding="utf-8")) if mcp_path.is_file() else {}
    except (OSError, ValueError):
        existing = {}
    if not isinstance(existing, dict):
        existing = {}
    servers = existing.get("mcpServers") if isinstance(existing.get("mcpServers"), dict) else {}
    servers["hanamedia"] = {"command": cmd, "args": args}
    existing["mcpServers"] = servers
    mcp_path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    return mcp_path


def run_stdio_mcp_server(data_dir: str | Path) -> int:
    """Run blocking stdio JSON-RPC 2.0 MCP loop against SQLite Store + live loopback HanaMedia app."""
    from .store import Store
    from .workflows import Workflows

    data = Path(data_dir)
    store = Store(data / "studio.sqlite3")
    flows = Workflows(lambda: data)
    tools = HanaMediaMCPTools(store, flows.home, data_dir=data)
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        resp = handle_jsonrpc_message(tools, msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0
