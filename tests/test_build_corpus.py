import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from dissent import DOCKET, FINAL, PROPOSAL, write_file, write_json
from dissent.build_corpus import build_corpus
from dissent.download import Client, FINAL_PDF
from dissent.fetch import fetch

FIXTURES = Path(__file__).parent / "fixtures"


def prepare_cache(data):
    thread = json.loads((FIXTURES / "thread.json").read_bytes())
    client = Client(data / "raw", offline=True)
    client.session.close()
    write_json(client.api_path(f"documents/{PROPOSAL}", include="attachments"), thread["proposal"])
    params = {"filter[commentOnId]": "fixture-object", "sort": "lastModifiedDate,documentId",
              "page[size]": 250, "page[number]": 1}
    write_json(client.api_path("comments", **params), thread["index"])
    for item in thread["details"]:
        endpoint = "comments/" + item["data"]["id"]
        write_json(client.api_path(endpoint, include="attachments"), item)

    # Equal-length substitutions preserve the PDF cross-reference offsets.
    pdf = (FIXTURES / "example.pdf").read_bytes()
    write_file(client.file_path(FINAL_PDF, "pdf"), pdf.replace(b"Example PDF", b"2024-09171!"))
    url = thread["proposal"]["data"]["attributes"]["fileFormats"][0]["fileUrl"]
    write_file(client.file_path(url, "pdf"), pdf.replace(b"Example PDF", b"Draft text."))
    for attachment in thread["details"][-1]["included"]:
        for item in attachment["attributes"]["fileFormats"]:
            path = client.file_path(item["fileUrl"], item["format"])
            if item["format"] == "docx":
                with ZipFile(path, "w") as archive:
                    archive.write(FIXTURES / "document.xml", "word/document.xml")
            else:
                write_file(path, pdf)


class CorpusTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.out = self.data / "corpus"
        self.manifest = self.out / "manifest.json"
        prepare_cache(self.data)
        self.result = fetch(2, self.data, offline=True)

    def test_pipeline_header_coverage_and_real_extraction(self):
        self.assertEqual(self.result["checked"], 3)
        self.assertEqual(self.result["selected"], 2)
        summary = build_corpus(self.data)
        manifest = json.loads(self.manifest.read_bytes())
        self.assertEqual(manifest["listed"], 4)
        self.assertEqual(summary["document_count"], 3)
        self.assertEqual(summary["coverage_share"], 0.5)
        self.assertEqual(summary["target_status"], "below")
        self.assertEqual(len(list(self.out.glob("*.txt"))), 3)
        total = 0
        for item in manifest["documents"]:
            content = (self.out / item["file"]).read_bytes()
            text = content.decode()
            self.assertTrue(text.startswith("ID: " + item["id"] + "\n"))
            self.assertEqual(hashlib.sha256(content).hexdigest(), item["sha256"])
            self.assertEqual(len(text) / 4, item["token_estimate"])
            self.assertNotIn(FINAL, text)
            total += len(text)
        self.assertEqual(total / 4, manifest["token_estimate"])
        self.assertNotIn(FINAL, self.manifest.read_text())
        self.assertIn(FINAL, (self.data / "holdout" / f"{FINAL}.txt").read_text())
        self.assertIn("Draft text.", (self.out / f"{PROPOSAL}.txt").read_text())
        org = (self.out / f"{DOCKET}-0004.txt").read_text()
        self.assertIn("Author: Jo Test\nOrganization: Test Association\nDate: 2023-04-04", org)
        self.assertIn("URL: https://www.regulations.gov/comment/FTC-2023-0007-0004", org)
        text = (self.out / f"{DOCKET}-0003.txt").read_text()
        self.assertIn("See attached.\n\nFirst\tpoint\nTable cell", text)
        self.assertEqual(text.count("Example PDF"), 1)

    def test_rebuild_is_identical_and_smaller_runs_remove_stale_files(self):
        build_corpus(self.data)
        expected = self.manifest.read_bytes()
        fetch(2, self.data, offline=True)
        build_corpus(self.data)
        self.assertEqual(expected, self.manifest.read_bytes())
        fetch(1, self.data, offline=True)
        summary = build_corpus(self.data)
        self.assertEqual(summary["coverage_share"], 0.25)
        self.assertFalse((self.out / f"{DOCKET}-0003.txt").exists())

    def test_final_rule_in_body_or_source_rejected_before_writing(self):
        path = self.data / "selection.json"
        for key, value in [("text", "FR Doc. 2024–\n09171"), ("sources", [FINAL_PDF])]:
            with self.subTest(field=key):
                selection = json.loads(path.read_bytes())
                selection["documents"][1][key] = value
                write_json(path, selection)
                with self.assertRaisesRegex(ValueError, "Final rule"):
                    build_corpus(self.data)
                self.assertFalse(self.out.exists())
                fetch(2, self.data, offline=True)

    def test_wrong_holdout_does_not_replace_verified_pdf(self):
        pdf = self.data / "holdout" / f"{FINAL}.pdf"
        verified = pdf.read_bytes()
        write_file(self.data / "raw" / "holdout" / pdf.name, (FIXTURES / "example.pdf").read_bytes())
        with self.assertRaisesRegex(ValueError, "missing in holdout"):
            fetch(2, self.data, offline=True)
        self.assertEqual(pdf.read_bytes(), verified)

    def test_budget_counts_whole_files(self):
        build_corpus(self.data)
        first = json.loads(self.manifest.read_bytes())["documents"][0]
        with patch("dissent.build_corpus.MAX_TOKENS", first["token_estimate"]):
            result = build_corpus(self.data)
        self.assertEqual(result["skipped_over_budget"], 2)
        self.assertEqual(result["coverage_share"], 0)
        self.assertEqual([p.name for p in self.out.glob("*.txt")], [PROPOSAL + ".txt"])

    def test_missing_and_empty_files_are_reported(self):
        client = Client(self.data / "raw", offline=True)
        self.addCleanup(client.session.close)
        entry = client.api_path(f"comments/{DOCKET}-0003", include="attachments")
        detail = json.loads(entry.read_bytes())
        detail["data"]["attributes"]["comment"] = ""
        for attachment in detail["included"]:
            for item in attachment["attributes"]["fileFormats"]:
                url = item["fileUrl"] + "?removed"
                item["fileUrl"] = url
                path = client.file_path(url, item["format"])
                write_file(path.with_suffix(path.suffix + ".missing"), b"HTTP 410")
        write_json(entry, detail)
        fetch(2, self.data, offline=True)
        summary = build_corpus(self.data)
        self.assertEqual(summary["unreadable_attachments"], 2)
        self.assertEqual(summary["skipped_empty"], 1)
        self.assertEqual(summary["coverage_share"], 0.25)
