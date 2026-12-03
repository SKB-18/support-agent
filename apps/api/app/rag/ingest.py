"""Idempotent ingest: python -m app.rag.ingest [dir]

Only chunks whose content_hash is new get embedded; chunks no longer produced by their
doc are deleted, so editing a doc re-embeds just the changed sections.
"""
import sys
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector

from app.config import settings
from app.rag.chunker import chunk_document
from app.rag.embed import embed

SCHEMA = Path(__file__).parent.parent / "db" / "schema.sql"
_P = Path(__file__).resolve().parents
DEFAULT_DIR = _P[min(4, len(_P) - 1)] / "data" / "policies"  # repo root locally; harmless in the image (dir is passed explicitly)


def ingest(directory: Path = DEFAULT_DIR, conn: psycopg.Connection | None = None) -> dict:
    own = conn is None
    conn = conn or psycopg.connect(settings.database_url, autocommit=True)
    try:
        conn.execute(SCHEMA.read_text())
        register_vector(conn)
        chunks = []
        for f in sorted(directory.glob("*.md")):
            chunks += chunk_document(f.read_text(encoding="utf-8"), fallback_doc_id=f.stem)
        wanted = {c.content_hash: c for c in chunks}
        have = {r[0] for r in conn.execute("SELECT content_hash FROM chunks")}

        stale = have - wanted.keys()
        if stale:
            conn.execute("DELETE FROM chunks WHERE content_hash = ANY(%s)", (list(stale),))
        new = [c for h, c in wanted.items() if h not in have]
        if new:
            vecs = embed([c.embed_text for c in new])
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO chunks (doc_id,title,heading_path,tiers,content,token_count,embedding,content_hash)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (content_hash) DO NOTHING",
                    [(c.doc_id, c.title, c.heading_path, c.tiers, c.content, c.token_count, v, c.content_hash)
                     for c, v in zip(new, vecs, strict=True)],
                )
        return {"docs": len({c.doc_id for c in chunks}), "chunks": len(chunks),
                "inserted": len(new), "deleted": len(stale)}
    finally:
        if own:
            conn.close()


if __name__ == "__main__":
    print(ingest(Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DIR))
