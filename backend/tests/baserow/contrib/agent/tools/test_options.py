import json

import pytest

from baserow.contrib.agent.tools.options import (
    get_trigger_fields,
    list_agent_options,
)
from baserow.core.tools import ToolContext
from baserow.core.tools.errors import ToolInputError


@pytest.fixture
def ctx(data_fixture):
    user = data_fixture.create_user()
    return ToolContext(user, data_fixture.create_workspace(user=user))


@pytest.mark.django_db
def test_options_list_types_and_describe_the_asked_ones(ctx):
    options = list_agent_options(ctx, describe=["periodic"])

    assert {"type": "periodic", "available": True} in options["trigger_types"]
    [trigger] = options["described"]
    assert "timezone" in [field["name"] for field in trigger["fields"]]


@pytest.mark.django_db
def test_every_offered_type_is_described_with_what_to_send(ctx):
    options = list_agent_options(ctx)
    assert options["described"] == []
    names = [item["type"] for item in options["trigger_types"]]

    described = list_agent_options(ctx, describe=names)["described"]

    assert [item["type"] for item in described] == names
    json.dumps(described)
    fields = [field for item in described for field in item["fields"]]
    nested = [child for field in fields for child in field.get("fields", [])]

    assert [f["name"] for f in fields + nested if not f.get("description")] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "type_name, needed, paths",
    [
        ("local_baserow_rows_created", ["table_id"], ["rows", "count", "table"]),
        ("http_trigger", [], ["body", "raw_body", "query_params", "headers"]),
        (
            "local_baserow_row_comment_posted",
            ["table_id"],
            [
                "comment_id",
                "table_id",
                "row_id",
                "text",
                "user_id",
                "user_name",
                "created_on",
                "mentioned_user_ids",
            ],
        ),
    ],
)
def test_a_trigger_type_says_what_it_needs_and_what_its_message_can_read(
    ctx, type_name, needed, paths
):
    [described] = list_agent_options(ctx, describe=[type_name])["described"]

    required = [f["name"] for f in described["fields"] if f.get("required")]
    assert required == needed
    expected = [f"trigger.{name}" for name in ("fired_at", *paths)]
    assert described["event_paths"] == expected


@pytest.mark.django_db
def test_a_type_that_doesnt_exist_is_refused_with_the_ones_that_do(ctx):
    with pytest.raises(ToolInputError, match="named nope") as refused:
        list_agent_options(ctx, describe=["periodic", "nope"])

    assert "periodic" in refused.value.hint


@pytest.mark.parametrize(
    "get_fields, type_name",
    [
        (get_trigger_fields, "http_request"),
    ],
)
def test_the_fields_of_another_kind_of_type_are_refused(get_fields, type_name):
    with pytest.raises(ToolInputError, match=type_name):
        get_fields(type_name)


def test_fields_an_agent_has_no_use_for_arent_offered():
    # Without the addresses that start the Agent: the webhook's uid and the inbox.
    assert get_trigger_fields("http_trigger").keys() == {"exclude_get"}
    assert get_trigger_fields("email_trigger") == {}
