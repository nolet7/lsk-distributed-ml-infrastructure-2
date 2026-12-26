"""Eval-gated prompt promote and rollback."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

import yaml

from evals.registry import active_prompt, prompt_files, resolve_prompt, rollback_target
from evals.runner import run_evals

ROOT = Path(__file__).resolve().parents[1]


def _write_prompt(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")


def _set_status(
    prompt_id: str,
    version: str,
    directory: Path,
    *,
    activate: bool,
) -> dict[str, Any]:
    files = prompt_files(directory)
    target_path: Path | None = None
    target: dict[str, Any] | None = None
    for path, payload in files:
        if payload.get("id") == prompt_id and str(payload.get("version")) == str(version):
            target_path = path
            target = payload
            break
    if target is None or target_path is None:
        raise KeyError(f"no prompt '{prompt_id}' version '{version}'")
    if activate:
        target["status"] = "active"
        _write_prompt(target_path, target)
        for path, payload in files:
            if path == target_path or payload.get("id") != prompt_id:
                continue
            if payload.get("status") == "active":
                payload["status"] = "superseded"
                _write_prompt(path, payload)
    return target


async def promote(
    prompt_id: str,
    version: str,
    *,
    directory: Path | None = None,
    golden: Path | None = None,
    skip_eval: bool = False,
) -> dict[str, Any]:
    path = directory or (ROOT / "evals" / "prompts")
    try:
        candidate = resolve_prompt(prompt_id, version, path)
    except KeyError as exc:
        return {"promoted": False, "reason": str(exc), "evals": {"passed": False}}
    if not str(candidate.get("template") or "").strip():
        return {
            "promoted": False,
            "reason": "candidate template is empty",
            "evals": {"passed": False},
        }
    report = (
        {"passed": True}
        if skip_eval
        else await run_evals(
            golden,
            prompt_id=prompt_id,
            prompt_version=version,
            prompts_dir=path,
        )
    )
    if not report.get("passed"):
        return {"promoted": False, "reason": "eval gate failed", "evals": report}
    previous = None
    try:
        previous = active_prompt(prompt_id, path)
    except KeyError:
        previous = None
    activated = _set_status(prompt_id, version, path, activate=True)
    if previous and str(previous.get("version")) != str(version):
        activated["rollback_to"] = previous.get("version")
        for file_path, payload in prompt_files(path):
            if payload.get("id") == prompt_id and str(payload.get("version")) == str(version):
                payload["rollback_to"] = previous.get("version")
                payload["status"] = "active"
                _write_prompt(file_path, payload)
                activated = payload
    return {
        "promoted": True,
        "prompt_id": prompt_id,
        "version": version,
        "previous": None if previous is None else previous.get("version"),
        "active": activated,
        "evals": report,
    }


async def rollback(
    prompt_id: str,
    *,
    directory: Path | None = None,
    golden: Path | None = None,
    skip_eval: bool = False,
) -> dict[str, Any]:
    path = directory or (ROOT / "evals" / "prompts")
    target = rollback_target(prompt_id, path)
    if not target:
        return {
            "rolled_back": False,
            "reason": "no rollback_to version",
            "evals": {"passed": False},
        }
    try:
        resolve_prompt(prompt_id, str(target), path)
    except KeyError as exc:
        return {"rolled_back": False, "reason": str(exc), "evals": {"passed": False}}
    report = (
        {"passed": True}
        if skip_eval
        else await run_evals(
            golden,
            prompt_id=prompt_id,
            prompt_version=str(target),
            prompts_dir=path,
        )
    )
    if not report.get("passed"):
        return {"rolled_back": False, "reason": "eval gate failed", "evals": report}
    current = active_prompt(prompt_id, path)
    activated = _set_status(prompt_id, str(target), path, activate=True)
    for file_path, payload in prompt_files(path):
        if payload.get("id") == prompt_id and str(payload.get("version")) == str(
            current.get("version")
        ):
            payload["status"] = "rolled_back"
            _write_prompt(file_path, payload)
    return {
        "rolled_back": True,
        "prompt_id": prompt_id,
        "from_version": current.get("version"),
        "to_version": target,
        "active": activated,
        "evals": report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Eval-gated prompt promote/rollback")
    parser.add_argument("--prompt-id", required=True)
    parser.add_argument("--version", default=None)
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--prompts-dir", type=Path, default=None)
    parser.add_argument("--golden", type=Path, default=None)
    args = parser.parse_args(argv)
    if args.rollback:
        result = asyncio.run(
            rollback(args.prompt_id, directory=args.prompts_dir, golden=args.golden)
        )
        print(result)
        return 0 if result.get("rolled_back") else 1
    if not args.version:
        parser.error("--version is required unless --rollback is set")
    result = asyncio.run(
        promote(
            args.prompt_id,
            args.version,
            directory=args.prompts_dir,
            golden=args.golden,
        )
    )
    print(result)
    return 0 if result.get("promoted") else 1


if __name__ == "__main__":
    sys.exit(main())
