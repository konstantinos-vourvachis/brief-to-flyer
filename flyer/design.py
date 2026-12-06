"""The design document: schema validation, completeness, edits and diffs.

A design is plain JSON (see design.schema.json). Everything that changes a
design goes through `apply_ops`, which works on a copy, touches only the
paths it is told to touch, and reports exactly which leaf values changed.
"""
from __future__ import annotations

import copy
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA = json.loads((Path(__file__).with_name("design.schema.json")).read_text("utf-8"))
_VALIDATOR = Draft202012Validator(SCHEMA)

TEXT_FIELDS = ("title", "date", "venue", "address", "city", "price", "contact")
TIME_FIELDS = ("start_time", "end_time")
EVENT_FIELDS = ("title", "date", "start_time", "end_time", "venue", "address", "city", "price", "contact")

DEFAULT_THEMES = {
    "band": {"primary": "#12594a", "accent": "#f2b134", "ink": "#16202a"},
    "frame": {"primary": "#7a2e3a", "accent": "#d9b66a", "ink": "#2a2118"},
}

# What a flyer cannot go to print without. "location" is satisfied by a venue
# or a city; we never guess either one.
ESSENTIAL_QUESTIONS = {
    "title": "What is the event called?",
    "date": "What date is the event? (e.g. Saturday 12 June)",
    "start_time": "What time does it start? (e.g. 10:00)",
    "location": "Where is it? Give a venue and/or a city - I will not guess one.",
}


@dataclass
class Issue:
    code: str
    severity: str  # "error" blocks export; "warning" and "info" do not
    message: str
    field: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def has_errors(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)


# ---------------------------------------------------------------- creation

def new_design(template: str = "band") -> dict:
    return {
        "schema_version": 1,
        "page": {"size": "A5", "orientation": "portrait"},
        "template": template,
        "theme": dict(DEFAULT_THEMES[template]),
        "layout": {"title_size_pt": None},
        "event": {**{k: None for k in EVENT_FIELDS}, "details": []},
        "source": {"brief": None, "ignored": []},
    }


def clean_text(value: Any) -> Any:
    """NFC-normalise and collapse whitespace; empty -> None. Canonically
    equivalent Unicode, so what is printed is what was supplied."""
    if not isinstance(value, str):
        return value
    value = unicodedata.normalize("NFC", value)
    value = re.sub(r"[ \t\r\n ]+", " ", value).strip()
    return value or None


def normalise(design: dict) -> dict:
    """Return a copy with all strings cleaned. Never adds or removes content."""
    d = copy.deepcopy(design)
    ev = d.get("event")
    if isinstance(ev, dict):
        for k in EVENT_FIELDS:
            if k in ev:
                ev[k] = clean_text(ev[k])
        if isinstance(ev.get("details"), list):
            ev["details"] = [t for t in (clean_text(x) for x in ev["details"]) if t is not None]
    return d


# --------------------------------------------------------------- validation

def validate_schema(design: Any) -> list[Issue]:
    issues = []
    for err in sorted(_VALIDATOR.iter_errors(design), key=lambda e: list(map(str, e.absolute_path))):
        path = ".".join(str(p) for p in err.absolute_path) or "(root)"
        issues.append(Issue("SCHEMA", "error", f"{path}: {err.message[:200]}", path))
    return issues


def has_location(event: dict) -> bool:
    return bool(event.get("venue") or event.get("city"))


def missing_essentials(design: dict) -> list[str]:
    ev = design["event"]
    missing = [k for k in ("title", "date", "start_time") if not ev.get(k)]
    if not has_location(ev):
        missing.append("location")
    return missing


def questions_for(design: dict) -> list[dict]:
    return [{"field": f, "question": ESSENTIAL_QUESTIONS[f]} for f in missing_essentials(design)]


def check_design(design: dict) -> list[Issue]:
    """Schema + completeness + soft content warnings (no layout; see layout.py)."""
    issues = validate_schema(design)
    if has_errors(issues):
        return issues
    for f in missing_essentials(design):
        issues.append(Issue("MISSING_ESSENTIAL", "error", ESSENTIAL_QUESTIONS[f], f))
    ev = design["event"]
    if has_location(ev) and not ev["venue"]:
        issues.append(Issue("NO_VENUE", "warning",
                            "No venue or street address was supplied, so the flyer shows the city only. "
                            "Readers will not know where to go.", "venue"))
    if ev["start_time"] and ev["end_time"] and ev["end_time"] <= ev["start_time"]:
        issues.append(Issue("TIME_ORDER", "warning",
                            f"End time {ev['end_time']} is not after start time {ev['start_time']}. "
                            "Fine for an overnight event; otherwise fix it.", "end_time"))
    return issues


# -------------------------------------------------------------- time parsing

_TIME_RE = re.compile(r"^\s*(\d{1,2})(?:[:.](\d{2}))?\s*(a\.?m\.?|p\.?m\.?|h|uur)?\s*$", re.I)


def parse_time(text: str) -> str | None:
    """'11', '11:00', '11.30', '2pm', '14h' -> 'HH:MM'; None if not a time."""
    m = _TIME_RE.match(text or "")
    if not m:
        return None
    h, mi, suffix = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower().replace(".", "")
    if mi > 59:
        return None
    if suffix in ("am", "pm"):
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if suffix == "pm" else 0)
    if h > 23:
        return None
    return f"{h:02d}:{mi:02d}"


# ------------------------------------------------------------------- diffing

def flatten(design: dict) -> dict[str, Any]:
    out: dict[str, Any] = {}

    def walk(prefix: str, v: Any) -> None:
        if isinstance(v, dict):
            for k, x in v.items():
                walk(f"{prefix}.{k}" if prefix else k, x)
        elif isinstance(v, list):
            if prefix == "source.ignored":
                out[prefix] = v
            else:
                out[f"{prefix}.length"] = len(v)
                for i, x in enumerate(v):
                    walk(f"{prefix}[{i}]", x)
        else:
            out[prefix] = v

    walk("", design)
    return out


def diff(old: dict, new: dict) -> list[dict]:
    a, b = flatten(old), flatten(new)
    changes = []
    for path in sorted(set(a) | set(b)):
        if path.endswith(".length"):
            continue  # implied by the item entries
        if a.get(path) != b.get(path):
            changes.append({"path": path, "before": a.get(path), "after": b.get(path)})
    return changes


# --------------------------------------------------------------------- edits

_SET_PATHS = re.compile(
    r"^(event\.(title|date|start_time|end_time|venue|address|city|price|contact)"
    r"|template|theme\.(primary|accent|ink)|layout\.title_size_pt)$"
)


class EditError(ValueError):
    pass


def _get_parent(d: dict, path: str):
    parts = path.split(".")
    for p in parts[:-1]:
        d = d[p]
    return d, parts[-1]


def apply_ops(design: dict, ops: list[dict]) -> tuple[dict, list[dict]]:
    """Apply edit ops to a copy. Returns (new_design, changes).

    ops: {"op":"set","path":...,"value":...} | {"op":"clear","path":...}
         | {"op":"add_detail","value":...} | {"op":"set_detail","index":n,"value":...}
         | {"op":"remove_detail","index":n}
    Raises EditError (and changes nothing) on any invalid op.
    """
    new = copy.deepcopy(design)
    for op in ops:
        kind = op.get("op")
        if kind in ("set", "clear"):
            path = op.get("path", "")
            if not _SET_PATHS.match(path):
                raise EditError(f"'{path}' is not an editable field")
            parent, key = _get_parent(new, path)
            if kind == "clear":
                if path in ("template",) or path.startswith("theme."):
                    raise EditError(f"'{path}' cannot be cleared")
                parent[key] = None
                continue
            value = op.get("value")
            if path == "template":
                if value not in ("band", "frame"):
                    raise EditError("template must be 'band' or 'frame'")
            elif path.startswith("theme."):
                if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
                    raise EditError("colours must look like #1a2b3c")
            elif path == "layout.title_size_pt":
                if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                    raise EditError("title size must be a number or empty (auto)")
            elif path.endswith(("start_time", "end_time")):
                t = parse_time(str(value))
                if t is None:
                    raise EditError(f"'{value}' is not a time I can read (try 11:00)")
                value = t
            else:
                value = clean_text(str(value)) if value is not None else None
            parent[key] = value
        elif kind == "add_detail":
            text = clean_text(str(op.get("value", "")))
            if not text:
                raise EditError("empty detail")
            new["event"]["details"].append(text)
        elif kind in ("set_detail", "remove_detail"):
            idx = op.get("index")
            details = new["event"]["details"]
            if not isinstance(idx, int) or not 0 <= idx < len(details):
                raise EditError("no such detail line")
            if kind == "remove_detail":
                del details[idx]
            else:
                text = clean_text(str(op.get("value", "")))
                if not text:
                    raise EditError("empty detail")
                details[idx] = text
        else:
            raise EditError(f"unknown op '{kind}'")
    problems = validate_schema(new)
    if problems:
        raise EditError("; ".join(p.message for p in problems[:3]))
    return new, diff(design, new)


def expected_texts(design: dict) -> list[tuple[str, str]]:
    """(field, text) pairs that must appear in the PDF. Shared by the renderer
    (so it draws exactly these) and the post-export verifier (so it checks
    independently of what the renderer thinks it drew)."""
    ev = design["event"]
    out = []
    for k in ("title", "date"):
        if ev[k]:
            out.append((k, ev[k]))
    t = time_text(ev)
    if t:
        out.append(("time", t))
    for k in ("venue", "address", "city", "price", "contact"):
        if ev[k]:
            out.append((k, ev[k]))
    for i, d in enumerate(ev["details"]):
        out.append((f"details[{i}]", d))
    return out


def time_text(ev: dict) -> str | None:
    if ev["start_time"] and ev["end_time"]:
        return f"{ev['start_time']}–{ev['end_time']}"
    return ev["start_time"] or ev["end_time"]
