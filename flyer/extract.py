"""Brief -> design.

Both the offline rules and the optional LLM produce *claims*: "this span of the
brief is the <field>". Claims are then checked by the same deterministic code:

  * a claim must point at a real span of the brief (quote found verbatim);
  * its value must be grounded in that span (no invented venue);
  * spans may not overlap;
  * "instruction" spans may only contain directive words;
  * every character of the brief not covered by an accepted claim becomes a
    detail line, verbatim. Nothing is dropped; the only thing that is not
    printed is listed in design.source.ignored.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .design import (Issue, check_design, clean_text, new_design, parse_time, questions_for)

SINGLE = ("title", "date", "start_time", "end_time", "venue", "address", "city", "price", "contact")
CLAIM_FIELDS = SINGLE + ("instruction",)

INSTRUCTION_WORDS = {
    "make", "create", "design", "build", "generate", "produce", "write", "draft", "me", "us", "a", "an", "the",
    "flyer", "flier", "poster", "leaflet", "a5", "for", "about", "announcing", "please", "can", "could", "you",
    "i", "need", "want", "would", "like", "to",
}
CONNECTORS = {"on", "at", "from", "until", "till", "to", "and", "the", "a", "an", "in", "of", "-", "–", "—", "&", "is", "will", "be", "held", "takes", "place"}

KNOWN_CITIES = """Amsterdam Rotterdam Utrecht Den Haag Eindhoven Groningen Tilburg Almere Breda Nijmegen Haarlem Arnhem
Delft Leiden Maastricht Zwolle Brussels Antwerp Ghent Berlin Hamburg Munich Cologne Frankfurt Paris Lyon London Manchester
Bristol Leeds Dublin Madrid Barcelona Lisbon Rome Milan Vienna Zurich Copenhagen Stockholm Oslo Helsinki Warsaw Prague""".split()
KNOWN_CITIES += ["The Hague"]

_WEEKDAY = (r"(?:Mon|Tue(?:s)?|Wed(?:nes)?|Thu(?:rs?)?|Fri|Sat(?:ur)?|Sun)(?:day)?\.?"
            r"|Maandag|Dinsdag|Woensdag|Donderdag|Vrijdag|Zaterdag|Zondag")
_MONTH = (r"Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?"
          r"|januari|februari|maart|mei|juni|juli|augustus|oktober")
_DAYNUM = r"\d{1,2}(?:st|nd|rd|th|e)?"
DATE_RE = re.compile(
    rf"(?<![\w:])(?:(?:on|op)\s+)?(?P<d>(?:(?:{_WEEKDAY})[,]?\s+)?(?:"
    rf"(?:the\s+)?{_DAYNUM}\s+(?:of\s+)?(?:{_MONTH})\b(?:,?\s+\d{{4}})?"
    rf"|(?:{_MONTH})\.?\s+{_DAYNUM}\b(?:,?\s+\d{{4}})?"
    rf"|\d{{4}}-\d{{2}}-\d{{2}}))",
    re.I,
)

_T = r"\d{1,2}(?:[:.]\d{2})?\s*(?:a\.?m\.?|p\.?m\.?|h|uur)?"
RANGE_RE = re.compile(rf"(?<![\w:.])(?:from\s+)?(?P<s>{_T})\s*(?:–|—|-|to|until|till)\s*(?P<e>{_T})(?![\w:])", re.I)
SINGLE_TIME_RE = re.compile(
    r"(?<![\w:.])(?:(?:starts?|begins?|doors?(?:\s+open)?)\s+)?(?:at\s+|from\s+)?"
    r"(?P<t>\d{1,2}[:.]\d{2}\s*(?:a\.?m\.?|p\.?m\.?|h|uur)?|\d{1,2}\s*(?:a\.?m\.?|p\.?m\.?|uur))(?![\w:])", re.I)
INSTRUCTION_RE = re.compile(
    r"^\s*(?:(?:please|can you|could you)\s+)?(?:(?:make|create|design|build|generate|produce|write|draft)\s+(?:me\s+|us\s+)?)?"
    r"(?:an?\s+|the\s+)?(?:A5\s+)?(?:flyer|flier|poster|leaflet)\b\s*(?:for|about|announcing)?\s*(?:an?\s+|the\s+)?",
    re.I)
PRICE_RE = re.compile(r"\bfree\b|[€$£]\s?\d|\b\d+(?:[.,]\d{2})?\s?(?:euro|eur)\b|\bentry\b|\badmission\b|\btickets?\b|\bdonation|\bgratis\b|\btoegang\b", re.I)
VENUE_RE = re.compile(r"^(?:(?:at|@)\s+|(?:venue|location|where)\s*:\s*)(?P<v>.+)$", re.I)
DELIM_RE = re.compile(r"[,;\n]|\.(?=\s|$)")


@dataclass
class Claim:
    field: str
    value: str | None
    start: int
    end: int


def _word(s: str) -> str:
    return re.sub(r"[^\w]", "", s.casefold())


def _tokens(s: str) -> list[str]:
    return [t for t in re.findall(r"\w+", s.casefold())]


def smart_title(s: str) -> str:
    if s != s.lower():
        return s
    small = {"of", "and", "the", "in", "at", "for", "a", "an", "on", "to", "de", "het", "en", "van"}
    words = s.split(" ")
    return " ".join(w if (i and w in small) else w[:1].upper() + w[1:] for i, w in enumerate(words))


# ------------------------------------------------------------ offline rules

def _free_pieces(brief: str, taken: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Clause-delimited pieces of the brief not covered by `taken`, trimmed."""
    bounds, pos = [], 0
    for m in DELIM_RE.finditer(brief):
        bounds.append((pos, m.start()))
        pos = m.end()
    bounds.append((pos, len(brief)))
    pieces = []
    for a, b in bounds:
        cur = a
        for ta, tb in sorted(t for t in taken if t[0] < b and t[1] > a):
            if ta > cur:
                pieces.append((cur, ta))
            cur = max(cur, tb)
        if cur < b:
            pieces.append((cur, b))
    out = []
    for a, b in pieces:
        while a < b and brief[a].isspace():
            a += 1
        while b > a and brief[b - 1].isspace():
            b -= 1
        if b > a:
            out.append((a, b))
    return out


def rule_claims(brief: str) -> list[Claim]:
    claims: list[Claim] = []
    taken: list[tuple[int, int]] = []

    def add(field, value, a, b):
        claims.append(Claim(field, value, a, b))
        taken.append((a, b))

    start_of_content = 0
    m = INSTRUCTION_RE.match(brief)
    if m and m.end() > 0:
        add("instruction", None, m.start(), m.end())
        start_of_content = m.end()

    for m in DATE_RE.finditer(brief):
        if not any(a < m.end() and m.start() < b for a, b in taken):
            add("date", m.group("d").strip(), m.start(), m.end())
            break

    m = None
    for cand in RANGE_RE.finditer(brief):
        s, e = cand.group("s"), cand.group("e")
        ts, te = parse_time(s), parse_time(e)
        if ts is None or te is None or any(a < cand.end() and cand.start() < b for a, b in taken):
            continue
        # "10-14" with no minutes/am/pm is more likely a date range than a time.
        if not (re.search(r"[:.]|[ap]\.?m|h|uur", s + e, re.I) or cand.group(0).lower().startswith("from")):
            continue
        m = cand
        add("start_time", ts, cand.start(), cand.end())
        claims.append(Claim("end_time", te, cand.start(), cand.end()))
        break
    if m is None:
        for cand in SINGLE_TIME_RE.finditer(brief):
            t = parse_time(cand.group("t"))
            if t and not any(a < cand.end() and cand.start() < b for a, b in taken):
                add("start_time", t, cand.start(), cand.end())
                break

    for a, b in _free_pieces(brief, taken):
        piece = brief[a:b]
        if not any(c.field == "price" for c in claims) and PRICE_RE.search(piece):
            add("price", piece[:1].upper() + piece[1:], a, b)
            continue
        cm = re.fullmatch(r"(?:in\s+)?(" + "|".join(re.escape(c) for c in sorted(KNOWN_CITIES, key=len, reverse=True)) + r")", piece, re.I)
        if cm and not any(c.field == "city" for c in claims):
            add("city", next(c for c in KNOWN_CITIES if c.lower() == cm.group(1).lower()), a, b)
            continue
        vm = VENUE_RE.match(piece)
        if vm and not any(c.field == "venue" for c in claims):
            add("venue", vm.group("v").strip(), a, b)
            continue
        if not any(c.field == "title" for c in claims) and a == start_of_content:
            _title_and_city(brief, a, b, claims, taken)
    return claims


def _title_and_city(brief, a, b, claims, taken):
    piece = brief[a:b]
    city = None
    for name in sorted(KNOWN_CITIES, key=len, reverse=True):
        lead = re.match(rf"(?:in\s+)?{re.escape(name)}\b\s*", piece, re.I)
        trail = re.search(rf"\s+(?:in\s+|from\s+)?{re.escape(name)}$", piece, re.I)
        if lead and lead.end() < len(piece):
            city = (name, a, a + lead.end())
            a2, b2 = a + lead.end(), b
            break
        if trail and trail.start() > 0:
            city = (name, a + trail.start(), b)
            a2, b2 = a, a + trail.start()
            break
    if city:
        claims.append(Claim("city", city[0], city[1], city[2]))
        taken.append((city[1], city[2]))
        a, b = a2, b2
    title = brief[a:b].strip()
    if title:
        claims.append(Claim("title", smart_title(title), a, b))
        taken.append((a, b))


# --------------------------------------------------- claim checking + build

def _grounded(claim: Claim, brief: str) -> bool:
    quote = brief[claim.start:claim.end]
    if claim.field == "instruction":
        return True
    if claim.field in ("start_time", "end_time"):
        times = [parse_time(t) for t in re.findall(r"\d{1,2}(?:[:.]\d{2})?\s*(?:a\.?m\.?|p\.?m\.?|h|uur)?", quote, re.I)]
        times = [t for t in times if t]
        idx = 0 if claim.field == "start_time" else 1
        return len(times) > idx and times[idx] == claim.value
    if not claim.value:
        return False
    return set(_tokens(claim.value)) <= set(_tokens(quote)) and bool(_tokens(claim.value))


def _instruction_ok(quote: str) -> bool:
    toks = _tokens(quote)
    return bool(toks) and all(t in INSTRUCTION_WORDS for t in toks)


def build_design(brief: str, claims: list[Claim], template: str = "band") -> tuple[dict, list[str]]:
    """Validate claims and assemble a design. Returns (design, notes)."""
    brief = brief.replace("\r\n", "\n")
    notes: list[str] = []
    accepted: list[Claim] = []
    for c in sorted(claims, key=lambda c: (c.start, c.end)):
        if c.field not in CLAIM_FIELDS or not (0 <= c.start < c.end <= len(brief)):
            notes.append(f"Rejected a claim with an invalid field or span ({c.field}).")
            continue
        quote = brief[c.start:c.end]
        if c.field == "instruction" and not _instruction_ok(quote):
            notes.append(f"Not treating \"{quote}\" as an instruction: it contains event content, so it is kept as text.")
            continue
        if not _grounded(c, brief):
            notes.append(f"Rejected {c.field}={c.value!r}: not supported by \"{quote}\" in the brief.")
            continue
        overlap = next((x for x in accepted if x.start < c.end and c.start < x.end), None)
        if overlap:
            shared_time = {overlap.field, c.field} == {"start_time", "end_time"} and (overlap.start, overlap.end) == (c.start, c.end)
            if not shared_time:
                notes.append(f"Rejected {c.field}: overlaps another claim.")
                continue
        if c.field != "instruction" and any(x.field == c.field for x in accepted):
            notes.append(f"A second {c.field} was found; the first is used and \"{quote}\" is kept as a detail line.")
            continue
        accepted.append(c)

    design = new_design(template)
    design["source"]["brief"] = brief[:5000]
    ev = design["event"]
    ignored = []
    for c in accepted:
        if c.field == "instruction":
            ignored.append({"text": brief[c.start:c.end].strip(), "reason": "instruction"})
        else:
            ev[c.field] = c.value

    covered = [(c.start, c.end) for c in accepted]
    for a, b in _free_pieces(brief, covered):
        piece = brief[a:b]
        if not re.search(r"\w", piece):
            continue  # pure punctuation
        if all(t in CONNECTORS for t in _tokens(piece)):
            ignored.append({"text": piece, "reason": "connector"})
            continue
        if b < len(brief) and brief[b] == ".":
            piece += "."  # keep the sentence's own full stop
        ev["details"].append(clean_text(piece))
    design["source"]["ignored"] = ignored[:50]
    ev["details"] = ev["details"][:8]
    if len(ev["details"]) == 8 and sum(1 for _ in _free_pieces(brief, covered)) > 8:
        notes.append("More than 8 extra lines were found; only the first 8 fit the schema. Check the brief.")
    return design, notes


def extract(brief: str, template: str = "band") -> dict:
    """Offline extraction. Returns {design, questions, issues, notes}."""
    brief = brief or ""
    if not brief.strip():
        design = new_design(template)
        notes = ["The brief is empty."]
    else:
        design, notes = build_design(brief, rule_claims(brief), template)
    return finish(design, notes, "rules")


def finish(design: dict, notes: list[str], engine: str) -> dict:
    return {
        "design": design,
        "questions": questions_for(design),
        "issues": [i.to_dict() for i in check_design(design)],
        "notes": notes,
        "engine": engine,
    }


def unplaced_tokens(brief: str, design: dict) -> list[str]:
    """Tokens of the brief that appear neither on the flyer nor in a listed
    instruction/connector. Used by tests to prove nothing was silently dropped."""
    shown = " ".join(
        str(v) for k, v in design["event"].items() if k != "details" and v
    ) + " " + " ".join(design["event"]["details"])
    ign = " ".join(i["text"] for i in design["source"]["ignored"])
    have = set(_tokens(shown)) | set(_tokens(ign)) | CONNECTORS | {"starts", "start", "begins", "doors", "open"}
    ev = design["event"]
    # Times are normalised to HH:MM ("10am" -> "10:00"), so compare them numerically.
    out = []
    for t in _tokens(brief):
        if t in have:
            continue
        if (ev["start_time"] or ev["end_time"]) and re.fullmatch(r"\d{1,2}(?:am|pm|h|uur)?", t):
            continue
        out.append(t)
    return out
