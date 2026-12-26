"""Versioned prompt and model registry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from services.common.config import ROOT


def load_prompts(directory: Path | None = None) -> list[dict[str, Any]]:
    path = directory or (ROOT / "evals" / "prompts")
    prompts = []
    for file in sorted(path.glob("*.yaml")):
        prompts.append(yaml.safe_load(file.read_text(encoding="utf-8")))
    return prompts


def active_prompt(prompt_id: str, directory: Path | None = None) -> dict[str, Any]:
    matches = [
        item
        for item in load_prompts(directory)
        if item.get("id") == prompt_id and item.get("status") == "active"
    ]
    if not matches:
        raise KeyError(f"no active prompt '{prompt_id}'")
    matches.sort(key=lambda item: item.get("version", "0"), reverse=True)
    return matches[0]


def rollback_target(prompt_id: str, directory: Path | None = None) -> str | None:
    return active_prompt(prompt_id, directory).get("rollback_to")
