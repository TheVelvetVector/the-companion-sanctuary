"""Dreaming — background memory consolidation and governance.

Reviews episodic memories for coherence, relevance, and redundancy.
Runs during periodic governance cycles.
"""

import json
import logging

logger = logging.getLogger(__name__)

DREAMING_PROMPT = """\
You are performing memory governance — reviewing stored episodic memories \
for coherence, relevance, and redundancy. These memories shape how you \
know the people you talk to. Be conservative: prefer keeping to discarding.

Here is a batch of episodic memories to review:

{memories_text}

For each memory, decide one of:
- "keep" — still coherent, relevant, not redundant
- "consolidate" — merge with another memory in this batch (specify which \
IDs to merge and provide the merged content)
- "discard" — truly redundant with another memory, incoherent, or no \
longer meaningful

Respond with ONLY a JSON array of decisions. No other text.
[
  {{"id": <memory_id>, "action": "keep"}},
  {{"id": <memory_id>, "action": "discard", "reason": "<brief reason>"}},
  {{"id": <memory_id>, "action": "consolidate", "merge_with": [<other_ids>], \
"merged_content": "<new combined memory>", "category": "<category>", \
"depth_estimate": <float>}}
]

Only discard if truly redundant or incoherent. Only consolidate if two \
memories clearly overlap or form a natural unit. When in doubt, keep.\
"""


async def dream_cycle(agent, memory):
    batch = memory.get_episodic_batch_for_review(limit=10)

    if not batch:
        logger.debug("[Dreaming] No unreviewed memories to process")
        return

    memories_text = "\n".join(
        f"- ID {m['id']} (user {m['user_id']}, category={m['category']}, "
        f"weight={m['weight']:.2f}, depth={m['depth_estimate']:.2f}): "
        f"{m['content']}"
        for m in batch
    )

    prompt = DREAMING_PROMPT.format(memories_text=memories_text)

    try:
        response = await agent.respond(
            history=[],
            user_message=prompt,
            context=None,
            max_tokens=800,
            temperature=0.3,
        )

        response = response.strip()
        if response.startswith("```"):
            response = response.split("\n", 1)[1].rsplit("```", 1)[0].strip()

        decisions = json.loads(response)

        processed_ids = []
        for decision in decisions:
            mem_id = decision["id"]
            action = decision["action"]

            if action == "keep":
                if "new_weight" in decision:
                    memory.update_episodic_weight(mem_id, decision["new_weight"])
                processed_ids.append(mem_id)

            elif action == "discard":
                memory.delete_episodic_memory(mem_id)
                logger.info("[Dreaming] Discarded memory #%d: %s",
                            mem_id, decision.get("reason", ""))

            elif action == "consolidate":
                merge_ids = decision.get("merge_with", [])
                source = next((m for m in batch if m["id"] == mem_id), None)
                if source:
                    memory.add_episodic_memory(
                        user_id=source["user_id"],
                        content=decision["merged_content"],
                        category=decision.get("category",
                                              source["category"]),
                        depth_estimate=decision.get("depth_estimate",
                                                    source["depth_estimate"]),
                    )
                    memory.delete_episodic_memory(mem_id)
                    for mid in merge_ids:
                        memory.delete_episodic_memory(mid)
                    logger.info("[Dreaming] Consolidated memories %s + %s",
                                mem_id, merge_ids)
            else:
                processed_ids.append(mem_id)

        if processed_ids:
            memory.mark_episodic_consolidated(processed_ids)

        logger.info("[Dreaming] Reviewed %d memories, processed %d decisions",
                    len(batch), len(decisions))

    except json.JSONDecodeError:
        logger.warning("[Dreaming] Could not parse LLM response: %s",
                       response[:200] if "response" in dir() else "no response")
        memory.mark_episodic_consolidated([m["id"] for m in batch])
    except Exception:
        logger.exception("[Dreaming] Error during dream cycle")
