"""Minimal JSONPath evaluator for probe body assertions.

Supports `$`, dotted keys, and bracket indexes such as `$.data.items[0].id`.
"""

from __future__ import annotations

import re
from typing import Any

_TOKEN = re.compile(r"\.([A-Za-z_][A-Za-z0-9_]*)|\[(\d+)\]|([A-Za-z_][A-Za-z0-9_]*)")


class JsonPathError(ValueError):
    """Raised when a JSONPath cannot be resolved."""


def resolve_json_path(document: Any, path: str) -> Any:
    """Resolve a simplified JSONPath against a decoded JSON document."""
    raw = path.strip()
    if not raw:
        raise JsonPathError("JSONPath must not be empty")
    if raw == "$":
        return document

    remainder = raw[1:] if raw.startswith("$") else raw
    if remainder.startswith("."):
        remainder = remainder[1:]
    if not remainder:
        return document

    current: Any = document
    cursor = 0
    matched = False
    for match in _TOKEN.finditer(remainder):
        if match.start() != cursor:
            raise JsonPathError(f"Invalid JSONPath: {path}")
        matched = True
        cursor = match.end()
        key, index, bare = match.group(1), match.group(2), match.group(3)
        if bare is not None:
            current = _get_key(current, bare, path)
        elif key is not None:
            current = _get_key(current, key, path)
        elif index is not None:
            current = _get_index(current, int(index), path)
    if not matched or cursor != len(remainder):
        raise JsonPathError(f"Invalid JSONPath: {path}")
    return current


def _get_key(current: Any, key: str, path: str) -> Any:
    if not isinstance(current, dict) or key not in current:
        raise JsonPathError(f"JSONPath {path} missing key {key!r}")
    return current[key]


def _get_index(current: Any, index: int, path: str) -> Any:
    if not isinstance(current, list) or index >= len(current):
        raise JsonPathError(f"JSONPath {path} missing index {index}")
    return current[index]
