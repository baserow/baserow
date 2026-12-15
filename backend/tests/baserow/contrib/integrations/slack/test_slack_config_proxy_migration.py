import importlib

from django.db import InternalError, connection, transaction

import pytest


def _application(state):
    content_type_model = state.apps.get_model("contenttypes", "ContentType")
    workspace = state.apps.get_model("core", "Workspace").objects.create(name="W")
    application_model = state.apps.get_model("core", "Application")
    return application_model.objects.create(
        order=1,
        name="Application",
        workspace=workspace,
        content_type=content_type_model.objects.get_for_model(application_model),
    )


@pytest.mark.once_per_day_in_ci
def test_slack_settings_move_to_the_config_and_back(migrator, monkeypatch):
    # One row per batch, so the copy and the refill go through several.
    monkeypatch.setattr(
        importlib.import_module(
            "baserow.contrib.integrations.migrations.0052_slack_config_proxy"
        ),
        "BATCH_SIZE",
        1,
    )

    old_state = migrator.migrate(
        [
            ("integrations", "0051_microsoftintegration_client_id_and_more"),
            ("core", "0149_service_config"),
        ]
    )
    content_type_model = old_state.apps.get_model("contenttypes", "ContentType")
    old_bot_model = old_state.apps.get_model("integrations", "SlackBotIntegration")
    old_service_model = old_state.apps.get_model(
        "integrations", "SlackWriteMessageService"
    )
    application = _application(old_state)
    bot = old_bot_model.objects.create(
        application=application,
        name="Bot",
        token="xoxb-1",
        content_type=content_type_model.objects.get_for_model(old_bot_model),
    )
    service_content_type = content_type_model.objects.get_for_model(old_service_model)
    serialized = old_service_model.objects.create(
        integration=bot,
        channel="general",
        # Stored by the field as `{"f": "'hi'", "m": "advanced", "v": "0.1"}`.
        text={"formula": "'hi'", "mode": "advanced", "version": "0.1"},
        content_type=service_content_type,
    )
    legacy = old_service_model.objects.create(
        channel="random", text="get('a')", content_type=service_content_type
    )
    existing = old_service_model.objects.create(
        channel="keep", content_type=service_content_type
    )

    new_state = migrator.migrate([("integrations", "0052_slack_config_proxy")])
    service_model = new_state.apps.get_model("core", "Service")
    assert service_model.objects.get(id=serialized.id).config == {
        "channel": "general",
        "text": {"f": "'hi'", "m": "advanced", "v": "0.1"},
    }
    assert service_model.objects.get(id=legacy.id).config == {
        "channel": "random",
        "text": {"f": "get('a')", "m": "simple", "v": "0.1"},
    }
    # The rows keep their content type, which now names the proxy model.
    assert (
        service_model.objects.get(id=legacy.id).content_type_id
        == service_content_type.id
    )

    # The old table is kept for the next version to drop. A write by the
    # previous version, still running during the rollout, fails instead of
    # being lost, and deleting the base row deletes its row.
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT channel FROM integrations_slackwritemessageservice "
            "WHERE service_ptr_id = %s",
            [serialized.id],
        )
        assert cursor.fetchone() == ("general",)
        with pytest.raises(InternalError, match="retired"), transaction.atomic():
            cursor.execute(
                "UPDATE integrations_slackwritemessageservice SET channel = 'x' "
                "WHERE service_ptr_id = %s",
                [serialized.id],
            )
    service_model.objects.filter(id=legacy.id).delete()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM integrations_slackwritemessageservice "
            "WHERE service_ptr_id = %s",
            [legacy.id],
        )
        assert cursor.fetchone() == (0,)

    # A service created by the new version gets a row back when reverting.
    created = service_model.objects.create(
        integration_id=bot.id,
        content_type_id=service_content_type.id,
        config={"channel": "new", "text": {"f": "'x'", "m": "simple", "v": "0.1"}},
    )
    unconfigured = service_model.objects.create(
        content_type_id=service_content_type.id, config={}
    )
    # Simulate a completed batch on a previous rollback attempt.
    service_model.objects.filter(id=existing.id).update(config={})
    service_model.objects.filter(id=serialized.id).update(
        config={"channel": "edited", "text": {"f": "'hi'", "m": "advanced", "v": "0.1"}}
    )

    reverted_state = migrator.migrate(
        [("integrations", "0051_microsoftintegration_client_id_and_more")]
    )
    reverted_service_model = reverted_state.apps.get_model(
        "integrations", "SlackWriteMessageService"
    )
    reverted = reverted_service_model.objects.get(id=serialized.id)
    assert reverted.channel == "edited"
    assert reverted.text["formula"] == "'hi'"
    assert reverted.text["mode"] == "advanced"
    reverted_bot_model = reverted_state.apps.get_model(
        "integrations", "SlackBotIntegration"
    )
    assert reverted_bot_model.objects.get(id=bot.id).token == "xoxb-1"
    assert reverted_service_model.objects.get(id=created.id).channel == "new"
    restored = reverted_service_model.objects.get(id=unconfigured.id)
    assert restored.channel == ""
    assert restored.text["formula"] == ""
    assert reverted_service_model.objects.get(id=existing.id).channel == "keep"
    # The table accepts writes again.
    reverted_service_model.objects.filter(id=created.id).update(channel="ok")
