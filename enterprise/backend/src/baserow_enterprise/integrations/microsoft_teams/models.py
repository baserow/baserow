from django.db import models

from baserow.core.config_fields import CharConfigField, FormulaConfigField
from baserow.core.services.models import Service


class MicrosoftTeamsDestinationType(models.TextChoices):
    CHANNEL = "channel", "Channel"
    CHAT = "chat", "Chat"


class MicrosoftTeamsWriteMessageService(Service):
    """
    Sends a message to a Teams channel or chat, as the account of a Microsoft
    integration.
    """

    destination_type = CharConfigField(
        max_length=16,
        default=MicrosoftTeamsDestinationType.CHANNEL,
        help_text="Whether the message goes to a channel of a team, or to a chat.",
    )
    team_id = FormulaConfigField(help_text="The id of the team the channel belongs to.")
    channel_id = FormulaConfigField(
        help_text="The id of the channel to send the message to."
    )
    chat_id = FormulaConfigField(help_text="The id of the chat to send the message to.")
    # Not capped: a chat without a topic is named after all its members.
    destination_label = CharConfigField(
        help_text="The name of the picked channel or chat, to show without asking "
        "Microsoft.",
    )
    message = FormulaConfigField(help_text="The text of the message.")

    class Meta:
        proxy = True
