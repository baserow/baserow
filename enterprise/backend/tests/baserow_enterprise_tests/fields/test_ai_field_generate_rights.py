from unittest.mock import patch

from django.shortcuts import reverse
from django.test.utils import override_settings
from django.utils import timezone

import pytest

from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.views.models import GridViewFieldOptions, View
from baserow.core.jobs.handler import JobHandler
from baserow.core.jobs.models import Job
from baserow.core.jobs.tasks import run_async_job
from baserow.test_utils.fixtures.generative_ai import TestGenerativeAIModelType
from baserow_enterprise.field_permissions.handler import FieldPermissionsHandler
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role
from baserow_enterprise.view_ownership_types import RestrictedViewOwnershipType
from baserow_premium.fields.models import AIField, AIFieldScheduledUpdate
from baserow_premium.fields.tasks import generate_scheduled_ai_field_generation

REFUSALS = ["VIEWER", "COMMENTER", "FIELD_PERMISSION", "READ_ONLY"]
REQUESTS = ["generate", "jobs_rows", "jobs_table", "jobs_view"]
PERMISSION_DENIED = (
    "PermissionException",
    "You don't have the required permission to execute this operation.",
)
READ_ONLY = (
    "AIFieldReadOnlyError",
    "The AI field is read only and can't generate values.",
)
VIEW_GONE = ("ViewDoesNotExist", "The requested view does not exist.")


@pytest.fixture
def scene(enterprise_data_fixture, premium_data_fixture, synced_roles):
    enterprise_data_fixture.enable_enterprise()
    premium_data_fixture.register_fake_generate_ai_type()
    admin = enterprise_data_fixture.create_user()
    member, token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[member])
    database = enterprise_data_fixture.create_database_application(workspace=workspace)
    table = enterprise_data_fixture.create_database_table(database=database)
    ai = premium_data_fixture.create_ai_field(table=table, ai_prompt="'Slogan'")
    row = RowHandler().create_row(admin, table)
    view = enterprise_data_fixture.create_grid_view(
        table=table, ownership_type=RestrictedViewOwnershipType.type
    )
    s = dict(admin=admin, member=member, token=token, workspace=workspace)
    s.update(table=table, ai=ai, row=row, view=view)
    _set_role(s, "EDITOR")
    return s


def _set_role(s, uid, scope=None):
    role = Role.objects.get(uid=uid)
    RoleAssignmentHandler().assign_role(s["member"], s["workspace"], role, scope)


def _refuse(s, refusal):
    if refusal == "FIELD_PERMISSION":
        FieldPermissionsHandler.update_field_permissions(s["admin"], s["ai"], "ADMIN")
    elif refusal == "READ_ONLY":
        AIField.objects.filter(id=s["ai"].id).update(read_only=True)
    else:
        _set_role(s, refusal)


def _post(api_client, s, request):
    if request == "generate":
        url = reverse(
            "api:premium:fields:async_generate_ai_field_values",
            kwargs={"field_id": s["ai"].id},
        )
        data = {"row_ids": [s["row"].id]}
    else:
        url = reverse("api:jobs:list")
        data = {"type": "generate_ai_values", "field_id": s["ai"].id}
        if request == "jobs_rows":
            data["row_ids"] = [s["row"].id]
        if request == "jobs_view":
            data["view_id"] = s["view"].id
    auth = f"JWT {s['token']}"
    return api_client.post(url, data, format="json", HTTP_AUTHORIZATION=auth)


def _cell(s):
    row = s["table"].get_model().objects.get(id=s["row"].id)
    return getattr(row, s["ai"].db_column)


def _job_error(job):
    job.refresh_from_db()
    return job.error_code, job.human_readable_error


@pytest.fixture
def prompt_calls():
    with patch.object(
        TestGenerativeAIModelType,
        "prompt",
        autospec=True,
        side_effect=lambda *args, **kwargs: "generated",
    ) as prompt:
        yield prompt


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize("request_kind", REQUESTS)
@pytest.mark.parametrize("refusal", REFUSALS)
def test_generate_request_refused_without_hand_edit_rights(
    api_client, scene, prompt_calls, refusal, request_kind
):
    _refuse(scene, refusal)

    response = _post(api_client, scene, request_kind)

    if refusal == "READ_ONLY":
        assert response.status_code == 400
        assert response.json() == {
            "error": "ERROR_AI_FIELD_READ_ONLY",
            "detail": "The AI field is read only and can't generate values.",
        }
    else:
        assert response.status_code == 401
        assert response.json()["error"] == "PERMISSION_DENIED"
    assert Job.objects.count() == 0
    assert prompt_calls.call_count == 0
    assert _cell(scene) is None


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize("request_kind", REQUESTS)
def test_editor_generate_request_writes_values(
    api_client, scene, prompt_calls, request_kind
):
    response = _post(api_client, scene, request_kind)

    assert response.status_code in (200, 202)
    assert prompt_calls.call_count == 1
    assert _cell(scene) == "generated"


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize("refusal", REFUSALS)
def test_job_start_refused_when_rights_lost_after_request(
    api_client, scene, prompt_calls, refusal
):
    with patch.object(run_async_job, "delay"):
        job_id = _post(api_client, scene, "generate").json()["id"]
    _refuse(scene, refusal)

    run_async_job(job_id)

    job = Job.objects.get(id=job_id)
    assert job.failed
    expected = READ_ONLY if refusal == "READ_ONLY" else PERMISSION_DENIED
    assert _job_error(job) == expected
    assert prompt_calls.call_count == 0
    assert _cell(scene) is None


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize("refusal", REFUSALS)
def test_auto_update_turned_off_when_rights_lost(scene, prompt_calls, refusal):
    ai = scene["ai"]
    AIField.objects.filter(id=ai.id).update(
        ai_auto_update=True, ai_auto_update_user=scene["member"]
    )
    AIFieldScheduledUpdate.objects.create(
        field_id=ai.id, row_id=scene["row"].id, updated_on=timezone.now()
    )
    _refuse(scene, refusal)
    create_job = JobHandler.create_and_start_job

    def edit_prompt_then_create_job(*args, **kwargs):
        AIField.objects.filter(id=ai.id).update(ai_prompt="'Edited'")
        return create_job(*args, **kwargs)

    with (
        patch.object(
            JobHandler,
            "create_and_start_job",
            autospec=True,
            side_effect=edit_prompt_then_create_job,
        ),
        patch("baserow.ws.registries.broadcast_to_channel_group") as broadcast,
    ):
        generate_scheduled_ai_field_generation.apply(args=[ai.id])

    ai.refresh_from_db()
    assert ai.ai_prompt["formula"] == "'Edited'"
    assert ai.ai_auto_update is False
    assert ai.ai_auto_update_user is None
    assert prompt_calls.call_count == 0
    payloads = [call.args[1] for call in broadcast.delay.call_args_list]
    assert any(
        p["type"] == "field_updated" and p["field"]["ai_auto_update"] is False
        for p in payloads
    )


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize("re_enabled_meanwhile", [False, True])
def test_auto_update_turned_off_when_rights_lost_during_generation(
    scene, re_enabled_meanwhile
):
    ai = scene["ai"]
    AIField.objects.filter(id=ai.id).update(
        ai_auto_update=True, ai_auto_update_user=scene["member"]
    )
    AIFieldScheduledUpdate.objects.create(
        field_id=ai.id, row_id=scene["row"].id, updated_on=timezone.now()
    )

    def refuse_then_answer(*args, **kwargs):
        _refuse(scene, "FIELD_PERMISSION")
        if re_enabled_meanwhile:
            AIField.objects.filter(id=ai.id).update(ai_auto_update_user=scene["admin"])
        return "generated"

    with (
        patch.object(
            TestGenerativeAIModelType,
            "prompt",
            autospec=True,
            side_effect=refuse_then_answer,
        ),
        patch("baserow.ws.registries.broadcast_to_channel_group") as broadcast,
    ):
        generate_scheduled_ai_field_generation.apply(args=[ai.id])

    assert _job_error(Job.objects.get()) == PERMISSION_DENIED
    assert _cell(scene) is None
    ai.refresh_from_db()
    if re_enabled_meanwhile:
        assert (ai.ai_auto_update, ai.ai_auto_update_user) == (True, scene["admin"])
    else:
        assert (ai.ai_auto_update, ai.ai_auto_update_user) == (False, None)
    payloads = [call.args[1] for call in broadcast.delay.call_args_list]
    sent_auto_update = {
        p["field"]["ai_auto_update"]
        for p in payloads
        if p["type"] == "field_updated" and p["field"]["id"] == ai.id
    }
    assert sent_auto_update == (set() if re_enabled_meanwhile else {False})


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_view_generate_request_refused_when_field_hidden_in_view(
    api_client, scene, prompt_calls
):
    GridViewFieldOptions.objects.update_or_create(
        grid_view=scene["view"], field=scene["ai"], defaults={"hidden": True}
    )

    response = _post(api_client, scene, "jobs_view")

    assert response.status_code == 401
    assert response.json()["error"] == "PERMISSION_DENIED"
    assert prompt_calls.call_count == 0
    assert _cell(scene) is None


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
def test_view_editor_generate_request_writes_values(api_client, scene, prompt_calls):
    _set_role(scene, "VIEWER")
    _set_role(scene, "EDITOR", scene["view"].view_ptr)

    response = _post(api_client, scene, "jobs_view")

    assert response.status_code == 200
    assert _cell(scene) == "generated"


@pytest.mark.django_db(transaction=True)
@override_settings(DEBUG=True)
@pytest.mark.parametrize(
    "change,job_error",
    [
        ("READ_ONLY", READ_ONLY),
        ("VIEW_FILTERS_ON", PERMISSION_DENIED),
        ("VIEW_TRASHED", VIEW_GONE),
    ],
)
def test_job_stops_writing_when_rights_change_during_generation(
    api_client, scene, enterprise_data_fixture, change, job_error
):
    view = scene["view"]
    request_kind = "jobs_rows"
    if change == "VIEW_FILTERS_ON":
        _set_role(scene, "VIEWER")
        _set_role(scene, "EDITOR", view.view_ptr)
        text = enterprise_data_fixture.create_text_field(table=scene["table"])
        enterprise_data_fixture.create_view_filter(
            view=view, field=text, type="equal", value="x"
        )
        View.objects.filter(id=view.id).update(filters_disabled=True)
        request_kind = "jobs_view"
    if change == "VIEW_TRASHED":
        request_kind = "jobs_view"

    def change_then_answer(*args, **kwargs):
        if change == "READ_ONLY":
            AIField.objects.filter(id=scene["ai"].id).update(read_only=True)
        elif change == "VIEW_FILTERS_ON":
            View.objects.filter(id=view.id).update(filters_disabled=False)
        else:
            View.objects.filter(id=view.id).update(trashed=True)
        return "generated"

    with patch.object(run_async_job, "delay"):
        job_id = _post(api_client, scene, request_kind).json()["id"]
    with patch.object(
        TestGenerativeAIModelType,
        "prompt",
        autospec=True,
        side_effect=change_then_answer,
    ):
        run_async_job(job_id)

    assert _cell(scene) is None
    assert _job_error(Job.objects.get(id=job_id)) == job_error
