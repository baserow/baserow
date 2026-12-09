from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("database", "0230_multiplecollaboratorsfield_include_identities"),
    ]

    operations = [
        migrations.AddField(
            model_name="exportjob",
            name="action_source",
            field=models.CharField(
                help_text="The channel the export was started from, which it is "
                "reported as made by.",
                max_length=32,
                null=True,
            ),
        ),
    ]
