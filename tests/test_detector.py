"""Tests of the built binary: python3 -m unittest discover -s tests. COLORPAGE_DETECTOR names another binary."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "corpus"))
from gate import PROFILES  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
BINARY = Path(os.environ.get("COLORPAGE_DETECTOR", ROOT / "dist" / "colorpage-detector"))
FIXTURES = ROOT / "tests" / "fixtures"
GOLDEN = ROOT / "tests" / "golden"
PROBES_PDF = ROOT / "corpus" / "probes" / "probes.pdf"
PROBES_MANIFEST = ROOT / "corpus" / "probes" / "manifest.json"
FINGERPRINT = re.compile(rb'"fingerprint":"[0-9a-f]{64}"')
GOLDEN_PDFS = {"probes": PROBES_PDF, "edge": FIXTURES / "edge.pdf", "rot": FIXTURES / "rot.pdf"}


def run(*args: object) -> subprocess.CompletedProcess:
    return subprocess.run([BINARY, *map(str, args)], capture_output=True, timeout=60, cwd=ROOT)


def expected_fingerprint() -> str:
    mupdf = re.search(r"mupdf-([0-9.]+)-source\.tar\.gz", (ROOT / "build.sh").read_text())[1]
    return subprocess.run([sys.executable, ROOT / "fingerprint.py", ROOT / "src", mupdf], capture_output=True,
                          text=True, check=True).stdout.strip()


class GoldenReports(unittest.TestCase):
    """The golden files are the Python reference's output (pymupdf 1.28.2) with the fingerprint blanked."""

    def test_report_equals_the_reference_byte_for_byte(self):
        goldens = sorted(GOLDEN.glob("*.json"))
        self.assertEqual(len(goldens), len(GOLDEN_PDFS) * len(PROFILES))
        for golden in goldens:
            name, profile = golden.stem.split(".")
            with self.subTest(golden.name):
                proc = run(GOLDEN_PDFS[name], "--profile", profile, "--json")
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(FINGERPRINT.sub(b'"fingerprint":""', proc.stdout, count=1), golden.read_bytes())

    def test_trace_equals_the_reference(self):
        for golden in sorted(GOLDEN.glob("*.cpi.trace")):
            name = golden.name.split(".")[0]
            with self.subTest(golden.name):
                proc = run(GOLDEN_PDFS[name], "--profile", "cpi", "--json", "--trace")
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stderr, golden.read_bytes())

    def test_human_summary_equals_the_reference(self):
        for golden in sorted(GOLDEN.glob("*.cpi.txt")):
            name = golden.name.split(".")[0]
            with self.subTest(golden.name):
                proc = run(GOLDEN_PDFS[name].relative_to(ROOT), "--profile", "cpi")
                self.assertEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, golden.read_bytes())


class Probes(unittest.TestCase):
    def test_manifest_describes_the_committed_probes_pdf(self):
        manifest = json.loads(PROBES_MANIFEST.read_text())
        self.assertEqual(hashlib.sha256(PROBES_PDF.read_bytes()).hexdigest(), manifest["sha256"])

    def test_every_probe_page_gets_its_expected_verdict(self):
        expected = {p["page"]: p["expected"] for p in json.loads(PROBES_MANIFEST.read_text())["pages"]}
        for profile in PROFILES:
            with self.subTest(profile):
                proc = run(PROBES_PDF, "--profile", profile, "--json")
                self.assertEqual(proc.returncode, 0, proc.stderr)
                pages = json.loads(proc.stdout)["pages"]
                verdicts = {p["page"]: {None: "undetermined", True: "color", False: "gray"}[p["color"]] for p in pages}
                self.assertEqual(verdicts, expected)


class CommandLine(unittest.TestCase):
    """The CLI contract of README.md, "Command line"."""

    def test_identity_is_the_release_of_this_source(self):
        proc = run("--identity")
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.count(b"\n"), 1)
        identity = json.loads(proc.stdout)
        self.assertEqual(list(identity), ["detector", "version", "fingerprint"])
        self.assertEqual(identity["detector"], "colorpage-detector")
        self.assertRegex(identity["version"], r"^[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertEqual(identity["fingerprint"], expected_fingerprint())

    def test_report_starts_with_the_identity(self):
        identity = json.loads(run("--identity").stdout)
        report = json.loads(run(FIXTURES / "rot.pdf", "--profile", "cpi", "--json").stdout)
        self.assertEqual({key: report[key] for key in identity}, identity)

    def test_usage_errors_exit_2_with_empty_stdout(self):
        pdf = FIXTURES / "rot.pdf"
        for args in [(pdf, "--json"), (pdf, "--profile", "unknown", "--json"), (pdf, "--profile"),
                     ("--identity", "--profile", "cpi"), ("--identity", pdf)]:
            with self.subTest(args):
                proc = run(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, b"")
                self.assertNotEqual(proc.stderr, b"")

    def test_a_file_that_cannot_be_judged_exits_1_with_empty_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            not_pdf = Path(tmp) / "not.pdf"
            not_pdf.write_text("This is not a PDF.\n")
            for pdf in (not_pdf, FIXTURES / "encrypted.pdf", Path(tmp) / "missing.pdf"):
                with self.subTest(pdf.name):
                    proc = run(pdf, "--profile", "cpi", "--json")
                    self.assertEqual(proc.returncode, 1)
                    self.assertEqual(proc.stdout, b"")
                    self.assertNotEqual(proc.stderr, b"")


if __name__ == "__main__":
    unittest.main()
