import copy

import pytest

from flyer.design import check_design, validate_schema
from flyer.extract import extract, unplaced_tokens
from tests.helpers import DEMO_BRIEF, demo_design


def codes(issues):
    return {i.code for i in issues}


def test_demo_brief_fields():
    r = extract(DEMO_BRIEF)
    ev = r["design"]["event"]
    assert ev["title"] == "Repair Café"
    assert ev["city"] == "Rotterdam"
    assert ev["date"] == "Saturday 12 June"
    assert (ev["start_time"], ev["end_time"]) == ("10:00", "14:00")
    assert ev["price"] == "Free entry"
    assert ev["details"] == ["Bring one broken household item."]
    assert r["questions"] == []


def test_no_venue_is_invented_and_is_flagged():
    r = extract(DEMO_BRIEF)
    assert r["design"]["event"]["venue"] is None and r["design"]["event"]["address"] is None
    assert "NO_VENUE" in {i["code"] for i in r["issues"]}      # warning, not an error
    assert not any(i["severity"] == "error" for i in r["issues"])


def test_nothing_silently_dropped_and_instruction_is_listed():
    r = extract(DEMO_BRIEF)
    assert unplaced_tokens(DEMO_BRIEF, r["design"]) == []
    assert r["design"]["source"]["ignored"] == [{"text": "Make an A5 flyer for a", "reason": "instruction"}]


@pytest.mark.parametrize("brief", [
    "Repair café in Rotterdam, 10am-2pm, at De Bibliotheek, Hoofdstraat 5. Entry €2.50",
    "A5 flyer for Zoë's Crêpe Night, 12 June 2027, starts at 19:30, Utrecht. Dress warmly, bring cash",
    "Jazz & Soup Sunday 13 June 15:00-17:30 at Café Zuid. Doors open early. Parking is limited.",
])
def test_unusual_briefs_keep_every_word(brief):
    r = extract(brief)
    assert unplaced_tokens(brief, r["design"]) == []


def test_missing_details_ask_and_do_not_guess():
    r = extract("Make a flyer for a repair café on Saturday 12 June")
    assert {q["field"] for q in r["questions"]} == {"start_time", "location"}
    ev = r["design"]["event"]
    assert ev["venue"] is None and ev["city"] is None and ev["start_time"] is None
    assert "MISSING_ESSENTIAL" in {i["code"] for i in r["issues"]}


def test_missing_title_and_date():
    r = extract("Make a flyer, 10:00-14:00, Rotterdam")
    assert {q["field"] for q in r["questions"]} == {"title", "date"}


def test_empty_brief_asks_for_everything():
    r = extract("   ")
    assert {q["field"] for q in r["questions"]} == {"title", "date", "start_time", "location"}


def test_bare_number_range_is_not_read_as_a_time():
    r = extract("Summer fair 10-14 June in Utrecht")
    assert r["design"]["event"]["start_time"] is None
    assert any(q["field"] == "start_time" for q in r["questions"])


def test_demo_design_validates():
    assert validate_schema(demo_design()) == []


@pytest.mark.parametrize("mutate", [
    lambda d: d.update(extra=1),
    lambda d: d["event"].update(start_time="25:00"),
    lambda d: d["event"].update(start_time="9:00"),
    lambda d: d["theme"].update(primary="red"),
    lambda d: d.update(template="neon"),
    lambda d: d["page"].update(size="A4"),
    lambda d: d["event"].update(title="x" * 161),
    lambda d: d["event"].update(title="two\nlines"),
    lambda d: d["event"].update(details=["x"] * 9),
    lambda d: d["event"].pop("city"),
    lambda d: d["layout"].update(title_size_pt=5),
])
def test_schema_rejects_bad_designs(mutate):
    d = copy.deepcopy(demo_design())
    mutate(d)
    assert "SCHEMA" in codes(check_design(d))
