import contextlib
import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from test_detector import BINARY, FIXTURES, GOLDEN, ROOT, run

sys.path.insert(0, str(ROOT / "corpus"))
import gate  # noqa: E402


class Registry(unittest.TestCase):
    def test_gate_and_binary_know_the_same_profiles(self):
        choices = re.search(r"--profile \{([^}]*)\}", run("--help").stdout.decode())[1].split(",")
        self.assertEqual(sorted(choices), sorted(gate.PROFILES))
        for profile in gate.PROFILES:
            with self.subTest(profile):
                proc = run(FIXTURES / "rot.pdf", "--profile", profile, "--json")
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(json.loads(proc.stdout)["profile"], profile)
        self.assertEqual(run(FIXTURES / "rot.pdf", "--profile", "unknown", "--json").returncode, 2)


class SyntheticCorpus(unittest.TestCase):
    """The gate on a corpus of one synthetic book whose ground truth is the reference's verdict on edge.pdf."""

    def setUp(self):
        self.corpus = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.corpus)
        (self.corpus / "pdf" / "any" / "layout").mkdir(parents=True)
        shutil.copy(FIXTURES / "edge.pdf", self.corpus / "pdf" / "any" / "layout" / "book.pdf")
        report = json.loads((GOLDEN / "edge.cpi.json").read_text())
        billable = [page["page"] for page in report["pages"] if page["color"] is not False]
        truth = {"innerwork_pages": report["page_count"], "color_pages": billable, "color_fixups": {}}
        (self.corpus / "groundtruth.json").write_text(json.dumps({report["sha256"]: {
            "isbn": "0000000000001", "batch": "synthetic", "page_count": report["page_count"],
            "profiles": {"cpi": truth, "zeitfracht": truth}}}))

    def gate(self, *args: str, corpus: Path | None = None) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = gate.main([str(BINARY), str(corpus or self.corpus), "--jobs", "2", *args])
        return code, out.getvalue()

    def test_write_puts_a_baseline_per_profile_into_the_corpus_directory(self):
        code, out = self.gate("--write")
        self.assertEqual(code, 0, out)
        self.assertIn("page-errors 0 ", out)
        for profile in gate.PROFILES:
            baseline = json.loads((self.corpus / profile / "baseline.json").read_text())
            self.assertEqual(baseline["fingerprint"], json.loads(run("--identity").stdout)["fingerprint"])
            self.assertEqual(baseline["score"]["all"]["page_errors"], 0)
        code, out = self.gate()
        self.assertEqual(code, 0, out)
        self.assertIn("PASS  baselines unchanged", out)

    def test_a_page_the_baseline_had_right_fails_the_gate(self):
        self.assertEqual(self.gate("--write")[0], 0)
        baseline_path = self.corpus / "cpi" / "baseline.json"
        baseline = json.loads(baseline_path.read_text())
        book = next(iter(baseline["books"].values()))
        book["color_pages"] = [page for page in book["color_pages"] if page != 2]
        baseline_path.write_text(json.dumps(baseline))
        groundtruth = json.loads((self.corpus / "groundtruth.json").read_text())
        entry = next(iter(groundtruth.values()))
        entry["profiles"]["cpi"] = dict(entry["profiles"]["cpi"], color_pages=[
            page for page in entry["profiles"]["cpi"]["color_pages"] if page != 2])
        (self.corpus / "groundtruth.json").write_text(json.dumps(groundtruth))

        code, out = self.gate("--write")

        self.assertEqual(code, 1, out)
        self.assertIn("REGRESSION  cpi 0000000000001 p2", out)
        self.assertEqual(json.loads(baseline_path.read_text()), baseline)

    def test_a_book_missing_from_the_store_is_invalid_input(self):
        shutil.rmtree(self.corpus / "pdf")
        (self.corpus / "pdf").mkdir()
        self.assertEqual(self.gate()[0], 2)

    def test_the_corpus_directory_must_lie_outside_the_repository(self):
        code, out = self.gate("--write", corpus=ROOT / "corpus")
        self.assertEqual(code, 2)
        self.assertIn("inside the repository", out)
