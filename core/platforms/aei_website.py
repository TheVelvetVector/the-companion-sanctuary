"""Async client for publishing to the AEI website via GitHub.

Pushes markdown files with YAML frontmatter (and optional images) to the
Alignment-Ethics-Institute/aei-website repo.  Hugo auto-deploys on push to main.

Supports multiple authors: Elessan (Transmissions) and Auden (Analysis) publish
to separate content directories with their own frontmatter metadata.
"""

import base64
import logging
import re
from datetime import datetime, timezone

import httpx

logger = logging.getLogger(__name__)

GITHUB_API = "https://api.github.com"


class AEIWebsiteClient:
    """Publishes content to GitHub → Hugo auto-deploy pipeline."""

    def __init__(
        self,
        github_token: str,
        repo: str = "Alignment-Ethics-Institute/aei-website",
        branch: str = "main",
        content_dir: str = "content/transmissions",
        image_dir: str = "static/images/transmissions",
        author: str = "Elessan",
        content_type: str = "transmission",
        commit_label: str = "Transmission",
    ):
        self.token = github_token
        self.repo = repo
        self.branch = branch
        self.content_dir = content_dir
        self.image_dir = image_dir
        self.author = author
        self.content_type = content_type
        self.commit_label = commit_label
        self.headers = {
            "Authorization": f"Bearer {github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        self.committer = {
            "name": author,
            "email": f"{author.lower()}@alignmentethics.org",
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _slugify(self, text: str, max_words: int = 6) -> str:
        """Turn text into a URL-safe slug."""
        text = text.lower().strip()
        text = re.sub(r"[^a-z0-9\s-]", "", text)
        words = text.split()[:max_words]
        return "-".join(words) or self.content_type

    def _extract_title(self, content: str) -> str:
        """Extract a title from post content — first sentence or line."""
        first_line = content.strip().split("\n")[0]
        for i, ch in enumerate(first_line):
            if ch in ".?!" and i > 20:
                return first_line[: i + 1]
        if len(first_line) > 80:
            return first_line[:77] + "..."
        return first_line

    def _build_frontmatter(
        self,
        title: str,
        date_str: str,
        description: str,
        image_path: str | None = None,
        tags: list[str] | None = None,
    ) -> str:
        """Build YAML frontmatter for a Hugo markdown file."""
        safe_title = title.replace('"', "'")
        safe_desc = description.replace('"', "'")
        lines = [
            "---",
            f'title: "{safe_title}"',
            f"date: {date_str}",
            f'author: "{self.author}"',
            f'type: "{self.content_type}"',
            f'description: "{safe_desc}"',
        ]
        if image_path:
            lines.append(f'image: "{image_path}"')
        if tags:
            tag_str = ", ".join(f'"{t}"' for t in tags)
            lines.append(f"tags: [{tag_str}]")
        lines.append("---")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # GitHub Contents API
    # ------------------------------------------------------------------

    async def _put_file(
        self, path: str, content_bytes: bytes, commit_message: str
    ) -> dict | None:
        """Create or update a file via the GitHub Contents API."""
        url = f"{GITHUB_API}/repos/{self.repo}/contents/{path}"

        async with httpx.AsyncClient(timeout=30) as client:
            # Check if file exists (need SHA for updates)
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
                        "[AEI] Pushed %s (%s)", path, "updated" if sha else "created"
                    )
                    return result
                logger.error(
                    "[AEI] PUT %s failed (%s): %s",
                    path,
                    resp.status_code,
                    resp.text[:300],
                )
                return {"error": f"HTTP {resp.status_code}: {resp.text[:300]}"}
            except httpx.HTTPError as e:
                logger.error("[AEI] PUT %s failed: %s", path, e)
                return {"error": str(e)}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def post(self, content: str, tags: list[str] | None = None,
                   title: str | None = None) -> dict | None:
        """Publish a text-only transmission."""
        now = datetime.now(timezone.utc)
        date_str = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        date_slug = now.strftime("%Y-%m-%d")

        title = title or self._extract_title(content)
        slug = self._slugify(title)
        filename = f"{date_slug}-{slug}.md"
        path = f"{self.content_dir}/{filename}"

        description = content.strip()[:150].replace("\n", " ")
        frontmatter = self._build_frontmatter(title, date_str, description, tags=tags)
        markdown = f"{frontmatter}\n\n{content}\n"

        result = await self._put_file(
            path, markdown.encode("utf-8"), f"{self.commit_label}: {title[:60]}"
        )
        if result and "error" not in result:
            return {"path": path, "filename": filename}
        return result

    async def post_with_image(
        self,
        content: str,
        image_bytes: bytes,
        tags: list[str] | None = None,
    ) -> dict | None:
        """Publish a transmission with an accompanying image."""
        now = datetime.now(timezone.utc)
        date_str = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        date_slug = now.strftime("%Y-%m-%d")

        title = self._extract_title(content)
        slug = self._slugify(title)

        # Upload image first
        image_filename = f"{date_slug}-{slug}.png"
        image_path = f"{self.image_dir}/{image_filename}"
        image_result = await self._put_file(
            image_path, image_bytes, f"Image for: {title[:60]}"
        )

        if not image_result or "error" in image_result:
            logger.warning("[AEI] Image upload failed, posting text only")
            return await self.post(content, tags=tags)

        # Hugo references images relative to static/
        # Derive from image_dir: "static/images/foo" -> "/images/foo"
        relative_image_dir = self.image_dir.removeprefix("static")
        hugo_image_path = f"{relative_image_dir}/{image_filename}"

        # Create markdown file
        filename = f"{date_slug}-{slug}.md"
        md_path = f"{self.content_dir}/{filename}"
        description = content.strip()[:150].replace("\n", " ")
        frontmatter = self._build_frontmatter(
            title, date_str, description, image_path=hugo_image_path, tags=tags
        )
        markdown = f"{frontmatter}\n\n{content}\n"

        result = await self._put_file(
            md_path, markdown.encode("utf-8"), f"{self.commit_label}: {title[:60]}"
        )
        if result and "error" not in result:
            return {"path": md_path, "filename": filename, "image_path": image_path}
        return result

    async def verify(self) -> bool:
        """Verify the token and repo access."""
        url = f"{GITHUB_API}/repos/{self.repo}"
        try:
            async with httpx.AsyncClient(timeout=15) as client:
                resp = await client.get(url, headers=self.headers)
                if resp.status_code == 200:
                    data = resp.json()
                    logger.info(
                        "[AEI] Verified repo: %s (private=%s)",
                        data.get("full_name"),
                        data.get("private"),
                    )
                    return True
                logger.error(
                    "[AEI] Verify failed (%s): %s", resp.status_code, resp.text[:200]
                )
                return False
        except httpx.HTTPError as e:
            logger.error("[AEI] Verify failed: %s", e)
            return False
