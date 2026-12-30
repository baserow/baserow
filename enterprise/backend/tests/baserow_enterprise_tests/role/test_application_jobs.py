from django.shortcuts import reverse

import pytest
from rest_framework.status import HTTP_200_OK

from baserow.core.jobs.constants import JOB_FINISHED
from baserow.core.models import DuplicateApplicationJob, InstallTemplateJob
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role


@pytest.fixture(autouse=True)
def enable_enterprise_and_roles_for_all_tests_here(enable_enterprise, synced_roles):
    pass


@pytest.mark.django_db
def test_application_jobs_only_return_what_the_user_can_list(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(
        user=data_fixture.create_user(), members=[user]
    )
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    hidden_table = data_fixture.create_database_table(database=database)
    hidden_database = data_fixture.create_database_application(workspace=workspace)

    no_access = Role.objects.get(uid="NO_ACCESS")
    for scope in [hidden_table, hidden_database.application_ptr]:
        RoleAssignmentHandler().assign_role(
            user, workspace, role=no_access, scope=scope
        )

    duplicate_job = DuplicateApplicationJob.objects.create(
        user=user,
        state=JOB_FINISHED,
        original_application=hidden_database,
        duplicated_application=database,
    )
    install_job = InstallTemplateJob.objects.create(
        user=user,
        state=JOB_FINISHED,
        workspace=workspace,
        template=data_fixture.create_template(),
        installed_applications=[database.id, hidden_database.id],
    )

    response = api_client.get(
        reverse("api:jobs:list"), HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    jobs = {job["id"]: job for job in response.json()["jobs"]}
    assert jobs[duplicate_job.id]["original_application"] is None
    (installed_application,) = jobs[install_job.id]["installed_applications"]
    for application in [
        jobs[duplicate_job.id]["duplicated_application"],
        installed_application,
    ]:
        assert application["id"] == database.id
        assert [t["id"] for t in application["tables"]] == [table.id]
