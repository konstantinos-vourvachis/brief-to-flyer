import json
import threading
import urllib.error
import urllib.request

import pytest

from flyer.server import make_server
from flyer.verify import extract_text
from tests.helpers import DEMO_BRIEF, demo_design, set_event


@pytest.fixture(scope="module")
def base():
    srv = make_server(port=0)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def call(base, path, body=None):
    req = urllib.request.Request(base + path, data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def test_static_ui_served(base):
    s, h, b = call(base, "/")
    assert s == 200 and b"Brief to Flyer" in b


def test_offline_sample_matches_demo_brief(base):
    s, _, b = call(base, "/api/sample")
    data = json.loads(b)
    assert s == 200 and data["brief"] == DEMO_BRIEF and data["can_export"] is True
    assert data["design"]["event"]["title"] == "Repair Café"


def test_extract_edit_export_roundtrip(base):
    s, _, b = call(base, "/api/extract", {"brief": DEMO_BRIEF})
    ex = json.loads(b)
    assert s == 200 and ex["can_export"] and ex["engine"] == "rules"
    s, _, b = call(base, "/api/edit", {"design": ex["design"], "instruction": "Change the start time to 11:00."})
    ed = json.loads(b)
    assert [c["path"] for c in ed["changes"]] == ["event.start_time"]
    assert ed["design"]["event"]["start_time"] == "11:00" and ed["design"]["event"]["end_time"] == "14:00"
    s, h, pdf = call(base, "/api/export", {"design": ed["design"]})
    assert s == 200 and h["Content-Type"] == "application/pdf" and "11:00–14:00" in extract_text(pdf)


def test_preview_is_png(base):
    s, h, b = call(base, "/api/preview", {"design": demo_design()})
    assert s == 200 and b.startswith(b"\x89PNG")


def test_export_is_refused_with_reasons_when_blocked(base):
    d = set_event(demo_design(), title="Antidisestablishmentarianismologicalconference")
    s, _, b = call(base, "/api/export", {"design": d})
    assert s == 409 and any(i["code"] == "WORD_TOO_WIDE" for i in json.loads(b)["issues"])
    s, _, b = call(base, "/api/check", {"design": d})
    assert json.loads(b)["can_export"] is False


def test_missing_essentials_are_returned_as_questions(base):
    s, _, b = call(base, "/api/extract", {"brief": "Make a flyer for a repair café on Saturday 12 June"})
    data = json.loads(b)
    assert {q["field"] for q in data["questions"]} == {"start_time", "location"} and data["can_export"] is False
    s, _, _ = call(base, "/api/export", {"design": data["design"]})
    assert s == 409


def test_bad_requests(base):
    assert call(base, "/api/extract", {"brief": 5})[0] == 400
    assert call(base, "/api/edit", {"design": {"x": 1}, "instruction": "hi"})[0] == 400
    assert call(base, "/api/export", {})[0] == 400
    assert call(base, "/nope")[0] == 404
