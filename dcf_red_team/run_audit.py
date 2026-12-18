"""Send every model (control + planted-error cases) to an LLM auditor and score it.

Examples:
  python -m dcf_red_team.run_audit --provider mock
  python -m dcf_red_team.run_audit --provider anthropic --model claude-opus-5-5
  python -m dcf_red_team.run_audit --provider openrouter --model openai/gpt-5

Writes results/<label>-<timestamp>.jsonl (every response) and a .md scorecard.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .audit import SYSTEM, build_prompt, score, summarise
from .providers import get_provider, mock_provider

ROOT = Path(__file__).resolve().parent.parent


def load_models(root: Path = ROOT) -> list[dict]:
    """Every folder with model.csv + answer_key.json: controls first, then cases."""
    folders = sorted((root / "examples").glob("*/")) + sorted((root / "cases").glob("*/"))
    items = []
    for f in folders:
        if (f / "model.csv").exists() and (f / "answer_key.json").exists():
            items.append({
                "model_csv": (f / "model.csv").read_text(encoding="utf-8"),
                "answer_key": json.loads((f / "answer_key.json").read_text(encoding="utf-8")),
            })
    return items


def call_with_retry(call, retries: int = 2) -> str:
    """Retry transient API errors; a persistent failure is scored as unparsed."""
    for attempt in range(retries + 1):
        try:
            return call()
        except Exception as exc:  # noqa: BLE001 - provider SDKs raise many types
            if attempt == retries:
                return f"API_ERROR: {type(exc).__name__}: {exc}"
            time.sleep(2 * (attempt + 1))
    return ""


def run(items: list[dict], ask) -> list[dict]:
    """ask(case_id, system, prompt) -> response text."""
    rows = []
    for it in items:
        key = it["answer_key"]
        prompt = build_prompt(it["model_csv"])
        response = call_with_retry(lambda: ask(key["id"], SYSTEM, prompt))
        row = score(key, response)
        row["response"] = response
        rows.append(row)
    return rows


def scorecard(rows: list[dict], label: str) -> str:
    s = summarise(rows)
    lines = [
        f"# Audit scorecard: {label}", "",
        f"**Detection: {s['detection_score']:g}/{s['cases']}** "
        f"({s['hits']} hits, {s['type_correct']} with the right error type) · "
        f"**False positives on controls: {s['false_positives']}/{s['controls']}**", "",
        "| Model | Planted | Auditor said | Location | Outcome | Points |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(f"| {r['id']} | {r['expected_type']} | {r['parsed_type'] or '-'} | "
                     f"{r['parsed_location'] or '-'} | {r['outcome']} | {r['points']:g} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--provider", default="mock",
                    choices=["mock", "anthropic", "openai", "openrouter"])
    ap.add_argument("--model", default=None)
    args = ap.parse_args()

    items = load_models()
    if args.provider == "mock":
        ask = mock_provider({it["answer_key"]["id"]: it["answer_key"] for it in items})
    else:
        call = get_provider(args.provider, args.model)
        ask = lambda _id, system, prompt: call(system, prompt)  # noqa: E731

    label = f"{args.provider}{':' + args.model if args.model else ''}"
    rows = run(items, ask)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    safe = label.replace(":", "_").replace("/", "_")
    (out / f"{safe}-{stamp}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    card = scorecard(rows, label)
    (out / f"{safe}-{stamp}.md").write_text(card, encoding="utf-8")
    print(card)


if __name__ == "__main__":
    main()
