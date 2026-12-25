"""CLI for generating and verifying PII-free staging datasets."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sandbox.generator import generate_dataset
from sandbox.pii import scan_for_pii


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate PII-free synthetic staging data")
    parser.add_argument("--tickets", type=int, default=8)
    parser.add_argument("--invoices", type=int, default=6)
    parser.add_argument("--documents", type=int, default=5)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--verify-only", type=Path, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.verify_only:
        payload = json.loads(args.verify_only.read_text())
    else:
        payload = generate_dataset(
            tickets=args.tickets,
            invoices=args.invoices,
            documents=args.documents,
        )
        rendered = json.dumps(payload, indent=2)
        if args.output:
            args.output.write_text(rendered + "\n")
        else:
            sys.stdout.write(rendered + "\n")
    findings = scan_for_pii(payload)
    if findings:
        sys.stderr.write(json.dumps({"pii_findings": findings}, indent=2) + "\n")
        return 2
    sys.stderr.write("pii_scan: clean\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
