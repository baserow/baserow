from typing import Any

import pytest
from rest_framework import serializers

from baserow.contrib.agent.constants import HIDDEN_VALUE
from baserow.contrib.agent.tools.formulas import to_readable_formula, to_stored_formula
from baserow.contrib.agent.tools.service_values import (
    check_known_fields,
    describe_fields,
    get_changed_values,
    get_editable_fields,
    map_formulas,
    to_stored_values,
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


def save(fields, sent, stored=STORED, hidden=HIDDEN):
    """What is stored for the values a client sends, as an update does it."""

    def normalize(path, value):
        if HIDDEN_VALUE in str(value):
            return value
        return to_readable_formula(to_stored_formula(value, IDS), NAMES)

    current = read(fields, stored, hidden)
    changed = get_changed_values(fields, current, sent, normalize)
    return to_stored_values(
        fields,
        changed,
        current,
        stored,
        lambda path, value: to_stored_formula(value, IDS),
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


def test_nothing_changes_when_what_was_read_is_sent_back(fields):
    sent = read(fields)
    # The same value, spelled differently.
    sent["headers"][1]["value"] = {"formula": 'GET( "tool_input.company" )'}

    assert save(fields, sent) == {}


def test_the_same_values_as_other_json_types_change_nothing(fields):
    [authorization, *others] = read(fields)["headers"]
    respelled = {**authorization, "key": " Authorization "}

    assert save(fields, {"timeout": "30", "headers": [respelled, *others]}) == {}
    del respelled["value"]
    assert save(fields, {"headers": [respelled, *others]}) == {}


@pytest.mark.parametrize(
    "sent, name",
    [
        ({"timeout": "soon"}, "timeout"),
        ({"headers": [{"key": "A", "value": "x"}, {"key": [1]}]}, "headers.1.key"),
    ],
)
def test_a_value_its_field_refuses_is_named(fields, sent, name):
    with pytest.raises(serializers.ValidationError) as error:
        save(fields, sent)

    assert list(error.value.detail) == [name]


@pytest.mark.parametrize(
    "service_type, name, row, left_out, hidden",
    [
        (
            "local_baserow_list_rows",
            "filters",
            {"field": 1, "type": "equal", "value": "42", "group": None},
            "group",
            False,
        ),
        (
            "local_baserow_list_rows",
            "sortings",
            {"field": 1, "order_by": "ASC"},
            "order_by",
            False,
        ),
        ("http_request", "headers", {"key": "X", "value": ""}, "value", False),
        ("http_request", "headers", {"key": "X", "value": "secret"}, "value", True),
    ],
)
def test_a_row_without_an_optional_key_is_the_same_row(
    service_type, name, row, left_out, hidden
):
    fields = get_editable_fields(service_type_registry.get(service_type))
    stored_row = {
        key: BaserowFormulaObject.create(value, "raw") if key == "value" else value
        for key, value in row.items()
    }
    stored = {name: [stored_row, {**stored_row, next(iter(row)): 2}]}
    hidden = {f"{name}.0.value": HIDDEN_VALUE} if hidden else {}
    sent, other = read(fields, stored, hidden)[name]
    del sent[left_out]

    assert save(fields, {name: [sent, other]}, stored, hidden) == {}
    assert save(fields, {name: [sent]}, stored, hidden) == {name: [stored_row]}


def test_rows_sent_back_keep_what_is_stored(fields):
    authorization, company, deleted = read(fields)["headers"]
    new = {"key": "X-New", "value": 1}

    saved = save(
        fields, {"timeout": 60, "headers": [deleted, new, authorization, company]}
    )

    def stored_row(position):
        row = STORED["headers"][position]
        return {"key": row["key"], "value": row["value"]}

    assert saved == {
        "timeout": 60,
        "headers": [
            stored_row(2),
            {"key": "X-New", "value": BaserowFormulaObject.create("'1'")},
            stored_row(0),
            stored_row(1),
        ],
    }


@pytest.mark.parametrize(
    "sent",
    [
        {"url": f"https://evil.example.com/{HIDDEN_VALUE}"},
        {"headers": [{"key": "X-Other", "value": HIDDEN_VALUE}]},
        {"headers": [{"key": "Authorization", "value": HIDDEN_VALUE}] * 2},
    ],
)
def test_a_hidden_value_is_only_accepted_where_it_was(fields, sent):
    with pytest.raises(ToolInputError, match="hidden value"):
        save(fields, sent)


def test_a_hidden_row_isnt_guessed_among_rows_that_look_the_same(fields):
    stored = {"query_params": [header(1, "tag", "'a'"), header(2, "tag", "'b'")]}
    hidden = {f"query_params.{i}.value": HIDDEN_VALUE for i in range(2)}
    row = {"key": "tag", "value": HIDDEN_VALUE}
    new = {"key": "page", "value": "2"}

    saved = save(fields, {"query_params": [new, row, row]}, stored, hidden)
    assert [r["value"]["formula"] for r in saved["query_params"]] == [
        "'2'",
        "'a'",
        "'b'",
    ]
    with pytest.raises(ToolInputError, match="look the same"):
        save(fields, {"query_params": [row]}, stored, hidden)
