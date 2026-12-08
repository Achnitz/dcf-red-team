"""Error types that cases plant in a valuation model.

Each case carries exactly one planted error, tagged with one of these ids. The
auditor (an LLM) is scored on whether it names the right error type and points
at the right place in the model, not on recomputing the value.
"""
from __future__ import annotations

ERROR_TYPES: dict[str, str] = {
    "tv_double_count": (
        "Terminal value counted twice: the final-year flow already includes the "
        "terminal value and it is added to EV again, or the undiscounted and the "
        "discounted terminal value are both summed."
    ),
    "mid_year_misapplied": (
        "Mid-year convention applied inconsistently: explicit flows shifted by half a "
        "year but the terminal value is not (or an exit-multiple value is shifted), or "
        "the half-year shift is applied twice."
    ),
    "bridge_missing_nci": (
        "EV-to-equity bridge leaves out non-controlling interests even though EV is "
        "built on 100% of consolidated cash flows."
    ),
    "wacc_book_weights": (
        "WACC weighted on book values of debt and equity instead of target market-value "
        "weights."
    ),
    "growth_above_wacc": (
        "Perpetuity growth inconsistent with the discount rate: at or above WACC, or "
        "nominal growth paired with a real WACC, so the terminal value is meaningless "
        "or badly overstated."
    ),
    "capex_da_mismatch": (
        "Steady-state capex and D&A that do not fit together: the terminal year has D&A "
        "well above capex (or capex near zero) while the business keeps growing, so the "
        "perpetuity flow is overstated."
    ),
}

NO_ERROR = "no_error"  # label for control models with nothing planted


def is_known(error_type: str) -> bool:
    return error_type in ERROR_TYPES or error_type == NO_ERROR
