import secrets
import uuid

from django.db import migrations, transaction

BATCH_SIZE = 1000
TEST_RUN_COPY_STATE = "test_clone"


def _in_test_run_copy(model, db_alias):
    return model.objects.using(db_alias).filter(
        automation_workflow_node__workflow__state=TEST_RUN_COPY_STATE,
        is_public=True,
    )


def release_test_run_copy_trigger_addresses(apps, schema_editor):
    """
    A test run's copy of a workflow used to keep the webhook uid and inbound
    email token of the draft and was made public. Being the newest public
    service with that address, it then received the real requests in place of
    the published version, which ignored them. Gives every such copy its own
    private address.
    """

    db_alias = schema_editor.connection.alias
    http_trigger_model = apps.get_model("integrations", "CoreHTTPTriggerService")
    email_trigger_model = apps.get_model(
        "integrations", "CoreInboundEmailTriggerService"
    )

    _release_addresses(http_trigger_model, db_alias, "uid", uuid.uuid4)
    _release_addresses(
        email_trigger_model, db_alias, "token", lambda: secrets.token_hex(16)
    )


def _release_addresses(model, db_alias, address_field, generate_address):
    """Repair bounded batches; committed private services are skipped on retry."""

    last_pk = 0
    repaired = 0
    while True:
        with transaction.atomic(using=db_alias):
            services = list(
                _in_test_run_copy(model, db_alias)
                .filter(pk__gt=last_pk)
                .order_by("pk")
                .select_for_update()
                .only("id", address_field, "is_public")[:BATCH_SIZE]
            )
            if not services:
                break
            for service in services:
                setattr(service, address_field, generate_address())
                service.is_public = False
            model.objects.using(db_alias).bulk_update(
                services, [address_field, "is_public"], batch_size=BATCH_SIZE
            )
            last_pk = services[-1].pk
        repaired += len(services)
        print(f"  Repaired {repaired} {model._meta.object_name} test triggers", flush=True)


class Migration(migrations.Migration):
    # Each batch commits independently so an interrupted upgrade can resume.
    atomic = False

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
