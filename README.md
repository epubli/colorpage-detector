# colorpage-detector

Counts the colour pages of a PDF the way CPI's PitStop ColorPageCount check does. MuPDF interprets each page and a
custom device judges every painting call. The detector is one static Linux x86_64 binary built from `src/detect.c`
and MuPDF 1.28.2.

```sh
colorpage-detector book.pdf --profile cpi --json
```

`src/detect.c` is a port of the Python reference detector in `src/colorpage_detector/` (AD-5985). The reference stays
in this repository as the oracle until the port has passed the corpus gate on its own.

## Command line

| Argument | Meaning |
|---|---|
| `<pdf>` | the file to judge; required unless `--identity` |
| `--profile <name>` | required unless `--identity`: `cpi`, `zeitfracht`, `amazon-pod` or `elanders` (registry in `src/detect.c`) |
| `--json` | print report version 1 as one JSON line; without it a human summary |
| `--trace` | print every non-neutral paint call to stderr |
| `--identity` | print only the release as one JSON line and judge no file; takes no other argument |

| Exit | stdout | stderr |
|---|---|---|
| 0 | the report, or the identity line | MuPDF warnings, if any |
| 1 | empty | why the file cannot be judged: unreadable, not a PDF, encrypted, no pages |
| 2 | empty | usage error, e.g. a missing or unknown `--profile`, or `--identity` with another argument |

The identity line has exactly the release keys a report starts with, in the same order:

```json
{"detector":"colorpage-detector","version":"1.0.0","fingerprint":"5e1c…"}
```

There is no partial success. A page MuPDF cannot finish is reported, not fatal.

## Report version 1

```json
{"report_version":1,"detector":"colorpage-detector","version":"1.0.0","fingerprint":"5e1c…","profile":"cpi",
 "sha256":"9f2c…","page_count":3,"pages":[
  {"page":1,"color":false,"sources":[],"reasons":[]},
  {"page":2,"color":true,"sources":["image"],"reasons":[{"kind":"image","colorspace":"DeviceRGB","bbox":[20.0,20.0,70.0,70.0],"detail":"80x76"}]},
  {"page":3,"color":null,"sources":[],"reasons":[],"error":"mupdf: 1 interpreter error(s), no colour seen"}]}
```

Keys appear in this order.

| Key | Value |
|---|---|
| `report_version` | `1`. A consumer rejects any other value. |
| `detector` | `"colorpage-detector"` |
| `version` | semver `X.Y.Z`, `VERSION` in `src/detect.c`, for humans |
| `fingerprint` | 64 lowercase hex: sha256 over every file under `src/` and the MuPDF version (`fingerprint.py`). The cache key for a result. |
| `profile` | the `--profile` argument, also for an alias |
| `sha256` | 64 lowercase hex of the file's bytes. The detector reads the file once and opens MuPDF from that buffer, so this is the hash of exactly the bytes judged. |
| `page_count` | integer ≥ 1 |
| `pages` | one entry per page, `pages[i].page == i + 1` |

Each page:

| Key | Value |
|---|---|
| `page` | 1-based page number |
| `color` | `true`, `false`, or `null` (undetermined) |
| `sources` | the kinds of colour paint, a subset of `text`, `vector`, `image`, `shading`; non-empty exactly when `color` is `true` |
| `reasons` | up to 5 colour paint calls: `kind`, `colorspace`, `bbox` (visible area in PDF user space), `detail`, and `color` (raw components) for paint that carries one |
| `error` | present exactly when `color` is `null`; then `sources` and `reasons` are empty |

`null` means the page raised or MuPDF reported interpreter errors on it, and no colour paint was seen. Colour seen
anywhere on a page makes it `true` regardless of errors. Billing counts `null` as colour.

## Build

```sh
bash build.sh
```

The build needs Docker, curl and python3. It downloads the MuPDF 1.28.2 source tarball once into `.cache/` and checks
its sha256, then builds MuPDF and `src/detect.c` in the builder image of `Dockerfile.build` (Debian trixie, pinned by
digest). The result is `dist/colorpage-detector`, a static, stripped binary of about 20 MiB without runtime
dependencies. MuPDF is built with the make flags PyMuPDF 1.28.2 uses, so the binary judges like the reference.

## Tests

```sh
python3 -m unittest tests/test_detector.py -v
```

The tests need only python3 and the built binary; `COLORPAGE_DETECTOR=<path>` tests another binary. They check:

- the report, the `--trace` output and the human summary against golden files in `tests/golden/`. The golden files are
  the output of the Python reference on `corpus/probes/probes.pdf` and the hand-made PDFs in `tests/fixtures/`, with
  the fingerprint blanked. The binary's output must equal them byte for byte.
- every page of `probes.pdf` against its expected verdict in `corpus/probes/manifest.json`, for every profile.
- the command-line contract above: exit codes, empty stdout on errors, the identity line and its fingerprint.

GitHub Actions builds the binary and runs the tests on every push (`.github/workflows/ci.yaml`). A tag `vX.Y.Z`
releases the binary (`.github/workflows/release.yaml`) as `colorpage-detector-linux-x86_64` with its sha256 file.

## License

AGPL-3.0, see `LICENSE`. The binary links MuPDF 1.28.2 statically. MuPDF is © Artifex Software, licensed under
AGPL-3.0, and its source is the tarball https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz (sha256 in
`build.sh` and in the notes of every release).
