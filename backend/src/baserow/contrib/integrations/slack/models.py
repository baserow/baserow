from django.db import models

from baserow.core.config_fields import CharConfigField, FormulaConfigField
from baserow.core.integrations.models import Integration
from baserow.core.services.models import Service


class SlackBotIntegration(Integration):
    token = models.CharField(
        max_length=255,
        help_text="The Bot User OAuth Token listed in "
        "your Slack bot's OAuth & Permissions page.",
    )


class SlackWriteMessageService(Service):
    channel = CharConfigField(
        max_length=80,
        help_text="The Slack channel ID where the message will be sent.",
    )
    text = FormulaConfigField(
        help_text="The text content of the Slack message.",
    )

    class Meta:
        proxy = True


# TODO ZDM: remove this legacy model in the next version, which drops its table,
# and drop the `baserow_reject_retired_table_write` function. The table is only
# kept, read-only, for the previous version during the rollout
# (`0052_slack_config_proxy`). Don't use it.


class LegacySlackWriteMessageService(models.Model):
    service_ptr = models.OneToOneField(
        Service,
        primary_key=True,
        on_delete=models.DO_NOTHING,
        related_name="+",
    )
    channel = models.CharField(max_length=80)
    text = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "integrations_slackwritemessageservice"
