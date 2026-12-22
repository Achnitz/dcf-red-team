# dcf-red-team

Benchmark of DCF models with one planted error each, plus an answer key. Layout and case format are in README.md.

## Hard rules

- This repo is public. Use only fictional companies and figures. Never add an employer's name, data, models or documents.
- `cases/` and `examples/` are build outputs. Never edit a `model.csv` or `answer_key.json` by hand: change the code, then run `python -m dcf_red_team.build_cases` and commit the result.
- Every number in an answer key comes from the engine in `model.py`. Don't type in a computed value.
- Nothing the auditor sees (case path, `model.csv`, notes) may hint at the planted error.
- Real audit runs cost money. Use `--provider mock` unless asked for a real model. Mock runs write a `.md` scorecard to `results/` that git does not ignore: delete it, never commit it as a result. Never commit API keys.
- Code, docs and commit messages are in English.

## How much to test

- After a change to a case or to the engine, rebuild first: a test compares the committed files with a fresh build.
- Run the tests for what you changed, once: `python -m pytest -q tests/test_model.py` (engine, rendering, cases) or `tests/test_audit.py` (prompt, parsing, scoring).
- Run `python -m pytest -q` once at the end. CI does both on three Python versions, so don't repeat them locally.
- For a README or comment change, run nothing.
- Don't benchmark, compare old and new, or re-run passing tests unless asked.
- A change to a convention in `model.py`, or a new error type, moves answer keys. There, check the affected values by an independent calculation before committing.

## Scope and review

- Do what was asked. List other work worth doing at the end and leave it alone.
- Anything people will read (README, a scorecard in `results/`, a case description) gets one critique from a fresh subagent before it is committed. Give it the text and the audience, not your reasoning, and ask what is wrong, unclear or unsupported. Fix what holds up. Two rounds at most.
