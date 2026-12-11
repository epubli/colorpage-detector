"""CLI report version 1 (docs/specs/colour-pages.md, "Data shapes" 1; contract in the package README.md)."""

import hashlib

from colorpage_detector.detect import scan_pdf
from colorpage_detector.fingerprint import identity
from colorpage_detector.profiles import Profile

REPORT_VERSION = 1


def release() -> dict:
    """The release keys every report starts with, in wire order; alone they are the `--identity` line."""
    current = identity()
    return {"detector": "colorpage-detector", "version": current.version, "fingerprint": current.fingerprint}


def build_report(data: bytes, profile: Profile, trace: bool = False) -> dict:
    """The verdicts on exactly `data`: the bytes that are hashed are the bytes MuPDF opens. Key order is the wire
    order. Raises detect.UnreadablePdf."""
    pages = scan_pdf(data, trace)
    return {"report_version": REPORT_VERSION, **release(), "profile": profile.name,
            "sha256": hashlib.sha256(data).hexdigest(), "page_count": len(pages), "pages": pages}
