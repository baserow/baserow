from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("automation", "0047_release_test_run_copy_trigger_addresses")]

    operations = [
        migrations.AddField(
            model_name="automationworkflowhistory",
            name="excluded_from_error_limits",
            field=models.BooleanField(
                db_default=False,
                help_text="True when the run failed for a reason that says nothing "
                "about the workflow itself, such as too many of its runs waiting at "
                "once, so it does not count towards disabling the workflow.",
            ),
        ),
    ]
