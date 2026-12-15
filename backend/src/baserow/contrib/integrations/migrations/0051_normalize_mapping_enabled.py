from django.db import migrations, models, transaction

BATCH_SIZE = 1_000


def normalize_nulls(apps, schema_editor):
    """Normalize legacy NULLs in bounded transactions; reruns skip completed rows."""
    model = apps.get_model("integrations", "LocalBaserowTableServiceFieldMapping")
    db_alias = schema_editor.connection.alias
    manager = model._base_manager.db_manager(db_alias)
    last_id = 0
    updated = 0
    while True:
        with transaction.atomic(using=db_alias):
            ids = list(
                manager.filter(pk__gt=last_id, enabled__isnull=True)
                .order_by("pk")
                .values_list("pk", flat=True)[:BATCH_SIZE]
            )
            if not ids:
                break
            updated += manager.filter(pk__in=ids, enabled__isnull=True).update(
                enabled=False
            )
        last_id = ids[-1]
        print(f"\rNormalized {updated} integrations enabled values", end="", flush=True)
    print()


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("integrations", "0050_googlegmailsendemailservice_googleintegration")]
    operations = [
        migrations.RunPython(normalize_nulls, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(
            # 3.0 API/import writers can still send explicit NULL during rollout.
            # TODO ZDM: reconcile NULLs again and enforce physical NOT NULL after
            # this release has retired those writers. New inputs normalize NULL.
            state_operations=[
                migrations.AlterField(
                    model_name="localbaserowtableservicefieldmapping",
                    name="enabled",
                    field=models.BooleanField(default=True, help_text="Indicates if the field mapping is enabled. If it is disabled, we will not use the `value` when creating and updating rows."),
                ),
            ],
        ),
        migrations.SeparateDatabaseAndState(
            # 3.0 ORM queries still select this physical column. New writers omit
            # it, so retain it with a default; follow-up #7205 drops it later.
            database_operations=[
                migrations.AlterField(
                    model_name="localbaserowtableservicefilter",
                    name="value_is_formula",
                    field=models.BooleanField(
                        default=False,
                        db_default=False,
                        help_text="Indicates whether the value is a formula or not.",
                    ),
                ),
            ],
            state_operations=[
                migrations.RemoveField(
                    model_name="localbaserowtableservicefilter",
                    name="value_is_formula",
                ),
            ],
        ),
    ]
