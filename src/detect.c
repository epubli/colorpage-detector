/* colorpage-detector: C port of reference/src/colorpage_detector (detect.py, report.py, __init__.py).
 *
 * MuPDF interprets each page and a derived fz_device judges every painting call. The device overrides exactly the
 * callbacks the reference's PaintObserver enables; the rest stay NULL, as in PyMuPDF's FzDevice2.
 *
 * Python exceptions are behaviour in the reference. A Python exception inside a device callback reaches MuPDF as
 * fz_throw(FZ_ERROR_GENERIC, "Director error: <class '...'>: ...") (mupdf scripts/wrap/swig.py, director:except, and
 * cpp.py, FzDevice2 static callbacks). py_raise() and director_rethrow() reproduce that at the same points.
 */

#include <errno.h>
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "mupdf/fitz.h"
#include "mupdf/pdf.h"

#ifndef FINGERPRINT
#error "FINGERPRINT must be defined at build time"
#endif

#define PROG "colorpage-detector"
#define VERSION "1.0.0"
#define MAX_REASONS 5

/* ---------- small growable buffers ---------- */

static void *xrealloc(void *p, size_t n)
{
	p = realloc(p, n);
	if (!p) { fputs(PROG ": out of memory\n", stderr); exit(1); }
	return p;
}

typedef struct { uint32_t *v; size_t n, cap; } ustr; /* a Python str: code points */

static void us_push(ustr *s, uint32_t c)
{
	if (s->n == s->cap) { s->cap = s->cap ? s->cap * 2 : 32; s->v = xrealloc(s->v, s->cap * sizeof *s->v); }
	s->v[s->n++] = c;
}

static void us_ascii(ustr *s, const char *a)
{
	while (*a) us_push(s, (unsigned char)*a++);
}

/* bytes -> str like Python's bytes.decode("utf-8", "surrogateescape"), which SWIG uses for char*. */
static void us_utf8(ustr *s, const char *p)
{
	const unsigned char *b = (const unsigned char *)p;
	while (*b) {
		uint32_t c = b[0];
		int len = 0;
		uint32_t min = 0;
		if (c < 0x80) len = 1;
		else if (c >= 0xC2 && c <= 0xDF) { len = 2; c &= 0x1F; min = 0x80; }
		else if (c >= 0xE0 && c <= 0xEF) { len = 3; c &= 0x0F; min = 0x800; }
		else if (c >= 0xF0 && c <= 0xF4) { len = 4; c &= 0x07; min = 0x10000; }
		int ok = len > 0;
		for (int i = 1; ok && i < len; i++) {
			if ((b[i] & 0xC0) != 0x80) ok = 0;
			else c = (c << 6) | (b[i] & 0x3F);
		}
		if (ok && len > 1 && (c < min || c > 0x10FFFF || (c >= 0xD800 && c < 0xE000))) ok = 0;
		if (!ok) { us_push(s, 0xDC00 + b[0]); b++; continue; }
		us_push(s, c);
		b += len;
	}
}

typedef struct { char *v; size_t n, cap; } sbuf;

static void sb_putn(sbuf *s, const char *p, size_t n)
{
	if (s->n + n + 1 > s->cap) {
		while (s->n + n + 1 > s->cap) s->cap = s->cap ? s->cap * 2 : 4096;
		s->v = xrealloc(s->v, s->cap);
	}
	memcpy(s->v + s->n, p, n);
	s->n += n;
	s->v[s->n] = 0;
}

static void sb_puts(sbuf *s, const char *p) { sb_putn(s, p, strlen(p)); }

static void sb_printf(sbuf *s, const char *fmt, ...) FZ_PRINTFLIKE(2, 3);
static void sb_printf(sbuf *s, const char *fmt, ...)
{
	char tmp[512];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(tmp, sizeof tmp, fmt, ap);
	va_end(ap);
	sb_putn(s, tmp, n < (int)sizeof tmp ? (size_t)n : sizeof tmp - 1);
}

static void sb_utf8(sbuf *s, uint32_t c)
{
	char b[4];
	size_t n;
	if (c < 0x80) { b[0] = c; n = 1; }
	else if (c < 0x800) { b[0] = 0xC0 | c >> 6; b[1] = 0x80 | (c & 0x3F); n = 2; }
	else if (c < 0x10000) { b[0] = 0xE0 | c >> 12; b[1] = 0x80 | (c >> 6 & 0x3F); b[2] = 0x80 | (c & 0x3F); n = 3; }
	else { b[0] = 0xF0 | c >> 18; b[1] = 0x80 | (c >> 12 & 0x3F); b[2] = 0x80 | (c >> 6 & 0x3F); b[3] = 0x80 | (c & 0x3F); n = 4; }
	sb_putn(s, b, n);
}

/* ---------- Python formatting ---------- */

/* repr(float): shortest round-trip digits, fixed notation for -4 < decpt <= 16 (Python's float_repr_style 'short'). */
static void py_float_repr(sbuf *s, double v, int json)
{
	if (isnan(v)) { sb_puts(s, json ? "NaN" : "nan"); return; }
	if (isinf(v)) { sb_puts(s, v > 0 ? (json ? "Infinity" : "inf") : (json ? "-Infinity" : "-inf")); return; }
	char buf[48];
	for (int prec = 1; prec <= 17; prec++) {
		snprintf(buf, sizeof buf, "%.*e", prec - 1, v);
		if (strtod(buf, NULL) == v) break;
	}
	char digits[24];
	int nd = 0, neg = 0;
	const char *p = buf;
	if (*p == '-') { neg = 1; p++; }
	for (; *p != 'e'; p++)
		if (*p != '.') digits[nd++] = *p;
	int exp10 = atoi(p + 1);
	while (nd > 1 && digits[nd - 1] == '0') nd--;
	digits[nd] = 0;
	int decpt = exp10 + 1;
	if (neg) sb_puts(s, "-");
	if (-4 < decpt && decpt <= 16) {
		if (decpt <= 0) {
			sb_puts(s, "0.");
			for (int i = 0; i < -decpt; i++) sb_puts(s, "0");
			sb_puts(s, digits);
		} else if (decpt >= nd) {
			sb_puts(s, digits);
			for (int i = nd; i < decpt; i++) sb_puts(s, "0");
			sb_puts(s, ".0");
		} else {
			sb_putn(s, digits, decpt);
			sb_puts(s, ".");
			sb_puts(s, digits + decpt);
		}
	} else {
		sb_putn(s, digits, 1);
		if (nd > 1) { sb_puts(s, "."); sb_puts(s, digits + 1); }
		sb_printf(s, "e%c%02d", exp10 < 0 ? '-' : '+', abs(exp10));
	}
}

/* round(v, nd): correctly rounded to nd decimals, ties to even on the exact binary value (like _Py_dg_dtoa mode 3). */
static double py_round(double v, int nd)
{
	if (!isfinite(v)) return v;
	char buf[400];
	snprintf(buf, sizeof buf, "%.*f", nd, v);
	return strtod(buf, NULL);
}

/* json.dumps(str) with ensure_ascii=True. */
static void json_str(sbuf *s, const ustr *u)
{
	sb_puts(s, "\"");
	for (size_t i = 0; i < u->n; i++) {
		uint32_t c = u->v[i];
		switch (c) {
		case '"': sb_puts(s, "\\\""); continue;
		case '\\': sb_puts(s, "\\\\"); continue;
		case '\n': sb_puts(s, "\\n"); continue;
		case '\r': sb_puts(s, "\\r"); continue;
		case '\t': sb_puts(s, "\\t"); continue;
		case '\b': sb_puts(s, "\\b"); continue;
		case '\f': sb_puts(s, "\\f"); continue;
		}
		if (c >= 0x20 && c < 0x7F) { char ch = c; sb_putn(s, &ch, 1); }
		else if (c < 0x10000) sb_printf(s, "\\u%04x", c);
		else {
			uint32_t v = c - 0x10000;
			sb_printf(s, "\\u%04x\\u%04x", 0xD800 | (v >> 10), 0xDC00 | (v & 0x3FF));
		}
	}
	sb_puts(s, "\"");
}

/* Approximates str.isprintable() outside ASCII; only used for repr() in --trace and the human summary. */
static int py_printable(uint32_t c)
{
	if (c < 0x20 || c == 0x7F) return 0;
	if (c < 0x7F) return 1;
	if (c <= 0xA0 || c == 0xAD) return 0;
	if (c >= 0xD800 && c < 0xF900) return 0; /* surrogates, private use */
	if (c == 0x2028 || c == 0x2029 || (c >= 0x200B && c <= 0x200F) || (c >= 0x2060 && c <= 0x206F)) return 0;
	if (c == 0xFEFF || (c & 0xFFFE) == 0xFFFE || c >= 0xF0000) return 0;
	return 1;
}

/* repr(str) */
static void py_str_repr(sbuf *s, const ustr *u)
{
	int has_sq = 0, has_dq = 0;
	for (size_t i = 0; i < u->n; i++) { has_sq |= u->v[i] == '\''; has_dq |= u->v[i] == '"'; }
	char q = has_sq && !has_dq ? '"' : '\'';
	sb_putn(s, &q, 1);
	for (size_t i = 0; i < u->n; i++) {
		uint32_t c = u->v[i];
		if (c == (uint32_t)q || c == '\\') { char e[2] = {'\\', (char)c}; sb_putn(s, e, 2); }
		else if (c == '\t') sb_puts(s, "\\t");
		else if (c == '\n') sb_puts(s, "\\n");
		else if (c == '\r') sb_puts(s, "\\r");
		else if (py_printable(c)) sb_utf8(s, c);
		else if (c <= 0xFF) sb_printf(s, "\\x%02x", c);
		else if (c <= 0xFFFF) sb_printf(s, "\\u%04x", c);
		else sb_printf(s, "\\U%08x", c);
	}
	sb_putn(s, &q, 1);
}

/* ---------- geometry ---------- */

typedef struct { double x0, y0, x1, y1; } rect; /* PDF user space, y up */
typedef struct { int none; rect r; } opt_rect;   /* Python Rect | None */

static rect to_rect(fz_rect r) { return (rect){r.x0, r.y0, r.x1, r.y1}; }

/* Python's max(a, b) and min(a, b): the first argument wins unless the second compares greater (smaller). */
static double py_max(double a, double b) { return b > a ? b : a; }
static double py_min(double a, double b) { return b < a ? b : a; }

static opt_rect intersect(rect a, rect b)
{
	rect r = {py_max(a.x0, b.x0), py_max(a.y0, b.y0), py_min(a.x1, b.x1), py_min(a.y1, b.y1)};
	if (r.x0 < r.x1 && r.y0 < r.y1) return (opt_rect){0, r};
	return (opt_rect){1, {0, 0, 0, 0}};
}

static void repr_rect(sbuf *s, opt_rect r)
{
	if (r.none) { sb_puts(s, "None"); return; }
	double v[4] = {r.r.x0, r.r.y0, r.r.x1, r.r.y1};
	sb_puts(s, "(");
	for (int i = 0; i < 4; i++) { if (i) sb_puts(s, ", "); py_float_repr(s, v[i], 0); }
	sb_puts(s, ")");
}

/* ---------- the device ---------- */

enum kind { TEXT, VECTOR, IMAGE, SHADING };
static const char *kind_names[] = {"text", "vector", "image", "shading"};

typedef struct {
	enum kind kind;
	ustr colorspace;
	int ncolor; /* -1: no color (image, shading) */
	double color[FZ_MAX_COLORS];
	rect bbox;
	ustr detail;
} reason;

typedef struct {
	fz_device super;
	opt_rect *clips; /* top: area where paint is visible; none = nothing visible */
	int nclips, capclips;
	int trace;
	int mask_depth; /* != 0 while MuPDF runs soft-mask content, which paints nothing on the page */
	int tile_depth; /* != 0 while MuPDF runs one pattern cell; its geometry is cell space */
	enum kind sources[4];
	int nsources;
	reason reasons[MAX_REASONS];
	int nreasons;
	int pyerr; /* the error in flight is a Python exception already formatted by py_raise() */
} observer;

static const char *error_classes[] = {"FzErrorNone", "FzErrorGeneric", "FzErrorSystem", "FzErrorLibrary",
	"FzErrorArgument", "FzErrorLimit", "FzErrorUnsupported", "FzErrorFormat", "FzErrorSyntax", "FzErrorTrylater",
	"FzErrorAbort", "FzErrorRepaired"};

static const char *error_class(int code)
{
	return code >= 0 && code < (int)nelem(error_classes) ? error_classes[code] : "FzErrorBase";
}

static FZ_NORETURN void py_raise(fz_context *ctx, observer *dev, const char *type, const char *message)
{
	dev->pyerr = 1;
	fz_throw(ctx, FZ_ERROR_GENERIC, "Director error: <class '%s'>: %s\n", type, message);
}

/* What reaches MuPDF when a reference callback raised: a Python exception, or a MuPDF error that became one. */
static FZ_NORETURN void director_rethrow(fz_context *ctx, observer *dev)
{
	int code;
	char message[256];
	fz_strlcpy(message, fz_convert_error(ctx, &code), sizeof message);
	if (dev->pyerr) {
		dev->pyerr = 0;
		fz_throw(ctx, FZ_ERROR_GENERIC, "%s", message);
	}
	fz_throw(ctx, FZ_ERROR_GENERIC, "Director error: <class 'pymupdf.mupdf.%s'>: code=%d: %s\n",
		error_class(code), code, message);
}

#define DIRECTOR(body) \
	observer *dev = (observer *)dev_; \
	fz_try(ctx) { body; } \
	fz_catch(ctx) director_rethrow(ctx, dev);

static opt_rect top_clip(fz_context *ctx, observer *dev)
{
	if (dev->nclips == 0) py_raise(ctx, dev, "IndexError", "list index out of range");
	return dev->clips[dev->nclips - 1];
}

static void push_raw(observer *dev, opt_rect r)
{
	if (dev->nclips == dev->capclips) {
		dev->capclips = dev->capclips ? dev->capclips * 2 : 16;
		dev->clips = xrealloc(dev->clips, dev->capclips * sizeof *dev->clips);
	}
	dev->clips[dev->nclips++] = r;
}

/* Inside a pattern cell, geometry is cell space: keep the tile area. */
static void push_clip(fz_context *ctx, observer *dev, rect bound)
{
	opt_rect top = top_clip(ctx, dev);
	push_raw(dev, dev->tile_depth || top.none ? top : intersect(top.r, bound));
}

static void pop_clip_stack(fz_context *ctx, observer *dev)
{
	if (dev->nclips == 0) py_raise(ctx, dev, "IndexError", "pop from empty list");
	dev->nclips--;
}

static opt_rect visible(fz_context *ctx, observer *dev, rect piece)
{
	opt_rect top = top_clip(ctx, dev);
	return top.none || dev->tile_depth ? top : intersect(top.r, piece);
}

static int is_black_separation(fz_context *ctx, fz_colorspace *cs)
{
	int n = fz_colorspace_n(ctx, cs);
	for (int i = 0; i < n; i++) {
		const char *name = fz_colorspace_colorant(ctx, cs, i);
		if (!name || strcmp(name, "Black")) return 0;
	}
	return 1;
}

/* Neutral colour space for objects carrying their own colours (images, shadings): values are not inspected. */
static int is_neutral_space(fz_context *ctx, fz_colorspace *cs)
{
	switch (fz_colorspace_type(ctx, cs)) {
	case FZ_COLORSPACE_GRAY: return 1;
	case FZ_COLORSPACE_SEPARATION: return is_black_separation(ctx, cs);
	case FZ_COLORSPACE_INDEXED: return is_neutral_space(ctx, fz_base_colorspace(ctx, cs));
	default: return 0;
	}
}

/* Neutral paint colour: gray family, R=G=B exactly, CMYK with C=M=Y=0, a Black-only separation, or an Indexed space
 * over a neutral base. */
static int is_neutral_color(fz_context *ctx, fz_colorspace *cs, const double *v)
{
	switch (fz_colorspace_type(ctx, cs)) {
	case FZ_COLORSPACE_GRAY: return 1;
	case FZ_COLORSPACE_RGB:
	case FZ_COLORSPACE_BGR: return v[0] == v[1] && v[1] == v[2];
	case FZ_COLORSPACE_CMYK: return v[0] == v[1] && v[1] == v[2] && v[2] == 0;
	case FZ_COLORSPACE_SEPARATION: return is_black_separation(ctx, cs);
	case FZ_COLORSPACE_INDEXED: return is_neutral_space(ctx, cs);
	default: return 0;
	}
}

static void text_chars(ustr *out, const fz_text *text)
{
	const int limit = 24;
	for (const fz_text_span *span = text->head; span && out->n < (size_t)limit; span = span->next) {
		int n = fz_mini(span->len, limit - (int)out->n);
		for (int i = 0; i < n; i++) {
			int ucs = span->items[i].ucs;
			us_push(out, 0 < ucs && ucs < 0x110000 && !(0xD800 <= ucs && ucs < 0xE000) ? (uint32_t)ucs : '?');
		}
	}
}

/* True when glyph i and a neighbour on the same line are more than one em apart beyond the advance. Distances are
 * measured along the writing direction of the text matrix, so rotated text behaves like upright. Arithmetic follows
 * Python floats: doubles, `**` through pow(). */
static int spread(fz_context *ctx, observer *dev, const fz_text_span *span, int i, fz_matrix trm)
{
	int wmode = span->wmode;
	double ux = wmode == 0 ? trm.a : trm.c, uy = wmode == 0 ? trm.b : trm.d;
	double em = pow(pow(ux, 2.0) + pow(uy, 2.0), 0.5);
	for (int j = i - 1; j <= i + 1; j += 2) {
		if (!(0 <= j && j < span->len)) continue;
		double dx = (double)span->items[j].x - span->items[i].x, dy = (double)span->items[j].y - span->items[i].y;
		if (em == 0) py_raise(ctx, dev, "ZeroDivisionError", "float division by zero");
		double along = (dx * ux + dy * uy) / em, across = (dx * uy - dy * ux) / em;
		if (fabs(across) < 0.01 * em) {
			const fz_text_item *left = &span->items[fz_mini(i, j)];
			if (fabs(along) - (double)fz_advance_glyph(ctx, span->font, left->gid, wmode) * em > em) return 1;
		}
	}
	return 0;
}

/* The reference's next(filter(None, map(self.visible, glyph_rects(text, ctm, stroke))), None): device-space boxes
 * where text counts as paint, generated lazily up to the first visible one. A glyph with an outline counts with its
 * bbox; a whitespace glyph counts with its advance box when stroked or spread along its line (detect.py,
 * glyph_rects). */
static opt_rect first_visible_glyph(fz_context *ctx, observer *dev, const fz_text *text, fz_matrix ctm,
	const fz_stroke_state *stroke)
{
	for (const fz_text_span *span = text->head; span; span = span->next) {
		fz_font *font = span->font;
		fz_matrix trm = span->trm;
		for (int i = 0; i < span->len; i++) {
			const fz_text_item *item = &span->items[i];
			if (item->gid < 0) continue;
			trm.e = item->x;
			trm.f = item->y;
			fz_matrix m = fz_concat(trm, ctm);
			fz_rect g = fz_bound_glyph(ctx, font, item->gid, m);
			rect piece;
			if (g.x0 < g.x1 && g.y0 < g.y1) {
				piece = to_rect(stroke ? fz_adjust_rect_for_stroke(ctx, g, stroke, ctm) : g);
			} else if (stroke || spread(ctx, dev, span, i, trm)) {
				double advance = fz_advance_glyph(ctx, font, item->gid, span->wmode);
				double bx[2], by[2];
				if (span->wmode == 0) { bx[0] = 0; bx[1] = advance; by[0] = 0; by[1] = 1; }
				else { bx[0] = -0.5; bx[1] = 0.5; by[0] = -advance; by[1] = 0; }
				double xs[4], ys[4];
				int k = 0;
				for (int a = 0; a < 2; a++)
					for (int b = 0; b < 2; b++, k++) {
						xs[k] = bx[a] * (double)m.a + by[b] * (double)m.c + (double)m.e;
						ys[k] = bx[a] * (double)m.b + by[b] * (double)m.d + (double)m.f;
					}
				piece = (rect){xs[0], ys[0], xs[0], ys[0]};
				for (k = 1; k < 4; k++) {
					piece.x0 = py_min(piece.x0, xs[k]);
					piece.y0 = py_min(piece.y0, ys[k]);
					piece.x1 = py_max(piece.x1, xs[k]);
					piece.y1 = py_max(piece.y1, ys[k]);
				}
			} else {
				continue;
			}
			opt_rect v = visible(ctx, dev, piece);
			if (!v.none) return v;
		}
	}
	return (opt_rect){1, {0, 0, 0, 0}};
}

enum call_type { FILL_PATH, STROKE_PATH, FILL_IMAGE_MASK, FILL_TEXT, STROKE_TEXT, FILL_IMAGE, FILL_SHADE };

typedef struct {
	enum call_type type;
	const fz_path *path;
	const fz_stroke_state *stroke;
	const fz_text *text;
	fz_image *image;
	fz_shade *shade;
	fz_matrix ctm;
} paint_call;

static rect call_bound(fz_context *ctx, const paint_call *c)
{
	switch (c->type) {
	case FILL_PATH: return to_rect(fz_bound_path(ctx, c->path, NULL, c->ctm));
	case STROKE_PATH: return to_rect(fz_bound_path(ctx, c->path, c->stroke, c->ctm));
	case FILL_TEXT: return to_rect(fz_bound_text(ctx, c->text, NULL, c->ctm));
	case STROKE_TEXT: return to_rect(fz_bound_text(ctx, c->text, c->stroke, c->ctm));
	case FILL_SHADE: return to_rect(fz_bound_shade(ctx, c->shade, c->ctm));
	default: return to_rect(fz_transform_rect(fz_unit_rect, c->ctm)); /* images */
	}
}

static void call_detail(ustr *out, const paint_call *c)
{
	char buf[64];
	switch (c->type) {
	case FILL_PATH: us_ascii(out, "fill"); return;
	case STROKE_PATH: snprintf(buf, sizeof buf, "stroke w=%g", c->stroke->linewidth); break;
	case FILL_IMAGE_MASK: snprintf(buf, sizeof buf, "stencil mask %dx%d", c->image->w, c->image->h); break;
	case FILL_IMAGE: snprintf(buf, sizeof buf, "%dx%d", c->image->w, c->image->h); break;
	case FILL_SHADE: snprintf(buf, sizeof buf, "shading type %d", c->shade->type); break;
	default: text_chars(out, c->text); return;
	}
	us_ascii(out, buf);
}

static int has_source(observer *dev, enum kind kind)
{
	for (int i = 0; i < dev->nsources; i++)
		if (dev->sources[i] == kind) return 1;
	return 0;
}

static void trace_paint(fz_context *ctx, observer *dev, enum kind kind, fz_colorspace *cs, int ncolor,
	const double *color, const paint_call *c, rect extent, opt_rect area)
{
	sbuf s = {0};
	ustr name = {0}, detail = {0};
	us_utf8(&name, fz_colorspace_name(ctx, cs));
	call_detail(&detail, c);
	sb_printf(&s, "  %s %s ", area.none ? "invisible" : "colour", kind_names[kind]);
	for (size_t i = 0; i < name.n; i++) sb_utf8(&s, name.v[i]);
	sb_puts(&s, " ");
	if (ncolor < 0) sb_puts(&s, "None");
	else {
		sb_puts(&s, "(");
		for (int i = 0; i < ncolor; i++) { if (i) sb_puts(&s, ", "); py_float_repr(&s, color[i], 0); }
		sb_puts(&s, ncolor == 1 ? ",)" : ")");
	}
	sb_puts(&s, " ");
	py_str_repr(&s, &detail);
	sb_puts(&s, " bound ");
	repr_rect(&s, (opt_rect){0, extent});
	sb_puts(&s, " clip ");
	repr_rect(&s, top_clip(ctx, dev));
	fprintf(stderr, "%s\n", s.v);
	free(s.v);
	free(name.v);
	free(detail.v);
}

/* One painting call. color NULL: the object carries its own colours (image, shading) and is judged by its colour
 * space alone. Bound, detail and glyph boxes are evaluated only for non-neutral paint, in the reference's order. */
static void paint(fz_context *ctx, observer *dev, enum kind kind, fz_colorspace *cs, const float *color_ptr,
	const paint_call *c)
{
	if (dev->mask_depth || (has_source(dev, kind) && dev->nreasons >= MAX_REASONS)) return;
	double color[FZ_MAX_COLORS];
	int ncolor = -1;
	if (color_ptr) {
		ncolor = fz_colorspace_n(ctx, cs);
		for (int i = 0; i < ncolor; i++) color[i] = color_ptr[i];
	}
	if (ncolor < 0 ? is_neutral_space(ctx, cs) : is_neutral_color(ctx, cs, color)) return;
	rect extent = call_bound(ctx, c);
	opt_rect area = c->type == FILL_TEXT || c->type == STROKE_TEXT
		? first_visible_glyph(ctx, dev, c->text, c->ctm, c->type == STROKE_TEXT ? c->stroke : NULL)
		: visible(ctx, dev, extent);
	if (dev->trace) trace_paint(ctx, dev, kind, cs, ncolor, color, c, extent, area);
	if (area.none) return;
	if (!has_source(dev, kind)) dev->sources[dev->nsources++] = kind;
	if (dev->nreasons < MAX_REASONS) {
		reason *r = &dev->reasons[dev->nreasons];
		memset(r, 0, sizeof *r);
		r->kind = kind;
		us_utf8(&r->colorspace, fz_colorspace_name(ctx, cs));
		r->ncolor = ncolor;
		for (int i = 0; i < ncolor; i++) r->color[i] = color[i];
		r->bbox = area.r;
		call_detail(&r->detail, c);
		dev->nreasons++;
	}
}

static void dev_fill_path(fz_context *ctx, fz_device *dev_, const fz_path *path, int even_odd, fz_matrix ctm,
	fz_colorspace *cs, const float *color, float alpha, fz_color_params cp)
{
	DIRECTOR(paint(ctx, dev, VECTOR, cs, color, &(paint_call){.type = FILL_PATH, .path = path, .ctm = ctm}))
}

static void dev_stroke_path(fz_context *ctx, fz_device *dev_, const fz_path *path, const fz_stroke_state *stroke,
	fz_matrix ctm, fz_colorspace *cs, const float *color, float alpha, fz_color_params cp)
{
	DIRECTOR(paint(ctx, dev, VECTOR, cs, color,
		&(paint_call){.type = STROKE_PATH, .path = path, .stroke = stroke, .ctm = ctm}))
}

static void dev_fill_image_mask(fz_context *ctx, fz_device *dev_, fz_image *image, fz_matrix ctm, fz_colorspace *cs,
	const float *color, float alpha, fz_color_params cp)
{
	DIRECTOR(paint(ctx, dev, VECTOR, cs, color, &(paint_call){.type = FILL_IMAGE_MASK, .image = image, .ctm = ctm}))
}

static void dev_fill_text(fz_context *ctx, fz_device *dev_, const fz_text *text, fz_matrix ctm, fz_colorspace *cs,
	const float *color, float alpha, fz_color_params cp)
{
	DIRECTOR(paint(ctx, dev, TEXT, cs, color, &(paint_call){.type = FILL_TEXT, .text = text, .ctm = ctm}))
}

static void dev_stroke_text(fz_context *ctx, fz_device *dev_, const fz_text *text, const fz_stroke_state *stroke,
	fz_matrix ctm, fz_colorspace *cs, const float *color, float alpha, fz_color_params cp)
{
	DIRECTOR(paint(ctx, dev, TEXT, cs, color,
		&(paint_call){.type = STROKE_TEXT, .text = text, .stroke = stroke, .ctm = ctm}))
}

static void dev_fill_image(fz_context *ctx, fz_device *dev_, fz_image *image, fz_matrix ctm, float alpha,
	fz_color_params cp)
{
	DIRECTOR(paint(ctx, dev, IMAGE, image->colorspace, NULL,
		&(paint_call){.type = FILL_IMAGE, .image = image, .ctm = ctm}))
}

static void dev_fill_shade(fz_context *ctx, fz_device *dev_, fz_shade *shade, fz_matrix ctm, float alpha,
	fz_color_params cp)
{
	DIRECTOR(paint(ctx, dev, SHADING, shade->colorspace, NULL,
		&(paint_call){.type = FILL_SHADE, .shade = shade, .ctm = ctm}))
}

static void dev_clip_path(fz_context *ctx, fz_device *dev_, const fz_path *path, int even_odd, fz_matrix ctm,
	fz_rect scissor)
{
	DIRECTOR(push_clip(ctx, dev, to_rect(fz_bound_path(ctx, path, NULL, ctm))))
}

static void dev_clip_stroke_path(fz_context *ctx, fz_device *dev_, const fz_path *path, const fz_stroke_state *stroke,
	fz_matrix ctm, fz_rect scissor)
{
	DIRECTOR(push_clip(ctx, dev, to_rect(fz_bound_path(ctx, path, stroke, ctm))))
}

static void dev_clip_text(fz_context *ctx, fz_device *dev_, const fz_text *text, fz_matrix ctm, fz_rect scissor)
{
	DIRECTOR(push_clip(ctx, dev, to_rect(fz_bound_text(ctx, text, NULL, ctm)))) /* empty for whitespace-only text */
}

static void dev_clip_stroke_text(fz_context *ctx, fz_device *dev_, const fz_text *text, const fz_stroke_state *stroke,
	fz_matrix ctm, fz_rect scissor)
{
	DIRECTOR(push_clip(ctx, dev, to_rect(fz_bound_text(ctx, text, stroke, ctm))))
}

static void dev_clip_image_mask(fz_context *ctx, fz_device *dev_, fz_image *image, fz_matrix ctm, fz_rect scissor)
{
	DIRECTOR(push_clip(ctx, dev, to_rect(fz_transform_rect(fz_unit_rect, ctm))))
}

static void dev_begin_mask(fz_context *ctx, fz_device *dev_, fz_rect area, int luminosity, fz_colorspace *cs,
	const float *bc, fz_color_params cp)
{
	DIRECTOR(push_clip(ctx, dev, to_rect(area)); dev->mask_depth++)
}

static void dev_end_mask(fz_context *ctx, fz_device *dev_, fz_function *fn)
{
	DIRECTOR(dev->mask_depth--) /* the mask stays on the clip stack until its pop_clip */
}

static void dev_pop_clip(fz_context *ctx, fz_device *dev_)
{
	DIRECTOR(pop_clip_stack(ctx, dev))
}

static int dev_begin_tile(fz_context *ctx, fz_device *dev_, fz_rect area, fz_rect view, float xstep, float ystep,
	fz_matrix ctm, int id, int doc_id)
{
	/* area is in pattern space, ctm maps it here */
	DIRECTOR(push_clip(ctx, dev, to_rect(fz_transform_rect(area, ctm))); dev->tile_depth++)
	return 0; /* not cached: MuPDF runs the cell content through this device */
}

static void dev_end_tile(fz_context *ctx, fz_device *dev_)
{
	DIRECTOR(dev->tile_depth--; pop_clip_stack(ctx, dev))
}

static observer *new_observer(fz_context *ctx, opt_rect region, int trace)
{
	observer *dev = fz_new_derived_device(ctx, observer);
	dev->super.fill_path = dev_fill_path;
	dev->super.stroke_path = dev_stroke_path;
	dev->super.fill_text = dev_fill_text;
	dev->super.stroke_text = dev_stroke_text;
	dev->super.fill_shade = dev_fill_shade;
	dev->super.fill_image = dev_fill_image;
	dev->super.fill_image_mask = dev_fill_image_mask;
	dev->super.clip_path = dev_clip_path;
	dev->super.clip_stroke_path = dev_clip_stroke_path;
	dev->super.clip_text = dev_clip_text;
	dev->super.clip_stroke_text = dev_clip_stroke_text;
	dev->super.clip_image_mask = dev_clip_image_mask;
	dev->super.pop_clip = dev_pop_clip;
	dev->super.begin_mask = dev_begin_mask;
	dev->super.end_mask = dev_end_mask;
	dev->super.begin_tile = dev_begin_tile;
	dev->super.end_tile = dev_end_tile;
	dev->trace = trace;
	push_raw(dev, region);
	return dev;
}

/* ---------- pages and documents ---------- */

typedef struct {
	int color; /* -1: null (undetermined) */
	enum kind sources[4];
	int nsources;
	reason reasons[MAX_REASONS];
	int nreasons;
	ustr error;
	int has_error;
} page_result;

static void set_error(ustr *u, const char *cls, int code, const char *message, int first_line_only)
{
	char buf[512];
	snprintf(buf, sizeof buf, "%s: code=%d: %s", cls, code, message);
	if (first_line_only) {
		char *nl = strchr(buf, '\n');
		if (nl) *nl = 0;
	}
	us_utf8(u, buf);
}

/* Colour is monotone: any colour paint the device saw makes the page colour, whatever failed elsewhere on it. A
 * page without colour that raised or made MuPDF report interpreter errors is undetermined. */
static void scan_page(fz_context *ctx, fz_document *doc, int index, int trace, page_result *out)
{
	fz_page *page = NULL;
	observer *volatile dev = NULL;
	fz_cookie cookie = {0};
	int failed = 0;
	memset(out, 0, sizeof *out);
	fz_var(page);
	fz_try(ctx) {
		page = fz_load_page(ctx, doc, index);
		fz_rect mediabox;
		fz_matrix page_ctm;
		pdf_page_transform(ctx, pdf_page_from_fz_page(ctx, page), &mediabox, &page_ctm);
		fz_matrix to_user = fz_invert_matrix(page_ctm);
		/* MuPDF resolves the box defaults (TrimBox -> CropBox -> MediaBox); its boxes are in page space. */
		rect crop = to_rect(fz_transform_rect(fz_bound_page_box(ctx, page, FZ_CROP_BOX), to_user));
		rect trim = to_rect(fz_transform_rect(fz_bound_page_box(ctx, page, FZ_TRIM_BOX), to_user));
		dev = new_observer(ctx, intersect(crop, trim), trace);
		if (trace) {
			sbuf s = {0};
			repr_rect(&s, dev->clips[0]);
			fprintf(stderr, "page %d region %s\n", index + 1, s.v);
			free(s.v);
		}
		/* Device space = PDF user space, so every bound is directly comparable with the TrimBox. */
		fz_run_page_contents(ctx, page, &dev->super, to_user, &cookie);
		fz_close_device(ctx, &dev->super);
	}
	fz_catch(ctx) {
		int code;
		char message[256];
		fz_strlcpy(message, fz_convert_error(ctx, &code), sizeof message);
		set_error(&out->error, error_class(code), code, message, 1);
		failed = 1;
	}
	if (!failed && cookie.errors) {
		char buf[96];
		snprintf(buf, sizeof buf, "mupdf: %d interpreter error(s), no colour seen", cookie.errors);
		us_utf8(&out->error, buf);
		failed = 1;
	}
	if (dev && dev->nsources) {
		out->color = 1;
		out->nsources = dev->nsources;
		memcpy(out->sources, dev->sources, sizeof out->sources);
		out->nreasons = dev->nreasons;
		memcpy(out->reasons, dev->reasons, sizeof out->reasons);
		dev->nreasons = 0;
		free(out->error.v);
		out->error = (ustr){0};
	} else if (failed) {
		out->color = -1;
		out->has_error = 1;
	}
	if (dev) {
		for (int i = 0; i < dev->nreasons; i++) { free(dev->reasons[i].colorspace.v); free(dev->reasons[i].detail.v); }
		free(dev->clips);
		fz_drop_device(ctx, &dev->super);
	}
	fz_drop_page(ctx, page);
}

/* ---------- report ---------- */

static void json_page(sbuf *s, int number, const page_result *p)
{
	sb_printf(s, "{\"page\":%d,\"color\":%s,\"sources\":[", number,
		p->color < 0 ? "null" : p->color ? "true" : "false");
	for (int i = 0; i < p->nsources; i++) sb_printf(s, "%s\"%s\"", i ? "," : "", kind_names[p->sources[i]]);
	sb_puts(s, "],\"reasons\":[");
	for (int i = 0; i < p->nreasons; i++) {
		const reason *r = &p->reasons[i];
		sb_printf(s, "%s{\"kind\":\"%s\",\"colorspace\":", i ? "," : "", kind_names[r->kind]);
		json_str(s, &r->colorspace);
		double b[4] = {r->bbox.x0, r->bbox.y0, r->bbox.x1, r->bbox.y1};
		sb_puts(s, ",\"bbox\":[");
		for (int k = 0; k < 4; k++) { if (k) sb_puts(s, ","); py_float_repr(s, py_round(b[k], 2), 1); }
		sb_puts(s, "],\"detail\":");
		json_str(s, &r->detail);
		if (r->ncolor >= 0) {
			sb_puts(s, ",\"color\":[");
			for (int k = 0; k < r->ncolor; k++) { if (k) sb_puts(s, ","); py_float_repr(s, py_round(r->color[k], 4), 1); }
			sb_puts(s, "]");
		}
		sb_puts(s, "}");
	}
	sb_puts(s, "]");
	if (p->has_error) { sb_puts(s, ",\"error\":"); json_str(s, &p->error); }
	sb_puts(s, "}");
}

static const char *release_json = "\"detector\":\"" PROG "\",\"version\":\"" VERSION "\",\"fingerprint\":\"" FINGERPRINT "\"";

/* [1, 2, 3, 5] -> "1-3, 5" */
static void page_ranges(sbuf *s, const int *pages, int n)
{
	for (int i = 0; i < n;) {
		int j = i;
		while (j + 1 < n && pages[j + 1] == pages[j] + 1) j++;
		if (i) sb_puts(s, ", ");
		if (i == j) sb_printf(s, "%d", pages[i]);
		else sb_printf(s, "%d-%d", pages[i], pages[j]);
		i = j + 1;
	}
}

static void describe(sbuf *s, const reason *r)
{
	sb_puts(s, kind_names[r->kind]);
	if (r->colorspace.n) {
		sb_puts(s, " ");
		for (size_t i = 0; i < r->colorspace.n; i++) sb_utf8(s, r->colorspace.v[i]);
	}
	if (r->ncolor > 0) {
		sb_puts(s, " ");
		for (int i = 0; i < r->ncolor; i++) sb_printf(s, "%s%g", i ? " " : "", py_round(r->color[i], 4));
	}
	sb_puts(s, " ");
	py_str_repr(s, &r->detail);
}

static void human_summary(sbuf *s, const char *path, const page_result *pages, int n)
{
	int *color = xrealloc(NULL, sizeof(int) * n), *undetermined = xrealloc(NULL, sizeof(int) * n);
	int nc = 0, nu = 0;
	for (int i = 0; i < n; i++) {
		if (pages[i].color > 0) color[nc++] = i + 1;
		if (pages[i].color < 0) undetermined[nu++] = i + 1;
	}
	sb_printf(s, "%s: %d colour pages of %d\n", path, nc, n);
	if (nc) { sb_puts(s, "pages: "); page_ranges(s, color, nc); sb_puts(s, "\n"); }
	if (nu) { sb_puts(s, "undetermined: "); page_ranges(s, undetermined, nu); sb_puts(s, "\n"); }
	for (int i = 0; i < nc; i++) {
		const page_result *p = &pages[color[i] - 1];
		char sources[40] = "";
		for (int k = 0; k < p->nsources; k++) {
			if (k) strcat(sources, "+");
			strcat(sources, kind_names[p->sources[k]]);
		}
		sb_printf(s, "  p%-4d %-20s first: ", color[i], sources);
		describe(s, &p->reasons[0]);
		sb_puts(s, "\n");
	}
	for (int i = 0; i < nu; i++) {
		sb_printf(s, "  p%-4d undetermined: ", undetermined[i]);
		for (size_t k = 0; k < pages[undetermined[i] - 1].error.n; k++) sb_utf8(s, pages[undetermined[i] - 1].error.v[k]);
		sb_puts(s, "\n");
	}
	free(color);
	free(undetermined);
}

/* ---------- command line ---------- */

/* str(pathlib.Path(arg)): the reference prints the path as a Path, which drops "." parts and repeated and trailing
 * slashes. */
static char *display_path(const char *arg)
{
	char *out = xrealloc(NULL, strlen(arg) + 2), *o = out;
	const char *p = arg;
	if (p[0] == '/') {
		*o++ = '/';
		if (p[1] == '/' && p[2] != '/') *o++ = '/';
	}
	while (*p) {
		while (*p == '/') p++;
		size_t len = strcspn(p, "/");
		if (len == 0) break;
		if (!(len == 1 && p[0] == '.')) {
			if (o > out && o[-1] != '/') *o++ = '/';
			memcpy(o, p, len);
			o += len;
		}
		p += len;
	}
	if (o == out) *o++ = '.';
	*o = 0;
	return out;
}

static const char *profiles[] = {"cpi", "zeitfracht", "amazon-pod", "elanders"};

static const char *usage_line = "usage: " PROG " [-h] [--profile {cpi,zeitfracht,amazon-pod,elanders}] [--json] [--trace]\n"
	"                          [--identity]\n"
	"                          [pdf]\n";

static FZ_NORETURN void usage_error(const char *fmt, const char *arg)
{
	fputs(usage_line, stderr);
	fprintf(stderr, PROG ": error: ");
	fprintf(stderr, fmt, arg);
	fputc('\n', stderr);
	exit(2);
}

static void print_help(void)
{
	fputs(usage_line, stdout);
	fputs("\nCount and classify the colour pages of a PDF the way CPI's PitStop ColorPageCount check does.\n\n"
		"positional arguments:\n  pdf\n\noptions:\n"
		"  -h, --help            show this help message and exit\n"
		"  --profile {cpi,zeitfracht,amazon-pod,elanders}\n"
		"                        required: recipient whose colour rules apply\n"
		"  --json                machine-readable report, version 1\n"
		"  --trace               print every non-neutral paint call to stderr\n"
		"  --identity            print detector, version and fingerprint as one JSON line and judge no file\n",
		stdout);
}

static void on_error(void *user, const char *message)
{
	fprintf(stderr, "MuPDF error: %s\n\n", message);
}

static void on_warning(void *user, const char *message)
{
	/* PyMuPDF keeps MuPDF warnings in a store and prints none by default. */
}

static const char *long_options[] = {"--help", "--profile", "--json", "--trace", "--identity"};

/* argparse accepts unique prefixes of long options. */
static const char *match_option(const char *arg, const char **value)
{
	size_t len = strcspn(arg, "=");
	*value = arg[len] == '=' ? arg + len + 1 : NULL;
	const char *found = NULL;
	for (size_t i = 0; i < nelem(long_options); i++) {
		if (strncmp(long_options[i], arg, len)) continue;
		if (strlen(long_options[i]) == len) return long_options[i];
		if (found) usage_error("ambiguous option: %s", arg);
		found = long_options[i];
	}
	return found;
}

int main(int argc, char **argv)
{
	const char *pdf = NULL, *profile = NULL;
	int json = 0, trace = 0, identity = 0, positional_only = 0;
	for (int i = 1; i < argc; i++) {
		const char *arg = argv[i], *value = NULL;
		if (positional_only || arg[0] != '-' || !strcmp(arg, "-")) {
			if (pdf) usage_error("unrecognized arguments: %s", arg);
			pdf = arg;
			continue;
		}
		if (!strcmp(arg, "--")) { positional_only = 1; continue; }
		const char *opt = !strcmp(arg, "-h") ? "--help" : arg[1] == '-' ? match_option(arg, &value) : NULL;
		if (!opt) usage_error("unrecognized arguments: %s", arg);
		if (!strcmp(opt, "--help")) { print_help(); return 0; }
		if (!strcmp(opt, "--profile")) {
			if (!value) {
				if (i + 1 >= argc || (argv[i + 1][0] == '-' && argv[i + 1][1]))
					usage_error("argument --profile: expected one argument%s", "");
				value = argv[++i];
			}
			int known = 0;
			for (size_t k = 0; k < nelem(profiles); k++) known |= !strcmp(value, profiles[k]);
			if (!known)
				usage_error("argument --profile: invalid choice: '%s' (choose from 'cpi', 'zeitfracht', 'amazon-pod', 'elanders')", value);
			profile = value;
			continue;
		}
		if (value) usage_error("argument: ignored explicit argument '%s'", value);
		if (!strcmp(opt, "--json")) json = 1;
		else if (!strcmp(opt, "--trace")) trace = 1;
		else identity = 1;
	}
	if (identity) {
		if (pdf || profile || json || trace) usage_error("--identity takes no pdf, --profile, --json or --trace%s", "");
		printf("{%s}\n", release_json);
		return 0;
	}
	if (!pdf || !profile) usage_error("the following arguments are required: pdf, --profile%s", "");
	const char *shown = display_path(pdf);

	FILE *f = fopen(pdf, "rb");
	unsigned char *data = NULL;
	size_t size = 0, cap = 0;
	if (f) {
		for (;;) {
			if (size == cap) {
				struct stat st;
				cap = cap ? cap * 2 : fstat(fileno(f), &st) == 0 && st.st_size > 0 ? (size_t)st.st_size + 1 : 1 << 20;
				data = xrealloc(data, cap);
			}
			size_t got = fread(data + size, 1, cap - size, f);
			size += got;
			if (got == 0) break;
		}
		if (ferror(f)) { fclose(f); f = NULL; }
		else fclose(f);
	}
	if (!f) {
		int e = errno;
		fprintf(stderr, PROG ": %s: [Errno %d] %s: '%s'\n", shown, e, strerror(e), shown);
		return 1;
	}

	fz_context *ctx = fz_new_context(NULL, NULL, FZ_STORE_DEFAULT);
	if (!ctx) { fputs(PROG ": cannot create MuPDF context\n", stderr); return 1; }
	fz_set_error_callback(ctx, on_error, NULL);
	fz_set_warning_callback(ctx, on_warning, NULL);
	fz_register_document_handlers(ctx);

	fz_document *doc = NULL;
	int encrypted = 0, page_count = 0;
	fz_var(doc);
	fz_try(ctx) {
		/* Shared, not copied as in the reference: the bytes stay alive until exit, and a copy would double the peak memory. */
		fz_buffer *buf = fz_new_buffer_from_shared_data(ctx, data, size);
		fz_stream *stm = NULL;
		fz_var(stm);
		fz_try(ctx) {
			stm = fz_open_buffer(ctx, buf);
			doc = fz_open_document_with_stream(ctx, "application/pdf", stm);
		}
		fz_always(ctx) {
			fz_drop_stream(ctx, stm);
			fz_drop_buffer(ctx, buf);
		}
		fz_catch(ctx) fz_rethrow(ctx);
		encrypted = fz_needs_password(ctx, doc);
		page_count = encrypted ? 0 : fz_count_pages(ctx, doc);
	}
	fz_catch(ctx) {
		int code;
		const char *message = fz_convert_error(ctx, &code);
		fprintf(stderr, PROG ": %s: %s: code=%d: %s\n", shown, error_class(code), code, message);
		return 1;
	}
	if (encrypted) { fprintf(stderr, PROG ": %s: encrypted PDF\n", shown); return 1; }
	if (page_count < 1) { fprintf(stderr, PROG ": %s: no pages\n", shown); return 1; }

	page_result *pages = xrealloc(NULL, sizeof *pages * page_count);
	for (int i = 0; i < page_count; i++) scan_page(ctx, doc, i, trace, &pages[i]);

	sbuf out = {0};
	if (json) {
		fz_sha256 sha;
		unsigned char digest[32];
		fz_sha256_init(&sha);
		fz_sha256_update(&sha, data, size);
		fz_sha256_final(&sha, digest);
		sb_printf(&out, "{\"report_version\":1,%s,\"profile\":\"%s\",\"sha256\":\"", release_json, profile);
		for (int i = 0; i < 32; i++) sb_printf(&out, "%02x", digest[i]);
		sb_printf(&out, "\",\"page_count\":%d,\"pages\":[", page_count);
		for (int i = 0; i < page_count; i++) {
			if (i) sb_puts(&out, ",");
			json_page(&out, i + 1, &pages[i]);
		}
		sb_puts(&out, "]}\n");
	} else {
		human_summary(&out, shown, pages, page_count);
	}
	fwrite(out.v, 1, out.n, stdout);
	fflush(stdout);
	/* The process ends here; MuPDF and the page results are released with it. */
	_exit(ferror(stdout) ? 1 : 0);
}
