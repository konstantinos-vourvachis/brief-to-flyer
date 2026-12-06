"""Follow-up instructions ("Change the start time to 11:00") -> edit ops.

The offline parser is deliberately narrow: it understands "change/set X to Y",
"remove X", "add a detail: ...", and "use the frame template". Anything it
does not understand changes nothing and says so. The optional LLM may propose
ops for freer phrasing, but its ops go through exactly the same `apply_ops`.
"""
from __future__ import annotations

import re

from .design import EditError, apply_ops, parse_time

FIELD_WORDS = {
    "start time": "event.start_time", "starting time": "event.start_time", "start": "event.start_time",
    "end time": "event.end_time", "finish time": "event.end_time", "end": "event.end_time",
    "date": "event.date", "day": "event.date",
    "title": "event.title", "name": "event.title", "heading": "event.title",
    "venue": "event.venue", "address": "event.address", "city": "event.city", "town": "event.city",
    "price": "event.price", "cost": "event.price", "entry": "event.price", "admission": "event.price",
    "contact": "event.contact",
}
AMBIGUOUS = {
    "time": ("Do you mean the start time or the end time?", ["event.start_time", "event.end_time"]),
    "location": ("Do you mean the venue or the city?", ["event.venue", "event.city"]),
    "place": ("Do you mean the venue or the city?", ["event.venue", "event.city"]),
    "where": ("Do you mean the venue or the city?", ["event.venue", "event.city"]),
}
_FIELD_ALT = "|".join(sorted(list(FIELD_WORDS) + list(AMBIGUOUS), key=len, reverse=True))
SET_RE = re.compile(rf"^\s*(?:please\s+)?(?:change|set|update|make|move|switch|edit)\s+(?:the\s+)?(?P<f>{_FIELD_ALT})\s+(?:to|as|=)\s+(?P<v>.+?)\s*[.!]?\s*$", re.I)
CLEAR_RE = re.compile(rf"^\s*(?:please\s+)?(?:remove|delete|clear|drop)\s+(?:the\s+)?(?P<f>{_FIELD_ALT})\s*[.!]?\s*$", re.I)
ADD_RE = re.compile(r"^\s*(?:please\s+)?add\s+(?:a\s+)?(?:detail|line|note)\s*[:\-]?\s*(?P<v>.+?)\s*$", re.I)
TEMPLATE_RE = re.compile(r"^\s*(?:please\s+)?(?:use|switch to|change to|try)\s+(?:the\s+)?(?P<t>band|frame)(?:\s+template)?\s*[.!]?\s*$", re.I)


def parse_followup(text: str) -> dict:
    """Returns {"ops": [...], "question": str|None, "error": str|None}."""
    if m := TEMPLATE_RE.match(text):
        return {"ops": [{"op": "set", "path": "template", "value": m.group("t").lower()}], "question": None, "error": None}
    if m := ADD_RE.match(text):
        return {"ops": [{"op": "add_detail", "value": m.group("v").strip().strip("\"'")}], "question": None, "error": None}
    if m := CLEAR_RE.match(text):
        key = m.group("f").lower()
        if key in AMBIGUOUS:
            return {"ops": [], "question": AMBIGUOUS[key][0], "error": None}
        path = FIELD_WORDS[key]
        if path in ("event.title", "event.date", "event.start_time"):
            pass  # allowed: it becomes a blocking "missing essential" until re-supplied
        return {"ops": [{"op": "clear", "path": path}], "question": None, "error": None}
    if m := SET_RE.match(text):
        key, value = m.group("f").lower(), m.group("v").strip().strip("\"'")
        if key in AMBIGUOUS:
            q, paths = AMBIGUOUS[key]
            return {"ops": [], "question": f"{q} Say e.g. \"change the {'start time' if key == 'time' else 'venue'} to {value}\".", "error": None}
        path = FIELD_WORDS[key]
        if path.endswith("_time") and parse_time(value) is None:
            return {"ops": [], "question": None, "error": f"'{value}' is not a time I can read (try 11:00). Nothing was changed."}
        return {"ops": [{"op": "set", "path": path, "value": value}], "question": None, "error": None}
    return {"ops": [], "question": None,
            "error": "I did not understand that follow-up, so nothing was changed. Try: \"Change the start time to 11:00\", "
                     "\"Remove the price\", \"Add a detail: Tea is free\", or edit a field directly."}


def apply_followup(design: dict, text: str, llm_ops: list[dict] | None = None) -> dict:
    """Apply a follow-up. Always returns {design, changes, question, error}; the
    design is untouched unless the edit applied cleanly."""
    parsed = parse_followup(text) if llm_ops is None else {"ops": llm_ops, "question": None, "error": None}
    if parsed["question"] or parsed["error"] or not parsed["ops"]:
        return {"design": design, "changes": [], "question": parsed["question"], "error": parsed["error"]}
    try:
        new, changes = apply_ops(design, parsed["ops"])
    except EditError as e:
        return {"design": design, "changes": [], "question": None, "error": f"{e}. Nothing was changed."}
    return {"design": new, "changes": changes, "question": None, "error": None}
