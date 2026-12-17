"""List the whole proposal thread, select substantive comments and extract text."""

import argparse
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from contextlib import closing
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile
from zoneinfo import ZoneInfo

from . import (DATA, DOCKET, FINAL, FINAL_MARKER, PROPOSAL, guard_holdout,
               is_comment_id, write_file, write_json)
from .download import Client, FINAL_PDF, MissingFile

PAGE_SIZE = 250
PAGES_PER_WINDOW = 20
PROPOSAL_PDF = "https://www.govinfo.gov/content/pkg/FR-2023-01-19/pdf/2023-00414.pdf"
ATTACHMENT_FIELDS = ("hasAttachments", "hasAttachment", "attachmentCount", "attachments")


def list_comments(client, object_id):
    """Continue past v4's 5,000-result window using inclusive US Eastern cursors."""
    params = {"filter[commentOnId]": object_id, "sort": "lastModifiedDate,documentId",
              "page[size]": PAGE_SIZE}
    comments = {}
    total = None
    while True:
        before = len(comments)
        for page in range(1, PAGES_PER_WINDOW + 1):
            params["page[number]"] = page
            result = client.api("comments", **params)
            if total is None:
                total = int(result["meta"]["totalElements"])
            rows = result["data"]
            for row in rows:
                if not is_comment_id(row["id"]) or row["type"] != "comments":
                    raise ValueError("Unexpected item in comment index")
                comments[row["id"]] = row
            if len(comments) == total:
                return list(comments.values())
            if len(rows) < PAGE_SIZE or len(comments) > total:
                raise ValueError(f"Incomplete index: {len(comments)} unique IDs, expected {total}")
        if len(comments) == before:
            raise ValueError("Pagination stalled. Refusing to select from an incomplete index.")
        stamp = rows[-1]["attributes"]["lastModifiedDate"]
        eastern = datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(
            ZoneInfo("America/New_York"))
        params["filter[lastModifiedDate][ge]"] = eastern.strftime("%Y-%m-%d %H:%M:%S")
        print(f"Indexed {len(comments)}/{total} comments", file=sys.stderr)


def signals(row, included=()):
    attrs = row["attributes"]
    relations = row.get("relationships")
    relation = relations.get("attachments") if isinstance(relations, dict) else None
    attached = bool(any(item["type"] == "attachments" for item in included or ())
                    or (relation and relation.get("data")) or attrs.get("attachments")
                    or attrs.get("hasAttachments") or attrs.get("hasAttachment")
                    or int(attrs.get("attachmentCount") or 0) > 0)
    org = bool((attrs.get("organization") or "").strip())
    length = len((attrs.get("comment") or "").strip())
    return attached, org, length


def eligible(row, included=()):
    attached, org, length = signals(row, included)
    return not row["attributes"].get("withdrawn") and (attached or org or length > 1500)


def priority(row):
    """Order sparse index rows reproducibly. A title hint never qualifies a comment."""
    attached, org, length = signals(row)
    title = row["attributes"].get("title") or ""
    hint = bool(re.search(r"\b(association|society|institute|council|inc|llc|union|"
                          r"foundation|coalition|chamber|university|federation|center)\b",
                          title, re.I))
    return (-attached, -org, -length, -hint, -int(row["id"].split("-")[-1]), row["id"])


def extract(path):
    if path.suffix == ".pdf":
        result = subprocess.run(["pdftotext", "-enc", "UTF-8", "-nopgbrk", str(path), "-"],
                                check=True, capture_output=True, timeout=120)
        return result.stdout.decode("utf-8").strip()
    # Read WordprocessingML in document order, including runs inside tables.
    tokens = []
    breaks = {"tab": "\t", "br": "\n", "cr": "\n", "p": "\n"}
    with ZipFile(path) as archive, archive.open("word/document.xml") as source:
        for _, node in ET.iterparse(source):
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "t":
                tokens.append(node.text or "")
            elif tag in breaks:
                tokens.append(breaks[tag])
            node.clear()
    return "".join(tokens).strip()


def formats(attrs):
    """Pick only supported representations of a single attachment."""
    files = []
    for item in attrs.get("fileFormats") or []:
        url = item.get("fileUrl")
        if not url:
            continue
        fmt = (item.get("format") or Path(urlsplit(url).path).suffix).lower().lstrip(".")
        if fmt in ("pdf", "docx"):
            guard_holdout(url)
            files.append((fmt, url))
    return sorted(set(files))


def read_attachment(client, group):
    # Cache all supported formats, but use just one copy of the text.
    files = []
    for fmt, url in group:
        try:
            files.append((client.file(url, fmt), url))
        except MissingFile:
            continue
    for path, url in files:
        try:
            text = extract(path)
        except (subprocess.SubprocessError, BadZipFile, ET.ParseError, KeyError):
            continue
        if text:
            guard_holdout(text)
            return text, url
    return None


def document(client, result):
    row = result["data"]
    attrs = row["attributes"]
    proposal = row["id"] == PROPOSAL
    guard_holdout(result)
    if attrs.get("docketId") != DOCKET or attrs.get("documentType") in ("Rule", "Final Rule"):
        raise ValueError("Unexpected docket or document type")
    if proposal:
        if row["type"] != "documents" or attrs.get("documentType") != "Proposed Rule":
            raise ValueError("Unexpected proposed rule")
        author = "Federal Trade Commission"
    else:
        if (not is_comment_id(row["id"]) or row["type"] != "comments"
                or attrs.get("commentOnDocumentId") not in (None, PROPOSAL)):
            raise ValueError("Unexpected comment")
        author = " ".join((attrs.get(k) or "").strip() for k in ("firstName", "lastName")).strip()

    body = [] if proposal else [(attrs.get("comment") or "").strip()]
    sources = []
    unreadable = []
    if proposal:
        primary = read_attachment(client, formats(attrs))
        if not primary:
            primary = read_attachment(client, [("pdf", PROPOSAL_PDF)])
        if not primary:
            raise ValueError("No readable proposed rule text")
        body.append(primary[0])
        sources.append(primary[1])
    for item in result.get("included") or []:
        if item["type"] != "attachments":
            continue
        attachment = read_attachment(client, formats(item["attributes"]))
        if attachment:
            body.append(attachment[0])
            sources.append(attachment[1])
        else:
            unreadable.append(item["id"])

    kind = "document" if proposal else "comment"
    return {"id": row["id"], "type": kind, "author": author,
            "organization": (attrs.get("organization") or "").strip(),
            "date": attrs["postedDate"][:10],
            "url": f"https://www.regulations.gov/{kind}/{row['id']}",
            "sources": sources, "unreadable": unreadable,
            "text": "\n\n".join(filter(None, body))}


def fetch(limit=800, data=DATA, offline=False):
    if limit < 1:
        raise ValueError("limit must be positive")
    client = Client(data / "raw", offline=offline)
    with closing(client.session):
        return collect(client, limit, data)


def collect(client, limit, data):
    proposal = client.api(f"documents/{PROPOSAL}", include="attachments")
    if proposal["data"]["id"] != PROPOSAL:
        raise ValueError("Unexpected proposal ID")
    documents = [document(client, proposal)]

    final = client.file(FINAL_PDF, "pdf")
    final_text = extract(final)
    if not FINAL_MARKER.search(final_text):
        raise ValueError("Expected Federal Register number missing in holdout PDF")
    write_file(data / "holdout" / f"{FINAL}.pdf", final.read_bytes())
    write_file(data / "holdout" / f"{FINAL}.txt", final_text.encode())

    object_id = proposal["data"]["attributes"]["objectId"]
    if not object_id:
        raise ValueError("Proposal has no objectId")
    rows = list_comments(client, object_id)
    write_json(data / "raw" / "comment-ids.json", sorted(row["id"] for row in rows))
    checked = 0
    for row in sorted(rows, key=priority):
        if len(documents) - 1 == limit:
            break
        attrs = row["attributes"]
        if attrs.get("withdrawn"):
            continue
        if ("comment" in attrs and "organization" in attrs
                and any(k in attrs for k in ATTACHMENT_FIELDS)
                and not eligible(row)):
            continue
        # The v4 index normally lacks all three qualifying fields. Inspect the
        # details in index order until the requested number actually qualify.
        detail = client.api("comments/" + row["id"], include="attachments")
        checked += 1
        if detail["data"]["id"] != row["id"]:
            raise ValueError("Comment ID mismatch")
        if eligible(detail["data"], detail.get("included")):
            documents.append(document(client, detail))
            if len(documents) % 25 == 1:
                print(f"Selected {len(documents)-1}/{limit}, checked {checked}", file=sys.stderr)

    summary = {"docket": DOCKET, "requested": limit, "listed": len(rows),
               "checked": checked, "selected": len(documents) - 1}
    write_json(data / "selection.json", {**summary, "documents": documents})
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-n", "--limit", "--n", type=int, default=800)
    parser.add_argument("--offline", action="store_true", help="use cached responses only")
    args = parser.parse_args()
    try:
        print(json.dumps(fetch(args.limit, offline=args.offline), indent=2))
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError, KeyError, MissingFile) as exc:
        sys.exit(f"Fetch failed: {exc}")


if __name__ == "__main__":
    main()
