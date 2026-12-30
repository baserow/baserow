import threading
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest
from freezegun import freeze_time
from rest_framework.status import HTTP_200_OK, HTTP_400_BAD_REQUEST, HTTP_404_NOT_FOUND

from baserow.contrib.database.export.models import ExportJob
from baserow.core.jobs.constants import JOB_CANCELLED, JOB_FINISHED
from baserow.core.jobs.models import Job
from baserow.core.jobs.registries import JobType
from baserow.core.jobs.tasks import run_async_job
from baserow.core.models import (
    DuplicateApplicationJob,
    InstallTemplateJob,
    WorkspaceUser,
)
from baserow.test_utils.helpers import is_dict_subset


@pytest.mark.django_db(transaction=True)
@patch("baserow.core.jobs.handler.run_async_job")
def test_create_job(mock_run_async, data_fixture, api_client):
    data_fixture.register_temp_job_types()

    user = data_fixture.create_user()

    run_time = "2023-01-01T12:00:00Z"
    with freeze_time("2023-01-01 12:00:00"):
        token = data_fixture.generate_token(user)
        response = api_client.post(
            reverse("api:jobs:list"),
            {},
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
        assert response.json() == {
            "error": "ERROR_REQUEST_BODY_VALIDATION",
            "detail": {
                "type": [{"error": "This field is required.", "code": "required"}],
            },
        }

        response = api_client.post(
            reverse("api:jobs:list"),
            {
                "type": "tmp_job_type_1",
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
        assert response.json() == {
            "error": "ERROR_REQUEST_BODY_VALIDATION",
            "detail": {
                "test_request_field": [
                    {"error": "This field is required.", "code": "required"}
                ],
            },
        }

        response = api_client.post(
            reverse("api:jobs:list"),
            {
                "type": "tmp_job_type_1",
                "test_request_field": "test",
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"
        assert response.json() == {
            "error": "ERROR_REQUEST_BODY_VALIDATION",
            "detail": {
                "test_request_field": [
                    {"error": "A valid integer is required.", "code": "invalid"}
                ],
            },
        }

        response = api_client.post(
            reverse("api:jobs:list"),
            {
                "type": "tmp_job_type_3",
                "test_request_field": 1,
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_404_NOT_FOUND
        assert response.json()["error"] == "TEST_EXCEPTION"

        response = api_client.post(
            reverse("api:jobs:list"),
            {
                "type": "tmp_job_type_1",
                "test_request_field": 1,
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK
        job = Job.objects.all().first()

        assert response.json() == {
            "id": job.id,
            "created_on": run_time,
            "updated_on": run_time,
            "type": "tmp_job_type_1",
            "test_field": 42,
            "state": "pending",
            "progress_percentage": 0,
            "human_readable_error": "",
            "error_code": "",
        }
        mock_run_async.delay.assert_called()

        response = api_client.post(
            reverse("api:jobs:list"),
            {
                "type": "tmp_job_type_1",
                "test_request_field": 1,
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json()["error"] == "ERROR_MAX_JOB_COUNT_EXCEEDED"


@pytest.mark.django_db
def test_list_jobs(data_fixture, api_client):
    user, token = data_fixture.create_user_and_token()

    with freeze_time("2023-01-01 12:00:00"):
        job_1 = data_fixture.create_fake_job(user=user)
        job_2 = data_fixture.create_fake_job(user=user, state="failed")
        job_3 = data_fixture.create_fake_job()

    url = reverse("api:jobs:list")

    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    job_1_json = {
        "id": job_1.id,
        "created_on": "2023-01-01T12:00:00Z",
        "updated_on": "2023-01-01T12:00:00Z",
        "type": "tmp_job_type_1",
        "progress_percentage": 0,
        "state": "pending",
        "human_readable_error": "",
        "error_code": "",
        "test_field": 42,
    }

    job_2_json = {
        "id": job_2.id,
        "type": "tmp_job_type_1",
        "created_on": "2023-01-01T12:00:00Z",
        "updated_on": "2023-01-01T12:00:00Z",
        "progress_percentage": 0,
        "state": "failed",
        "human_readable_error": "",
        "error_code": "",
        "test_field": 42,
    }

    assert response.status_code == HTTP_200_OK
    assert response.json() == {"jobs": [job_2_json, job_1_json], "count": 2}

    valid_job_states = ",".join(["pending", "finished"])
    response = api_client.get(
        f"{url}?states={valid_job_states}",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {"jobs": [job_1_json], "count": 1}

    response = api_client.get(
        f"{url}?states=!finished",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {"jobs": [job_2_json, job_1_json], "count": 2}

    response = api_client.get(
        f"{url}?states=importing",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_QUERY_PARAMETER_VALIDATION"
    assert response.json() == {
        "error": "ERROR_QUERY_PARAMETER_VALIDATION",
        "detail": {
            "states": [
                {
                    "error": "State importing is not a valid state. "
                    "Valid states are: pending, finished, failed, "
                    "cancelled.",
                    "code": "invalid",
                }
            ],
        },
    }

    response = api_client.get(
        f"{url}?job_ids={job_2.id},{job_3.id}",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    # No count on the job_ids polling path to keep it cheap.
    assert response.json() == {"jobs": [job_2_json], "count": None}

    response = api_client.get(
        f"{url}?job_ids=invalid_job_id",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_QUERY_PARAMETER_VALIDATION"
    assert response.json() == {
        "error": "ERROR_QUERY_PARAMETER_VALIDATION",
        "detail": {
            "job_ids": [
                {
                    "error": "Job id invalid_job_id is not a valid integer.",
                    "code": "invalid",
                }
            ],
        },
    }


@pytest.mark.django_db
@patch("baserow.core.jobs.handler.run_async_job")
def test_list_jobs_with_type_specific_filters(mock_run_async, data_fixture, api_client):
    """Test that type-specific filters work correctly and are isolated per job type."""

    data_fixture.register_temp_job_types()
    user, token = data_fixture.create_user_and_token()
    job = data_fixture.create_fake_job(user=user, type="tmp_job_type_1")

    response = api_client.get(
        reverse("api:jobs:list"),
        {
            "non_existing_field": "will_be_ignored",
            "type": "tmp_job_type_1",
            "test_request_field": 1,
            "tmp_job_type_1_progress_percentage": 100,
        },
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    assert len(response.json()["jobs"]) == 0

    response = api_client.get(
        reverse("api:jobs:list"),
        {
            "type": "tmp_job_type_1",
            "test_request_field": 1,
            "tmp_job_type_1_progress_percentage": 0,
        },
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert len(response.json()["jobs"]) == 1
    assert response.json()["jobs"][0]["id"] == job.id


@pytest.mark.django_db
def test_get_job(data_fixture, api_client):
    user, token = data_fixture.create_user_and_token()

    run_time = "2023-01-01T12:00:00Z"
    with freeze_time("2023-01-01 12:00:00"):
        job_1 = data_fixture.create_fake_job(user=user)
        job_2 = data_fixture.create_fake_job()

    response = api_client.get(
        reverse(
            "api:jobs:item",
            kwargs={"job_id": job_2.id},
        ),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_JOB_DOES_NOT_EXIST"

    response = api_client.get(
        reverse(
            "api:jobs:item",
            kwargs={"job_id": job_1.id},
        ),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    json = response.json()

    assert json == {
        "id": job_1.id,
        "created_on": run_time,
        "updated_on": run_time,
        "type": "tmp_job_type_1",
        "progress_percentage": 0,
        "state": "pending",
        "human_readable_error": "",
        "error_code": "",
        "test_field": 42,
    }

    updated_time = "2023-01-01T13:00:00Z"
    with freeze_time("2023-01-01 13:00:00"):
        job_1.progress_percentage = 50
        job_1.state = "failed"
        job_1.human_readable_error = "Wrong"
        job_1.save()

    response = api_client.get(
        reverse(
            "api:jobs:item",
            kwargs={"job_id": job_1.id},
        ),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    json = response.json()

    assert json == {
        "id": job_1.id,
        "created_on": run_time,
        "updated_on": updated_time,
        "type": "tmp_job_type_1",
        "progress_percentage": 50,
        "state": "failed",
        "human_readable_error": "Wrong",
        "error_code": "",
        "test_field": 42,
    }


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_cancel_job_running(
    data_fixture, api_client, test_thread, mutable_job_type_registry
):
    # marker that the job started
    m_start = threading.Event()

    # marker for job to stop
    m_set_stop = threading.Event()
    # confirmation of m_set_stop
    m_stop_wait = threading.Event()

    # marker that job finished
    m_end = threading.Event()

    class IdlingJobType(JobType):
        type = "idling_job_b"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            m_start.set()
            progress.set_progress(1)
            assert m_set_stop.wait(2)
            progress.set_progress(2)
            m_end.set()
            progress.set_progress(3)

    mutable_job_type_registry.register(IdlingJobType())

    user, token = data_fixture.create_user_and_token()

    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        response = api_client.post(
            reverse("api:jobs:list"),
            {
                "type": IdlingJobType.type,
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    resp = response.json()
    job = Job.objects.get(id=resp["id"]).specific

    assert job
    assert job.id
    assert job.specific
    assert is_dict_subset(
        {
            "id": job.id,
            "type": IdlingJobType.type,
            "state": "pending",
            "progress_percentage": 0,
            "human_readable_error": "",
            "error_code": "",
        },
        resp,
    )

    with test_thread(run_async_job.apply, args=(job.id,)) as t:
        assert job.pending, job.get_cached_state()
        t.start()
        assert m_start.wait(0.5)
        assert job.started, job.get_cached_state()

        response = api_client.post(
            reverse("api:jobs:cancel", args=(job.id,)),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK
        resp = response.json()
        assert is_dict_subset(
            {"state": "cancelled", "id": job.id, "type": IdlingJobType.type}, resp
        )
        m_set_stop.set()

        assert t.thread_stopped.wait(2)
        job.refresh_from_db()
        assert job.cancelled, job.get_cached_state()

    assert not m_end.is_set()
    assert response.status_code == HTTP_200_OK

    job_data = response.json()
    assert job_data["state"] == JOB_CANCELLED


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_cancel_job_pending(
    data_fixture, api_client, test_thread, mutable_job_type_registry
):
    # marker that the job started
    m_start = threading.Event()

    # marker for job to stop
    m_set_stop = threading.Event()

    # marker that job finished
    m_end = threading.Event()

    class IdlingJobType(JobType):
        type = "idling_job_b"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            m_start.set()
            progress.set_progress(1)
            assert m_set_stop.wait(1)
            progress.set_progress(2)
            m_end.set()

    mutable_job_type_registry.register(IdlingJobType())

    user, token = data_fixture.create_user_and_token()

    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        response = api_client.post(
            reverse("api:jobs:list"),
            {
                "type": IdlingJobType.type,
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    resp = response.json()
    job = Job.objects.get(id=resp["id"]).specific

    assert job
    assert job.id
    assert job.specific
    assert is_dict_subset(
        {
            "id": job.id,
            "type": IdlingJobType.type,
            "state": "pending",
            "progress_percentage": 0,
            "human_readable_error": "",
            "error_code": "",
        },
        resp,
    )

    with test_thread(run_async_job.apply, args=(job.id,)) as t:
        assert job.pending, job.get_cached_state()
        response = api_client.post(
            reverse("api:jobs:cancel", args=(job.id,)),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK
        t.start()
        assert job.cancelled, job.get_cached_state()

    assert not m_start.is_set()
    assert not m_end.is_set()
    job_data = response.json()
    assert job_data["state"] == JOB_CANCELLED


@pytest.mark.django_db(transaction=True)
@pytest.mark.flaky(retries=3, delay=1)
def test_cancel_job_finished(
    data_fixture, api_client, test_thread, mutable_job_type_registry
):
    # marker that the job started
    m_start = threading.Event()

    # marker for job to stop
    m_set_stop = threading.Event()

    # marker that job finished
    m_end = threading.Event()

    class IdlingJobType(JobType):
        type = "idling_job_b"
        model_class = Job
        max_count = 1

        def run(self, job, progress):
            m_start.set()
            progress.set_progress(1)
            assert m_set_stop.wait(1)
            progress.set_progress(2)
            m_end.set()

    mutable_job_type_registry.register(IdlingJobType())

    user, token = data_fixture.create_user_and_token()

    with patch("baserow.core.jobs.tasks.run_async_job.delay"):
        response = api_client.post(
            reverse("api:jobs:list"),
            {
                "type": IdlingJobType.type,
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    resp = response.json()
    job = Job.objects.get(id=resp["id"]).specific

    assert job
    assert job.id
    assert job.specific
    assert is_dict_subset(
        {
            "id": job.id,
            "type": IdlingJobType.type,
            "state": "pending",
            "progress_percentage": 0,
            "human_readable_error": "",
            "error_code": "",
        },
        resp,
    )

    with test_thread(run_async_job.apply, args=(job.id,)) as t:
        assert job.pending, job.get_cached_state()

        t.start()
        assert m_start.wait(0.5)
        m_set_stop.set()
        assert m_end.wait(0.5)

        response = api_client.post(
            reverse("api:jobs:cancel", args=(job.id,)),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
    assert response.status_code == HTTP_400_BAD_REQUEST
    resp = response.json()
    assert resp.get("error") == "ERROR_JOB_NOT_CANCELLABLE"


@pytest.mark.django_db
@pytest.mark.parametrize("token_type", ["access", "refresh"])
def test_user_source_token_cannot_access_core_jobs(
    data_fixture, api_client, stub_user_source_registry, token_type
):
    """A signed external token cannot access an owner with the same numeric ID."""
    owner, owner_token = data_fixture.create_user_and_token()
    _, other_token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=owner)
    published_builder = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(
        builder=builder, published_to=published_builder
    )
    user_source = data_fixture.create_user_source_with_first_type(
        application=published_builder
    )
    external_user = data_fixture.create_user_source_user(
        user_source=user_source, user_id=owner.id
    )
    refresh = external_user.get_refresh_token()
    token = refresh.access_token if token_type == "access" else refresh
    job = data_fixture.create_fake_job(user=owner)
    export = ExportJob.objects.create(
        user=owner,
        table=data_fixture.create_database_table(user=owner),
        exporter_type="csv",
        state="finished",
        exported_file_name="private.csv",
        export_options={},
    )
    endpoints = [
        ("get", reverse("api:database:export:get", args=[export.id])),
        ("get", reverse("api:jobs:list")),
        ("get", reverse("api:jobs:item", args=[job.id])),
        ("post", reverse("api:jobs:cancel", args=[job.id])),
    ]
    with stub_user_source_registry():
        for method, url in endpoints:
            response = getattr(api_client, method)(
                url, HTTP_AUTHORIZATION=f"JWT {token}"
            )
            assert response.status_code == 401
            assert "url" not in response.json()
            assert "private.csv" not in response.content.decode()
    job.refresh_from_db()
    assert job.state == "pending"

    for method, url in endpoints:
        response = getattr(api_client, method)(
            url, HTTP_AUTHORIZATION=f"JWT {other_token}"
        )
        if url == reverse("api:jobs:list"):
            assert response.status_code == 200
            assert response.json()["jobs"] == []
        else:
            assert response.status_code == 404
    job.refresh_from_db()
    assert job.state == "pending"

    for method, url in endpoints:
        response = getattr(api_client, method)(
            url, HTTP_AUTHORIZATION=f"JWT {owner_token}"
        )
        assert response.status_code == 200
        if url == endpoints[0][1]:
            assert "private.csv" in response.json()["url"]
        elif url == reverse("api:jobs:list"):
            assert [item["id"] for item in response.json()["jobs"]] == [job.id]
    job.refresh_from_db()
    assert job.state == "cancelled"


def _create_user_template_install_jobs(data_fixture, user, pinned_versions):
    """
    Creates a user template of the user with three revisions, and one pending
    install job per given version, pinned to the revision with that version.
    """

    root = data_fixture.create_user_template(user=user)
    revisions = [root] + [
        data_fixture.create_user_template_revision(root, workspace=root.workspace)
        for _ in range(2)
    ]
    workspace = data_fixture.create_workspace(user=user)
    return [
        InstallTemplateJob.objects.create(
            user=user, workspace=workspace, template=revisions[version - 1]
        )
        for version in pinned_versions
    ]


@pytest.mark.django_db
def test_get_install_template_job_shows_its_template(data_fixture, api_client):
    # A job pinned to a later revision shows the template it belongs to. The job
    # list test below guards the query growth.
    user, token = data_fixture.create_user_and_token()
    (job,) = _create_user_template_install_jobs(data_fixture, user, [3])

    response = api_client.get(
        reverse("api:jobs:item", kwargs={"job_id": job.id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json()["template"]["id"] == job.template.root_id


@pytest.mark.django_db
def test_list_install_template_jobs_query_count_is_constant(data_fixture, api_client):
    user, token = data_fixture.create_user_and_token()
    # One job pinned to the root, and jobs pinned to it and to two revisions.
    (job_of_root,) = _create_user_template_install_jobs(data_fixture, user, [1])
    jobs = _create_user_template_install_jobs(data_fixture, user, [1, 2, 3])

    def list_jobs(jobs):
        job_ids = ",".join(str(job.id) for job in jobs)
        with CaptureQueriesContext(connection) as queries:
            response = api_client.get(
                f"{reverse('api:jobs:list')}?job_ids={job_ids}",
                HTTP_AUTHORIZATION=f"JWT {token}",
            )
        assert response.status_code == HTTP_200_OK
        assert {
            job["id"]: job["template"]["id"] for job in response.json()["jobs"]
        } == {job.id: job.template.family_id for job in jobs}
        return queries

    # The first request fills the caches that the others find filled.
    list_jobs([job_of_root])

    assert len(list_jobs(jobs).captured_queries) == len(
        list_jobs([job_of_root]).captured_queries
    )


def _get_job_from_item_and_list(api_client, token, job):
    """
    Returns the job as the item endpoint returns it, after checking that the list
    endpoint returns the same.
    """

    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    item_response = api_client.get(
        reverse("api:jobs:item", kwargs={"job_id": job.id}), **headers
    )
    assert item_response.status_code == HTTP_200_OK
    list_response = api_client.get(
        f"{reverse('api:jobs:list')}?job_ids={job.id}", **headers
    )
    assert list_response.status_code == HTTP_200_OK
    assert list_response.json()["jobs"] == [item_response.json()]
    return item_response.json()


@pytest.mark.django_db
def test_duplicate_application_job_returns_applications_of_workspace_members(
    data_fixture, api_client
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    original = data_fixture.create_database_application(workspace=workspace)
    duplicated = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=duplicated)
    job = DuplicateApplicationJob.objects.create(
        user=user,
        state=JOB_FINISHED,
        original_application=original,
        duplicated_application=duplicated,
    )

    job_response = _get_job_from_item_and_list(api_client, token, job)
    assert job_response["original_application"]["id"] == original.id
    assert job_response["original_application"]["tables"] == []
    assert job_response["duplicated_application"]["id"] == duplicated.id
    assert [t["id"] for t in job_response["duplicated_application"]["tables"]] == [
        table.id
    ]

    WorkspaceUser.objects.filter(user=user, workspace=workspace).delete()

    job_response = _get_job_from_item_and_list(api_client, token, job)
    assert job_response["state"] == JOB_FINISHED
    assert job_response["original_application"] is None
    assert job_response["duplicated_application"] is None


@pytest.mark.django_db
def test_install_template_job_returns_applications_of_workspace_members(
    data_fixture, api_client
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace, order=1)
    table = data_fixture.create_database_table(database=database)
    builder = data_fixture.create_builder_application(workspace=workspace, order=2)
    job = InstallTemplateJob.objects.create(
        user=user, workspace=workspace, template=data_fixture.create_template()
    )

    job_response = _get_job_from_item_and_list(api_client, token, job)
    assert job_response["installed_applications"] is None

    job.state = JOB_FINISHED
    job.installed_applications = [database.id, builder.id]
    job.save()

    job_response = _get_job_from_item_and_list(api_client, token, job)
    installed_database, installed_builder = job_response["installed_applications"]
    assert installed_database["id"] == database.id
    assert [t["id"] for t in installed_database["tables"]] == [table.id]
    assert installed_builder["id"] == builder.id

    WorkspaceUser.objects.filter(user=user, workspace=workspace).delete()

    job_response = _get_job_from_item_and_list(api_client, token, job)
    assert job_response["state"] == JOB_FINISHED
    assert job_response["installed_applications"] == []


@pytest.mark.django_db
def test_list_jobs_with_applications_query_count_is_constant(data_fixture, api_client):
    user, token = data_fixture.create_user_and_token()
    template = data_fixture.create_template()
    install_workspace = data_fixture.create_workspace(user=user)

    def create_jobs():
        duplicate_workspace = data_fixture.create_workspace(user=user)
        original, duplicated, installed = [
            data_fixture.create_database_application(workspace=workspace)
            for workspace in [
                duplicate_workspace,
                duplicate_workspace,
                install_workspace,
            ]
        ]
        for database in [original, duplicated, installed]:
            data_fixture.create_database_table(database=database)
        duplicate_job = DuplicateApplicationJob.objects.create(
            user=user,
            state=JOB_FINISHED,
            original_application=original,
            duplicated_application=duplicated,
        )
        install_job = InstallTemplateJob.objects.create(
            user=user,
            state=JOB_FINISHED,
            workspace=install_workspace,
            template=template,
            installed_applications=[installed.id],
        )
        return {
            duplicate_job.id: [original.id, duplicated.id],
            install_job.id: [installed.id],
        }

    def list_jobs(expected):
        job_ids = ",".join(str(job_id) for job_id in expected)
        with CaptureQueriesContext(connection) as queries:
            response = api_client.get(
                f"{reverse('api:jobs:list')}?job_ids={job_ids}",
                HTTP_AUTHORIZATION=f"JWT {token}",
            )
        assert response.status_code == HTTP_200_OK
        returned = {}
        for job in response.json()["jobs"]:
            applications = job.get("installed_applications") or [
                job["original_application"],
                job["duplicated_application"],
            ]
            assert all(len(app["tables"]) == 1 for app in applications)
            returned[job["id"]] = [app["id"] for app in applications]
        assert returned == expected
        return len(queries.captured_queries)

    first_jobs = create_jobs()
    all_jobs = {**first_jobs, **create_jobs(), **create_jobs()}

    # The first request fills the caches that the others find filled.
    list_jobs(first_jobs)

    assert list_jobs(all_jobs) == list_jobs(first_jobs)
