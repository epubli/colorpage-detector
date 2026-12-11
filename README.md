# colorpage-detector

Counts the colour pages of a PDF the way CPI's PitStop ColorPageCount check does. MuPDF interprets each page and a
custom device judges every painting call. Design and rules: `docs/specs/colour-pages.md` (AD-5985).

```sh
colorpage-detector book.pdf --profile cpi --json
```

## Command line

| Argument | Meaning |
|---|---|
| `<pdf>` | the file to judge; required unless `--identity` |
| `--profile <name>` | required unless `--identity`: `cpi`, `zeitfracht`, `amazon-pod` or `elanders` (registry in `profiles.py`) |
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
| `version` | package semver `X.Y.Z` from `pyproject.toml`, for humans |
| `fingerprint` | 64 lowercase hex: sha256 over every `*.py` of `src/colorpage_detector/` and the MuPDF version of the loaded binding. The cache key for a result. |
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

## Development

Commands, the corpus gate and how to ship a detector version: `CLAUDE.md`.
