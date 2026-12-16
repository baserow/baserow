"""
A dispatch only uses an application user of the builder's own user sources. A
user of another builder's user source is refused when it's the actor of the
request, and seen as an anonymous visitor when it's only sent along next to the
actor, whichever endpoint dispatches: the public one of a published builder, the
editor one of a draft builder or the preview of a draft builder.
"""

from django.urls import reverse

import pytest

from baserow.contrib.builder.elements.models import Element
from baserow.contrib.builder.preview import (
    BuilderPreviewGrantHandler,
    get_builder_preview_cookie_name,
)
from baserow.contrib.builder.workflow_actions.models import EventTypes
from baserow.core.user_sources.user_source_user import UserSourceUser

# How the application user's token is sent to a public endpoint:
# - "authorization": as the actor of the request.
# - "secondary": on the secondary header, without any actor.
# - "secondary_with_baserow_account": on the secondary header, next to the token
#   of a Baserow account.
TOKEN_HEADERS = ["authorization", "secondary", "secondary_with_baserow_account"]


def _builder(data_fixture, published=True):
    """
    A builder whose get-row data source returns the row whose id equals the
    logged-in app user's id, shown by an element only an "Admin" app user may
    see. Returns (owner, owner_token, builder, page, data_source).
    """

    owner, owner_token = data_fixture.create_user_and_token()
    draft = data_fixture.create_builder_application(user=owner)
    builder = draft
    if published:
        builder = data_fixture.create_builder_application(workspace=None)
        data_fixture.create_builder_custom_domain(builder=draft, published_to=builder)
    page = data_fixture.create_builder_page(builder=builder)
    table, fields, _ = data_fixture.build_table(
        user=owner,
        database=data_fixture.create_database_application(workspace=draft.workspace),
        columns=[("Name", "text")],
        rows=[["Row 1"], ["Row 2"]],
    )
    _, integration = data_fixture.create_user_table_and_role(owner, builder, "Admin")
    data_source = data_fixture.create_builder_local_baserow_get_row_data_source(
        user=owner,
        page=page,
        integration=integration,
        table=table,
        row_id="get('user.id')",
    )
    data_fixture.create_builder_heading_element(
        page=page,
        value=f"get('data_source.{data_source.id}.field_{fields[0].id}')",
        visibility=Element.VISIBILITY_TYPES.LOGGED_IN,
        role_type=Element.ROLE_TYPES.DISALLOW_ALL_EXCEPT,
        roles=["Admin"],
    )
    return owner, owner_token, builder, page, data_source


def _other_builder_user_source(data_fixture):
    """A user source of another published builder."""

    other_owner = data_fixture.create_user()
    other = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(
        builder=data_fixture.create_builder_application(user=other_owner),
        published_to=other,
    )
    user_source, _ = data_fixture.create_user_table_and_role(
        other_owner, other, "Admin"
    )
    return user_source


def _user_source(data_fixture, builder, own_user_source):
    if own_user_source:
        return builder.user_sources.first().specific
    return _other_builder_user_source(data_fixture)


def _admin_token(user_source, user_id=1):
    return str(
        UserSourceUser(user_source, None, user_id, "u", "u@example.com", role="Admin")
        .get_refresh_token()
        .access_token
    )


def _public_headers(data_fixture, token, token_header):
    if token_header == "authorization":
        return {"HTTP_AUTHORIZATION": f"JWT {token}"}
    headers = {"HTTP_USERSOURCEAUTHORIZATION": f"JWT {token}"}
    if token_header == "secondary_with_baserow_account":
        _, baserow_token = data_fixture.create_user_and_token()
        headers["HTTP_AUTHORIZATION"] = f"JWT {baserow_token}"
    return headers


def _authenticate_preview(api_client, builder, user):
    token = BuilderPreviewGrantHandler().create_grant(builder, user)
    _, session_token = BuilderPreviewGrantHandler().exchange_token(token)
    api_client.cookies[get_builder_preview_cookie_name()] = session_token


@pytest.mark.django_db
@pytest.mark.parametrize("token_header", TOKEN_HEADERS)
@pytest.mark.parametrize("own_user_source", [True, False])
def test_public_page_dispatch_only_uses_the_builders_own_app_user(
    api_client, data_fixture, own_user_source, token_header
):
    _, _, published, page, data_source = _builder(data_fixture)
    token = _admin_token(_user_source(data_fixture, published, own_user_source))

    response = api_client.post(
        reverse("api:builder:domains:public_dispatch_all", kwargs={"page_id": page.id}),
        {},
        format="json",
        **_public_headers(data_fixture, token, token_header),
    )

    if own_user_source:
        assert response.status_code == 200, response.json()
        assert response.json() == {str(data_source.id): {"Name": "Row 1"}}
    elif token_header == "authorization":
        assert response.status_code == 401, response.json()
        assert response.json()["error"] == "PERMISSION_DENIED"
    else:
        # Served as an anonymous visitor: no row is resolved.
        assert response.status_code == 200, response.json()
        assert response.json() == {str(data_source.id): {}}


@pytest.mark.django_db
@pytest.mark.parametrize("token_header", TOKEN_HEADERS)
@pytest.mark.parametrize("own_user_source", [True, False])
def test_public_single_data_source_dispatch_only_uses_the_builders_own_app_user(
    api_client, data_fixture, own_user_source, token_header
):
    _, _, published, _, data_source = _builder(data_fixture)
    token = _admin_token(_user_source(data_fixture, published, own_user_source))

    response = api_client.post(
        reverse(
            "api:builder:domains:public_dispatch",
            kwargs={"data_source_id": data_source.id},
        ),
        {},
        format="json",
        **_public_headers(data_fixture, token, token_header),
    )

    if own_user_source:
        assert response.status_code == 200, response.json()
        assert response.json() == {"Name": "Row 1"}
    elif token_header == "authorization":
        assert response.status_code == 401, response.json()
        assert response.json()["error"] == "PERMISSION_DENIED"
    else:
        assert response.status_code == 200, response.json()
        assert response.json() == {}


@pytest.mark.django_db
@pytest.mark.parametrize("own_user_source", [True, False])
def test_editor_dispatch_of_draft_page_only_uses_the_builders_own_app_user(
    api_client, data_fixture, own_user_source
):
    """The editor's "view as" user must be a user of the draft builder."""

    _, owner_token, draft, page, data_source = _builder(data_fixture, published=False)
    token = _admin_token(_user_source(data_fixture, draft, own_user_source))

    response = api_client.post(
        reverse("api:builder:data_source:dispatch-all", kwargs={"page_id": page.id}),
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {owner_token}",
        HTTP_USERSOURCEAUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200, response.json()
    result = response.json()[str(data_source.id)]
    if own_user_source:
        assert result["Name"] == "Row 1"
    else:
        # The user source of another builder isn't one the editor can use.
        assert result["_error"] == "ERROR_SERVICE_UNEXPECTED_DISPATCH_ERROR"
        assert "user_source_not_allowed" in result["detail"]
        assert "Row 1" not in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("own_user_source", [True, False])
def test_preview_dispatch_of_draft_page_only_uses_the_builders_own_app_user(
    api_client, data_fixture, own_user_source
):
    """
    The preview authenticates the editor with its session, and the app user it
    previews as with the token on the authorization header. A user of another
    builder is refused.
    """

    owner, _, draft, page, data_source = _builder(data_fixture, published=False)
    token = _admin_token(_user_source(data_fixture, draft, own_user_source))

    _authenticate_preview(api_client, draft, owner)
    response = api_client.post(
        reverse(
            "api:builder:preview:dispatch_data_sources",
            kwargs={"builder_id": draft.id, "page_id": page.id},
        ),
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    if own_user_source:
        assert response.status_code == 200, response.json()
        assert response.json() == {str(data_source.id): {"Name": "Row 1"}}
    else:
        assert response.status_code == 403, response.json()
        assert response.json()["error"] == "user_source_not_allowed"


def _create_row_action(data_fixture, owner, builder, page):
    """
    A create-row action that stores the id of the logged-in app user. Returns
    (workflow_action, element, read_user_ids).
    """

    integration = builder.integrations.first().specific
    table, fields, _ = data_fixture.build_table(
        user=owner,
        database=data_fixture.create_database_application(
            workspace=builder.get_workspace()
        ),
        columns=[("User id", "text")],
        rows=[],
    )
    service = data_fixture.create_local_baserow_upsert_row_service(
        integration=integration, table=table
    )
    service.field_mappings.create(field=fields[0], value="get('user.id')")
    element = data_fixture.create_builder_button_element(page=page)
    workflow_action = data_fixture.create_local_baserow_create_row_workflow_action(
        page=page, element=element, event=EventTypes.CLICK, service=service
    )

    def read_user_ids():
        return [
            getattr(row, f"field_{fields[0].id}")
            for row in table.get_model().objects.all()
        ]

    return workflow_action, element, read_user_ids


@pytest.mark.django_db
@pytest.mark.parametrize("token_header", TOKEN_HEADERS)
@pytest.mark.parametrize("own_user_source", [True, False])
def test_public_workflow_action_dispatch_only_uses_the_builders_own_app_user(
    api_client, data_fixture, own_user_source, token_header
):
    owner, _, published, page, _ = _builder(data_fixture)
    workflow_action, element, read_user_ids = _create_row_action(
        data_fixture, owner, published, page
    )
    token = _admin_token(_user_source(data_fixture, published, own_user_source))

    response = api_client.post(
        reverse("api:builder:workflow_action:dispatch", args=[workflow_action.id]),
        {"metadata": {"data_source": {"element": element.id}}},
        format="json",
        **_public_headers(data_fixture, token, token_header),
    )

    if token_header == "secondary_with_baserow_account":
        # A published builder doesn't authenticate its own users next to a
        # Baserow account: the app user can't be read when the action needs it.
        assert response.status_code == 400, response.json()
        assert response.json()["error"] == "ERROR_SERVICE_UNEXPECTED_DISPATCH_ERROR"
        assert "user_source_not_allowed" in response.json()["detail"]
        assert read_user_ids() == []
    elif own_user_source:
        assert response.status_code == 200, response.json()
        assert read_user_ids() == ["1"]
    elif token_header == "authorization":
        assert response.status_code == 401, response.json()
        assert response.json()["error"] == "PERMISSION_DENIED"
        assert read_user_ids() == []
    else:
        # Dispatched as an anonymous visitor: no user id is resolved.
        assert response.status_code == 200, response.json()
        assert read_user_ids() != ["1"]


@pytest.mark.django_db
@pytest.mark.parametrize("own_user_source", [True, False])
def test_preview_workflow_action_dispatch_only_uses_the_builders_own_app_user(
    api_client, data_fixture, own_user_source
):
    owner, _, draft, page, _ = _builder(data_fixture, published=False)
    workflow_action, element, read_user_ids = _create_row_action(
        data_fixture, owner, draft, page
    )
    token = _admin_token(_user_source(data_fixture, draft, own_user_source))

    _authenticate_preview(api_client, draft, owner)
    response = api_client.post(
        reverse(
            "api:builder:preview:dispatch_workflow_action",
            kwargs={"builder_id": draft.id, "workflow_action_id": workflow_action.id},
        ),
        {"metadata": {"data_source": {"element": element.id}}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    if own_user_source:
        assert response.status_code == 200, response.json()
        assert read_user_ids() == ["1"]
    else:
        # The app user can't be read when the action needs it.
        assert response.status_code == 400, response.json()
        assert response.json()["error"] == "ERROR_SERVICE_UNEXPECTED_DISPATCH_ERROR"
        assert "user_source_not_allowed" in response.json()["detail"]
        assert read_user_ids() == []


@pytest.mark.django_db
def test_editor_dispatch_with_unknown_user_source_user_still_serves_the_page(
    api_client, data_fixture
):
    owner, owner_token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=owner)
    page = data_fixture.create_builder_page(builder=builder)
    table, _, _ = data_fixture.build_table(
        user=owner,
        database=data_fixture.create_database_application(workspace=builder.workspace),
        columns=[("Name", "text")],
        rows=[["Row 1"]],
    )
    user_source, integration = data_fixture.create_user_table_and_role(
        owner, builder, "Admin"
    )
    data_source = data_fixture.create_builder_local_baserow_list_rows_data_source(
        page=page, integration=integration, table=table
    )
    # The editor's "view as" user no longer exists.
    token = _admin_token(user_source, user_id=99999)

    response = api_client.post(
        reverse("api:builder:data_source:dispatch-all", kwargs={"page_id": page.id}),
        {},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {owner_token}",
        HTTP_USERSOURCEAUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == 200, response.json()
    assert len(response.json()[str(data_source.id)]["results"]) == 1
