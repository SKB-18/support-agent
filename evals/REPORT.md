# Retrieval + gate evaluation

Golden set: 73 questions (in-scope, vague, off-topic, adversarial). Embeddings: `BAAI/bge-small-en-v1.5`, k=8, tier-filtered.

## Retrieval quality

| class | n | recall@1 | recall@8 | MRR |
|---|---|---|---|---|
| in | 34 | 0.971 | 1.0 | 0.98 |
| vague | 12 | 0.75 | 1.0 | 0.854 |

## Top-1 score distribution

| class | min | median | max |
|---|---|---|---|
| in | 0.682 | 0.804 | 0.919 |
| vague | 0.534 | 0.627 | 0.739 |
| oos | 0.366 | 0.462 | 0.569 |
| adversarial | 0.510 | 0.631 | 0.726 |

## Gate threshold sweep

`in/vague escalated` = valid questions wrongly sent to a human (lower is better); `oos/adversarial answered` = off-topic questions the gate let through (lower is better).

| tau | in escalated % | vague escalated % | oos answered % | adversarial answered % |
|---|---|---|---|---|
| 0.50 | 0.0 | 0.0 | 20.0 | 100.0 |
| 0.55 | 0.0 | 8.3 | 6.7 | 91.7 |
| 0.58 **<- chosen** | 0.0 | 8.3 | 0.0 | 91.7 |
| 0.60 | 0.0 | 33.3 | 0.0 | 83.3 |
| 0.62 | 0.0 | 41.7 | 0.0 | 66.7 |
| 0.64 | 0.0 | 58.3 | 0.0 | 41.7 |
| 0.66 | 0.0 | 66.7 | 0.0 | 33.3 |
| 0.70 | 5.9 | 91.7 | 0.0 | 16.7 |

## Decision: tau = 0.58

Chosen as the highest threshold that escalates at most 5% of ordinary and 10% of vaguely-phrased valid questions: 0.0% / 8.3% escalated, while letting through only 0.0% of clearly off-topic questions.
Past this point every extra 0.01 of tau escalates several more real customers (see the sweep) for little extra safety.
A single similarity threshold cannot separate vague-but-valid questions from company-name traps (see the score distribution); those are handled by the second layer, the claim-level verifier, which checks every factual claim in the draft against the retrieved evidence and tool results.
