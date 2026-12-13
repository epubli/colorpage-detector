# colorpage-detector

Counts the colour pages of a PDF the way CPI's PitStop ColorPageCount check does. MuPDF interprets each page and a
custom device judges every painting call. The detector is one static Linux x86_64 binary built from `src/detect.c`
and MuPDF 1.28.2.

```sh
colorpage-detector book.pdf --profile cpi --json
```

`src/detect.c` is a C port of the Python reference detector of AD-5985. The reference is in the first commit of this
repository. The port gave the reference's output on every file of the corpus gate and on the golden files below, and
since then the rules change only in `src/detect.c`.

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
python3 -m unittest discover -s tests -v
```

The tests need only python3 and the built binary; `COLORPAGE_DETECTOR=<path>` tests another binary. They check:

- the report, the `--trace` output and the human summary against golden files in `tests/golden/`. The golden files are
  the output of the Python reference on `corpus/probes/probes.pdf` and the hand-made PDFs in `tests/fixtures/`, with
  the fingerprint blanked. The binary's output must equal them byte for byte.
- every page of `probes.pdf` against its expected verdict in `corpus/probes/manifest.json`, for every profile.
- the command-line contract above: exit codes, empty stdout on errors, the identity line and its fingerprint.
- that the corpus gate and the binary know the same profiles, and the gate's rules on a synthetic corpus.

GitHub Actions builds the binary and runs the tests on every push (`.github/workflows/ci.yaml`). A tag `vX.Y.Z`
releases the binary (`.github/workflows/release.yaml`) as `colorpage-detector-linux-x86_64` with its sha256 file.

## Corpus gate

The gate runs a binary on every ground-truth book of every profile and on `probes.pdf`:

```sh
python3 corpus/gate.py dist/colorpage-detector <corpus dir>           # writes nothing
python3 corpus/gate.py dist/colorpage-detector <corpus dir> --write   # the same, then rewrites the baselines
```

The corpus is the private repository `epubli/colorpage-detector-corpus`; clone it with Git LFS installed. The books
are customer PDFs, and the ground truth and the baselines name them, so none of it enters this repository or its CI.
The corpus holds:

| Path | Content |
|---|---|
| `groundtruth.json` | the recipients' verdicts, keyed by the sha256 of the content PDF |
| `<profile>/baseline.json` | one per profile, aliases included; written only by `--write` |
| `pdf/` | the customer PDFs in Git LFS, indexed by sha256, so any layout works |

Scoring follows CPI: only pages 1 to `innerwork_pages` count, and an undetermined page counts as colour. Every fourth
ISBN of each batch of a profile, in sorted order, is holdout. `color_fixups` (CPI's "Farbe geändert" items) are
evidence and never scored. An alias (`amazon-pod`, `elanders`) runs under its own name and is scored against the
ground truth of `cpi`.

The gate exits 1 without writing on any page the baseline judged right and the binary judges wrong, on any book the
binary cannot analyse, and on any probe page whose verdict is not exactly the manifest's. Known page errors that stay
wrong do not fail it; read them from the `WRONG` lines and the summary. It exits 2 when a ground-truth book is missing
from the store or the inputs are invalid. A batch of new ground truth that no baseline has measured is recorded once
under `blind`, and only by an unchanged binary.

## Shipping a version

1. Change `src/detect.c`, run `bash build.sh` and the tests.
2. Run the gate with `--write` on the private corpus, then commit and push the baselines in the corpus repository.
3. Bump `VERSION` in `src/detect.c`, rebuild, run the tests, and commit.
4. Tag the commit `vX.Y.Z` and push the tag. The release workflow builds, tests, checks that the tag names the
   binary's version, and attaches `colorpage-detector-linux-x86_64` and its `.sha256` file to the GitHub release.
5. Download the release artifact and check its sha256 against the release notes:
   `sha256sum -c colorpage-detector-linux-x86_64.sha256`, then `chmod +x colorpage-detector-linux-x86_64`.
6. Run the gate on exactly that file: `python3 corpus/gate.py ./colorpage-detector-linux-x86_64 <corpus dir>`. It must
   pass, and `python3 -m unittest discover -s tests` with `COLORPAGE_DETECTOR=./colorpage-detector-linux-x86_64`
   too.
7. Only then pin the release URL and the sha256 in the Dockerfile of epubli 3.5 (`ADD --checksum=sha256:…`).

## License

AGPL-3.0, see `LICENSE`. The binary links MuPDF 1.28.2 statically. MuPDF is © Artifex Software, licensed under
AGPL-3.0, and its source is the tarball https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz (sha256 in
`build.sh` and in the notes of every release).
