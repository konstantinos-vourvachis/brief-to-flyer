"""Layout ops -> PDF bytes, PNG preview, and the export gate."""
from __future__ import annotations

import io

from reportlab.lib.colors import HexColor
from reportlab.pdfgen import canvas

from .design import Issue, check_design, has_errors, normalise
from .layout import (PAGE_H, PAGE_W, LineOp, PolyOp, RectOp, TextOp, build_layout)
from .verify import verify_pdf


class ExportBlocked(Exception):
    def __init__(self, issues: list[Issue]):
        self.issues = issues
        super().__init__("; ".join(i.message for i in issues if i.severity == "error"))


def analyse(design: dict) -> tuple[dict, list[Issue], object | None]:
    """Normalise, validate and lay out. Returns (design, issues, layout|None)."""
    design = normalise(design)
    issues = check_design(design)
    if any(i.code == "SCHEMA" for i in issues):
        return design, issues, None
    L = build_layout(design)
    return design, issues + L.issues, L


def _draw(c: canvas.Canvas, L, preview: bool) -> None:
    for o in L.ops:
        y = lambda v: PAGE_H - v  # ops are top-down; PDF is bottom-up
        if isinstance(o, RectOp):
            if o.fill:
                c.setFillColor(HexColor(o.fill))
            if o.stroke:
                c.setStrokeColor(HexColor(o.stroke))
                c.setLineWidth(o.line_width)
            fill, stroke = int(bool(o.fill)), int(bool(o.stroke))
            if o.radius:
                c.roundRect(o.x, y(o.y + o.h), o.w, o.h, o.radius, stroke=stroke, fill=fill)
            else:
                c.rect(o.x, y(o.y + o.h), o.w, o.h, stroke=stroke, fill=fill)
        elif isinstance(o, LineOp):
            c.setStrokeColor(HexColor(o.color))
            c.setLineWidth(o.width)
            c.line(o.x1, y(o.y1), o.x2, y(o.y2))
        elif isinstance(o, PolyOp):
            c.setFillColor(HexColor(o.fill))
            p = c.beginPath()
            p.moveTo(o.points[0][0], y(o.points[0][1]))
            for px, py in o.points[1:]:
                p.lineTo(px, y(py))
            p.close()
            c.drawPath(p, stroke=0, fill=1)
        elif isinstance(o, TextOp):
            c.setFillColor(HexColor(o.color))
            c.setFont(o.font, o.size)
            if o.align == "center":
                c.drawCentredString(o.x, y(o.y), o.text)
            else:
                c.drawString(o.x, y(o.y), o.text)
    if preview:  # review aid only; never present in an export
        c.setStrokeColor(HexColor("#d00000"))
        c.setLineWidth(1.5)
        c.setDash(4, 3)
        for (mx, mt, mw, mh, _label) in L.marks:
            c.rect(mx - 2, y(mt + mh) - 2, mw + 4, mh + 4, stroke=1, fill=0)


def _pdf_bytes(design: dict, L, preview: bool) -> bytes:
    buf = io.BytesIO()
    # invariant=1 removes the creation date and random document id, so the same
    # design always produces byte-identical output.
    c = canvas.Canvas(buf, pagesize=(PAGE_W, PAGE_H), invariant=1, pageCompression=1,
                      initialFontName="FlyerSans", initialFontSize=12)
    c.setTitle(design["event"]["title"] or "Flyer")
    c.setAuthor("")
    c.setCreator("brief-to-flyer")
    c.setTrimBox((0, 0, PAGE_W, PAGE_H))
    _draw(c, L, preview)
    c.showPage()
    c.save()
    return buf.getvalue()


def export_pdf(design: dict) -> tuple[bytes, list[dict]]:
    """The only path to a PDF. Raises ExportBlocked if anything blocks printing.
    Returns (pdf_bytes, post-render check results)."""
    design, issues, L = analyse(design)
    if L is None or has_errors(issues):
        raise ExportBlocked(issues)
    pdf = _pdf_bytes(design, L, preview=False)
    checks = verify_pdf(pdf, design)
    failed = [k for k in checks if not k["ok"]]
    if failed:
        raise ExportBlocked([Issue("PDF_CHECK", "error", f"{k['name']}: {k['detail']}") for k in failed])
    return pdf, checks


def preview_png(design: dict, scale: float = 1.6) -> bytes:
    """What the PDF will look like, with overflowing blocks outlined in red.
    Works on drafts that cannot be exported yet."""
    import pypdfium2 as pdfium

    design, _issues, L = analyse(design)
    if L is None:
        raise ExportBlocked(_issues)
    pdf = _pdf_bytes(design, L, preview=True)
    page = pdfium.PdfDocument(pdf)[0]
    img = page.render(scale=scale).to_pil()
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()
