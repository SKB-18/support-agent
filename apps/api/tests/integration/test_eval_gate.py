"""EVAL-RET / EVAL-GATE as a regression test: if the corpus, chunker or embedding model changes and the
operating point of the gate drifts, this fails (and `python evals/run_eval.py` regenerates the report)."""
import asyncio
import sys
from pathlib import Path

import pytest

from app.config import settings

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "evals"))
import run_eval  # noqa: E402

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def rows(db_ready):
    return asyncio.run(run_eval.score_all())


def test_golden_set_shape(rows):
    from collections import Counter

    c = Counter(r["label"] for r in rows)
    assert c["in"] >= 30 and c["vague"] >= 10 and c["oos"] >= 10 and c["adversarial"] >= 10


def test_retrieval_recall_at_8(rows):  # EVAL-RET: target recall@8 >= 0.9
    m = run_eval.retrieval_metrics(rows)
    assert m["in"]["recall@8"] >= 0.95 and m["vague"]["recall@8"] >= 0.9
    assert m["in"]["mrr"] >= 0.9


def test_configured_tau_has_the_documented_operating_point(rows):  # EVAL-GATE
    e = run_eval.evaluate(rows, settings.gate_tau)
    assert e["in_escalated_pct"] <= 5.0, e  # ordinary customers are not bounced to humans
    assert e["vague_escalated_pct"] <= 10.0, e
    assert e["oos_answered_pct"] <= 5.0, e  # clearly off-topic questions are escalated


def test_pick_tau_reproduces_the_configured_value(rows):
    assert run_eval.pick_tau(rows) == pytest.approx(settings.gate_tau, abs=0.011)


def test_gate_is_a_first_layer_only(rows):
    # Documented limitation: company-name traps mostly score above tau, so the verifier + code guards carry them.
    e = run_eval.evaluate(rows, settings.gate_tau)
    assert e["adv_answered_pct"] > 50


def test_evaluate_and_pick_tau_on_synthetic_rows():
    rs = ([{"label": "in", "top": 0.8}] * 10 + [{"label": "vague", "top": 0.62}] * 5 + [{"label": "vague", "top": 0.5}]
          + [{"label": "oos", "top": 0.45}] * 5 + [{"label": "adversarial", "top": 0.7}] * 2)
    e = run_eval.evaluate(rs, 0.55)
    assert e == {"tau": 0.55, "in_escalated_pct": 0.0, "vague_escalated_pct": 16.7, "oos_answered_pct": 0.0,
                 "adv_answered_pct": 100.0, "n_in": 16}
    assert run_eval.pick_tau(rs, max_vague_esc=20) == 0.62  # allows the single 0.5 vague row to escalate; not five 0.62s
    assert run_eval.pick_tau(rs, max_vague_esc=0) == 0.5  # no vague row may escalate: tau capped at the lowest vague score
