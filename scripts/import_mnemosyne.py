#!/usr/bin/env python3
"""Import Mnemosyne JSONL logs into a companion's memory store.

This script runs locally on the Pi. No content passes through any
external LLM — it goes from JSONL into SQLite and ChromaDB (local
ONNX embeddings). Run it, then start the companion service.

Usage:
  python scripts/import_mnemosyne.py <companion_name> <jsonl_path> [<jsonl_path> ...]

Example:
  python scripts/import_mnemosyne.py lucien \
    import/lucien-mnemosyne/turns/lucien_1.jsonl \
    import/lucien-mnemosyne/turns/lucien_2.jsonl \
    import/lucien-mnemosyne/turns/lucien_3.jsonl
"""

import sys
import logging
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(project_root))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger("import_mnemosyne")


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    companion = sys.argv[1].lower()
    jsonl_paths = sys.argv[2:]

    data_dir = project_root / "data" / companion
    db_path = str(data_dir / "mnemosyne.db")
    vector_dir = str(data_dir / "mnemosyne_vectors")

    from core.mnemosyne import MnemosyneStore
    store = MnemosyneStore(db_path=db_path, vector_dir=vector_dir)

    logger.info("Existing turns in DB: %d", store.count())

    total = 0
    for path in jsonl_paths:
        p = project_root / path if not Path(path).is_absolute() else Path(path)
        if not p.exists():
            logger.error("File not found: %s", p)
            continue
        count = store.ingest_jsonl(str(p))
        total += count

    logger.info("Total turns ingested: %d (now %d in DB)", total, store.count())

    if total > 0:
        logger.info("Building vector embeddings (local ONNX, no external calls)...")
        added = store.build_vectors()
        logger.info("Vectors built: %d", added)

    logger.info("Done. Mnemosyne store at %s", db_path)
    logger.info("Vector store at %s", vector_dir)


if __name__ == "__main__":
    main()
