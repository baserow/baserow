from django.db import migrations

BATCH_SIZE = 500


def clean_airtable_import(params):
    params.pop("session", None)
    params.pop("session_signature", None)


def clean_user_source_update(params):
    for values in ("user_source_original_params", "user_source_new_params"):
        for auth_provider in params.get(values, {}).get("auth_providers", []):
            auth_provider.pop("secret", None)


CLEANERS = {
    "import_database_from_airtable": clean_airtable_import,
    "update_user_source": clean_user_source_update,
}


def forward(apps, schema_editor):
    AuditLogEntry = apps.get_model("baserow_enterprise", "AuditLogEntry")
    entries = AuditLogEntry.objects.using(schema_editor.connection.alias)

    queryset = (
        entries.filter(action_type__in=CLEANERS, action_params__isnull=False)
        .only("action_type", "action_params")
        .order_by("id")
    )
    batch = []
    for entry in queryset.iterator(chunk_size=BATCH_SIZE):
        CLEANERS[entry.action_type](entry.action_params)
        batch.append(entry)
        if len(batch) == BATCH_SIZE:
            entries.bulk_update(batch, ["action_params"])
            batch = []
    entries.bulk_update(batch, ["action_params"])


class Migration(migrations.Migration):
    dependencies = [
        ("baserow_enterprise", "0083_microsoft_teams_write_message"),
    ]

    operations = [
        migrations.RunPython(forward, migrations.RunPython.noop),
    ]
