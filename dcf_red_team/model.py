"""Reference DCF engine.

Every number in a case (the model shown to the auditor, the planted-error value
and the corrected value) is produced by this engine, so the answer key is code,
not a hand-edited spreadsheet. The engine is deliberately plain: FCFF from an
operating projection, WACC from target market-value weights, Gordon growth or
exit-multiple terminal value, optional mid-year convention, and an EV-to-equity
bridge with net debt, non-controlling interests and associates.

Conventions (the "correct" behaviour the planted errors deviate from):
- FCFF_t = EBIT_t * (1 - tax) + D&A_t - capex_t - change in NWC_t,
  with EBIT_t = EBITDA_t - D&A_t.
- Explicit-period flows are discounted at t - 0.5 under the mid-year
  convention and at t otherwise (t = 1 for the first projection year).
- Gordon terminal value at the end of year N is FCFF_{N+1} / (WACC - g), with
  FCFF_{N+1} = FCFF_N * (1 + g). When explicit flows are mid-year, the flows
  behind the Gordon value are mid-year too, so its present value uses N - 0.5.
- An exit-multiple terminal value is a price at the end of year N
  (multiple x EBITDA_N), so it is always discounted at N.
- Equity value = EV - net debt - NCI + associates.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict, replace


@dataclass(frozen=True)
class DCFInputs:
    name: str
    currency: str
    years: tuple[int, ...]
    revenue: tuple[float, ...]
    ebitda: tuple[float, ...]
    da: tuple[float, ...]
    capex: tuple[float, ...]
    delta_nwc: tuple[float, ...]          # increase in NWC (a cash outflow when positive)
    tax_rate: float
    cost_of_equity: float
    pre_tax_cost_of_debt: float
    target_debt_weight: float             # D / (D + E) at market value
    terminal_method: str = "gordon"       # "gordon" or "exit_multiple"
    terminal_growth: float = 0.0
    exit_multiple: float = 0.0            # EV / EBITDA applied to year-N EBITDA
    mid_year: bool = True
    net_debt: float = 0.0
    nci: float = 0.0                      # non-controlling interests, at fair value
    associates: float = 0.0               # equity-accounted investments, at fair value
    shares_outstanding: float = 1.0
    notes: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        n = len(self.years)
        for name in ("revenue", "ebitda", "da", "capex", "delta_nwc"):
            if len(getattr(self, name)) != n:
                raise ValueError(f"{name} must have one value per projection year")
        if list(self.years) != list(range(self.years[0], self.years[0] + n)):
            raise ValueError("years must be consecutive")
        if self.terminal_method not in ("gordon", "exit_multiple"):
            raise ValueError("terminal_method must be 'gordon' or 'exit_multiple'")
        if not 0 <= self.target_debt_weight < 1:
            raise ValueError("target_debt_weight must be in [0, 1)")
        if self.shares_outstanding <= 0:
            raise ValueError("shares_outstanding must be positive")


@dataclass(frozen=True)
class DCFOutput:
    wacc: float
    ebit: tuple[float, ...]
    nopat: tuple[float, ...]
    fcff: tuple[float, ...]
    discount_period: tuple[float, ...]
    discount_factor: tuple[float, ...]
    pv_fcff: tuple[float, ...]
    terminal_value: float
    tv_discount_period: float
    pv_terminal_value: float
    enterprise_value: float
    equity_value: float
    value_per_share: float

    def to_dict(self) -> dict:
        return asdict(self)


def wacc(inputs: DCFInputs) -> float:
    w_d = inputs.target_debt_weight
    return (1 - w_d) * inputs.cost_of_equity + w_d * inputs.pre_tax_cost_of_debt * (1 - inputs.tax_rate)


def run_dcf(inputs: DCFInputs) -> DCFOutput:
    r = wacc(inputs)
    n = len(inputs.years)
    ebit = tuple(e - d for e, d in zip(inputs.ebitda, inputs.da))
    nopat = tuple(x * (1 - inputs.tax_rate) for x in ebit)
    fcff = tuple(
        np_ + d - c - w
        for np_, d, c, w in zip(nopat, inputs.da, inputs.capex, inputs.delta_nwc)
    )
    shift = 0.5 if inputs.mid_year else 0.0
    periods = tuple(t + 1 - shift for t in range(n))
    factors = tuple(1 / (1 + r) ** p for p in periods)
    pv_fcff = tuple(f * df for f, df in zip(fcff, factors))

    if inputs.terminal_method == "gordon":
        g = inputs.terminal_growth
        if g >= r:
            raise ValueError("terminal growth must be below WACC for a Gordon terminal value")
        tv = fcff[-1] * (1 + g) / (r - g)
        tv_period = n - shift
    else:
        tv = inputs.exit_multiple * inputs.ebitda[-1]
        tv_period = float(n)
    pv_tv = tv / (1 + r) ** tv_period

    ev = sum(pv_fcff) + pv_tv
    equity = ev - inputs.net_debt - inputs.nci + inputs.associates
    return DCFOutput(
        wacc=r,
        ebit=ebit,
        nopat=nopat,
        fcff=fcff,
        discount_period=periods,
        discount_factor=factors,
        pv_fcff=pv_fcff,
        terminal_value=tv,
        tv_discount_period=tv_period,
        pv_terminal_value=pv_tv,
        enterprise_value=ev,
        equity_value=equity,
        value_per_share=equity / inputs.shares_outstanding,
    )


def with_terminal(
    inputs: DCFInputs,
    out: DCFOutput,
    *,
    terminal_value: float | None = None,
    tv_discount_period: float | None = None,
) -> DCFOutput:
    """Recompute a model's valuation lines with a different terminal value treatment.

    Used to build the as-modelled side of a planted error that sits in the
    terminal value (wrong discount period, value counted twice): the explicit
    period, WACC and bridge stay exactly as the engine computed them, and every
    line downstream of the terminal value is recomputed, not patched.
    """
    tv = out.terminal_value if terminal_value is None else terminal_value
    period = out.tv_discount_period if tv_discount_period is None else tv_discount_period
    pv_tv = tv / (1 + out.wacc) ** period
    ev = sum(out.pv_fcff) + pv_tv
    equity = ev - inputs.net_debt - inputs.nci + inputs.associates
    return replace(
        out,
        terminal_value=tv,
        tv_discount_period=period,
        pv_terminal_value=pv_tv,
        enterprise_value=ev,
        equity_value=equity,
        value_per_share=equity / inputs.shares_outstanding,
    )


def with_tv_in_final_flow(inputs: DCFInputs, out: DCFOutput) -> DCFOutput:
    """Fold the terminal value into the final-year flow and still add it to EV.

    Builds the as-modelled side of a ``tv_double_count`` error: the analyst adds
    the terminal value to the last FCFF line (a common layout for exit-year cash
    flows), discounts that line with the explicit flows, and then adds the PV of
    the terminal value to EV a second time. The terminal value itself, WACC and
    the bridge are the engine's; FCFF, PV and every line below are recomputed.
    """
    fcff = out.fcff[:-1] + (out.fcff[-1] + out.terminal_value,)
    pv_fcff = tuple(f * df for f, df in zip(fcff, out.discount_factor))
    ev = sum(pv_fcff) + out.pv_terminal_value
    equity = ev - inputs.net_debt - inputs.nci + inputs.associates
    return replace(
        out,
        fcff=fcff,
        pv_fcff=pv_fcff,
        enterprise_value=ev,
        equity_value=equity,
        value_per_share=equity / inputs.shares_outstanding,
    )
