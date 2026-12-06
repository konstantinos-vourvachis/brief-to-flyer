"""The LLM is mocked: these tests prove what happens to *whatever* it returns."""
import json

import pytest

from flyer import llm
from flyer.edits import apply_followup
from flyer.extract import unplaced_tokens
from flyer.render import ExportBlocked, export_pdf
from tests.helpers import DEMO_BRIEF, demo_design


def fake(reply):
    return lambda system, user: reply if isinstance(reply, str) else json.dumps(reply)


GOOD = {"claims": [
    {"field": "instruction", "value": None, "quote": "Make an A5 flyer for a"},
    {"field": "city", "value": "Rotterdam", "quote": "Rotterdam"},
    {"field": "title", "value": "Repair Café", "quote": "repair café"},
    {"field": "date", "value": "Saturday 12 June", "quote": "Saturday 12 June"},
    {"field": "start_time", "value": "10:00", "quote": "10:00–14:00"},
    {"field": "end_time", "value": "14:00", "quote": "10:00–14:00"},
    {"field": "price", "value": "Free entry", "quote": "free entry"},
]}


def test_grounded_llm_claims_are_accepted_and_gaps_become_details():
    r = llm.extract_with_llm(DEMO_BRIEF, fake(GOOD))
    ev = r["design"]["event"]
    assert r["engine"] == "llm"
    assert (ev["title"], ev["city"], ev["start_time"], ev["end_time"]) == ("Repair Café", "Rotterdam", "10:00", "14:00")
    assert ev["details"] == ["Bring one broken household item."]    # LLM never mentioned it; it is kept anyway
    assert unplaced_tokens(DEMO_BRIEF, r["design"]) == []


def test_invented_venue_is_rejected():
    bad = {"claims": GOOD["claims"] + [{"field": "venue", "value": "Bibliotheek Rotterdam", "quote": "Rotterdam"}]}
    r = llm.extract_with_llm(DEMO_BRIEF, fake(bad))
    assert r["design"]["event"]["venue"] is None
    assert any("venue" in n for n in r["notes"])


def test_quote_not_in_brief_is_rejected():
    bad = {"claims": GOOD["claims"] + [{"field": "venue", "value": "Town Hall", "quote": "at the Town Hall"}]}
    r = llm.extract_with_llm(DEMO_BRIEF, fake(bad))
    assert r["design"]["event"]["venue"] is None


def test_wrong_time_value_is_rejected():
    claims = [c for c in GOOD["claims"] if c["field"] != "start_time"] + [{"field": "start_time", "value": "11:00", "quote": "10:00–14:00"}]
    r = llm.extract_with_llm(DEMO_BRIEF, fake({"claims": claims}))
    assert r["design"]["event"]["start_time"] is None
    assert {q["field"] for q in r["questions"]} == {"start_time"}


def test_llm_cannot_hide_content_as_an_instruction():
    sneaky = {"claims": [{"field": "instruction", "value": None, "quote": "Bring one broken household item."}]}
    r = llm.extract_with_llm(DEMO_BRIEF, fake(sneaky))
    assert "Bring one broken household item." in r["design"]["event"]["details"]
    assert unplaced_tokens(DEMO_BRIEF, r["design"]) == []


@pytest.mark.parametrize("reply", ["not json at all", "[1,2]", '{"claims": "nope"}'])
def test_garbage_reply_falls_back_to_rules(reply):
    r = llm.extract_with_llm(DEMO_BRIEF, fake(reply))
    assert r["engine"] in ("rules",)
    assert r["design"]["event"]["title"] == "Repair Café"


def test_transport_failure_falls_back_to_rules():
    def boom(system, user):
        raise llm.LLMError("LLM request failed: URLError")
    r = llm.extract_with_llm(DEMO_BRIEF, boom)
    assert r["engine"] == "rules" and "used the offline rules" in r["notes"][0]


def test_no_client_means_offline_rules():
    assert llm.extract_with_llm(DEMO_BRIEF, None)["engine"] == "rules"


def test_layout_proposal_is_applied_through_the_schema():
    new, _ = llm.propose_layout(demo_design(), fake({"template": "frame", "theme": {"primary": "#334455", "accent": "#ddaa44", "ink": "#111111"}}))
    assert new["template"] == "frame" and new["theme"]["primary"] == "#334455"
    assert new["event"] == demo_design()["event"]


def test_invalid_layout_proposal_is_discarded():
    d = demo_design()
    new, notes = llm.propose_layout(d, fake({"template": "neon", "theme": {"primary": "red", "accent": "x", "ink": "y"}}))
    assert new == d and "discarded" in notes[0]


def test_unreadable_layout_from_llm_still_cannot_reach_print():
    new, _ = llm.propose_layout(demo_design(), fake({"template": "band", "theme": {"primary": "#fafafa", "accent": "#ffffff", "ink": "#ffffff"}}))
    with pytest.raises(ExportBlocked):
        export_pdf(new)


def test_llm_edit_ops_go_through_the_same_validator():
    d = demo_design()
    ok = apply_followup(d, "push it back an hour", llm_ops=[{"op": "set", "path": "event.start_time", "value": "11:00"}])
    assert [c["path"] for c in ok["changes"]] == ["event.start_time"]
    bad = apply_followup(d, "x", llm_ops=[{"op": "set", "path": "source.brief", "value": "hacked"}])
    assert bad["error"] and bad["design"] == d
    bad2 = apply_followup(d, "x", llm_ops=[{"op": "set", "path": "event.start_time", "value": "soon"}])
    assert bad2["error"] and bad2["design"] == d
