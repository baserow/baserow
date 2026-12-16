from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse

import pytest

from baserow_enterprise.api.assistant import views as assistant_views


@pytest.fixture
def editor(enterprise_data_fixture, api_client):
    user, token = enterprise_data_fixture.create_user_and_token()
    table = enterprise_data_fixture.create_database_table(user=user)
    field = enterprise_data_fixture.create_text_field(
        table=table, name="Title", primary=True
    )
    view = enterprise_data_fixture.create_grid_view(table=table)

    def post(
        action,
        *,
        prompt="Please make this change",
        **parameters,
    ):
        return api_client.post(
            reverse("assistant:actions"),
            {
                "action": action,
                "prompt": prompt,
                "parameters": parameters,
            },
            format="json",
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    with (
        override_settings(DEBUG=True),
        patch.object(assistant_views, "resolve_assistant_model"),
        patch.object(assistant_views, "check_lm_ready_or_raise"),
    ):
        yield table, field, view, post
