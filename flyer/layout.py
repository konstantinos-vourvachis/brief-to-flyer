"""Deterministic layout: design -> drawing operations + layout issues.

No randomness, no LLM, no I/O besides loading the bundled fonts. The same
design always yields the same ops. Text is measured with the same font
metrics the PDF is drawn with, so "fits" here means "fits in the PDF".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

from .design import Issue, time_text

MM = 72 / 25.4
PAGE_W, PAGE_H = 148 * MM, 210 * MM  # A5 portrait, in points

TEXT_MARGIN_MM = 10      # no text closer than this to the trim edge
GRAPHIC_MARGIN_MM = 6    # no ink at all closer than this (no bleed is provided)
MIN_TEXT_PT = 9
MIN_STROKE_PT = 0.5
# Glyph box used for margin checks, as fractions of font size around the baseline.
ASCENT, DESCENT = 0.78, 0.22

FONT_DIR = Path(__file__).with_name("fonts")
FONT_FILES = {
    "FlyerSans": "LiberationSans-Regular.ttf",
    "FlyerSans-Bold": "LiberationSans-Bold.ttf",
    "FlyerSerif": "LiberationSerif-Regular.ttf",
    "FlyerSerif-Bold": "LiberationSerif-Bold.ttf",
    "FlyerSerif-Italic": "LiberationSerif-Italic.ttf",
}
_registered = False


def register_fonts() -> None:
    global _registered
    if _registered:
        return
    for name, fn in FONT_FILES.items():
        pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / fn)))
    _registered = True


def mm(v: float) -> float:
    return v * MM


@dataclass
class TextOp:
    text: str
    font: str
    size: float
    x: float          # left edge, or centre when align == "center"
    y: float          # baseline, measured from the TOP of the page (pt)
    color: str
    align: str = "left"
    on: str = "#ffffff"   # background the text sits on (for the contrast check)
    field: str | None = None  # which event field this draws; None = template chrome


@dataclass
class RectOp:
    x: float
    y: float          # top edge, from top of page
    w: float
    h: float
    fill: str | None = None
    stroke: str | None = None
    line_width: float = 0
    radius: float = 0


@dataclass
class LineOp:
    x1: float
    y1: float
    x2: float
    y2: float
    color: str
    width: float


@dataclass
class PolyOp:
    points: list
    fill: str


@dataclass
class Layout:
    ops: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    marks: list = field(default_factory=list)   # (x, top, w, h, label) boxes to highlight in previews
    info: dict = field(default_factory=dict)


# ------------------------------------------------------------------ helpers

def text_width(text: str, font: str, size: float) -> float:
    return pdfmetrics.stringWidth(text, font, size)


def wrap(text: str, font: str, size: float, width: float) -> tuple[list[str], bool]:
    """Greedy word wrap. Never breaks inside a word (so the PDF text stays
    searchable and the supplied text is never altered). Returns (lines,
    any_word_wider_than_width)."""
    lines, cur, too_wide = [], "", False
    for word in text.split(" "):
        if text_width(word, font, size) > width + 0.01:
            too_wide = True
        trial = word if not cur else cur + " " + word
        if cur and text_width(trial, font, size) > width + 0.01:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines, too_wide


def _lum(hex_: str) -> float:
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = _lum(a), _lum(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


class Flow:
    """Top-down text flow inside a column; records overflow instead of clipping."""

    def __init__(self, L: Layout, top: float, limit: float, x: float, width: float, align: str):
        self.L, self.y, self.limit, self.x, self.w, self.align = L, top, limit, x, width, align
        self.reported: set[str] = set()

    def gap(self, mm_: float) -> None:
        self.y += mm(mm_)

    def _x(self, indent=0.0):
        return self.x + indent if self.align == "left" else self.x + self.w / 2 + indent / 2

    def text(self, fld, text, font, size, color, *, lh=1.25, indent=0.0, on="#ffffff", label=False, name=None) -> None:
        if not text:
            return
        lines, too_wide = wrap(text, font, size, self.w - indent)
        top = self.y
        for ln in lines:
            base = self.y + size * (0.5 * (lh - 1) + 0.82)
            self.L.ops.append(TextOp(ln, font, size, self._x(indent), base, color, self.align, on, None if label else fld))
            self.y += size * lh
        name = name or fld
        if not label and name not in self.reported:
            if too_wide:
                self.reported.add(name)
                self.L.issues.append(Issue("WORD_TOO_WIDE", "error",
                    f"A single word in {name} is wider than the {(self.w - indent) / MM:.0f} mm column at {size:g} pt. "
                    "Shorten or split it; words are never broken or shrunk silently.", fld))
                self.L.marks.append((self.x, top, self.w, self.y - top, name))
            elif self.y > self.limit + 0.01:
                self.reported.add(name)
                self.L.issues.append(Issue("OVERFLOW", "error",
                    f"{name} does not fit: it runs {(self.y - self.limit) / MM:.1f} mm past the bottom of the "
                    "text area. Shorten the text or remove something.", fld))
                self.L.marks.append((self.x, top, self.w, self.y - top, name))


def _fit_title(L: Layout, text, font, box_x, box_top, box_w, box_h, max_pt, min_pt, pinned, lh=1.12):
    """Choose the largest title size that fits. A pinned size is used as-is."""
    sizes = [float(pinned)] if pinned else [max_pt - i for i in range(int(max_pt - min_pt) + 1)]
    for size in sizes:
        lines, too_wide = wrap(text, font, size, box_w)
        if not too_wide and len(lines) * size * lh <= box_h + 0.01:
            L.info["title_size_pt"], L.info["title_lines"] = size, len(lines)
            if not pinned and size < max_pt:
                L.issues.append(Issue("TITLE_SHRUNK", "info", f"Title shrunk from {max_pt:g} pt to {size:g} pt to fit.", "title"))
            return lines, size, lh
    size = sizes[-1]
    lines, too_wide = wrap(text, font, size, box_w)
    L.info["title_size_pt"], L.info["title_lines"] = size, len(lines)
    if too_wide:
        L.issues.append(Issue("WORD_TOO_WIDE", "error",
            f"A single word in the title is wider than the {box_w / MM:.0f} mm title box even at {size:g} pt.", "title"))
    else:
        need = len(lines) * size * lh
        L.issues.append(Issue("OVERFLOW", "error",
            f"The title needs {need / MM:.0f} mm but the title box is {box_h / MM:.0f} mm tall, even at "
            f"{size:g} pt. Shorten the title" + ("." if pinned is None else " or lower the pinned size."), "title"))
    L.marks.append((box_x, box_top, box_w, box_h, "title"))
    return lines, size, lh


def _place_title(L, lines, size, lh, font, color, on, box_x, box_top, box_w, box_h, align):
    block = len(lines) * size * lh
    y = box_top + max(0.0, (box_h - block) / 2)
    x = box_x if align == "left" else box_x + box_w / 2
    for ln in lines:
        L.ops.append(TextOp(ln, font, size, x, y + size * (0.5 * (lh - 1) + 0.82), color, align, on, "title"))
        y += size * lh


def _footer(L, flow_args, ev, font, color, align):
    """Reserve the contact line at the bottom; returns the flow limit."""
    x, w, bottom = flow_args
    if not ev["contact"]:
        return bottom
    size = 10.0
    lines, too_wide = wrap(ev["contact"], font, size, w)
    h = len(lines) * size * 1.25
    top = bottom - h
    f = Flow(L, top, bottom, x, w, align)
    f.text("contact", ev["contact"], font, size, color, lh=1.25)
    return top - mm(5)


def _details(f: Flow, items, font, size, color, bullet=True):
    for i, d in enumerate(items):
        fld = f"details[{i}]"
        f.text(fld, d, font, size, color, lh=1.3, indent=mm(5) if bullet else 0.0, name=f"Detail line {i + 1}")
        if bullet:
            first = next(o for o in f.L.ops if isinstance(o, TextOp) and o.field == fld)
            f.L.ops.append(TextOp("\u2022", font, size, f.x, first.y, color, "left", "#ffffff", None))
        f.gap(1.8)


def _location(f: Flow, ev, bold, regular, ink, primary):
    big = 20
    if ev["venue"]:
        f.text("venue", ev["venue"], bold, big, ink, lh=1.2)
        f.text("address", ev["address"], regular, 14, ink, lh=1.3)
        f.text("city", ev["city"], regular, 14, ink, lh=1.3)
    else:
        f.text("address", ev["address"], regular, 14, ink, lh=1.3)
        f.text("city", ev["city"], bold, big, ink, lh=1.2)


# ---------------------------------------------------------------- templates

def _band(design: dict, L: Layout) -> None:
    ev, th = design["event"], design["theme"]
    font_b, font_r = "FlyerSans-Bold", "FlyerSans"
    # coloured title band, inset from the trim edge
    L.ops.append(RectOp(mm(8), mm(8), mm(132), mm(64), fill=th["primary"]))
    if ev["title"]:
        bx, bt, bw, bh = mm(16), mm(14), mm(116), mm(52)
        lines, size, lh = _fit_title(L, ev["title"], font_b, bx, bt, bw, bh, 44, 26, design["layout"]["title_size_pt"])
        _place_title(L, lines, size, lh, font_b, "#ffffff", th["primary"], bx, bt, bw, bh, "left")
    x, w = mm(14), mm(120)
    limit = _footer(L, (x, w, mm(198)), ev, font_r, th["ink"], "left")
    if ev["contact"]:
        L.ops.append(LineOp(x, limit + mm(2.5), x + w, limit + mm(2.5), th["primary"], 0.75))
    f = Flow(L, mm(82), limit, x, w, "left")
    if ev["date"] or time_text(ev):
        f.text(None, "WHEN", font_b, 9, th["primary"], label=True)
        f.gap(0.5)
        f.text("date", ev["date"], font_b, 28, th["ink"], lh=1.15)
        f.text("time", time_text(ev), font_b, 28, th["primary"], lh=1.15)
        f.gap(5)
    if ev["venue"] or ev["address"] or ev["city"]:
        f.text(None, "WHERE", font_b, 9, th["primary"], label=True)
        f.gap(0.5)
        _location(f, ev, font_b, font_r, th["ink"], th["primary"])
        f.gap(4)
    if ev["price"]:
        _badge(f, ev["price"], font_b, th, left=True)
        f.gap(5)
    _details(f, ev["details"], font_r, 14, th["ink"], bullet=True)


def _frame(design: dict, L: Layout) -> None:
    ev, th = design["event"], design["theme"]
    serif_b, serif, serif_i, sans = "FlyerSerif-Bold", "FlyerSerif", "FlyerSerif-Italic", "FlyerSans"
    L.ops.append(RectOp(mm(8), mm(8), mm(132), mm(194), stroke=th["primary"], line_width=2))
    L.ops.append(RectOp(mm(11.5), mm(11.5), mm(125), mm(187), stroke=th["primary"], line_width=0.75))
    cx = mm(74)
    if ev["title"]:
        bx, bt, bw, bh = mm(20), mm(22), mm(108), mm(46)
        lines, size, lh = _fit_title(L, ev["title"], serif_b, bx, bt, bw, bh, 40, 24, design["layout"]["title_size_pt"], lh=1.12)
        _place_title(L, lines, size, lh, serif_b, th["primary"], "#ffffff", bx, bt, bw, bh, "center")
    dy = mm(73)
    L.ops.append(LineOp(mm(34), dy, mm(66), dy, th["accent"], 1))
    L.ops.append(LineOp(mm(82), dy, mm(114), dy, th["accent"], 1))
    r = mm(2.4)
    L.ops.append(PolyOp([(cx, dy - r), (cx + r, dy), (cx, dy + r), (cx - r, dy)], th["accent"]))
    x, w = mm(20), mm(108)
    limit = _footer(L, (x, w, mm(190)), ev, sans, th["ink"], "center")
    f = Flow(L, mm(81), limit, x, w, "center")
    f.text("date", ev["date"], serif_b, 26, th["ink"], lh=1.2)
    f.text("time", time_text(ev), serif_b, 24, th["primary"], lh=1.2)
    f.gap(5)
    _location(f, ev, serif_b, serif, th["ink"], th["primary"])
    f.gap(5)
    if ev["price"]:
        _badge(f, ev["price"], serif_b, th, left=False)
        f.gap(5)
    _details(f, ev["details"], serif_i, 15, th["ink"], bullet=False)


def _badge(f: Flow, text, font, th, left: bool) -> None:
    size, padx, pady = 18.0, mm(4), mm(2.6)
    lines, too_wide = wrap(text, font, size, f.w - 2 * padx)
    tw = max(text_width(ln, font, size) for ln in lines)
    bw, bh = tw + 2 * padx, len(lines) * size * 1.2 + 2 * pady
    bx = f.x if left else f.x + (f.w - bw) / 2
    top = f.y
    f.L.ops.append(RectOp(bx, top, bw, bh, fill=th["accent"], radius=mm(1.8)))
    inner = Flow(f.L, top + pady, f.limit, bx + padx, bw - 2 * padx, "left" if left else "center")
    inner.text("price", text, font, size, th["ink"], lh=1.2, on=th["accent"])
    f.y = top + bh
    f.reported |= inner.reported


TEMPLATES = {"band": _band, "frame": _frame}


# ------------------------------------------------------------------- checks

def _text_bbox(o: TextOp):
    w = text_width(o.text, o.font, o.size)
    x0 = o.x if o.align == "left" else o.x - w / 2
    return x0, o.y - o.size * ASCENT, x0 + w, o.y + o.size * DESCENT


def check_ops(L: Layout) -> None:
    glyph_bad: dict[str, set[str]] = {}
    seen: set[str] = set()
    for o in L.ops:
        if isinstance(o, TextOp):
            face = pdfmetrics.getFont(o.font).face
            missing = {ch for ch in o.text if ord(ch) not in face.charToGlyph}
            if missing and o.field:
                glyph_bad.setdefault(o.field, set()).update(missing)
            x0, t, x1, b = _text_bbox(o)
            m = mm(TEXT_MARGIN_MM)
            if x0 < m - 0.01 or x1 > PAGE_W - m + 0.01 or t < m - 0.01 or b > PAGE_H - m + 0.01:
                key = f"margin:{o.field or o.text}"
                if key not in seen:
                    seen.add(key)
                    L.issues.append(Issue("SAFE_MARGIN", "error",
                        f"Text \"{o.text[:40]}\" comes within {TEXT_MARGIN_MM} mm of the trim edge.", o.field))
            if o.size < MIN_TEXT_PT - 1e-9 and o.field:
                L.issues.append(Issue("SMALL_TEXT", "error", f"Text at {o.size:g} pt is below the {MIN_TEXT_PT} pt minimum.", o.field))
            large = o.size >= 18 or ("Bold" in o.font and o.size >= 14)
            need = 3.0 if large else 4.5
            ratio = contrast(o.color, o.on)
            if ratio < need:
                key = f"contrast:{o.color}:{o.on}:{need}"
                if key not in seen:
                    seen.add(key)
                    L.issues.append(Issue("LOW_CONTRAST", "error",
                        f"Text colour {o.color} on {o.on} has contrast {ratio:.1f}:1; needs {need:g}:1 for "
                        f"{'large' if large else 'normal'} text.", o.field))
        else:
            g = mm(GRAPHIC_MARGIN_MM)
            if isinstance(o, RectOp):
                box = (o.x, o.y, o.x + o.w, o.y + o.h)
                if o.stroke and 0 < o.line_width < MIN_STROKE_PT:
                    L.issues.append(Issue("HAIRLINE", "error", "A rule is thinner than 0.5 pt and may not print.", None))
            elif isinstance(o, LineOp):
                box = (min(o.x1, o.x2), min(o.y1, o.y2), max(o.x1, o.x2), max(o.y1, o.y2))
                if o.width < MIN_STROKE_PT:
                    L.issues.append(Issue("HAIRLINE", "error", "A rule is thinner than 0.5 pt and may not print.", None))
            else:
                xs, ys = [p[0] for p in o.points], [p[1] for p in o.points]
                box = (min(xs), min(ys), max(xs), max(ys))
            if box[0] < g or box[1] < g or box[2] > PAGE_W - g or box[3] > PAGE_H - g:
                L.issues.append(Issue("SAFE_MARGIN", "error", f"A graphic element comes within {GRAPHIC_MARGIN_MM} mm of the trim edge.", None))
    for fld, chars in sorted(glyph_bad.items()):
        L.issues.append(Issue("GLYPH_MISSING", "error",
            f"The font has no glyph for {' '.join(repr(c) for c in sorted(chars))} in {fld}; it would print blank or as a box.", fld))


def build_layout(design: dict) -> Layout:
    """Design (already schema-valid) -> Layout. Pure function of the design."""
    register_fonts()
    L = Layout()
    TEMPLATES[design["template"]](design, L)
    check_ops(L)
    return L
