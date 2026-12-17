import pytest
from rest_framework.status import HTTP_200_OK, HTTP_401_UNAUTHORIZED

from tests.baserow.contrib.dashboard.api.public.test_public_dashboard_views import (
    PASSWORD,
    create_shared_dashboard,
    get_public_access_token,
    protect_with_password,
    public_auth_url,
    public_info_url,
)

VIEWED_KEYS = [
    "dashboard_id",
    "widget_count",
    "widget_types",
    "is_password_protected",
    "application_id",
    "application_type",
    "workspace_id",
    "$process_person_profile",
]


@pytest.mark.django_db
def test_public_view_is_captured_without_a_person(
    api_client, data_fixture, posthog_events
):
    user = data_fixture.create_user()
    dashboard, _, _ = create_shared_dashboard(data_fixture, user, public=True)

    response = api_client.get(
        public_info_url(dashboard.slug),
        format="json",
        HTTP_USER_AGENT="Secret agent",
        HTTP_REFERER="https://secret.example.com",
    )

    assert response.status_code == HTTP_200_OK
    event = posthog_events.one("public_dashboard_viewed")
    event.assert_property_keys(VIEWED_KEYS)
    assert not event.has_person
    assert event.distinct_id == f"dashboard_{dashboard.id}"
    assert event.properties["dashboard_id"] == dashboard.id
    assert event.properties["application_type"] == "dashboard"
    assert event.properties["workspace_id"] == dashboard.workspace_id
    assert event.properties["widget_count"] == 1
    assert event.properties["widget_types"] == ["summary"]
    assert event.properties["is_password_protected"] is False
    assert "secret" not in str(event).lower()
    assert dashboard.slug not in str(event)


@pytest.mark.django_db
def test_head_and_configuration_refresh_do_not_count_as_views(
    api_client, data_fixture, posthog_events
):
    user = data_fixture.create_user()
    dashboard, _, _ = create_shared_dashboard(data_fixture, user, public=True)
    url = public_info_url(dashboard.slug)

    assert api_client.head(url).status_code == HTTP_200_OK
    response = api_client.get(url, {"refresh": "true"})
    assert response.status_code == HTTP_200_OK
    assert len(response.json()["widgets"]) == 1
    assert posthog_events.named("public_dashboard_viewed") == []


@pytest.mark.django_db
def test_a_member_opening_a_public_dashboard_is_captured_without_a_person(
    api_client, data_fixture, posthog_events
):
    user, token = data_fixture.create_user_and_token()
    dashboard, _, _ = create_shared_dashboard(data_fixture, user, public=True)

    api_client.get(
        public_info_url(dashboard.slug),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    event = posthog_events.one("public_dashboard_viewed")
    assert not event.has_person
    assert user.email not in str(event)


@pytest.mark.django_db
def test_a_member_previewing_a_private_dashboard_is_not_a_public_view(
    api_client, data_fixture, posthog_events
):
    user, token = data_fixture.create_user_and_token()
    dashboard, _, _ = create_shared_dashboard(data_fixture, user, public=False)

    response = api_client.get(
        public_info_url(dashboard.slug),
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert posthog_events.named("public_dashboard_viewed") == []


@pytest.mark.django_db
def test_wrong_password_on_a_private_dashboard_is_not_a_public_auth_failure(
    api_client, data_fixture, posthog_events
):
    user, token = data_fixture.create_user_and_token()
    dashboard, _, _ = create_shared_dashboard(data_fixture, user, public=False)
    protect_with_password(dashboard)

    response = api_client.post(
        public_auth_url(dashboard.slug),
        {"password": "wrong-password"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert posthog_events.named("public_dashboard_auth_failed") == []


@pytest.mark.django_db
def test_password_protected_views_and_failed_logins(
    api_client, data_fixture, posthog_events
):
    user = data_fixture.create_user()
    dashboard, _, _ = create_shared_dashboard(data_fixture, user, public=True)
    protect_with_password(dashboard)

    # Asked for the password: not a view yet.
    response = api_client.get(public_info_url(dashboard.slug), format="json")
    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert posthog_events.named("public_dashboard_viewed") == []

    response = api_client.post(
        public_auth_url(dashboard.slug), {"password": "wrong-password"}, format="json"
    )
    assert response.status_code == HTTP_401_UNAUTHORIZED
    failed = posthog_events.one("public_dashboard_auth_failed")
    failed.assert_property_keys(
        [
            "dashboard_id",
            "application_id",
            "application_type",
            "workspace_id",
            "$process_person_profile",
        ]
    )
    assert not failed.has_person
    assert failed.distinct_id == f"dashboard_{dashboard.id}"
    assert "wrong-password" not in str(failed)

    access_token = get_public_access_token(api_client, dashboard.slug, PASSWORD)
    response = api_client.get(
        public_info_url(dashboard.slug),
        format="json",
        HTTP_BASEROW_DASHBOARD_AUTHORIZATION=f"JWT {access_token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    # The right password isn't a failure.
    assert len(posthog_events.named("public_dashboard_auth_failed")) == 1
    viewed = posthog_events.one("public_dashboard_viewed")
    assert viewed.properties["is_password_protected"] is True
