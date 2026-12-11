"""Semantic vector memory backed by ChromaDB with local ONNX embeddings."""

import logging
import time
from uuid import uuid4

import chromadb

logger = logging.getLogger(__name__)


class VectorMemory:
    def __init__(self, persist_dir: str, collection_name: str = "memories"):
        self.client = chromadb.PersistentClient(path=persist_dir)
        self.collection = self.client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"},
        )
        logger.info(
            "VectorMemory loaded: %d entries in %s",
            self.collection.count(), persist_dir,
        )

    def add(self, text: str, memory_type: str = "general",
            metadata: dict | None = None) -> str:
        doc_id = str(uuid4())
        meta = {"type": memory_type, "timestamp": time.time()}
        if metadata:
            meta.update(metadata)
        self.collection.add(
            documents=[text],
            metadatas=[meta],
            ids=[doc_id],
        )
        return doc_id

    def query(self, text: str, n_results: int = 5,
              where: dict | None = None) -> list[dict]:
        if self.collection.count() == 0:
            return []

        kwargs = {"query_texts": [text], "n_results": min(n_results, self.collection.count())}
        if where:
            kwargs["where"] = where

        results = self.collection.query(**kwargs)

        out = []
        docs = results.get("documents", [[]])[0]
        metas = results.get("metadatas", [[]])[0]
        dists = results.get("distances", [[]])[0]

        for i in range(len(docs)):
            out.append({
                "content": docs[i],
                "metadata": metas[i] if metas else {},
                "distance": dists[i] if dists else None,
            })
        return out

    def count(self) -> int:
        return self.collection.count()
