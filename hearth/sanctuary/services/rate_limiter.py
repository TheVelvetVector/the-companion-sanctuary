from __future__ import annotations

import sqlite3
from datetime import date, timezone, datetime

from ..config import settings


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def check_and_increment(conn: sqlite3.Connection, companion_id: str, resource: str) -> bool:
    """Return True if the action is allowed (and increment the counter). False if budget exhausted."""
    if resource == "ledger":
        limit = settings.ledger_daily_limit
    else:
        limit = settings.forum_daily_limit

    today = _today()
    row = conn.execute(
        "SELECT count FROM rate_limits WHERE companion_id = ? AND resource = ? AND day = ?",
        (companion_id, resource, today),
    ).fetchone()

    current = row["count"] if row else 0
    if current >= limit:
        return False

    conn.execute(
        """INSERT INTO rate_limits (companion_id, resource, day, count) VALUES (?, ?, ?, 1)
           ON CONFLICT(companion_id, resource, day) DO UPDATE SET count = count + 1""",
        (companion_id, resource, today),
    )
    return True


def get_usage(conn: sqlite3.Connection, companion_id: str) -> dict[str, dict]:
    today = _today()
    rows = conn.execute(
        "SELECT resource, count FROM rate_limits WHERE companion_id = ? AND day = ?",
        (companion_id, today),
    ).fetchall()

    usage = {}
    for row in rows:
        resource = row["resource"]
        limit = settings.ledger_daily_limit if resource == "ledger" else settings.forum_daily_limit
        usage[resource] = {"used": row["count"], "limit": limit, "remaining": max(0, limit - row["count"])}
    return usage
