"""Policy search: vector similarity, optionally fused with keyword search."""

from functools import lru_cache

from sqlalchemy import Text, cast, func, select
from sqlalchemy.orm import Session

from app.models import PolicyChunk

EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
RRF_K = 60


@lru_cache
def _model():
    from fastembed import TextEmbedding

    return TextEmbedding(EMBEDDING_MODEL)


def embed_documents(texts: list[str]) -> list[list[float]]:
    return [v.tolist() for v in _model().embed(texts)]


def embed_query(query: str) -> list[float]:
    return next(iter(_model().query_embed(query))).tolist()


def search_chunks(session: Session, query: str, mode: str, top_k: int) -> list[PolicyChunk]:
    current = PolicyChunk.status == "current"  # archived policies must never reach the agent
    pool = max(top_k * 3, 10)
    by_vector = session.scalars(
        select(PolicyChunk)
        .where(current)
        .order_by(PolicyChunk.embedding.cosine_distance(embed_query(query)))
        .limit(pool)
    ).all()
    if mode == "vector":
        return list(by_vector[:top_k])

    document = func.to_tsvector(
        "english", PolicyChunk.title + " " + PolicyChunk.section + " " + PolicyChunk.content
    )
    # OR the words together: a question rarely contains only words from the policy.
    words = func.replace(cast(func.plainto_tsquery("english", query), Text), "&", "|")
    ts_query = func.to_tsquery("english", words)
    by_keyword = session.scalars(
        select(PolicyChunk)
        .where(current, document.op("@@")(ts_query))
        .order_by(func.ts_rank_cd(document, ts_query).desc(), PolicyChunk.chunk_id)
        .limit(pool)
    ).all()

    scores: dict[str, float] = {}
    chunks: dict[str, PolicyChunk] = {}
    for ranking in (by_vector, by_keyword):
        for rank, chunk in enumerate(ranking, 1):
            chunks[chunk.chunk_id] = chunk
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0) + 1 / (RRF_K + rank)
    best = sorted(scores, key=lambda cid: (-scores[cid], cid))[:top_k]
    return [chunks[cid] for cid in best]
