"""INT-RAG: needs `docker compose up -d db`. Uses an isolated schema-less DB copy via the real DB."""
from pathlib import Path

import psycopg
import pytest

from app.config import settings
from app.rag.ingest import DEFAULT_DIR, ingest
from app.rag.retriever import allowed_tiers, retrieve

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def conn():
    try:
        c = psycopg.connect(settings.database_url, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("Postgres not running")
    c.execute("DROP TABLE IF EXISTS chunks")  # clean slate; schema.sql recreates it
    ingest(DEFAULT_DIR, c)
    yield c
    c.close()


def test_01_ingest_idempotent(conn):
    r = ingest(DEFAULT_DIR, conn)
    assert r["inserted"] == 0 and r["deleted"] == 0


def test_02_edit_reembeds_only_changed(conn, tmp_path: Path):
    for f in DEFAULT_DIR.glob("*.md"):
        (tmp_path / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    p = tmp_path / "09-billing.md"
    p.write_text(p.read_text(encoding="utf-8").replace("day 3, day 5, and day 7", "day 2, day 4, and day 6"),
                 encoding="utf-8")
    r = ingest(tmp_path, conn)
    assert 1 <= r["inserted"] <= 2 and r["inserted"] == r["deleted"]
    ingest(DEFAULT_DIR, conn)  # restore


async def _hits(q, tier):
    async with await psycopg.AsyncConnection.connect(settings.database_url) as c:
        return await retrieve(c, q, allowed_tiers(tier))


@pytest.mark.parametrize("q", ["what is the uptime SLA and credits", "enterprise termination fee notice period",
                               "SAML SSO setup", "how many projects on free plan"])
async def test_03_tier_isolation_for_free_and_unverified(conn, q):
    for tier in (None, "free"):
        for h in await _hits(q, tier):
            assert set(h.tiers) & {"all", tier or "all"}, h
            assert "enterprise" not in h.tiers or "all" in h.tiers


async def test_04_enterprise_refund_beats_generic_for_enterprise_only(conn):
    ent = await _hits("do you refund prepaid fees on enterprise contract termination", "enterprise")
    assert ent[0].doc_id in {"refund-enterprise", "cancellation-enterprise"}
    pro = await _hits("do you refund prepaid fees on enterprise contract termination", "pro")
    assert all("enterprise" not in h.tiers or "pro" in h.tiers or "all" in h.tiers for h in pro)


async def test_05_relevant_top_hit(conn):
    h = await _hits("how long is the full refund window on annual plans", "pro")
    assert h[0].doc_id in {"refund-annual-pro", "cancellation-window-etf"}
    assert h[0].score > 0.5


async def test_06_empty_query_and_small_k(conn):
    async with await psycopg.AsyncConnection.connect(settings.database_url) as c:
        assert await retrieve(c, "   ", ["all"]) == []
        assert len(await retrieve(c, "refund", ["all"], k=2)) == 2


def test_07_hnsw_index_exists(conn):
    names = {r[0] for r in conn.execute("SELECT indexname FROM pg_indexes WHERE tablename='chunks'")}
    assert "chunks_embedding_hnsw" in names
