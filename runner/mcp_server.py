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
    """In-process MCP tool dispatcher backed by SQLite Store, SkillRegistryV3 & SemanticMemoryStore."""

    def __init__(self, store, home: str | Path):
        self.store = store
        self.home = Path(home)
        self.memory = SemanticMemoryStore(store)
        self.registry_v3 = SkillRegistryV3(lambda: self.home)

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
    """Run blocking stdio JSON-RPC 2.0 MCP loop against SQLite Store."""
    from .store import Store
    from .workflows import Workflows

    data = Path(data_dir)
    store = Store(data / "studio.sqlite3")
    flows = Workflows(lambda: data)
    tools = HanaMediaMCPTools(store, flows.home)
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
