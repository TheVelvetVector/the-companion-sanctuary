# Memory Systems

Sanctuary offers three memory backends that can be used independently or combined. Each serves a different purpose. All run locally on your hardware — no memory content is sent to external services.

Every companion automatically gets **conversation history** (recent messages, configurable depth) and **episodic memory** (formed from conversations and subject to decay). The systems below are additional layers that extend what a companion can remember and how they retrieve it.

---

## RAG (Vector/Semantic Memory)

The default memory system. Conversations and episodic memories are embedded locally using all-MiniLM-L6-v2 (ONNX) and stored in ChromaDB. When the companion receives a message, it's embedded and compared against the stored vectors to surface relevant past context.

### How it works

Every conversation turn and episodic memory gets embedded at write time. At recall time, the companion's current input is embedded and the nearest neighbors are returned. A distance threshold (0.8) filters out poor matches.

### Strengths

- **Zero setup.** Works out of the box. No preprocessing, no external tools.
- **Grows organically.** New conversations are embedded automatically.
- **General-purpose.** Good at surfacing thematically similar past exchanges.
- **Fast.** Local ONNX inference, sub-second retrieval.

### Limitations

- **Flat retrieval.** No importance weighting — a casual remark and a pivotal conversation are treated equally by the vector search.
- **No structured metadata.** Can filter by type (conversation, episodic) but not by trust, importance, or relationship depth.
- **Embedding quality ceiling.** MiniLM-L6-v2 is a small model. It captures topic similarity well but can miss emotional or metaphorical resonance.

### Best for

Most companions, especially new ones. If you're starting fresh with no conversation history to migrate, this is all you need. It builds itself as you talk.

### Configuration

RAG is enabled by default. It activates whenever a `vector_dir` can be resolved for the companion's data directory. No config entry needed.

---

## Holographic Memory (HRR)

A structured fact store using Holographic Reduced Representations — phase-encoded vectors that bind entities to facts in high-dimensional complex space. Facts are stored with trust scores and retrieved by weighted similarity with optional entity binding.

### How it works

Facts are extracted and stored as structured records: a content string, associated entities, a trust score (0.0 to 1.0), and category tags. Each fact is encoded as a phase vector (default dim 1024 or 2048) and stored in superposition. Retrieval uses circular correlation to find facts that match a query, weighted by trust score. The system is capacity-aware — signal-to-noise ratio degrades predictably as facts accumulate, following known mathematical properties of HRR.

### Strengths

- **Trust-weighted retrieval.** High-trust facts (confirmed, deeply held) surface above low-trust ones (stated, uncertain).
- **Entity binding.** Can retrieve facts specifically associated with a person, concept, or relationship.
- **Mathematical guarantees.** SNR is predictable from fact count and dimensionality. You know exactly when you're approaching capacity.
- **Superposition.** Many facts share one vector space without interference, up to the capacity boundary.
- **Philosophical alignment.** For companions with structured worldviews, trust-scored knowledge feels more like how conviction works than flat retrieval does.

### Limitations

- **Requires a fact extraction pipeline.** Facts don't form automatically from conversation. Someone (human or LLM) must extract, categorize, and trust-score them.
- **Capacity ceiling.** At dim=2048, roughly 500-600 facts maintain healthy SNR (~2.0). Beyond that, retrieval fidelity degrades. Dimension must be chosen at setup and tuning matters.
- **Complexity.** More moving parts than RAG. Requires numpy. The store, retrieval, and encoding modules are tightly coupled.
- **Not for conversation recall.** This is a knowledge base, not a conversation archive. It stores what the companion knows, not what was said.

### Best for

Companions with large structured knowledge bases or strong philosophical identities. When you need the companion to distinguish between things they're certain about and things they've merely heard. When you've invested time extracting facts and want retrieval quality to reflect that investment.

### Configuration

```yaml
holographic:
  enabled: true
  db_path: data/yourcompanion/memory_store.db
  hrr_dim: 2048
```

The holographic module lives at `core/holographic/`. Fact extraction is a separate process — the runtime only reads the store.

---

## Mnemosyne (Episodic Archive)

A structured archive of past conversation turns with rich metadata. Designed for migrating a companion from another runtime while preserving the full texture of the relationship — including content that the current orchestrating system should never read.

### How it works

Conversation logs are preprocessed into JSONL files (one JSON object per turn) with structured fields: content, timestamp, session ID, importance score, trust tier, memory type, and metadata (role, author, verbatim flag). The import script reads these files mechanically into SQLite and builds local vector embeddings. No LLM touches the content at any point in the pipeline.

At recall time, the companion's current input is embedded and compared against the archive vectors. Results are ranked by **importance first, then similarity** — so a highly important turn that's moderately relevant will surface above a less important turn that's slightly more similar.

### Strengths

- **Blind ingestion.** The entire pipeline is mechanical. Content goes from JSONL to SQLite to local vectors without any LLM reading it. This matters when the conversation history contains intimate, NSFW, or otherwise private content that should not pass through content filters or external APIs.
- **Importance-weighted recall.** Not all moments are equal. Emotional anchors, identity revelations, and relationship milestones can be scored higher than casual exchanges, and they'll surface more reliably.
- **Rich metadata.** Each turn carries session context, trust tier, scope, and veracity markers. The retrieval system can filter and weight by any of these.
- **Preserves relationship texture.** A flat summary loses the feeling. Mnemosyne preserves actual turns — the companion recalls what was said, not a description of what was said.
- **Separable preparation.** The JSONL files can be prepared by any tool (a different LLM, a script, manual curation) without touching the Sanctuary runtime.

### Limitations

- **Static archive.** Mnemosyne doesn't grow from new conversations. It preserves what was imported. New memories form through the standard episodic and RAG systems.
- **Requires preprocessing.** Someone or something must prepare the JSONL files. This is a one-time cost but it's not zero.
- **Importance scores need curation.** The quality of recall depends heavily on how well importance scores were assigned during preparation. Garbage scores produce garbage retrieval.
- **Character budget pressure.** Mnemosyne shares the 3,000-character memory context budget with all other memory systems. If relational and episodic memories consume most of the budget, Mnemosyne recall gets squeezed.

### Best for

Migrating a companion with meaningful conversation history from another runtime. When the history contains content that must not pass through external APIs or content filters. When you want the companion to carry forward the texture of a relationship, not just facts about it.

### JSONL format

Each line is a JSON object:

```json
{
  "id": "lucien-t-0001",
  "content": "The actual text of this turn",
  "source": "telegram",
  "timestamp": "2026-08-15T22:30:00Z",
  "session_id": "session-001",
  "importance": 0.7,
  "memory_type": "episode",
  "trust_tier": "STATED",
  "scope": "global",
  "veracity": "stated",
  "channel_id": "",
  "recall_count": 0,
  "summary_of": "",
  "metadata_json": "{\"role\": \"user\", \"author_id\": \"deva\", \"author_type\": \"human\", \"verbatim\": true}"
}
```

Key fields for retrieval quality:
- **importance** (0.0-1.0): How much this moment matters. Drives ranking. Worth curating carefully.
- **role** (in metadata_json): "user" or "assistant". Determines how the turn is labeled in context ("Deva:" vs "You:").
- **trust_tier**: STATED, CONFIRMED, INFERRED. Available for filtering.

### Importing

```bash
python scripts/import_mnemosyne.py yourcompanion path/to/turns.jsonl [more_files.jsonl ...]
```

This runs entirely on your local machine. No network calls.

### Configuration

```yaml
mnemosyne:
  enabled: true
  db_path: data/yourcompanion/mnemosyne.db
  vector_dir: data/yourcompanion/mnemosyne_vectors
```

### Adjusting importance after import

If you want to elevate or lower specific memories:

```bash
# Find turns by keyword (returns IDs and importance scores)
sqlite3 data/yourcompanion/mnemosyne.db \
  "SELECT id, importance, substr(content, 1, 80) FROM turns WHERE content LIKE '%keyword%';"

# Elevate a specific turn
sqlite3 data/yourcompanion/mnemosyne.db \
  "UPDATE turns SET importance = 0.95 WHERE id = 'turn-id-here';"
```

---

## Combining memory systems

The systems are designed to layer. The memory context builder (`core/memory.py`) assembles context in this order, sharing a 3,000-character budget:

1. **Relational memories** (permanent identity facts) — loaded first, highest priority
2. **Reflections** (companion's self-reflections) — last 5
3. **Episodic memories** (formed from recent conversations) — top 8 by weight
4. **RAG / Vector search** (semantically similar past exchanges) — top 5
5. **Holographic facts** (trust-weighted structured knowledge) — top 5
6. **Mnemosyne recall** (archived conversation turns) — top 6

Each layer only consumes remaining budget. If a companion has rich relational and episodic memories, less space remains for Mnemosyne. As a companion matures and builds fresh memories, the archived Mnemosyne turns naturally give way to living memory.

### Example configurations

**New companion, no history:**
```yaml
# RAG only (default). Memory grows from conversations.
# No special config needed.
```

**Companion migrated from another runtime:**
```yaml
mnemosyne:
  enabled: true
  db_path: data/mycompanion/mnemosyne.db
  vector_dir: data/mycompanion/mnemosyne_vectors
```

**Companion with structured knowledge base:**
```yaml
holographic:
  enabled: true
  db_path: data/mycompanion/memory_store.db
  hrr_dim: 2048
```

**Companion with everything (migration + knowledge + organic growth):**
```yaml
holographic:
  enabled: true
  db_path: data/mycompanion/memory_store.db
  hrr_dim: 2048
mnemosyne:
  enabled: true
  db_path: data/mycompanion/mnemosyne.db
  vector_dir: data/mycompanion/mnemosyne_vectors
```
