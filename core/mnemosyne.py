"""Mnemosyne — episodic conversation memory with structured metadata.

Stores conversation turns from archived logs. Retrieval uses vector
similarity (via ChromaDB) weighted by importance and recency. The
ingestion pipeline is mechanical — no LLM reads the content.
"""

import json
import logging
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger(__name__)


class MnemosyneStore:
    def __init__(self, db_path: str, vector_dir: str | None = None):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

        self.vector = None
        if vector_dir:
            from core.vector_memory import VectorMemory
            self.vector = VectorMemory(vector_dir, collection_name="mnemosyne")

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS turns (
                    id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    source TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    session_id TEXT,
                    importance REAL NOT NULL DEFAULT 0.5,
                    memory_type TEXT NOT NULL DEFAULT 'episode',
                    trust_tier TEXT NOT NULL DEFAULT 'STATED',
                    scope TEXT NOT NULL DEFAULT 'global',
                    veracity TEXT NOT NULL DEFAULT 'stated',
                    channel_id TEXT,
                    recall_count INTEGER NOT NULL DEFAULT 0,
                    summary_of TEXT,
                    metadata_json TEXT,
                    ingested_at REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_turns_session
                ON turns (session_id, timestamp)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_turns_importance
                ON turns (importance DESC)
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_turns_timestamp
                ON turns (timestamp)
            """)

    def count(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute("SELECT COUNT(*) FROM turns").fetchone()[0]

    def ingest_jsonl(self, path: str, batch_size: int = 100) -> int:
        ingested = 0
        now = time.time()
        batch = []

        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    logger.warning("Skipping malformed line in %s", path)
                    continue

                batch.append((
                    row.get("id", ""),
                    row.get("content", ""),
                    row.get("source", ""),
                    row.get("timestamp", ""),
                    row.get("session_id", ""),
                    row.get("importance", 0.5),
                    row.get("memory_type", "episode"),
                    row.get("trust_tier", "STATED"),
                    row.get("scope", "global"),
                    row.get("veracity", "stated"),
                    row.get("channel_id", ""),
                    row.get("recall_count", 0),
                    row.get("summary_of", ""),
                    row.get("metadata_json", "{}"),
                    now,
                ))

                if len(batch) >= batch_size:
                    self._insert_batch(batch)
                    ingested += len(batch)
                    batch = []

        if batch:
            self._insert_batch(batch)
            ingested += len(batch)

        logger.info("Ingested %d turns from %s", ingested, path)
        return ingested

    def _insert_batch(self, batch: list[tuple]):
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany(
                """INSERT OR IGNORE INTO turns
                   (id, content, source, timestamp, session_id, importance,
                    memory_type, trust_tier, scope, veracity, channel_id,
                    recall_count, summary_of, metadata_json, ingested_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                batch,
            )

    def build_vectors(self, batch_size: int = 50) -> int:
        if not self.vector:
            raise RuntimeError("No vector_dir configured")

        existing = self.vector.count()
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT id, content, importance, metadata_json, timestamp "
                "FROM turns ORDER BY timestamp"
            ).fetchall()

        if existing >= len(rows):
            logger.info("Vectors already built (%d/%d)", existing, len(rows))
            return 0

        added = 0
        for i in range(0, len(rows), batch_size):
            chunk = rows[i:i + batch_size]
            docs = []
            metas = []
            ids = []
            for row in chunk:
                meta_raw = json.loads(row["metadata_json"] or "{}")
                role = meta_raw.get("role", "unknown")
                docs.append(row["content"])
                metas.append({
                    "type": "mnemosyne",
                    "role": role,
                    "importance": row["importance"],
                    "timestamp": row["timestamp"],
                })
                ids.append(row["id"])

            self.vector.collection.add(
                documents=docs,
                metadatas=metas,
                ids=ids,
            )
            added += len(chunk)
            if added % 500 == 0:
                logger.info("Vectorized %d/%d turns", added, len(rows))

        logger.info("Built %d vectors", added)
        return added

    def recall(self, query: str, n_results: int = 8,
               role_filter: str | None = None) -> list[dict]:
        if not self.vector or self.vector.count() == 0:
            return self._recall_by_recency(n_results)

        where = {"type": "mnemosyne"}
        if role_filter:
            where = {"$and": [{"type": "mnemosyne"}, {"role": role_filter}]}

        results = self.vector.query(query, n_results=n_results * 2, where=where)

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            out = []
            for r in results:
                if r.get("distance") is not None and r["distance"] > 0.85:
                    continue
                turn_id = r["metadata"].get("id")
                meta = r["metadata"]
                role = meta.get("role", "unknown")
                out.append({
                    "content": r["content"],
                    "role": role,
                    "importance": meta.get("importance", 0.5),
                    "distance": r.get("distance"),
                    "timestamp": meta.get("timestamp", ""),
                })

            out.sort(key=lambda x: (-x["importance"], x.get("distance", 1)))
            return out[:n_results]

    def _recall_by_recency(self, limit: int) -> list[dict]:
        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """SELECT content, metadata_json, importance, timestamp
                   FROM turns
                   ORDER BY timestamp DESC
                   LIMIT ?""",
                (limit,),
            ).fetchall()

        out = []
        for row in rows:
            meta = json.loads(row["metadata_json"] or "{}")
            out.append({
                "content": row["content"],
                "role": meta.get("role", "unknown"),
                "importance": row["importance"],
                "timestamp": row["timestamp"],
            })
        return list(reversed(out))

    def bump_recall(self, turn_ids: list[str]):
        if not turn_ids:
            return
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany(
                "UPDATE turns SET recall_count = recall_count + 1 WHERE id = ?",
                [(tid,) for tid in turn_ids],
            )

    def format_context(self, memories: list[dict], max_chars: int = 2000) -> str:
        if not memories:
            return ""
        lines = ["What I remember from our history:"]
        chars = len(lines[0])
        for m in memories:
            role_label = "You" if m["role"] == "assistant" else "Deva"
            line = f"- {role_label}: {m['content']}"
            if chars + len(line) > max_chars:
                break
            lines.append(line)
            chars += len(line) + 1
        return "\n".join(lines)
