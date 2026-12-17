"""Select a single budget of comment passages by BM25. Only --run invokes Savant."""

import argparse
import json
import math
import re
import subprocess
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READER = "/opt/agent-hub/hub/tools/savant_read.py"
TOKEN_BUDGET = 120_000
CHARS_PER_TOKEN = 3.5
PASSAGE_WORDS = 400
SEPARATOR = "\n[...]\n"
K1 = 1.5
B = 0.75
STOPWORDS = frozenset(
    "a an and are as at be by for from in is it of on or that the this to was were with".split()
)
TOPIC_QUERIES = (
    "senior executive",
    "rescission existing noncompete",
    "sale of business exception",
    "nonprofit hospital healthcare",
    "franchise",
    "preemption state law",
    "trade secret NDA",
    "training repayment agreement TRAP",
    "garden leave severance",
    "independent contractor",
    "legal authority major questions section 6(g)",
    "notice to workers",
    "compliance period effective date",
    "physician patient access",
    "wages innovation evidence",
)


@dataclass
class Passage:
    file: str
    passage_index: int
    text: str
    length: int
    counts: Counter[str]
    score: float = 0.0


def tokenize(text: str) -> list[str]:
    return [word for word in re.findall(r"[a-z0-9]+", text.lower()) if word not in STOPWORDS]


def split_passages(text: str) -> Iterator[str]:
    header, _, body = text.partition("\n")
    if not body.strip():
        if header.strip():
            yield header
        return

    # Slice the source so quotes retain their original spacing and line breaks.
    words = re.finditer(r"\S+", body)
    while chunk := list(islice(words, PASSAGE_WORDS)):
        yield header + "\n" + body[chunk[0].start():chunk[-1].end()]


def rank_passages(corpus: Path, question: str) -> list[Passage]:
    queries = [tokenize(q) for q in (question, *TOPIC_QUERIES)]
    vocabulary = {word for query in queries for word in query}
    passages = []
    df = Counter()
    for path in corpus.glob("*.txt"):
        source = path.read_text(encoding="utf-8")
        for index, text in enumerate(split_passages(source)):
            words = tokenize(text)
            counts = Counter(word for word in words if word in vocabulary)
            df.update(counts.keys())
            passages.append(Passage(path.name, index, text, len(words), counts))

    n = len(passages)
    if not n:
        return []
    avg_length = sum(p.length for p in passages) / n or 1.0
    idf = {word: math.log1p((n - freq + 0.5) / (freq + 0.5)) for word, freq in df.items()}

    def bm25(passage: Passage, query: list[str]) -> float:
        norm = K1 * (1 - B + B * passage.length / avg_length)
        return sum(
            idf[word] * tf * (K1 + 1) / (tf + norm)
            for word in query if (tf := passage.counts.get(word))
        )

    for query in queries:
        scores = [bm25(p, query) for p in passages]
        peak = max(scores)
        if peak:
            for passage, score in zip(passages, scores):
                passage.score = max(passage.score, score / peak)
    return sorted(passages, key=lambda p: (-p.score, p.file, p.passage_index))


def select_passages(
    corpus: Path, question: str, budget: int = TOKEN_BUDGET
) -> tuple[list[dict], dict[str, str]]:
    """Return metadata in rank order and excerpts in source order."""
    selected = []
    grouped: dict[str, dict[int, str]] = {}
    used_chars = 0
    for passage in rank_passages(corpus, question):
        # Each additional passage from a source adds one separator to the reader input.
        chars = len(passage.text) + (len(SEPARATOR) if passage.file in grouped else 0)
        if used_chars + chars > budget * CHARS_PER_TOKEN:
            break
        used_chars += chars
        grouped.setdefault(passage.file, {})[passage.passage_index] = passage.text
        selected.append({
            "file": passage.file,
            "passage_index": passage.passage_index,
            "score": passage.score,
            "tokens": chars / CHARS_PER_TOKEN,
        })
    excerpts = {
        name: SEPARATOR.join(parts[i] for i in sorted(parts))
        for name, parts in grouped.items()
    }
    return selected, excerpts


def write_selection(out: Path, selected: list[dict], excerpts: dict[str, str]) -> list[str]:
    """Write the ranked manifest and return one reader path per selected source."""
    directory = out.parent / "passages"
    directory.mkdir(parents=True, exist_ok=True)
    if out.is_file():
        previous = {row["file"] for row in json.loads(out.read_text(encoding="utf-8"))}
        for path in directory.glob("*.txt"):
            if path.name in previous and path.name not in excerpts:
                path.unlink()

    files = []
    for name, text in excerpts.items():
        path = directory / name
        path.write_text(text, encoding="utf-8")
        files.append(str(path.resolve()))
    out.write_text(json.dumps(selected, indent=2) + "\n", encoding="utf-8")
    return files


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="store_true", help="send selected passages to Savant")
    args = parser.parse_args(argv)
    question = (root / "runs/q1.txt").read_text(encoding="utf-8")
    selected, excerpts = select_passages(root / "data/corpus", question)
    out = root / "runs/retrieval/selection.json"
    files = write_selection(out, selected, excerpts)
    tokens = sum(item["tokens"] for item in selected)
    print(
        f"{out}: {len(selected)} passages, {len(files)} source files, "
        f"~{tokens:.0f}/{TOKEN_BUDGET} tokens",
        flush=True,
    )

    if args.run:
        if not selected:
            raise SystemExit("No passages selected")
        subprocess.run(
            ["python3", READER, question, *files, "--max-token", str(TOKEN_BUDGET + 20_000),
             "--out", "runs/retrieval-out"],
            cwd=root, check=True,
        )


if __name__ == "__main__":
    main()
