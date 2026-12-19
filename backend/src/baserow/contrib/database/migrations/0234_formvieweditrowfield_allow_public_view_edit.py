from django.db import migrations, models


def allow_fields_shown_in_public_views(apps, field_options_models):
    """
    Until now a publicly shared view that showed an edit row field handed its
    visitors a working link per row, as long as the form was public too. Those
    fields keep working for the visitors, every other field starts switched off.
    """

    FormViewEditRowField = apps.get_model("database", "FormViewEditRowField")
    field_ids = set()
    for app_label, model_name, view_relation in field_options_models:
        field_options = apps.get_model(app_label, model_name)
        field_ids.update(
            field_options.objects.filter(
                hidden=False,
                field__formvieweditrowfield__form_view__public=True,
                **{f"{view_relation}__public": True},
            ).values_list("field_id", flat=True)
        )
    FormViewEditRowField.objects.filter(field_ptr_id__in=field_ids).update(
        allow_public_view_edit=True
    )


def forward(apps, schema_editor):
    allow_fields_shown_in_public_views(
        apps,
        [
            ("database", "GridViewFieldOptions", "grid_view"),
            ("database", "GalleryViewFieldOptions", "gallery_view"),
        ],
    )


class Migration(migrations.Migration):
    dependencies = [
        ("database", "0233_google_gmail_send_email"),
    ]

    operations = [
        migrations.AddField(
            model_name="formvieweditrowfield",
            name="allow_public_view_edit",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Whether the visitors of a publicly shared view that "
                "shows this field can edit its rows through the form.",
            ),
        ),
        migrations.RunPython(forward, reverse_code=migrations.RunPython.noop),
    ]
