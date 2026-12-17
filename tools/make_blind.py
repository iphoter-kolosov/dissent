"""Turn a reader's findings.json into the numbered blind-findings file used by the holdout comparison.

Why: every method (whole read, chunk-and-merge, retrieval) must be graded by the same question on the same
number of top-ranked findings, otherwise a longer list would win by volume.
Usage: python3 tools/make_blind.py <findings.json> <out.txt> [--top 20]
"""
import argparse
import json
from pathlib import Path

DEFAULT_TOP = 20


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("findings", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--top", type=int, default=DEFAULT_TOP)
    a = ap.parse_args()
    items = json.loads(a.findings.read_text())
    if len(items) < a.top:
        raise SystemExit(f"only {len(items)} findings, need {a.top}")
    lines = [f"FINDING {i}: {f['claim'].strip()}" for i, f in enumerate(items[: a.top], 1)]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n\n".join(lines) + "\n")
    print(f"{a.out}: {a.top} of {len(items)} findings")


if __name__ == "__main__":
    main()
