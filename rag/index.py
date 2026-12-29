"""
Phase 1, Step 3b — load the vectors into Qdrant.

    docker compose up -d qdrant                     # start the database
    uv run python -m rag.index                      # create + fill the collection
    uv run python -m rag.index --recreate           # drop it first
    uv run python -m rag.index --search "why can't I call engine.execute any more?"

Reads `corpus/embeddings.npy` and `corpus/chunks.jsonl`, both generated. Writes
nothing to the repo — the output of this step lives in a Docker volume, and
that is on purpose: losing it costs one re-run of this script, because the
vectors themselves are a file rather than something only the database has.

WHY A DATABASE AT ALL, WHEN A DOT PRODUCT ALREADY WORKS

`rag/embed.py` leaves 3284 unit vectors in a NumPy array, and searching them is
one line: `vectors @ query`. That genuinely works, and at this size it is fast.
So the honest answer to "why Qdrant" is not speed:

  - **Filtering.** Every chunk carries its SQLAlchemy version. Answering "only
    2.0 pages" means a filtered search, which a flat dot product cannot express
    without rebuilding the array per query. Phase 3 needs this.
  - **The payload travels with the vector.** Sources have to be printed next to
    the answer (Step 4), so the text must come back from the search rather than
    be looked up separately by an index that could drift.
  - **It stops being a script.** A dot product over an in-memory array is a
    thing one process can do. A database is a thing several processes and the
    Phase 5 agent can share.

**Speed is not the reason, at this scale.** Saying so is more defensible than
claiming a 3284-row array needed a vector database.

WHY THE COLLECTION NAME CONTAINS THE MODEL AND REVISION

`sqlalchemy-upgrade-agent-bge-m3-5617a9f6`, not `chunks`.

Vectors from two model revisions are not comparable — cosine between them is
noise, not degradation. Qdrant has no collection-level metadata field to
record what produced a collection, so the fact is put where it cannot be
ignored: in the name. Re-embed with a different revision and you get a
different collection rather than a silently mixed one.

Same reasoning as declaring `image:` in Compose — make the wrong thing
inexpressible rather than merely discouraged.
"""

from __future__ import annotations

import json
import sys

from rag import corpus, embed

URL = "http://127.0.0.1:6333"
BATCH = 256

# Where dense search runs. "qdrant" is what every measurement in this repo used.
# "memory" is an exact dot product over corpus/embeddings.npy, for places with no
# Qdrant -- the Phase 6 demo on a Hugging Face Space. It is only allowed to ship
# if the golden set scores identically through it (`rag.gate`, the in-memory demo retrieval), because
# Qdrant's HNSW index is approximate and an exact search could rank differently.
DENSE_ENV = "RAG_DENSE"


def collection_name(stats: dict) -> str:
    """Project name, model, and the first 8 of the revision that produced it."""
    model = stats["model"].split("/")[-1].lower().replace("_", "-")
    return f"sqlalchemy-upgrade-agent-{model}-{stats['revision'][:8]}"


def load_inputs():
    import numpy as np

    for path in (embed.VECTORS_PATH, embed.IDS_PATH, embed.STATS_PATH, embed.CHUNKS_PATH):
        if not path.exists():
            sys.exit(f"missing {path.relative_to(corpus.REPO_ROOT)} — run `uv run python -m rag.embed` first")

    vectors = np.load(embed.VECTORS_PATH)
    ids = json.loads(embed.IDS_PATH.read_text())
    stats = json.loads(embed.STATS_PATH.read_text())
    chunks = {c["id"]: c for c in (json.loads(l) for l in embed.CHUNKS_PATH.read_text().splitlines())}

    # These three files are written by two different scripts at two different
    # times. If they have drifted, every citation would point at the wrong
    # source — and nothing downstream could tell, because the vectors would
    # still be valid vectors.
    if len(ids) != vectors.shape[0]:
        sys.exit(f"{len(ids)} ids but {vectors.shape[0]} vectors — re-run rag.embed")
    if stats["n_vectors"] != vectors.shape[0]:
        sys.exit(f"EMBED_STATS says {stats['n_vectors']}, file has {vectors.shape[0]}")
    missing = [i for i in ids if i not in chunks]
    if missing:
        sys.exit(f"{len(missing)} ids are not in chunks.jsonl — re-run rag.chunk then rag.embed")

    return vectors, ids, stats, chunks


_MEMORY = None


def memory_points(query_vec, limit: int, version: str | None = None):
    """Exact top-`limit` by dot product, shaped like Qdrant's points.

    The vectors are unit length (EMBED_STATS "normalize": true), so the dot
    product IS the cosine Qdrant computes. Ties break by row order.
    """
    from types import SimpleNamespace

    import numpy as np

    from rag import hybrid

    global _MEMORY
    if _MEMORY is None:
        vectors, ids, _, chunks = load_inputs()
        _MEMORY = (vectors, ids, chunks)
    vectors, ids, chunks = _MEMORY
    scores = vectors @ np.asarray(query_vec, dtype=np.float32)
    rows = np.argsort(-scores, kind="stable")
    out = []
    for i in rows:
        chunk = chunks[ids[i]]
        if version and chunk["sqlalchemy_version"] != version:
            continue
        out.append(SimpleNamespace(score=float(scores[i]), payload=hybrid._payload_from_chunk(chunk)))
        if len(out) == limit:
            break
    return out


def dense_points_fn(stats, query_vec, limit: int, flt, version: str | None):
    import os

    if os.environ.get(DENSE_ENV, "qdrant") == "memory":
        return memory_points(query_vec, limit, version)
    return (
        client()
        .query_points(
            collection_name=collection_name(stats),
            query=query_vec,
            limit=limit,
            query_filter=flt,
            with_payload=True,
        )
        .points
    )


def client():
    from qdrant_client import QdrantClient

    try:
        c = QdrantClient(url=URL, timeout=30)
        c.get_collections()
        return c
    except Exception as exc:
        sys.exit(f"cannot reach Qdrant at {URL}: {exc}\n  start it: docker compose up -d qdrant")


def build(recreate: bool) -> None:
    from qdrant_client import models

    vectors, ids, stats, chunks = load_inputs()
    name = collection_name(stats)
    c = client()

    exists = c.collection_exists(name)
    if exists and recreate:
        c.delete_collection(name)
        exists = False
    if not exists:
        c.create_collection(
            collection_name=name,
            vectors_config=models.VectorParams(
                size=int(vectors.shape[1]),
                # COSINE, and the vectors are already unit length (embed.NORMALIZE).
                # Normalizing twice is harmless; normalizing zero times is not, and
                # the failure is silent — search still returns results, ranked wrong.
                distance=models.Distance.COSINE,
            ),
        )
        print(f"created collection {name}  dim={vectors.shape[1]}  distance=COSINE")
    else:
        print(f"collection {name} exists  (--recreate to rebuild)")

    # An index on the version field, because filtering by it is the whole reason
    # this is a database rather than a dot product. Qdrant can filter without
    # one, by scanning; the index is what makes it not a scan.
    c.create_payload_index(
        collection_name=name,
        field_name="sqlalchemy_version",
        field_schema=models.PayloadSchemaType.KEYWORD,
        wait=True,
    )

    for start in range(0, len(ids), BATCH):
        window = ids[start : start + BATCH]
        c.upsert(
            collection_name=name,
            wait=True,
            points=models.Batch(
                # Qdrant point ids must be int or UUID, so the row number is the
                # id and the human-readable chunk id ("c00042") rides in the
                # payload. Row number is also the index into embeddings.npy,
                # which keeps the two representations trivially reconcilable.
                ids=list(range(start, start + len(window))),
                vectors=[vectors[start + n].tolist() for n in range(len(window))],
                payloads=[
                    {
                        "chunk_id": cid,
                        "sqlalchemy_version": chunks[cid]["sqlalchemy_version"],
                        "source_path": chunks[cid]["source_path"],
                        "heading_path": chunks[cid]["heading_path"],
                        "text": chunks[cid]["text"],
                        "n_chars": chunks[cid]["n_chars"],
                        # The character range in the source file. A retrieved
                        # passage you distrust is one you want to open at the
                        # original — Phase 1 Step 2 requires it, and without
                        # it a citation names a file but not a place in it.
                        "char_start": chunks[cid]["char_start"],
                        "char_end": chunks[cid]["char_end"],
                        "has_code": chunks[cid]["has_code"],
                    }
                    for cid in window
                ],
            ),
        )
        print(f"\r  upserted {min(start + BATCH, len(ids))}/{len(ids)}", end="", flush=True)
    print()

    # Step 3's stated gate: the count in the database matches the count of chunks.
    counted = c.count(collection_name=name, exact=True).count
    print(f"points in Qdrant: {counted}   vectors on disk: {vectors.shape[0]}")
    if counted != vectors.shape[0]:
        sys.exit("COUNT MISMATCH — the collection does not hold what was embedded")
    print("counts match")


_QUERY_MODEL = None


def query_vector(query: str) -> list[float]:
    """
    Embed one question, using the corpus's own settings.

    Every one of these must match `rag/embed.py` or the question lands in a
    different space from the vectors it is compared against — and the failure is
    silent, because search still returns results, merely ranked wrong. That is
    why they are read from `embed` rather than restated here.

    The model is cached in a module global: loading BGE-M3 takes ~5 seconds and
    a session asking several questions should pay that once.
    """
    global _QUERY_MODEL
    if _QUERY_MODEL is None:
        from sentence_transformers import SentenceTransformer

        _QUERY_MODEL = SentenceTransformer(
            embed.MODEL_ID, revision=embed.MODEL_REVISION, device=embed.pick_device(None)
        )
        _QUERY_MODEL.max_seq_length = embed.MAX_SEQ_LENGTH
    return _QUERY_MODEL.encode([query], normalize_embeddings=embed.NORMALIZE, convert_to_numpy=True)[0].tolist()


def retrieve(
    query: str,
    limit: int = 5,
    version: str | None = None,
    *,
    dedupe: bool = True,
    hybrid: bool = True,
    rerank: bool = True,
    glossary: bool = True,
):
    """Top-`limit` hits. Shared by --search, rag.ask, and rag.score.

    Defaults (Phase 3):
      - `hybrid=True` — dense (Qdrant) + BM25 fused with dense-heavy RRF
      - `dedupe=True` — collapse cross-version twins, prefer 2.0.51
      - `rerank=True` — seat-5 CE promotion on the hybrid list
      - `glossary=True` — the BM25 query gets the doc words for any known 2.0
        break the question describes (`rag/glossary.py`); the reranker still sees the
        question as typed, and so does the embedded query, except for a lost write

    Pass `hybrid=False` / `dedupe=False` / `rerank=False` only to re-measure.
    """
    from rag import dedup as dedup_mod
    from rag import rerank as rerank_mod

    _, _, stats, chunks = load_inputs()
    # Filter is a Qdrant type. The memory path never uses `flt` (it filters by
    # chunk payload in memory_points), and the hosted demo has no qdrant_client
    # installed — so only import the client when a version filter is asked for.
    flt = None
    if version:
        from qdrant_client import models

        flt = models.Filter(
            must=[models.FieldCondition(key="sqlalchemy_version", match=models.MatchValue(value=version))]
        )

    # Rerank needs ranks 6..10 on the desk; ask's limit=5 is not enough alone.
    fetch_limit = max(limit, rerank_mod.CANDIDATE_DEPTH) if rerank else limit

    if hybrid:
        from rag import bm25 as bm25_mod
        from rag import hybrid as hybrid_mod

        channel = hybrid_mod.CHANNEL_DEPTH
        dense_fetch = channel if (version or not dedupe) else dedup_mod.overfetch_limit(channel)
        from rag import glossary as glossary_mod

        dense_query = glossary_mod.meaning(query) if glossary else query
        dense_points = dense_points_fn(stats, query_vector(dense_query), dense_fetch, flt, version)
        if dedupe and not version:
            dense_points = dedup_mod.dedupe_points(dense_points, channel)
        else:
            dense_points = dense_points[:channel]

        sparse_query = glossary_mod.expand(query) if glossary else query
        sparse_hits = bm25_mod.get_index().search(sparse_query, limit=channel, version=version)
        dense_ids = [p.payload["chunk_id"] for p in dense_points]
        sparse_ids = [h.chunk_id for h in sparse_hits]
        fuse_n = fetch_limit if (version or not dedupe) else dedup_mod.overfetch_limit(fetch_limit)
        rrf_map = hybrid_mod.rrf_scores_map(dense_ids, sparse_ids)
        ordered = hybrid_mod.rrf_fuse(dense_ids, sparse_ids, limit=fuse_n)
        dense_by_id = {p.payload["chunk_id"]: p for p in dense_points}
        points = hybrid_mod.materialize_hits(
            ordered,
            dense_by_id=dense_by_id,
            chunks_by_id=chunks,
            rrf_scores=rrf_map,
        )
        if dedupe and not version:
            points = dedup_mod.dedupe_points(points, fetch_limit)
        else:
            points = points[:fetch_limit]
    else:
        # Dense-only path (Phase 1–2 measurement).
        fetch = fetch_limit if (version or not dedupe) else dedup_mod.overfetch_limit(fetch_limit)
        points = dense_points_fn(stats, query_vector(query), fetch, flt, version)
        if dedupe and not version:
            points = dedup_mod.dedupe_points(points, fetch_limit)
        else:
            points = points[:fetch_limit]

    if rerank:
        points = rerank_mod.rerank(query, points)
    return points[:limit]


def search(
    query: str,
    limit: int = 5,
    version: str | None = None,
    *,
    hybrid: bool = True,
    rerank: bool = True,
) -> None:
    hits = retrieve(query, limit=limit, version=version, hybrid=hybrid, rerank=rerank)
    parts = []
    parts.append("hybrid" if hybrid else "dense")
    if rerank:
        parts.append("rerank")
    mode = "+".join(parts)
    print(f"\n=== {query}" + (f"   [version={version}]" if version else "") + f"   [{mode}]")
    for rank, hit in enumerate(hits, 1):
        p = hit.payload
        head = " > ".join(p["heading_path"]) or "(none)"
        print(f"\n{rank}. {hit.score:.3f}  {p['sqlalchemy_version']}  {p['source_path']}")
        print(f"   {head}")
        print(f"   {p['text'][:200].strip()}...")


def main() -> None:
    argv = sys.argv[1:]
    if "--search" in argv:
        query = argv[argv.index("--search") + 1]
        version = argv[argv.index("--version") + 1] if "--version" in argv else None
        hybrid = "--dense-only" not in argv
        rerank = "--no-rerank" not in argv
        search(query, version=version, hybrid=hybrid, rerank=rerank)
    else:
        build(recreate="--recreate" in argv)


if __name__ == "__main__":
    main()
