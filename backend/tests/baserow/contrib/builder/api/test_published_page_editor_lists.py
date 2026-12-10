"""
The editor list endpoints of a page (elements, data sources and workflow
actions) only serve pages of a draft builder, to its editors. The pages of a
published builder are served by the public list endpoints.
"""

from django.urls import reverse

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_401_UNAUTHORIZED

from baserow.contrib.integrations.core.models import (
    CoreHTTPDataSourceService,
    CoreHTTPRequestService,
)

# Values configured in the editor, which only the editor lists return.
DATA_SOURCE_VALUES = ["DATA-SOURCE-HEADER", "DATA-SOURCE-SAMPLE"]
ACTION_VALUES = ["ACTION-HEADER"]
EDITOR_VALUES = DATA_SOURCE_VALUES + ACTION_VALUES

EDITOR_LISTS = {
    "elements": "api:builder:element:list",
    "data_sources": "api:builder:data_source:list",
    "workflow_actions": "api:builder:workflow_action:list",
}
PUBLIC_LISTS = {
    "elements": "api:builder:domains:list_elements",
    "data_sources": "api:builder:domains:list_data_sources",
    "workflow_actions": "api:builder:domains:list_workflow_actions",
}
# The values each editor list returns for a page of the draft builder.
EDITOR_LIST_VALUES = {
    "elements": [],
    "data_sources": DATA_SOURCE_VALUES,
    "workflow_actions": ACTION_VALUES,
}

# anonymous: no token. baserow_account: any account of the instance.
# editor: the account editing the draft builder. app_user: a user of one of the
# builder's own user sources.
ACTORS = ["anonymous", "baserow_account", "editor", "app_user"]


def _fill_page(data_fixture, page):
    data_fixture.create_builder_heading_element(page=page, value="'Welcome'")

    data_source = data_fixture.create_builder_data_source(
        page=page,
        service=data_fixture.create_service(
            CoreHTTPDataSourceService, url="'https://api.example.com/items'"
        ),
    )
    service = data_source.service
    service.headers.create(key="Authorization", value=f"'{DATA_SOURCE_VALUES[0]}'")
    service.sample_data = {"data": [{"value": DATA_SOURCE_VALUES[1]}]}
    service.save()

    button = data_fixture.create_builder_button_element(page=page)
    action_service = data_fixture.create_service(
        CoreHTTPRequestService, url="'https://api.example.com/hook'"
    )
    action_service.headers.create(key="X-Api-Key", value=f"'{ACTION_VALUES[0]}'")
    data_fixture.create_core_http_request_workflow_action(
        page=page, element=button, service=action_service
    )


def _app_user_token(data_fixture, owner, builder):
    user_source, _ = data_fixture.create_user_table_and_role(owner, builder, "Admin")
    row = user_source.table.get_model().objects.first()
    app_user = data_fixture.create_user_source_user(
        user_source=user_source, user_id=row.id, role="Admin"
    )
    return str(app_user.get_refresh_token().access_token)


@pytest.fixture
def app(data_fixture):
    owner, owner_token = data_fixture.create_user_and_token()
    draft = data_fixture.create_builder_application(user=owner)
    published = data_fixture.create_builder_application(workspace=None)
    data_fixture.create_builder_custom_domain(builder=draft, published_to=published)

    draft_page = data_fixture.create_builder_page(builder=draft, path="/")
    published_page = data_fixture.create_builder_page(builder=published, path="/")
    _fill_page(data_fixture, draft_page)
    _fill_page(data_fixture, published_page)

    return {
        "draft": {
            "page": draft_page,
            "app_user_token": _app_user_token(data_fixture, owner, draft),
        },
        "published": {
            "page": published_page,
            "app_user_token": _app_user_token(data_fixture, owner, published),
        },
        "owner_token": owner_token,
    }


def _actor_headers(data_fixture, app, state, actor):
    if actor == "anonymous":
        return {}
    if actor == "baserow_account":
        _, token = data_fixture.create_user_and_token()
    elif actor == "editor":
        token = app["owner_token"]
    else:
        token = app[state]["app_user_token"]
    return {"HTTP_AUTHORIZATION": f"JWT {token}"}


def _get(api_client, data_fixture, app, lists, endpoint, state, actor):
    return api_client.get(
        reverse(lists[endpoint], kwargs={"page_id": app[state]["page"].id}),
        **_actor_headers(data_fixture, app, state, actor),
    )


def _editor_values_in(response):
    body = response.content.decode()
    return [value for value in EDITOR_VALUES if value in body]


@pytest.mark.django_db
@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("endpoint", EDITOR_LISTS)
def test_editor_lists_of_published_page_are_refused(
    api_client, data_fixture, app, actor, endpoint
):
    response = _get(
        api_client, data_fixture, app, EDITOR_LISTS, endpoint, "published", actor
    )

    assert response.status_code == HTTP_401_UNAUTHORIZED, response.json()
    assert _editor_values_in(response) == []


@pytest.mark.django_db
@pytest.mark.parametrize("actor", ["anonymous", "baserow_account", "editor"])
@pytest.mark.parametrize("endpoint", EDITOR_LISTS)
def test_editor_lists_of_published_page_refuse_with_permission_denied(
    api_client, data_fixture, app, actor, endpoint
):
    """The refusal is the published page's, not a missing or invalid token's."""

    response = _get(
        api_client, data_fixture, app, EDITOR_LISTS, endpoint, "published", actor
    )

    assert response.status_code == HTTP_401_UNAUTHORIZED, response.json()
    assert response.json()["error"] == "PERMISSION_DENIED"


@pytest.mark.django_db
@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("endpoint", PUBLIC_LISTS)
def test_public_lists_of_published_page_are_served(
    api_client, data_fixture, app, actor, endpoint
):
    response = _get(
        api_client, data_fixture, app, PUBLIC_LISTS, endpoint, "published", actor
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert len(response.json()) > 0
    assert _editor_values_in(response) == []


@pytest.mark.django_db
@pytest.mark.parametrize("actor", ["anonymous", "baserow_account", "app_user"])
@pytest.mark.parametrize("endpoint", EDITOR_LISTS)
def test_editor_lists_of_draft_page_refuse_everyone_but_its_editors(
    api_client, data_fixture, app, actor, endpoint
):
    response = _get(
        api_client, data_fixture, app, EDITOR_LISTS, endpoint, "draft", actor
    )

    assert response.status_code == HTTP_401_UNAUTHORIZED, response.json()
    assert _editor_values_in(response) == []


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint", EDITOR_LISTS)
def test_editor_lists_of_draft_page_serve_the_editor(
    api_client, data_fixture, app, endpoint
):
    """
    The editor gets the full configuration, so the values the other tests look
    for are really in what these lists return.
    """

    response = _get(
        api_client, data_fixture, app, EDITOR_LISTS, endpoint, "draft", "editor"
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert len(response.json()) > 0
    assert _editor_values_in(response) == EDITOR_LIST_VALUES[endpoint]


@pytest.mark.django_db
@pytest.mark.parametrize("actor", ACTORS)
@pytest.mark.parametrize("endpoint", PUBLIC_LISTS)
def test_public_lists_of_draft_page_are_refused(
    api_client, data_fixture, app, actor, endpoint
):
    """A draft page is only served by the editor lists and the preview."""

    response = _get(
        api_client, data_fixture, app, PUBLIC_LISTS, endpoint, "draft", actor
    )

    assert response.status_code == HTTP_401_UNAUTHORIZED, response.json()
    assert _editor_values_in(response) == []
