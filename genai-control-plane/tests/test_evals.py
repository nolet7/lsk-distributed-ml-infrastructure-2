import asyncio

from evals.registry import active_prompt, rollback_target
from evals.runner import run_evals


def test_prompt_registry_versions() -> None:
    prompt = active_prompt("rag.answer")
    assert prompt["version"] == "1.1.0"
    assert rollback_target("rag.answer") == "1.0.0"


def test_eval_harness_passes() -> None:
    report = asyncio.run(run_evals())
    assert report["passed"] is True
    assert report["scores"]["tool_call_accuracy"] == 1.0
