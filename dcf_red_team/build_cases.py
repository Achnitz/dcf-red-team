"""Write every case to disk: cases/<id>/model.csv + answer_key.json.

The clean control model goes to examples/control-00/. Run from the repo root:

    python -m dcf_red_team.build_cases
"""
from __future__ import annotations

import json
from pathlib import Path

from .cases import CASES, Case, reference_case, validate_case
from .render import render_csv

ROOT = Path(__file__).resolve().parent.parent


def write_case(case: Case, base: Path) -> Path:
    validate_case(case)
    folder = base / case.id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "model.csv").write_text(render_csv(case.inputs, case.as_modelled), encoding="utf-8")
    (folder / "answer_key.json").write_text(
        json.dumps(case.answer_key(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return folder


def build_all(root: Path = ROOT) -> list[Path]:
    written = [write_case(reference_case(), root / "examples")]
    ids = set()
    for make in CASES:
        case = make()
        if case.id in ids:
            raise ValueError(f"duplicate case id {case.id}")
        ids.add(case.id)
        written.append(write_case(case, root / "cases"))
    return written


if __name__ == "__main__":
    for folder in build_all():
        print(f"wrote {folder.relative_to(ROOT)}")
