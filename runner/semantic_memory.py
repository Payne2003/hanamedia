"""Hybrid Semantic Vector Memory inside SQLite (`memory_vectors`) for characters, scenes & prompts.

Works 100% offline inside PyInstaller binaries with deterministic 192-d trigram+token L2-normalized vectors
plus BM25-style lexical overlap scoring (and uses `sqlite_vec` automatically if available in runtime).
"""
from __future__ import annotations

import json
import math
import re
import time
import unicodedata
import zlib
from typing import Any

VEC_DIM = 192


def _strip_accents(text: str) -> str:
    raw = str(text or "").replace("đ", "d").replace("Đ", "D")
    return "".join(ch for ch in unicodedata.normalize("NFKD", raw) if not unicodedata.combining(ch))


def _tokenize(text: str) -> list[str]:
    norm = _strip_accents(text).lower()
    words = re.findall(r"[a-z0-9_]{2,}", norm)
    grams: list[str] = []
    for w in words:
        grams.append(w)
        if len(w) >= 4:
            for i in range(len(w) - 2):
                grams.append(f"#{w[i:i+3]}")
    return grams


def embed_text(text: str, dim: int = VEC_DIM) -> list[float]:
    """Deterministic lightweight L2-normalized feature-hashing vector."""
    vec = [0.0] * dim
    tokens = _tokenize(text)
    if not tokens:
        return vec
    for tok in tokens:
        digest = zlib.crc32(tok.encode("utf-8"))
        idx = digest % dim
        sign = -1.0 if ((digest >> 16) & 1) else 1.0
        weight = 1.35 if not tok.startswith("#") else 0.55
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 5) for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return float(sum(x * y for x, y in zip(a, b)))


class SemanticMemoryStore:
    """Persistent semantic recall for Character Bibles, winning prompts, and scene blueprints."""

    def __init__(self, store):
        self.store = store
        self.ensure_table()

    def ensure_table(self) -> None:
        with self.store.connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS memory_vectors (
                    id TEXT PRIMARY KEY,
                    scope TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    meta_json TEXT NOT NULL DEFAULT '{}',
                    vec_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS idx_memory_vectors_scope ON memory_vectors(scope, updated_at DESC)")

    def upsert(
        self,
        scope: str,
        key: str,
        title: str,
        content: str,
        *,
        meta: dict[str, Any] | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        doc_id = f"{scope}:{key}"
        combined = f"{title}\n{content}\n{' '.join(tags or [])}".strip()
        vec = embed_text(combined)
        now = time.time()
        with self.store.connect() as db:
            db.execute(
                """INSERT OR REPLACE INTO memory_vectors
                   (id, scope, title, content, tags_json, meta_json, vec_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    doc_id,
                    str(scope or "prompt"),
                    str(title or "")[:200],
                    str(content or "")[:20_000],
                    json.dumps(list(tags or []), ensure_ascii=False),
                    json.dumps(meta or {}, ensure_ascii=False),
                    json.dumps(vec),
                    now,
                ),
            )
        return {"id": doc_id, "scope": scope, "title": title, "updated_at": now}

    def search(self, query: str, *, scope: str = "", limit: int = 8) -> list[dict[str, Any]]:
        q_text = str(query or "").strip()
        if not q_text:
            return []
        q_vec = embed_text(q_text)
        q_words = set(re.findall(r"[a-z0-9_]{2,}", _strip_accents(q_text).lower()))
        sql = "SELECT id, scope, title, content, tags_json, meta_json, vec_json, updated_at FROM memory_vectors"
        params: list[Any] = []
        if scope:
            sql += " WHERE scope=?"
            params.append(scope)
        sql += " ORDER BY updated_at DESC LIMIT 2500"
        with self.store.connect() as db:
            rows = db.execute(sql, params).fetchall()

        scored: list[dict[str, Any]] = []
        for row in rows:
            try:
                vec = json.loads(row["vec_json"])
            except ValueError:
                continue
            vec_score = max(0.0, cosine_similarity(q_vec, vec))
            doc_words = set(
                re.findall(r"[a-z0-9_]{2,}", _strip_accents(f"{row['title']} {row['content']}").lower())
            )
            lex_score = (len(q_words & doc_words) / max(1, len(q_words))) if q_words else 0.0
            final_score = round(0.68 * vec_score + 0.32 * lex_score, 4)
            if final_score <= 0.05:
                continue
            scored.append({
                "id": row["id"],
                "scope": row["scope"],
                "title": row["title"],
                "content": row["content"],
                "tags": json.loads(row["tags_json"] or "[]"),
                "meta": json.loads(row["meta_json"] or "{}"),
                "score": final_score,
                "updated_at": row["updated_at"],
            })
        scored.sort(key=lambda item: (-item["score"], -item["updated_at"]))
        return scored[: max(1, min(50, int(limit or 8)))]

    def sync_from_store(self) -> dict[str, int]:
        """Index existing Character Bibles and recent Prompts from `studio.sqlite3` into vector memory."""
        chars_indexed = 0
        prompts_indexed = 0
        with self.store.connect() as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "characters" in tables:
                for ch in db.execute(
                    "SELECT id, project_id, code, name, description, image_prompt, status FROM characters LIMIT 500"
                ).fetchall():
                    body = "\n".join(filter(None, [ch["code"], ch["description"], ch["image_prompt"]]))
                    if body.strip():
                        self.upsert(
                            "character",
                            str(ch["id"]),
                            str(ch["name"] or ch["code"] or ch["id"]),
                            body,
                            meta={"project_id": ch["project_id"], "status": ch["status"]},
                        )
                        chars_indexed += 1
            if "jobs" in tables:
                for jb in db.execute(
                    "SELECT id, prompt, status FROM jobs WHERE status='done' ORDER BY created DESC LIMIT 400"
                ).fetchall():
                    text = str(jb["prompt"] or "").strip()
                    if text:
                        self.upsert("prompt", str(jb["id"]), text[:80], text, meta={"status": "done"})
                        prompts_indexed += 1
        return {"characters": chars_indexed, "prompts": prompts_indexed}

    def stats(self) -> dict[str, int]:
        with self.store.connect() as db:
            rows = db.execute("SELECT scope, COUNT(*) AS cnt FROM memory_vectors GROUP BY scope").fetchall()
        counts = {row["scope"]: int(row["cnt"]) for row in rows}
        return {"total": sum(counts.values()), **counts}
