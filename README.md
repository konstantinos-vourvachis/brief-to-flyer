# Brief to Flyer

Turns a short event brief into an editable **A5 portrait flyer** and exports a PDF.
Python, a validated JSON design schema, two original templates, and a deterministic renderer.
An LLM is optional: it may *propose* extracted details and a look, but it never draws anything and
everything it returns is validated by the same code as the offline path.

## Sample

Brief ([`samples/repair_cafe.brief.txt`](samples/repair_cafe.brief.txt)):

> Make an A5 flyer for a Rotterdam repair café, Saturday 12 June, 10:00–14:00, free entry. Bring one broken household item.

| Download | What it is |
|---|---|
| [`samples/repair_cafe.pdf`](samples/repair_cafe.pdf) | Result, `band` template (A5, 148 × 210 mm) |
| [`samples/repair_cafe.frame.pdf`](samples/repair_cafe.frame.pdf) | Same design, `frame` template |
| [`samples/repair_cafe.after-followup.pdf`](samples/repair_cafe.after-followup.pdf) | After the follow-up "Change the start time to 11:00." |
| [`samples/repair_cafe.design.json`](samples/repair_cafe.design.json) | The design JSON that produced the first PDF |

![band template](samples/repair_cafe.png) ![frame template](samples/repair_cafe.frame.png)

What the extractor did with that brief, and what it deliberately did *not* do:

* **Title** "Repair Café", **city** Rotterdam (moved out of the title into the location block), date, start/end time, price "Free entry",
  and "Bring one broken household item." as a detail line, verbatim.
* **No venue was supplied, so none is invented.** The flyer shows the city only and the UI raises a *warning*
  ("Readers will not know where to go"). A missing title, date, start time, or location (venue *or* city) is a blocking *error*
  and the UI asks for it.
* "Make an A5 flyer for a" is the only text not printed. It is listed in `source.ignored` with its reason, so nothing is dropped silently.
* The brief gives no year. The flyer prints "Saturday 12 June" as written. (It is a Saturday in 2027, not 2026; this is **not** checked.)

## Run

```bash
pip install -r requirements.txt        # reportlab, jsonschema, pypdf, pdfminer.six, pypdfium2, Pillow, pytest
python -m flyer 8000                   # http://127.0.0.1:8000  (localhost only)
python -m pytest                       # 82 tests
python scripts/build_sample.py         # regenerates samples/
```

Click **Load offline sample** for the demo without typing. Everything works with no network and no API key.
To enable the LLM: `export ANTHROPIC_API_KEY=...` (optionally `FLYER_LLM_MODEL`) before starting, then tick "use LLM".

## How it works

```
brief ──► claims (rules or LLM) ──► shared validation ──► design JSON ──► layout (pure fn) ──► issues ─┬─► PDF
                                    grounding, overlap,    schema +        ops + overflow,         │   (blocked while any
                                    gaps → detail lines    completeness    margins, contrast…      │    error exists)
follow-up / field edit ──► edit ops ──► apply_ops on a copy ──► diff ──────────────────────────────┘
```

* **Design schema** — [`flyer/design.schema.json`](flyer/design.schema.json) (JSON Schema 2020-12, `additionalProperties: false`
  everywhere). Essential event fields may be `null` in a draft; the completeness check turns that into a blocking issue.
* **Templates** — `band` (bold colour block, sans, left-aligned) and `frame` (double border, serif, centred). Both are original geometry in `flyer/layout.py`; fonts are bundled Liberation Sans/Serif (SIL OFL, licence in `flyer/fonts/`).
* **Renderer** — `flyer/layout.py` measures text with the same font metrics the PDF uses and emits drawing ops; `flyer/render.py` draws them. No randomness, no timestamps: identical designs give byte-identical PDFs (tested).
* **LLM (optional)** — `flyer/llm.py`. For extraction it returns *claims* `{field, value, quote}`. A claim is rejected unless the quote is found verbatim in the brief and the value only uses words from that quote, so it cannot supply a venue the brief does not contain. It cannot mark real content as an "instruction" (instruction spans may only contain directive words). Any brief text it does not claim is kept as detail lines. For layout it may choose template/colours; for follow-ups it may propose edit ops. All of that passes through the schema, `apply_ops`, and the contrast/overflow checks. On any failure it falls back to the offline rules and says so.
* **Follow-ups and edits** — every change goes through `apply_ops`, which works on a copy, touches only the named paths, and returns the exact list of changed leaf values (shown in the UI, highlighted per field). "Change the start time to 11:00." changes `event.start_time` and nothing else (tested by full-document equality). Ambiguous requests ("change the time") ask a question instead of guessing. Invalid values change nothing.

## Print checks

### Performed by the exporter (any *error* blocks export; the PDF is not produced)

Before rendering, on the design and layout:

1. **Schema**: types, enums, `HH:MM` times, `#rrggbb` colours, length limits, no control characters/newlines in single-line fields.
2. **Essential details present**: title, date, start time, and a venue or city.
3. **No text overflow**: every wrapped block must fit its box (title box) or the space above the bottom margin. The title auto-shrinks from 44 pt to 26 pt (`band`) or 40 pt to 24 pt (`frame`) and reports it as info; below the minimum it is an error. A pinned `title_size_pt` is never auto-shrunk. Text is never clipped, truncated, or broken mid-word.
4. **No over-wide word**: a single word wider than its column is an error.
5. **Glyph coverage**: every character must exist in the bundled font (otherwise it would print blank). Latin with diacritics (é ö Ł Š Å …) is covered; CJK and emoji are not and are blocked.
6. **Safe margins** (approximate glyph box = baseline − 0.22·size … baseline + 0.78·size): text ≥ 10 mm from the trim edge; any rule/shape/fill ≥ 6 mm from it.
7. **Contrast**: each text colour against the colour it sits on must reach 4.5:1 (3:1 for text ≥ 18 pt, or bold ≥ 14 pt).
8. **Minimum sizes**: text ≥ 9 pt, rules ≥ 0.5 pt. (With the current templates and the schema's 12 pt title floor these are regression guards; they cannot trigger today.)

After rendering, on the PDF bytes themselves (independent of the layout code):

9. exactly **one page**; `MediaBox` = **148 × 210 mm ± 0.2 mm**; `TrimBox` present and equal to the MediaBox; no page rotation;
10. **all fonts embedded**; **no raster images** (so there is no image resolution to check);
11. **every supplied text item** (title, date, time range, venue, address, city, price, contact, each detail line) is found in the text extracted from the PDF.

Warnings and info that do *not* block: no venue/address (city only); end time not after start time (could be overnight); title shrunk.

### Still requires a human

* **Colour.** Output is RGB (PDF `DeviceRGB`). There is no CMYK conversion, ICC profile, or PDF/X, no spot colours, no ink-coverage check. Colours will shift on a press; proof it.
* **Bleed and trim.** The PDF is exactly trim size with **no bleed and no crop marks**. Templates therefore keep all ink ≥ 6 mm inside the edge, so you cannot get an edge-to-edge colour field without changing the templates. Check what your printer wants.
* **Printer limits.** The 6 mm/10 mm margins are my choice, not your printer's. Office printers' unprintable margins differ, and "fit to page" scaling at print time defeats the A5 size: print at 100 %.
* **Content truth.** Nothing checks that the date, weekday, time, venue, price or contact are correct or that "Saturday 12 June" matches the year you mean. Spelling and grammar are not checked.
* **Design quality.** Legibility at reading distance, balance, and whether a sparse flyer (the demo leaves the lower quarter empty) looks good are judgement calls. The layout is functional, not designer-grade.
* **Contrast** is computed from the declared colours only, not from a rendered proof.
* **Text-layer order and accessibility.** Extraction proves the text is present, not that a screen reader reads it in a sensible order. No tagged-PDF structure.

## Known limits

* The offline extractor is rule-based: English and some Dutch dates/months, a built-in list of ~50 cities (an unknown city is not recognised, so the app asks for a location instead of guessing), prices recognised by keyword (free, €, entry, tickets…). Without a "make a flyer for…" prefix it treats the first clause as the title, which can be wrong; it is visible and editable. Unrecognised clauses become detail lines (max 8), never discarded.
* A bare "10-14" is not read as a time (it is ambiguous with a date range); the app asks for the start time.
* The offline follow-up grammar is narrow: `change/set <field> to <value>`, `remove <field>`, `add a detail: …`, `use the frame template`. Anything else changes nothing and says so. Freer phrasing needs the LLM.
* **The live LLM path has not been run against the real API** in the environment this was built in (no key, no network). The prompts, the HTTP call, and the parsing are untested against a live model; the tests mock the model and prove what happens to arbitrary replies, including invented venues, hidden content, malformed JSON, bad layouts and transport failure.
* Single flyer, single page, no image upload, no undo history (the diff shows what the last edit changed).
* The server is a stdlib HTTP server bound to 127.0.0.1 with no auth; it is a local tool, not a deployable service.
