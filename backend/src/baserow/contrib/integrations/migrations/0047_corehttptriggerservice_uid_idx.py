from django.db import migrations, models

from baserow.core.migration_utils import RetryableAddIndexConcurrently


class Migration(migrations.Migration):
    # `CREATE INDEX CONCURRENTLY` cannot run inside a transaction. Every trigger
    # created, published or test-run writes a row to this table, so a plain
    # `CREATE INDEX` would block those writes while the index builds.
    atomic = False

    dependencies = [
        ("integrations", "0046_mcpserverintegration_enabled"),
    ]

    operations = [
        RetryableAddIndexConcurrently(
            model_name="corehttptriggerservice",
            index=models.Index(fields=["uid"], name="integ_http_trigger_uid_idx"),
        ),
    ]
