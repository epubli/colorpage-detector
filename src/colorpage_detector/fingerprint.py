"""Release identity (docs/specs/colour-pages.md, "Data shapes" 2). The fingerprint covers every *.py of this package
and the MuPDF version of the loaded binding, not pyproject.toml: the version is bumped after the corpus gate wrote
the baselines for exactly this fingerprint."""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib.metadata import version
from pathlib import Path

import pymupdf.mupdf as mu

PACKAGE_DIR = Path(__file__).parent


@dataclass(frozen=True, slots=True)
class Identity:
    version: str
    fingerprint: str
    mupdf: str


def fingerprint_of(sources: Mapping[str, bytes], mupdf_version: str) -> str:
    """`sources` maps POSIX paths relative to the package directory to file bytes. Each file is framed by its path and
    length, so moving bytes from one file to another changes the hash."""
    digest = hashlib.sha256(b"colorpage-detector fingerprint 1\n")
    for path in sorted(sources):
        data = sources[path]
        digest.update(path.encode() + b"\0" + len(data).to_bytes(8, "big") + data)
    digest.update(b"mupdf\0" + mupdf_version.encode())
    return digest.hexdigest()


def package_sources() -> dict[str, bytes]:
    return {path.relative_to(PACKAGE_DIR).as_posix(): path.read_bytes() for path in PACKAGE_DIR.rglob("*.py")}


@cache
def identity() -> Identity:
    return Identity(version("colorpage-detector"), fingerprint_of(package_sources(), mu.FZ_VERSION), mu.FZ_VERSION)
