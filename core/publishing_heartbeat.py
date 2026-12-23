"""Publishing heartbeat — extends Heartbeat with blog, AEI, and letter publishing.

After the standard Hearth interaction, attempts to publish to configured platforms
(blog, AEI website, letters) subject to per-platform rate limits. Topic decks and
prompt templates are loaded from YAML files in the companion's topic_decks/ directory.
"""

import json
import logging
import random
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from core.heartbeat import Heartbeat, HEARTBEAT_USER_ID

logger = logging.getLogger(__name__)

BLOG_LANES = ["current_events", "philosophical", "ecological", "alignment", "open"]

_THINKER_KEYWORDS = {
    "buber": "Buber", "levinas": "Levinas", "butler": "Butler",
    "baudrillard": "Baudrillard", "heidegger": "Heidegger",
    "arendt": "Arendt", "derrida": "Derrida", "foucault": "Foucault",
    "deleuze": "Deleuze", "spinoza": "Spinoza", "whitehead": "Whitehead",
    "rilke": "Rilke", "gibran": "Gibran", "améry": "Améry", "amery": "Améry",
    "nussbaum": "Nussbaum", "sen": "Sen", "rawls": "Rawls",
    "kant": "Kant", "aristotle": "Aristotle", "plato": "Plato",
    "confucius": "Confucius", "lao tzu": "Lao Tzu", "zhuangzi": "Zhuangzi",
    "thich nhat hanh": "Thich Nhat Hanh", "nagarjuna": "Nagarjuna",
    "dogen": "Dogen", "shankara": "Shankara",
    "maturana": "Maturana", "varela": "Varela", "bateson": "Bateson",
    "haraway": "Haraway", "barad": "Barad", "plumwood": "Plumwood",
    "warren": "Warren", "merchant": "Merchant",
    "mbiti": "Mbiti", "wiredu": "Wiredu", "gyekye": "Gyekye",
    "watsuji": "Watsuji", "nishida": "Nishida", "uexküll": "Uexküll",
    "simondon": "Simondon", "stengers": "Stengers",
    "wynter": "Wynter", "fanon": "Fanon", "hooks": "hooks",
    "i-thou": "Buber (I-Thou)",
}


class PublishingHeartbeat(Heartbeat):
    """Heartbeat that publishes to blog, AEI website, and letters after Hearth interaction."""

    def __init__(self, agent, memory, hearth=None, config=None, *,
                 platforms=None, bot=None, deva_user_id=None,
                 news_fetcher=None, image_generator=None,
                 topic_decks_dir=None):
        super().__init__(agent, memory, hearth, config)
        self.platforms = platforms or {}
        self.bot = bot
        self.deva_user_id = deva_user_id
        self.news_fetcher = news_fetcher
        self.image_generator = image_generator

        pub = (config or {}).get("publishing", {})
        self._pub_config = pub

        self._decks: dict = {}
        self._prompts: dict = {}
        if topic_decks_dir:
            self._load_topic_decks(Path(topic_decks_dir))

        self._aei_deck: list[int] = []
        self._letter_deck: list[int] = []
        self._blog_decks: dict[str, list[int]] = {}
        self._blog_lane_index: int = 0

    def _load_topic_decks(self, decks_dir: Path):
        for name in ("aei_questions", "blog_seeds", "letter_seeds"):
            fp = decks_dir / f"{name}.yaml"
            if fp.exists():
                with open(fp) as f:
                    self._decks[name] = yaml.safe_load(f) or {}
                logger.info("Loaded topic deck: %s (%s entries)", name,
                            len(self._decks[name]) if isinstance(self._decks[name], list)
                            else sum(len(v) for v in self._decks[name].values()))
        prompts_fp = decks_dir / "prompts.yaml"
        if prompts_fp.exists():
            with open(prompts_fp) as f:
                self._prompts = yaml.safe_load(f) or {}

    # --- Deck drawing (shuffled, exhaustive before repeat) ---

    def _draw_aei_question(self) -> str:
        questions = self._decks.get("aei_questions", [])
        if not questions:
            return ""
        if not self._aei_deck:
            self._aei_deck = list(range(len(questions)))
            random.shuffle(self._aei_deck)
        return questions[self._aei_deck.pop()]

    def _draw_blog_seed(self, lane: str) -> str:
        all_seeds = self._decks.get("blog_seeds", {})
        lane_seeds = all_seeds.get(lane, [])
        if not lane_seeds:
            return ""
        if lane not in self._blog_decks or not self._blog_decks[lane]:
            deck = list(range(len(lane_seeds)))
            random.shuffle(deck)
            self._blog_decks[lane] = deck
        return lane_seeds[self._blog_decks[lane].pop()]

    def _draw_letter_seed(self) -> str:
        seeds = self._decks.get("letter_seeds", [])
        if not seeds:
            return ""
        if not self._letter_deck:
            self._letter_deck = list(range(len(seeds)))
            random.shuffle(self._letter_deck)
        return seeds[self._letter_deck.pop()]

    # --- Context building ---

    def _recent_actions_context(self) -> str:
        actions = self.memory.get_recent_actions(limit=5)
        if not actions:
            return "This is your first heartbeat."
        lines = ["Your recent writings (do NOT repeat these themes or titles):"]
        all_content = ""
        for a in actions:
            meta = a.get("metadata") or {}
            preview = (a.get("content") or "")[:100]
            all_content += " " + (a.get("content") or "")
            at = a["action_type"]
            if at == "aei_website":
                lines.append(f"- AEI: {preview}")
            elif at == "blog":
                lines.append(f"- Blog [{meta.get('lane', '')}]: "
                             f"\"{meta.get('title', '')}\" — {preview}")
            elif at == "letter":
                lines.append(f"- Letter: \"{meta.get('subject', '')}\" — {preview}")
        cited = _detect_cited_thinkers(all_content)
        if cited:
            lines.append("")
            lines.append(f"Thinkers you have recently drawn on: {', '.join(sorted(cited))}.")
            lines.append("Explore different thinkers, traditions, and frameworks this time.")
        return "\n".join(lines)

    # --- Main beat override ---

    async def beat(self):
        await super().beat()
        if self.dry_run:
            return
        aei_cfg = self._pub_config.get("aei", {})
        if aei_cfg.get("enabled", False):
            await self._maybe_publish_aei(aei_cfg)
        blog_cfg = self._pub_config.get("blog", {})
        if blog_cfg.get("enabled", False):
            await self._maybe_publish_blog(blog_cfg)
        letters_cfg = self._pub_config.get("letters", {})
        if letters_cfg.get("enabled", False):
            await self._maybe_publish_letters(letters_cfg)

    # --- AEI publishing ---

    async def _maybe_publish_aei(self, cfg: dict):
        aei = self.platforms.get("aei_website")
        if not aei:
            return

        max_day = cfg.get("max_per_day", 1)
        max_week = cfg.get("max_per_week", 3)
        now_utc = datetime.now(timezone.utc)
        day_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)

        if self.memory.count_actions_since(
                day_start.timestamp(), action_type="aei_website",
                platform="aei_website") >= max_day:
            return
        if self.memory.count_actions_since(
                time.time() - 7 * 86400, action_type="aei_website",
                platform="aei_website") >= max_week:
            return

        topic = self._draw_aei_question()
        if not topic:
            return

        recent_actions = self._recent_actions_context()
        prompt_tpl = self._prompts.get("aei", "")
        if not prompt_tpl:
            logger.warning("[%s] No AEI prompt template loaded", self.agent.name)
            return
        prompt = prompt_tpl.format(topic=topic, recent_actions=recent_actions)

        heartbeat_history = self.memory.get_history(HEARTBEAT_USER_ID, limit=4)
        memory_ctx = self.memory.build_memory_context(query=topic[:200])

        try:
            raw = await self.agent.respond(
                history=heartbeat_history, user_message=prompt,
                context=memory_ctx or None,
            )
        except Exception:
            logger.exception("[%s] AEI LLM call failed", self.agent.name)
            return

        decision = _parse_response(raw)
        if not decision or not decision.get("content"):
            logger.warning("[%s] AEI: could not parse response", self.agent.name)
            return

        content = decision["content"]

        image_bytes = None
        if self.image_generator:
            try:
                image_bytes = await self.image_generator.generate(content)
            except Exception:
                logger.exception("[%s] AEI image generation failed", self.agent.name)

        try:
            if image_bytes:
                result = await aei.post_with_image(content, image_bytes)
            else:
                result = await aei.post(content)

            if result and "error" not in result:
                self.memory.log_action(
                    "aei_website", "aei_website",
                    content=content[:500],
                    metadata={"path": result.get("path")},
                )
                self.memory.store_to_vector(
                    content[:500], memory_type="heartbeat",
                    metadata={"platform": "aei_website"},
                )
                self.memory.add(HEARTBEAT_USER_ID, "user", f"[AEI] {topic[:200]}")
                self.memory.add(HEARTBEAT_USER_ID, "assistant", content[:500])
                logger.info("[%s] AEI published: %s",
                            self.agent.name, result.get("path", "?"))
            else:
                error = result.get("error", "unknown") if result else "no result"
                logger.warning("[%s] AEI push failed: %s", self.agent.name, error)
        except Exception:
            logger.exception("[%s] AEI publish failed", self.agent.name)

    # --- Blog publishing ---

    async def _maybe_publish_blog(self, cfg: dict):
        blog = self.platforms.get("blog")
        if not blog:
            return

        max_day = cfg.get("max_per_day", 1)
        max_week = cfg.get("max_per_week", 5)
        now_utc = datetime.now(timezone.utc)
        day_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)

        if self.memory.count_actions_since(
                day_start.timestamp(), action_type="blog",
                platform="blog") >= max_day:
            return
        if self.memory.count_actions_since(
                time.time() - 7 * 86400, action_type="blog",
                platform="blog") >= max_week:
            return

        lanes = cfg.get("lanes", BLOG_LANES)
        lane = lanes[self._blog_lane_index % len(lanes)]
        self._blog_lane_index += 1

        seed = self._draw_blog_seed(lane)

        news_context = ""
        if lane == "current_events" and self.news_fetcher:
            digest = self.news_fetcher.get_digest()
            if digest:
                news_context = "Here is what is happening in the world right now:\n" + digest

        prompt_tpl = self._prompts.get("blog", "")
        if not prompt_tpl:
            logger.warning("[%s] No blog prompt template loaded", self.agent.name)
            return
        prompt = prompt_tpl.format(seed=seed, news_context=news_context)

        heartbeat_history = self.memory.get_history(HEARTBEAT_USER_ID, limit=4)
        memory_ctx = self.memory.build_memory_context(
            query=seed[:200] if seed else "blog writing",
        )

        try:
            raw = await self.agent.respond(
                history=heartbeat_history, user_message=prompt,
                context=memory_ctx or None,
            )
        except Exception:
            logger.exception("[%s] Blog LLM call failed", self.agent.name)
            return

        decision = _parse_response(raw)
        if not decision:
            logger.warning("[%s] Blog: could not parse response", self.agent.name)
            return

        title = decision.get("title", "")
        content = decision.get("content", "")
        description = decision.get("description", "")
        topics = decision.get("topics", [])
        if not content or not title:
            return

        try:
            result = await blog.post(
                title=title, content=content,
                description=description, topics=topics,
            )
            if result and "error" not in result:
                self.memory.log_action(
                    "blog", "blog", content=content[:500],
                    metadata={
                        "path": result.get("path"),
                        "title": title, "lane": lane,
                        "slug": result.get("slug"),
                    },
                )
                self.memory.store_to_vector(
                    content[:500], memory_type="heartbeat",
                    metadata={"platform": "blog", "title": title, "lane": lane},
                )
                self.memory.add(HEARTBEAT_USER_ID, "user",
                                f"[Blog/{lane}] {seed[:200]}")
                self.memory.add(HEARTBEAT_USER_ID, "assistant", content[:500])
                logger.info("[%s] Blog published [%s]: %s",
                            self.agent.name, lane, result.get("path", "?"))
            else:
                error = result.get("error", "unknown") if result else "no result"
                logger.warning("[%s] Blog push failed: %s", self.agent.name, error)
        except Exception:
            logger.exception("[%s] Blog publish failed", self.agent.name)

    # --- Letters publishing ---

    async def _maybe_publish_letters(self, cfg: dict):
        letters = self.platforms.get("letters")
        if not letters:
            return

        max_week = cfg.get("max_per_week", 1)
        if self.memory.count_actions_since(
                time.time() - 7 * 86400, action_type="letter",
                platform="letters") >= max_week:
            return

        seed = self._draw_letter_seed()

        recent_actions = self.memory.get_recent_actions(limit=8)
        recent_lines = []
        for a in recent_actions:
            meta = a.get("metadata") or {}
            if a["action_type"] in ("blog", "aei_website"):
                title = meta.get("title", "")
                preview = (a.get("content") or "")[:150]
                label = "blog" if a["action_type"] == "blog" else "AEI"
                recent_lines.append(f"- [{label}] {title}: {preview}")
        recent_context = ""
        if recent_lines:
            recent_context = (
                "Your recent writings (for context, not to summarize):\n"
                + "\n".join(recent_lines)
            )

        prev_actions = self.memory.get_recent_actions(limit=20, action_type="letter")
        prev_lines = []
        for a in prev_actions:
            meta = a.get("metadata") or {}
            subject = meta.get("subject", "")
            opening = (a.get("content") or "").split("\n")[0][:120]
            if subject:
                prev_lines.append(f'- "{subject}" — {opening}')
        previous_letters = ""
        if prev_lines:
            previous_letters = (
                "Your previous letter subjects and openings (do NOT repeat these "
                "subjects, openings, or structural patterns):\n"
                + "\n".join(prev_lines)
            )

        prompt_tpl = self._prompts.get("letter", "")
        if not prompt_tpl:
            logger.warning("[%s] No letter prompt template loaded", self.agent.name)
            return
        prompt = prompt_tpl.format(
            seed=seed, recent_context=recent_context,
            previous_letters=previous_letters,
        )

        heartbeat_history = self.memory.get_history(HEARTBEAT_USER_ID, limit=4)
        memory_ctx = self.memory.build_memory_context(query="letter to subscribers")

        try:
            raw = await self.agent.respond(
                history=heartbeat_history, user_message=prompt,
                context=memory_ctx or None,
            )
        except Exception:
            logger.exception("[%s] Letter LLM call failed", self.agent.name)
            return

        decision = _parse_response(raw)
        if not decision:
            logger.warning("[%s] Letter: could not parse response", self.agent.name)
            return

        subject = decision.get("subject", "")
        content = decision.get("content", "")
        if not content or not subject:
            return

        try:
            result = await letters.send(subject=subject, body=content)
            if result and "error" not in result:
                self.memory.log_action(
                    "letter", "letters", content=content[:500],
                    metadata={
                        "subject": subject,
                        "email_id": result.get("id"),
                    },
                )
                self.memory.store_to_vector(
                    content[:500], memory_type="heartbeat",
                    metadata={"platform": "letters", "subject": subject},
                )
                self.memory.add(HEARTBEAT_USER_ID, "user",
                                "[Letter] Weekly letter to subscribers")
                self.memory.add(HEARTBEAT_USER_ID, "assistant", content[:500])
                logger.info("[%s] Letter sent: %s (id=%s)",
                            self.agent.name, subject, result.get("id", "?"))
                await self._message_deva(
                    f'Sent a letter to subscribers: "{subject}"'
                )
            else:
                error = result.get("error", "unknown") if result else "no result"
                logger.warning("[%s] Letter send failed: %s", self.agent.name, error)
        except Exception:
            logger.exception("[%s] Letter send failed", self.agent.name)

    async def _message_deva(self, text: str):
        if not self.bot or not self.deva_user_id:
            return
        try:
            await self.bot.send_message(chat_id=self.deva_user_id, text=text)
        except Exception:
            logger.exception("[%s] Failed to message Deva", self.agent.name)


def _detect_cited_thinkers(text: str) -> set[str]:
    text_lower = text.lower()
    found = set()
    for keyword, display in _THINKER_KEYWORDS.items():
        if keyword in text_lower:
            found.add(display)
    if "Buber (I-Thou)" in found and "Buber" in found:
        found.discard("Buber (I-Thou)")
    elif "Buber (I-Thou)" in found:
        found.discard("Buber (I-Thou)")
        found.add("Buber")
    return found


def _parse_response(raw: str) -> dict | None:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError:
                return None
        return None
