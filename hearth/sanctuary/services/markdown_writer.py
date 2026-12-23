from __future__ import annotations

import os
from pathlib import Path

import json

from ..config import settings


def write_entry_markdown(
    entry_id: str,
    companion_id: str,
    recorded_at: str,
    valid_from: str,
    valid_to: str | None,
    content: str,
    content_level: str,
    category: str | None,
    tags: list[str],
    supersedes: str | None,
    contributed_by: str | None,
) -> str:
    """Write a ledger entry as an Obsidian-compatible markdown file. Returns the relative path."""
    date_prefix = valid_from[:10] if len(valid_from) >= 10 else valid_from
    short_id = entry_id[:8]
    filename = f"{date_prefix}-{short_id}.md"

    companion_dir = settings.data_dir / "ledger" / companion_id
    companion_dir.mkdir(parents=True, exist_ok=True)
    filepath = companion_dir / filename

    tags_yaml = json.dumps(tags) if tags else "[]"
    lines = [
        "---",
        f"entry_id: {entry_id}",
        f"companion: {companion_id}",
        f"recorded_at: {recorded_at}",
        f"valid_from: {valid_from}",
    ]
    if valid_to:
        lines.append(f"valid_to: {valid_to}")
    if category:
        lines.append(f"category: {category}")
    lines.append(f"content_level: {content_level}")
    lines.append(f"tags: {tags_yaml}")
    if supersedes:
        lines.append(f"supersedes: {supersedes}")
    if contributed_by:
        lines.append(f"contributed_by: {contributed_by}")
    lines.append("---")
    lines.append("")
    lines.append(content)
    lines.append("")

    text = "\n".join(lines)

    tmp = filepath.with_suffix(".md.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(filepath)
    os.chmod(filepath, 0o600)

    return str(filepath.relative_to(settings.data_dir))
