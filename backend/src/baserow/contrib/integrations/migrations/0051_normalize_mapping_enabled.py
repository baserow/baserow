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
        # Block new NULL writes before the backfill. These short DDL operations
        # are retry-safe even if a later non-atomic batch fails before recording
        # this migration. Recreating our own temporary guard also handles a retry
        # after SET NOT NULL has already committed.
        migrations.RunSQL(
            [
                'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" DROP CONSTRAINT IF EXISTS "integrations_enabled_not_null"',
                'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" ADD CONSTRAINT "integrations_enabled_not_null" CHECK ("enabled" IS NOT NULL) NOT VALID',
            ],
            'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" DROP CONSTRAINT IF EXISTS "integrations_enabled_not_null"',
        ),
        migrations.RunPython(normalize_nulls, migrations.RunPython.noop),
        # Validate without holding ACCESS EXCLUSIVE for the table scan. The
        # validated check lets PostgreSQL set NOT NULL without another scan.
        migrations.RunSQL(
            'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" VALIDATE CONSTRAINT "integrations_enabled_not_null"',
            migrations.RunSQL.noop,
        ),
        migrations.AlterField(
            model_name="localbaserowtableservicefieldmapping",
            name="enabled",
            field=models.BooleanField(default=True, help_text="Indicates if the field mapping is enabled. If it is disabled, we will not use the `value` when creating and updating rows."),
        ),
        migrations.RunSQL(
            'ALTER TABLE "integrations_localbaserowtableservicefieldmapping" DROP CONSTRAINT IF EXISTS "integrations_enabled_not_null"',
            migrations.RunSQL.noop,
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
