"""Persistent Project Memory, Checkpoints, Agent Chats, Style Profiles, Skills, Metrics & Audit Log (SQLite WAL).

Supports crash recovery, checkpoint save/restore, project backup, 20 independent agent chat histories,
and real telemetry collection (screenshot latency, AI latency, action latency, success/recovery rates, tokens/cost).
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from runner.db_schema import ensure_version

SCHEMA_VERSION = 1

DDL = """
CREATE TABLE IF NOT EXISTS v2_projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    active_agent_count INTEGER NOT NULL DEFAULT 5,
    config_json TEXT NOT NULL DEFAULT '{}',
    state_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS v2_agent_memory (
    project_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'QUEUED',
    short_term_json TEXT NOT NULL DEFAULT '[]',
    persistent_json TEXT NOT NULL DEFAULT '{}',
    confidence REAL NOT NULL DEFAULT 0.0,
    tokens_used INTEGER NOT NULL DEFAULT 0,
    actions_used INTEGER NOT NULL DEFAULT 0,
    last_task TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL,
    PRIMARY KEY (project_id, agent_id)
);

CREATE TABLE IF NOT EXISTS v2_agent_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v2_msgs_proj_agent ON v2_agent_messages(project_id, agent_id, id);

CREATE TABLE IF NOT EXISTS v2_tasks (
    task_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    title TEXT NOT NULL,
    phase TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 50,
    status TEXT NOT NULL DEFAULT 'PENDING',
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    input_json TEXT NOT NULL DEFAULT '{}',
    output_json TEXT NOT NULL DEFAULT '{}',
    retries INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 2,
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE INDEX IF NOT EXISTS idx_v2_tasks_proj ON v2_tasks(project_id, status, priority);

CREATE TABLE IF NOT EXISTS v2_actions (
    action_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    action_type TEXT NOT NULL,
    target_window TEXT NOT NULL DEFAULT '',
    screenshot_rev INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'PENDING',
    verification_json TEXT NOT NULL DEFAULT '{}',
    latency_ms REAL NOT NULL DEFAULT 0.0,
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v2_actions_proj ON v2_actions(project_id, created_at);

CREATE TABLE IF NOT EXISTS v2_checkpoints (
    checkpoint_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    label TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS v2_styles (
    style_id TEXT PRIMARY KEY,
    style_name TEXT NOT NULL,
    version TEXT NOT NULL DEFAULT '1.0.0',
    profile_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS v2_skills (
    skill_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    version TEXT NOT NULL DEFAULT '1.0.0',
    status TEXT NOT NULL DEFAULT 'active',
    skill_json TEXT NOT NULL,
    history_json TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS v2_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    metric_value REAL NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_v2_metrics_proj ON v2_metrics(project_id, metric_name);

CREATE TABLE IF NOT EXISTS v2_audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id TEXT NOT NULL DEFAULT '',
    actor TEXT NOT NULL,
    event TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL
);
"""


class StudioV2MemoryStore:
    """Thread-safe SQLite WAL persistence for HANA AI Editing Studio V2.0."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA synchronous=NORMAL")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self.connect() as db:
            db.executescript(DDL)
            ensure_version(db, "studio_v2", SCHEMA_VERSION, "HANA AI Editing Studio V2.0")

    # ---- Projects ----
    def create_project(self, name: str, config: dict[str, Any] | None = None, active_agent_count: int = 5) -> dict[str, Any]:
        pid = f"sv2_{uuid.uuid4().hex[:10]}"
        now = time.time()
        cfg = dict(config or {})
        state = {"stage": "setup", "emergency_stopped": False, "manual_takeover": False}
        with self._lock, self.connect() as db:
            db.execute(
                "INSERT INTO v2_projects(project_id,name,status,active_agent_count,config_json,state_json,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (pid, str(name or "HANA AI Editing Studio Project").strip(), "draft", int(active_agent_count),
                 json.dumps(cfg, ensure_ascii=False), json.dumps(state, ensure_ascii=False), now, now),
            )
        self.audit(pid, "system", "project_created", {"name": name, "active_agent_count": active_agent_count})
        return self.get_project(pid)

    def list_projects(self) -> list[dict[str, Any]]:
        with self._lock, self.connect() as db:
            rows = db.execute(
                "SELECT project_id,name,status,active_agent_count,created_at,updated_at FROM v2_projects ORDER BY updated_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_project(self, project_id: str) -> dict[str, Any]:
        with self._lock, self.connect() as db:
            row = db.execute("SELECT * FROM v2_projects WHERE project_id=?", (project_id,)).fetchone()
        if not row:
            raise KeyError(f"Không tìm thấy dự án Studio V2: {project_id}")
        out = dict(row)
        out["config"] = json.loads(out.pop("config_json") or "{}")
        out["state"] = json.loads(out.pop("state_json") or "{}")
        return out

    def update_project(
        self,
        project_id: str,
        *,
        status: str | None = None,
        active_agent_count: int | None = None,
        config: dict[str, Any] | None = None,
        state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            proj = self.get_project(project_id)
            new_status = status if status is not None else proj["status"]
            new_cnt = int(active_agent_count) if active_agent_count is not None else proj["active_agent_count"]
            new_cfg = {**proj["config"], **config} if config else proj["config"]
            new_state = {**proj["state"], **state} if state else proj["state"]
            now = time.time()
            with self.connect() as db:
                db.execute(
                    "UPDATE v2_projects SET status=?, active_agent_count=?, config_json=?, state_json=?, updated_at=? WHERE project_id=?",
                    (new_status, new_cnt, json.dumps(new_cfg, ensure_ascii=False), json.dumps(new_state, ensure_ascii=False), now, project_id),
                )
        return self.get_project(project_id)

    def backup_database(self, dest_dir: str | Path) -> Path:
        target_dir = Path(dest_dir).expanduser().resolve()
        target_dir.mkdir(parents=True, exist_ok=True)
        out = target_dir / f"studio_v2_backup_{int(time.time())}.sqlite3"
        with self._lock, self.connect() as src, closing(sqlite3.connect(str(out))) as dst:
            src.backup(dst)
        return out

    # ---- Agent Memory & 20 Independent Chats ----
    def upsert_agent_memory(
        self,
        project_id: str,
        agent_id: str,
        *,
        state: str = "QUEUED",
        short_term: list[Any] | None = None,
        persistent: dict[str, Any] | None = None,
        confidence: float = 0.0,
        tokens_used: int = 0,
        actions_used: int = 0,
        last_task: str = "",
        last_error: str = "",
    ) -> None:
        now = time.time()
        with self._lock, self.connect() as db:
            cur = db.execute(
                "SELECT short_term_json, persistent_json, tokens_used, actions_used FROM v2_agent_memory WHERE project_id=? AND agent_id=?",
                (project_id, agent_id),
            ).fetchone()
            st = short_term if short_term is not None else (json.loads(cur["short_term_json"]) if cur else [])
            ps = persistent if persistent is not None else (json.loads(cur["persistent_json"]) if cur else {})
            tok = tokens_used if tokens_used else (int(cur["tokens_used"]) if cur else 0)
            act = actions_used if actions_used else (int(cur["actions_used"]) if cur else 0)
            db.execute(
                "INSERT INTO v2_agent_memory(project_id,agent_id,state,short_term_json,persistent_json,confidence,tokens_used,actions_used,last_task,last_error,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(project_id,agent_id) DO UPDATE SET "
                "state=excluded.state, short_term_json=excluded.short_term_json, persistent_json=excluded.persistent_json, "
                "confidence=excluded.confidence, tokens_used=excluded.tokens_used, actions_used=excluded.actions_used, "
                "last_task=excluded.last_task, last_error=excluded.last_error, updated_at=excluded.updated_at",
                (project_id, agent_id, state, json.dumps(st[-30:], ensure_ascii=False),
                 json.dumps(ps, ensure_ascii=False), float(confidence), int(tok), int(act),
                 str(last_task)[:400], str(last_error)[:600], now),
            )

    def get_agent_memories(self, project_id: str) -> dict[str, dict[str, Any]]:
        with self._lock, self.connect() as db:
            rows = db.execute("SELECT * FROM v2_agent_memory WHERE project_id=?", (project_id,)).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            item = dict(r)
            item["short_term"] = json.loads(item.pop("short_term_json") or "[]")
            item["persistent"] = json.loads(item.pop("persistent_json") or "{}")
            out[item["agent_id"]] = item
        return out

    def add_message(self, project_id: str, agent_id: str, sender: str, role: str, content: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        now = time.time()
        with self._lock, self.connect() as db:
            cur = db.execute(
                "INSERT INTO v2_agent_messages(project_id,agent_id,sender,role,content,metadata_json,created_at) VALUES(?,?,?,?,?,?,?)",
                (project_id, agent_id, sender, role, str(content), json.dumps(metadata or {}, ensure_ascii=False), now),
            )
            mid = cur.lastrowid
        return {"id": mid, "project_id": project_id, "agent_id": agent_id, "sender": sender, "role": role, "content": content, "metadata": metadata or {}, "created_at": now}

    def list_messages(self, project_id: str, agent_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self.connect() as db:
            if agent_id:
                rows = db.execute(
                    "SELECT * FROM v2_agent_messages WHERE project_id=? AND agent_id=? ORDER BY id DESC LIMIT ?",
                    (project_id, agent_id, int(limit)),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM v2_agent_messages WHERE project_id=? ORDER BY id DESC LIMIT ?",
                    (project_id, int(limit)),
                ).fetchall()
        out = []
        for r in reversed(rows):
            d = dict(r)
            d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
            out.append(d)
        return out

    # ---- Tasks & Actions ----
    def upsert_task(self, task: dict[str, Any]) -> None:
        with self._lock, self.connect() as db:
            db.execute(
                "INSERT INTO v2_tasks(task_id,project_id,agent_id,title,phase,priority,status,depends_on_json,input_json,output_json,retries,max_retries,error,created_at,started_at,finished_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(task_id) DO UPDATE SET "
                "status=excluded.status, output_json=excluded.output_json, retries=excluded.retries, "
                "error=excluded.error, started_at=excluded.started_at, finished_at=excluded.finished_at",
                (
                    task["task_id"], task["project_id"], task["agent_id"], task["title"], task["phase"],
                    int(task.get("priority", 50)), task["status"],
                    json.dumps(task.get("depends_on") or [], ensure_ascii=False),
                    json.dumps(task.get("input") or {}, ensure_ascii=False),
                    json.dumps(task.get("output") or {}, ensure_ascii=False),
                    int(task.get("retries", 0)), int(task.get("max_retries", 2)),
                    str(task.get("error") or "")[:600],
                    float(task.get("created_at") or time.time()),
                    task.get("started_at"), task.get("finished_at"),
                ),
            )

    def list_tasks(self, project_id: str) -> list[dict[str, Any]]:
        with self._lock, self.connect() as db:
            rows = db.execute(
                "SELECT * FROM v2_tasks WHERE project_id=? ORDER BY priority ASC, created_at ASC",
                (project_id,),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["depends_on"] = json.loads(d.pop("depends_on_json") or "[]")
            d["input"] = json.loads(d.pop("input_json") or "{}")
            d["output"] = json.loads(d.pop("output_json") or "{}")
            out.append(d)
        return out

    def record_action(self, action: dict[str, Any]) -> None:
        with self._lock, self.connect() as db:
            db.execute(
                "INSERT INTO v2_actions(action_id,project_id,agent_id,action_type,target_window,screenshot_rev,payload_json,status,verification_json,latency_ms,error,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(action_id) DO UPDATE SET status=excluded.status, verification_json=excluded.verification_json, latency_ms=excluded.latency_ms, error=excluded.error",
                (
                    action["action_id"], action.get("project_id", ""), action["agent_id"], action["action_type"],
                    str(action.get("target_window") or ""), int(action.get("screenshot_rev") or 0),
                    json.dumps(action.get("payload") or {}, ensure_ascii=False),
                    str(action.get("status") or "PENDING"),
                    json.dumps(action.get("verification") or {}, ensure_ascii=False),
                    float(action.get("latency_ms") or 0.0),
                    str(action.get("error") or "")[:600],
                    float(action.get("created_at") or time.time()),
                ),
            )

    def list_actions(self, project_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock, self.connect() as db:
            rows = db.execute(
                "SELECT * FROM v2_actions WHERE project_id=? ORDER BY created_at DESC LIMIT ?",
                (project_id, int(limit)),
            ).fetchall()
        out = []
        for r in reversed(rows):
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
            d["verification"] = json.loads(d.pop("verification_json") or "{}")
            out.append(d)
        return out

    # ---- Checkpoints & Recovery ----
    def save_checkpoint(self, project_id: str, label: str = "checkpoint") -> dict[str, Any]:
        cid = f"chk_{uuid.uuid4().hex[:10]}"
        now = time.time()
        snapshot = {
            "project": self.get_project(project_id),
            "agents": self.get_agent_memories(project_id),
            "tasks": self.list_tasks(project_id),
            "actions": self.list_actions(project_id, limit=500),
        }
        with self._lock, self.connect() as db:
            db.execute(
                "INSERT INTO v2_checkpoints(checkpoint_id,project_id,label,snapshot_json,created_at) VALUES(?,?,?,?,?)",
                (cid, project_id, str(label)[:120], json.dumps(snapshot, ensure_ascii=False), now),
            )
        self.audit(project_id, "system", "checkpoint_saved", {"checkpoint_id": cid, "label": label})
        return {"checkpoint_id": cid, "project_id": project_id, "label": label, "created_at": now}

    def list_checkpoints(self, project_id: str) -> list[dict[str, Any]]:
        with self._lock, self.connect() as db:
            rows = db.execute(
                "SELECT checkpoint_id, project_id, label, created_at FROM v2_checkpoints WHERE project_id=? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def restore_checkpoint(self, checkpoint_id: str) -> dict[str, Any]:
        with self._lock, self.connect() as db:
            row = db.execute("SELECT * FROM v2_checkpoints WHERE checkpoint_id=?", (checkpoint_id,)).fetchone()
            if not row:
                raise KeyError(f"Không tìm thấy checkpoint: {checkpoint_id}")
            snap = json.loads(row["snapshot_json"])
            pid = row["project_id"]
            proj = snap["project"]
            db.execute(
                "UPDATE v2_projects SET status=?, active_agent_count=?, config_json=?, state_json=?, updated_at=? WHERE project_id=?",
                (proj["status"], proj["active_agent_count"], json.dumps(proj["config"], ensure_ascii=False),
                 json.dumps(proj["state"], ensure_ascii=False), time.time(), pid),
            )
            db.execute("DELETE FROM v2_tasks WHERE project_id=?", (pid,))
            db.execute("DELETE FROM v2_agent_memory WHERE project_id=?", (pid,))
        for t in snap.get("tasks") or []:
            self.upsert_task(t)
        for aid, mem in (snap.get("agents") or {}).items():
            self.upsert_agent_memory(
                pid, aid, state=mem.get("state", "QUEUED"), short_term=mem.get("short_term"),
                persistent=mem.get("persistent"), confidence=mem.get("confidence", 0.0),
                tokens_used=mem.get("tokens_used", 0), actions_used=mem.get("actions_used", 0),
                last_task=mem.get("last_task", ""), last_error=mem.get("last_error", ""),
            )
        self.audit(pid, "system", "checkpoint_restored", {"checkpoint_id": checkpoint_id})
        return self.get_project(pid)

    # ---- Styles ----
    def save_style(self, profile: dict[str, Any]) -> dict[str, Any]:
        sid = str(profile["style_id"])
        now = time.time()
        with self._lock, self.connect() as db:
            db.execute(
                "INSERT INTO v2_styles(style_id,style_name,version,profile_json,created_at,updated_at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(style_id) DO UPDATE SET style_name=excluded.style_name, version=excluded.version, profile_json=excluded.profile_json, updated_at=excluded.updated_at",
                (sid, str(profile.get("style_name") or sid), str(profile.get("version") or "1.0.0"),
                 json.dumps(profile, ensure_ascii=False), float(profile.get("created_at") or now), now),
            )
        return profile

    def list_styles(self) -> list[dict[str, Any]]:
        with self._lock, self.connect() as db:
            rows = db.execute("SELECT profile_json FROM v2_styles ORDER BY updated_at DESC").fetchall()
        return [json.loads(r["profile_json"]) for r in rows]

    def get_style(self, style_id: str) -> dict[str, Any]:
        with self._lock, self.connect() as db:
            row = db.execute("SELECT profile_json FROM v2_styles WHERE style_id=?", (style_id,)).fetchone()
        if not row:
            raise KeyError(f"Không tìm thấy Style Profile: {style_id}")
        return json.loads(row["profile_json"])

    # ---- Skills ----
    def save_skill(self, skill: dict[str, Any], history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        sid = str(skill["skill_id"])
        now = time.time()
        with self._lock, self.connect() as db:
            cur = db.execute("SELECT history_json FROM v2_skills WHERE skill_id=?", (sid,)).fetchone()
            hist = history if history is not None else (json.loads(cur["history_json"]) if cur else [])
            db.execute(
                "INSERT INTO v2_skills(skill_id,category,version,status,skill_json,history_json,updated_at) VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(skill_id) DO UPDATE SET category=excluded.category, version=excluded.version, status=excluded.status, skill_json=excluded.skill_json, history_json=excluded.history_json, updated_at=excluded.updated_at",
                (sid, str(skill.get("category") or "capcut_visual"), str(skill.get("version") or "1.0.0"),
                 str(skill.get("status") or "active"), json.dumps(skill, ensure_ascii=False),
                 json.dumps(hist[-30:], ensure_ascii=False), now),
            )
        return skill

    def list_skills(self, category: str = "") -> list[dict[str, Any]]:
        with self._lock, self.connect() as db:
            if category:
                rows = db.execute("SELECT skill_json, history_json FROM v2_skills WHERE category=? ORDER BY skill_id", (category,)).fetchall()
            else:
                rows = db.execute("SELECT skill_json, history_json FROM v2_skills ORDER BY category, skill_id").fetchall()
        out = []
        for r in rows:
            s = json.loads(r["skill_json"])
            s["history"] = json.loads(r["history_json"] or "[]")
            out.append(s)
        return out

    def get_skill(self, skill_id: str) -> dict[str, Any]:
        with self._lock, self.connect() as db:
            row = db.execute("SELECT skill_json, history_json FROM v2_skills WHERE skill_id=?", (skill_id,)).fetchone()
        if not row:
            raise KeyError(f"Không tìm thấy skill: {skill_id}")
        s = json.loads(row["skill_json"])
        s["history"] = json.loads(row["history_json"] or "[]")
        return s

    # ---- Metrics & Audit ----
    def record_metric(self, project_id: str, name: str, value: float, tags: dict[str, Any] | None = None) -> None:
        with self._lock, self.connect() as db:
            db.execute(
                "INSERT INTO v2_metrics(project_id,metric_name,metric_value,tags_json,created_at) VALUES(?,?,?,?,?)",
                (project_id, name, float(value), json.dumps(tags or {}, ensure_ascii=False), time.time()),
            )

    def summarize_metrics(self, project_id: str) -> dict[str, Any]:
        with self._lock, self.connect() as db:
            rows = db.execute(
                "SELECT metric_name, COUNT(*) n, AVG(metric_value) avg_v, MAX(metric_value) max_v, SUM(metric_value) sum_v "
                "FROM v2_metrics WHERE project_id=? GROUP BY metric_name",
                (project_id,),
            ).fetchall()
            act_rows = db.execute(
                "SELECT status, COUNT(*) n FROM v2_actions WHERE project_id=? GROUP BY status",
                (project_id,),
            ).fetchall()
            tok_row = db.execute(
                "SELECT COALESCE(SUM(tokens_used), 0) tok, COALESCE(SUM(actions_used), 0) act FROM v2_agent_memory WHERE project_id=?",
                (project_id,),
            ).fetchone()
        by_name = {r["metric_name"]: {"count": r["n"], "avg": round(r["avg_v"] or 0.0, 2), "max": round(r["max_v"] or 0.0, 2), "sum": round(r["sum_v"] or 0.0, 2)} for r in rows}
        act_counts = {r["status"]: r["n"] for r in act_rows}
        total_act = sum(act_counts.values())
        ok_act = act_counts.get("VERIFIED", 0) + act_counts.get("COMPLETED", 0)
        fail_act = act_counts.get("FAILED", 0) + act_counts.get("REJECTED", 0)
        rec_act = act_counts.get("RECOVERED", 0)
        return {
            "metrics": by_name,
            "actions_total": total_act,
            "action_success_rate": round(ok_act / total_act, 3) if total_act else 0.0,
            "action_error_rate": round(fail_act / total_act, 3) if total_act else 0.0,
            "action_recovery_rate": round(rec_act / max(1, fail_act + rec_act), 3) if (fail_act + rec_act) else 0.0,
            "tokens_total": int(tok_row["tok"]) if tok_row else 0,
            "agent_actions_total": int(tok_row["act"]) if tok_row else 0,
        }

    def audit(self, project_id: str, actor: str, event: str, detail: dict[str, Any] | None = None) -> None:
        with self._lock, self.connect() as db:
            db.execute(
                "INSERT INTO v2_audit_logs(project_id,actor,event,detail_json,created_at) VALUES(?,?,?,?,?)",
                (project_id, str(actor)[:80], str(event)[:120], json.dumps(detail or {}, ensure_ascii=False), time.time()),
            )

    def list_audit_logs(self, project_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
        with self._lock, self.connect() as db:
            if project_id:
                rows = db.execute("SELECT * FROM v2_audit_logs WHERE project_id=? ORDER BY id DESC LIMIT ?", (project_id, int(limit))).fetchall()
            else:
                rows = db.execute("SELECT * FROM v2_audit_logs ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        out = []
        for r in reversed(rows):
            d = dict(r)
            d["detail"] = json.loads(d.pop("detail_json") or "{}")
            out.append(d)
        return out
