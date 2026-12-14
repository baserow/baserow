import pytest
from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator

from baserow.config.asgi import application
from baserow.contrib.database.fields.handler import FieldHandler
from baserow.core.models import WorkspaceUser
from tests.baserow.contrib.database.utils import get_message, received_message

pytestmark = pytest.mark.usefixtures("fake_async_redis")


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.websockets
async def test_join_row_page_after_field_type_changed(data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_text_field(table=table)
    model = table.get_model()
    row_1 = model.objects.create()
    row_2 = model.objects.create()

    communicator = WebsocketCommunicator(
        application,
        f"ws/core/?jwt_token={token}",
        headers=[(b"origin", b"http://localhost")],
    )
    await communicator.connect()
    await communicator.receive_json_from()

    await communicator.send_json_to(
        {"page": "row", "table_id": table.id, "row_id": row_1.id}
    )
    assert await received_message(communicator, "page_add") is True

    await sync_to_async(FieldHandler().update_field)(
        user, field, new_type_name="multiple_select"
    )

    await communicator.send_json_to(
        {"page": "row", "table_id": table.id, "row_id": row_2.id}
    )
    response = await get_message(communicator, "page_add")
    assert response["parameters"] == {"table_id": table.id, "row_id": row_2.id}

    await sync_to_async(WorkspaceUser.objects.filter(user=user).delete)()

    await communicator.send_json_to(
        {"page": "row", "table_id": table.id, "row_id": row_1.id}
    )
    assert await communicator.receive_nothing(timeout=0.5)

    await communicator.disconnect()
