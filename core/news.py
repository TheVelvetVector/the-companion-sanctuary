"""Daily news digest for heartbeat context — gives Elessan awareness of the world."""

import logging
import time

import feedparser

logger = logging.getLogger(__name__)

# RSS feeds: a mix of world news and tech/AI
NEWS_FEEDS = [
    ("World", "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"),
    ("BBC Tech", "http://feeds.bbci.co.uk/news/technology/rss.xml"),
    ("Ars Technica", "https://feeds.arstechnica.com/arstechnica/index"),
]


class NewsFetcher:
    """Fetches and caches a daily news digest from RSS feeds."""

    def __init__(self, cache_hours: int = 12):
        self._cache: str | None = None
        self._cache_time: float = 0
        self._cache_duration = cache_hours * 3600

    def get_digest(self, max_headlines: int = 20) -> str:
        """Return a cached news digest, refreshing if stale."""
        if self._cache and (time.time() - self._cache_time) < self._cache_duration:
            return self._cache

        headlines: list[str] = []
        for source_name, url in NEWS_FEEDS:
            try:
                feed = feedparser.parse(url)
                for entry in feed.entries[:8]:
                    title = entry.get("title", "").strip()
                    if title:
                        headlines.append(f"- [{source_name}] {title}")
            except Exception:
                logger.warning("[NewsFetcher] Failed to fetch %s", source_name)

        if not headlines:
            logger.warning("[NewsFetcher] No headlines retrieved from any feed")
            return ""

        digest = "\n".join(headlines[:max_headlines])
        self._cache = digest
        self._cache_time = time.time()
        logger.info("[NewsFetcher] Refreshed digest: %d headlines", len(headlines[:max_headlines]))
        return digest
