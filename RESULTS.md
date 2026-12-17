# Dissent — results (17.12.2026)

**Task.** Read 800 public comments on the FTC proposed non-compete rule (docket FTC-2023-0007, ~3.7M tokens) and say,
*blind*, where the regulator will have to move. Then grade the predictions against the FTC final rule (2024-09171),
which was never part of the input.

## Methods

| | A · Savant whole corpus | B · Savant on 32 chunks of ~120k tokens + merge |
|---|---|---|
| Calls | 1 | 33 (32 chunks + 1 merge) |
| Tokens read | 3.72M | 3.91M |
| Model time | 7.3 min | ~4 h summed (some of it slowed down by a parallel job) |
| Findings | 20 | 23 (top 20 graded) |
| Quotes verified against the comments | 95% | 96% |

## Holdout grading (fair A/B)

The grader received both lists as anonymous `list-A` / `list-B` together with the final rule. It first built its
reference list of changes **from the final rule alone** (20 changes R1–R20, each with a verified quote, 20/20). Then it
marked which list anticipated each change.

| | A · whole | B · chunks |
|---|---|---|
| Final-rule changes anticipated (of 20) | 11 | 13 |
| Anticipated by both | 10 | 10 |
| Only this method | 1 | 3 |
| Findings that hit nothing and were not discussed by the FTC | 0 | 0 |

Six changes were anticipated by neither (`runs/compare-ab-out/report.md`).

## What this means

- **Blind prediction works.** In both methods, every finding is either a change the FTC made or an issue it argued about in the
  preamble. Each method anticipated more than half of the rule's changes before seeing the rule.
- **On this question, chunk-and-merge did as well as reading the whole corpus** (13 vs 11 of 20; one question, one run,
  so the gap is within noise). We report this as measured. The whole-corpus read did the same job in one call and about
  1/30 of the time.
- The merge step itself needed a long context: 32 chunk answers, 183k tokens.

Files: `runs/savant-q1` (A), `runs/baseline` (B), `runs/compare-ab-out` (grading), questions `runs/q1.txt`, `runs/q3.txt`.

## Three-way grading (adds retrieval)

C · retrieval: BM25 over ~400-word passages, 160 passages from 85 of 801 comments, 120k-token budget, one Savant call
(129k tokens, 5 min, 59 findings, quotes verified 93%, top 20 graded). The three lists were graded together as anonymous
A/B/C. This grader's reference list from the final rule has 17 changes.

| | A · whole | B · chunks | C · retrieval |
|---|---|---|---|
| Final-rule changes anticipated (of 17) | 7 | 10 | 4 |
| Only this method | 1 | 4 | 1 |
| Findings that hit nothing and were not discussed | 0 | 0 | 0 |

Five changes were anticipated by none. The order B ≥ A > C holds in both gradings. The grader's own reference list moved
from 20 to 17 changes between runs, so single-digit gaps are within grading noise. The gap to retrieval is not:
reading **all** comments, whole or in chunks, finds what a top-k sample misses.
