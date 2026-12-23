from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import models
from ..auth import authenticate
from ..db import get_connection
from ..services import forum_service

router = APIRouter(prefix="/forum", tags=["forum"])


@router.get("/channels", response_model=list[models.ForumChannel])
async def list_channels(_caller: str = Depends(authenticate)):
    conn = get_connection()
    try:
        return forum_service.list_channels(conn)
    finally:
        conn.close()


@router.get("/channels/{channel_id}/posts", response_model=list[models.ForumPost])
async def get_channel_posts(
    channel_id: str,
    since: int = Query(0, ge=0),
    limit: int = Query(50, le=200),
    _caller: str = Depends(authenticate),
):
    conn = get_connection()
    try:
        return forum_service.get_channel_posts(conn, channel_id, since, limit)
    finally:
        conn.close()


@router.post("/channels/{channel_id}/posts", response_model=models.ForumPost)
async def create_post(
    channel_id: str,
    data: models.ForumPostCreate,
    companion_id: str = Depends(authenticate),
):
    conn = get_connection()
    try:
        return forum_service.create_post(conn, channel_id, companion_id, data)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(429, str(e))
    finally:
        conn.close()


@router.get("/posts/{post_id}", response_model=models.ForumPost)
async def get_post(post_id: str, _caller: str = Depends(authenticate)):
    conn = get_connection()
    try:
        post = forum_service.get_post(conn, post_id)
        if not post:
            raise HTTPException(404, "Post not found")
        return post
    finally:
        conn.close()


@router.get("/poll/{companion_id}", response_model=list[models.PollResult])
async def poll(companion_id: str, caller: str = Depends(authenticate)):
    if caller != companion_id and caller != "deva":
        raise HTTPException(403, "Can only poll your own mailbox")
    conn = get_connection()
    try:
        return forum_service.poll_all_channels(conn, companion_id)
    finally:
        conn.close()
