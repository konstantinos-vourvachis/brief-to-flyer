"""Independent checks on the finished PDF bytes (not on the layout ops)."""
from __future__ import annotations

import io
import re
import unicodedata

from .design import expected_texts

A5_MM = (148.0, 210.0)
TOL_MM = 0.2


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s)).strip()


def extract_text(pdf: bytes) -> str:
    from pdfminer.high_level import extract_text as _extract
    return _norm(_extract(io.BytesIO(pdf)))


def _embedded_fonts(reader) -> tuple[int, int]:
    total = embedded = 0
    res = reader.pages[0].get("/Resources", {})
    fonts = res.get("/Font", {})
    for ref in fonts.values():
        f = ref.get_object()
        descs = [f]
        if "/DescendantFonts" in f:
            descs = [d.get_object() for d in f["/DescendantFonts"]]
        for d in descs:
            total += 1
            fd = d.get("/FontDescriptor")
            if fd is not None and any(k in fd.get_object() for k in ("/FontFile", "/FontFile2", "/FontFile3")):
                embedded += 1
    return total, embedded


def verify_pdf(pdf: bytes, design: dict) -> list[dict]:
    from pypdf import PdfReader

    out = []

    def add(name, ok, detail):
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    reader = PdfReader(io.BytesIO(pdf))
    add("one page", len(reader.pages) == 1, f"{len(reader.pages)} page(s)")
    page = reader.pages[0]
    w_mm = float(page.mediabox.width) * 25.4 / 72
    h_mm = float(page.mediabox.height) * 25.4 / 72
    add("page size is A5 portrait (148 x 210 mm)",
        abs(w_mm - A5_MM[0]) <= TOL_MM and abs(h_mm - A5_MM[1]) <= TOL_MM,
        f"MediaBox is {w_mm:.2f} x {h_mm:.2f} mm (tolerance {TOL_MM} mm)")
    trim = page.trimbox
    add("TrimBox equals MediaBox",
        all(abs(float(a) - float(b)) < 0.01 for a, b in zip(trim, page.mediabox)),
        "TrimBox declared and identical to MediaBox (no bleed)")
    rot = page.get("/Rotate", 0)
    add("no page rotation", rot in (0, None), f"/Rotate {rot}")
    total, emb = _embedded_fonts(reader)
    add("all fonts embedded", total > 0 and total == emb, f"{emb} of {total} fonts embedded")
    res = page.get("/Resources", {})
    xobj = res.get("/XObject")
    add("no raster images", not xobj, "vector and text only; no image resolution to check")

    text = extract_text(pdf)
    missing = [(f, t) for f, t in expected_texts(design) if _norm(t) not in text]
    add("every supplied text item is in the PDF text layer", not missing,
        "all %d items found" % len(expected_texts(design)) if not missing
        else "missing: " + "; ".join(f"{f}={t[:40]!r}" for f, t in missing))
    return out
