"""
Turns the Slack write message service into a proxy model whose settings live in
the `config` column of `Service`. The Slack bot integration keeps its table.

The settings are copied there, and the old table is kept until a later release
drops it (TODO ZDM: remove the `LegacySlackWriteMessageService` model, which drops
its table, and drop the `baserow_reject_retired_table_write` function, in the next
version). Meanwhile:

- Its rows are deleted with the base row (`ON DELETE CASCADE`), because the new
  code deletes the base row only.
- Writing it raises: the previous version, still running during the rollout,
  fails on a Slack action instead of saving settings the new version never reads.
  Its content is then frozen at the copy, so dropping it loses nothing.

The migration isn't atomic, so nothing stays locked for its whole run: each schema
change commits in a short transaction that gives up and retries when it waits too
long for a lock, then the settings are copied in batches. The table rejects writes
before the copy starts, so no write of the previous version can land after it.
"""

import json
import logging
import time

import django.db.models.deletion
from django.db import OperationalError, migrations, models, transaction

logger = logging.getLogger(__name__)

BATCH_SIZE = 1000
LOCK_TIMEOUT = "2s"
ATTEMPTS = 10


def _formula_to_minified(value):
    """
    Converts a value stored in a `FormulaField` text column to the minified form
    stored in a config, the way `FormulaField` reads a text column.

    :param value: The stored value: None, a serialized formula context or a
        legacy raw formula string.
    :return: The minified formula, e.g. `{"f": "...", "m": "simple", "v": "0.1"}`.
    """

    if value is None:
        return {"f": "", "m": "simple", "v": "0.1"}
    if value.startswith("{") and value.endswith("}"):
        try:
            context = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            context = None
        if isinstance(context, dict) and "f" in context:
            return {**context, "f": context["f"] or ""}
    return {"f": value, "m": "simple", "v": "0.1"}


# The kept table and the column pointing to its base row.
TABLE = "integrations_slackwritemessageservice"
COLUMN = "service_ptr_id"
BASE_TABLE = "core_service"


def _copy_settings(schema_editor):
    """
    Merges each row's settings into the `config` of its base row, in batches of
    ids that each commit.
    """

    connection = schema_editor.connection
    last_id = 0
    copied = 0
    while True:
        with transaction.atomic(using=connection.alias), connection.cursor() as cursor:
            cursor.execute(
                f"SELECT {COLUMN}, channel, text FROM {TABLE} "  # noqa: S608
                f"WHERE {COLUMN} > %s ORDER BY {COLUMN} LIMIT %s",
                [last_id, BATCH_SIZE],
            )
            rows = cursor.fetchall()
            if not rows:
                break
            cursor.executemany(
                f"UPDATE {BASE_TABLE} SET config = config || %s::jsonb "  # noqa: S608
                "WHERE id = %s",
                [
                    (
                        json.dumps(
                            {
                                "channel": channel or "",
                                "text": _formula_to_minified(text),
                            }
                        ),
                        row_id,
                    )
                    for row_id, channel, text in rows
                ],
            )
        last_id = rows[-1][0]
        copied += len(rows)
    logger.info("Copied the settings of %s Slack services into their config.", copied)


def _refill_table(apps, schema_editor):
    """
    Writes the settings of the Slack services back to the kept table, including
    the services created since the forward migration, and removes them from their
    config, in batches of ids that each commit.

    A new service can have no explicit settings. It is skipped on a retry only if
    its kept row already exists, so restored settings are never overwritten with
    defaults.
    """

    content_type = (
        apps.get_model("contenttypes", "ContentType")
        .objects.filter(app_label="integrations", model="slackwritemessageservice")
        .first()
    )
    if not content_type:
        return
    connection = schema_editor.connection
    last_id = 0
    while True:
        with transaction.atomic(using=connection.alias), connection.cursor() as cursor:
            cursor.execute(
                f"SELECT base.id FROM {BASE_TABLE} base "  # noqa: S608
                f"LEFT JOIN {TABLE} kept ON kept.{COLUMN} = base.id "
                "WHERE base.content_type_id = %s AND base.id > %s "
                "AND (base.config ? 'channel' OR base.config ? 'text' "
                f"OR kept.{COLUMN} IS NULL) "
                "ORDER BY base.id LIMIT %s",
                [content_type.id, last_id, BATCH_SIZE],
            )
            ids = [row[0] for row in cursor.fetchall()]
            if not ids:
                break
            cursor.execute(
                f"INSERT INTO {TABLE} ({COLUMN}, channel, text) "  # noqa: S608
                "SELECT id, COALESCE(config->>'channel', ''), config->>'text' "
                f"FROM {BASE_TABLE} WHERE id = ANY(%s) "
                f"ON CONFLICT ({COLUMN}) DO UPDATE "
                "SET channel = EXCLUDED.channel, text = EXCLUDED.text",
                [ids],
            )
            cursor.execute(
                f"UPDATE {BASE_TABLE} SET config = config - 'channel' - 'text' "  # noqa: S608
                "WHERE id = ANY(%s)",
                [ids],
            )
        last_id = ids[-1]


REJECT_WRITE_FUNCTION = """
CREATE OR REPLACE FUNCTION baserow_reject_retired_table_write() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'The table % is retired: its rows are stored in their base row.',
        TG_TABLE_NAME;
END;
$$ LANGUAGE plpgsql;
"""


def _set_base_foreign_key(cursor, table, column, base_table, on_delete):
    """
    Recreates the foreign key from a kept table to its base table with the given
    `ON DELETE` action. It is added `NOT VALID`, which doesn't read the table while
    holding the lock, so `_validate_base_foreign_key` has to validate it after.
    """

    cursor.execute(
        "SELECT conname FROM pg_constraint WHERE contype = 'f' "
        "AND conrelid = %s::regclass AND confrelid = %s::regclass",
        [table, base_table],
    )
    for (name,) in cursor.fetchall():
        cursor.execute(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"')
    cursor.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_base_fk "
        f"FOREIGN KEY ({column}) REFERENCES {base_table} (id) "
        f"{on_delete} DEFERRABLE INITIALLY DEFERRED NOT VALID"
    )


def _validate_base_foreign_key(cursor, table, column):
    """
    Checks the existing rows against the foreign key added by
    `_set_base_foreign_key`, with a lock that lets both tables be written.
    """

    cursor.execute(
        f"ALTER TABLE {table} VALIDATE CONSTRAINT {table}_{column}_base_fk"
    )


def _in_short_transaction(connection, step):
    """
    Runs a schema change in a transaction of its own that waits at most
    `LOCK_TIMEOUT` for its locks, retrying when it times out or when PostgreSQL
    picks it to break a deadlock, instead of making the previous version's
    queries wait behind it.
    """

    for attempt in range(1, ATTEMPTS + 1):
        try:
            with (
                transaction.atomic(using=connection.alias),
                connection.cursor() as cursor,
            ):
                cursor.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
                step(cursor)
            return
        except OperationalError:
            if attempt == ATTEMPTS:
                raise
            time.sleep(attempt)


def _retire_table(connection):
    _in_short_transaction(connection, lambda c: c.execute(REJECT_WRITE_FUNCTION))
    _in_short_transaction(
        connection,
        lambda c: _set_base_foreign_key(
            c, TABLE, COLUMN, BASE_TABLE, "ON DELETE CASCADE"
        ),
    )
    _in_short_transaction(
        connection, lambda c: _validate_base_foreign_key(c, TABLE, COLUMN)
    )
    # Committed before the copy: from here on the table can't change. Taking the
    # trigger's lock waits for the writes in progress, which the copy sees.
    # We accept that during the rollout overlap (up to three minutes), old
    # workers still read these frozen settings. If the new backend changes the
    # channel, an old worker can send row data to the previous channel.
    _in_short_transaction(
        connection,
        lambda c: c.execute(
            f"DROP TRIGGER IF EXISTS {TABLE}_retired ON {TABLE}; "
            f"CREATE TRIGGER {TABLE}_retired BEFORE INSERT OR UPDATE ON {TABLE} "
            "FOR EACH ROW EXECUTE FUNCTION baserow_reject_retired_table_write()"
        ),
    )


def _restore_table(connection):
    _in_short_transaction(
        connection,
        lambda c: (
            c.execute(f"DROP TRIGGER IF EXISTS {TABLE}_retired ON {TABLE}"),
            _set_base_foreign_key(c, TABLE, COLUMN, BASE_TABLE, ""),
        ),
    )
    _in_short_transaction(
        connection, lambda c: _validate_base_foreign_key(c, TABLE, COLUMN)
    )
    _in_short_transaction(
        connection,
        lambda c: c.execute(
            "DROP FUNCTION IF EXISTS baserow_reject_retired_table_write()"
        ),
    )


def forward(apps, schema_editor):
    _retire_table(schema_editor.connection)
    _copy_settings(schema_editor)


def reverse(apps, schema_editor):
    _restore_table(schema_editor.connection)
    _refill_table(apps, schema_editor)


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('core', '0149_service_config'),
        ('integrations', '0051_microsoftintegration_client_id_and_more'),
    ]

    operations = [
        migrations.RunPython(forward, reverse),
        # The table is kept, as a legacy model the next version deletes.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.DeleteModel(
                    name='SlackWriteMessageService',
                ),
                migrations.CreateModel(
                    name='LegacySlackWriteMessageService',
                    fields=[
                        ('service_ptr', models.OneToOneField(on_delete=django.db.models.deletion.DO_NOTHING, primary_key=True, related_name='+', serialize=False, to='core.service')),
                        ('channel', models.CharField(max_length=80)),
                        ('text', models.TextField(blank=True, null=True)),
                    ],
                    options={
                        'db_table': 'integrations_slackwritemessageservice',
                    },
                ),
            ],
            database_operations=[],
        ),
        migrations.CreateModel(
            name='SlackWriteMessageService',
            fields=[
            ],
            options={
                'proxy': True,
                'indexes': [],
                'constraints': [],
            },
            bases=('core.service',),
        ),
    ]
