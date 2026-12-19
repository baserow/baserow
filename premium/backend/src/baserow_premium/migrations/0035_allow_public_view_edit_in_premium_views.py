from importlib import import_module

from django.db import migrations

allow_fields_shown_in_public_views = import_module(
    "baserow.contrib.database.migrations."
    "0234_formvieweditrowfield_allow_public_view_edit"
).allow_fields_shown_in_public_views


def forward(apps, schema_editor):
    allow_fields_shown_in_public_views(
        apps,
        [
            ("baserow_premium", "KanbanViewFieldOptions", "kanban_view"),
            ("baserow_premium", "CalendarViewFieldOptions", "calendar_view"),
            ("baserow_premium", "TimelineViewFieldOptions", "timeline_view"),
        ],
    )


class Migration(migrations.Migration):
    dependencies = [
        ("baserow_premium", "0034_rowcomment_search_indexes"),
        ("database", "0234_formvieweditrowfield_allow_public_view_edit"),
    ]

    operations = [
        migrations.RunPython(forward, reverse_code=migrations.RunPython.noop),
    ]
