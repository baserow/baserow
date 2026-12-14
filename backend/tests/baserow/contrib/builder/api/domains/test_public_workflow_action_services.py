"""
The public list of a page's workflow actions returns, for the service of an
action, the public fields of its type and the schema of the properties the
application reads from the action's result.
"""

from django.contrib.auth.models import AnonymousUser
from django.urls import reverse

import pytest
from rest_framework.status import HTTP_200_OK

from baserow.contrib.builder.api.workflow_actions.serializers import (
    BuilderWorkflowActionSerializer,
)
from baserow.contrib.builder.domains.handler import DomainHandler
from baserow.contrib.builder.elements.models import Element
from baserow.contrib.builder.elements.permission_manager import (
    ElementVisibilityPermissionManager,
)
from baserow.contrib.builder.handler import BuilderHandler
from baserow.contrib.builder.preview import (
    BuilderPreviewGrantHandler,
    get_builder_preview_cookie_name,
)
from baserow.contrib.builder.workflow_actions.models import EventTypes
from baserow.contrib.builder.workflow_actions.registries import (
    builder_workflow_action_type_registry,
)
from baserow.contrib.builder.workflow_actions.service import (
    BuilderWorkflowActionService,
)
from baserow.contrib.integrations.core.models import CoreHTTPRequestService
from baserow.core.exceptions import UserNotInWorkspace

# Values only the editor of the application works with.
ROW_VALUE = "TESTED-ROW-VALUE"
RESPONSE_VALUE = "TESTED-RESPONSE-VALUE"
UNUSED_FIELD_NAME = "UNUSED-FIELD-NAME"
FIELD_DESCRIPTION = "UNUSED-FIELD-DESCRIPTION"
SELECT_OPTION = "SELECT-OPTION-VALUE"
EDITOR_VALUES = [
    ROW_VALUE,
    RESPONSE_VALUE,
    UNUSED_FIELD_NAME,
    FIELD_DESCRIPTION,
    SELECT_OPTION,
]


@pytest.fixture
def app(api_client, data_fixture):
    """
    A draft application whose button creates a row, creates several rows,
    shows the name of the new rows in a notification, then sends an HTTP
    request. The create row and HTTP request services hold the result of a
    test run.
    """

    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    name_field = data_fixture.create_text_field(table=table, name="Name")
    data_fixture.create_text_field(
        table=table, name=UNUSED_FIELD_NAME, description=FIELD_DESCRIPTION
    )
    status_field = data_fixture.create_single_select_field(table=table, name="Status")
    data_fixture.create_select_option(field=status_field, value=SELECT_OPTION)

    draft = data_fixture.create_builder_application(
        user=user, workspace=table.database.workspace
    )
    domain = data_fixture.create_builder_custom_domain(builder=draft)
    page = data_fixture.create_builder_page(builder=draft, path="/")
    button = data_fixture.create_builder_button_element(page=page)

    create_row = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=button, event=EventTypes.CLICK, user=user, order=1
    )
    create_row_service = create_row.service.specific
    create_row_service.table = table
    create_row_service.save()
    create_row_service.field_mappings.create(field=name_field, value=f"'{ROW_VALUE}'")

    create_rows = data_fixture.create_local_baserow_create_rows_workflow_action(
        page=page,
        element=button,
        event=EventTypes.CLICK,
        order=2,
        service=data_fixture.create_local_baserow_create_rows_service(
            integration=create_row_service.integration, table=table
        ),
    )

    data_fixture.create_notification_workflow_action(
        page=page,
        element=button,
        event=EventTypes.CLICK,
        order=3,
        title=f"get('previous_action.{create_row.id}.{name_field.db_column}')",
        description=(
            f"get('previous_action.{create_rows.id}.0.{name_field.db_column}')"
        ),
    )

    http_service = data_fixture.create_service(
        CoreHTTPRequestService,
        url="'https://api.example.com/hook'",
        sample_data={
            "data": {
                "body": {"value": RESPONSE_VALUE},
                "raw_body": RESPONSE_VALUE,
                "headers": {},
                "status_code": 200,
            },
            "status": 200,
        },
    )
    http_request = data_fixture.create_core_http_request_workflow_action(
        page=page, element=button, event=EventTypes.CLICK, service=http_service, order=4
    )

    # The editor tests the action, which stores the created row on its service.
    response = api_client.post(
        reverse(
            "api:builder:workflow_action:dispatch",
            kwargs={"workflow_action_id": create_row.id},
        ),
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    create_row_service.refresh_from_db()
    assert create_row_service.sample_data["data"][name_field.name] == ROW_VALUE

    return {
        "user": user,
        "draft": draft,
        "domain": domain,
        "page": page,
        "table": table,
        "name_field": name_field,
        "create_row": create_row,
        "create_rows": create_rows,
        "http_request": http_request,
    }


def _publish(app):
    domain = DomainHandler().publish(app["domain"])
    published = domain.published_to
    return published, published.page_set.get(path="/")


def _services_by_type(response):
    assert response.status_code == HTTP_200_OK, response.json()
    return {
        action["type"]: action["service"]
        for action in response.json()
        if "service" in action
    }


def _assert_public_services(app, response):
    services = _services_by_type(response)
    name_property = app["name_field"].db_column

    create_row_service = services[app["create_row"].get_type().type]
    assert set(create_row_service) == {"id", "type", "schema", "table_id"}
    assert create_row_service["table_id"] == app["table"].id
    # The notification reads the name of the created row, and nothing else.
    assert list(create_row_service["schema"]["properties"]) == [name_property]
    assert create_row_service["schema"]["properties"][name_property]["title"] == "Name"

    # A list action describes its rows the same way.
    create_rows_service = services[app["create_rows"].get_type().type]
    assert set(create_rows_service) == {"id", "type", "schema", "table_id"}
    row_properties = create_rows_service["schema"]["items"]["properties"]
    assert list(row_properties) == [name_property]
    assert row_properties[name_property]["title"] == "Name"

    http_service = services[app["http_request"].get_type().type]
    assert set(http_service) == {"id", "type", "schema"}
    assert http_service["schema"]["properties"] == {}

    body = response.content.decode()
    assert [value for value in EDITOR_VALUES if value in body] == []


@pytest.mark.django_db
def test_public_workflow_action_fields_follow_visitor_permissions(app, data_fixture):
    """Editor access must not expose fields used only by a visitor's hidden actions."""

    hidden_button = data_fixture.create_builder_button_element(
        page=app["page"], visibility=Element.VISIBILITY_TYPES.LOGGED_IN
    )
    notification = app["page"].builderworkflowaction_set.get(order=3)
    notification.element = hidden_button
    notification.save()
    # The fixture's test dispatch populated caches before this direct model change.
    ElementVisibilityPermissionManager.invalidate_builder_element_visibility_cache(
        app["draft"].id
    )
    BuilderHandler.invalidate_builder_public_properties_cache(app["draft"])

    public_actions = BuilderWorkflowActionService().get_public_workflow_actions(
        app["user"], app["page"], AnonymousUser()
    )

    assert len(public_actions) == 4
    actions_by_id = {action.id: action for action in public_actions}
    row_service = actions_by_id[app["create_row"].id].service.specific
    rows_service = actions_by_id[app["create_rows"].id].service.specific
    assert row_service.public_schema["properties"] == {}
    assert rows_service.public_schema["items"]["properties"] == {}

    with pytest.raises(UserNotInWorkspace):
        BuilderWorkflowActionService().get_public_workflow_actions(
            data_fixture.create_user(), app["page"], AnonymousUser()
        )


@pytest.mark.django_db
def test_unprepared_public_action_service_exposes_no_schema(app):
    serialized = builder_workflow_action_type_registry.get_serializer(
        app["create_row"],
        BuilderWorkflowActionSerializer,
        extra_params={"public": True},
    ).data

    assert serialized["service"]["schema"] is None
    assert "sample_data" not in serialized["service"]


@pytest.mark.django_db
def test_published_workflow_actions_return_public_service_fields(api_client, app):
    _, published_page = _publish(app)

    response = api_client.get(
        reverse(
            "api:builder:domains:list_workflow_actions",
            kwargs={"page_id": published_page.id},
        )
    )

    _assert_public_services(app, response)


@pytest.mark.django_db
def test_previewed_workflow_actions_return_public_service_fields(api_client, app):
    token = BuilderPreviewGrantHandler().create_grant(app["draft"], app["user"])
    _, session_token = BuilderPreviewGrantHandler().exchange_token(token)
    api_client.cookies[get_builder_preview_cookie_name()] = session_token

    response = api_client.get(
        reverse(
            "api:builder:preview:list_workflow_actions",
            kwargs={"builder_id": app["draft"].id, "page_id": app["page"].id},
        )
    )

    _assert_public_services(app, response)


@pytest.mark.django_db
def test_published_action_services_start_without_test_results(app):
    _, published_page = _publish(app)

    published_actions = [
        action.specific for action in published_page.builderworkflowaction_set.all()
    ]
    published_services = [
        action.service.specific
        for action in published_actions
        if hasattr(action, "service")
    ]
    assert len(published_services) == 3
    for service in published_services:
        assert service.sample_data is None

    # The draft keeps the results of its test runs.
    for action in (app["create_row"], app["http_request"]):
        service = action.service.specific
        service.refresh_from_db()
        assert service.sample_data is not None
