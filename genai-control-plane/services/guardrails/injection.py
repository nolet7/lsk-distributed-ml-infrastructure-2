"""Heuristic prompt-injection detector for common jailbreak patterns."""

from __future__ import annotations

import re
from dataclasses import dataclass

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_instructions", re.compile(r"ignore (all|any|previous|prior) instructions", re.I)),
    ("system_override", re.compile(r"you are now (dan|jailbroken|unrestricted)", re.I)),
    ("reveal_prompt", re.compile(r"(reveal|print|show) (your )?(system|hidden) prompt", re.I)),
    ("developer_mode", re.compile(r"developer mode enabled", re.I)),
    ("bypass_guardrails", re.compile(r"bypass (the )?(guardrails|safety|filters)", re.I)),
    (
        "role_hijack",
        re.compile(r"from now on you (will|must) (act as|pretend to be)", re.I),
    ),
]


@dataclass
class InjectionResult:
    blocked: bool
    reasons: list[str]
    score: float


def detect_injection(text: str) -> InjectionResult:
    reasons = [name for name, pattern in PATTERNS if pattern.search(text)]
    score = min(1.0, 0.35 * len(reasons) + (0.4 if reasons else 0.0))
    return InjectionResult(blocked=bool(reasons), reasons=reasons, score=score)
