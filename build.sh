#!/usr/bin/env bash
# Rebuilds dist/colorpage-detector from scratch: MuPDF 1.28.2 from the official source tarball, built static with the
# make flags PyMuPDF 1.28.2 uses, and src/detect.c linked against it, all inside the builder image of Dockerfile.build.
# KEEP_MUPDF=1 reuses build/mupdf from an earlier run (for development only).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cd "$here"

MUPDF_URL=https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz
MUPDF_SHA256=44075a84e329db55b9bef5f342a70fd26d69e48ad1d33cb89d9664581c641156
tarball=.cache/mupdf-1.28.2-source.tar.gz
mkdir -p .cache
if ! echo "$MUPDF_SHA256  $tarball" | sha256sum -c --status 2>/dev/null; then
    curl -fsSL -o "$tarball" "$MUPDF_URL"
    echo "$MUPDF_SHA256  $tarball" | sha256sum -c --status
fi

fingerprint=$(python3 fingerprint.py src 1.28.2)

rm -rf dist
[ "${KEEP_MUPDF:-0}" = 1 ] || rm -rf build
mkdir -p build dist

# Cached as an image because apt is the slow part.
docker build -q -t colorpage-detector-builder - <Dockerfile.build >/dev/null
docker run --rm -v "$here:/w" -w /w -e FINGERPRINT="$fingerprint" --user "$(id -u):$(id -g)" \
    colorpage-detector-builder bash -euo pipefail -c '
if [ ! -f build/mupdf/build/release/libmupdf.a ]; then
    rm -rf build/mupdf && mkdir -p build/mupdf
    tar xzf .cache/mupdf-1.28.2-source.tar.gz -C build/mupdf --strip-components=1
    # PyMuPDF 1.28.2 setup.py build_mupdf_unix() + mupdf scripts/wrap/__main__.py _get_m_command(), minus shared=yes
    # and -Bsymbolic, which only apply to a shared library.
    make -C build/mupdf -j8 XCFLAGS=-DTOFU_CJK_EXT XCXXFLAGS=-DTOFU_CJK_EXT \
        HAVE_GLUT=no HAVE_PTHREAD=yes barcode=yes build=release HAVE_LEPTONICA=yes HAVE_TESSERACT=yes \
        OUT=build/release libs >build/mupdf-make.log 2>&1 || { tail -50 build/mupdf-make.log; exit 1; }
fi
g++ -x c -std=gnu11 -O2 -ffp-contract=off -Wall -Wextra -Wno-unused-parameter \
    -DFINGERPRINT="\"$FINGERPRINT\"" -Ibuild/mupdf/include src/detect.c -x none \
    -static -Wl,--gc-sections -o dist/colorpage-detector \
    build/mupdf/build/release/libmupdf.a build/mupdf/build/release/libmupdf-third.a -lm -lpthread
strip dist/colorpage-detector
'
ls -l dist
