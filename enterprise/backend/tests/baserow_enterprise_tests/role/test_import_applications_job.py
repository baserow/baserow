from django.shortcuts import reverse

import pytest
from rest_framework.status import HTTP_200_OK

from baserow.core.jobs.constants import JOB_FINISHED
from baserow.core.models import ImportApplicationsJob
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role


@pytest.fixture(autouse=True)
def enable_enterprise_and_roles_for_all_tests_here(enable_enterprise, synced_roles):
    pass


@pytest.mark.django_db
def test_finished_import_job_only_returns_what_the_user_can_list(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(
        user=data_fixture.create_user(), members=[user]
    )
    database = data_fixture.create_database_application(workspace=workspace, order=1)
    table = data_fixture.create_database_table(database=database)
    hidden_table = data_fixture.create_database_table(database=database)
    automation = data_fixture.create_automation_application(
        workspace=workspace, order=2
    )
    workflow = data_fixture.create_automation_workflow(automation=automation)
    hidden_workflow = data_fixture.create_automation_workflow(automation=automation)
    hidden_database = data_fixture.create_database_application(workspace=workspace)

    no_access = Role.objects.get(uid="NO_ACCESS")
    for scope in [hidden_table, hidden_workflow, hidden_database.application_ptr]:
        RoleAssignmentHandler().assign_role(
            user, workspace, role=no_access, scope=scope
        )

    job = ImportApplicationsJob.objects.create(
        user=user,
        workspace=workspace,
        state=JOB_FINISHED,
        application_ids=[database.id, automation.id, hidden_database.id],
    )

    response = api_client.get(
        reverse("api:jobs:item", kwargs={"job_id": job.id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    installed_database, installed_automation = response.json()["installed_applications"]
    assert installed_database["id"] == database.id
    assert [t["id"] for t in installed_database["tables"]] == [table.id]
    assert installed_automation["id"] == automation.id
    assert [w["id"] for w in installed_automation["workflows"]] == [workflow.id]
