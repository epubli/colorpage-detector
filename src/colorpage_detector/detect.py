"""Colour-page detection: MuPDF interprets each page, a custom fz_device judges every painting call.

A page is colour when any painted object uses a non-neutral colour (judged from the colour space and
the raw component values MuPDF hands the device) and paints a non-empty area inside
clip stack ∩ CropBox ∩ TrimBox. Text paints where a glyph has an outline. Whitespace glyphs paint nothing, but
PitStop counts their colour; CPI's pre-check text fix recolours most of them, see `glyph_rects`.
Type 3 glyph procedures are not run: Type 3 text is judged by its fill colour. This is inferred from the corpus,
not documented PitStop behaviour: descending into coloured (d0) glyphs that draw RGB images or set rg colours
adds 83 false positives.
"""

import sys
from dataclasses import dataclass
from enum import IntEnum

import pymupdf.mupdf as mu

Rect = tuple[float, float, float, float]  # x0, y0, x1, y1 in PDF user space, y up
MAX_REASONS = 5


class CsType(IntEnum):
    """enum fz_colorspace_type from mupdf/fitz/color.h (the SWIG module does not export it)."""

    NONE = 0
    GRAY = 1
    RGB = 2
    BGR = 3
    CMYK = 4
    LAB = 5
    INDEXED = 6
    SEPARATION = 7  # Separation and DeviceN


@dataclass(frozen=True, slots=True)
class Reason:
    kind: str  # "text" | "vector" | "image" | "shading"
    colorspace: str
    color: tuple[float, ...] | None  # raw components; None for images and shadings
    bbox: Rect  # visible area: object bound ∩ clip ∩ TrimBox
    detail: str

    def to_json(self) -> dict:
        out = {"kind": self.kind, "colorspace": self.colorspace, "bbox": [round(v, 2) for v in self.bbox],
               "detail": self.detail}
        if self.color is not None:
            out["color"] = [round(v, 4) for v in self.color]
        return out


def rect(r) -> Rect:
    return (r.x0, r.y0, r.x1, r.y1)


def intersect(a: Rect, b: Rect) -> Rect | None:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return (x0, y0, x1, y1) if x0 < x1 and y0 < y1 else None


def is_black_separation(cs) -> bool:
    return all(mu.ll_fz_colorspace_colorant(cs, i) == "Black" for i in range(mu.ll_fz_colorspace_n(cs)))


def is_neutral_color(cs, values: tuple[float, ...]) -> bool:
    """Neutral paint colour: gray family, R=G=B exactly, CMYK with C=M=Y=0, a Black-only separation,
    or an Indexed space over a neutral base."""
    match CsType(mu.ll_fz_colorspace_type(cs)):
        case CsType.GRAY:
            return True
        case CsType.RGB | CsType.BGR:
            return values[0] == values[1] == values[2]
        case CsType.CMYK:
            return values[0] == values[1] == values[2] == 0
        case CsType.SEPARATION:
            return is_black_separation(cs)
        case CsType.INDEXED:
            return is_neutral_space(cs)
        case _:
            return False


def is_neutral_space(cs) -> bool:
    """Neutral colour space for objects carrying their own colours (images, shadings): values are not inspected."""
    match CsType(mu.ll_fz_colorspace_type(cs)):
        case CsType.GRAY:
            return True
        case CsType.SEPARATION:
            return is_black_separation(cs)
        case CsType.INDEXED:
            return is_neutral_space(mu.ll_fz_base_colorspace(cs))
        case _:
            return False


def text_chars(text, limit: int = 24) -> str:
    chars = []
    span = text.head
    while span and len(chars) < limit:
        items = mu.FzTextSpan(span)
        for i in range(min(span.len, limit - len(chars))):
            ucs = items.items(i).ucs
            chars.append(chr(ucs) if 0 < ucs < 0x110000 and not 0xD800 <= ucs < 0xE000 else "?")
        span = span.next
    return "".join(chars)


def glyph_rects(text, ctm, stroke=None):
    """Device-space boxes where text counts as paint.

    A glyph with an outline counts with its bbox. A whitespace glyph has no outline, yet PitStop counts its colour.
    Before counting, CPI's flows run a text fix ("Farbe geändert") that recolours whitespace strings. In both CPI
    corpora it left exactly two kinds coloured: stroked whitespace (the fix rewrites the fill only) and whitespace
    spread along its line by a large TJ offset, e.g. `[( ) -11776 ( )] TJ`. Those count here with their advance box.
    The spread threshold of one em beyond the advance is not pinned by data: fixed strings had no gap, unfixed ones
    had gaps of about ten em.
    """
    span = text.head
    while span:
        font, trm, items = span.font, mu.FzMatrix(span.trm), mu.FzTextSpan(span)
        glyphs = [items.items(i) for i in range(span.len)]
        for i, item in enumerate(glyphs):
            if item.gid < 0:
                continue
            trm.e, trm.f = item.x, item.y
            to_device = mu.ll_fz_concat(trm.internal(), ctm)
            g = mu.ll_fz_bound_glyph(font, item.gid, to_device)
            if g.x0 < g.x1 and g.y0 < g.y1:
                yield rect(g if stroke is None else mu.ll_fz_adjust_rect_for_stroke(g, stroke, ctm))
            elif stroke is not None or spread(glyphs, i, font, span.wmode, trm):
                advance = mu.ll_fz_advance_glyph(font, item.gid, span.wmode)
                box = ((0, advance), (0, 1)) if span.wmode == 0 else ((-0.5, 0.5), (-advance, 0))
                m = to_device
                xs, ys = zip(*((x * m.a + y * m.c + m.e, x * m.b + y * m.d + m.f) for x in box[0] for y in box[1]))
                yield min(xs), min(ys), max(xs), max(ys)
        span = span.next


def spread(glyphs, i: int, font, wmode: int, trm) -> bool:
    """True when glyph i and a neighbour on the same line are more than one em apart beyond the advance.
    Distances are measured along the writing direction of the text matrix, so rotated text behaves like upright."""
    ux, uy = (trm.a, trm.b) if wmode == 0 else (trm.c, trm.d)  # one em along the writing direction
    em = (ux ** 2 + uy ** 2) ** 0.5
    for j in (i - 1, i + 1):
        if not 0 <= j < len(glyphs):
            continue
        dx, dy = glyphs[j].x - glyphs[i].x, glyphs[j].y - glyphs[i].y
        along, across = (dx * ux + dy * uy) / em, (dx * uy - dy * ux) / em
        if abs(across) < 0.01 * em:
            left = glyphs[min(i, j)]
            if abs(along) - mu.ll_fz_advance_glyph(font, left.gid, wmode) * em > em:
                return True
    return False


def components(cs, color_ptr) -> tuple[float, ...]:
    return tuple(mu.floats_getitem(color_ptr, i) for i in range(mu.ll_fz_colorspace_n(cs)))


class PaintObserver(mu.FzDevice2):
    """Receives MuPDF's painting calls for one page and records the visible non-neutral ones."""

    def __init__(self, region: Rect | None, trace: bool = False):
        super().__init__()
        for name in ("fill_path", "stroke_path", "fill_text", "stroke_text", "fill_shade", "fill_image",
                     "fill_image_mask", "clip_path", "clip_stroke_path", "clip_text", "clip_stroke_text",
                     "clip_image_mask", "pop_clip", "begin_mask", "end_mask", "begin_tile", "end_tile"):
            getattr(self, "use_virtual_" + name)()
        self.clips: list[Rect | None] = [region]  # top: area where paint is visible; None = nothing visible
        self.trace = trace
        self.mask_depth = 0  # >0 while MuPDF runs soft-mask content, which paints nothing on the page
        self.tile_depth = 0  # >0 while MuPDF runs one pattern cell; its geometry is cell space
        self.sources: dict[str, None] = {}
        self.reasons: list[Reason] = []

    def push_clip(self, bound: Rect) -> None:
        """Inside a pattern cell, geometry is cell space: keep the tile area."""
        top = self.clips[-1]
        self.clips.append(top if self.tile_depth else top and intersect(top, bound))

    def clip_path(self, ctx, path, even_odd, ctm, scissor):
        self.push_clip(rect(mu.ll_fz_bound_path(path, None, ctm)))

    def clip_stroke_path(self, ctx, path, stroke, ctm, scissor):
        self.push_clip(rect(mu.ll_fz_bound_path(path, stroke, ctm)))

    def clip_text(self, ctx, text, ctm, scissor):
        self.push_clip(rect(mu.ll_fz_bound_text(text, None, ctm)))  # empty for whitespace-only text

    def clip_stroke_text(self, ctx, text, stroke, ctm, scissor):
        self.push_clip(rect(mu.ll_fz_bound_text(text, stroke, ctm)))

    def clip_image_mask(self, ctx, image, ctm, scissor):
        self.push_clip(rect(mu.ll_fz_transform_rect(mu.fz_unit_rect, ctm)))

    def begin_mask(self, ctx, area, luminosity, colorspace, bc, color_params):
        self.push_clip(rect(area))
        self.mask_depth += 1

    def end_mask(self, ctx, fn):
        self.mask_depth -= 1  # the mask stays on the clip stack until its pop_clip

    def pop_clip(self, ctx):
        self.clips.pop()

    def begin_tile(self, ctx, area, view, xstep, ystep, ctm, id, doc_id):
        self.push_clip(rect(mu.ll_fz_transform_rect(area, ctm)))  # area is in pattern space, ctm maps it here
        self.tile_depth += 1
        return 0  # 0 = not cached: MuPDF runs the cell content through this device

    def end_tile(self, ctx):
        self.tile_depth -= 1
        self.clips.pop()

    def visible(self, piece: Rect) -> Rect | None:
        top = self.clips[-1]
        return top if top is None or self.tile_depth else intersect(top, piece)

    def paint(self, kind: str, cs, color_ptr, bound, detail, glyphs=None) -> None:
        """One painting call. color_ptr None: the object carries its own colours (image, shading) and is judged
        by its colour space alone. `bound` (the object's extent), `detail` and `glyphs` (text only: the boxes where
        the text counts, see `glyph_rects`; it replaces the extent) are thunks: neutral paint skips them."""
        if self.mask_depth or (kind in self.sources and len(self.reasons) >= MAX_REASONS):
            return
        color = None if color_ptr is None else components(cs, color_ptr)
        if (is_neutral_space(cs) if color is None else is_neutral_color(cs, color)):
            return
        extent = bound()
        area = self.visible(extent) if glyphs is None else next(filter(None, map(self.visible, glyphs())), None)
        if self.trace:
            print(f"  {'colour' if area else 'invisible'} {kind} {mu.ll_fz_colorspace_name(cs)} {color} "
                  f"{detail()!r} bound {extent} clip {self.clips[-1]}", file=sys.stderr)
        if area is None:
            return
        self.sources[kind] = None
        if len(self.reasons) < MAX_REASONS:
            self.reasons.append(Reason(kind, mu.ll_fz_colorspace_name(cs), color, area, detail()))

    def fill_path(self, ctx, path, even_odd, ctm, cs, color, alpha, color_params):
        self.paint("vector", cs, color, lambda: rect(mu.ll_fz_bound_path(path, None, ctm)), lambda: "fill")

    def stroke_path(self, ctx, path, stroke, ctm, cs, color, alpha, color_params):
        self.paint("vector", cs, color, lambda: rect(mu.ll_fz_bound_path(path, stroke, ctm)),
                   lambda: f"stroke w={stroke.linewidth:g}")

    def fill_image_mask(self, ctx, image, ctm, cs, color, alpha, color_params):
        self.paint("vector", cs, color, lambda: rect(mu.ll_fz_transform_rect(mu.fz_unit_rect, ctm)),
                   lambda: f"stencil mask {image.w}x{image.h}")

    def fill_text(self, ctx, text, ctm, cs, color, alpha, color_params):
        self.paint("text", cs, color, lambda: rect(mu.ll_fz_bound_text(text, None, ctm)),
                   lambda: text_chars(text), lambda: glyph_rects(text, ctm))

    def stroke_text(self, ctx, text, stroke, ctm, cs, color, alpha, color_params):
        self.paint("text", cs, color, lambda: rect(mu.ll_fz_bound_text(text, stroke, ctm)),
                   lambda: text_chars(text), lambda: glyph_rects(text, ctm, stroke))

    def fill_image(self, ctx, image, ctm, alpha, color_params):
        self.paint("image", image.colorspace, None, lambda: rect(mu.ll_fz_transform_rect(mu.fz_unit_rect, ctm)),
                   lambda: f"{image.w}x{image.h}")

    def fill_shade(self, ctx, shade, ctm, alpha, color_params):
        self.paint("shading", shade.colorspace, None, lambda: rect(mu.ll_fz_bound_shade(shade, ctm)),
                   lambda: f"shading type {shade.type}")


class UnreadablePdf(Exception):
    """The file as a whole cannot be judged: not a PDF, encrypted, or without pages."""


def scan_page(doc: mu.FzDocument, index: int, trace: bool = False) -> dict:
    """Colour is monotone: any colour paint the device saw makes the page colour, whatever failed elsewhere on it.
    A page without colour that raised or made MuPDF report interpreter errors is undetermined: `color` None with
    `error` (docs/specs/colour-pages.md, "Error semantics")."""
    cookie = mu.FzCookie()
    device = None
    try:
        page = mu.fz_load_page(doc, index)
        page_ctm = mu.FzMatrix()
        mu.pdf_page_transform(mu.pdf_page_from_fz_page(page), mu.FzRect(), page_ctm)
        to_user = mu.fz_invert_matrix(page_ctm)
        # MuPDF resolves the box defaults (TrimBox -> CropBox -> MediaBox); its boxes are in page space, not user space.
        crop, trim = (rect(mu.fz_transform_rect(mu.fz_bound_page_box(page, box), to_user))
                      for box in (mu.FZ_CROP_BOX, mu.FZ_TRIM_BOX))
        device = PaintObserver(intersect(crop, trim), trace)
        if trace:
            print(f"page {index + 1} region {device.clips[0]}", file=sys.stderr)
        # Device space = PDF user space, so every bound is directly comparable with the TrimBox.
        mu.fz_run_page_contents(page, device, to_user, cookie)
        mu.fz_close_device(device)
    except Exception as exc:
        # An exception raised in a device callback reaches here with its Python traceback appended to the message.
        message = str(exc).partition("\n")[0]
        failure = f"{type(exc).__name__}: {message}"
    else:
        errors = cookie.m_internal.errors
        failure = f"mupdf: {errors} interpreter error(s), no colour seen" if errors else None
    if device is not None and device.sources:
        return {"page": index + 1, "color": True, "sources": list(device.sources),
                "reasons": [r.to_json() for r in device.reasons]}
    if failure:
        return {"page": index + 1, "color": None, "sources": [], "reasons": [], "error": failure}
    return {"page": index + 1, "color": False, "sources": [], "reasons": []}


def scan_pdf(data: bytes, trace: bool = False) -> list[dict]:
    """One verdict per page 1..page count: {"page", "color", "sources", "reasons"} plus "error" when undetermined."""
    try:
        doc = mu.fz_open_document_with_stream(
            "application/pdf", mu.fz_open_buffer(mu.fz_new_buffer_from_copied_data(data)))
        encrypted = mu.fz_needs_password(doc)
        page_count = 0 if encrypted else mu.fz_count_pages(doc)
    except Exception as exc:
        raise UnreadablePdf(f"{type(exc).__name__}: {exc}") from exc
    if encrypted:
        raise UnreadablePdf("encrypted PDF")
    if page_count < 1:
        raise UnreadablePdf("no pages")
    return [scan_page(doc, i, trace) for i in range(page_count)]
