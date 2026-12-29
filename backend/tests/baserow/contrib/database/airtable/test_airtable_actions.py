from unittest.mock import patch

import pytest

from baserow.contrib.database.airtable.actions import (
    ImportDatabaseFromAirtableActionType,
)
from baserow.contrib.database.airtable.handler import AirtableHandler


@pytest.mark.django_db
def test_the_airtable_session_isnt_in_the_action_params(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)

    with (
        patch.object(
            AirtableHandler, "import_from_airtable_to_workspace", return_value=database
        ) as mock_import,
        patch("baserow.core.action.signals.action_done.send") as mock_action_done,
    ):
        ImportDatabaseFromAirtableActionType.do(
            user,
            workspace,
            "shrXXXXXXXXXXXXXX",
            skip_files=False,
            session="session-cookie",
            session_signature="signature-cookie",
        )

    assert mock_import.call_args.kwargs["config"].session == "session-cookie"
    assert mock_action_done.call_args.kwargs["action_params"] == {
        "airtable_share_id": "shrXXXXXXXXXXXXXX",
        "installed_application_id": database.id,
        "installed_application_name": database.name,
        "workspace_id": workspace.id,
        "workspace_name": workspace.name,
        "skip_files": False,
    }
