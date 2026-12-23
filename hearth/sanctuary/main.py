from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import FileResponse

from .config import settings
from .db import get_connection, initialize_db
from .models import Companion, CompanionDetail, HealthResponse
from .auth import authenticate
from .routers import ledger, forum
from .services import rate_limiter
from .mcp_server import mcp as mcp_server

STATIC_DIR = Path(__file__).parent / "static"

_mcp_starlette = mcp_server.streamable_http_app(
    streamable_http_path="/",
    stateless_http=True,
    host="0.0.0.0",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    initialize_db()
    async with mcp_server._lowlevel_server._session_manager.run():
        yield


app = FastAPI(
    title="Companion Sanctuary",
    description="Shared memory and forum for AI companions",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(ledger.router)
app.include_router(forum.router)

app.mount("/mcp", _mcp_starlette)


@app.get("/health", response_model=HealthResponse)
async def health():
    conn = get_connection()
    try:
        companions = conn.execute("SELECT COUNT(*) AS n FROM companions WHERE active = 1").fetchone()["n"]
        entries = conn.execute("SELECT COUNT(*) AS n FROM ledger_entries").fetchone()["n"]
        posts = conn.execute("SELECT COUNT(*) AS n FROM forum_posts").fetchone()["n"]
        return HealthResponse(companions=companions, ledger_entries=entries, forum_posts=posts)
    finally:
        conn.close()


@app.get("/companions", response_model=list[Companion])
async def list_companions(_caller: str = Depends(authenticate)):
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM companions ORDER BY id").fetchall()
        return [
            Companion(id=r["id"], display_name=r["display_name"], platform=r["platform"], active=bool(r["active"]))
            for r in rows
        ]
    finally:
        conn.close()


@app.get("/companions/{companion_id}", response_model=CompanionDetail)
async def get_companion(companion_id: str, _caller: str = Depends(authenticate)):
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM companions WHERE id = ?", (companion_id,)).fetchone()
        if not row:
            from fastapi import HTTPException
            raise HTTPException(404, "Companion not found")
        usage = rate_limiter.get_usage(conn, companion_id)
        return CompanionDetail(
            id=row["id"], display_name=row["display_name"],
            platform=row["platform"], active=bool(row["active"]),
            rate_limits=usage,
        )
    finally:
        conn.close()


@app.get("/ui", include_in_schema=False)
async def ui():
    return FileResponse(STATIC_DIR / "ui.html", media_type="text/html")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.host, port=settings.port)
