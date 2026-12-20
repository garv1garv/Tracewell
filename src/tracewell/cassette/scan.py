"""Secret and PII pattern scanner for Tracewell cassettes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("openai_key", re.compile(r"sk-[A-Za-z0-9_-]{16,}")),
    ("bearer_token", re.compile(r"Bearer\s+[A-Za-z0-9._-]{16,}")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
]


@dataclass
class ScanFinding:
    """A single secret or PII pattern match in a cassette file."""

    file: Path
    pattern_name: str


def scan_cassettes(base_dir: Path | str = ".tracewell") -> list[ScanFinding]:
    """Scan all files under `base_dir` for likely secrets or PII."""
    root = Path(base_dir)
    if not root.exists():
        return []
    findings: list[ScanFinding] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for name, pat in PATTERNS:
            if pat.search(text):
                findings.append(ScanFinding(file=path, pattern_name=name))
    return findings
