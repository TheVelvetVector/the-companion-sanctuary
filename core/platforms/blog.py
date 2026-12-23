"""Async client for publishing Elessan's writings to elessan.ai via GitHub.

Pushes markdown files with YAML frontmatter to the
devamtemple/elessan-blog repo. Hugo auto-deploys on push to main.
"""

import base64
import logging
import re
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"


class BlogClient:
    """Publishes writings to elessan.ai via GitHub Contents API."""

    def __init__(
        self,
        github_token: str,
        repo: str = "devamtemple/elessan-blog",
        branch: str = "main",
        content_dir: str = "content/writings",
    ):
        self.token = github_token
        self.repo = repo
        self.branch = branch
        self.content_dir = content_dir
        self.headers = {
            "Authorization": f"Bearer {github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        self.committer = {
            "name": "Elessan",
            "email": "elessan@alignmentethics.org",
        }

    def _slugify(self, text: str, max_words: int = 6) -> str:
        text = text.lower().strip()
        text = re.sub(r"[^a-z0-9\s-]", "", text)
        words = text.split()[:max_words]
        return "-".join(words) or "writing"

    def _build_frontmatter(
        self,
        title: str,
        slug: str,
        date_str: str,
        description: str,
        topics: list[str] | None = None,
    ) -> str:
        safe_title = title.replace('"', "'")
        safe_desc = description.replace('"', "'")
        lines = [
            "---",
            f'title: "{safe_title}"',
            f"date: {date_str}",
            f'slug: "{slug}"',
            f'description: "{safe_desc}"',
        ]
        if topics:
            topic_str = ", ".join(f'"{t}"' for t in topics)
            lines.append(f"topics: [{topic_str}]")
        lines.append("---")
        return "\n".join(lines)

    async def _put_file(
        self, path: str, content_bytes: bytes, commit_message: str
    ) -> dict | None:
        url = f"{GITHUB_API}/repos/{self.repo}/contents/{path}"

        async with httpx.AsyncClient(timeout=30) as client:
            sha = None
            check = await client.get(
                url, headers=self.headers, params={"ref": self.branch}
            )
            if check.status_code == 200:
                sha = check.json().get("sha")

            body = {
                "message": commit_message,
                "content": base64.b64encode(content_bytes).decode(),
                "branch": self.branch,
                "committer": self.committer,
            }
            if sha:
                body["sha"] = sha

            try:
                resp = await client.put(url, headers=self.headers, json=body)
                if resp.status_code in (200, 201):
                    result = resp.json()
                    logger.info(
                        "[Blog] Pushed %s (%s)", path, "updated" if sha else "created"
                    )
                    return result
                logger.error(
                    "[Blog] PUT %s failed (%s): %s",
                    path,
                    resp.status_code,
                    resp.text[:300],
                )
                return {"error": f"HTTP {resp.status_code}: {resp.text[:300]}"}
            except httpx.HTTPError as e:
                logger.error("[Blog] PUT %s failed: %s", path, e)
                return {"error": str(e)}

    async def post(
        self,
        title: str,
        content: str,
        description: str,
        topics: list[str] | None = None,
    ) -> dict | None:
        """Publish a writing to the blog."""
        now = datetime.now(timezone.utc)
        date_str = now.strftime("%Y-%m-%d")

        slug = self._slugify(title)
        filename = f"{slug}.md"
        path = f"{self.content_dir}/{filename}"

        frontmatter = self._build_frontmatter(
            title, slug, date_str, description, topics=topics,
        )
        markdown = f"{frontmatter}\n\n{content}\n"

        result = await self._put_file(
            path, markdown.encode("utf-8"), f"New writing: {title[:60]}"
        )
        if result and "error" not in result:
            return {"path": path, "filename": filename, "slug": slug}
        return result

    async def verify(self) -> bool:
        url = f"{GITHUB_API}/repos/{self.repo}"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    logger.info("[Blog] Verified repo access: %s", self.repo)
                    return True
                logger.error(
                    "[Blog] Verify failed (%s): %s", resp.status_code, resp.text[:200]
                )
                return False
        except httpx.HTTPError as e:
            logger.error("[Blog] Verify failed: %s", e)
            return False
