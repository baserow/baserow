from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0146_sharedapplication"),
    ]

    operations = [
        migrations.AddField(
            model_name="job",
            name="action_source",
            field=models.CharField(
                help_text="The channel the job was started from, which its actions "
                "are reported as made by.",
                max_length=32,
                null=True,
            ),
        ),
    ]
