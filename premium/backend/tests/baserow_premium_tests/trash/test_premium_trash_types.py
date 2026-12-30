from django.test.utils import override_settings

import pytest

from baserow.contrib.database.views.handler import ViewHandler
from baserow.core.exceptions import PermissionDenied
from baserow.core.trash.handler import TrashHandler


@pytest.mark.django_db
@pytest.mark.view_ownership
def test_trash_restore_view(
    data_fixture, premium_data_fixture, alternative_per_workspace_license_service
):
    workspace = data_fixture.create_workspace(name="Group 1")
    user = premium_data_fixture.create_user(workspace=workspace)
    user2 = premium_data_fixture.create_user(workspace=workspace)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    handler = ViewHandler()
    alternative_per_workspace_license_service.restrict_user_premium_to(
        user, workspace.id
    )
    alternative_per_workspace_license_service.restrict_user_premium_to(
        user2, workspace.id
    )
    view = handler.create_view(
        user=user,
        table=table,
        type_name="grid",
        name="Test grid",
        ownership_type="personal",
    )

    TrashHandler.trash(user, database.workspace, database, view)
    view.refresh_from_db()

    assert view.trashed is True

    with pytest.raises(PermissionDenied):
        TrashHandler.restore_item(user2, "view", view.id)

    TrashHandler.restore_item(user, "view", view.id)
    view.refresh_from_db()

    assert view.trashed is False


@pytest.mark.django_db
@pytest.mark.view_ownership
@pytest.mark.parametrize("has_license", [True, False])
@override_settings(DEBUG=True)
def test_trash_contents_list_a_personal_view_for_its_owner_only(
    data_fixture, premium_data_fixture, has_license
):
    create_user = premium_data_fixture.create_user
    user = create_user(has_active_premium_license=has_license)
    user2 = create_user(has_active_premium_license=has_license)
    workspace = data_fixture.create_workspace(users=[user, user2])
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(user=user, database=database)
    view = data_fixture.create_grid_view(
        table=table, ownership_type="personal", owned_by=user
    )
    TrashHandler.trash(user, workspace, database, view)

    listed = TrashHandler.get_trash_contents(user, workspace.id, None)
    assert [entry.trash_item_id for entry in listed] == [view.id]
    assert not TrashHandler.get_trash_contents(user2, workspace.id, None).exists()
