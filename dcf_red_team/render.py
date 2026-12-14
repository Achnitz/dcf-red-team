"""Render a DCF (inputs + computed lines) as the CSV an auditor is asked to review.

The CSV shows the analyst's computed numbers, not formulas. A planted error is
therefore visible only through numbers that do not tie out, which is how a
reviewer meets most models in practice (a pasted-values PDF or a data room
extract).
"""
from __future__ import annotations

import csv
import io

from .model import DCFInputs, DCFOutput


def _fmt(x: float, nd: int = 2) -> str:
    return f"{x:.{nd}f}"


def render_csv(inputs: DCFInputs, out: DCFOutput) -> str:
    years = [str(y) for y in inputs.years]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["section", "line_item", *years, "value"])
    blank = [""] * len(years)

    def assumption(item: str, value: str) -> None:
        w.writerow(["assumptions", item, *blank, value])

    assumption("currency", inputs.currency)
    assumption("tax_rate", _fmt(inputs.tax_rate, 4))
    assumption("cost_of_equity", _fmt(inputs.cost_of_equity, 4))
    assumption("pre_tax_cost_of_debt", _fmt(inputs.pre_tax_cost_of_debt, 4))
    assumption("target_debt_weight", _fmt(inputs.target_debt_weight, 4))
    assumption("wacc", _fmt(out.wacc, 4))
    assumption("discounting", "mid-year" if inputs.mid_year else "end-year")
    assumption("terminal_method", inputs.terminal_method)
    if inputs.terminal_method == "gordon":
        assumption("terminal_growth", _fmt(inputs.terminal_growth, 4))
    else:
        assumption("exit_multiple_ev_ebitda", _fmt(inputs.exit_multiple, 2))

    # Disclosure notes (consolidation scope, minority stakes, ...), in the order
    # given. A model with no notes renders exactly as before.
    for key, text in inputs.notes.items():
        w.writerow(["notes", key, *blank, text])

    def line(item: str, values) -> None:
        w.writerow(["projection", item, *[_fmt(v) for v in values], ""])

    line("revenue", inputs.revenue)
    line("ebitda", inputs.ebitda)
    line("d_and_a", inputs.da)
    line("ebit", out.ebit)
    line("nopat", out.nopat)
    line("capex", inputs.capex)
    line("increase_in_nwc", inputs.delta_nwc)
    line("fcff", out.fcff)
    w.writerow(["projection", "discount_period", *[_fmt(p, 1) for p in out.discount_period], ""])
    w.writerow(["projection", "discount_factor", *[_fmt(f, 4) for f in out.discount_factor], ""])
    line("pv_fcff", out.pv_fcff)

    def value(item: str, v: float, nd: int = 2) -> None:
        w.writerow(["valuation", item, *blank, _fmt(v, nd)])

    value("sum_pv_fcff", sum(out.pv_fcff))
    value("terminal_value", out.terminal_value)
    value("terminal_value_discount_period", out.tv_discount_period, 1)
    value("pv_terminal_value", out.pv_terminal_value)
    value("enterprise_value", out.enterprise_value)
    value("less_net_debt", inputs.net_debt)
    value("less_non_controlling_interests", inputs.nci)
    value("plus_associates", inputs.associates)
    value("equity_value", out.equity_value)
    value("shares_outstanding", inputs.shares_outstanding)
    value("value_per_share", out.value_per_share, 4)
    return buf.getvalue()
