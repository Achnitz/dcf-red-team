# dcf-red-team

[![tests](https://github.com/Achnitz/dcf-red-team/actions/workflows/tests.yml/badge.svg)](https://github.com/Achnitz/dcf-red-team/actions/workflows/tests.yml)

**Valuation models with one planted error each, and an answer key, for testing whether an LLM can review a DCF the way a deal team does.**

In [`llm-finance-eval`](https://github.com/Achnitz/llm-finance-eval), frontier models now get single-step corporate finance calculations right almost every time. Reviewing someone else's model is a different job. Nobody asks you for a number. You get a page of computed lines and have to say what does not tie out: a terminal value counted twice, a mid-year shift applied to the explicit flows but not to the terminal value, an EV-to-equity bridge with no NCI. This repo builds that kind of review task.

Built by an M&A practitioner. All companies and figures are fictional.

## How it works

1. **One engine, in code.** [`model.py`](dcf_red_team/model.py) is a plain DCF: FCFF from an operating projection, WACC on target market-value weights, a Gordon or exit-multiple terminal value, optional mid-year convention, and a bridge with net debt, NCI and associates. Its conventions are written at the top of the file.
2. **One planted error per case.** A case takes a clean model and changes one thing. Both the as-modelled lines and the corrected value come from the engine, so the size of the error is computed, not estimated.
3. **The auditor sees numbers, not formulas.** Each case is rendered as a `model.csv` of computed lines, like a pasted-values extract from a data room. The error only shows through numbers that do not tie out.
4. **Material by construction.** Validation rejects a case whose planted error moves value per share by less than 1%.
5. **Controls.** The models in [`examples/`](examples/) have nothing planted. An auditor that finds an error there is producing a false positive, which matters as much as a miss. [`control-00`](examples/control-00/) is the plain reference model. [`control-01`](examples/control-01/) is a hard negative: three correct choices that look like planted errors (an exit-multiple terminal value discounted at 5.0 next to mid-year flows, zero NCI next to a 60%-owned joint venture, book equity disclosed but market-value weights used).

## Error types

| ID | What is planted |
|---|---|
| `tv_double_count` | Terminal value counted twice: inside the final-year flow and again in EV, or both undiscounted and discounted |
| `mid_year_misapplied` | Mid-year convention applied to the explicit flows but not to the Gordon terminal value, applied to an exit-multiple value, or applied twice |
| `bridge_missing_nci` | EV built on 100% of consolidated cash flows, but the bridge does not deduct non-controlling interests |
| `wacc_book_weights` | WACC weighted on book values of debt and equity instead of target market-value weights |
| `growth_above_wacc` | Perpetuity growth at or above WACC, or nominal growth paired with a real WACC |
| `capex_da_mismatch` | Terminal year with D&A well above capex (or capex near zero) while the business keeps growing |

## Cases

| Case | Error type | Value per share as modelled | Corrected | Impact |
|---|---|---|---|---|
| [`control-00`](examples/control-00/) | none (control) | 14.0713 | 14.0713 | 0.0% |
| [`control-01`](examples/control-01/) | none (control with decoys) | 16.0224 | 16.0224 | 0.0% |
| [`case-01`](cases/case-01/) | `mid_year_misapplied` | 15.2057 | 14.2724 | +6.5% |
| [`case-02`](cases/case-02/) | `tv_double_count` | 28.0151 | 12.9059 | +117.1% |
| [`case-03`](cases/case-03/) | `bridge_missing_nci` | 15.2713 | 14.0713 | +8.5% |
| [`case-04`](cases/case-04/) | `wacc_book_weights` | 17.4003 | 14.0713 | +23.7% |
| [`case-05`](cases/case-05/) | `growth_above_wacc` | 44.7940 | 21.0779 | +112.5% |
| [`case-06`](cases/case-06/) | `capex_da_mismatch` | 19.8459 | 14.1538 | +40.2% |
| [`case-07`](cases/case-07/) | `mid_year_misapplied` | 13.1999 | 14.0713 | -6.2% |

`case-07` is the mirror image of `case-01`: a Gordon value built on mid-year flows, discounted 5.0 years as if it were an exit price, with a note that argues for it. Together with `control-01`, where 5.0 is right, the three models test whether an auditor knows which terminal value takes which period rather than pattern-matching on "4.5 vs 5.0". It is also the first case where the error understates value.

Case folders have neutral names so an auditor that sees the path gets no hint. The answer is in each `answer_key.json`.

## Case format

```
cases/<id>/
  model.csv          # what the auditor reviews
  answer_key.json    # error type, location, description, value per share as modelled vs corrected
```

```json
{
  "id": "control-00",
  "title": "Clean reference model (control)",
  "error_type": "no_error",
  "location": "none",
  "accepted_locations": [],
  "description": "Nothing is planted. ...",
  "value_per_share_as_modelled": 14.0713,
  "value_per_share_corrected": 14.0713,
  "impact_pct": 0.0
}
```

`accepted_locations` lists the line items (with the year column when the error sits in one year) that count as pointing at the error: the root cause, plus lines where the same mistake is equally visible. Controls have none.

`model.csv` has up to four sections in one table: `assumptions` (tax, cost of equity and debt, weights, WACC, discounting convention, terminal method), `notes` (disclosures a reviewer needs, such as consolidation scope or minority stakes; only when a case has them), `projection` (revenue to FCFF, discount periods and factors, PV by year) and `valuation` (terminal value, EV, the bridge, value per share).

## Status

| Step | Status |
|---|---|
| Engine, renderer, error taxonomy, case validation, clean control model, tests and CI | Done |
| Second control with decoys that mimic `mid_year_misapplied`, `bridge_missing_nci` and `wacc_book_weights` | Done: [`control-01`](examples/control-01/) |
| Planted-error cases, one per error type | Done: 6 of 6 (`mid_year_misapplied`, `tv_double_count`, `bridge_missing_nci`, `wacc_book_weights`, `growth_above_wacc`, `capex_da_mismatch`) |
| Harder cases: subtler variants of the same error types | In progress: [`case-07`](cases/case-07/) (Gordon value on mid-year flows discounted as end-year, the mirror of `case-01`) |
| Auditor: send `model.csv` to an LLM, ask for the error type and location, score against the answer key | Done: [`audit.py`](dcf_red_team/audit.py), [`run_audit.py`](dcf_red_team/run_audit.py) |
| First audit runs on frontier models, scorecards in `results/` | Next |

## The auditor

[`run_audit.py`](dcf_red_team/run_audit.py) sends each `model.csv` (the control included) to a model with the list of error types and asks for a short review that ends with:

```
ERROR_TYPE: <error type id, or no_error>
LOCATION: <line_item> [<year>]
```

[`audit.py`](dcf_red_team/audit.py) scores the answer against the answer key:

| Outcome | When | Points |
|---|---|---|
| `hit` | right error type, location in `accepted_locations` | 1 |
| `right_type_wrong_place` | right error type, location missing or not accepted | 0.5 |
| `wrong_type` | a different error type | 0 |
| `missed` | `no_error` on a case with a planted error | 0 |
| `clean_pass` | `no_error` on a control | 1 |
| `false_positive` | any error named on a control | 0 |
| `unparsed` | no valid `ERROR_TYPE` line (API errors included, after two retries) | 0 |

The scorecard reports detection (points over the planted cases) and false positives on controls separately, so an auditor that flags everything cannot look good. A location given without a year is not penalised; a wrong year is.

```bash
python -m dcf_red_team.run_audit --provider mock                      # offline oracle: checks the pipeline
python -m dcf_red_team.run_audit --provider anthropic --model claude-opus-5-5
python -m dcf_red_team.run_audit --provider openrouter --model openai/gpt-5
```

`anthropic` needs `ANTHROPIC_API_KEY` and `pip install anthropic`; `openai` and `openrouter` need `OPENAI_API_KEY` or `OPENROUTER_API_KEY` and `pip install openai`. Each run writes `results/<model>-<timestamp>.jsonl` (every response) and a `.md` scorecard.

## Quickstart

```bash
git clone https://github.com/Achnitz/dcf-red-team.git
cd dcf-red-team
pip install -r requirements.txt

python -m pytest -q                 # engine, rendering and case checks
python -m dcf_red_team.build_cases  # regenerate examples/ and cases/ from code
```

The committed `model.csv` and `answer_key.json` files are build outputs. CI rebuilds them and fails if they drift from the code.

## Repo structure

```
dcf_red_team/
  model.py        # reference DCF engine (no dependencies) + helpers that plant terminal-value errors
  render.py       # model -> CSV the auditor reviews
  taxonomy.py     # error types
  cases.py        # case format, validation, clean reference model, CASES registry
  build_cases.py  # writes examples/ and cases/
  audit.py        # auditor prompt, answer parsing, scoring against the answer key
  providers.py    # mock oracle, Anthropic, OpenAI, OpenRouter
  run_audit.py    # runs an auditor over every model and writes a scorecard
examples/control-NN/   # control models, nothing planted (control-01 has decoys)
cases/case-NN/         # planted-error cases (model.csv + answer_key.json)
tests/                 # engine and case checks (test_model.py), auditor parsing and scoring (test_audit.py)
```

## License

MIT
