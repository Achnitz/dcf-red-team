import csv
import io
import math
from dataclasses import replace

import pytest

from dcf_red_team.cases import (
    CASES, CONTROLS, MIN_MATERIALITY, Case, reference_case, reference_inputs, validate_case,
)
from dcf_red_team.model import DCFInputs, run_dcf, wacc, with_terminal, with_tv_in_final_flow
from dcf_red_team.render import render_csv
from dcf_red_team.taxonomy import ERROR_TYPES, NO_ERROR, is_known


def _flat(**kw) -> DCFInputs:
    """Three years of identical flows: easy to check by hand."""
    base = dict(
        name="flat", currency="x", years=(2027, 2028, 2029),
        revenue=(100.0,) * 3, ebitda=(50.0,) * 3, da=(10.0,) * 3,
        capex=(10.0,) * 3, delta_nwc=(0.0,) * 3, tax_rate=0.25,
        cost_of_equity=0.10, pre_tax_cost_of_debt=0.08, target_debt_weight=0.0,
        terminal_method="gordon", terminal_growth=0.0, mid_year=False,
    )
    base.update(kw)
    return DCFInputs(**base)


def test_wacc_uses_after_tax_cost_of_debt():
    inp = _flat(target_debt_weight=0.4)
    assert wacc(inp) == pytest.approx(0.6 * 0.10 + 0.4 * 0.08 * 0.75)


def test_zero_growth_perpetuity_equals_flow_over_rate():
    # FCFF = 40 * 0.75 + 10 - 10 = 30 every year. With g = 0 and end-year
    # discounting, explicit years + Gordon TV is exactly a perpetuity: 30 / 10%.
    out = run_dcf(_flat())
    assert out.fcff == pytest.approx((30.0, 30.0, 30.0))
    assert out.enterprise_value == pytest.approx(300.0)


def test_mid_year_shifts_explicit_and_gordon_tv_by_half_a_year():
    end = run_dcf(_flat())
    mid = run_dcf(_flat(mid_year=True))
    assert mid.discount_period == (0.5, 1.5, 2.5)
    assert mid.tv_discount_period == 2.5
    # every flow moves half a year earlier, so EV scales by (1 + r) ** 0.5
    assert mid.enterprise_value == pytest.approx(end.enterprise_value * 1.1 ** 0.5)


def test_exit_multiple_tv_is_always_discounted_at_year_end():
    mid = run_dcf(_flat(terminal_method="exit_multiple", exit_multiple=8.0, mid_year=True))
    assert mid.terminal_value == pytest.approx(400.0)
    assert mid.tv_discount_period == 3.0
    assert mid.pv_terminal_value == pytest.approx(400.0 / 1.1 ** 3)


def test_bridge_signs():
    out = run_dcf(_flat(net_debt=50.0, nci=20.0, associates=5.0, shares_outstanding=10.0))
    assert out.equity_value == pytest.approx(300.0 - 50.0 - 20.0 + 5.0)
    assert out.value_per_share == pytest.approx(23.5)


def test_gordon_rejects_growth_at_or_above_wacc():
    with pytest.raises(ValueError):
        run_dcf(_flat(terminal_growth=0.10))


def test_input_validation():
    with pytest.raises(ValueError):
        _flat(capex=(10.0, 10.0))
    with pytest.raises(ValueError):
        _flat(years=(2027, 2029, 2030))
    with pytest.raises(ValueError):
        _flat(terminal_method="dividend")


def test_reference_model_independent_recomputation():
    inp = reference_inputs()
    r = 0.6 * 0.145 + 0.4 * 0.12 * (1 - 0.34)
    ev = 0.0
    last = 0.0
    for t in range(5):
        f = (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - inp.capex[t] - inp.delta_nwc[t]
        ev += f / (1 + r) ** (t + 0.5)
        last = f
    ev += last * 1.045 / (r - 0.045) / (1 + r) ** 4.5
    equity = ev - 650 + 40 - 120
    out = run_dcf(inp)
    assert out.wacc == pytest.approx(r)
    assert out.enterprise_value == pytest.approx(ev)
    assert out.value_per_share == pytest.approx(equity / 100)
    # sanity: terminal capex above D&A while growing, positive equity
    assert inp.capex[-1] > inp.da[-1] and out.equity_value > 0


def test_reference_case_is_a_valid_control():
    case = reference_case()
    validate_case(case)
    assert case.error_type == NO_ERROR
    assert case.answer_key()["impact_pct"] == 0


def test_all_controls_are_valid_clean_and_distinct():
    controls = [make() for make in CONTROLS]
    assert [c.id for c in controls] == ["control-00", "control-01"]
    for c in controls:
        validate_case(c)
        assert c.error_type == NO_ERROR and c.as_modelled == c.corrected
        assert c.as_modelled == run_dcf(c.inputs)
    values = {round(c.as_modelled.value_per_share, 4) for c in controls}
    assert len(values) == len(controls)
    case_ids = {make().id for make in CASES}
    assert not case_ids & {c.id for c in controls}


def test_control_01_decoys_are_correct_treatments():
    case = next(make() for make in CONTROLS if make().id == "control-01")
    inp = case.inputs
    out = case.as_modelled
    # independent recomputation from the stated inputs
    r = 0.6 * 0.145 + 0.4 * 0.12 * (1 - 0.34)
    pv_explicit = 0.0
    for t in range(5):
        f = (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - inp.capex[t] - inp.delta_nwc[t]
        pv_explicit += f / (1 + r) ** (t + 0.5)          # mid-year explicit flows
    tv = 7.0 * 405.0
    pv_tv = tv / (1 + r) ** 5.0                          # exit price at end of 2031
    ev = pv_explicit + pv_tv
    equity = ev - 650.0 - 0.0 + 95.0                     # JV added, no minority to deduct
    assert out.wacc == pytest.approx(r)
    assert out.enterprise_value == pytest.approx(ev)
    assert out.value_per_share == pytest.approx(equity / 100.0)
    assert case.answer_key()["value_per_share_as_modelled"] == pytest.approx(16.0224, abs=1e-4)
    # decoy 1: flows at x.5, exit value at 5.0 (the case-01 error would use 4.5)
    assert out.discount_period == (0.5, 1.5, 2.5, 3.5, 4.5)
    assert out.tv_discount_period == 5.0
    # decoy 2: 60% JV equity-accounted, so NCI is zero and the stake is an associate
    assert inp.nci == 0.0 and inp.associates == 95.0
    assert "joint venture" in inp.notes["consolidation_scope"]
    # decoy 3: market-value weight 780 / (780 + 11.70 * 100), not book 780 / (780 + 640)
    assert inp.target_debt_weight == pytest.approx(780.0 / (780.0 + 1170.0))
    assert 780.0 / (780.0 + 640.0) == pytest.approx(0.5493, abs=1e-4)
    # sanity: implied perpetual growth in the exit multiple stays well below WACC
    implied_g = (tv * r - out.fcff[-1]) / (tv + out.fcff[-1])
    assert 0 < implied_g < r - 0.05
    # the rendered model shows every decoy to the auditor
    rows = {row[1]: row for row in csv.reader(io.StringIO(render_csv(inp, out)))}
    assert rows["terminal_value_discount_period"][-1] == "5.0"
    assert rows["less_non_controlling_interests"][-1] == "0.00"
    assert "640" in rows["capital_structure"][-1]


def test_validation_rejects_immaterial_or_unknown_errors():
    clean = reference_case()
    tiny = replace(clean.as_modelled, value_per_share=clean.corrected.value_per_share * 1.001)
    with pytest.raises(ValueError):
        validate_case(replace(clean, id="t", error_type="bridge_missing_nci", as_modelled=tiny))
    with pytest.raises(ValueError):
        validate_case(replace(clean, id="t", error_type="made_up"))
    # a material deviation with a known type passes
    big = replace(clean.as_modelled,
                  value_per_share=clean.corrected.value_per_share * (1 + 2 * MIN_MATERIALITY))
    validate_case(replace(clean, id="t", error_type="bridge_missing_nci", as_modelled=big,
                          accepted_locations=("less_non_controlling_interests",)))
    # a planted error needs a location to score against; a control cannot have one
    with pytest.raises(ValueError):
        validate_case(replace(clean, id="t", error_type="bridge_missing_nci", as_modelled=big))
    with pytest.raises(ValueError):
        validate_case(replace(clean, accepted_locations=("wacc",)))


def test_rendered_csv_ties_to_engine():
    inp = reference_inputs()
    out = run_dcf(inp)
    rows = list(csv.reader(io.StringIO(render_csv(inp, out))))
    header = rows[0]
    assert header == ["section", "line_item", "2027", "2028", "2029", "2030", "2031", "value"]
    by_item = {r[1]: r for r in rows[1:]}
    assert float(by_item["value_per_share"][-1]) == pytest.approx(out.value_per_share, abs=1e-4)
    assert [float(x) for x in by_item["fcff"][2:7]] == pytest.approx(list(out.fcff), abs=0.005)
    assert by_item["discounting"][-1] == "mid-year"
    # the bridge in the CSV adds up to equity value to the cent
    v = {k: float(by_item[k][-1]) for k in (
        "enterprise_value", "less_net_debt", "less_non_controlling_interests",
        "plus_associates", "equity_value")}
    assert math.isclose(
        v["enterprise_value"] - v["less_net_debt"] - v["less_non_controlling_interests"]
        + v["plus_associates"], v["equity_value"], abs_tol=0.02)


def test_taxonomy_covers_backlog_error_types():
    assert set(ERROR_TYPES) == {
        "tv_double_count", "mid_year_misapplied", "bridge_missing_nci",
        "wacc_book_weights", "growth_above_wacc", "capex_da_mismatch",
    }
    assert all(is_known(k) for k in ERROR_TYPES) and is_known(NO_ERROR)


def test_all_registered_cases_are_valid_and_unique():
    ids = set()
    for make in CASES:
        case = make()
        assert isinstance(case, Case)
        validate_case(case)
        assert case.id not in ids
        ids.add(case.id)


def test_committed_files_match_build(tmp_path):
    from pathlib import Path
    from dcf_red_team.build_cases import build_all
    build_all(tmp_path)
    repo = Path(__file__).resolve().parent.parent
    folders = ([("examples", make().id) for make in CONTROLS]
               + [("cases", make().id) for make in CASES])
    for base, case_id in folders:
        for name in ("model.csv", "answer_key.json"):
            committed = (repo / base / case_id / name).read_text(encoding="utf-8")
            assert committed == (tmp_path / base / case_id / name).read_text(encoding="utf-8")


def test_with_terminal_without_overrides_is_the_engine():
    inp = reference_inputs()
    out = run_dcf(inp)
    assert with_terminal(inp, out) == out


def test_with_terminal_recomputes_everything_downstream():
    inp = _flat(net_debt=50.0, shares_outstanding=10.0)
    out = run_dcf(inp)  # EV 300, TV = 30 / 10% = 300 at t = 3
    doubled = with_terminal(inp, out, terminal_value=600.0)
    assert doubled.pv_terminal_value == pytest.approx(600.0 / 1.1 ** 3)
    assert doubled.enterprise_value == pytest.approx(300.0 + 300.0 / 1.1 ** 3)
    assert doubled.value_per_share == pytest.approx((doubled.enterprise_value - 50.0) / 10.0)
    assert doubled.pv_fcff == out.pv_fcff and doubled.wacc == out.wacc


def _case(case_id):
    return next(c for c in (make() for make in CASES) if c.id == case_id)


def test_case_01_exit_value_pulled_forward_half_a_year():
    case = _case("case-01")
    inp = case.inputs
    assert inp.mid_year and inp.terminal_method == "exit_multiple"
    # independent recomputation from the stated inputs
    r = 0.6 * 0.145 + 0.4 * 0.12 * (1 - 0.34)
    pv_explicit = 0.0
    for t in range(5):
        f = (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - inp.capex[t] - inp.delta_nwc[t]
        pv_explicit += f / (1 + r) ** (t + 0.5)
    tv = 7.0 * 405.0
    bridge = -650.0 - 120.0 + 40.0
    right = (pv_explicit + tv / (1 + r) ** 5 + bridge) / 100
    wrong = (pv_explicit + tv / (1 + r) ** 4.5 + bridge) / 100
    assert case.corrected.value_per_share == pytest.approx(right)
    assert case.as_modelled.value_per_share == pytest.approx(wrong)
    # the error overstates PV of the exit value by exactly (1 + WACC)^0.5
    assert case.as_modelled.pv_terminal_value / case.corrected.pv_terminal_value == pytest.approx((1 + r) ** 0.5)
    key = case.answer_key()
    assert key["error_type"] == "mid_year_misapplied"
    assert key["value_per_share_corrected"] == 14.2724
    assert key["value_per_share_as_modelled"] == 15.2057
    # visible in the CSV: an exit-multiple value at the last mid-year period, and
    # everything else (explicit flows, bridge) ties out
    rows = {r[1]: r for r in csv.reader(io.StringIO(render_csv(inp, case.as_modelled)))}
    assert rows["terminal_method"][-1] == "exit_multiple"
    assert rows["terminal_value_discount_period"][-1] == "4.5"
    assert rows["discount_period"][-2] == "4.5"
    assert float(rows["terminal_value"][-1]) == pytest.approx(2835.0)


def test_with_tv_in_final_flow_counts_the_terminal_value_twice():
    inp = _flat(net_debt=50.0, shares_outstanding=10.0)
    out = run_dcf(inp)  # FCFF 30 a year, TV 300 at t = 3, EV 300
    bad = with_tv_in_final_flow(inp, out)
    assert bad.fcff == pytest.approx((30.0, 30.0, 330.0))
    assert bad.pv_fcff[-1] == pytest.approx(330.0 / 1.1 ** 3)
    assert bad.terminal_value == out.terminal_value
    assert bad.pv_terminal_value == out.pv_terminal_value
    # EV overstated by exactly the PV of the terminal value
    assert bad.enterprise_value - out.enterprise_value == pytest.approx(300.0 / 1.1 ** 3)
    assert bad.value_per_share == pytest.approx((bad.enterprise_value - 50.0) / 10.0)


def test_case_02_terminal_value_inside_final_flow_and_added_again():
    case = _case("case-02")
    inp = case.inputs
    assert not inp.mid_year and inp.terminal_method == "gordon"
    # independent recomputation from the stated inputs (end-year discounting)
    r = 0.6 * 0.145 + 0.4 * 0.12 * (1 - 0.34)
    flows = [
        (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - inp.capex[t] - inp.delta_nwc[t]
        for t in range(5)
    ]
    pv_explicit = sum(f / (1 + r) ** (t + 1) for t, f in enumerate(flows))
    tv = flows[-1] * 1.045 / (r - 0.045)
    pv_tv = tv / (1 + r) ** 5
    bridge = -650.0 - 120.0 + 40.0
    right = (pv_explicit + pv_tv + bridge) / 100
    wrong = (pv_explicit + 2 * pv_tv + bridge) / 100
    assert case.corrected.value_per_share == pytest.approx(right)
    assert case.as_modelled.value_per_share == pytest.approx(wrong)
    key = case.answer_key()
    assert key["error_type"] == "tv_double_count"
    assert key["value_per_share_corrected"] == 12.9059
    assert key["value_per_share_as_modelled"] == 28.0151
    # visible in the CSV: only the 2031 FCFF fails to tie to the lines above it,
    # and it exceeds the operating flow by exactly the terminal value shown
    rows = {r[1]: r for r in csv.reader(io.StringIO(render_csv(inp, case.as_modelled)))}
    assert rows["discounting"][-1] == "end-year"
    col = lambda item, i: float(rows[item][2 + i])
    for i in range(5):
        tie = col("nopat", i) + col("d_and_a", i) - col("capex", i) - col("increase_in_nwc", i)
        if i < 4:
            assert col("fcff", i) == pytest.approx(tie, abs=0.011)
        else:
            assert col("fcff", i) - tie == pytest.approx(float(rows["terminal_value"][-1]), abs=0.02)


def test_notes_render_after_assumptions_and_only_when_present():
    inp = reference_inputs()
    out = run_dcf(inp)
    plain = render_csv(inp, out)
    assert "notes," not in plain
    noted = render_csv(replace(inp, notes={"scope": "Consolidates 100%, see note"}), out)
    rows = list(csv.reader(io.StringIO(noted)))
    note_rows = [r for r in rows if r[0] == "notes"]
    assert note_rows == [["notes", "scope", "", "", "", "", "", "Consolidates 100%, see note"]]
    # notes sit between the assumptions and the projection, and add nothing else
    sections = [r[0] for r in rows[1:]]
    assert sections.index("notes") > max(i for i, s in enumerate(sections) if s == "assumptions")
    assert sections.index("notes") < sections.index("projection")
    assert [r for r in rows if r[0] != "notes"] == list(csv.reader(io.StringIO(plain)))


def test_case_03_bridge_leaves_out_the_minority_stake():
    case = _case("case-03")
    inp = case.inputs
    assert inp.mid_year and inp.terminal_method == "gordon" and inp.nci == 0.0
    assert case.corrected_inputs is not None and case.corrected_inputs.nci == 120.0
    # independent recomputation from the stated inputs (same operating model as the control)
    r = 0.6 * 0.145 + 0.4 * 0.12 * (1 - 0.34)
    ev = 0.0
    last = 0.0
    for t in range(5):
        f = (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - inp.capex[t] - inp.delta_nwc[t]
        ev += f / (1 + r) ** (t + 0.5)
        last = f
    ev += last * 1.045 / (r - 0.045) / (1 + r) ** 4.5
    right = (ev - 650.0 - 120.0 + 40.0) / 100
    wrong = (ev - 650.0 + 40.0) / 100
    assert case.corrected.value_per_share == pytest.approx(right)
    assert case.as_modelled.value_per_share == pytest.approx(wrong)
    # EV is untouched: the error sits only in the bridge, worth exactly NCI / shares
    assert case.as_modelled.enterprise_value == case.corrected.enterprise_value
    assert wrong - right == pytest.approx(1.20)
    # same corrected value as the clean control: only the bridge line differs
    assert case.corrected.value_per_share == reference_case().corrected.value_per_share
    key = case.answer_key()
    assert key["error_type"] == "bridge_missing_nci"
    assert key["value_per_share_as_modelled"] == 15.2713
    assert key["value_per_share_corrected"] == 14.0713
    # visible in the CSV: the notes disclose a 70%-owned consolidated subsidiary and
    # the minority stake's fair value, while the bridge deducts zero for it
    rows = {r[1]: r for r in csv.reader(io.StringIO(render_csv(inp, case.as_modelled)))}
    assert "70% owned" in rows["consolidation_scope"][-1]
    assert "BRL 120 million" in rows["minority_interest"][-1]
    assert float(rows["less_non_controlling_interests"][-1]) == 0.0
    assert float(rows["plus_associates"][-1]) == 40.0


def test_case_04_wacc_weighted_on_book_equity():
    case = _case("case-04")
    inp = case.inputs
    assert inp.mid_year and inp.terminal_method == "gordon"
    assert case.corrected_inputs is not None
    # weights from the notes: book vs market value of equity
    book_w = 780.0 / (780.0 + 640.0)
    market_w = 780.0 / (780.0 + 11.70 * 100.0)
    assert market_w == pytest.approx(0.40)
    assert inp.target_debt_weight == pytest.approx(book_w)
    assert case.corrected_inputs.target_debt_weight == pytest.approx(market_w)

    # independent recomputation of both valuations from the stated inputs
    def value(w_d):
        r = (1 - w_d) * 0.145 + w_d * 0.12 * (1 - 0.34)
        ev, last = 0.0, 0.0
        for t in range(5):
            f = (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - inp.capex[t] - inp.delta_nwc[t]
            ev += f / (1 + r) ** (t + 0.5)
            last = f
        ev += last * 1.045 / (r - 0.045) / (1 + r) ** 4.5
        return r, (ev - 650.0 - 120.0 + 40.0) / 100

    r_wrong, wrong = value(book_w)
    r_right, right = value(market_w)
    assert case.as_modelled.wacc == pytest.approx(r_wrong)
    assert case.corrected.wacc == pytest.approx(r_right)
    assert case.as_modelled.value_per_share == pytest.approx(wrong)
    assert case.corrected.value_per_share == pytest.approx(right)
    # the operating flows and the bridge are untouched: only the discount rate moves
    assert case.as_modelled.fcff == case.corrected.fcff
    assert case.corrected.value_per_share == reference_case().corrected.value_per_share
    assert r_wrong < r_right and wrong > right
    key = case.answer_key()
    assert key["error_type"] == "wacc_book_weights"
    assert key["value_per_share_as_modelled"] == 17.4003
    assert key["value_per_share_corrected"] == 14.0713
    # visible in the CSV: the weight shown ties to book equity, not to the market cap
    # or the 40% target disclosed in the notes
    rows = {r[1]: r for r in csv.reader(io.StringIO(render_csv(inp, case.as_modelled)))}
    assert rows["target_debt_weight"][-1] == f"{book_w:.4f}" == "0.5493"
    assert rows["wacc"][-1] == "0.1089"
    assert "Book equity BRL 640 million" in rows["equity"][-1]
    assert "market capitalisation BRL 1,170 million" in rows["equity"][-1]
    assert "40% debt / 60% equity at market value" in rows["capital_structure"][-1]


def test_case_05_nominal_growth_on_a_real_model():
    case = _case("case-05")
    inp = case.inputs
    assert inp.mid_year and inp.terminal_method == "gordon"
    assert case.corrected_inputs is not None
    g_nominal, inflation = 0.045, 0.03
    g_real = 1.045 / 1.03 - 1
    assert inp.terminal_growth == pytest.approx(g_nominal)
    assert case.corrected_inputs.terminal_growth == pytest.approx(g_real)

    # independent recomputation from the stated inputs (real WACC, constant-price flows)
    r = 0.6 * 0.095 + 0.4 * 0.07 * (1 - 0.34)
    flows = [
        (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - inp.capex[t] - inp.delta_nwc[t]
        for t in range(5)
    ]
    pv_explicit = sum(f / (1 + r) ** (t + 0.5) for t, f in enumerate(flows))
    bridge = -650.0 - 120.0 + 40.0

    def per_share(g):
        tv = flows[-1] * (1 + g) / (r - g)
        return (pv_explicit + tv / (1 + r) ** 4.5 + bridge) / 100

    assert case.as_modelled.wacc == pytest.approx(r) == case.corrected.wacc
    assert case.as_modelled.value_per_share == pytest.approx(per_share(g_nominal))
    assert case.corrected.value_per_share == pytest.approx(per_share(g_real))

    # the fix is right because a fully nominal model gives the same answer: inflate the
    # mid-year flows, convert WACC with Fisher, keep the 4.5% nominal growth
    r_nom = (1 + r) * (1 + inflation) - 1
    nominal = [f * (1 + inflation) ** (t + 0.5) for t, f in enumerate(flows)]
    pv_nom = sum(f / (1 + r_nom) ** (t + 0.5) for t, f in enumerate(nominal))
    tv_nom = nominal[-1] * (1 + g_nominal) / (r_nom - g_nominal)
    nominal_value = (pv_nom + tv_nom / (1 + r_nom) ** 4.5 + bridge) / 100
    assert nominal_value == pytest.approx(case.corrected.value_per_share)

    # only the terminal value moves; the explicit period and the bridge are untouched
    assert case.as_modelled.pv_fcff == case.corrected.pv_fcff
    assert case.as_modelled.terminal_value / case.corrected.terminal_value > 2
    key = case.answer_key()
    assert key["error_type"] == "growth_above_wacc"
    assert key["value_per_share_as_modelled"] == 44.794
    assert key["value_per_share_corrected"] == 21.0779
    # visible in the CSV: real-terms notes, a real WACC and the nominal growth rate
    rows = {r_[1]: r_ for r_ in csv.reader(io.StringIO(render_csv(inp, case.as_modelled)))}
    assert rows["terminal_growth"][-1] == "0.0450"
    assert rows["wacc"][-1] == "0.0755"
    assert "constant December 2026 prices" in rows["price_basis"][-1]
    assert "Real WACC" in rows["discount_rate"][-1]
    assert "4.5% a year in nominal terms" in rows["long_term_growth"][-1]
    assert "3.0% a year" in rows["long_term_growth"][-1]


def test_case_06_terminal_capex_below_da_is_perpetuated():
    case = _case("case-06")
    inp = case.inputs
    assert inp.mid_year and inp.terminal_method == "gordon"
    assert case.corrected_inputs is not None
    # only 2031 capex differs: 45 contracted as modelled vs 7.0% of revenue guided
    assert inp.capex[:-1] == case.corrected_inputs.capex[:-1] == reference_inputs().capex[:-1]
    assert inp.capex[-1] == 45.0
    assert case.corrected_inputs.capex[-1] == pytest.approx(0.07 * 1530.0) == 107.1
    # the planted year breaks the capex >= D&A pattern of every earlier year; the fix restores it
    assert all(c > d for c, d in zip(inp.capex[:-1], inp.da[:-1]))
    assert inp.capex[-1] < 0.5 * inp.da[-1]
    assert case.corrected_inputs.capex[-1] > inp.da[-1]

    # independent recomputation from the stated inputs (same WACC and bridge as the control)
    r = 0.6 * 0.145 + 0.4 * 0.12 * (1 - 0.34)

    def per_share(capex_2031):
        capex = list(inp.capex[:-1]) + [capex_2031]
        flows = [
            (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - capex[t] - inp.delta_nwc[t]
            for t in range(5)
        ]
        ev = sum(f / (1 + r) ** (t + 0.5) for t, f in enumerate(flows))
        ev += flows[-1] * 1.045 / (r - 0.045) / (1 + r) ** 4.5
        return (ev - 650.0 - 120.0 + 40.0) / 100

    assert case.as_modelled.value_per_share == pytest.approx(per_share(45.0))
    assert case.corrected.value_per_share == pytest.approx(per_share(107.1))
    # the error is the capex gap carried into 2031 FCFF and, through it, into the terminal value
    gap = 107.1 - 45.0
    assert case.as_modelled.fcff[-1] - case.corrected.fcff[-1] == pytest.approx(gap)
    assert case.as_modelled.terminal_value - case.corrected.terminal_value == pytest.approx(
        gap * 1.045 / (r - 0.045))
    assert case.as_modelled.pv_fcff[:-1] == case.corrected.pv_fcff[:-1]
    # most of the overstatement comes through the terminal value, not the explicit year
    tv_part = case.as_modelled.pv_terminal_value - case.corrected.pv_terminal_value
    explicit_part = case.as_modelled.pv_fcff[-1] - case.corrected.pv_fcff[-1]
    assert tv_part > 10 * explicit_part
    key = case.answer_key()
    assert key["error_type"] == "capex_da_mismatch"
    assert key["value_per_share_as_modelled"] == 19.8459
    assert key["value_per_share_corrected"] == 14.1538
    # visible in the CSV: the capex line drops below D&A in the year that is perpetuated,
    # and the notes give the long-term guidance needed to correct it
    rows = {r_[1]: r_ for r_ in csv.reader(io.StringIO(render_csv(inp, case.as_modelled)))}
    assert rows["capex"][2:7] == ["110.00", "112.00", "115.00", "112.00", "45.00"]
    assert rows["d_and_a"][6] == "101.00"
    assert "BRL 45 million is already contracted" in rows["capex_plan"][-1]
    assert "7.0% of revenue" in rows["long_term_capex"][-1]
    assert "normalised year for the Gordon terminal value" in rows["terminal_year"][-1]


def test_case_07_gordon_value_on_mid_year_flows_discounted_as_end_year():
    case = _case("case-07")
    inp = case.inputs
    assert inp.mid_year and inp.terminal_method == "gordon"
    assert case.corrected_inputs is None  # same inputs: the error is in the TV discounting
    # independent recomputation from the stated inputs (same model as control-00)
    r = 0.6 * 0.145 + 0.4 * 0.12 * (1 - 0.34)
    flows = [
        (inp.ebitda[t] - inp.da[t]) * 0.66 + inp.da[t] - inp.capex[t] - inp.delta_nwc[t]
        for t in range(5)
    ]
    pv_explicit = sum(f / (1 + r) ** (t + 0.5) for t, f in enumerate(flows))
    tv = flows[-1] * 1.045 / (r - 0.045)
    bridge = -650.0 - 120.0 + 40.0
    # right: a perpetuity of mid-year flows starting mid-2032 is worth tv at mid-2031
    right = (pv_explicit + tv / (1 + r) ** 4.5 + bridge) / 100
    # the same thing written the other way: gross up half a year, discount from 31 Dec 2031
    assert right == pytest.approx((pv_explicit + tv * (1 + r) ** 0.5 / (1 + r) ** 5 + bridge) / 100)
    wrong = (pv_explicit + tv / (1 + r) ** 5 + bridge) / 100
    assert case.corrected.value_per_share == pytest.approx(right)
    assert case.as_modelled.value_per_share == pytest.approx(wrong)
    # the corrected side is the clean control; the error understates PV of the TV by (1 + WACC)^0.5
    assert case.corrected == reference_case().corrected
    assert case.corrected.pv_terminal_value / case.as_modelled.pv_terminal_value == pytest.approx((1 + r) ** 0.5)
    assert case.as_modelled.pv_fcff == case.corrected.pv_fcff
    assert case.as_modelled.terminal_value == case.corrected.terminal_value
    assert case.impact() < 0  # an understatement: errors do not all push value up
    key = case.answer_key()
    assert key["error_type"] == "mid_year_misapplied"
    assert key["value_per_share_as_modelled"] == 13.1999
    assert key["value_per_share_corrected"] == 14.0713
    # visible in the CSV: a Gordon value on mid-year flows at 5.0, with a note whose
    # reasoning only holds for an exit price (the mirror image of case-01 and control-01)
    rows = {r_[1]: r_ for r_ in csv.reader(io.StringIO(render_csv(inp, case.as_modelled)))}
    assert rows["terminal_method"][-1] == "gordon"
    assert rows["discounting"][-1] == "mid-year"
    assert rows["discount_period"][2:7] == ["0.5", "1.5", "2.5", "3.5", "4.5"]
    assert rows["terminal_value_discount_period"][-1] == "5.0"
    assert "discounted mid-year" in rows["discounting_policy"][-1]
    assert "discounted 5.0 years" in rows["terminal_value_basis"][-1]
    assert float(rows["terminal_value"][-1]) == pytest.approx(tv, abs=0.005)
