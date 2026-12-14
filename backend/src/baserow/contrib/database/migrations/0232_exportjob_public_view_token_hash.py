from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("database", "0231_exportjob_action_source"),
    ]

    operations = [
        migrations.AddField(
            model_name="exportjob",
            name="public_view_token_hash",
            field=models.CharField(
                blank=True,
                help_text="A hash of the public view's access token when an "
                "anonymous export job was created. The job only runs while the "
                "view's current token has the same hash, so changing the view's "
                "password or slug stops it.",
                max_length=64,
                null=True,
            ),
        ),
    ]
