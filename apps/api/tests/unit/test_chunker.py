import re

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.rag.chunker import MAX_TOKENS, chunk_document, count_tokens

DOC = "---\ndoc_id: d\ntitle: T\ntier: pro, enterprise\n---\n# T\n\nIntro text.\n\n"


def sec(h, body, level=2):
    return f"{'#' * level} {h}\n\n{body}\n\n"


def words(n):
    return " ".join(f"w{i}" for i in range(n))


def test_01_one_chunk_per_large_section_with_path():
    raw = DOC + sec("Alpha", words(250)) + sec("Beta", words(250)) + sec("Sub", words(250), 3)
    paths = [c.heading_path for c in chunk_document(raw)]
    assert "Alpha" in paths and "Beta" in paths and "Beta > Sub" in paths


def test_02_oversize_section_splits_with_overlap():
    # blocks must be <= OVERLAP_TOKENS (~50) to be carried; overlap is block-level by design
    blocks = "\n\n".join(f"para{i} " + words(30) for i in range(40))
    cs = [c for c in chunk_document(DOC + sec("Big", blocks)) if c.heading_path == "Big"]
    assert len(cs) > 1
    assert all(c.token_count <= MAX_TOKENS + 5 for c in cs)
    # overlap: last block of chunk n reappears at the start of chunk n+1
    last = cs[0].content.split("\n\n")[-1]
    assert last in cs[1].content


def test_03_tiny_siblings_merge():
    raw = DOC + sec("Parent", "x") + sec("A", "alpha text", 3) + sec("B", "beta text", 3)
    cs = chunk_document(raw)
    merged = [c for c in cs if "alpha text" in c.content]
    assert len(merged) == 1 and "beta text" in merged[0].content


def test_04_table_never_split():
    table = "\n".join(f"| r{i} | " + words(30) + " |" for i in range(40))
    cs = chunk_document(DOC + sec("Tbl", words(100) + "\n\n" + table))
    holder = [c for c in cs if "| r0 |" in c.content]
    assert len(holder) == 1 and "| r39 |" in holder[0].content


def test_05_degenerate_docs_do_not_crash():
    assert chunk_document("") == []
    assert chunk_document("---\ndoc_id: d\ntitle: T\n---\n") == []
    cs = chunk_document("no headings, just text")
    assert len(cs) == 1 and cs[0].tiers == ["all"]


def test_06_unicode_and_crlf():
    raw = (DOC + sec("Déjà vu", "Ünïcödé 日本語 مرحبا 🚀 " + words(10))).replace("\n", "\r\n")
    cs = chunk_document(raw)
    assert any("日本語" in c.content and "🚀" in c.content for c in cs)
    assert all("\r" not in c.content for c in cs)


@settings(max_examples=60, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(st.lists(st.tuples(st.sampled_from(["#", "##", "###", ""]),
                          st.text(alphabet="abcdef \n|-*", min_size=1, max_size=300)), max_size=15))
def test_07_property_no_text_lost_no_crash(parts):
    raw = DOC + "\n\n".join(f"{p} {t}" if p else t for p, t in parts)
    cs = chunk_document(raw)
    body = re.sub(r"^#{1,3}\s.*$", "", raw.split("---\n", 2)[-1], flags=re.M)
    out = " ".join(c.content for c in cs)
    for tok in set(re.findall(r"[a-f]{2,}", body)):
        assert tok in out
    for c in cs:
        assert c.token_count == count_tokens(c.content)


def test_08_hash_deterministic_and_tier_sensitive():
    raw = DOC + sec("A", words(200))
    assert [c.content_hash for c in chunk_document(raw)] == [c.content_hash for c in chunk_document(raw)]
    other = raw.replace("pro, enterprise", "pro")
    assert chunk_document(raw)[0].content_hash != chunk_document(other)[0].content_hash


def test_embed_text_has_breadcrumb():
    c = chunk_document(DOC + sec("Refunds", words(200)))[1]
    assert c.embed_text.startswith("T > Refunds\n")
