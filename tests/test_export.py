import io

import pytest
from pypdf import PdfReader

from flyer.design import DEFAULT_THEMES, apply_ops
from flyer.render import ExportBlocked, analyse, export_pdf
from flyer.verify import extract_text, verify_pdf
from tests.helpers import demo_design, set_event

MM = 72 / 25.4


def codes(design):
    return {i.code for i in analyse(design)[1] if i.severity == "error"}


def as_frame(d):
    ops = [{"op": "set", "path": "template", "value": "frame"}]
    ops += [{"op": "set", "path": f"theme.{k}", "value": v} for k, v in DEFAULT_THEMES["frame"].items()]
    return apply_ops(d, ops)[0]


@pytest.fixture(params=["band", "frame"])
def design(request):
    d = demo_design()
    return as_frame(d) if request.param == "frame" else d


# ---------------------------------------------------------------- dimensions + text

def test_exported_page_is_a5_portrait(design):
    pdf, checks = export_pdf(design)
    r = PdfReader(io.BytesIO(pdf))
    assert len(r.pages) == 1
    box = r.pages[0].mediabox
    assert float(box.width) / MM == pytest.approx(148, abs=0.1)
    assert float(box.height) / MM == pytest.approx(210, abs=0.1)
    assert all(c["ok"] for c in checks)


def test_pdf_contains_the_supplied_event_text(design):
    text = extract_text(export_pdf(design)[0])
    for needle in ["Repair Café", "Saturday 12 June", "10:00–14:00", "Rotterdam", "Free entry", "Bring one broken household item."]:
        assert needle in text, needle


def test_export_is_deterministic(design):
    assert export_pdf(design)[0] == export_pdf(design)[0]


def test_verifier_catches_text_missing_from_pdf():
    pdf = export_pdf(demo_design())[0]
    tampered = set_event(demo_design(), venue="Not In This PDF")
    bad = [c for c in verify_pdf(pdf, tampered) if not c["ok"]]
    assert bad and "venue" in bad[0]["detail"]


def test_verifier_catches_wrong_page_size():
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawString(100, 100, "x")
    c.save()
    failed = {k["name"] for k in verify_pdf(buf.getvalue(), demo_design()) if not k["ok"]}
    assert "page size is A5 portrait (148 x 210 mm)" in failed


# ---------------------------------------------------------------- accents

ACCENTED = "Crème brûlée & Zoë’s Köln – Łódź Šibenik Ñandú Ålesund"


def test_accented_characters_survive_into_the_pdf(design):
    d = set_event(design, title="Café Zoë – Łódź", venue="Théâtre de l’Œuvre", address="Rue Saint-Honoré 12, Ålesund",
                  details=[ACCENTED])
    pdf, _ = export_pdf(d)
    text = extract_text(pdf)
    for needle in ["Café Zoë – Łódź", "Théâtre de l’Œuvre", "Rue Saint-Honoré 12, Ålesund", ACCENTED]:
        assert needle in text, needle


def test_decomposed_unicode_is_normalised_not_lost():
    d = set_event(demo_design(), title="Café Noir")          # 'e' + combining acute
    pdf, _ = export_pdf(d)
    assert "Café Noir" in extract_text(pdf)


def test_unsupported_character_blocks_export():
    d = set_event(demo_design(), details=["Join us 日本 \U0001F600"])
    assert "GLYPH_MISSING" in codes(d)
    with pytest.raises(ExportBlocked):
        export_pdf(d)


# ---------------------------------------------------------------- long title / overflow

LONG_BUT_FITS = "The Extraordinarily Long Named International Neighbourhood Repair and Reuse Festival"


def test_long_title_shrinks_to_fit_and_is_reported(design):
    d = set_event(design, title=LONG_BUT_FITS)
    _, issues, L = analyse(d)
    assert not [i for i in issues if i.severity == "error"], issues
    assert L.info["title_size_pt"] < (44 if d["template"] == "band" else 40)
    assert any(i.code == "TITLE_SHRUNK" for i in issues)
    assert LONG_BUT_FITS in extract_text(export_pdf(d)[0])      # all of it, none truncated


def test_unfittable_title_blocks_export(design):
    d = set_event(design, title=" ".join(["Internationalisation"] * 6))   # 125 chars, wide words
    assert "OVERFLOW" in codes(d)
    with pytest.raises(ExportBlocked) as e:
        export_pdf(d)
    assert any(i.code == "OVERFLOW" and i.field == "title" for i in e.value.issues)


def test_single_unbreakable_word_blocks_export(design):
    d = set_event(design, title="Antidisestablishmentarianismologicalconference")
    assert "WORD_TOO_WIDE" in codes(d)
    with pytest.raises(ExportBlocked):
        export_pdf(d)


def test_pinned_title_size_is_not_auto_shrunk(design):
    d = apply_ops(set_event(design, title=LONG_BUT_FITS), [{"op": "set", "path": "layout.title_size_pt", "value": 40}])[0]
    assert "OVERFLOW" in codes(d)


def test_too_many_detail_lines_overflow_then_resolve(design):
    d = set_event(design, details=[f"Bring item number {i} for the repair volunteers to look at today" for i in range(8)])
    assert "OVERFLOW" in codes(d)
    with pytest.raises(ExportBlocked):
        export_pdf(d)
    fixed = set_event(d, details=d["event"]["details"][:2])
    assert codes(fixed) == set()
    export_pdf(fixed)


def test_missing_essential_blocks_export():
    d = set_event(demo_design(), start_time=None)
    with pytest.raises(ExportBlocked) as e:
        export_pdf(d)
    assert any(i.code == "MISSING_ESSENTIAL" for i in e.value.issues)


def test_city_only_is_exportable_with_a_warning():
    pdf, _ = export_pdf(demo_design())
    assert pdf.startswith(b"%PDF")
    assert any(i.code == "NO_VENUE" for i in analyse(demo_design())[1])


def test_low_contrast_theme_blocks_export():
    d = apply_ops(demo_design(), [{"op": "set", "path": "theme.primary", "value": "#f0f0f0"}])[0]   # white title on near-white
    assert "LOW_CONTRAST" in codes(d)
    with pytest.raises(ExportBlocked):
        export_pdf(d)


def test_schema_invalid_design_cannot_export():
    d = demo_design()
    d["event"]["start_time"] = "25:00"
    with pytest.raises(ExportBlocked):
        export_pdf(d)


def test_layout_stays_inside_safe_margins_for_a_full_flyer(design):
    d = set_event(design, venue="Bibliotheek Rotterdam Zuid", address="Hoofdstraat 5, 3011 AB", contact="repair@example.org",
                  details=["Bring one broken household item.", "Tea and coffee are free."])
    assert codes(d) == set()
    export_pdf(d)
