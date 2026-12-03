"""Tier-filtered vector retrieval. Tier is a hard filter, never a ranking signal."""
import asyncio
import sys
from dataclasses import dataclass

import psycopg
from pgvector.psycopg import register_vector_async

import app.winloop  # noqa: F401
from app.config import settings
from app.rag.embed import embed_query


@dataclass
class Hit:
    id: int
    doc_id: str
    title: str
    heading_path: str
    tiers: list[str]
    content: str
    score: float  # cosine similarity


def allowed_tiers(user_tier: str | None) -> list[str]:
    """Unverified users only ever see 'all'; verified users add their own tier."""
    return ["all"] if not user_tier else sorted({"all", user_tier})


async def retrieve(conn: psycopg.AsyncConnection, query: str, tiers: list[str],
                   k: int | None = None) -> list[Hit]:
    if not query.strip():
        return []
    await register_vector_async(conn)
    qv = list(await asyncio.to_thread(embed_query, query))
    cur = await conn.execute(
        "SELECT id,doc_id,title,heading_path,tiers,content,1-(embedding <=> %s::vector) AS score"
        " FROM chunks WHERE tiers && %s::text[] ORDER BY embedding <=> %s::vector LIMIT %s",
        (qv, tiers, qv, k or settings.retrieve_k),
    )
    return [Hit(*r) for r in await cur.fetchall()]


async def _cli(query: str, tier: str | None):
    async with await psycopg.AsyncConnection.connect(settings.database_url) as conn:
        for h in await retrieve(conn, query, allowed_tiers(tier)):
            print(f"{h.score:.3f}  [{','.join(h.tiers)}] {h.title} > {h.heading_path}")


if __name__ == "__main__":  # python -m app.rag.retriever "how do refunds work" [pro]
    asyncio.run(_cli(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None))
