"""Client-facing OpenAPI nullability is independent of property presence."""
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from tools.export_openapi import _nullable, browser_schema


@pytest.mark.parametrize("value", [
    {"type": "number"},
    {"type": "integer"},
    {"type": "string"},
    {"type": "boolean"},
    {"type": "string", "enum": ["EU", "AM"]},
    {"$ref": "#/components/schemas/Reading"},
])
@pytest.mark.parametrize("required", [False, True])
def test_nullable_pair_preserves_validation(value, required):
    components = {"Reading": {"type": "object", "required": ["value"]}}
    field = {"title": "Reading", "anyOf": [{"type": "null"}, value]}
    original = {"type": "object", "properties": {"reading": field}, "components": {"schemas": components}}
    if required:
        original["required"] = ["reading"]
    changed = deepcopy(original)
    _nullable(changed, components)
    result = changed["properties"]["reading"]
    assert result["title"] == "Reading"
    if "$ref" in value:
        assert result["oneOf"] == field["anyOf"]
    else:
        assert result["type"] == [value["type"], "null"]
    before, after = map(Draft202012Validator, (original, changed))
    assert before.is_valid({}) == after.is_valid({}) == (not required)
    for item in (None, 42, 0.1, True, "", "EU", "other", [], {}, {"value": 1}):
        body = {"reading": item}
        assert before.is_valid(body) == after.is_valid(body)


def test_overlapping_or_constrained_unions_are_untouched():
    components = {"Reading": {"type": ["object", "null"]}}
    for variant in ({"$ref": "#/components/schemas/Reading"}, {"type": "integer", "minimum": 1}):
        field = {"anyOf": [variant, {"type": "null"}]}
        changed = deepcopy(field)
        _nullable(changed, components)
        assert changed == field


def test_exported_fields_keep_their_shape():
    schema = browser_schema()
    models = schema["components"]["schemas"]
    assert "name_en" in models["City"]["required"]
    assert models["City"]["properties"]["name_en"]["type"] == ["string", "null"]
    query = schema["paths"]["/api/cities"]["get"]["parameters"]
    region = next(p["schema"] for p in query if p["name"] == "region")
    assert region["type"] == ["string", "null"]
    assert region["enum"] == ["EU", "AS", "AF", "AM", "OC", None]
    sunlight = next(m["properties"]["sunlight"] for m in models.values() if "sunlight" in m.get("properties", {}))
    assert sunlight["items"]["prefixItems"][1]["type"] == ["string", "null"]
