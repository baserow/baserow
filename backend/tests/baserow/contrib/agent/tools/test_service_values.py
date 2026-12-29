from typing import Any

import pytest
from rest_framework import serializers

from baserow.contrib.agent.constants import HIDDEN_VALUE
from baserow.contrib.agent.tools.formulas import to_readable_formula
from baserow.contrib.agent.tools.service_values import (
    check_known_fields,
    describe_fields,
    get_editable_fields,
    map_formulas,
)
from baserow.core.formula.types import BaserowFormulaObject
from baserow.core.services.registries import service_type_registry
from baserow.core.tools.errors import ToolInputError

IDS = {"company": "3f0c1a52-6a0e-4a57-9d0c-0c5b1f0e7aa1"}
NAMES = {input_id: name for name, input_id in IDS.items()}
DELETED = "get('tool_input.00000000-1111-4222-8333-444444444444')"
HIDDEN_URL = f"https://api.example.com/{HIDDEN_VALUE}"
HIDDEN = {"url": HIDDEN_URL, "headers.0.value": HIDDEN_VALUE}


def header(position: int, key: str, value: Any) -> dict[str, Any]:
    return {"id": position, "key": key, "value": BaserowFormulaObject.create(value)}


STORED = {
    "http_method": "GET",
    "url": BaserowFormulaObject.create("'https://api.example.com/secret'"),
    "headers": [
        header(1, "Authorization", "'Bearer CANARY'"),
        header(2, "X-Company", f"get('tool_input.{IDS['company']}')"),
        header(3, "X-Deleted", DELETED),
    ],
    "timeout": 30,
    "sample_data": {"data": "shown only"},
}


@pytest.fixture
def fields():
    return get_editable_fields(service_type_registry.get("http_request"))


def read(fields, stored=STORED, hidden=HIDDEN):
    return map_formulas(
        fields,
        stored,
        lambda path, value: hidden.get(path) or to_readable_formula(value, NAMES),
    )


def test_fields_are_described_from_the_types_serializer(fields):
    described = {field["name"]: field for field in describe_fields(fields)}

    assert described["url"]["type"] == "formula"
    assert described["timeout"]["type"] == "integer"
    assert described["http_method"]["type"] == "choice"
    assert "POST" in described["http_method"]["choices"]
    assert described["headers"]["type"] == "rows"
    key, value = described["headers"]["fields"]
    assert (key["name"], key["type"], key["required"]) == ("key", "text", True)
    assert (value["name"], value["type"]) == ("value", "formula")
    assert "required" not in value


def test_a_serializer_can_replace_the_rows_of_its_base():
    class OldRow(serializers.Serializer):
        old = serializers.CharField()

    class NewRow(serializers.Serializer):
        new = serializers.CharField()

    class Base(serializers.Serializer):
        rows_outside_fields = {"rows": OldRow(many=True), "kept": OldRow(many=True)}

    class Replaced(Base):
        rows_outside_fields = {"rows": NewRow(many=True)}

    class ReplacedType:
        def get_serializer_class(self, request_serializer=False):
            return Replaced

    fields = get_editable_fields(ReplacedType())

    assert {name: list(field.child.fields) for name, field in fields.items()} == {
        "rows": ["new"],
        "kept": ["old"],
    }


def test_filters_groups_and_sortings_are_described():
    fields = get_editable_fields(service_type_registry.get("local_baserow_list_rows"))
    described = {field["name"]: field for field in describe_fields(fields)}
    types = {
        name: {field["name"]: field["type"] for field in described[name]["fields"]}
        for name in ("filters", "filter_groups", "sortings")
    }

    assert types == {
        "filters": {
            "field": "integer",
            "type": "text",
            "value": "formula",
            "group": "text",
        },
        "filter_groups": {
            "id": "text",
            "filter_type": "choice",
            "parent_group": "text",
        },
        "sortings": {"field": "integer", "order_by": "choice"},
    }
    assert "filters" not in get_editable_fields(
        service_type_registry.get("local_baserow_upsert_row")
    )


@pytest.mark.parametrize(
    "values, message, hint",
    [
        ({"adress": "x"}, "adress", "url"),
        ({"headers": [{"key": "a", "valeu": "b"}]}, "headers.*valeu", "key, value"),
        ({"headers": {"key": "a"}}, "headers.*list", None),
        ({"headers": ["a"]}, "headers.*list", None),
        ({"headers": [{"key": "a"}, {"value": "x"}]}, "Row 2 of headers.*key", None),
        ({"http_method": "get"}, '"get" is not a valid http_method.*GET, POST', None),
    ],
)
def test_values_of_another_shape_are_refused(fields, values, message, hint):
    with pytest.raises(ToolInputError, match=message) as error:
        check_known_fields("http_request", fields, values)
    assert hint is None or hint in error.value.hint


def test_what_is_read_shows_only_editable_values(fields):
    assert read(fields) == {
        "http_method": "GET",
        "url": HIDDEN_URL,
        "headers": [
            {"key": "Authorization", "value": HIDDEN_VALUE},
            {"key": "X-Company", "value": {"formula": "get('tool_input.company')"}},
            {"key": "X-Deleted", "value": {"formula": DELETED}},
        ],
        "timeout": 30,
    }
