from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("database", "0231_exportjob_action_source"),
    ]

    operations = [
        migrations.AddField(
            model_name="exportjob",
            name="public_view_token",
            field=models.TextField(
                blank=True,
                help_text="The access token of the public view when an anonymous "
                "export job was created. The job only runs while this token is "
                "still valid, so changing the view's password or slug stops it.",
                null=True,
            ),
        ),
    ]
