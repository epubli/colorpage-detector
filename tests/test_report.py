"""Report version 1 against the real CLI, the console script the document service runs."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pymupdf

from colorpage_detector.detect import PaintObserver, scan_pdf
from colorpage_detector.fingerprint import identity

CLI = Path(sys.executable).parent / "colorpage-detector"
GRAY = b"0.5 g 20 20 50 50 re f"
RED = b"1 0 0 rg 20 20 50 50 re f"


def pdf_bytes(*contents: bytes, **save_options) -> bytes:
    """One 200x200 page per content stream."""
    doc = pymupdf.open()
    for content in contents:
        page = doc.new_page(width=200, height=200)
        xref = doc.get_new_xref()
        doc.update_object(xref, "<< >>")
        doc.update_stream(xref, content)
        doc.xref_set_key(page.xref, "Contents", f"{xref} 0 R")
    return doc.tobytes(**save_options)


def write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def run(*args) -> subprocess.CompletedProcess:
    return subprocess.run([CLI, *map(str, args)], capture_output=True, text=True)


def report(path: Path, profile: str = "cpi") -> dict:
    result = run(path, "--json", "--profile", profile)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_contract(tmp_path):
    path = write(tmp_path / "book.pdf", pdf_bytes(GRAY, RED))

    result = run(path, "--json", "--profile", "zeitfracht")

    assert result.returncode == 0
    assert result.stdout.count("\n") == 1
    out = json.loads(result.stdout)
    assert list(out) == ["report_version", "detector", "version", "fingerprint", "profile", "sha256", "page_count",
                         "pages"]
    assert out["report_version"] == 1
    assert out["detector"] == "colorpage-detector"
    assert out["version"] == "1.0.0"
    assert out["fingerprint"] == identity().fingerprint
    assert out["profile"] == "zeitfracht"
    assert out["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert out["page_count"] == 2
    assert out["pages"] == [
        {"page": 1, "color": False, "sources": [], "reasons": []},
        {"page": 2, "color": True, "sources": ["vector"], "reasons": [
            {"kind": "vector", "colorspace": "DeviceRGB", "bbox": [20.0, 20.0, 70.0, 70.0], "detail": "fill",
             "color": [1.0, 0.0, 0.0]}]},
    ]


def test_alias_reports_its_own_name_with_the_verdicts_of_its_target(tmp_path):
    path = write(tmp_path / "book.pdf", pdf_bytes(GRAY, RED))

    alias = report(path, "amazon-pod")

    assert alias["profile"] == "amazon-pod"
    assert alias["pages"] == report(path, "cpi")["pages"]


def test_unknown_profile_is_a_usage_error(tmp_path):
    result = run(write(tmp_path / "book.pdf", pdf_bytes(GRAY)), "--json", "--profile", "knv")

    assert (result.returncode, result.stdout) == (2, "")
    for name in ("cpi", "zeitfracht", "amazon-pod", "elanders"):
        assert name in result.stderr


def test_profile_is_required(tmp_path):
    result = run(write(tmp_path / "book.pdf", pdf_bytes(GRAY)), "--json")

    assert (result.returncode, result.stdout) == (2, "")
    assert "--profile" in result.stderr


def test_pdf_is_required():
    result = run("--json", "--profile", "cpi")

    assert (result.returncode, result.stdout) == (2, "")
    assert "pdf" in result.stderr


def test_identity_is_the_head_of_every_report(tmp_path):
    head = report(write(tmp_path / "book.pdf", pdf_bytes(GRAY)))

    result = run("--identity")

    assert result.returncode == 0
    assert result.stdout.count("\n") == 1
    out = json.loads(result.stdout)
    assert list(out) == ["detector", "version", "fingerprint"]
    assert out == {key: head[key] for key in ("detector", "version", "fingerprint")}
    assert (out["version"], out["fingerprint"]) == (identity().version, identity().fingerprint)


def test_identity_judges_no_file(tmp_path):
    path = write(tmp_path / "book.pdf", pdf_bytes(GRAY))

    for args in ((path, "--identity"), ("--identity", "--profile", "cpi"), ("--identity", "--json"),
                 ("--identity", "--trace")):
        result = run(*args)

        assert (result.returncode, result.stdout) == (2, ""), args
        assert "--identity takes no pdf" in result.stderr


def test_not_a_pdf_fails_the_whole_file(tmp_path):
    result = run(write(tmp_path / "hello.pdf", b"hello"), "--json", "--profile", "cpi")

    assert (result.returncode, result.stdout) == (1, "")
    assert "hello.pdf" in result.stderr


def test_encrypted_pdf_fails_the_whole_file(tmp_path):
    data = pdf_bytes(GRAY, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")

    result = run(write(tmp_path / "locked.pdf", data), "--json", "--profile", "cpi")

    assert (result.returncode, result.stdout) == (1, "")
    assert "encrypted PDF" in result.stderr


def test_pdf_without_pages_fails_the_whole_file(tmp_path):
    data = (b"%PDF-1.4\n1 0 obj <</Type /Catalog /Pages 2 0 R>> endobj\n"
            b"2 0 obj <</Type /Pages /Kids [] /Count 0>> endobj\ntrailer <</Root 1 0 R>>\n%%EOF\n")

    result = run(write(tmp_path / "empty.pdf", data), "--json", "--profile", "cpi")

    assert (result.returncode, result.stdout) == (1, "")
    assert "no pages" in result.stderr


def test_missing_file_fails_the_whole_file(tmp_path):
    result = run(tmp_path / "nope.pdf", "--json", "--profile", "cpi")

    assert (result.returncode, result.stdout) == (1, "")
    assert "nope.pdf" in result.stderr


def test_interpreter_error_without_colour_is_undetermined(tmp_path):
    path = write(tmp_path / "broken.pdf", pdf_bytes(b"0 g q 50 0 0 50 20 20 cm /Nope Do Q", GRAY))

    pages = report(path)["pages"]

    assert pages == [
        {"page": 1, "color": None, "sources": [], "reasons": [],
         "error": "mupdf: 1 interpreter error(s), no colour seen"},
        {"page": 2, "color": False, "sources": [], "reasons": []},
    ]


def test_colour_wins_over_an_interpreter_error(tmp_path):
    path = write(tmp_path / "broken.pdf", pdf_bytes(RED + b" q /Nope Do Q"))

    page = report(path)["pages"][0]

    assert (page["color"], page["sources"], "error" in page) == (True, ["vector"], False)


def test_raising_page_is_undetermined_and_the_next_page_is_still_scanned(monkeypatch):
    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(PaintObserver, "fill_path", fail)

    pages = scan_pdf(pdf_bytes(GRAY, b""))

    assert pages[0] == {"page": 1, "color": None, "sources": [], "reasons": [],
                        "error": "FzErrorGeneric: code=1: Director error: <class 'RuntimeError'>: boom"}
    assert pages[1] == {"page": 2, "color": False, "sources": [], "reasons": []}


def test_summary_without_json(tmp_path):
    path = write(tmp_path / "book.pdf", pdf_bytes(GRAY, RED, b"0 g q 50 0 0 50 20 20 cm /Nope Do Q"))

    result = run(path, "--profile", "cpi")

    assert result.returncode == 0
    assert result.stdout.splitlines() == [
        f"{path}: 1 colour pages of 3",
        "pages: 2",
        "undetermined: 3",
        "  p2    vector               first: vector DeviceRGB 1 0 0 'fill'",
        "  p3    undetermined: mupdf: 1 interpreter error(s), no colour seen",
    ]
