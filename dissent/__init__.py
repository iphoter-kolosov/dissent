"""Reproducible corpus of comments on the FTC non-compete proposal."""

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

DOCKET = "FTC-2023-0007"
PROPOSAL = DOCKET + "-0001"
FINAL = "2024-09171"
# The Federal Register PDF uses an en dash in the document number.
FINAL_MARKER = re.compile(r"2024\s*[-‐‑‒–—−]\s*09171")
DATA = Path("data")


def is_comment_id(value):
    return bool(re.fullmatch(DOCKET + r"-[0-9]{4,}", value)) and value != PROPOSAL


def guard_holdout(value):
    if isinstance(value, (list, dict)):
        for field in value.values() if isinstance(value, dict) else value:
            guard_holdout(field)
    elif isinstance(value, str) and FINAL_MARKER.search(value):
        raise ValueError("Final rule detected outside holdout")


def write_file(path, content):
    """Commit a complete cache entry or output file in a single rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(content)
    Path(tmp.name).replace(path)


def write_json(path, value):
    write_file(path, (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode())
