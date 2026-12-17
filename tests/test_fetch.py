import json
import tempfile
import time
import unittest
from pathlib import Path

from dissent import DOCKET, write_json
from dissent.download import Client, retry_after
from dissent.fetch import eligible, list_comments, priority

FIXTURES = Path(__file__).parent / "fixtures"


class SelectionTest(unittest.TestCase):
    def setUp(self):
        self.thread = json.loads((FIXTURES / "thread.json").read_bytes())

    def test_strict_length_and_independent_alternatives(self):
        def qualifies(**attributes):
            return eligible({"attributes": attributes})

        self.assertFalse(qualifies(comment="x" * 1500, organization="  ", attachmentCount=0))
        self.assertTrue(qualifies(comment="x" * 1501))
        self.assertTrue(qualifies(comment=None, organization="Organization"))
        self.assertTrue(qualifies(hasAttachments=True))
        self.assertFalse(qualifies(withdrawn=True, organization="Organization"))
        self.assertFalse(qualifies(title="Comment from Test Association"))
        self.assertTrue(eligible(self.thread["details"][-1]["data"]))
        self.assertTrue(eligible({"attributes": {}}, self.thread["details"][-1]["included"]))

    def test_priority_does_not_depend_on_page_order(self):
        rows = self.thread["index"]["data"]
        ordered = sorted(rows, key=priority)
        self.assertEqual(ordered, sorted(reversed(rows), key=priority))
        self.assertEqual([x["id"][-4:] for x in ordered], ["0004", "0005", "0003", "0002"])
        rows[1]["attributes"]["hasAttachments"] = True
        self.assertEqual(min(rows, key=priority)["id"], DOCKET + "-0002")

    def test_retry_after(self):
        self.assertEqual(retry_after("35"), 35)
        self.assertEqual(retry_after("Wed, 21 Oct 2015 07:28:00 GMT"), 0)
        self.assertEqual(retry_after("invalid"), 0)


class PagingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.client = Client(Path(tmp.name), offline=True)
        self.addCleanup(self.client.session.close)

    def save_page(self, number, ids, total, **extra):
        params = {"filter[commentOnId]": "obj", "sort": "lastModifiedDate,documentId",
                  "page[size]": 250, "page[number]": number, **extra}
        rows = [{"id": f"{DOCKET}-{i:04d}", "type": "comments",
                 "attributes": {"lastModifiedDate": "2023-04-04T11:00:00Z"}} for i in ids]
        write_json(self.client.api_path("comments", **params),
                   {"data": rows, "meta": {"totalElements": total}})

    def test_inclusive_5000_window_deduplicates_boundary_in_eastern_time(self):
        for page in range(1, 21):
            start = 2 + (page - 1) * 250
            self.save_page(page, range(start, start + 250), 5001)
        self.save_page(1, [5001, 5002], 2,
                       **{"filter[lastModifiedDate][ge]": "2023-04-04 07:00:00"})
        rows = list_comments(self.client, "obj")
        self.assertEqual(len(rows), 5001)
        self.assertEqual(len({x["id"] for x in rows}), 5001)

    def test_index_cannot_be_silently_truncated(self):
        self.save_page(1, [2, 3], 3)
        with self.assertRaisesRegex(ValueError, "Incomplete index"):
            list_comments(self.client, "obj")

    def test_offline_miss(self):
        with self.assertRaisesRegex(RuntimeError, "Offline cache miss"):
            list_comments(self.client, "obj")

    def test_demo_quotas_survive_restart_but_allow_cache_hits(self):
        self.client.key = "DEMO_KEY"
        self.save_page(1, [2], 1)
        now = time.time()
        for times in ([now] * 30, [now - 7200] * 50):
            write_json(self.client.raw / "demo-requests.json", times)
            with self.assertRaisesRegex(RuntimeError, "quota"):
                self.client._pace()
            self.assertEqual(len(list_comments(self.client, "obj")), 1)
