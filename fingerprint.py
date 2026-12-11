"""usage: fingerprint.py <src dir> <mupdf version>: the release fingerprint, framed like the reference's
fingerprint.fingerprint_of() but over the port's own sources."""

import hashlib
import sys
from pathlib import Path

src, mupdf_version = Path(sys.argv[1]), sys.argv[2]
digest = hashlib.sha256(b"colorpage-detector fingerprint 1\n")
for path in sorted(p for p in src.rglob("*") if p.is_file()):
    data = path.read_bytes()
    digest.update(path.relative_to(src).as_posix().encode() + b"\0" + len(data).to_bytes(8, "big") + data)
digest.update(b"mupdf\0" + mupdf_version.encode())
print(digest.hexdigest())
