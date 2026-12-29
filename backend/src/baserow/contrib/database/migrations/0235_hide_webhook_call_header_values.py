from django.db import migrations, transaction

BATCH_SIZE = 1_000

# Headers that requests and Baserow add to every call. The others were set by users.
SENT_BY_BASEROW = [
    "user-agent",
    "accept-encoding",
    "accept",
    "connection",
    "content-length",
    "content-type",
    "x-baserow-event",
    "x-baserow-delivery",
]
HEADER_LINE = r"\r\n(?!(" + "|".join(SENT_BY_BASEROW) + r"):)([^:\r]+): [^\r]*"
HIDE_HEADER_VALUES = """
    UPDATE database_tablewebhookcall AS logged
    SET request = masked.headers || substr(logged.request, masked.body_start)
    FROM (
        SELECT
            id,
            strpos(request, %(end)s) AS body_start,
            left(request, strpos(request, %(end)s) - 1) AS logged_headers,
            regexp_replace(
                left(request, strpos(request, %(end)s) - 1),
                %(line)s,
                %(hidden)s,
                'gi'
            ) AS headers
        FROM database_tablewebhookcall
        WHERE id = ANY(%(ids)s) AND strpos(request, %(end)s) > 0
    ) AS masked
    WHERE logged.id = masked.id AND masked.headers <> masked.logged_headers
"""
INVALID_VALUE_ERROR = "The call wasn't made because the value of a header is invalid."


def hide_header_values(apps, schema_editor):
    """
    Calls logged by older releases show the values of the headers set by users, which
    can be credentials. Logs written since the previous release hide them already.
    """

    TableWebhookCall = apps.get_model("database", "TableWebhookCall")
    alias = schema_editor.connection.alias
    last_id = 0
    while ids := list(
        TableWebhookCall.objects.using(alias)
        .filter(id__gt=last_id, request__isnull=False)
        .order_by("id")
        .values_list("id", flat=True)[:BATCH_SIZE]
    ):
        with transaction.atomic(using=alias):
            schema_editor.connection.cursor().execute(
                HIDE_HEADER_VALUES,
                {
                    "end": "\r\n\r\n",
                    "line": HEADER_LINE,
                    "hidden": "\r\n\\1: [hidden]",
                    "ids": ids,
                },
            )
        last_id = ids[-1]


def hide_invalid_header_values(apps, schema_editor):
    """
    The error of a call that wasn't made because of an invalid header quotes its value.
    """

    apps.get_model("database", "TableWebhookCall").objects.using(
        schema_editor.connection.alias
    ).filter(error__contains="in header value: ").update(error=INVALID_VALUE_ERROR)


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("database", "0234_encrypt_stored_secrets"),
    ]

    operations = [
        migrations.RunPython(hide_header_values, migrations.RunPython.noop),
        migrations.RunPython(hide_invalid_header_values, migrations.RunPython.noop),
    ]
