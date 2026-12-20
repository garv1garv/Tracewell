"""Canonicalization and SHA-256 hashing for requests."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import unicodedata
from typing import Any
from urllib.parse import urlsplit


def _normalize_value(val: Any) -> Any:
    """Recursively normalize strings (NFC), floats, and dict keys."""
    if isinstance(val, str):
        return unicodedata.normalize("NFC", val)
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return str(val)
        # Normalize -0.0 to 0.0 and keep float representation clean
        if val == 0.0:
            return 0.0
        return val
    if isinstance(val, dict):
        return {
            unicodedata.normalize("NFC", str(k)): _normalize_value(v)
            for k, v in sorted(val.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(val, list):
        return [_normalize_value(item) for item in val]
    return val


def canonical_json(obj: Any) -> str:
    """Serialize obj to canonical JSON: sorted keys, no whitespace, NFC strings.

    Args:
        obj: JSON-serializable Python value.

    Returns:
        Canonical JSON string.
    """
    normalized = _normalize_value(obj)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def drop_volatile_fields(body: Any, volatile_fields: list[str]) -> Any:
    """Return a copy of body with volatile dot-separated fields removed.

    Args:
        body: Parsed JSON body.
        volatile_fields: Dot-separated field paths to remove.

    Returns:
        Copy of body without volatile fields.
    """
    if not volatile_fields or not isinstance(body, dict):
        return body
    cloned = copy.deepcopy(body)
    for field_path in volatile_fields:
        parts = [p for p in field_path.split(".") if p]
        if not parts:
            continue
        _drop_path(cloned, parts)
    return cloned


def _drop_path(node: Any, parts: list[str]) -> None:
    if not isinstance(node, dict):
        return
    key = parts[0]
    if key not in node:
        return
    if len(parts) == 1:
        del node[key]
    else:
        _drop_path(node[key], parts[1:])


def normalize_request(
    method: str,
    url: str,
    body: Any,
    volatile_fields: list[str] | None = None,
    include_query: bool = False,
) -> dict[str, Any]:
    """Normalize an HTTP request into a canonical dict for hashing.

    Args:
        method: HTTP method (e.g., 'POST').
        url: Full URL or path.
        body: Parsed JSON body (or raw string/None).
        volatile_fields: Dot-separated fields to drop from body.
        include_query: Whether to include URL query string.

    Returns:
        Normalized request dict with keys: method, path, body.
    """
    parsed = urlsplit(url)
    path = parsed.path or "/"
    if include_query and parsed.query:
        path = f"{path}?{parsed.query}"

    cleaned_body = drop_volatile_fields(body, volatile_fields or [])
    return {
        "method": method.upper(),
        "path": path,
        "body": cleaned_body,
    }


def hash_request(
    method: str,
    url: str,
    body: Any,
    volatile_fields: list[str] | None = None,
    include_query: bool = False,
) -> str:
    """Compute SHA-256 hex digest of the canonicalized request.

    Args:
        method: HTTP method.
        url: Request URL.
        body: Parsed JSON body.
        volatile_fields: Dot-separated fields to drop before hashing.
        include_query: Whether to include URL query string.

    Returns:
        64-character lowercase hex SHA-256 digest.
    """
    norm = normalize_request(
        method=method,
        url=url,
        body=body,
        volatile_fields=volatile_fields,
        include_query=include_query,
    )
    payload = canonical_json(norm).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()
