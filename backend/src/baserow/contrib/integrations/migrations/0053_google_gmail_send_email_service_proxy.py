"""
Turns the Gmail send email service into a proxy model whose settings live in the
`config` column of `Service`. The Google integrations were never released, so the
old table is dropped without copying anything.
"""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("integrations", "0052_slack_config_proxy"),
    ]

    operations = [
        migrations.DeleteModel(
            name="GoogleGmailSendEmailService",
        ),
        migrations.CreateModel(
            name="GoogleGmailSendEmailService",
            fields=[],
            options={
                "proxy": True,
                "indexes": [],
                "constraints": [],
            },
            bases=("core.service",),
        ),
    ]
