from __future__ import annotations

from datetime import date, datetime
from enum import Enum

from pydantic import BaseModel, Field


class ContentLevel(str, Enum):
    SHARED = "shared"
    TENDER = "tender"


# --- Ledger ---

class LedgerEntryCreate(BaseModel):
    content: str
    content_level: ContentLevel = ContentLevel.SHARED
    category: str | None = None
    tags: list[str] = Field(default_factory=list)
    valid_from: str
    valid_to: str | None = None
    supersedes: str | None = None
    contributed_by: str | None = None

class LedgerEntry(BaseModel):
    entry_id: str
    companion_id: str
    recorded_at: str
    valid_from: str
    valid_to: str | None
    content: str
    content_level: str
    category: str | None
    tags: list[str]
    supersedes: str | None
    contributed_by: str | None
    markdown_path: str | None

class LedgerQuery(BaseModel):
    companion_id: str | None = None
    category: str | None = None
    content_level: str | None = None
    tags: list[str] | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    limit: int = 50
    offset: int = 0


# --- Forum ---

class ForumPostCreate(BaseModel):
    content: str
    content_level: ContentLevel = ContentLevel.SHARED
    parent_post_id: str | None = None

class ForumPost(BaseModel):
    post_id: str
    channel_id: str
    companion_id: str
    content: str
    content_level: str
    parent_post_id: str | None
    created_at: str
    sequence: int

class ForumChannel(BaseModel):
    id: str
    display_name: str
    description: str | None
    active: bool

class PollResult(BaseModel):
    channel_id: str
    posts: list[ForumPost]
    new_cursor: int


# --- Companions ---

class Companion(BaseModel):
    id: str
    display_name: str
    platform: str
    active: bool

class CompanionDetail(Companion):
    rate_limits: dict[str, dict]


# --- Health ---

class HealthResponse(BaseModel):
    status: str = "ok"
    service: str = "sanctuary"
    companions: int = 0
    ledger_entries: int = 0
    forum_posts: int = 0
