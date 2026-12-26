"""PII detection and redaction for email, SSN, phone, and credit card patterns."""

from __future__ import annotations

import re
from dataclasses import dataclass

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
PHONE_RE = re.compile(r"\b(?:\+1[-.\s]?)?(?:\(?\d{3}\)?[-.\s]?)\d{3}[-.\s]?\d{4}\b")
CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b")

REDACTIONS = {
    "email": "[REDACTED_EMAIL]",
    "ssn": "[REDACTED_SSN]",
    "phone": "[REDACTED_PHONE]",
    "credit_card": "[REDACTED_CARD]",
}


@dataclass
class PiiFinding:
    entity: str
    value: str


def _luhn_ok(digits: str) -> bool:
    total = 0
    reverse = digits[::-1]
    for idx, char in enumerate(reverse):
        n = int(char)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def detect_pii(text: str) -> list[PiiFinding]:
    findings: list[PiiFinding] = []
    for match in EMAIL_RE.finditer(text):
        findings.append(PiiFinding("email", match.group(0)))
    for match in SSN_RE.finditer(text):
        findings.append(PiiFinding("ssn", match.group(0)))
    for match in PHONE_RE.finditer(text):
        findings.append(PiiFinding("phone", match.group(0)))
    for match in CARD_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            findings.append(PiiFinding("credit_card", match.group(0)))
    return findings


def redact_pii(text: str) -> tuple[str, list[PiiFinding]]:
    findings = detect_pii(text)
    redacted = text
    # Replace longer/more specific values first to avoid partial overlaps.
    for finding in sorted(findings, key=lambda item: len(item.value), reverse=True):
        redacted = redacted.replace(finding.value, REDACTIONS[finding.entity])
    return redacted, findings
