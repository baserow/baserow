import json

import pytest
from channels.layers import get_channel_layer
from channels.testing import WebsocketCommunicator

from baserow.config.asgi import application
from baserow.ws.registries import MAX_ID, PageType, page_registry, parse_page_id

INVALID_IDS = [
    None,
    "",
    "abc",
    "1 2",
    "1.0",
    "-1",
    "١",
    "9" * 5000,
    str(MAX_ID + 1),
    0,
    -1,
    MAX_ID + 1,
    1.5,
    True,
    [1],
    {"a": 1},
]


@pytest.mark.parametrize(
    "value,expected",
    [(1, 1), (42, 42), ("42", 42), ("042", 42), (MAX_ID, MAX_ID)]
    + [(value, None) for value in INVALID_IDS],
)
def test_parse_page_id(value, expected):
    assert parse_page_id(value) == expected


@pytest.mark.parametrize(
    "page_type,parameters,expected",
    [
        ("table", {"table_id": "5"}, {"table_id": 5}),
        ("row", {"table_id": 5, "row_id": "7"}, {"table_id": 5, "row_id": 7}),
        ("dashboard", {"dashboard_id": "5"}, {"dashboard_id": 5}),
        ("view", {"slug": "abc"}, {"slug": "abc", "token": None}),
        ("view", {"slug": "abc", "token": "t"}, {"slug": "abc", "token": "t"}),
        (
            "chat_runs",
            {"run_type": "agent", "chat_id": "5"},
            {"run_type": "agent", "chat_id": 5},
        ),
    ],
)
def test_page_types_convert_parameters(page_type, parameters, expected):
    assert page_registry.get(page_type).clean_parameters(**parameters) == expected


@pytest.mark.parametrize("value", INVALID_IDS)
def test_page_types_refuse_invalid_ids(value):
    assert page_registry.get("table").clean_parameters(table_id=value) is None
    assert page_registry.get("row").clean_parameters(table_id=value, row_id=1) is None
    assert page_registry.get("row").clean_parameters(table_id=1, row_id=value) is None
    assert page_registry.get("dashboard").clean_parameters(dashboard_id=value) is None
    assert (
        page_registry.get("chat_runs").clean_parameters(run_type="a", chat_id=value)
        is None
    )


@pytest.mark.parametrize(
    "parameters",
    [
        {},
        {"slug": 1},
        {"slug": [1]},
        {"slug": "ab\x00c"},
        {"slug": "\ud800"},
        {"slug": "abc", "token": {"a": 1}},
        {"slug": "abc", "token": "t\x00"},
        {"slug": "abc", "token": "\udfff"},
    ],
)
def test_public_view_page_refuses_invalid_parameters(parameters):
    assert page_registry.get("view").clean_parameters(**parameters) is None


def test_chat_runs_page_refuses_invalid_run_type():
    page = page_registry.get("chat_runs")

    assert page.clean_parameters(run_type=[1], chat_id=1) is None
    assert page.clean_parameters(run_type=None, chat_id=1) is None


@pytest.mark.parametrize(
    "parameters,expected",
    [
        ({"test_param": "a"}, {"test_param": "a"}),
        ({"test_param": 1}, {"test_param": 1}),
        ({"test_param": None}, {"test_param": None}),
        ({"test_param": 1.5}, {"test_param": 1.5}),
        ({"test_param": True}, None),
        ({"test_param": "a\x00"}, None),
        ({"test_param": "\ud800"}, None),
        ({"test_param": float("nan")}, None),
        ({"test_param": float("inf")}, None),
        ({"test_param": [1]}, None),
        ({"test_param": {"a": 1}}, None),
    ],
)
def test_default_clean_parameters_keeps_only_scalars(parameters, expected):
    class DefaultPageType(PageType):
        type = "default"
        parameters = ["test_param"]

    assert DefaultPageType().clean_parameters(**parameters) == expected


@pytest.mark.parametrize(
    "value,expected",
    [(5, 5), ("5", 5)] + [(value, None) for value in INVALID_IDS],
)
def test_default_clean_parameters_converts_ids(value, expected):
    class DefaultPageType(PageType):
        type = "default"
        parameters = ["thing_id", "name"]

    cleaned = DefaultPageType().clean_parameters(thing_id=value, name="a")
    assert cleaned == (
        None if expected is None else {"thing_id": expected, "name": "a"}
    )


async def _connect(token):
    communicator = WebsocketCommunicator(
        application,
        f"ws/core/?jwt_token={token}",
        headers=[(b"origin", b"http://localhost")],
    )
    await communicator.connect()
    await communicator.receive_json_from()
    return communicator


async def _assert_subscribes(communicator, table):
    """
    The connection is still open and the next subscription works, so none of
    the messages sent before closed it.
    """

    await communicator.send_json_to({"page": "table", "table_id": table.id})
    while True:
        response = await communicator.receive_json_from(timeout=5)
        if response["type"] == "page_add":
            break
    assert response["page"] == "table"
    assert response["parameters"] == {"table_id": table.id}


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
async def test_malformed_frames_are_ignored(data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    communicator = await _connect(token)

    await communicator.send_input({"type": "websocket.receive", "text": ""})
    for text in ["not json", "[1]", '"page"', "1", "null", "[" * 100_000]:
        await communicator.send_to(text_data=text)
    await communicator.send_to(bytes_data=b'{"page": "table"}')

    await _assert_subscribes(communicator, table)
    await communicator.disconnect()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
async def test_invalid_page_messages_are_ignored(data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    communicator = await _connect(token)

    messages = [
        {"page": [1]},
        {"page": {"a": 1}},
        {"page": 1},
        {"remove_page": [1]},
        {"type": "presence.focus", "page": [1]},
        {"type": "presence.focus", "page": "table", "table_id": {"a": 1}},
    ]
    for value in [[1], {"a": 1}, "a b", "a" * 200, 1.5]:
        messages += [
            {"page": "table", "table_id": value},
            {"remove_page": "table", "table_id": value},
            {"page": "row", "table_id": table.id, "row_id": value},
            {"remove_page": "row", "table_id": table.id, "row_id": value},
            {"page": "dashboard", "dashboard_id": value},
            {"remove_page": "dashboard", "dashboard_id": value},
            {"page": "chat_runs", "run_type": "agent", "chat_id": value},
            {"remove_page": "chat_runs", "run_type": "agent", "chat_id": value},
        ]
        if not isinstance(value, str):
            # A string is a valid slug shape, so removing it gets a confirmation.
            messages += [
                {"page": "view", "slug": value},
                {"remove_page": "view", "slug": value},
            ]
    for slug in ["ab\x00c", "\ud800"]:
        messages += [
            {"page": "view", "slug": slug},
            {"page": "view", "slug": "abc", "token": slug},
            {"remove_page": "view", "slug": slug},
            {"type": "presence.focus", "page": "view", "slug": slug},
        ]
    for message in messages:
        await communicator.send_json_to(message)

    # None of them gets a reply.
    assert await communicator.receive_nothing(timeout=0.5)

    await _assert_subscribes(communicator, table)
    await communicator.disconnect()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
async def test_page_id_sent_as_string_is_converted(data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    communicator = await _connect(token)

    await communicator.send_json_to({"page": "table", "table_id": str(table.id)})
    page_add = await communicator.receive_json_from(timeout=5)
    assert page_add["type"] == "page_add"
    assert page_add["parameters"] == {"table_id": table.id}

    # Presence works with the converted id too.
    members = await communicator.receive_json_from(timeout=5)
    assert members["type"] == "presence.members"
    assert members["space"] == f"table-{table.id}"

    # Unsubscribing with the id as a number leaves the same page.
    await communicator.send_json_to({"remove_page": "table", "table_id": table.id})
    frames = []
    while not frames or frames[-1]["type"] != "page_discard":
        frames.append(await communicator.receive_json_from(timeout=5))
    assert any(frame["type"] == "presence.space_discard" for frame in frames)
    await communicator.disconnect()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@pytest.mark.parametrize(
    "page,parameters",
    [
        ("table", None),
        # Channels refuses these group names, so leaving the group would fail.
        ("view", {"slug": "a b", "token": None}),
        ("view", {"slug": "a" * 120, "token": None}),
        ("chat_runs", {"run_type": "a b", "chat_id": 1}),
    ],
)
async def test_unsubscribing_a_page_that_is_not_subscribed(
    data_fixture, page, parameters
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    if parameters is None:
        parameters = {"table_id": table.id}
    communicator = await _connect(token)

    await communicator.send_json_to({"remove_page": page, **parameters})
    response = await communicator.receive_json_from(timeout=5)
    assert response == {
        "type": "page_discard",
        "page": page,
        "parameters": parameters,
    }
    assert await communicator.receive_nothing(timeout=0.2)

    await _assert_subscribes(communicator, table)
    await communicator.disconnect()


async def _receive_all(communicator):
    frames = []
    while not await communicator.receive_nothing(timeout=0.3):
        frames.append(await communicator.receive_json_from())
    return frames


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
async def test_unsubscribing_with_parameters_that_map_to_the_same_group(data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    view = data_fixture.create_grid_view(user, table=table, public=True)
    group_name = f"view-{view.slug}"
    channel_layer = get_channel_layer()
    event = {
        "type": "broadcast_to_group",
        "payload": {"type": "test_event"},
        "ignore_web_socket_id": None,
    }
    communicator = await _connect(token)

    await communicator.send_json_to({"page": "view", "slug": view.slug})
    frames = await _receive_all(communicator)
    assert frames[0]["type"] == "page_add"
    await channel_layer.group_send(group_name, event)
    assert {"type": "test_event"} in await _receive_all(communicator)

    # The token doesn't change the group, so this leaves the page subscribed
    # without one.
    await communicator.send_json_to(
        {"remove_page": "view", "slug": view.slug, "token": "other"}
    )
    frames = await _receive_all(communicator)
    assert frames[-1] == {
        "type": "page_discard",
        "page": "view",
        "parameters": {"slug": view.slug, "token": "other"},
    }

    await channel_layer.group_send(group_name, event)
    assert await communicator.receive_nothing(timeout=0.3)
    await communicator.disconnect()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@pytest.mark.parametrize(
    "text",
    [
        json.dumps({"type": "replay_events", "last_seen_id": 10**30}),
        json.dumps({"type": "replay_events", "last_seen_id": 1e300}),
        '{"type": "replay_events", "last_seen_id": Infinity}',
        '{"type": "replay_events", "last_seen_id": NaN}',
    ],
)
async def test_out_of_range_replay_cursor_starts_fresh(data_fixture, text):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    communicator = await _connect(token)

    await communicator.send_to(text_data=text)
    response = await communicator.receive_json_from(timeout=5)
    assert response["type"] == "replay_events_result"
    assert response["force_refresh"] is False

    await _assert_subscribes(communicator, table)
    await communicator.disconnect()
