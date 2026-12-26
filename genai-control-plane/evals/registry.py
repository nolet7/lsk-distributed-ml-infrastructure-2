"""Versioned prompt and model registry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from services.common.config import ROOT, get_settings


def _default_prompts_dir() -> Path:
    try:
        return get_settings().prompts_dir
    except Exception:
        return ROOT / "evals" / "prompts"


def load_prompts(directory: Path | None = None) -> list[dict[str, Any]]:
    path = directory or _default_prompts_dir()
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


def resolve_prompt(
    prompt_id: str,
    version: str | None = None,
    directory: Path | None = None,
) -> dict[str, Any]:
    if version is None:
        return active_prompt(prompt_id, directory)
    matches = [
        item
        for item in load_prompts(directory)
        if item.get("id") == prompt_id and str(item.get("version")) == str(version)
    ]
    if not matches:
        raise KeyError(f"no prompt '{prompt_id}' version '{version}'")
    return matches[0]


def prompt_files(directory: Path | None = None) -> list[tuple[Path, dict[str, Any]]]:
    path = directory or _default_prompts_dir()
    items = []
    for file in sorted(path.glob("*.yaml")):
        items.append((file, yaml.safe_load(file.read_text(encoding="utf-8"))))
    return items
