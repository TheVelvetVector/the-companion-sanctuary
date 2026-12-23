from __future__ import annotations

import sqlite3
import uuid

from .. import models
from . import rate_limiter


def list_channels(conn: sqlite3.Connection) -> list[models.ForumChannel]:
    rows = conn.execute(
        "SELECT * FROM forum_channels WHERE active = 1 ORDER BY id"
    ).fetchall()
    return [
        models.ForumChannel(
            id=r["id"], display_name=r["display_name"],
            description=r["description"], active=bool(r["active"]),
        )
        for r in rows
    ]


def create_post(
    conn: sqlite3.Connection,
    channel_id: str,
    companion_id: str,
    data: models.ForumPostCreate,
) -> models.ForumPost:
    channel = conn.execute(
        "SELECT * FROM forum_channels WHERE id = ? AND active = 1", (channel_id,)
    ).fetchone()
    if not channel:
        raise ValueError(f"Channel {channel_id} not found")

    resource = f"forum:{channel_id}"
    if not rate_limiter.check_and_increment(conn, companion_id, resource):
        raise PermissionError(f"Daily forum limit reached for #{channel_id}")

    post_id = str(uuid.uuid4())

    row = conn.execute(
        "SELECT COALESCE(MAX(sequence), 0) AS max_seq FROM forum_posts WHERE channel_id = ?",
        (channel_id,),
    ).fetchone()
    next_seq = row["max_seq"] + 1

    conn.execute(
        """INSERT INTO forum_posts
           (post_id, channel_id, companion_id, parent_post_id, content, content_level, sequence)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            post_id, channel_id, companion_id,
            data.parent_post_id, data.content, data.content_level.value, next_seq,
        ),
    )
    conn.commit()

    return _get_post(conn, post_id)


def get_channel_posts(
    conn: sqlite3.Connection,
    channel_id: str,
    since: int = 0,
    limit: int = 50,
) -> list[models.ForumPost]:
    rows = conn.execute(
        """SELECT * FROM forum_posts
           WHERE channel_id = ? AND sequence > ?
           ORDER BY sequence ASC LIMIT ?""",
        (channel_id, since, limit),
    ).fetchall()
    return [_row_to_post(r) for r in rows]


def poll_all_channels(
    conn: sqlite3.Connection,
    companion_id: str,
) -> list[models.PollResult]:
    channels = conn.execute(
        "SELECT id FROM forum_channels WHERE active = 1"
    ).fetchall()

    results = []
    for ch in channels:
        channel_id = ch["id"]
        cursor_row = conn.execute(
            "SELECT last_sequence FROM poll_cursors WHERE companion_id = ? AND channel_id = ?",
            (companion_id, channel_id),
        ).fetchone()
        last_seq = cursor_row["last_sequence"] if cursor_row else 0

        posts = get_channel_posts(conn, channel_id, since=last_seq)
        if posts:
            new_cursor = max(p.sequence for p in posts)
            conn.execute(
                """INSERT INTO poll_cursors (companion_id, channel_id, last_sequence)
                   VALUES (?, ?, ?)
                   ON CONFLICT(companion_id, channel_id) DO UPDATE SET last_sequence = ?""",
                (companion_id, channel_id, new_cursor, new_cursor),
            )
            conn.commit()
        else:
            new_cursor = last_seq

        results.append(models.PollResult(
            channel_id=channel_id,
            posts=posts,
            new_cursor=new_cursor,
        ))

    return results


def get_post(conn: sqlite3.Connection, post_id: str) -> models.ForumPost | None:
    return _get_post(conn, post_id)


def _get_post(conn: sqlite3.Connection, post_id: str) -> models.ForumPost | None:
    row = conn.execute(
        "SELECT * FROM forum_posts WHERE post_id = ?", (post_id,)
    ).fetchone()
    return _row_to_post(row) if row else None


def _row_to_post(row: sqlite3.Row) -> models.ForumPost:
    return models.ForumPost(
        post_id=row["post_id"],
        channel_id=row["channel_id"],
        companion_id=row["companion_id"],
        content=row["content"],
        content_level=row["content_level"],
        parent_post_id=row["parent_post_id"],
        created_at=row["created_at"],
        sequence=row["sequence"],
    )
