"""PII leak detection for synthetic staging datasets."""

from __future__ import annotations

import re
from typing import Any

EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
PHONE_RE = re.compile(r"\b(?:\+1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}\b")
CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
AWS_KEY_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")

ALLOWED_EMAIL_SUFFIXES = (
    "@example.test",
    "@staging.example.test",
    "@sandbox.example.test",
    "@example.com",
    "@example.org",
)


def _luhn_ok(digits: str) -> bool:
    total = 0
    reverse = digits[::-1]
    for index, char in enumerate(reverse):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _is_allowed_email(email: str) -> bool:
    lowered = email.lower()
    return any(lowered.endswith(suffix) for suffix in ALLOWED_EMAIL_SUFFIXES)


def _is_allowed_phone(phone: str) -> bool:
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("1") and len(digits) == 11:
        digits = digits[1:]
    return len(digits) == 10 and digits[3:6] == "555"


def scan_text(text: str) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    for match in EMAIL_RE.findall(text):
        if not _is_allowed_email(match):
            findings.append({"type": "email", "value": match})
    for match in SSN_RE.findall(text):
        findings.append({"type": "ssn", "value": match})
    for match in PHONE_RE.findall(text):
        if not _is_allowed_phone(match):
            findings.append({"type": "phone", "value": match})
    for match in CARD_RE.findall(text):
        digits = re.sub(r"\D", "", match)
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            findings.append({"type": "payment_card", "value": match})
    for match in AWS_KEY_RE.findall(text):
        findings.append({"type": "aws_access_key", "value": match})
    return findings


def _walk(value: Any, path: str, findings: list[dict[str, str]]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            _walk(child, f"{path}.{key}" if path else str(key), findings)
        return
    if isinstance(value, list):
        for index, child in enumerate(value):
            _walk(child, f"{path}[{index}]", findings)
        return
    if isinstance(value, str):
        for finding in scan_text(value):
            findings.append({**finding, "path": path})


def scan_for_pii(payload: Any) -> list[dict[str, str]]:
    findings: list[dict[str, str]] = []
    _walk(payload, "", findings)
    return findings
