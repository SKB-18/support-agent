"""Secondary grounding check: a small model extracts the claims in a draft answer and marks each as
supported/unsupported by the evidence (retrieved policy chunks + this turn's tool results).

Failure policy (documented trade-off):
  * verifier unreachable (all providers down / rate limited)  -> status "unverified": the answer is NOT
    blocked (a rate-limited free tier must not turn every answer into an escalation) but is flagged in the UI.
  * verifier answers, but not with parseable JSON twice        -> fail closed: treated as not grounded.
"""
import json
import re
from dataclasses import dataclass, field

from app.providers import LLM, AllProvidersDown

SYSTEM = """You are a strict fact-checker for a customer-support assistant.
Given an ANSWER and the EVIDENCE it must be based on, list the factual claims in the ANSWER and decide for each whether the EVIDENCE supports it.
A claim is supported only if the EVIDENCE states it or directly implies it. Numbers, durations, prices, percentages and plan names must match exactly.
Ignore greetings, questions to the user, offers of help, and requests for information (they are not claims).
Reply with ONLY a JSON object, no prose:
{"claims":[{"text":"<claim>","supported":true|false,"source":"<[n] or tool:name or null>"}]}"""


@dataclass
class Verdict:
    status: str  # "grounded" | "ungrounded" | "unverified"
    claims: list[dict] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    attempts: int = 1
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status != "ungrounded"

    @property
    def support_ratio(self) -> float | None:
        return None if not self.claims else sum(1 for c in self.claims if c.get("supported")) / len(self.claims)


def parse_verdict(raw: str) -> list[dict] | None:
    """Extract the claims list from a model reply; None if unusable."""
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        claims = json.loads(m.group(0)).get("claims")
    except (ValueError, AttributeError):
        return None
    if not isinstance(claims, list):
        return None
    out = []
    for c in claims:
        if not isinstance(c, dict) or "supported" not in c:
            return None
        out.append({"text": str(c.get("text", ""))[:300], "supported": bool(c["supported"]), "source": c.get("source")})
    return out


async def verify(llm: LLM, answer: str, evidence: list[str]) -> Verdict:
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "EVIDENCE:\n" + "\n\n".join(evidence)[:6000] + "\n\nANSWER:\n" + answer}]
    usage: dict = {}
    for attempt in (1, 2):
        try:
            raw, usage = await llm.complete(msgs, small_first=True, max_tokens=600)
        except AllProvidersDown as e:
            return Verdict("unverified", error=f"verifier unavailable: {e}"[:200], attempts=attempt)
        claims = parse_verdict(raw)
        if claims is not None:
            bad = [c["text"] for c in claims if not c["supported"]]
            return Verdict("ungrounded" if bad else "grounded", claims, bad, usage, attempt)
    return Verdict("ungrounded", usage=usage, attempts=2, error="verifier returned unparseable output (fail closed)")
