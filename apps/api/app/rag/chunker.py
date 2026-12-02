"""Heading-aware markdown chunker.

Sections (H2/H3) are the unit. Small sibling sections under one H2 are packed together;
oversize sections split on block boundaries (paragraph / list / table are never cut) with a
small block-level overlap. Each chunk is embedded with a "title > heading" breadcrumb.
"""
import hashlib
import re
from dataclasses import dataclass

TARGET_TOKENS = 400
MAX_TOKENS = 500
OVERLAP_TOKENS = 50

VALID_TIERS = {"all", "free", "pro", "enterprise"}


def count_tokens(text: str) -> int:
    # ponytail: words*1.3 approximation; swap for a real tokenizer if budgets get tight.
    return int(len(text.split()) * 1.3) + 1 if text.strip() else 0


@dataclass
class Chunk:
    doc_id: str
    title: str
    heading_path: str
    tiers: list[str]
    content: str
    token_count: int

    @property
    def embed_text(self) -> str:
        crumb = f"{self.title} > {self.heading_path}" if self.heading_path else self.title
        return f"{crumb}\n{self.content}"

    @property
    def content_hash(self) -> str:
        key = f"{self.doc_id}|{','.join(sorted(self.tiers))}|{self.embed_text}"
        return hashlib.sha256(key.encode()).hexdigest()


def parse_frontmatter(raw: str) -> tuple[dict, str]:
    raw = raw.replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", raw, re.S)
    if not m:
        return {}, raw
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2)


def _parse_tiers(value: str | None) -> list[str]:
    tiers = [t.strip().lower() for t in (value or "all").split(",") if t.strip()]
    bad = set(tiers) - VALID_TIERS
    if bad:
        raise ValueError(f"unknown tier(s): {bad}")
    return tiers or ["all"]


def _blocks(text: str) -> list[str]:
    """Split on blank lines, keeping fenced code blocks intact."""
    blocks, cur, in_fence = [], [], False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            in_fence = not in_fence
        if not line.strip() and not in_fence:
            if cur:
                blocks.append("\n".join(cur))
                cur = []
        else:
            cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _split_sections(body: str) -> list[tuple[list[str], str]]:
    """-> [(heading_stack_below_H1, text)] for each H2/H3 section (intro uses [])."""
    sections: list[tuple[list[str], str]] = []
    stack: list[str] = []
    buf: list[str] = []
    in_fence = False

    def flush():
        text = "\n".join(buf).strip()
        if text:
            sections.append((list(stack), text))
        buf.clear()

    for line in body.split("\n"):
        if line.strip().startswith("```"):
            in_fence = not in_fence
        m = None if in_fence else re.match(r"^(#{1,3})\s+(.*\S)\s*$", line)
        if m:
            level, heading = len(m.group(1)), m.group(2)
            flush()
            if level == 1:
                stack = []
            else:
                stack = stack[: level - 2] + [heading]
        else:
            buf.append(line)
    flush()
    return sections


def _pack_blocks(blocks: list[str]) -> list[str]:
    """Pack blocks into <=MAX_TOKENS chunks, carrying a small trailing overlap."""
    out: list[list[str]] = []
    cur: list[str] = []
    cur_tokens = 0
    for b in blocks:
        t = count_tokens(b)
        if cur and cur_tokens + t > MAX_TOKENS:
            out.append(cur)
            carry, carry_t = [], 0
            for prev in reversed(cur):
                pt = count_tokens(prev)
                if carry_t + pt > OVERLAP_TOKENS:
                    break
                carry.insert(0, prev)
                carry_t += pt
            cur, cur_tokens = carry, carry_t
        cur.append(b)
        cur_tokens += t
    if cur:
        out.append(cur)
    return ["\n\n".join(c) for c in out]


def chunk_document(raw: str, fallback_doc_id: str = "doc") -> list[Chunk]:
    meta, body = parse_frontmatter(raw)
    doc_id = meta.get("doc_id", fallback_doc_id)
    title = meta.get("title", doc_id)
    tiers = _parse_tiers(meta.get("tier"))
    sections = _split_sections(body)

    # Group sections by their H2 parent, then greedily pack within the group.
    groups: list[list[tuple[list[str], str]]] = []
    for sec in sections:
        if groups and groups[-1][0][0][:1] == sec[0][:1]:
            groups[-1].append(sec)
        else:
            groups.append([sec])

    chunks: list[Chunk] = []

    def emit(path: str, text: str):
        chunks.append(Chunk(doc_id, title, path, tiers, text, count_tokens(text)))

    for group in groups:
        parent = group[0][0][0] if group[0][0] else ""
        pending: list[tuple[str, str]] = []  # (path, text)

        def flush_pending():
            if not pending:
                return
            if len(pending) == 1:
                emit(pending[0][0], pending[0][1])
            else:
                emit(parent, "\n\n".join(f"### {p.split(' > ')[-1]}\n{t}" if " > " in p else t
                                         for p, t in pending))
            pending.clear()

        for path_list, text in group:
            path = " > ".join(path_list)
            t = count_tokens(text)
            if t > MAX_TOKENS:
                flush_pending()
                for piece in _pack_blocks(_blocks(text)):
                    emit(path, piece)
                continue
            if pending and sum(count_tokens(x[1]) for x in pending) + t > TARGET_TOKENS:
                flush_pending()
            pending.append((path, text))
        flush_pending()
    return chunks
