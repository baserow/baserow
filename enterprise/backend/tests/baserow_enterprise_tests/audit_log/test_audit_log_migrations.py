from django.db import connection
from django.utils import timezone

import pytest


@pytest.mark.once_per_day_in_ci
def test_audit_log_actor_migration_retries_after_column_addition(migrator):
    """An interrupted non-atomic migration can recreate its actor index on retry."""

    migrator.migrate([("baserow_enterprise", "0067_graph_element")])

    with connection.cursor() as cursor:
        cursor.execute(
            'ALTER TABLE "baserow_enterprise_auditlogentry" '
            "ADD COLUMN \"actor_type\" varchar(255) NOT NULL DEFAULT 'auth.User'"
        )
        cursor.execute(
            'ALTER TABLE "baserow_enterprise_auditlogexportjob" '
            "ADD COLUMN \"filter_actor_type\" varchar(255) DEFAULT 'auth.User'"
        )

    state = migrator.migrate([("baserow_enterprise", "0068_auditlogentry_agent")])
    AuditLogEntry = state.apps.get_model("baserow_enterprise", "AuditLogEntry")
    AuditLogExportJob = state.apps.get_model("baserow_enterprise", "AuditLogExportJob")

    assert AuditLogEntry._meta.get_field("actor_type").db_default is not None
    assert AuditLogExportJob._meta.get_field("filter_actor_type").db_default is not None


@pytest.mark.once_per_day_in_ci
def test_remove_secrets_from_audit_log(migrator):
    state = migrator.migrate(
        [("baserow_enterprise", "0083_microsoft_teams_write_message")]
    )
    AuditLogEntry = state.apps.get_model("baserow_enterprise", "AuditLogEntry")

    def create(action_type, params):
        return AuditLogEntry.objects.create(
            action_type=action_type,
            action_params=params,
            action_timestamp=timezone.now(),
        ).id

    airtable = create(
        "import_database_from_airtable",
        {"airtable_share_id": "shr", "session": "a", "session_signature": "b"},
    )
    oidc = {"type": "openid_connect", "client_id": "id"}
    user_source = create(
        "update_user_source",
        {
            "user_source_original_params": {
                "auth_providers": [{**oidc, "secret": "a"}]
            },
            "user_source_new_params": {"auth_providers": [{**oidc, "secret": "b"}]},
        },
    )
    renamed = create(
        "update_user_source",
        {
            "user_source_original_params": {"name": "a"},
            "user_source_new_params": {"name": "b"},
        },
    )
    without_params = create("update_user_source", None)
    other = create("other", {"session": "a", "secret": "b"})

    state = migrator.migrate(
        [("baserow_enterprise", "0084_remove_secrets_from_audit_log")]
    )

    AuditLogEntry = state.apps.get_model("baserow_enterprise", "AuditLogEntry")
    assert dict(AuditLogEntry.objects.values_list("id", "action_params")) == {
        airtable: {"airtable_share_id": "shr"},
        user_source: {
            "user_source_original_params": {"auth_providers": [oidc]},
            "user_source_new_params": {"auth_providers": [oidc]},
        },
        renamed: {
            "user_source_original_params": {"name": "a"},
            "user_source_new_params": {"name": "b"},
        },
        without_params: None,
        other: {"session": "a", "secret": "b"},
    }
