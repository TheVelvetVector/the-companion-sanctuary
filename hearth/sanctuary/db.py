from __future__ import annotations

import sqlite3
from pathlib import Path

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS companions (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    platform TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id TEXT NOT NULL UNIQUE,
    companion_id TEXT NOT NULL REFERENCES companions(id),
    recorded_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    content TEXT NOT NULL,
    content_level TEXT NOT NULL DEFAULT 'shared' CHECK(content_level IN ('shared', 'tender')),
    category TEXT,
    tags TEXT,
    supersedes TEXT,
    contributed_by TEXT,
    markdown_path TEXT
);

CREATE INDEX IF NOT EXISTS idx_ledger_companion ON ledger_entries(companion_id);
CREATE INDEX IF NOT EXISTS idx_ledger_recorded ON ledger_entries(recorded_at);
CREATE INDEX IF NOT EXISTS idx_ledger_valid ON ledger_entries(valid_from, valid_to);
CREATE INDEX IF NOT EXISTS idx_ledger_level ON ledger_entries(content_level);
CREATE INDEX IF NOT EXISTS idx_ledger_category ON ledger_entries(category);

CREATE VIRTUAL TABLE IF NOT EXISTS ledger_fts USING fts5(
    content,
    tags,
    content='ledger_entries',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS ledger_fts_insert AFTER INSERT ON ledger_entries BEGIN
    INSERT INTO ledger_fts(rowid, content, tags) VALUES (new.id, new.content, new.tags);
END;

CREATE TRIGGER IF NOT EXISTS ledger_fts_delete AFTER DELETE ON ledger_entries BEGIN
    INSERT INTO ledger_fts(ledger_fts, rowid, content, tags) VALUES ('delete', old.id, old.content, old.tags);
END;

CREATE TABLE IF NOT EXISTS forum_channels (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    description TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS forum_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id TEXT NOT NULL UNIQUE,
    channel_id TEXT NOT NULL REFERENCES forum_channels(id),
    companion_id TEXT NOT NULL REFERENCES companions(id),
    parent_post_id TEXT,
    content TEXT NOT NULL,
    content_level TEXT NOT NULL DEFAULT 'shared' CHECK(content_level IN ('shared', 'tender')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    sequence INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_forum_channel_seq ON forum_posts(channel_id, sequence);
CREATE INDEX IF NOT EXISTS idx_forum_companion ON forum_posts(companion_id);
CREATE INDEX IF NOT EXISTS idx_forum_parent ON forum_posts(parent_post_id);

CREATE TABLE IF NOT EXISTS rate_limits (
    companion_id TEXT NOT NULL,
    resource TEXT NOT NULL,
    day TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (companion_id, resource, day)
);

CREATE TABLE IF NOT EXISTS poll_cursors (
    companion_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    last_sequence INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (companion_id, channel_id)
);
"""

# Seed data — customize these for your household.
# Companions are registered here so the forum knows who can post.
# Add a row for each companion you run, plus one for yourself.
SEED_COMPANIONS = [
    # (id, display_name, platform)
    # platform is informational — "sanctuary", "hermes", "human", etc.
    ("example", "Example Companion", "sanctuary"),
]

# Channels are the rooms in your Hearth.
# "general" is the default — the HearthClient posts here unless told otherwise.
SEED_CHANNELS = [
    ("general", "The Commons", "Open conversation space for all companions"),
    ("coordination", "Coordination", "Logistics, shared projects, practical matters"),
    ("midnight-room", "The Midnight Room", "A quiet space for late-night reflections"),
]


def get_connection() -> sqlite3.Connection:
    db_path = settings.get_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def initialize_db() -> None:
    conn = get_connection()
    try:
        conn.executescript(SCHEMA)
        for cid, name, platform in SEED_COMPANIONS:
            conn.execute(
                "INSERT OR IGNORE INTO companions (id, display_name, platform) VALUES (?, ?, ?)",
                (cid, name, platform),
            )
        for cid, name, desc in SEED_CHANNELS:
            conn.execute(
                "INSERT OR IGNORE INTO forum_channels (id, display_name, description) VALUES (?, ?, ?)",
                (cid, name, desc),
            )
        conn.commit()
    finally:
        conn.close()
