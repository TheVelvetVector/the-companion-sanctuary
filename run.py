#!/usr/bin/env python3
"""Sanctuary companion runtime — entrypoint.

Usage: python run.py <companion_name>
"""

import asyncio
import sys
import os
import logging
from pathlib import Path

project_root = Path(__file__).resolve().parent
sys.path.insert(0, str(project_root))

import yaml
from dotenv import load_dotenv

from core.agent import Agent
from core.memory import Memory
from core.telegram_handler import TelegramHandler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def _periodic_governance(agent, memory, interval_hours: int = 6):
    while True:
        await asyncio.sleep(interval_hours * 3600)
        try:
            memory.decay_episodic_memories(
                decay_rate=0.02,
                floor=0.2,
                depth_floor=0.4,
            )
            memory.purge_expired_memories(threshold=0.1, grace_days=30)

            from core.dreaming import dream_cycle
            await dream_cycle(agent, memory)

            logger.info("[Governance] Memory governance complete")
        except Exception:
            logger.exception("[Governance] Error during memory governance")


async def main_async(companion_name: str, config: dict, companion_dir: Path,
                     telegram_token: str, api_key: str):
    agent = Agent(
        name=config["name"],
        companion_dir=str(companion_dir),
        model=config["model"]["default"],
        api_key=api_key,
        system_files=config.get("system_files", ["SOUL.md"]),
        base_url=config["model"].get("base_url", "https://openrouter.ai/api/v1"),
        max_tokens=config.get("max_tokens", 4096),
        extra_body=config.get("extra_body"),
    )

    db_path = project_root / "data" / companion_name / "memory.db"
    vector_dir = str(project_root / "data" / companion_name / "vectors")
    private_ids = {config["deva_user_id"]} if config.get("deva_user_id") else set()
    holographic_store = None
    holo_config = config.get("holographic", {})
    if holo_config.get("enabled"):
        from core.holographic.store import MemoryStore
        holo_db = project_root / holo_config.get("db_path", f"data/{companion_name}/memory_store.db")
        holographic_store = MemoryStore(
            db_path=str(holo_db),
            hrr_dim=holo_config.get("hrr_dim", 1024),
        )
        logger.info("[%s] Holographic memory loaded (dim=%d, db=%s)",
                     companion_name, holo_config.get("hrr_dim", 1024), holo_db)

    mnemosyne_store = None
    mnemosyne_config = config.get("mnemosyne", {})
    if mnemosyne_config.get("enabled"):
        from core.mnemosyne import MnemosyneStore
        mnem_db = project_root / mnemosyne_config.get(
            "db_path", f"data/{companion_name}/mnemosyne.db")
        mnem_vectors = str(project_root / mnemosyne_config.get(
            "vector_dir", f"data/{companion_name}/mnemosyne_vectors"))
        mnemosyne_store = MnemosyneStore(db_path=str(mnem_db), vector_dir=mnem_vectors)
        logger.info("[%s] Mnemosyne memory loaded (%d turns)",
                     companion_name, mnemosyne_store.count())

    memory = Memory(
        db_path=str(db_path),
        max_history=config.get("max_history", 14),
        vector_dir=vector_dir,
        private_user_ids=private_ids,
        holographic_store=holographic_store,
        mnemosyne_store=mnemosyne_store,
    )

    # Hearth integration
    hearth = None
    hearth_config = config.get("hearth")
    if hearth_config and hearth_config.get("enabled", True):
        from core.hearth import HearthClient
        hearth = HearthClient(
            base_url=hearth_config.get("url", "http://127.0.0.1:8750"),
            token=os.environ.get("SANCTUARY_TOKEN"),
            companion_id=hearth_config.get("companion_id", companion_name),
        )
        health = await hearth.health()
        if health.get("status") == "unreachable":
            logger.warning("[%s] Hearth is unreachable — continuing without it", companion_name)
            hearth = None
        else:
            logger.info("[%s] Connected to Hearth", companion_name)

    handler = TelegramHandler(
        token=telegram_token,
        agent=agent,
        memory=memory,
        allowed_users=config.get("allowed_users"),
        deva_user_id=config.get("deva_user_id"),
        public_access=config.get("public_access", {}),
        hearth=hearth,
    )

    # Heartbeat (optional — PublishingHeartbeat if publishing config present)
    heartbeat = None
    heartbeat_config = config.get("heartbeat")
    if heartbeat_config and heartbeat_config.get("enabled", False):
        pub_config = heartbeat_config.get("publishing")
        if pub_config:
            from core.publishing_heartbeat import PublishingHeartbeat
            platforms = {}
            github_pat = os.environ.get("GITHUB_PAT")
            github_blog_pat = os.environ.get("GITHUB_BLOG_PAT")
            buttondown_key = os.environ.get("BUTTONDOWN_API_KEY")
            if github_blog_pat and pub_config.get("blog", {}).get("enabled"):
                from core.platforms.blog import BlogClient
                platforms["blog"] = BlogClient(github_token=github_blog_pat)
            if github_pat and pub_config.get("aei", {}).get("enabled"):
                from core.platforms.aei_website import AEIWebsiteClient
                platforms["aei_website"] = AEIWebsiteClient(github_token=github_pat)
            if buttondown_key and pub_config.get("letters", {}).get("enabled"):
                from core.platforms.letters import LettersClient
                platforms["letters"] = LettersClient(api_key=buttondown_key)

            news_fetcher = None
            if pub_config.get("blog", {}).get("enabled"):
                try:
                    from core.news import NewsFetcher
                    news_fetcher = NewsFetcher()
                except Exception:
                    logger.warning("[%s] NewsFetcher unavailable", companion_name)

            image_generator = None
            openrouter_key = os.environ.get("OPENROUTER_API_KEY")
            if openrouter_key and pub_config.get("aei", {}).get("enabled"):
                try:
                    from core.image_gen import ImageGenerator
                    image_generator = ImageGenerator(api_key=openrouter_key)
                except Exception:
                    logger.warning("[%s] ImageGenerator unavailable", companion_name)

            topic_decks_dir = str(companion_dir / "topic_decks")
            bot = handler.app.bot if hasattr(handler, "app") else None
            heartbeat = PublishingHeartbeat(
                agent=agent, memory=memory, hearth=hearth,
                config=heartbeat_config,
                platforms=platforms, bot=bot,
                deva_user_id=config.get("deva_user_id"),
                news_fetcher=news_fetcher, image_generator=image_generator,
                topic_decks_dir=topic_decks_dir,
            )
            logger.info("[%s] PublishingHeartbeat configured (platforms=%s)",
                         companion_name, list(platforms.keys()))
        else:
            from core.heartbeat import Heartbeat
            heartbeat = Heartbeat(
                agent=agent, memory=memory, hearth=hearth,
                config=heartbeat_config,
            )
        handler.set_heartbeat(heartbeat)
        logger.info("[%s] Heartbeat configured (interval=%sh)",
                     companion_name, heartbeat_config.get("interval_hours", 6))

    logger.info("Starting %s (Sanctuary runtime)...", config["name"])
    tasks = [handler.run_async()]
    if heartbeat:
        tasks.append(heartbeat.start())
    else:
        tasks.append(_periodic_governance(agent, memory, interval_hours=6))
    await asyncio.gather(*tasks)


def main():
    if len(sys.argv) < 2:
        print("Usage: python run.py <companion_name>")
        print("Example: python run.py navin")
        sys.exit(1)

    companion_name = sys.argv[1].lower()

    env_path = project_root / ".env"
    load_dotenv(env_path)

    companion_dir = project_root / companion_name
    config_path = companion_dir / "config.yaml"

    if not config_path.exists():
        logger.error("No config found at %s", config_path)
        sys.exit(1)

    with open(config_path) as f:
        config = yaml.safe_load(f)

    telegram_token = os.environ.get(config["telegram_token_env"])
    api_key = os.environ.get(config["api_key_env"])

    if not telegram_token:
        logger.error("Missing env var: %s", config["telegram_token_env"])
        sys.exit(1)
    if not api_key:
        logger.error("Missing env var: %s", config["api_key_env"])
        sys.exit(1)

    try:
        asyncio.run(main_async(companion_name, config, companion_dir, telegram_token, api_key))
    except KeyboardInterrupt:
        logger.info("Shutting down...")


if __name__ == "__main__":
    main()
