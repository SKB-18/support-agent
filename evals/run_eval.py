"""Retrieval + gate evaluation against the golden set.   python evals/run_eval.py   (from apps/api, DB up + ingested)

Reports recall@8 / MRR per class and sweeps the gate threshold tau. The knowledge gate (top-1 cosine score)
is deliberately only the FIRST layer: it is cheap and catches clearly off-topic questions. Vague-but-valid
questions and company-name traps overlap in score, which is why the verifier is the second layer.
"""
import app.winloop  # noqa: F401  (must be first)
import asyncio
import json
import sys
from pathlib import Path

import psycopg

from app.config import settings
from app.rag.retriever import allowed_tiers, retrieve

HERE = Path(__file__).parent
TAUS = [round(0.40 + i * 0.01, 2) for i in range(0, 41)]


async def score_all() -> list[dict]:
    rows = [json.loads(line) for line in (HERE / "golden.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    async with await psycopg.AsyncConnection.connect(settings.database_url) as conn:
        for r in rows:
            hits = await retrieve(conn, r["q"], allowed_tiers(r["tier"]), 8)
            r["top"] = hits[0].score if hits else 0.0
            docs = [h.doc_id for h in hits]
            r["rank"] = next((i + 1 for i, d in enumerate(docs) if d in r["gold"]), None)
    return rows


def evaluate(rows: list[dict], tau: float) -> dict:
    inn = [r for r in rows if r["label"] in ("in", "vague")]
    by = lambda lab: [r for r in rows if r["label"] == lab]  # noqa: E731
    pct = lambda n, d: round(100 * n / d, 1) if d else 0.0  # noqa: E731
    return {
        "tau": tau,
        "in_escalated_pct": pct(sum(r["top"] < tau for r in by("in")), len(by("in"))),
        "vague_escalated_pct": pct(sum(r["top"] < tau for r in by("vague")), len(by("vague"))),
        "oos_answered_pct": pct(sum(r["top"] >= tau for r in by("oos")), len(by("oos"))),
        "adv_answered_pct": pct(sum(r["top"] >= tau for r in by("adversarial")), len(by("adversarial"))),
        "n_in": len(inn),
    }


def retrieval_metrics(rows: list[dict]) -> dict:
    out = {}
    for lab in ("in", "vague"):
        rs = [r for r in rows if r["label"] == lab]
        out[lab] = {"n": len(rs), "recall@8": round(sum(r["rank"] is not None for r in rs) / len(rs), 3),
                    "recall@1": round(sum(r["rank"] == 1 for r in rs) / len(rs), 3),
                    "mrr": round(sum(1 / r["rank"] for r in rs if r["rank"]) / len(rs), 3)}
    return out


def pick_tau(rows: list[dict], max_in_esc: float = 5.0, max_vague_esc: float = 10.0) -> float:
    """Highest tau that wrongly escalates <= max_in_esc% of ordinary and <= max_vague_esc% of vague valid questions.
    Higher tau = stricter gate = fewer off-topic answers, so we take the highest tau that does not hurt real customers."""
    ok = [t for t in TAUS if (e := evaluate(rows, t))["in_escalated_pct"] <= max_in_esc
          and e["vague_escalated_pct"] <= max_vague_esc]
    return max(ok) if ok else TAUS[0]


def report(rows: list[dict], chosen: float) -> str:
    m = retrieval_metrics(rows)
    L = ["# Retrieval + gate evaluation", "",
         f"Golden set: {len(rows)} questions (in-scope, vague, off-topic, adversarial). Embeddings: `{settings.embed_model}`, k=8, tier-filtered.", "",
         "## Retrieval quality", "", "| class | n | recall@1 | recall@8 | MRR |", "|---|---|---|---|---|"]
    for lab, v in m.items():
        L.append(f"| {lab} | {v['n']} | {v['recall@1']} | {v['recall@8']} | {v['mrr']} |")
    L += ["", "## Top-1 score distribution", "", "| class | min | median | max |", "|---|---|---|---|"]
    for lab in ("in", "vague", "oos", "adversarial"):
        s = sorted(r["top"] for r in rows if r["label"] == lab)
        L.append(f"| {lab} | {s[0]:.3f} | {s[len(s) // 2]:.3f} | {s[-1]:.3f} |")
    L += ["", "## Gate threshold sweep", "",
          "`in/vague escalated` = valid questions wrongly sent to a human (lower is better); "
          "`oos/adversarial answered` = off-topic questions the gate let through (lower is better).", "",
          "| tau | in escalated % | vague escalated % | oos answered % | adversarial answered % |", "|---|---|---|---|---|"]
    for t in sorted({0.50, 0.55, 0.58, 0.60, 0.62, 0.64, 0.66, 0.70, chosen}):
        e = evaluate(rows, t)
        mark = " **<- chosen**" if t == chosen else ""
        L.append(f"| {t:.2f}{mark} | {e['in_escalated_pct']} | {e['vague_escalated_pct']} | {e['oos_answered_pct']} | {e['adv_answered_pct']} |")
    e = evaluate(rows, chosen)
    L += ["", f"## Decision: tau = {chosen}", "",
          f"Chosen as the highest threshold that escalates at most 5% of ordinary and 10% of vaguely-phrased valid questions: "
          f"{e['in_escalated_pct']}% / {e['vague_escalated_pct']}% escalated, while letting through only {e['oos_answered_pct']}% of clearly off-topic questions.",
          "Past this point every extra 0.01 of tau escalates several more real customers (see the sweep) for little extra safety.",
          "A single similarity threshold cannot separate vague-but-valid questions from company-name traps "
          "(see the score distribution); those are handled by the second layer, the claim-level verifier, which checks every "
          "factual claim in the draft against the retrieved evidence and tool results."]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    rows = asyncio.run(score_all())
    tau = pick_tau(rows)
    text = report(rows, tau)
    (HERE / "REPORT.md").write_text(text, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
