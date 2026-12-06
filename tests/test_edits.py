import copy

from flyer.design import apply_ops, diff
from flyer.edits import apply_followup, parse_followup
from tests.helpers import demo_design


def test_followup_changes_exactly_one_field():
    d = demo_design()
    res = apply_followup(d, "Change the start time to 11:00.")
    assert res["error"] is None and res["question"] is None
    assert res["changes"] == [{"path": "event.start_time", "before": "10:00", "after": "11:00"}]
    # everything else is byte-for-byte preserved
    expected = copy.deepcopy(d)
    expected["event"]["start_time"] = "11:00"
    assert res["design"] == expected
    assert d["event"]["start_time"] == "10:00"      # input not mutated


def test_single_field_edit_via_ops_preserves_details_theme_and_source():
    d = demo_design()
    new, changes = apply_ops(d, [{"op": "set", "path": "event.price", "value": "Donations welcome"}])
    assert [c["path"] for c in changes] == ["event.price"]
    assert new["event"]["details"] == d["event"]["details"]
    assert new["theme"] == d["theme"] and new["source"] == d["source"]


def test_setting_the_same_value_reports_no_change():
    res = apply_followup(demo_design(), "set the start time to 10:00")
    assert res["changes"] == []


def test_ambiguous_time_asks_instead_of_guessing():
    d = demo_design()
    res = apply_followup(d, "Change the time to 11:00")
    assert res["question"] and res["changes"] == [] and res["design"] == d


def test_unreadable_time_changes_nothing():
    d = demo_design()
    res = apply_followup(d, "change the start time to banana")
    assert res["error"] and res["changes"] == [] and res["design"] == d


def test_unknown_followup_changes_nothing():
    d = demo_design()
    res = apply_followup(d, "make it pop")
    assert res["error"] and res["design"] == d


def test_time_formats_are_normalised():
    for text, want in [("11", "11:00"), ("11.30", "11:30"), ("2pm", "14:00"), ("9am", "09:00")]:
        assert parse_followup(f"change the start time to {text}")["ops"][0]["value"] == text
        new, _ = apply_ops(demo_design(), [{"op": "set", "path": "event.start_time", "value": text}])
        assert new["event"]["start_time"] == want


def test_start_after_end_is_applied_but_flagged_not_silently_fixed():
    from flyer.design import check_design
    res = apply_followup(demo_design(), "change the start time to 15:00")
    assert res["design"]["event"]["end_time"] == "14:00"      # untouched
    assert "TIME_ORDER" in {i.code for i in check_design(res["design"])}


def test_add_and_remove_detail_and_clear():
    d = demo_design()
    res = apply_followup(d, "add a detail: Tea and coffee are free")
    assert res["design"]["event"]["details"][-1] == "Tea and coffee are free"
    assert [c["path"] for c in res["changes"]] == ["event.details[1]"]
    res2 = apply_followup(d, "remove the price")
    assert res2["design"]["event"]["price"] is None
    assert [c["path"] for c in res2["changes"]] == ["event.price"]


def test_edit_rejects_unknown_paths_and_bad_values_atomically():
    import pytest
    from flyer.design import EditError
    d = demo_design()
    with pytest.raises(EditError):
        apply_ops(d, [{"op": "set", "path": "event.title", "value": "ok"}, {"op": "set", "path": "page.size", "value": "A4"}])
    with pytest.raises(EditError):
        apply_ops(d, [{"op": "set", "path": "theme.primary", "value": "red"}])
    with pytest.raises(EditError):
        apply_ops(d, [{"op": "set", "path": "event.start_time", "value": "25:99"}])


def test_diff_is_empty_for_identical_designs():
    assert diff(demo_design(), demo_design()) == []
