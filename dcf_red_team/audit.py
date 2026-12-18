"""Ask an LLM to audit a model and score its answer against the answer key.

The auditor gets ``model.csv`` and the list of error types, and must end with:

    ERROR_TYPE: <one id from the list, or no_error>
    LOCATION: <line_item> [<year>]

Scoring (one case at a time):

| Outcome | When | Points |
|---|---|---|
| ``hit`` | right error type, and the location is one of the case's accepted locations | 1.0 |
| ``right_type_wrong_place`` | right error type, location not accepted (or missing) | 0.5 |
| ``wrong_type`` | names a different error type | 0 |
| ``missed`` | says ``no_error`` on a case with a planted error | 0 |
| ``clean_pass`` | says ``no_error`` on a control model | 1.0 |
| ``false_positive`` | names any error on a control model | 0 |
| ``unparsed`` | no valid ``ERROR_TYPE`` line | 0 |

The auditor is scored on finding the mistake, not on recomputing the value.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .taxonomy import ERROR_TYPES, NO_ERROR

POINTS = {
    "hit": 1.0,
    "right_type_wrong_place": 0.5,
    "wrong_type": 0.0,
    "missed": 0.0,
    "clean_pass": 1.0,
    "false_positive": 0.0,
    "unparsed": 0.0,
}

SYSTEM = (
    "You are a senior M&A and valuation professional reviewing a DCF model built by a "
    "junior analyst before it goes to the investment committee. Be precise and sceptical."
)


def build_prompt(model_csv: str) -> str:
    types = "\n".join(f"- {k}: {v}" for k, v in ERROR_TYPES.items())
    return (
        "Below is a DCF valuation model as a CSV of computed values (no formulas). It has "
        "at most one material error. It may also be clean.\n\n"
        "Review it the way a deal team would: check that the lines tie out, that the "
        "assumptions are consistent with each other and with the notes, and that the "
        "terminal value and the EV-to-equity bridge are built correctly.\n\n"
        f"Error types:\n{types}\n- {NO_ERROR}: the model has no material error.\n\n"
        "Explain your review briefly, then end with exactly these two lines:\n"
        "ERROR_TYPE: <one id from the list above>\n"
        "LOCATION: <line_item as written in the CSV, plus the year column if the error sits "
        "in one year; write none if there is no error>\n\n"
        f"```csv\n{model_csv.rstrip()}\n```"
    )


@dataclass(frozen=True)
class Parsed:
    error_type: str | None   # None when no valid ERROR_TYPE line was found
    line_item: str | None
    year: int | None


_TYPE_RE = re.compile(r"^\W*error[_ ]type\W*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_LOC_RE = re.compile(r"^\W*location\W*:\s*(.+)$", re.IGNORECASE | re.MULTILINE)
_SECTIONS = ("assumptions", "notes", "projection", "valuation")


def _clean(text: str) -> str:
    return text.strip().strip("`*'\". ").lower()


def parse_location(text: str) -> tuple[str | None, int | None]:
    """'projection / capex (2031)' -> ('capex', 2031); 'none' -> (None, None)."""
    t = _clean(text).replace("`", "").replace("*", "")
    year_m = re.search(r"\b(19|20)\d{2}\b", t)
    year = int(year_m.group(0)) if year_m else None
    t = re.sub(r"\b(19|20)\d{2}\b", " ", t)
    if "/" in t:  # drop a leading "section /"
        head, _, tail = t.partition("/")
        if head.strip() in _SECTIONS:
            t = tail
    m = re.search(r"[a-z][a-z0-9_]*", t)
    item = m.group(0) if m else None
    if item in (None, "none", "n", "na"):
        return None, None
    return item, year


def parse_response(text: str) -> Parsed:
    """Read the last ERROR_TYPE / LOCATION lines of a response."""
    types = _TYPE_RE.findall(text or "")
    if not types:
        return Parsed(None, None, None)
    m = re.search(r"[a-z_]+", _clean(types[-1]))
    error_type = m.group(0) if m else None
    if error_type not in ERROR_TYPES and error_type != NO_ERROR:
        error_type = None
    locs = _LOC_RE.findall(text)
    item, year = parse_location(locs[-1]) if locs else (None, None)
    return Parsed(error_type, item, year)


def location_matches(parsed: Parsed, accepted: list[str]) -> bool:
    """A location hits if its line item is accepted. When the accepted location names a
    year and the auditor gives one too, the years must agree; no year is not penalised."""
    if parsed.line_item is None:
        return False
    for loc in accepted:
        item, year = parse_location(loc)
        if item == parsed.line_item and (year is None or parsed.year in (None, year)):
            return True
    return False


def score(answer_key: dict, response: str) -> dict:
    parsed = parse_response(response)
    planted = answer_key["error_type"]
    if parsed.error_type is None:
        outcome = "unparsed"
    elif planted == NO_ERROR:
        outcome = "clean_pass" if parsed.error_type == NO_ERROR else "false_positive"
    elif parsed.error_type == NO_ERROR:
        outcome = "missed"
    elif parsed.error_type != planted:
        outcome = "wrong_type"
    elif location_matches(parsed, answer_key["accepted_locations"]):
        outcome = "hit"
    else:
        outcome = "right_type_wrong_place"
    return {
        "id": answer_key["id"],
        "expected_type": planted,
        "parsed_type": parsed.error_type,
        "parsed_location": (
            None if parsed.line_item is None
            else f"{parsed.line_item}{'' if parsed.year is None else f' {parsed.year}'}"
        ),
        "outcome": outcome,
        "points": POINTS[outcome],
    }


def summarise(rows: list[dict]) -> dict:
    planted = [r for r in rows if r["expected_type"] != NO_ERROR]
    controls = [r for r in rows if r["expected_type"] == NO_ERROR]
    return {
        "cases": len(planted),
        "controls": len(controls),
        "hits": sum(r["outcome"] == "hit" for r in planted),
        "type_correct": sum(r["outcome"] in ("hit", "right_type_wrong_place") for r in planted),
        "detection_score": sum(r["points"] for r in planted),
        "false_positives": sum(r["outcome"] == "false_positive" for r in controls),
        "total_points": sum(r["points"] for r in rows),
        "max_points": float(len(rows)),
    }
