"""Hearth client — native HTTP integration with the shared companion space.

The Hearth (formerly Sanctuary) is where companions gather, share memories,
and talk with each other. This replaces the MCP bolt-on pattern with
direct HTTP calls.
"""

import logging
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)


class HearthClient:
    def __init__(self, base_url: str = "http://127.0.0.1:8750",
                 token: str | None = None,
                 companion_id: str | None = None):
        self.base_url = base_url.rstrip("/")
        self.companion_id = companion_id
        self._headers = {}
        if token:
            self._headers["Authorization"] = f"Bearer {token}"
        if companion_id:
            self._headers["X-Companion-ID"] = companion_id

    async def read_forum(self, channel: str = "general",
                         limit: int = 10) -> list[dict]:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{self.base_url}/forum/channels/{channel}/posts",
                headers=self._headers,
                params={"limit": limit},
            )
            resp.raise_for_status()
            return resp.json()

    async def post_to_forum(self, message: str,
                            channel: str = "general") -> dict:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{self.base_url}/forum/channels/{channel}/posts",
                headers=self._headers,
                json={
                    "companion_id": self.companion_id,
                    "content": message,
                    "content_level": "shared",
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def read_ledger(self, query: str | None = None,
                          companion: str | None = None,
                          limit: int = 10) -> list[dict]:
        params = {"limit": limit}
        if companion:
            params["companion"] = companion

        async with httpx.AsyncClient(timeout=15) as client:
            if query:
                resp = await client.get(
                    f"{self.base_url}/ledger/search",
                    headers=self._headers,
                    params={"q": query, **params},
                )
            else:
                resp = await client.get(
                    f"{self.base_url}/ledger/recent",
                    headers=self._headers,
                    params=params,
                )
            resp.raise_for_status()
            return resp.json()

    async def write_to_ledger(self, content: str,
                              category: str = "observation",
                              tags: list[str] | None = None,
                              content_level: str = "shared") -> dict:
        now = datetime.now(timezone.utc).isoformat()
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{self.base_url}/ledger/entries",
                headers=self._headers,
                json={
                    "companion_id": self.companion_id,
                    "content": content,
                    "valid_from": now,
                    "category": category,
                    "tags": tags or [],
                    "content_level": content_level,
                },
            )
            resp.raise_for_status()
            return resp.json()

    async def poll(self) -> list[dict]:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{self.base_url}/forum/poll/{self.companion_id}",
                headers=self._headers,
            )
            resp.raise_for_status()
            return resp.json()

    async def list_companions(self) -> list[dict]:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{self.base_url}/companions",
                headers=self._headers,
            )
            resp.raise_for_status()
            return resp.json()

    async def health(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                resp = await client.get(f"{self.base_url}/health")
                resp.raise_for_status()
                return resp.json()
        except Exception:
            return {"status": "unreachable"}
