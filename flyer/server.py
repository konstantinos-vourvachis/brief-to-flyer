"""Tiny stdlib HTTP server + JSON API. Binds to localhost only."""
from __future__ import annotations

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from . import llm
from .design import normalise, questions_for, validate_schema
from .edits import apply_followup
from .extract import extract
from .render import ExportBlocked, analyse, export_pdf, preview_png

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
SAMPLES = ROOT.parent / "samples"
MAX_BODY = 256 * 1024
STATIC_FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                "/style.css": ("style.css", "text/css; charset=utf-8")}


def status(design: dict) -> dict:
    """Everything the UI needs to know about a design right now."""
    design, issues, L = analyse(design)
    return {
        "design": design,
        "issues": [i.to_dict() for i in issues],
        "questions": questions_for(design) if not any(i.code == "SCHEMA" for i in issues) else [],
        "can_export": not any(i.severity == "error" for i in issues),
        "info": L.info if L else {},
    }


def completer():
    return llm.anthropic_completer()


class Handler(BaseHTTPRequestHandler):
    server_version = "flyer/1"

    def log_message(self, fmt, *args):  # quiet
        pass

    # ----- plumbing
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("request too large")
        obj = json.loads(self.rfile.read(n) or b"{}")
        if not isinstance(obj, dict):
            raise ValueError("expected a JSON object")
        return obj

    def _design(self, body: dict) -> dict:
        d = body.get("design")
        if not isinstance(d, dict):
            raise ValueError("missing design")
        return d

    # ----- routes
    def do_GET(self):
        path = urlparse(self.path).path
        if path in STATIC_FILES:
            name, ctype = STATIC_FILES[path]
            return self._send(200, (STATIC / name).read_bytes(), ctype)
        if path == "/api/config":
            return self._json(200, {"llm": completer() is not None, "model": os.environ.get("FLYER_LLM_MODEL", llm.DEFAULT_MODEL)})
        if path == "/api/sample":
            design = json.loads((SAMPLES / "repair_cafe.design.json").read_text("utf-8"))
            return self._json(200, {**status(design), "brief": design["source"]["brief"], "notes": ["Offline sample: no LLM involved."]})
        self._json(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            body = self._body()
            if path == "/api/extract":
                return self._extract(body)
            if path == "/api/edit":
                return self._edit(body)
            if path == "/api/check":
                return self._json(200, status(self._design(body)))
            if path == "/api/preview":
                d = self._design(body)
                if any(i.code == "SCHEMA" for i in validate_schema(normalise(d))):
                    return self._json(400, {"error": "design does not match the schema", "issues": status(d)["issues"]})
                return self._send(200, preview_png(d), "image/png")
            if path == "/api/export":
                return self._export(self._design(body))
        except (ValueError, KeyError, json.JSONDecodeError) as e:
            return self._json(400, {"error": str(e)})
        except ExportBlocked as e:
            return self._json(409, {"error": "export blocked", "issues": [i.to_dict() for i in e.issues]})
        self._json(404, {"error": "not found"})

    def _extract(self, body):
        brief = body.get("brief")
        if not isinstance(brief, str) or len(brief) > 5000:
            raise ValueError("brief must be text of at most 5000 characters")
        use_llm = bool(body.get("use_llm"))
        if use_llm:
            c = completer()
            result = llm.extract_with_llm(brief, c)
            if c is not None:
                result["design"], more = llm.propose_layout(result["design"], c)
                result["notes"] += more
        else:
            result = extract(brief)
        out = status(result["design"])
        out["notes"], out["engine"] = result["notes"], result["engine"]
        self._json(200, out)

    def _edit(self, body):
        design = self._design(body)
        if validate_schema(normalise(design)):
            raise ValueError("design does not match the schema")
        design = normalise(design)
        notes = []
        if "ops" in body:
            ops = body["ops"]
            if not isinstance(ops, list):
                raise ValueError("ops must be a list")
            res = apply_followup(design, "", llm_ops=ops)
        else:
            text = body.get("instruction")
            if not isinstance(text, str) or not text.strip() or len(text) > 500:
                raise ValueError("instruction must be 1-500 characters")
            res = apply_followup(design, text)
            if body.get("use_llm") and res["error"] and (c := completer()):
                proposal = llm.edit_with_llm(design, text, c)
                if "ops" in proposal:
                    res = apply_followup(design, text, llm_ops=proposal["ops"])
                    notes.append("Edit proposed by the LLM and applied through the same validator.")
                elif "question" in proposal:
                    res = {"design": design, "changes": [], "question": proposal["question"], "error": None}
        out = status(res["design"])
        out.update(changes=res["changes"], question=res["question"], error=res["error"], notes=notes)
        self._json(200, out)

    def _export(self, design):
        pdf, checks = export_pdf(design)
        title = (normalise(design)["event"]["title"] or "flyer")
        safe = "".join(ch if ch.isalnum() else "-" for ch in title.casefold()).strip("-")[:40] or "flyer"
        self._send(200, pdf, "application/pdf", {
            "Content-Disposition": f'attachment; filename="{safe}-A5.pdf"',
            "X-Flyer-Checks": json.dumps([{"name": c["name"], "ok": c["ok"]} for c in checks]),
        })


def make_server(host: str = "127.0.0.1", port: int = 8000) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def main(argv=None) -> None:
    port = int((argv or sys.argv[1:] or [os.environ.get("PORT", "8000")])[0])
    srv = make_server(port=port)
    print(f"Brief to Flyer on http://127.0.0.1:{port}  (LLM: {'on' if completer() else 'off - set ANTHROPIC_API_KEY to enable'})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
