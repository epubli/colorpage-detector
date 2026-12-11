"""corpus-gate: usage: gate.py <binary> <corpus dir> [--write] [--jobs N]

Runs the detector binary on every ground-truth book of every registered profile and on probes/probes.pdf, compares the
verdicts with the ground truth and with <corpus dir>/<profile>/baseline.json, and with --write rewrites the baselines
there. An alias runs under its own name and is scored against the ground truth of the profile it names.

The corpus directory is private: groundtruth.json, the baselines, and the store pdf/ of customer PDFs, which is
indexed by sha256, so any layout works. None of it enters this repository or CI.

Exit 0: the gate passed. Exit 1: a book failed, a page regressed, or a probe mismatched; nothing was written.
Exit 2: the inputs are incomplete or invalid."""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parent.parent
PROBES = REPOSITORY / "corpus" / "probes"
PROBES_PDF = PROBES / "probes.pdf"
PROBES_MANIFEST = PROBES / "manifest.json"
TIMEOUT_SECONDS = 120  # the document service's per-call timeout


@dataclass(frozen=True, slots=True)
class Profile:
    name: str
    alias_of: str | None = None

    @property
    def truth(self) -> str:
        """The profile whose ground truth gates this one."""
        return self.alias_of or self.name


# The registry of src/detect.c; tests/test_gate.py checks that both agree.
PROFILES: dict[str, Profile] = {p.name: p for p in (
    Profile("cpi"),
    Profile("zeitfracht"),
    Profile("amazon-pod", alias_of="cpi"),
    Profile("elanders", alias_of="cpi"),
)}


@dataclass(frozen=True, slots=True)
class Identity:
    version: str
    fingerprint: str


class InvalidInput(Exception):
    pass


class Failed(Exception):
    """The CLI gave no usable report on a file."""


@dataclass(frozen=True, slots=True)
class Truth:
    innerwork_pages: int
    color_pages: frozenset[int]


@dataclass(frozen=True, slots=True)
class Book:
    sha256: str
    isbn: str
    batch: str
    page_count: int
    truths: dict[str, Truth]  # by the profile whose recipient reported it


@dataclass(frozen=True, slots=True)
class Verdict:
    """The detector's verdicts on the scored pages of one file; every other scored page is gray."""
    color: frozenset[int]
    undetermined: frozenset[int]

    @property
    def billable(self) -> frozenset[int]:
        return self.color | self.undetermined


@dataclass(frozen=True, slots=True)
class Comparison:
    fp: tuple[int, ...]
    fn: tuple[int, ...]
    regressions: tuple[int, ...]  # right under the baseline, wrong now


def require(condition: object, message: str) -> None:
    if not condition:
        raise InvalidInput(message)


def sha256_file(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def identity(binary: Path) -> Identity:
    proc = subprocess.run([binary, "--identity"], capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
    require(proc.returncode == 0, f"{binary} --identity: exit {proc.returncode}: {proc.stderr.strip()[-300:]}")
    release = json.loads(proc.stdout)
    return Identity(release["version"], release["fingerprint"])


def input_hashes(corpus: Path) -> dict[str, str]:
    """The calibration inputs a baseline was measured against."""
    return {"groundtruth.json": sha256_file(corpus / "groundtruth.json"),
            "probes/manifest.json": sha256_file(PROBES_MANIFEST), "probes/probes.pdf": sha256_file(PROBES_PDF)}


def load_groundtruth(raw: dict) -> dict[str, Book]:
    owners = {profile.truth for profile in PROFILES.values()}
    books = {}
    for sha, entry in raw.items():
        where = f"groundtruth.json {sha[:12]} ({entry['isbn']})"
        require(re.fullmatch(r"[0-9a-f]{64}", sha), f"{where}: the key is not a lowercase sha256")
        require(re.fullmatch(r"[0-9]{13}", entry["isbn"]), f"{where}: the isbn is not 13 digits")
        require(entry["batch"], f"{where}: the batch is empty")
        page_count = entry["page_count"]
        require(page_count >= 1, f"{where}: page_count is below 1")
        require(entry["profiles"], f"{where}: no profile reported on it")
        truths = {}
        for name, truth in entry["profiles"].items():
            require(name in owners, f"{where}: {name} is no registered profile that owns ground truth")
            innerwork = truth["innerwork_pages"]
            require(1 <= innerwork <= page_count, f"{where}: {name} innerwork_pages is outside 1..page_count")
            pages = truth["color_pages"]
            require(pages == sorted(set(pages)) and all(1 <= page <= innerwork for page in pages),
                    f"{where}: {name} color_pages are not strictly increasing within 1..innerwork_pages")
            require(all(1 <= int(page) <= innerwork for page in truth["color_fixups"]),
                    f"{where}: {name} color_fixups name a page outside 1..innerwork_pages")
            truths[name] = Truth(innerwork, frozenset(pages))
        books[sha] = Book(sha, entry["isbn"], entry["batch"], page_count, truths)
    return books


def index_store(root: Path, jobs: int) -> dict[str, Path]:
    paths = sorted(root.rglob("*.pdf"))
    with ThreadPoolExecutor(jobs) as pool:
        digests = list(pool.map(sha256_file, paths))
    index: dict[str, Path] = {}
    for digest, path in zip(digests, paths):
        index.setdefault(digest, path)
    return index


def run_cli(binary: Path, pdf: Path, profile: str, sha256: str, page_count: int, fingerprint: str,
            timeout: float = TIMEOUT_SECONDS) -> list[dict]:
    """The report's pages. Raises Failed unless the CLI reports exactly these bytes, this profile and this code."""
    try:
        proc = subprocess.run([binary, pdf, "--json", "--profile", profile], capture_output=True, text=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Failed(f"timeout after {timeout:g} s") from None
    if proc.returncode != 0:
        raise Failed(f"exit {proc.returncode}: {proc.stderr.strip()[-300:]}")
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise Failed(f"no JSON report: {exc}") from None
    expected = {"report_version": 1, "profile": profile, "sha256": sha256, "page_count": page_count,
                "fingerprint": fingerprint}
    for key, value in expected.items():
        if report.get(key) != value:
            raise Failed(f"{key} is {report.get(key)!r}, expected {value!r}")
    if [page["page"] for page in report["pages"]] != list(range(1, page_count + 1)):
        raise Failed("pages do not run from 1 to page_count")
    return report["pages"]


def verdict(pages: list[dict], scored: int) -> Verdict:
    """Pages 1..`scored` only: CPI counts the innerwork pages, not the trailing pages E4 appends."""
    return Verdict(frozenset(p["page"] for p in pages[:scored] if p["color"] is True),
                   frozenset(p["page"] for p in pages[:scored] if p["color"] is None))


def compare(truth: Truth, now: Verdict, before: Verdict | None) -> Comparison:
    """Undetermined pages are billed as colour, so they count as colour here too."""
    def right(v: Verdict, page: int) -> bool:
        return (page in v.billable) == (page in truth.color_pages)

    return Comparison(
        fp=tuple(sorted(now.billable - truth.color_pages)),
        fn=tuple(sorted(truth.color_pages - now.billable)),
        regressions=() if before is None else tuple(
            page for page in range(1, truth.innerwork_pages + 1) if right(before, page) and not right(now, page)))


def score(truth_profile: str, books: dict[str, Book], outcomes: dict[str, Verdict | None]) -> dict:
    """None: the book failed, so every one of its scored pages is an error."""
    pages = fp = fn = failed = failed_pages = 0
    for sha, outcome in outcomes.items():
        truth = books[sha].truths[truth_profile]
        pages += truth.innerwork_pages
        if outcome is None:
            failed += 1
            failed_pages += truth.innerwork_pages
        else:
            comparison = compare(truth, outcome, None)
            fp += len(comparison.fp)
            fn += len(comparison.fn)
    return {"books": len(outcomes), "failed": failed, "pages": pages, "fp": fp, "fn": fn,
            "failed_pages": failed_pages, "page_errors": fp + fn + failed_pages}


def holdout(books: Iterable[Book], truth_profile: str) -> frozenset[str]:
    """Every fourth ISBN, in sorted order, of each batch. Per batch, so a new batch never moves an earlier book
    between dev and holdout."""
    batches: dict[str, list[Book]] = defaultdict(list)
    for book in books:
        if truth_profile in book.truths:
            batches[book.batch].append(book)
    return frozenset(book.sha256 for batch in batches.values()
                     for i, book in enumerate(sorted(batch, key=lambda b: b.isbn)) if i % 4 == 3)


def scores(truth_profile: str, books: dict[str, Book], outcomes: dict[str, Verdict | None]) -> dict:
    held = holdout(books.values(), truth_profile)
    return {"all": score(truth_profile, books, outcomes),
            "dev": score(truth_profile, books, {sha: o for sha, o in outcomes.items() if sha not in held}),
            "holdout": score(truth_profile, books, {sha: o for sha, o in outcomes.items() if sha in held})}


def new_batches(profile: Profile, books: dict[str, Book], previous: dict | None) -> set[str]:
    """Batches the previous baseline never measured: their first score is the blind result. A first baseline has
    none."""
    if previous is None:
        return set()
    measured = {books[sha].batch for sha in previous["books"] if sha in books}
    return {book.batch for book in books.values() if profile.truth in book.truths} - measured


def pages_json(v: Verdict) -> dict:
    return {"color_pages": sorted(v.color), "undetermined_pages": sorted(v.undetermined)}


def baseline_verdicts(baseline: dict) -> dict[str, Verdict]:
    return {sha: Verdict(frozenset(entry["color_pages"]), frozenset(entry["undetermined_pages"]))
            for sha, entry in baseline["books"].items()}


def state(v: Verdict, page: int) -> str:
    return "undetermined" if page in v.undetermined else "color" if page in v.color else "gray"


def probe_mismatches(manifest: dict, probes: Verdict) -> list[str]:
    """A probe page matches only its exact expected verdict: undetermined matches neither colour nor gray."""
    return [f"p{probe['page']} {probe['id']}  expected {probe['expected']}  now {state(probes, probe['page'])}"
            for probe in manifest["pages"] if state(probes, probe["page"]) != probe["expected"]]


def build_baseline(profile: Profile, release: Identity, inputs: dict[str, str], books: dict[str, Book],
                   verdicts: dict[str, Verdict], probes: Verdict, blind: dict) -> dict:
    return {"profile": profile.name, "truth_profile": profile.truth, "fingerprint": release.fingerprint,
            "inputs": inputs, "score": scores(profile.truth, books, verdicts), "blind": blind,
            "books": {sha: {"isbn": books[sha].isbn, **pages_json(v)} for sha, v in verdicts.items()},
            "probes": pages_json(probes)}


def render(baseline: dict) -> str:
    return json.dumps(baseline, indent=1, sort_keys=True) + "\n"


def baseline_path(corpus: Path, profile: Profile) -> Path:
    return corpus / profile.name / "baseline.json"


def write_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(text)
    os.replace(temporary, path)


def summary_line(label: str, s: dict) -> str:
    done = f"{s['books'] - s['failed']}/{s['books']}"
    return (f"  {label:9}books {done:7}pages {s['pages']:<6}page-errors {s['page_errors']} "
            f"(FP {s['fp']}, FN {s['fn']}, failed-book pages {s['failed_pages']})")


def gate_profile(corpus: Path, profile: Profile, books: dict[str, Book], runs: dict[str, Future], probe_run: Future,
                 manifest: dict, release: Identity, inputs: dict[str, str]) -> tuple[list[str], list[str], dict | None]:
    """Problems that fail the gate, report lines, and the new baseline when every file was analysed."""
    path = baseline_path(corpus, profile)
    previous = json.loads(path.read_text()) if path.exists() else None
    before = {} if previous is None else baseline_verdicts(previous)
    problems, wrong = [], []
    outcomes: dict[str, Verdict | None] = {}
    regressions = 0
    for sha, run in runs.items():
        book, truth = books[sha], books[sha].truths[profile.truth]
        try:
            now = outcomes[sha] = verdict(run.result(), truth.innerwork_pages)
        except Failed as exc:
            outcomes[sha] = None
            problems.append(f"FAILED      {profile.name} {book.isbn}  {exc}")
            continue
        comparison = compare(truth, now, before.get(sha))
        regressions += len(comparison.regressions)
        problems.extend(f"REGRESSION  {profile.name} {book.isbn} p{page}  truth "
                        f"{'color' if page in truth.color_pages else 'gray'}  before {state(before[sha], page)}  "
                        f"now {state(now, page)}" for page in comparison.regressions)
        if comparison.fp or comparison.fn:
            wrong.append(f"  WRONG {book.isbn}  FP {list(comparison.fp)}  FN {list(comparison.fn)}")

    s = scores(profile.truth, books, outcomes)
    lines = [f"{profile.name} (truth {profile.truth})", *(summary_line(label, s[label]) for label in
                                                          ("all", "dev", "holdout"))]
    lines.append(f"  regressions {regressions}" + ("  (no baseline yet)" if previous is None else ""))
    lines += wrong

    blind = {} if previous is None else dict(previous["blind"])
    for batch in sorted(new_batches(profile, books, previous) - set(blind)):
        if release.fingerprint != previous["fingerprint"]:
            problems.append(f"BLIND       {profile.name} batch {batch} is new: gate it with the released detector "
                            f"{previous['fingerprint'][:12]} before changing the code")
        members = {sha: outcome for sha, outcome in outcomes.items() if books[sha].batch == batch}
        blind[batch] = {"fingerprint": release.fingerprint, **score(profile.truth, books, members)}
        lines.append(summary_line(f"blind:{batch}", blind[batch]))

    try:
        probes = verdict(probe_run.result(), len(manifest["pages"]))
    except Failed as exc:
        problems.append(f"FAILED      {profile.name} probes.pdf  {exc}")
        return problems, lines, None
    mismatches = probe_mismatches(manifest, probes)
    problems.extend(f"PROBE       {profile.name} {mismatch}" for mismatch in mismatches)
    lines.append(f"  probes {len(manifest['pages']) - len(mismatches)}/{len(manifest['pages'])} match the manifest")
    if any(outcome is None for outcome in outcomes.values()):
        return problems, lines, None
    return problems, lines, build_baseline(profile, release, inputs, books, outcomes, probes, blind)


def gate(binary: Path, corpus: Path, write: bool, jobs: int) -> int:
    require(not corpus.is_relative_to(REPOSITORY), f"{corpus} is inside the repository; customer data stays outside it")
    release = identity(binary)
    books = load_groundtruth(json.loads((corpus / "groundtruth.json").read_text()))
    manifest = json.loads(PROBES_MANIFEST.read_text())
    inputs = input_hashes(corpus)
    require(inputs["probes/probes.pdf"] == manifest["sha256"], "probes/probes.pdf is not the PDF its manifest describes")
    print(f"{binary}: colorpage-detector {release.version}  fingerprint {release.fingerprint}  "
          f"sha256 {sha256_file(binary)}")

    store = corpus / "pdf"
    index = index_store(store, jobs)
    missing = sorted(book.isbn for book in books.values() if book.sha256 not in index)
    print(f"corpus store {store}: {len(books) - len(missing)} of {len(books)} books found "
          f"({len(index)} PDFs indexed)")
    require(not missing, f"books missing from the store, seed it as README.md describes: {', '.join(missing)}")

    problems, lines, baselines = [], [], {}
    with ThreadPoolExecutor(jobs) as pool:
        def run(pdf: Path, profile: Profile, sha256: str, page_count: int) -> Future:
            return pool.submit(run_cli, binary, pdf, profile.name, sha256, page_count, release.fingerprint)

        submitted = {profile: ({book.sha256: run(index[book.sha256], profile, book.sha256, book.page_count)
                                for book in books.values() if profile.truth in book.truths},
                               run(PROBES_PDF, profile, manifest["sha256"], len(manifest["pages"])))
                     for profile in PROFILES.values()}
        for profile, (runs, probe_run) in submitted.items():
            found, said, baseline = gate_profile(corpus, profile, books, runs, probe_run, manifest, release, inputs)
            problems += found
            lines += said
            if baseline is not None:
                baselines[profile] = baseline

    print()
    print("\n".join(problems + lines))
    if problems:
        print(f"FAIL  {len(problems)} problem(s); baselines unchanged")
        return 1
    if not write:
        print("PASS  baselines unchanged; --write rewrites them")
        return 0
    for profile, baseline in baselines.items():
        write_atomically(baseline_path(corpus, profile), render(baseline))
    print("PASS  wrote " + ", ".join(str(baseline_path(corpus, p)) for p in baselines))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="corpus-gate", description="Gates a detector binary on a private corpus.")
    parser.add_argument("binary", type=Path, help="the detector binary, e.g. dist/colorpage-detector")
    parser.add_argument("corpus", type=Path, help="the private corpus directory")
    parser.add_argument("--write", action="store_true", help="rewrite every baseline when the gate passes")
    parser.add_argument("--jobs", type=int, default=os.cpu_count(), help="parallel CLI processes")
    args = parser.parse_args(argv)
    try:
        return gate(args.binary.resolve(), args.corpus.resolve(), args.write, args.jobs)
    except InvalidInput as exc:
        print(f"INVALID  {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
