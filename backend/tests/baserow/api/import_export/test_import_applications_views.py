import os
from unittest.mock import patch

from django.conf import settings
from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_202_ACCEPTED,
    HTTP_400_BAD_REQUEST,
    HTTP_404_NOT_FOUND,
)

from baserow.core.import_export.handler import ImportExportHandler
from baserow.core.jobs.constants import (
    JOB_CANCELLED,
    JOB_FAILED,
    JOB_FINISHED,
    JOB_PENDING,
    JOB_STARTED,
)
from baserow.core.jobs.tasks import run_async_job
from baserow.core.models import Application, ImportApplicationsJob, WorkspaceUser
from baserow.core.storage import get_default_storage


@pytest.mark.import_export_workspace
@pytest.mark.django_db
def test_import_applications_into_non_existing_workspace(
    data_fixture, api_client, tmpdir
):
    user, token = data_fixture.create_user_and_token()

    response = api_client.post(
        reverse(
            "api:workspaces:import_workspace_async",
            kwargs={"workspace_id": 999999},
        ),
        data={
            "resource_id": 1,
        },
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_GROUP_DOES_NOT_EXIST"


@pytest.mark.import_export_workspace
@pytest.mark.django_db
def test_import_applications_from_non_existing_resource(
    data_fixture, api_client, tmpdir
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    response = api_client.post(
        reverse(
            "api:workspaces:import_workspace_async",
            kwargs={"workspace_id": workspace.id},
        ),
        data={"resource_id": 999999},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_RESOURCE_DOES_NOT_EXIST"


@pytest.mark.import_export_workspace
@pytest.mark.django_db(transaction=True)
def test_import_applications_with_non_existing_file(
    data_fixture, api_client, tmpdir, use_tmp_media_root
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    resource = data_fixture.create_import_export_resource(
        created_by=user, original_name="interesting_database.zip", is_valid=False
    )

    response = api_client.post(
        reverse(
            "api:workspaces:import_workspace_async",
            kwargs={"workspace_id": workspace.id},
        ),
        data={"resource_id": resource.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_RESOURCE_IS_INVALID"


@pytest.mark.import_export_workspace
@pytest.mark.django_db(transaction=True)
def test_import_applications(data_fixture, api_client, tmpdir, use_tmp_media_root):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    sources_path = os.path.join(
        settings.BASE_DIR, "../../../tests/baserow/api/import_export/sources"
    )

    data_fixture.create_import_export_trusted_source()

    resource = data_fixture.create_import_export_resource(
        created_by=user, original_name="interesting_database.zip", is_valid=True
    )

    with open(f"{sources_path}/interesting_database_export.zip", "rb") as export_file:
        content = export_file.read()
        data_fixture.create_import_export_resource_file(
            resource=resource, content=content
        )

    response = api_client.post(
        reverse(
            "api:workspaces:import_workspace_async",
            kwargs={"workspace_id": workspace.id},
        ),
        data={"resource_id": resource.id},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_202_ACCEPTED
    job_id = response.json()["id"]

    token = data_fixture.generate_token(user)
    response = api_client.get(
        reverse("api:jobs:item", kwargs={"job_id": job_id}),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["state"] == "finished"
    assert response_json["progress_percentage"] == 100
    assert len(response_json["installed_applications"]) > 0


@pytest.mark.import_export_workspace
@pytest.mark.django_db(transaction=True)
def test_import_specific_application_ids(
    data_fixture, api_client, tmpdir, use_tmp_media_root
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    sources_path = os.path.join(
        settings.BASE_DIR, "../../../tests/baserow/api/import_export/sources"
    )

    data_fixture.disable_import_signature_verification()

    resource = data_fixture.create_import_export_resource(
        created_by=user, original_name="multiple_applications_export.zip", is_valid=True
    )

    with open(f"{sources_path}/multiple_applications_export.zip", "rb") as export_file:
        content = export_file.read()
        data_fixture.create_import_export_resource_file(
            resource=resource, content=content
        )

        response = api_client.post(
            reverse(
                "api:workspaces:import_workspace_async",
                kwargs={"workspace_id": workspace.id},
            ),
            data={
                "resource_id": resource.id,
                "application_ids": [2],
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    assert response.status_code == HTTP_202_ACCEPTED
    job_id = response.json()["id"]

    response = api_client.get(
        reverse("api:jobs:item", kwargs={"job_id": job_id}),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["state"] == "finished"
    assert response_json["progress_percentage"] == 100
    assert response_json["installed_applications"] is not None
    installed_applications = response_json["installed_applications"]
    assert len(installed_applications) == 1
    assert installed_applications[0]["name"] == "Database 2"


@pytest.mark.import_export_workspace
@pytest.mark.django_db(transaction=True)
def test_import_without_application_ids(
    data_fixture, api_client, tmpdir, use_tmp_media_root
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    sources_path = os.path.join(
        settings.BASE_DIR, "../../../tests/baserow/api/import_export/sources"
    )

    data_fixture.disable_import_signature_verification()

    resource = data_fixture.create_import_export_resource(
        created_by=user, original_name="multiple_applications_export.zip", is_valid=True
    )

    with open(f"{sources_path}/multiple_applications_export.zip", "rb") as export_file:
        content = export_file.read()
        data_fixture.create_import_export_resource_file(
            resource=resource, content=content
        )

        response = api_client.post(
            reverse(
                "api:workspaces:import_workspace_async",
                kwargs={"workspace_id": workspace.id},
            ),
            data={
                "resource_id": resource.id,
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    assert response.status_code == HTTP_202_ACCEPTED
    job_id = response.json()["id"]

    response = api_client.get(
        reverse("api:jobs:item", kwargs={"job_id": job_id}),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()
    assert response.status_code == HTTP_200_OK
    assert response_json["state"] == "finished"
    assert response_json["progress_percentage"] == 100
    assert response_json["installed_applications"] is not None
    installed_applications = response_json["installed_applications"]
    assert len(installed_applications) == 2
    assert installed_applications[0]["name"] == "Database 1"
    assert installed_applications[1]["name"] == "Database 2"


@pytest.mark.import_export_workspace
@pytest.mark.django_db(transaction=True)
def test_import_with_nonexistent_application_ids(
    data_fixture, api_client, tmpdir, use_tmp_media_root
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    sources_path = os.path.join(
        settings.BASE_DIR, "../../../tests/baserow/api/import_export/sources"
    )

    data_fixture.disable_import_signature_verification()

    resource = data_fixture.create_import_export_resource(
        created_by=user, original_name="multiple_applications_export.zip", is_valid=True
    )

    with open(f"{sources_path}/multiple_applications_export.zip", "rb") as export_file:
        content = export_file.read()
        data_fixture.create_import_export_resource_file(
            resource=resource, content=content
        )

        response = api_client.post(
            reverse(
                "api:workspaces:import_workspace_async",
                kwargs={"workspace_id": workspace.id},
            ),
            data={
                "resource_id": resource.id,
                "application_ids": [1, 999999],
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    assert response.status_code == HTTP_202_ACCEPTED
    job_id = response.json()["id"]

    response = api_client.get(
        reverse("api:jobs:item", kwargs={"job_id": job_id}),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    response_json = response.json()

    assert response.status_code == HTTP_200_OK
    assert response_json["state"] == "failed"
    assert response_json["human_readable_error"] == (
        "One or more of the specified application IDs were not"
        " found in the export file."
    )


@pytest.mark.import_export_workspace
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("end_state", ["finished", "failed"])
def test_import_job_only_returns_applications_of_its_own_workspace(
    data_fixture, api_client, use_tmp_media_root, end_state
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    other_workspace = data_fixture.create_workspace(user=data_fixture.create_user())
    exported_application = data_fixture.create_database_application(
        workspace=other_workspace, name="Exported database"
    )
    data_fixture.create_database_table(database=exported_application, name="Table 1")
    application_not_in_file = data_fixture.create_database_application(
        workspace=other_workspace, name="Database not in the file"
    )
    data_fixture.create_database_table(database=application_not_in_file, name="Table 2")

    # The ids in the file are those of the exported applications, so they can be equal
    # to ids of applications in another workspace.
    export_path = data_fixture.export_workspace_applications_file(
        [exported_application]
    )
    with get_default_storage().open(export_path, "rb") as export_file:
        resource = ImportExportHandler().create_resource_from_file(
            user, "export.zip", export_file
        )

    # The import fails when a requested application is not in the file.
    requested_application = (
        exported_application if end_state == "finished" else application_not_in_file
    )

    def get_jobs():
        item_response = api_client.get(
            reverse("api:jobs:item", kwargs={"job_id": job_id}),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert item_response.status_code == HTTP_200_OK
        list_response = api_client.get(
            reverse("api:jobs:list"), HTTP_AUTHORIZATION=f"JWT {token}"
        )
        assert list_response.status_code == HTTP_200_OK
        (listed_job,) = list_response.json()["jobs"]
        return {"item": item_response.json(), "list": listed_job}

    # Keep the job pending until it's explicitly run below.
    with patch("baserow.core.jobs.handler.run_async_job.delay"):
        response = api_client.post(
            reverse(
                "api:workspaces:import_workspace_async",
                kwargs={"workspace_id": workspace.id},
            ),
            data={
                "resource_id": resource.id,
                "application_ids": [requested_application.id],
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    assert response.status_code == HTTP_202_ACCEPTED
    job_id = response.json()["id"]

    pending_jobs = {"create": response.json(), **get_jobs()}
    assert {job["state"] for job in pending_jobs.values()} == {"pending"}

    run_async_job(job_id)

    ended_jobs = get_jobs()
    assert {job["state"] for job in ended_jobs.values()} == {end_state}

    applications_of_other_workspaces = [
        (job["state"], endpoint, application["name"], application["tables"])
        for jobs in (pending_jobs, ended_jobs)
        for endpoint, job in jobs.items()
        for application in job["installed_applications"] or []
        if application["workspace"]["id"] != workspace.id
    ]
    assert applications_of_other_workspaces == []

    installed_ids = list(
        Application.objects_without_shared.filter(workspace=workspace).values_list(
            "id", flat=True
        )
    )
    assert len(installed_ids) == (1 if end_state == "finished" else 0)
    for job in ended_jobs.values():
        returned_ids = [app["id"] for app in job["installed_applications"] or []]
        assert returned_ids == installed_ids


@pytest.mark.import_export_workspace
@pytest.mark.django_db
def test_import_job_returns_installed_applications_when_finished(
    data_fixture, api_client
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    other_database = data_fixture.create_database_application()
    job = ImportApplicationsJob.objects.create(
        user=user,
        workspace=workspace,
        application_ids=[database.id, other_database.id],
    )

    def get_installed_applications():
        response = api_client.get(
            reverse("api:jobs:item", kwargs={"job_id": job.id}),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK
        return response.json()["installed_applications"]

    for state in [JOB_PENDING, JOB_STARTED, JOB_FAILED, JOB_CANCELLED]:
        job.state = state
        job.save()
        assert get_installed_applications() is None

    job.state = JOB_FINISHED
    job.save()
    (application,) = get_installed_applications()
    assert application["id"] == database.id
    assert [t["id"] for t in application["tables"]] == [table.id]

    WorkspaceUser.objects.filter(user=user, workspace=workspace).delete()
    assert get_installed_applications() == []

    job.workspace = None
    job.save()
    assert get_installed_applications() is None
