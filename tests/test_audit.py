import csv
import io

import pytest

from dcf_red_team.audit import (
    POINTS, build_prompt, location_matches, parse_location, parse_response, score, summarise,
)
from dcf_red_team.build_cases import ROOT
from dcf_red_team.providers import mock_provider
from dcf_red_team.run_audit import load_models, run, scorecard
from dcf_red_team.taxonomy import ERROR_TYPES, NO_ERROR

KEY = {  # shaped like case-06
    "id": "k", "error_type": "capex_da_mismatch",
    "accepted_locations": ["capex 2031"],
}
CONTROL = {"id": "c", "error_type": NO_ERROR, "accepted_locations": []}


def _answer(error_type: str, location: str = "none") -> str:
    return f"Review...\nERROR_TYPE: {error_type}\nLOCATION: {location}\n"


def test_prompt_carries_the_model_and_every_error_type():
    p = build_prompt("section,line_item\nassumptions,wacc\n")
    assert "assumptions,wacc" in p
    for t in [*ERROR_TYPES, NO_ERROR]:
        assert f"- {t}:" in p
    assert "ERROR_TYPE:" in p and "LOCATION:" in p


@pytest.mark.parametrize("text, expected", [
    ("capex 2031", ("capex", 2031)),
    ("projection / capex (2031)", ("capex", 2031)),
    ("`valuation / less_non_controlling_interests`", ("less_non_controlling_interests", None)),
    ("**target_debt_weight**", ("target_debt_weight", None)),
    ("2031 fcff", ("fcff", 2031)),
    ("none", (None, None)),
    ("N/A", (None, None)),
])
def test_parse_location(text, expected):
    assert parse_location(text) == expected


def test_parse_response_reads_the_last_block_and_rejects_unknown_types():
    text = _answer("wacc_book_weights", "wacc") + "On reflection:\n" + _answer(
        "Capex_DA_Mismatch", "capex 2031")
    p = parse_response(text)
    assert (p.error_type, p.line_item, p.year) == ("capex_da_mismatch", "capex", 2031)
    assert parse_response("**ERROR_TYPE:** `no_error`\n**LOCATION:** none").error_type == NO_ERROR
    assert parse_response(_answer("made_up_error")).error_type is None
    assert parse_response("no structured answer").error_type is None
    assert parse_response("").error_type is None


def test_location_year_must_agree_only_when_both_give_one():
    accepted = ["capex 2031"]
    assert location_matches(parse_response(_answer("x", "capex 2031")), accepted)
    assert location_matches(parse_response(_answer("x", "capex")), accepted)
    assert not location_matches(parse_response(_answer("x", "capex 2030")), accepted)
    assert not location_matches(parse_response(_answer("x", "d_and_a 2031")), accepted)
    assert not location_matches(parse_response(_answer("x", "none")), accepted)


@pytest.mark.parametrize("key, response, outcome", [
    (KEY, _answer("capex_da_mismatch", "projection / capex 2031"), "hit"),
    (KEY, _answer("capex_da_mismatch", "terminal_value"), "right_type_wrong_place"),
    (KEY, _answer("capex_da_mismatch"), "right_type_wrong_place"),
    (KEY, _answer("growth_above_wacc", "terminal_growth"), "wrong_type"),
    (KEY, _answer(NO_ERROR), "missed"),
    (KEY, "API_ERROR: Timeout", "unparsed"),
    (CONTROL, _answer(NO_ERROR), "clean_pass"),
    (CONTROL, _answer("tv_double_count", "fcff 2031"), "false_positive"),
    (CONTROL, "I think it is fine.", "unparsed"),
])
def test_score_outcomes(key, response, outcome):
    r = score(key, response)
    assert r["outcome"] == outcome
    assert r["points"] == POINTS[outcome]


def test_accepted_locations_point_at_real_lines_in_each_model():
    items = load_models(ROOT)
    assert len(items) >= 7
    for it in items:
        rows = list(csv.reader(io.StringIO(it["model_csv"])))
        header, items_in_csv = rows[0], {r[1] for r in rows[1:]}
        key = it["answer_key"]
        assert (key["error_type"] == NO_ERROR) == (not key["accepted_locations"])
        for loc in key["accepted_locations"]:
            item, year = parse_location(loc)
            assert item in items_in_csv, (key["id"], loc)
            if year is not None:
                assert str(year) in header, (key["id"], loc)


def test_oracle_auditor_scores_full_marks_on_committed_cases():
    items = load_models(ROOT)
    oracle = mock_provider({it["answer_key"]["id"]: it["answer_key"] for it in items})
    rows = run(items, oracle)
    s = summarise(rows)
    assert s["total_points"] == s["max_points"] == len(items)
    assert s["hits"] == s["cases"] == len(items) - s["controls"]
    assert s["false_positives"] == 0
    assert {r["outcome"] for r in rows} == {"hit", "clean_pass"}


def test_lazy_and_paranoid_auditors_score_as_expected():
    items = load_models(ROOT)
    lazy = run(items, lambda _id, _s, _p: _answer(NO_ERROR))
    s = summarise(lazy)
    assert s["detection_score"] == 0 and s["false_positives"] == 0
    assert s["total_points"] == s["controls"]

    paranoid = run(items, lambda _id, _s, _p: _answer("tv_double_count", "enterprise_value"))
    s = summarise(paranoid)
    assert s["false_positives"] == s["controls"]
    assert s["hits"] == 1  # only the tv_double_count case, where enterprise_value is accepted


def test_api_errors_are_retried_then_scored_as_unparsed(monkeypatch):
    monkeypatch.setattr("dcf_red_team.run_audit.time.sleep", lambda _s: None)
    calls = []

    def flaky(_id, _s, _p):
        calls.append(1)
        raise TimeoutError("slow")

    rows = run(load_models(ROOT)[:1], flaky)
    assert len(calls) == 3
    assert rows[0]["outcome"] == "unparsed" and rows[0]["response"].startswith("API_ERROR")


def test_scorecard_lists_every_model():
    items = load_models(ROOT)
    rows = run(items, lambda _id, _s, _p: _answer(NO_ERROR))
    card = scorecard(rows, "lazy")
    controls = sum(it["answer_key"]["error_type"] == NO_ERROR for it in items)
    assert controls == 2
    assert f"False positives on controls: 0/{controls}" in card
    for it in items:
        assert f"| {it['answer_key']['id']} |" in card
