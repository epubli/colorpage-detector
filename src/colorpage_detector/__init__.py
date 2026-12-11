"""Count and classify the colour pages of a PDF the way CPI's PitStop ColorPageCount check does.

Exit 0: the report on stdout, report version 1 with --json; with --identity only the release. Exit 1: the file cannot
be judged, the reason on stderr, nothing on stdout. Exit 2: usage error."""

import argparse
import json
import sys
from pathlib import Path

import pymupdf

from colorpage_detector.detect import UnreadablePdf
from colorpage_detector.profiles import PROFILES
from colorpage_detector.report import build_report, release


def page_ranges(pages: list[int]) -> str:
    """[1, 2, 3, 5] -> '1-3, 5'."""
    ranges: list[str] = []
    start = prev = None
    for page in pages + [None]:
        if start is not None and page == prev + 1:
            prev = page
            continue
        if start is not None:
            ranges.append(str(start) if start == prev else f"{start}-{prev}")
        start = prev = page
    return ", ".join(ranges)


def describe(reason: dict) -> str:
    color = " ".join(f"{v:g}" for v in reason.get("color", []))
    return " ".join(part for part in (reason["kind"], reason["colorspace"], color, repr(reason["detail"])) if part)


def main() -> None:
    parser = argparse.ArgumentParser(prog="colorpage-detector", description=__doc__.splitlines()[0])
    parser.add_argument("pdf", type=Path, nargs="?")
    parser.add_argument("--profile", choices=PROFILES, help="required: recipient whose colour rules apply")
    parser.add_argument("--json", action="store_true", help="machine-readable report, version 1")
    parser.add_argument("--trace", action="store_true", help="print every non-neutral paint call to stderr")
    parser.add_argument("--identity", action="store_true",
                        help="print detector, version and fingerprint as one JSON line and judge no file")
    args = parser.parse_args()
    if args.identity:
        if args.pdf or args.profile or args.json or args.trace:
            parser.error("--identity takes no pdf, --profile, --json or --trace")
        sys.stdout.write(json.dumps(release(), separators=(",", ":")) + "\n")
        return
    if args.pdf is None or args.profile is None:
        parser.error("the following arguments are required: pdf, --profile")

    # PyMuPDF prints MuPDF's warnings and interpreter errors to stdout by default; stdout carries only the report.
    pymupdf.set_messages(stream=sys.stderr)
    try:
        report = build_report(args.pdf.read_bytes(), PROFILES[args.profile], args.trace)
    except (OSError, UnreadablePdf) as exc:
        print(f"colorpage-detector: {args.pdf}: {exc}", file=sys.stderr)
        sys.exit(1)
    if args.json:
        sys.stdout.write(json.dumps(report, separators=(",", ":")) + "\n")
        return

    pages = report["pages"]
    color = [p for p in pages if p["color"]]
    undetermined = [p for p in pages if p["color"] is None]
    print(f"{args.pdf}: {len(color)} colour pages of {len(pages)}")
    if color:
        print(f"pages: {page_ranges([p['page'] for p in color])}")
    if undetermined:
        print(f"undetermined: {page_ranges([p['page'] for p in undetermined])}")
    for p in color:
        print(f"  p{p['page']:<4} {'+'.join(p['sources']):<20} first: {describe(p['reasons'][0])}")
    for p in undetermined:
        print(f"  p{p['page']:<4} undetermined: {p['error']}")
