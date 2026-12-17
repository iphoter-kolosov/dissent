# Dissent

*SubQ ContextMax · Document Intelligence*

Dissent uses SubQ Savant to read a public-comment docket as a whole and predict, blind, where the regulator will have to change its proposal. The benchmark pairs the [FTC’s proposed non-compete rule](https://www.regulations.gov/document/FTC-2023-0007-0001) with 800 public comments selected from docket FTC-2023-0007 (~3.7M tokens). The [FTC final rule, 2024-09171](https://www.govinfo.gov/content/pkg/FR-2024-05-07/pdf/2024-09171.pdf), never enters the reader’s input. It serves only to grade the predictions.

## Results

[RESULTS.md](RESULTS.md) reports two blind comparisons. In each comparison, the grader built a fresh reference list of changes from the final rule alone.

| Metric | A · Whole corpus | B · Chunks + merge | C · BM25 retrieval |
|---|---:|---:|---:|
| Changes anticipated in [A/B](runs/compare-ab-out/report.md) | 11 of 20 | 13 of 20 | — |
| Changes anticipated in [A/B/C](runs/compare-abc-out/report.md) | 7 of 17 | 10 of 17 | 4 of 17 |
| Off-target findings | 0 | 0 | 0 |
| Quotes verified | 95% | 96% | 93% |
| Reader calls | 1 | 33 | 1 |
| Model time | 7 min | ~4 h | 5 min |

A finding was **off target** only if it matched no change and the FTC never discussed the issue in the preamble. The table rounds A’s 7.3 minutes to 7. B’s ~4 hours are summed across calls and include slowdowns from a parallel job.

**Reading all the comments mattered on this question.** Both full-corpus methods anticipated more changes than retrieval. The grader’s reference list shifted from 20 changes to 17 between comparisons. With one question and one run per method, the gap between A and B is within grading noise. A’s single call took about 1/30 as long as B’s 33 calls combined.

**Source note.** The table follows [RESULTS.md](RESULTS.md). A’s [input manifest](runs/savant-q1/pack-manifest.json) omits some selected comments, and its [reader report](runs/savant-q1/report.md) gives a lower quote verification rate than the summary.

## How it works

1. **Fetch.** Index the full comment thread on Regulations.gov, then fetch the selected comments and their attachments. Store the final rule separately.
2. **Build the corpus.** Write the proposal and each included comment to separate UTF-8 files. Record sources and checksums in a manifest.
3. **Read and verify.** Savant answers the [same question](runs/q1.txt) about consequences, conflicting evidence and implied changes. A reads the corpus in one call. B reads 32 chunks of ~120k tokens each, then merges the answers. C reads 160 passages ranked by BM25. The reader checks quotations against its input and records each match status.
4. **Grade against the holdout.** Give the grader the top 20 claims per method as anonymous lists alongside the final rule. The grader must first identify and quote changes using only the final rule. A prediction counts only if it names the issue and anticipates the direction of the FTC’s change.

## Reproduce

Run from the repository root with Python 3.10+, `requests`, time zone data for `America/New_York`, and Poppler’s `pdftotext` on `PATH`.

### Fetch and build

Set `REGS_API_KEY` in the environment for Regulations.gov. The [download client](dissent/download.py) reads it. The default fetch selects up to 800 comments. The builder prints a JSON summary.

```sh
python3 -m dissent.fetch && python3 -m dissent.build_corpus
```

For a smaller run, choose either the public demo key or a populated offline cache. Both commands replace the current selection and corpus.

```sh
REGS_API_KEY=DEMO_KEY python3 -m dissent.fetch -n 20 && python3 -m dissent.build_corpus
```

```sh
python3 -m dissent.fetch --offline -n 20 && python3 -m dissent.build_corpus
```

Run the corpus tests offline with the bundled fixtures.

```sh
python3 -m unittest -v tests.test_fetch tests.test_build_corpus
```

### Read and grade

The [bundled Savant reader](dissent/reader.py) checks the `SUBQ_API_KEY` environment variable first. If it is unset or empty, the reader looks for `SUBQ_API_KEY=...` in the current directory’s `./.env` file. Git ignores this file.

Without `--out`, the reader creates a new directory under `runs/savant-read/`. The benchmark scripts specify output directories under `runs/`, so reruns can replace saved results.

To check input packing and the token estimate without a key or an API call, run

```sh
python3 dissent/reader.py "$(cat runs/q4.txt)" runs/compare-abc/*.txt --max-tokens 600000 --dry
```

For A, pass the contents of `runs/q1.txt` and all text files listed in `data/corpus/manifest.json` to the reader in one call with `--out runs/savant-q1`. For B, run the chunk and merge steps together.

```sh
python3 tools/baseline_chunks.py
```

Prepare the anonymous A and B lists from the saved or regenerated findings. For the two-way comparison, give the reader the contents of [q3.txt](runs/q3.txt), these two lists and `data/holdout/2024-09171.txt` with `--out runs/compare-ab-out`.

```sh
python3 tools/make_blind.py runs/savant-q1/findings.json runs/compare-abc/list-A.txt
python3 tools/make_blind.py runs/baseline/merged-out/findings.json runs/compare-abc/list-B.txt
```

For C and the three-way comparison, the [chain](runs/retrieval_chain.sh) runs retrieval, prepares list C and grades all three lists with [q4.txt](runs/q4.txt) and the bundled holdout.

```sh
bash runs/retrieval_chain.sh
```

To run C alone, use the following commands instead. For passage selection only, run just the first command without `--run`.

```sh
python3 tools/retrieval_arm.py --run
python3 tools/make_blind.py runs/retrieval-out/findings.json runs/compare-abc/list-C.txt
```

## Data & privacy

All comments and attachments come from the public Regulations.gov docket. Dissent processes no personal data beyond what commenters published. The proposal and the final rule are public government documents.

## Files map

| Path | Contents |
|---|---|
| [runs/q1.txt](runs/q1.txt), [runs/q3.txt](runs/q3.txt), [runs/q4.txt](runs/q4.txt) | Reader question, A/B grading instructions and A/B/C grading instructions |
| [runs/savant-q1/](runs/savant-q1/) | A · Whole-corpus findings, report and input manifest |
| [runs/baseline/merged-out/](runs/baseline/merged-out/) | B · Merged findings and report |
| [runs/retrieval/selection.json](runs/retrieval/selection.json), [runs/retrieval-out/](runs/retrieval-out/) | C · Ranked passages, findings and report |
| [runs/compare-abc/](runs/compare-abc/) | Anonymous lists and the final rule used for grading |
| [runs/compare-ab-out/](runs/compare-ab-out/), [runs/compare-abc-out/](runs/compare-abc-out/) | Grading reports, reference changes and supporting quotes |

## Corpus details

- **Pagination.** [The fetcher](dissent/fetch.py) looks up the proposal’s `objectId` and queries `comments?filter[commentOnId]=…` using [Regulations.gov API v4](https://open.gsa.gov/api/regulationsgov/). It requests 250 records per page sorted by `lastModifiedDate,documentId`. After 20 pages it sets the next inclusive lower bound to the last record’s modification time in US Eastern time. It deduplicates IDs and checks the count against the first response’s `meta.totalElements`.
- **Selection.** Known attachments take priority, followed by a listed organization and longer text. Ties favor titles suggesting an organization, then higher numeric ID suffixes. The index often contains only titles and metadata, so the fetcher may inspect more than `-n` detail records. It requests `include=attachments`, skips withdrawn comments and requires an attachment, a nonblank organization or more than 1,500 characters of trimmed text. A title alone never qualifies.
- **Cache and quotas.** Without `REGS_API_KEY`, the client uses `DEMO_KEY` and enforces [limits](https://api.data.gov/docs/rate-limits/) of 30 requests per hour and 50 per day per IP. Even a small run indexes every ID first, which can take days from an empty cache. The client honors `Retry-After`, retries transient errors with increasing delays and stops on long waits. Successful responses stay in `data/raw/`. Resume after the quota resets or use a personal key. A complete cache supports offline reruns with the same parameters.
- **Text extraction.** A successful fetch updates `data/selection.json`. Each file in `data/corpus/` has a metadata header. Attachment text follows the comment, using one readable version per attachment, preferring DOCX over PDF. Python’s `zipfile` and `ElementTree` extract DOCX text, including tables. There is no OCR. If the proposal file is unreadable, the fetcher uses the [GovInfo copy](https://www.govinfo.gov/content/pkg/FR-2023-01-19/pdf/2023-00414.pdf).
- **Budget and coverage.** [The builder](dissent/build_corpus.py) records sources and SHA-256 hashes in `data/corpus/manifest.json`. Its estimate divides the character count, including headers, by four. The target is 2–3.5M estimated tokens. The reader’s token estimate is separate. The builder skips empty comments and any comment that would exceed the cap, without truncating it. Increase `-n` if `target_status=below`. The `coverage_share` field divides the number of included comments by the number of distinct indexed comment IDs, excluding the proposal.
- **Holdout isolation.** The fetcher stores the final rule as PDF and text in `data/holdout/` and isolates the raw response in `data/raw/holdout/`. The builder reads only the selection and rejects it if it contains the final rule’s document number. Use only manifest-listed files for prediction.
