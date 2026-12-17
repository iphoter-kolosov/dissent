"""Build the UTF-8 corpus offline from the last successful selection."""

import hashlib
import json
import sys

from . import DATA, DOCKET, PROPOSAL, guard_holdout, is_comment_id, write_file, write_json

MIN_TOKENS = 2_000_000
MAX_TOKENS = 3_500_000


def render(doc):
    def line(value):
        return " ".join(value.split())

    return (
        f"ID: {doc['id']}\n"
        f"Author: {line(doc['author'])}\n"
        f"Organization: {line(doc['organization'])}\n"
        f"Date: {line(doc['date'])}\n"
        f"URL: {line(doc['url'])}\n\n"
        f"{doc['text'].strip()}\n"
    )


def build_corpus(data=DATA):
    selection = json.loads((data / "selection.json").read_bytes())
    # Never glob the response cache or holdout for corpus inputs.
    guard_holdout(selection)
    docs = selection.pop("documents")
    if (selection["docket"] != DOCKET or not docs or docs[0]["id"] != PROPOSAL
            or len(docs) != selection["selected"] + 1
            or not selection["selected"] <= selection["checked"] <= selection["listed"]):
        raise ValueError("Invalid selection or missing proposal")

    files = {}
    entries = []
    skipped = {"empty": [], "over_budget": []}
    seen = set()
    chars = 0
    for doc in docs:
        identifier = doc["id"]
        proposal = identifier == PROPOSAL
        kind = "document" if proposal else "comment"
        if (identifier in seen or doc["type"] != kind
                or not (proposal or is_comment_id(identifier))
                or doc["url"] != f"https://www.regulations.gov/{kind}/{identifier}"):
            raise ValueError("Unexpected or duplicate document in selection")
        seen.add(identifier)
        if not doc["text"].strip():
            if proposal:
                raise ValueError("Proposed rule is empty")
            skipped["empty"].append(identifier)
            continue
        text = render(doc)
        if chars + len(text) > MAX_TOKENS * 4:
            if proposal:
                raise ValueError("Proposed rule exceeds token budget")
            skipped["over_budget"].append(identifier)
            continue
        filename = identifier + ".txt"
        files[filename] = text.encode("utf-8")
        chars += len(text)
        entries.append({k: v for k, v in doc.items() if k != "text"} | {
            "file": filename, "chars": len(text), "token_estimate": len(text) / 4,
            "sha256": hashlib.sha256(files[filename]).hexdigest(),
        })

    count = len(entries) - 1
    summary = {
        **selection, "document_count": len(entries), "included_comments": count,
        "coverage_share": count / selection["listed"] if selection["listed"] else 0,
        "chars": chars, "token_estimate": chars / 4,
        "target_tokens": [MIN_TOKENS, MAX_TOKENS],
        "target_status": "below" if chars < MIN_TOKENS * 4 else "within",
        "unreadable_attachments": sum(len(d["unreadable"]) for d in docs),
        "skipped_empty": len(skipped["empty"]),
        "skipped_over_budget": len(skipped["over_budget"]),
    }
    out = data / "corpus"
    manifest = out / "manifest.json"
    previous = set()
    if manifest.exists():
        previous = {entry["file"] for entry in json.loads(manifest.read_bytes())["documents"]}
    stale = [p for p in out.glob("*.txt") if p.name not in files]
    if any(p.name not in previous or not is_comment_id(p.stem) for p in stale):
        raise ValueError("Unexpected text file in corpus directory")
    for name, body in files.items():
        write_file(out / name, body)
    for path in stale:
        path.unlink()
    write_json(manifest, {**summary, "skipped": skipped, "documents": entries})
    return summary


if __name__ == "__main__":
    try:
        print(json.dumps(build_corpus(), indent=2))
    except (ValueError, KeyError, OSError) as exc:
        sys.exit(f"Corpus build failed: {exc}")
