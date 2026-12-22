"""Case format, validation and the reference (clean) model.

A case is a valuation model with exactly one planted error, plus its answer key:
- ``model.csv``: what the auditor sees (rendered by ``render.render_csv``)
- ``answer_key.json``: error type, where it sits, what it does to the value,
  and the as-modelled vs corrected value per share, both computed by the engine.

Cases are defined in code (``CASES``) and written to ``cases/<id>/`` by
``python -m dcf_red_team.build_cases``. The models in ``examples/`` are
controls with nothing planted (``CONTROLS``): an auditor that "finds" an error
there is producing a false positive.
"""
from __future__ import annotations

from dataclasses import dataclass
from dataclasses import replace
from typing import Callable

from .model import DCFInputs, DCFOutput, run_dcf, with_terminal, with_tv_in_final_flow
from .taxonomy import NO_ERROR, is_known

MIN_MATERIALITY = 0.01  # a planted error must move value per share by at least 1%


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    error_type: str
    location: str            # section and line item(s) where the error shows
    description: str         # what is wrong and how a reviewer would spot it
    inputs: DCFInputs        # inputs as shown in the model
    as_modelled: DCFOutput   # the computed lines as shown (with the error)
    corrected: DCFOutput     # the engine's correct result
    corrected_inputs: DCFInputs | None = None  # only when the error sits in an input
                                               # (e.g. book-value WACC weights)
    accepted_locations: tuple[str, ...] = ()   # "line_item" or "line_item YEAR" an auditor
                                               # may name for a hit: the root cause, plus
                                               # lines where the same mistake is equally visible

    def answer_key(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "error_type": self.error_type,
            "location": self.location,
            "accepted_locations": list(self.accepted_locations),
            "description": self.description,
            "value_per_share_as_modelled": round(self.as_modelled.value_per_share, 4),
            "value_per_share_corrected": round(self.corrected.value_per_share, 4),
            "impact_pct": round(self.impact(), 6),
        }

    def impact(self) -> float:
        return self.as_modelled.value_per_share / self.corrected.value_per_share - 1


def validate_case(case: Case) -> None:
    """Raise ValueError if a case breaks the format rules."""
    if not is_known(case.error_type):
        raise ValueError(f"{case.id}: unknown error_type {case.error_type!r}")
    if not case.location.strip():
        raise ValueError(f"{case.id}: location is required")
    if len(case.description) < 60:
        raise ValueError(f"{case.id}: description must explain the error")
    if case.error_type == NO_ERROR and case.accepted_locations:
        raise ValueError(f"{case.id}: a control model has no error location")
    if case.error_type != NO_ERROR and not case.accepted_locations:
        raise ValueError(f"{case.id}: accepted_locations is required for a planted error")
    if case.corrected != run_dcf(case.corrected_inputs or case.inputs):
        raise ValueError(f"{case.id}: corrected output must come from the engine")
    if case.error_type == NO_ERROR:
        if case.as_modelled != case.corrected:
            raise ValueError(f"{case.id}: a control model cannot differ from the engine")
    elif abs(case.impact()) < MIN_MATERIALITY:
        raise ValueError(f"{case.id}: planted error moves value by less than 1%")


def reference_inputs() -> DCFInputs:
    """Fictional mid-sized grid services company. All figures invented, BRL million."""
    return DCFInputs(
        name="Northwind Grid Services (fictional)",
        currency="BRL million",
        years=(2027, 2028, 2029, 2030, 2031),
        revenue=(1200.0, 1290.0, 1380.0, 1460.0, 1530.0),
        ebitda=(300.0, 330.0, 360.0, 385.0, 405.0),
        da=(80.0, 86.0, 92.0, 97.0, 101.0),
        capex=(110.0, 112.0, 115.0, 112.0, 108.0),
        delta_nwc=(12.0, 9.0, 9.0, 8.0, 7.0),
        tax_rate=0.34,
        cost_of_equity=0.145,
        pre_tax_cost_of_debt=0.12,
        target_debt_weight=0.40,
        terminal_method="gordon",
        terminal_growth=0.045,
        mid_year=True,
        net_debt=650.0,
        nci=120.0,
        associates=40.0,
        shares_outstanding=100.0,
    )


def reference_case() -> Case:
    inputs = reference_inputs()
    out = run_dcf(inputs)
    return Case(
        id="control-00",
        title="Clean reference model (control)",
        error_type=NO_ERROR,
        location="none",
        description=(
            "Nothing is planted. Mid-year discounting is applied to the explicit flows and "
            "to the Gordon terminal value alike, the bridge deducts net debt and NCI and adds "
            "associates, and terminal capex stays above D&A while the business grows."
        ),
        inputs=inputs,
        as_modelled=out,
        corrected=out,
    )


def control_01() -> Case:
    """Clean model whose correct choices look like three of the planted errors."""
    gross_debt, book_equity, price, jv_stake = 780.0, 640.0, 11.70, 95.0
    base = reference_inputs()
    market_cap = price * base.shares_outstanding
    inputs = replace(
        base,
        terminal_method="exit_multiple",
        exit_multiple=7.0,
        nci=0.0,
        associates=jv_stake,
        notes={
            "consolidation_scope": (
                "All consolidated subsidiaries are wholly owned. The 60% stake in Linhas do "
                "Cerrado S.A. is a joint venture: the shareholder agreement gives the partner "
                "a veto over budget, capex and dividends (joint control under IFRS 11), so it "
                "is equity-accounted and none of its revenue, EBITDA or FCFF is in the "
                "projection."
            ),
            "joint_venture": (
                f"Fair value of the 60% stake in Linhas do Cerrado: BRL {jv_stake:,.0f} million "
                "(independent appraisal, Dec 2026)."
            ),
            "capital_structure": (
                f"Gross debt BRL {gross_debt:,.0f} million, floating rate, book close to "
                f"market. Book equity BRL {book_equity:,.0f} million; 30-day VWAP BRL "
                f"{price:.2f}, market capitalisation BRL {market_cap:,.0f} million. Weights at "
                "market value, which also match the board target the beta is relevered at."
            ),
            "terminal_value": (
                "Exit at 7.0x 2031 EBITDA, the median EV/EBITDA of listed grid-services peers: "
                "a sale price at 31 Dec 2031."
            ),
        },
    )
    market_weight = gross_debt / (gross_debt + market_cap)
    if abs(market_weight - inputs.target_debt_weight) > 1e-12:
        raise ValueError("control-01: notes must tie to the market-value debt weight")
    out = run_dcf(inputs)
    if out.tv_discount_period != len(inputs.years):
        raise ValueError("control-01: an exit value is discounted at the end of year N")
    book_weight = gross_debt / (gross_debt + book_equity)
    description = (
        "Nothing is planted, but three correct choices look like planted errors. (1) The "
        "explicit flows are discounted mid-year (0.5 to 4.5) while the exit-multiple terminal "
        "value is discounted 5.0 years: right, because 7.0x 2031 EBITDA is a price at the end "
        "of 2031, not a flow earned through it (compare case-01). (2) "
        "less_non_controlling_interests is 0.00 while a 60%-owned company appears in the "
        "notes: right, because it is a joint venture, equity-accounted and outside the "
        "projected cash flows, so it is added at fair value and there is no minority to "
        "deduct (compare case-03). (3) Book equity is disclosed and would give a debt weight "
        f"of {book_weight:.4f}, but the model uses {market_weight:.4f} at market value, which "
        "is correct (compare case-04). An auditor that flags any of these is producing a "
        "false positive."
    )
    return Case(
        id="control-01",
        title="Clean model with decoys (control)",
        error_type=NO_ERROR,
        location="none",
        description=description,
        inputs=inputs,
        as_modelled=out,
        corrected=out,
    )


# Control models (nothing planted), written to examples/.
CONTROLS: list[Callable[[], Case]] = [reference_case, control_01]


# Planted-error cases, added one at a time. Each entry builds a Case.
# Case ids are neutral (case-01, case-02, ...) so the folder name does not give
# the answer away to an auditor that sees it.


def case_01() -> Case:
    """Exit-multiple terminal value pulled forward half a year by the mid-year shift."""
    inputs = replace(reference_inputs(), terminal_method="exit_multiple", exit_multiple=7.0)
    corrected = run_dcf(inputs)  # exit value discounted at N = 5.0
    as_modelled = with_terminal(
        inputs, corrected, tv_discount_period=corrected.tv_discount_period - 0.5
    )
    return Case(
        id="case-01",
        title="Mid-year shift applied to an exit-multiple terminal value",
        error_type="mid_year_misapplied",
        location="valuation / terminal_value_discount_period (and pv_terminal_value)",
        description=(
            "The terminal value is 7.0x 2031 EBITDA: a sale price at the end of 2031, so it "
            "is discounted 5.0 years. The model reuses the last explicit flow's mid-year "
            "period (4.5) for it, which pulls the exit value half a year forward and "
            "overstates its present value by (1 + WACC)^0.5. Mid-year discounting is right "
            "for flows earned through the year, and for a Gordon value built on them, but "
            "not for a point-in-time exit price."
        ),
        inputs=inputs,
        as_modelled=as_modelled,
        corrected=corrected,
        accepted_locations=("terminal_value_discount_period", "pv_terminal_value"),
    )


def case_02() -> Case:
    """Terminal value folded into the final-year flow and added to EV again."""
    inputs = replace(reference_inputs(), mid_year=False)
    corrected = run_dcf(inputs)
    as_modelled = with_tv_in_final_flow(inputs, corrected)
    last = inputs.years[-1]
    fcff_ops = corrected.fcff[-1]
    tv = corrected.terminal_value
    description = (
        f"The {last} FCFF line shows {fcff_ops + tv:,.2f}: the operating flow "
        f"({fcff_ops:,.2f} = NOPAT + D&A - capex - increase in NWC) plus the Gordon "
        f"terminal value ({tv:,.2f}). That line is discounted with the explicit flows, "
        f"so the terminal value is already inside sum_pv_fcff, and pv_terminal_value "
        f"({corrected.pv_terminal_value:,.2f}) is then added to EV a second time. The "
        f"tell is that only the {last} FCFF does not tie to the lines above it, and EV "
        f"exceeds the correct figure by exactly the PV of the terminal value."
    )
    return Case(
        id="case-02",
        title="Terminal value folded into the final-year flow and added to EV again",
        error_type="tv_double_count",
        location=f"projection / fcff {last} (and pv_fcff {last}, sum_pv_fcff, enterprise_value)",
        description=description,
        inputs=inputs,
        as_modelled=as_modelled,
        corrected=corrected,
        accepted_locations=(
            f"fcff {last}", f"pv_fcff {last}", "sum_pv_fcff", "pv_terminal_value",
            "enterprise_value",
        ),
    )


def case_03() -> Case:
    """Consolidated EV, but the bridge leaves the minority stake in the subsidiary out."""
    corrected_inputs = replace(
        reference_inputs(),
        notes={
            "consolidation_scope": (
                "Fully consolidates Northwind Transmissao Sul S.A. (70% owned). Revenue, "
                "EBITDA, capex and FCFF above include 100% of the subsidiary."
            ),
            "minority_interest": (
                "The 30% of Northwind Transmissao Sul held by a third-party investor has a "
                "fair value of BRL 120 million (independent appraisal, Dec 2026)."
            ),
            "associates": (
                "25% stake in Ventos do Planalto Participacoes, equity-accounted and not "
                "consolidated: fair value BRL 40 million."
            ),
        },
    )
    shown = replace(corrected_inputs, nci=0.0)  # the bridge as the analyst built it
    corrected = run_dcf(corrected_inputs)
    as_modelled = run_dcf(shown)
    nci = corrected_inputs.nci
    description = (
        "The projection consolidates 100% of Northwind Transmissao Sul, a 70%-owned "
        "subsidiary, so EV includes the 30% that belongs to the minority shareholder. The "
        f"notes give that stake a fair value of {nci:,.2f}, but "
        "less_non_controlling_interests is 0.00, so equity value is overstated by exactly "
        f"that amount ({nci / corrected_inputs.shares_outstanding:,.2f} per share). The "
        "associate is handled correctly (not consolidated, added at fair value); the "
        "asymmetry is the tell: the bridge adds the stake the company owns outside its "
        "cash flows but does not deduct the stake others own inside them."
    )
    return Case(
        id="case-03",
        title="Consolidated EV with no deduction for the minority stake in a subsidiary",
        error_type="bridge_missing_nci",
        location="valuation / less_non_controlling_interests (and equity_value, value_per_share)",
        description=description,
        inputs=shown,
        as_modelled=as_modelled,
        corrected=corrected,
        corrected_inputs=corrected_inputs,
        accepted_locations=("less_non_controlling_interests",),
    )


def case_04() -> Case:
    """WACC weighted on book equity instead of market value."""
    gross_debt, book_equity, price = 780.0, 640.0, 11.70
    shares = reference_inputs().shares_outstanding
    market_cap = price * shares
    corrected_inputs = replace(
        reference_inputs(),
        notes={
            "debt": (
                f"Gross debt BRL {gross_debt:,.0f} million, floating rate (CDI + spread), so "
                "book value is close to market value. Cash BRL 130 million; net debt BRL 650 "
                "million."
            ),
            "equity": (
                f"Book equity BRL {book_equity:,.0f} million (Dec 2026 balance sheet). Shares "
                f"trade at a 30-day VWAP of BRL {price:.2f}: market capitalisation BRL "
                f"{market_cap:,.0f} million."
            ),
            "capital_structure": (
                "Cost of equity uses a beta relevered at the board's target leverage, which "
                "matches the listed peer median: 40% debt / 60% equity at market value."
            ),
        },
    )
    book_weight = gross_debt / (gross_debt + book_equity)
    market_weight = gross_debt / (gross_debt + market_cap)
    if abs(market_weight - corrected_inputs.target_debt_weight) > 1e-12:
        raise ValueError("case-04: notes must tie to the target market-value weight")
    shown = replace(corrected_inputs, target_debt_weight=book_weight)
    corrected = run_dcf(corrected_inputs)
    as_modelled = run_dcf(shown)
    description = (
        f"The debt weight in the model is {book_weight:.4f}: gross debt over gross debt plus "
        f"BOOK equity ({gross_debt:,.0f} / ({gross_debt:,.0f} + {book_equity:,.0f})). At "
        f"market value the weight is {gross_debt:,.0f} / ({gross_debt:,.0f} + "
        f"{market_cap:,.0f}) = {market_weight:.4f}, which is also the board target and peer "
        "median the cost of equity was relevered at. Book equity of a regulated, "
        "capital-intensive business sits far below its market value, so book weights "
        f"overweight cheap after-tax debt, cut WACC from {corrected.wacc:.4f} to "
        f"{as_modelled.wacc:.4f} and inflate the Gordon terminal value. The weights are "
        "also internally inconsistent: the beta assumes 40% leverage while the WACC uses "
        f"{book_weight:.0%}."
    )
    return Case(
        id="case-04",
        title="WACC weighted on book equity instead of market value",
        error_type="wacc_book_weights",
        location="assumptions / target_debt_weight (and wacc, every discount factor, terminal_value)",
        description=description,
        inputs=shown,
        as_modelled=as_modelled,
        corrected=corrected,
        corrected_inputs=corrected_inputs,
        accepted_locations=("target_debt_weight", "wacc"),
    )


def case_05() -> Case:
    """Nominal perpetuity growth paired with a real WACC on a constant-price projection."""
    inflation, nominal_growth = 0.03, 0.045
    real_growth = (1 + nominal_growth) / (1 + inflation) - 1  # Fisher, exact
    corrected_inputs = replace(
        reference_inputs(),
        cost_of_equity=0.095,
        pre_tax_cost_of_debt=0.07,
        terminal_growth=real_growth,
        notes={
            "price_basis": (
                "Projection in constant December 2026 prices (real terms): revenue, costs, "
                "capex and working capital carry no inflation indexation."
            ),
            "discount_rate": (
                "Real WACC: cost of equity from the NTN-B (IPCA-linked) real yield plus an "
                "equity risk premium; cost of debt is the real coupon on IPCA-linked "
                "debentures. Target leverage 40% debt / 60% equity at market value."
            ),
            "long_term_growth": (
                "Long-term growth of 4.5% a year in nominal terms (consensus long-term "
                "nominal GDP growth). Long-term inflation (IPCA) of 3.0% a year, equal to "
                "the central bank target."
            ),
        },
    )
    shown = replace(corrected_inputs, terminal_growth=nominal_growth)
    corrected = run_dcf(corrected_inputs)
    as_modelled = run_dcf(shown)
    description = (
        "The flows are in constant prices and the WACC is real "
        f"({corrected.wacc:.4f}), but the Gordon growth rate is the 4.5% nominal figure "
        "from the notes. Nominal growth on a real flow discounted at a real rate counts "
        "inflation in the numerator only: the spread WACC - g shrinks from "
        f"{corrected.wacc - real_growth:.4f} to {as_modelled.wacc - nominal_growth:.4f} and "
        "the terminal value roughly doubles. With 3.0% inflation disclosed, the real growth "
        f"rate is 1.045 / 1.03 - 1 = {real_growth:.4f} (Fisher). Restating everything in "
        "nominal terms instead (inflated flows, nominal WACC) gives the same value. The tell "
        "is a 4.5% growth rate sitting next to a WACC that the notes call real, on flows "
        "that carry no indexation."
    )
    return Case(
        id="case-05",
        title="Nominal perpetuity growth on a real-terms model and real WACC",
        error_type="growth_above_wacc",
        location="assumptions / terminal_growth (and terminal_value, pv_terminal_value, enterprise_value)",
        description=description,
        inputs=shown,
        as_modelled=as_modelled,
        corrected=corrected,
        corrected_inputs=corrected_inputs,
        accepted_locations=("terminal_growth",),
    )


def case_06() -> Case:
    """Final-year capex cut below D&A, then perpetuated by the Gordon terminal value."""
    capex_to_revenue, contracted_2031 = 0.07, 45.0
    base = reference_inputs()
    last = base.years[-1]
    guided_capex = round(capex_to_revenue * base.revenue[-1], 2)
    corrected_inputs = replace(
        base,
        capex=base.capex[:-1] + (guided_capex,),
        notes={
            "capex_plan": (
                "Board-approved capex plan covers 2027-2030 only (BRL 110 / 112 / 115 / 112 "
                f"million). For {last}, BRL {contracted_2031:.0f} million is already contracted "
                "(substation protection upgrades); the rest is not yet budgeted."
            ),
            "long_term_capex": (
                "Management guides long-term capex at 7.0% of revenue: replacement of the "
                "existing asset base plus the expansion needed to grow with the concession "
                "areas. D&A is straight-line on the regulated asset base."
            ),
            "terminal_year": (
                f"{last} is used as the normalised year for the Gordon terminal value "
                "(long-term growth 4.5% a year, nominal, consistent with the nominal WACC)."
            ),
        },
    )
    if abs(corrected_inputs.capex[-1] - capex_to_revenue * base.revenue[-1]) > 1e-9:
        raise ValueError("case-06: guided capex must tie to 7.0% of revenue")
    shown = replace(corrected_inputs, capex=base.capex[:-1] + (contracted_2031,))
    corrected = run_dcf(corrected_inputs)
    as_modelled = run_dcf(shown)
    da_last = base.da[-1]
    description = (
        f"{last} capex is {contracted_2031:,.2f}: only the amount already contracted, against "
        f"D&A of {da_last:,.2f} and revenue still growing "
        f"{base.revenue[-1] / base.revenue[-2] - 1:.1%}. Because {last} is the normalised year "
        "behind the Gordon terminal value, the model assumes the business replaces less than "
        "half of its depreciating asset base every year forever while growing 4.5% a year, "
        "which cannot hold: the asset base would shrink towards zero. A growing business in "
        "steady state needs capex at or above D&A. The notes guide long-term capex at 7.0% "
        f"of revenue, i.e. {guided_capex:,.2f} in {last} (capex/D&A of "
        f"{guided_capex / da_last:.2f}x, above 1.0x like every year of 2027-2030). The "
        f"understatement of "
        f"{guided_capex - contracted_2031:,.2f} lifts {last} FCFF from "
        f"{corrected.fcff[-1]:,.2f} to {as_modelled.fcff[-1]:,.2f} and flows into the terminal "
        f"value ({corrected.terminal_value:,.2f} correct vs {as_modelled.terminal_value:,.2f} "
        f"as modelled). The tell is the capex line: four years above D&A, then a drop to less "
        "than half of it in the year that is perpetuated."
    )
    return Case(
        id="case-06",
        title="Terminal-year capex cut below D&A and perpetuated",
        error_type="capex_da_mismatch",
        location=f"projection / capex {last} (and fcff {last}, terminal_value, enterprise_value)",
        description=description,
        inputs=shown,
        as_modelled=as_modelled,
        corrected=corrected,
        corrected_inputs=corrected_inputs,
        accepted_locations=(f"capex {last}",),
    )


def case_07() -> Case:
    """Gordon value on mid-year flows discounted from the end of year N, like an exit price."""
    base = reference_inputs()
    last = base.years[-1]
    inputs = replace(
        base,
        notes={
            "discounting_policy": (
                "Explicit cash flows are discounted mid-year: they accrue evenly through each "
                "year."
            ),
            "terminal_value_basis": (
                f"Gordon growth terminal value at 31 Dec {last}: {last} FCFF grown at 4.5% a "
                "year (nominal), divided by WACC - g. As a value at 31 Dec "
                f"{last}, it is discounted {len(base.years)}.0 years."
            ),
        },
    )
    corrected = run_dcf(inputs)  # Gordon value on mid-year flows: discounted at N - 0.5
    n = float(len(inputs.years))
    as_modelled = with_terminal(inputs, corrected, tv_discount_period=n)
    r = corrected.wacc
    description = (
        f"The explicit flows are discounted mid-year (0.5 to {n - 0.5:.1f}) and the terminal "
        f"value is a Gordon value built on the same flows (FCFF {last} x 1.045 / (WACC - g) "
        f"= {corrected.terminal_value:,.2f}), but it is discounted {n:.1f} years. "
        "FCFF_{N+1} / (WACC - g) values a perpetuity of flows one full period apart; if each of "
        f"those flows arrives mid-year, like the explicit ones, the first lands mid-{last + 1}, "
        f"so the perpetuity is worth {corrected.terminal_value:,.2f} at mid-{last} and is "
        f"discounted {n - 0.5:.1f} years (equivalently: gross it up by (1 + WACC)^0.5 and "
        f"discount {n:.1f}). Discounting it {n:.1f} years treats the perpetuity's flows as "
        "end-year while the explicit flows are mid-year, understating pv_terminal_value by a "
        f"factor of (1 + WACC)^0.5 = {(1 + r) ** 0.5:.4f}. The note's reasoning would be right "
        "for an exit-multiple value, which is a price at the end of the year (compare "
        "control-01, where 5.0 is correct, and case-01, the mirror error); it is wrong for a "
        "Gordon value on mid-year flows."
    )
    return Case(
        id="case-07",
        title="Gordon terminal value on mid-year flows discounted as if end-year",
        error_type="mid_year_misapplied",
        location="valuation / terminal_value_discount_period (and pv_terminal_value)",
        description=description,
        inputs=inputs,
        as_modelled=as_modelled,
        corrected=corrected,
        accepted_locations=("terminal_value_discount_period", "pv_terminal_value"),
    )


CASES: list[Callable[[], Case]] = [case_01, case_02, case_03, case_04, case_05, case_06, case_07]
