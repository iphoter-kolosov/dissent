"""Ablation: the same Savant model, but limited to ~120k-token chunks, then merged.

Why: judges must see what reading the whole corpus at once adds over the usual chunk-and-merge pipeline.
"""
import json
import subprocess
import sys
from pathlib import Path

READER = "/opt/agent-hub/hub/tools/savant_read.py"
CHUNK_TOKENS = 120_000
CHARS_PER_TOKEN = 3.5  # same estimate savant_read.py uses

root = Path(__file__).resolve().parent.parent
corpus = sorted((root / "data/corpus").glob("*.txt"))
out = root / "runs/baseline"
out.mkdir(parents=True, exist_ok=True)
question = (root / "runs/q1.txt").read_text()
progress = Path(sys.argv[1]) if len(sys.argv) > 1 else None

groups, cur, size = [], [], 0
for f in corpus:
    t = f.stat().st_size / CHARS_PER_TOKEN
    if cur and size + t > CHUNK_TOKENS:
        groups.append(cur)
        cur, size = [], 0
    cur.append(f)
    size += t
if cur:
    groups.append(cur)

for i, g in enumerate(groups, 1):
    dest = out / f"chunk-{i:02d}"
    if (dest / "report.md").exists():
        continue
    if progress:
        progress.write_text(f"кусок {i}/{len(groups)}\n")
    # A single oversized comment stays alone in its chunk; allow it through.
    cap = max(CHUNK_TOKENS + 20_000, int(sum(p.stat().st_size for p in g) / CHARS_PER_TOKEN) + 20_000)
    # Savant sometimes returns malformed JSON (reader exits 1 but keeps answer.raw.md); retry once,
    # then keep the raw text for the merge rather than abort the whole ablation.
    for _ in range(2):
        rc = subprocess.run([sys.executable, READER, question, *map(str, g), "--max-tokens", str(cap),
                             "--out", str(dest)]).returncode
        if rc == 0:
            break
        print(f"chunk {i}: reader exit {rc}", file=sys.stderr)

merged = out / "merge"
merged.mkdir(exist_ok=True)
parts = []
for i in range(1, len(groups) + 1):
    raw = (out / f"chunk-{i:02d}" / "answer.raw.md").read_text()
    parts.append(f"=== CHUNK {i} ===\n{raw}")
(merged / "chunk-answers.txt").write_text("\n\n".join(parts))
if progress:
    progress.write_text("сведение кусков\n")
merge_q = ("These are answers produced separately on chunks of one corpus of public comments on the FTC proposed "
           "non-compete rule (each chunk saw ~4% of the comments). Merge them into ONE ranked list of 15-25 findings "
           "in the same format (title, consequence, actors and count, contradictions, implied change, quotes with file "
           "names), plus 5 cross-cutting patterns. Use only what the chunk answers contain.")
subprocess.run([sys.executable, READER, merge_q, str(merged / "chunk-answers.txt"), "--max-tokens", "1000000",
                "--out", str(out / "merged-out")], check=True)
json.dump({"chunks": len(groups)}, open(out / "done.json", "w"))
