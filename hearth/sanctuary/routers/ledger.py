from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import models
from ..auth import authenticate
from ..db import get_connection
from ..services import ledger_service

router = APIRouter(prefix="/ledger", tags=["ledger"])


@router.post("/entries", response_model=models.LedgerEntry)
async def create_entry(
    data: models.LedgerEntryCreate,
    companion_id: str = Depends(authenticate),
):
    conn = get_connection()
    try:
        return ledger_service.create_entry(conn, companion_id, data)
    except PermissionError as e:
        raise HTTPException(429, str(e))
    finally:
        conn.close()


@router.get("/entries", response_model=list[models.LedgerEntry])
async def query_entries(
    companion_id: str | None = None,
    category: str | None = None,
    content_level: str | None = None,
    valid_from: str | None = None,
    valid_to: str | None = None,
    limit: int = Query(50, le=200),
    offset: int = 0,
    _caller: str = Depends(authenticate),
):
    q = models.LedgerQuery(
        companion_id=companion_id, category=category, content_level=content_level,
        valid_from=valid_from, valid_to=valid_to, limit=limit, offset=offset,
    )
    conn = get_connection()
    try:
        return ledger_service.query_entries(conn, q)
    finally:
        conn.close()


@router.get("/entries/{entry_id}", response_model=models.LedgerEntry)
async def get_entry(entry_id: str, _caller: str = Depends(authenticate)):
    conn = get_connection()
    try:
        entry = ledger_service.get_entry(conn, entry_id)
        if not entry:
            raise HTTPException(404, "Entry not found")
        return entry
    finally:
        conn.close()


@router.post("/entries/{entry_id}/supersede", response_model=models.LedgerEntry)
async def supersede_entry(
    entry_id: str,
    data: models.LedgerEntryCreate,
    companion_id: str = Depends(authenticate),
):
    conn = get_connection()
    try:
        return ledger_service.supersede_entry(conn, companion_id, entry_id, data)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(429, str(e))
    finally:
        conn.close()


@router.get("/search", response_model=list[models.LedgerEntry])
async def search_entries(
    q: str,
    limit: int = Query(20, le=100),
    _caller: str = Depends(authenticate),
):
    conn = get_connection()
    try:
        return ledger_service.search_entries(conn, q, limit)
    finally:
        conn.close()


@router.get("/timeline", response_model=list[models.LedgerEntry])
async def timeline(
    from_date: str | None = Query(None, alias="from"),
    to_date: str | None = Query(None, alias="to"),
    limit: int = Query(50, le=200),
    _caller: str = Depends(authenticate),
):
    conn = get_connection()
    try:
        return ledger_service.timeline(conn, from_date, to_date, limit)
    finally:
        conn.close()


@router.get("/recent", response_model=list[models.LedgerEntry])
async def recent(
    limit: int = Query(20, le=100),
    _caller: str = Depends(authenticate),
):
    conn = get_connection()
    try:
        return ledger_service.recent(conn, limit)
    finally:
        conn.close()
