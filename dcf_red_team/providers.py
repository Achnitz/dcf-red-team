"""Model providers for the auditor. Each one is a callable: (system, prompt) -> text.

- "mock":       offline oracle that answers from the answer key (pipeline check only)
- "anthropic":  needs ANTHROPIC_API_KEY and `pip install anthropic`
- "openai":     needs OPENAI_API_KEY and `pip install openai`
- "openrouter": needs OPENROUTER_API_KEY and `pip install openai`; model names as
                listed on openrouter.ai/models, e.g. "openai/gpt-5"
"""
from __future__ import annotations

import os
from typing import Callable

Call = Callable[[str, str], str]


def mock_provider(answer_keys: dict[str, dict]) -> Callable[[str, str, str], str]:
    """Answers each case from its key. Used to check the pipeline end to end."""
    def call(case_id: str, system: str, prompt: str) -> str:
        key = answer_keys[case_id]
        loc = key["accepted_locations"][0] if key["accepted_locations"] else "none"
        return f"(mock review)\nERROR_TYPE: {key['error_type']}\nLOCATION: {loc}"
    return call


def anthropic_provider(model: str) -> Call:
    import anthropic

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    def call(system: str, prompt: str) -> str:
        msg = client.messages.create(
            model=model, max_tokens=4000, system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    return call


def _openai_compatible(model: str, api_key: str, base_url: str | None = None) -> Call:
    from openai import OpenAI

    client = OpenAI(api_key=api_key, base_url=base_url)

    def call(system: str, prompt: str) -> str:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": prompt}],
        )
        return resp.choices[0].message.content or ""
    return call


def get_provider(name: str, model: str | None) -> Call:
    if name == "anthropic":
        return anthropic_provider(model or "claude-sonnet-5-5")
    if name == "openai":
        return _openai_compatible(model or "gpt-5", os.environ["OPENAI_API_KEY"])
    if name == "openrouter":
        if not model:
            raise ValueError("--model is required with openrouter (see openrouter.ai/models)")
        return _openai_compatible(model, os.environ["OPENROUTER_API_KEY"],
                                  "https://openrouter.ai/api/v1")
    raise ValueError(f"unknown provider: {name}")
