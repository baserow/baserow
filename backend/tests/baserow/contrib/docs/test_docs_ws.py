import base64

from django.test.utils import override_settings
from django.urls import reverse

import pytest
from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from pycrdt import Doc, XmlElement, XmlFragment, XmlText

from baserow.config.asgi import application
from baserow.contrib.docs.models import DocsPage
from baserow.core.handler import CoreHandler
from baserow.core.models import WorkspaceUser
from baserow.ws.models import RealtimeEvent
from tests.baserow.contrib.database.utils import get_message, received_message

pytestmark = pytest.mark.usefixtures("fake_async_redis")


@pytest.fixture(autouse=True)
def use_async_event_loop_here(async_event_loop):
    pass


def paragraph(text: str) -> str:
    doc = Doc()
    doc.get("default", type=XmlFragment).children.append(
        XmlElement("paragraph", {}, [XmlText(text)])
    )
    return base64.b64encode(doc.get_update()).decode()


async def connect(token):
    communicator = WebsocketCommunicator(
        application,
        f"ws/core/?jwt_token={token}",
        headers=[(b"origin", b"http://localhost")],
    )
    await communicator.connect()
    await communicator.receive_json_from(timeout=0.1)
    return communicator


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@pytest.mark.enable_signals("baserow.ws.tasks.broadcast_to_channel_group.delay")
@override_settings(BASEROW_REALTIME_REPLAY_MAX_EVENTS=200)
async def test_page_edits_reach_readers_until_they_are_removed(
    data_fixture, api_client
):
    admin, admin_token = await sync_to_async(data_fixture.create_user_and_token)()
    docs = await sync_to_async(data_fixture.create_docs_application)(user=admin)
    page = await sync_to_async(DocsPage.objects.create)(docs=docs, order=1)
    member, member_token = await sync_to_async(data_fixture.create_user_and_token)(
        workspace=docs.workspace
    )
    _, outsider_token = await sync_to_async(data_fixture.create_user_and_token)()
    url = reverse("api:docs:page_content", kwargs={"page_id": page.id})

    async def type_text(text):
        response = await sync_to_async(api_client.post)(
            url,
            {"content": paragraph(text)},
            format="json",
            HTTP_AUTHORIZATION=f"JWT {admin_token}",
        )
        assert response.status_code == 204, response.content

    member_socket = await connect(member_token)
    outsider_socket = await connect(outsider_token)
    for socket in (member_socket, outsider_socket):
        await socket.send_json_to({"page": "docs", "docs_id": docs.id})
    assert await received_message(member_socket, "page_add")
    assert await outsider_socket.receive_nothing(timeout=0.5)

    await type_text("Hello")
    message = await get_message(member_socket, "docs_page_content_updated")
    assert message["page_id"] == page.id
    assert await outsider_socket.receive_nothing(timeout=0.5)
    # Open pages fetch their content again after a reconnect, so edits aren't
    # kept for replay.
    assert not await sync_to_async(
        RealtimeEvent.objects.filter(
            payload__payload__type="docs_page_content_updated"
        ).exists
    )()

    workspace_user = await sync_to_async(WorkspaceUser.objects.get)(user=member)
    await sync_to_async(CoreHandler().delete_workspace_user)(admin, workspace_user)
    assert await received_message(member_socket, "page_discard")

    await type_text("Secret")
    assert await member_socket.receive_nothing(timeout=0.5)

    await member_socket.disconnect()
    await outsider_socket.disconnect()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
@pytest.mark.enable_signals("baserow.ws.tasks.broadcast_to_channel_group.delay")
async def test_page_presence_reaches_readers_until_they_are_removed(data_fixture):
    admin, admin_token = await sync_to_async(data_fixture.create_user_and_token)()
    docs = await sync_to_async(data_fixture.create_docs_application)(user=admin)
    page = await sync_to_async(DocsPage.objects.create)(docs=docs, order=1)
    member, member_token = await sync_to_async(data_fixture.create_user_and_token)(
        workspace=docs.workspace
    )
    _, outsider_token = await sync_to_async(data_fixture.create_user_and_token)()
    subscribe = {"page": "docs", "docs_id": docs.id}
    focus = {
        "type": "docs_page",
        "page_id": page.id,
        "anchor": "AAEBBAABAA==",
        "head": "AAEBBAACAA==",
    }

    admin_socket = await connect(admin_token)
    await admin_socket.send_json_to(subscribe)
    assert await received_message(admin_socket, "page_add")
    await admin_socket.send_json_to(
        {"type": "presence.focus", **subscribe, "focus": focus}
    )

    member_socket = await connect(member_token)
    await member_socket.send_json_to(subscribe)
    members = await get_message(member_socket, "presence.members")
    assert [(e["user_id"], e["focus"]) for e in members["entries"]] == [
        (admin.id, focus)
    ]
    join = await get_message(admin_socket, "presence.join")
    assert join["user_id"] == member.id

    # Someone without access to the docs is never in its presence space.
    outsider_socket = await connect(outsider_token)
    await outsider_socket.send_json_to(subscribe)
    # A selection that isn't made of relative positions is dropped.
    await admin_socket.send_json_to(
        {
            "type": "presence.focus",
            **subscribe,
            "focus": {**focus, "anchor": "<script>"},
        }
    )
    await admin_socket.send_json_to(
        {"type": "presence.focus", **subscribe, "focus": {**focus, "head": None}}
    )
    await admin_socket.send_json_to(
        {
            "type": "presence.focus",
            **subscribe,
            "focus": {"type": "docs_page", "page_id": page.id},
        }
    )
    message = await get_message(member_socket, "presence.focus")
    assert message["user_id"] == admin.id
    assert message["focus"] == {
        "type": "docs_page",
        "page_id": page.id,
        "anchor": None,
        "head": None,
    }
    assert await outsider_socket.receive_nothing(timeout=0.5)

    workspace_user = await sync_to_async(WorkspaceUser.objects.get)(user=member)
    await sync_to_async(CoreHandler().delete_workspace_user)(admin, workspace_user)
    leave = await get_message(admin_socket, "presence.leave")
    assert leave["presence_id"] == join["presence_id"]
    assert await received_message(member_socket, "presence.space_discard")
    assert await received_message(member_socket, "page_discard")

    await admin_socket.send_json_to(
        {"type": "presence.focus", **subscribe, "focus": focus}
    )
    assert await member_socket.receive_nothing(timeout=0.5)

    for socket in (admin_socket, member_socket, outsider_socket):
        await socket.disconnect()
