from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("agent", "0031_agentmessage_tool_errors")]

    operations = [
        migrations.AddField(
            model_name="agenttoolapproval",
            name="held_by_test",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Whether the call asks only because its conversation is a "
                "test.",
            ),
        ),
        migrations.AlterField(
            model_name="agentconversation",
            name="is_test",
            field=models.BooleanField(
                db_default=False,
                default=False,
                help_text="Whether a tool started it to test the Agent, so every "
                "change asks first.",
            ),
        ),
    ]
