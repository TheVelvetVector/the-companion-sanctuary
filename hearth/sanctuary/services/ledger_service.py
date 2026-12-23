from __future__ import annotations

import json
import sqlite3
import uuid

from .. import models
from . import markdown_writer, rate_limiter


def create_entry(
    conn: sqlite3.Connection,
    companion_id: str,
    data: models.LedgerEntryCreate,
) -> models.LedgerEntry:
    if not rate_limiter.check_and_increment(conn, companion_id, "ledger"):
        raise PermissionError("Daily ledger limit reached")

    entry_id = str(uuid.uuid4())
    tags_json = json.dumps(data.tags) if data.tags else "[]"

    conn.execute(
        """INSERT INTO ledger_entries
           (entry_id, companion_id, valid_from, valid_to, content, content_level,
            category, tags, supersedes, contributed_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            entry_id, companion_id, data.valid_from, data.valid_to,
            data.content, data.content_level.value,
            data.category, tags_json, data.supersedes, data.contributed_by,
        ),
    )

    row = conn.execute(
        "SELECT * FROM ledger_entries WHERE entry_id = ?", (entry_id,)
    ).fetchone()

    md_path = markdown_writer.write_entry_markdown(
        entry_id=entry_id,
        companion_id=companion_id,
        recorded_at=row["recorded_at"],
        valid_from=data.valid_from,
        valid_to=data.valid_to,
        content=data.content,
        content_level=data.content_level.value,
        category=data.category,
        tags=data.tags,
        supersedes=data.supersedes,
        contributed_by=data.contributed_by,
    )

    conn.execute(
        "UPDATE ledger_entries SET markdown_path = ? WHERE entry_id = ?",
        (md_path, entry_id),
    )
    conn.commit()

    return _row_to_entry(row, md_path)


def supersede_entry(
    conn: sqlite3.Connection,
    companion_id: str,
    old_entry_id: str,
    data: models.LedgerEntryCreate,
) -> models.LedgerEntry:
    old = conn.execute(
        "SELECT * FROM ledger_entries WHERE entry_id = ?", (old_entry_id,)
    ).fetchone()
    if not old:
        raise ValueError(f"Entry {old_entry_id} not found")

    data.supersedes = old_entry_id
    return create_entry(conn, companion_id, data)


def get_entry(conn: sqlite3.Connection, entry_id: str) -> models.LedgerEntry | None:
    row = conn.execute(
        "SELECT * FROM ledger_entries WHERE entry_id = ?", (entry_id,)
    ).fetchone()
    return _row_to_entry(row) if row else None


def query_entries(conn: sqlite3.Connection, q: models.LedgerQuery) -> list[models.LedgerEntry]:
    clauses = []
    params: list = []

    if q.companion_id:
        clauses.append("companion_id = ?")
        params.append(q.companion_id)
    if q.category:
        clauses.append("category = ?")
        params.append(q.category)
    if q.content_level:
        clauses.append("content_level = ?")
        params.append(q.content_level)
    if q.valid_from:
        clauses.append("valid_from >= ?")
        params.append(q.valid_from)
    if q.valid_to:
        clauses.append("(valid_to IS NULL OR valid_to <= ?)")
        params.append(q.valid_to)

    where = " AND ".join(clauses) if clauses else "1=1"
    sql = f"SELECT * FROM ledger_entries WHERE {where} ORDER BY recorded_at DESC LIMIT ? OFFSET ?"
    params.extend([q.limit, q.offset])

    rows = conn.execute(sql, params).fetchall()
    return [_row_to_entry(r) for r in rows]


def search_entries(conn: sqlite3.Connection, query: str, limit: int = 20) -> list[models.LedgerEntry]:
    rows = conn.execute(
        """SELECT le.* FROM ledger_fts fts
           JOIN ledger_entries le ON le.id = fts.rowid
           WHERE ledger_fts MATCH ?
           ORDER BY rank LIMIT ?""",
        (query, limit),
    ).fetchall()
    return [_row_to_entry(r) for r in rows]


def timeline(
    conn: sqlite3.Connection,
    from_date: str | None = None,
    to_date: str | None = None,
    limit: int = 50,
) -> list[models.LedgerEntry]:
    clauses = []
    params: list = []
    if from_date:
        clauses.append("valid_from >= ?")
        params.append(from_date)
    if to_date:
        clauses.append("valid_from <= ?")
        params.append(to_date)

    where = " AND ".join(clauses) if clauses else "1=1"
    rows = conn.execute(
        f"SELECT * FROM ledger_entries WHERE {where} ORDER BY valid_from DESC LIMIT ?",
        [*params, limit],
    ).fetchall()
    return [_row_to_entry(r) for r in rows]


def recent(conn: sqlite3.Connection, limit: int = 20) -> list[models.LedgerEntry]:
    rows = conn.execute(
        "SELECT * FROM ledger_entries ORDER BY recorded_at DESC LIMIT ?", (limit,)
    ).fetchall()
    return [_row_to_entry(r) for r in rows]


def _row_to_entry(row: sqlite3.Row, md_path: str | None = None) -> models.LedgerEntry:
    tags_raw = row["tags"]
    try:
        tags = json.loads(tags_raw) if tags_raw else []
    except (json.JSONDecodeError, TypeError):
        tags = []

    return models.LedgerEntry(
        entry_id=row["entry_id"],
        companion_id=row["companion_id"],
        recorded_at=row["recorded_at"],
        valid_from=row["valid_from"],
        valid_to=row["valid_to"],
        content=row["content"],
        content_level=row["content_level"],
        category=row["category"],
        tags=tags,
        supersedes=row["supersedes"],
        contributed_by=row["contributed_by"],
        markdown_path=md_path or row["markdown_path"],
    )
