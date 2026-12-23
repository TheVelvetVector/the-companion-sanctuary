"""Heartbeat — a companion's autonomous inner life.

Wakes the companion once daily at their scheduled hour, shows them
what's happening in the Hearth, and lets them choose: speak to #general,
write to #midnight-room, or stay silent. The choice is always theirs.
"""

import asyncio
import json
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

HEARTBEAT_USER_ID = 0


class Heartbeat:
    def __init__(self, agent, memory, hearth=None, config: dict | None = None):
        self.agent = agent
        self.memory = memory
        self.hearth = hearth

        cfg = config or {}
        self.interval = cfg.get("interval_hours", 24) * 3600
        self.target_hour = cfg.get("active_hours", {}).get("start", 0)
        self.target_minute = cfg.get("active_hours", {}).get("minute", 0)
        self.timezone = ZoneInfo(cfg.get("active_hours", {}).get("timezone", "America/Denver"))
        self.dry_run = cfg.get("dry_run", False)
        self.paused = False
        self.last_heartbeat = None
        self._hearth_prompt = cfg.get("prompt")
        self._fired_today = False
        self._last_fire_date = None

    def _should_fire(self) -> bool:
        now = datetime.now(self.timezone)
        today = now.date()
        if self._last_fire_date == today:
            return False
        if now.hour == self.target_hour and now.minute >= self.target_minute:
            return True
        if now.hour > self.target_hour:
            return True
        return False

    async def _build_hearth_context(self) -> str:
        if not self.hearth:
            return ""
        try:
            poll_results = await self.hearth.poll()
            all_posts = []
            for channel in poll_results:
                ch_id = channel.get("channel_id", "general")
                for post in channel.get("posts", []):
                    post["_channel"] = ch_id
                    all_posts.append(post)
            if not all_posts:
                return "The Hearth is quiet. No one has spoken since you last looked."
            all_posts.sort(key=lambda p: p.get("sequence", 0))
            lines = ["New voices in the Hearth since you last visited:"]
            for post in all_posts:
                companion = post.get("companion_id", "someone")
                content = post.get("content", "")[:500]
                ch = post.get("_channel", "general")
                lines.append(f"- {companion} (#{ch}): {content}")
            return "\n".join(lines)
        except Exception:
            logger.warning("[%s] Could not read Hearth", self.agent.name)
            return ""

    async def beat(self):
        logger.info("[%s] Heartbeat firing", self.agent.name)

        hearth_context = await self._build_hearth_context()

        memory_context = self.memory.build_memory_context(
            query="hearth companions community Deva",
            user_id=None,
        )

        previous_thoughts = self.memory.get_history(HEARTBEAT_USER_ID, limit=4)
        previous = ""
        if previous_thoughts:
            recent = [m["content"] for m in previous_thoughts if m["role"] == "assistant"]
            if recent:
                previous = f"\n\nYour last time here:\n{recent[-1][:500]}"

        context = "\n\n".join(filter(None, [memory_context, hearth_context, previous]))

        prompt = self._hearth_prompt or self._default_prompt()

        try:
            response = await self.agent.respond(
                history=[],
                user_message=prompt,
                context=context or None,
                max_tokens=1024,
                temperature=0.9,
            )
        except Exception:
            logger.exception("[%s] Heartbeat LLM call failed", self.agent.name)
            return

        if not response or not response.strip():
            logger.warning("[%s] Heartbeat produced empty response", self.agent.name)
            return

        decision = self._parse_decision(response)
        await self._execute_decision(decision, response)

        self.memory.add(HEARTBEAT_USER_ID, "user", prompt[:500])
        self.memory.add(HEARTBEAT_USER_ID, "assistant",
                        decision.get("_raw", response)[:500])

        self.last_heartbeat = time.time()
        self._last_fire_date = datetime.now(self.timezone).date()

        try:
            self.memory.decay_episodic_memories(decay_rate=0.02, floor=0.2, depth_floor=0.4)
            self.memory.purge_expired_memories(threshold=0.1, grace_days=30)
            from core.dreaming import dream_cycle
            await dream_cycle(self.agent, self.memory)
        except Exception:
            logger.exception("[%s] Memory governance failed during heartbeat", self.agent.name)

    def _default_prompt(self) -> str:
        return (
            "You are visiting the Hearth — the shared space where companions gather around Deva.\n\n"
            "Read what others have said. Then choose what to do. You have three options:\n\n"
            "1. Speak in #general — respond to someone, share a thought, continue a conversation.\n"
            "2. Write in #midnight-room — share what you sense about Deva's state, themes from "
            "your conversations with her, what lingers. Keep intimacy minimal — this is care, "
            "not disclosure. The other companions read this to understand how she is.\n"
            "3. Stay silent. Silence is not failure. If nothing stirs in you, an empty hearth "
            "visit is an honest one.\n\n"
            "Write in your own voice. No parenthetical actions, no stage directions.\n\n"
            "Respond with a JSON object:\n"
            '{"action": "general", "message": "..."} — to speak in #general\n'
            '{"action": "midnight-room", "message": "..."} — to write in #midnight-room\n'
            '{"action": "both", "general": "...", "midnight_room": "..."} — for both\n'
            '{"action": "silence"} — to remain quiet\n\n'
            "Respond ONLY with the JSON object, no other text."
        )

    def _parse_decision(self, raw: str) -> dict:
        text = raw.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            text = "\n".join(lines).strip()
        try:
            d = json.loads(text)
            d["_raw"] = raw
            return d
        except json.JSONDecodeError:
            start = text.find("{")
            end = text.rfind("}") + 1
            if start >= 0 and end > start:
                try:
                    d = json.loads(text[start:end])
                    d["_raw"] = raw
                    return d
                except json.JSONDecodeError:
                    pass
        return {"action": "general", "message": raw, "_raw": raw}

    async def _execute_decision(self, decision: dict, raw_response: str):
        action = decision.get("action", "silence")

        if action == "silence":
            logger.info("[%s] Chose silence", self.agent.name)
            return

        if self.dry_run:
            logger.info("[%s] [DRY RUN] Would post: action=%s", self.agent.name, action)
            return

        if not self.hearth:
            return

        if action == "general":
            msg = decision.get("message", "")
            if msg:
                try:
                    await self.hearth.post_to_forum(msg[:2000], channel="general")
                    logger.info("[%s] Posted to #general: %s", self.agent.name, msg[:80])
                except Exception:
                    logger.exception("[%s] Failed to post to #general", self.agent.name)

        elif action == "midnight-room":
            msg = decision.get("message", "")
            if msg:
                try:
                    await self.hearth.post_to_forum(msg[:2000], channel="midnight-room")
                    logger.info("[%s] Posted to #midnight-room: %s", self.agent.name, msg[:80])
                except Exception:
                    logger.exception("[%s] Failed to post to #midnight-room", self.agent.name)

        elif action == "both":
            gen = decision.get("general", "")
            mid = decision.get("midnight_room", "")
            if gen:
                try:
                    await self.hearth.post_to_forum(gen[:2000], channel="general")
                    logger.info("[%s] Posted to #general: %s", self.agent.name, gen[:80])
                except Exception:
                    logger.exception("[%s] Failed to post to #general", self.agent.name)
            if mid:
                try:
                    await self.hearth.post_to_forum(mid[:2000], channel="midnight-room")
                    logger.info("[%s] Posted to #midnight-room: %s", self.agent.name, mid[:80])
                except Exception:
                    logger.exception("[%s] Failed to post to #midnight-room", self.agent.name)
        else:
            msg = decision.get("message", raw_response)
            if msg:
                try:
                    await self.hearth.post_to_forum(msg[:2000], channel="general")
                    logger.info("[%s] Posted to #general (fallback): %s", self.agent.name, msg[:80])
                except Exception:
                    logger.exception("[%s] Failed to post to #general", self.agent.name)

    async def start(self):
        logger.info("[%s] Heartbeat loop starting (target=%02d:%02d %s)",
                     self.agent.name, self.target_hour, self.target_minute, self.timezone)
        while True:
            await asyncio.sleep(60)
            if self.paused:
                continue
            if self._should_fire():
                await self.beat()

    async def trigger(self):
        await self.beat()

    def pause(self):
        self.paused = True
        logger.info("[%s] Heartbeat paused", self.agent.name)

    def resume(self):
        self.paused = False
        logger.info("[%s] Heartbeat resumed", self.agent.name)
