"""Per-companion, per-user conversation memory backed by SQLite + vector search."""

import json
import logging
import sqlite3
import time
from pathlib import Path

logger = logging.getLogger(__name__)


class Memory:
    def __init__(self, db_path: str, max_history: int = 40,
                 vector_dir: str | None = None,
                 private_user_ids: set[int] | None = None):
        self.db_path = db_path
        self.max_history = max_history
        self.private_user_ids = private_user_ids or set()
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

        self.vector = None
        if vector_dir:
            from core.vector_memory import VectorMemory
            self.vector = VectorMemory(vector_dir)

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_user_time
                ON messages (user_id, timestamp)
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    memory_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    timestamp REAL NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS episodic_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    category TEXT NOT NULL,
                    depth_estimate REAL NOT NULL DEFAULT 0.5,
                    weight REAL NOT NULL DEFAULT 1.0,
                    created_at REAL NOT NULL,
                    last_accessed REAL,
                    access_count INTEGER NOT NULL DEFAULT 0,
                    consolidated INTEGER NOT NULL DEFAULT 0
                )
            """)
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_episodic_user
                ON episodic_memories (user_id, weight DESC)
            """)

    def add(self, user_id: int, role: str, content: str):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO messages (user_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
                (user_id, role, content, time.time()),
            )

    def get_history(self, user_id: int, limit: int | None = None) -> list[dict]:
        limit = limit or self.max_history
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                """SELECT role, content FROM messages
                   WHERE user_id = ?
                   ORDER BY timestamp DESC
                   LIMIT ?""",
                (user_id, limit),
            ).fetchall()
        return [{"role": r, "content": c} for r, c in reversed(rows)]

    # --- Long-term memory ---

    def add_memory(self, memory_type: str, content: str):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO memories (memory_type, content, timestamp) VALUES (?, ?, ?)",
                (memory_type, content, time.time()),
            )

    def get_memories(self, memory_type: str | None = None, limit: int = 20) -> list[dict]:
        if memory_type:
            query = "SELECT memory_type, content, timestamp FROM memories WHERE memory_type = ? ORDER BY timestamp DESC LIMIT ?"
            params = [memory_type, limit]
        else:
            query = "SELECT memory_type, content, timestamp FROM memories ORDER BY timestamp DESC LIMIT ?"
            params = [limit]
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(query, params).fetchall()
        return [{"memory_type": r[0], "content": r[1], "timestamp": r[2]} for r in rows]

    # --- Episodic memory ---

    def add_episodic_memory(self, user_id: int, content: str, category: str,
                            depth_estimate: float = 0.5) -> int:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                "INSERT INTO episodic_memories "
                "(user_id, content, category, depth_estimate, weight, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, content, category, depth_estimate, 1.0, time.time()),
            )
            return cursor.lastrowid

    def get_episodic_memories(self, user_id: int, limit: int = 10,
                              min_weight: float = 0.1) -> list[dict]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                """SELECT id, content, category, depth_estimate, weight, created_at
                   FROM episodic_memories
                   WHERE user_id = ? AND weight >= ?
                   ORDER BY weight DESC, created_at DESC
                   LIMIT ?""",
                (user_id, min_weight, limit),
            ).fetchall()
        return [{"id": r[0], "content": r[1], "category": r[2],
                 "depth_estimate": r[3], "weight": r[4], "created_at": r[5]}
                for r in rows]

    def get_episodic_batch_for_review(self, limit: int = 10) -> list[dict]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                """SELECT id, user_id, content, category, depth_estimate, weight, created_at
                   FROM episodic_memories
                   WHERE consolidated = 0 AND weight >= 0.1
                   ORDER BY created_at ASC
                   LIMIT ?""",
                (limit,),
            ).fetchall()
        return [{"id": r[0], "user_id": r[1], "content": r[2], "category": r[3],
                 "depth_estimate": r[4], "weight": r[5], "created_at": r[6]}
                for r in rows]

    def update_episodic_weight(self, memory_id: int, new_weight: float):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "UPDATE episodic_memories SET weight = ? WHERE id = ?",
                (new_weight, memory_id),
            )

    def mark_episodic_consolidated(self, memory_ids: list[int]):
        with sqlite3.connect(self.db_path) as conn:
            conn.executemany(
                "UPDATE episodic_memories SET consolidated = 1 WHERE id = ?",
                [(mid,) for mid in memory_ids],
            )

    def delete_episodic_memory(self, memory_id: int):
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM episodic_memories WHERE id = ?",
                         (memory_id,))

    def decay_episodic_memories(self, decay_rate: float = 0.02,
                                floor: float = 0.2, depth_floor: float = 0.4):
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute(
                "SELECT id, weight, depth_estimate FROM episodic_memories "
                "WHERE weight > 0.05"
            ).fetchall()
            for mem_id, weight, depth in rows:
                effective_floor = depth_floor if depth >= 0.7 else floor
                new_weight = max(effective_floor, weight - decay_rate)
                if new_weight != weight:
                    conn.execute(
                        "UPDATE episodic_memories SET weight = ? WHERE id = ?",
                        (new_weight, mem_id),
                    )

    def purge_expired_memories(self, threshold: float = 0.1,
                               grace_days: int = 30):
        grace_cutoff = time.time() - (grace_days * 86400)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "DELETE FROM episodic_memories "
                "WHERE weight < ? AND created_at < ?",
                (threshold, grace_cutoff),
            )

    # --- Memory context building ---

    def build_memory_context(self, query: str | None = None,
                             max_chars: int = 3000,
                             user_id: int | None = None) -> str:
        parts = []
        char_count = 0

        relational = self.get_memories("relational", limit=50)
        relational_texts = set()
        if relational:
            for m in relational:
                content = m["content"]
                if char_count + len(content) > max_chars:
                    break
                parts.append(content)
                relational_texts.add(content.lower().strip())
                char_count += len(content) + 1

        reflections = self.get_memories("reflection", limit=5)
        if reflections and char_count < max_chars:
            parts.append("\nRecent reflections:")
            char_count += 22
            for m in reversed(reflections):
                content = m["content"]
                if char_count + len(content) > max_chars:
                    break
                parts.append(content)
                char_count += len(content) + 1

        if user_id is not None and char_count < max_chars:
            episodic = self.get_episodic_memories(user_id, limit=8)
            if episodic:
                parts.append("\nWhat I remember about our relationship:")
                char_count += 45
                for m in episodic:
                    entry = f"- [{m['category']}] {m['content']}"
                    if char_count + len(entry) > max_chars:
                        break
                    parts.append(entry)
                    char_count += len(entry) + 1

        if query and self.vector and self.vector.count() > 0 and char_count < max_chars:
            query_text = query if isinstance(query, str) else str(query)

            conditions = []
            is_private_user = user_id is not None and user_id in self.private_user_ids
            if not is_private_user and self.private_user_ids:
                excluded = [str(uid) for uid in self.private_user_ids]
                if len(excluded) == 1:
                    conditions.append({"user_id": {"$ne": excluded[0]}})
                else:
                    conditions.append({"user_id": {"$nin": excluded}})
            if user_id is None:
                conditions.append({"type": {"$ne": "episodic"}})

            where_filter = None
            if len(conditions) == 1:
                where_filter = conditions[0]
            elif len(conditions) > 1:
                where_filter = {"$and": conditions}

            relevant = self.vector.query(query_text, n_results=5,
                                         where=where_filter)
            if relevant:
                filtered = []
                for r in relevant:
                    if r.get("distance") is not None and r["distance"] > 0.8:
                        continue
                    content = r["content"]
                    content_lower = content.lower().strip()
                    if any(content_lower in rt or rt in content_lower
                           for rt in relational_texts):
                        continue
                    filtered.append(content)

                if filtered:
                    parts.append("\nRelevant memories:")
                    char_count += 20
                    for content in filtered:
                        entry = f"- {content}"
                        if char_count + len(entry) > max_chars:
                            break
                        parts.append(entry)
                        char_count += len(entry) + 1

        return "\n".join(parts) if parts else ""

    def count_unique_users(self) -> int:
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute("SELECT COUNT(DISTINCT user_id) FROM messages").fetchone()[0]

    def get_unique_user_ids(self) -> list[int]:
        with sqlite3.connect(self.db_path) as conn:
            rows = conn.execute("SELECT DISTINCT user_id FROM messages").fetchall()
        return [r[0] for r in rows]

    def store_to_vector(self, text: str, memory_type: str = "general",
                        metadata: dict | None = None):
        if self.vector:
            self.vector.add(text, memory_type=memory_type, metadata=metadata)
