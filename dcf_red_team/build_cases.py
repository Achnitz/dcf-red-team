"""Write every case to disk: cases/<id>/model.csv + answer_key.json.

Control models (nothing planted) go to examples/<id>/. Run from the repo root:

    python -m dcf_red_team.build_cases
"""
from __future__ import annotations

import json
from pathlib import Path

from .cases import CASES, CONTROLS, Case, validate_case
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
    written = []
    ids = set()
    for makers, folder in ((CONTROLS, "examples"), (CASES, "cases")):
        for make in makers:
            case = make()
            if case.id in ids:
                raise ValueError(f"duplicate case id {case.id}")
            ids.add(case.id)
            written.append(write_case(case, root / folder))
    return written


if __name__ == "__main__":
    for folder in build_all():
        print(f"wrote {folder.relative_to(ROOT)}")
