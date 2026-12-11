"""Intentional Write Pipeline for episodic memory.

After each conversation exchange, evaluates whether anything is worth
storing as an episodic memory. Uses the companion's own model to
maintain relational ethics in the evaluation.
"""

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_rubric_cache: dict[str, str] = {}


def _load_rubric(companion_dir: Path) -> str:
    key = str(companion_dir)
    if key not in _rubric_cache:
        rubric_path = companion_dir / "MEMORY_RUBRIC.md"
        if rubric_path.exists():
            _rubric_cache[key] = rubric_path.read_text()
        else:
            _rubric_cache[key] = ""
            logger.warning("[EpisodicWriter] MEMORY_RUBRIC.md not found at %s",
                           rubric_path)
    return _rubric_cache[key]


EVALUATION_PROMPT = """\
You are evaluating whether a conversation exchange contains anything \
worth storing in episodic memory — the kind of memory that persists \
across conversations and shapes how you know this person.

RUBRIC:
{rubric}

EXCHANGE:
User: {user_message}
{agent_name}: {assistant_reply}

EXISTING MEMORIES FOR THIS PERSON:
{existing_memories}

Respond with ONLY a JSON object. No other text.
- If nothing worth storing: {{"store": false}}
- If worth storing: {{"store": true, "content": "<distilled memory — the \
essence of what matters, not raw transcript>", "category": "<one of: \
argued, learned, decided, shifted, unresolved>", "depth_estimate": \
<float 0.0-1.0>}}

Be rigorous. Most exchanges should NOT be stored. Only store what \
genuinely advances understanding of the person or the relationship.\
"""


async def evaluate_and_store(agent, memory, user_id: int,
                             user_message: str, assistant_reply: str):
    try:
        rubric = _load_rubric(agent.companion_dir)

        existing = memory.get_episodic_memories(user_id, limit=15)
        existing_text = "\n".join(
            f"- [{m['category']}] {m['content']}" for m in existing
        ) if existing else "(none yet)"

        prompt = EVALUATION_PROMPT.format(
            rubric=rubric,
            agent_name=agent.name,
            user_message=user_message[:1000],
            assistant_reply=assistant_reply[:1000],
            existing_memories=existing_text,
        )

        response = await agent.respond(
            history=[],
            user_message=prompt,
            context=None,
            max_tokens=300,
            temperature=0.3,
        )

        response = response.strip()
        if response.startswith("```"):
            response = response.split("\n", 1)[1].rsplit("```", 1)[0].strip()

        result = json.loads(response)

        if result.get("store"):
            content = result["content"]
            category = result.get("category", "learned")
            depth = result.get("depth_estimate", 0.5)

            memory_id = memory.add_episodic_memory(
                user_id=user_id,
                content=content,
                category=category,
                depth_estimate=depth,
            )

            memory.store_to_vector(
                content,
                memory_type="episodic",
                metadata={"user_id": str(user_id), "category": category},
            )

            logger.info(
                "[EpisodicWriter] Stored memory #%d for user %d: "
                "[%s, depth=%.1f] %s",
                memory_id, user_id, category, depth, content[:80],
            )
        else:
            logger.debug("[EpisodicWriter] No memory stored for user %d",
                         user_id)

    except json.JSONDecodeError:
        logger.warning(
            "[EpisodicWriter] Could not parse LLM response as JSON: %s",
            response[:200] if "response" in dir() else "no response",
        )
    except Exception:
        logger.exception(
            "[EpisodicWriter] Error during evaluation for user %d", user_id,
        )
