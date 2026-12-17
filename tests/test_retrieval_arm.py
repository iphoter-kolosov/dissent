import io
import json
import math
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tools.retrieval_arm import PASSAGE_WORDS, main, select_passages, split_passages, write_selection


class RetrievalArmTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.corpus = self.root / "data/corpus"
        self.corpus.mkdir(parents=True)
        self.out = self.root / "runs/retrieval"
        self.out.parent.mkdir()
        self.question = "the alpha-42"
        (self.root / "runs/q1.txt").write_text(self.question, encoding="utf-8")

    def write_source(self, name, text):
        (self.corpus / name).write_text(text, encoding="utf-8")

    def dry_run(self):
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            main([], root=self.root)
        rows = json.loads((self.out / "selection.json").read_text(encoding="utf-8"))
        files = {
            path.name: path.read_text(encoding="utf-8")
            for path in (self.out / "passages").iterdir()
        }
        return rows, files, stdout.getvalue()

    def test_split_preserves_header_and_quotes_without_overlap(self):
        self.assertEqual(PASSAGE_WORDS, 400)
        first = "a-b the " * 199 + "left\nend"
        second = "right  é\tlast"
        text = f"ID: 42\n\n{first}\n{second}\n"
        self.assertEqual(list(split_passages(text)), [f"ID: 42\n{first}", f"ID: 42\n{second}"])
        self.assertEqual(list(split_passages("header only\n")), ["header only"])
        self.assertEqual(list(split_passages("\n  ")), [])

    def test_dry_run_ranks_passages_but_groups_in_source_order(self):
        first = "the " * 397 + "alpha franchise pad"
        second = "ALPHA-42 alpha"
        self.write_source("a.txt", f"the\n{first}\n{second}")
        self.write_source("b.txt", "the\nFRANCHISE! — é")
        self.write_source("c.txt", "the")
        self.write_source("manifest.json", "franchise alpha 42")

        rows, files, summary = self.dry_run()
        self.assertEqual(
            [(r["file"], r["passage_index"]) for r in rows],
            [("a.txt", 1), ("b.txt", 0), ("a.txt", 0), ("c.txt", 0)],
        )
        self.assertEqual(rows[0], {
            "file": "a.txt",
            "passage_index": 1,
            "score": 1.0,
            "tokens": len("the\n" + second) / 3.5,
        })
        self.assertEqual(rows[1]["score"], 1.0)
        # The two franchise hits have lengths 1 and 3, with mean 7/4 across four passages.
        norm_b = 1.5 * (0.25 + 0.75 * 1 / 1.75)
        norm_a = 1.5 * (0.25 + 0.75 * 3 / 1.75)
        self.assertAlmostEqual(rows[2]["score"], (1 + norm_b) / (1 + norm_a))
        self.assertEqual(rows[3]["score"], 0.0)
        self.assertEqual(files, {
            "a.txt": f"the\n{first}\n[...]\nthe\n{second}",
            "b.txt": "the\nFRANCHISE! — é",
            "c.txt": "the",
        })
        tokens = sum(map(len, files.values())) / 3.5
        self.assertAlmostEqual(sum(r["tokens"] for r in rows), tokens)
        self.assertEqual(
            summary,
            f"{self.out / 'selection.json'}: 4 passages, 3 source files, ~{tokens:.0f}/120000 tokens\n",
        )

    def test_question_weights_repeated_and_rare_terms_per_passage(self):
        self.write_source("a.txt", "the\n" + "the " * 397 + "alpha extra pad ALPHA-42 alpha")
        self.write_source("b.txt", "the\nother")
        self.write_source("c.txt", "the")
        rows, _ = select_passages(self.corpus, self.question)
        # "alpha" occurs in two passages of one file and "42" in just one passage.
        norm = 1.5 * (0.25 + 0.75 * 3 / 1.75)
        first = math.log(2) / (1 + norm)
        second = math.log(2) * 2 / (2 + norm) + math.log(10 / 3) / (1 + norm)
        self.assertEqual([r["passage_index"] for r in rows[:2]], [1, 0])
        self.assertAlmostEqual(rows[1]["score"], first / second)

    def test_budget_keeps_ranked_prefix_including_headers_and_separator(self):
        first = "H\n" + "x " * 399 + "alpha"
        second = "H\nALPHA 42 pad"
        self.write_source("a.txt", first + "\nALPHA 42 pad")
        self.write_source("tiny.txt", "the")
        # The second passage costs 4 tokens. Adding the first and separator costs 232.
        expected = {0: {}, 1: {"a.txt": second}, 2: {"a.txt": first + "\n[...]\n" + second}}
        for budget, indices in [(236, [1, 0]), (235, [1]), (5, [1]), (4, [1]), (3, [])]:
            with self.subTest(budget=budget):
                rows, files = select_passages(self.corpus, self.question, budget)
                self.assertEqual(
                    [(r["file"], r["passage_index"]) for r in rows],
                    [("a.txt", i) for i in indices],
                )
                self.assertEqual(files, expected[len(indices)])
                self.assertLessEqual(sum(r["tokens"] for r in rows), budget)

    def test_reader_gets_one_excerpt_file_without_the_unselected_middle(self):
        first = "word " * 399 + "alpha"
        middle = "skip " * 400
        last = "alpha 42"
        self.write_source("source.txt", f"ID\n{first}\n{middle}\n{last}")
        rows, excerpts = select_passages(self.corpus, self.question, budget=600)
        paths = write_selection(self.out / "selection.json", rows, excerpts)
        path = self.out / "passages/source.txt"
        self.assertEqual(paths, [str(path.resolve())])
        self.assertEqual([r["passage_index"] for r in rows], [2, 0])
        self.assertEqual(path.read_text(encoding="utf-8"), f"ID\n{first}\n[...]\nID\n{last}")

    def test_tied_header_hits_use_filename_then_index(self):
        self.write_source("z.txt", "alpha\n" + "word " * 400)
        self.write_source("a.txt", "alpha\n" + "word " * 800)
        rows, _, _ = self.dry_run()
        self.assertEqual(
            [(r["file"], r["passage_index"]) for r in rows],
            [("a.txt", 0), ("a.txt", 1), ("z.txt", 0)],
        )
        self.assertEqual([r["score"] for r in rows], [1.0, 1.0, 1.0])

    def test_rerun_removes_only_previous_excerpts(self):
        self.write_source("a.txt", "ID\nalpha")
        self.dry_run()
        (self.out / "passages/notes.txt").write_text("keep", encoding="utf-8")
        self.write_source("a.txt", "")
        rows, files, summary = self.dry_run()
        self.assertEqual((rows, files), ([], {"notes.txt": "keep"}))
        self.assertIn("0 passages, 0 source files, ~0/120000 tokens", summary)
