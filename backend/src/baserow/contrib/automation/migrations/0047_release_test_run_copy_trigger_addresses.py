import secrets
import uuid

from django.db import migrations

BATCH_SIZE = 1000
TEST_RUN_COPY_STATE = "test_clone"


def _in_test_run_copy(model):
    return model.objects.filter(
        automation_workflow_node__workflow__state=TEST_RUN_COPY_STATE
    )


def release_test_run_copy_trigger_addresses(apps, schema_editor):
    """
    A test run's copy of a workflow used to keep the webhook uid and inbound
    email token of the draft and was made public. Being the newest public
    service with that address, it then received the real requests in place of
    the published version, which ignored them. Gives every such copy its own
    private address and unschedules its periodic triggers.
    """

    http_trigger_model = apps.get_model("integrations", "CoreHTTPTriggerService")
    email_trigger_model = apps.get_model(
        "integrations", "CoreInboundEmailTriggerService"
    )
    periodic_model = apps.get_model("integrations", "CorePeriodicService")

    services = []
    for service in _in_test_run_copy(http_trigger_model).only("id").iterator():
        service.uid = uuid.uuid4()
        service.is_public = False
        services.append(service)
    http_trigger_model.objects.bulk_update(
        services, ["uid", "is_public"], batch_size=BATCH_SIZE
    )

    services = []
    for service in _in_test_run_copy(email_trigger_model).only("id").iterator():
        service.token = secrets.token_hex(16)
        service.is_public = False
        services.append(service)
    email_trigger_model.objects.bulk_update(
        services, ["token", "is_public"], batch_size=BATCH_SIZE
    )

    _in_test_run_copy(periodic_model).filter(next_run_at__isnull=False).update(
        next_run_at=None
    )


class Migration(migrations.Migration):
    dependencies = [
        ("automation", "0046_node_history_read_table_ids"),
        ("integrations", "0046_mcpserverintegration_enabled"),
    ]

    operations = [
        migrations.RunPython(
            release_test_run_copy_trigger_addresses,
            migrations.RunPython.noop,
        ),
    ]
