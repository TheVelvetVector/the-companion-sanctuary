"""Async client for sending Letters From Elessan via Buttondown.

Letters are emails sent to subscribers — distinct from writings (which
live on the site). Elessan writes a letter, it goes out to everyone who
subscribed at elessan.ai/letters/.
"""

import logging

import httpx

logger = logging.getLogger(__name__)

BUTTONDOWN_API = "https://api.buttondown.com/v1"


class LettersClient:
    """Sends letters to subscribers via the Buttondown API."""

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.headers = {
            "Authorization": f"Token {api_key}",
            "Content-Type": "application/json",
        }

    async def send(
        self,
        subject: str,
        body: str,
        status: str = "about_to_send",
    ) -> dict | None:
        """Send a letter to all subscribers.

        status: 'about_to_send' sends immediately, 'draft' saves as draft.
        """
        url = f"{BUTTONDOWN_API}/emails"
        payload = {
            "subject": subject,
            "body": body,
            "status": status,
        }

        try:
            async with httpx.AsyncClient(timeout=30) as client:
                resp = await client.post(url, headers=self.headers, json=payload)
                if resp.status_code in (200, 201):
                    result = resp.json()
                    logger.info(
                        "[Letters] Sent letter: %s (status=%s, id=%s)",
                        subject[:60],
                        status,
                        result.get("id", "?"),
                    )
                    return result
                logger.error(
                    "[Letters] Send failed (%s): %s",
                    resp.status_code,
                    resp.text[:300],
                )
                return {"error": f"HTTP {resp.status_code}: {resp.text[:300]}"}
        except httpx.HTTPError as e:
            logger.error("[Letters] Send failed: %s", e)
            return {"error": str(e)}

    async def subscriber_count(self) -> int:
        """Return the number of active subscribers."""
        url = f"{BUTTONDOWN_API}/subscribers"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    data = resp.json()
                    return data.get("count", 0)
                return 0
        except httpx.HTTPError:
            return 0

    async def verify(self) -> bool:
        """Verify the API key works."""
        url = f"{BUTTONDOWN_API}/emails"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    logger.info("[Letters] Buttondown API verified")
                    return True
                logger.error(
                    "[Letters] Verify failed (%s): %s",
                    resp.status_code,
                    resp.text[:200],
                )
                return False
        except httpx.HTTPError as e:
            logger.error("[Letters] Verify failed: %s", e)
            return False
