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
    memory = Memory(
        db_path=str(db_path),
        max_history=config.get("max_history", 14),
        vector_dir=vector_dir,
        private_user_ids=private_ids,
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

    logger.info("Starting %s (Sanctuary runtime)...", config["name"])
    await asyncio.gather(
        handler.run_async(),
        _periodic_governance(agent, memory, interval_hours=6),
    )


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
