"""JSONPath helper tests."""

import pytest

from probemesh.jsonpath import JsonPathError, resolve_json_path

DOCUMENT = {"status": "ok", "data": {"count": 3, "items": [{"id": "a"}, {"id": "b"}]}}


def test_jsonpath_root() -> None:
    assert resolve_json_path(DOCUMENT, "$") == DOCUMENT


def test_jsonpath_dotted_keys() -> None:
    assert resolve_json_path(DOCUMENT, "$.data.count") == 3
    assert resolve_json_path(DOCUMENT, "status") == "ok"


def test_jsonpath_array_index() -> None:
    assert resolve_json_path(DOCUMENT, "$.data.items[1].id") == "b"


def test_jsonpath_missing_key() -> None:
    with pytest.raises(JsonPathError):
        resolve_json_path(DOCUMENT, "$.data.missing")


def test_jsonpath_invalid_syntax() -> None:
    with pytest.raises(JsonPathError):
        resolve_json_path(DOCUMENT, "$.data..count")
