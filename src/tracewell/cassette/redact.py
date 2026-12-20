"""Header allowlist and optional body-field redaction hooks."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

# Strict allowlist: only these headers are ever written to a cassette.
# Everything else (Authorization, x-api-key, cookies, org/project ids, etc.) is dropped.
ALLOWED_HEADERS: frozenset[str] = frozenset({"content-type", "accept"})


def filter_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Return a new dict containing only allowlisted headers (lowercased keys).

    Args:
        headers: Raw HTTP headers mapping.

    Returns:
        Filtered dictionary with only allowlisted headers.
    """
    if not headers:
        return {}
    return {k.lower(): v for k, v in headers.items() if k.lower() in ALLOWED_HEADERS}


def redact_body(body: Any, body_paths: list[str]) -> Any:
    """Replace values at configured dot-separated JSON paths with '[REDACTED]'.

    This is applied to stored blobs AFTER computing request_hash so replay
    still matches.

    Args:
        body: Parsed JSON-compatible Python structure.
        body_paths: List of dot-separated paths (e.g. ['metadata.email']).

    Returns:
        A deep copy of body with matching paths redacted.
    """
    if not body_paths or not isinstance(body, (dict, list)):
        return body

    cloned = copy.deepcopy(body)
    for path in body_paths:
        parts = [p for p in path.split(".") if p]
        if not parts:
            continue
        _redact_path(cloned, parts)
    return cloned


def _redact_path(node: Any, parts: list[str]) -> None:
    key = parts[0]
    if isinstance(node, dict):
        if key not in node:
            return
        if len(parts) == 1:
            node[key] = "[REDACTED]"
        else:
            _redact_path(node[key], parts[1:])
    elif isinstance(node, list):
        if key == "*":
            for item in node:
                if len(parts) > 1:
                    _redact_path(item, parts[1:])
        else:
            try:
                idx = int(key)
            except ValueError:
                return
            if 0 <= idx < len(node):
                if len(parts) == 1:
                    node[idx] = "[REDACTED]"
                else:
                    _redact_path(node[idx], parts[1:])
