"""
Turns the Teams write message service into a proxy model whose settings live in
the `config` column of `Service`. The Microsoft integrations were never released,
so the old table is dropped without copying anything.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("baserow_enterprise", "0083_microsoft_teams_write_message"),
        ("core", "0149_service_config"),
    ]

    operations = [
        migrations.DeleteModel(
            name="MicrosoftTeamsWriteMessageService",
        ),
        migrations.CreateModel(
            name="MicrosoftTeamsWriteMessageService",
            fields=[],
            options={
                "proxy": True,
                "indexes": [],
                "constraints": [],
            },
            bases=("core.service",),
        ),
    ]
