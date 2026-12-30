from typing import Any
from uuid import UUID, uuid4

from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.utils import timezone

from .channels.exceptions import AgentChannelTypeNotAvailable
from .channels.handler import AgentChannelHandler
from .exceptions import (
    AgentConversationDoesNotExist,
    AgentConversationWaitingForApproval,
    AgentTestEventNotMatching,
    AgentTestNoAccess,
)
from .handler import AgentHandler
from .models import AgentApplication, AgentChannel, AgentTrigger
from .operations import (
    CreateAgentConversationOperationType,
    CreateAgentMessageOperationType,
    ReadAgentConfigurationOperationType,
    ReadAgentConversationsOperationType,
)
from .service import AgentService
from .signals import agent_conversation_activity
from .triggers.handler import AgentTriggerHandler
from .types import AgentMessageCreated
from .validators import validate_message_content


class AgentTestService:
    """
    Private tests of what starts an Agent, on the authority of who runs them. What
    is tested may be off, stays as it is, and doesn't count the test.
    """

    def __init__(self) -> None:
        self.handler = AgentHandler()

    @transaction.atomic
    def test_trigger(
        self,
        user: AbstractUser,
        agent_id: int,
        trigger_id: int,
        sample: dict[str, Any],
    ) -> AgentMessageCreated:
        """
        Start the conversation an event of the trigger would, from a sample event.
        Of an event the trigger splits, only the first part is tested.

        :param user: The user running the test.
        :param agent_id: The id of the agent.
        :param trigger_id: The id of the trigger, which may be off.
        :param sample: The values the trigger's type builds the sample event from.
        :raises ApplicationDoesNotExist: When the agent doesn't exist or is trashed.
        :raises PermissionException: When the user may not test the agent.
        :raises AgentNotReady: When the agent isn't ready to reply.
        :raises AgentTriggerDoesNotExist: When the agent has no such trigger.
        :raises AgentTriggerTypeNotAvailable: When its type can't be used.
        :raises AgentTestNoAccess: When the user can't read what the trigger
            watches.
        :raises AgentTriggerNoAccess: When the agent's run identity can't read what
            the trigger watches.
        :raises rest_framework.exceptions.ValidationError: When the sample is
            invalid.
        :raises SampleEventUnavailable: When no sample event can be made.
        :raises AgentTestEventNotMatching: When the event wouldn't start the
            trigger.
        :raises ChatRunLimitReached: When a reply limit is reached.
        :return: The conversation, the trigger's message, its reply and the run
            writing it, if any.
        """

        agent = self._get_testable_agent(user, agent_id)
        trigger_handler = AgentTriggerHandler()
        trigger = trigger_handler.get_trigger(
            trigger_id, base_queryset=AgentTrigger.objects.filter(agent=agent)
        )
        service = trigger.service.specific
        service_type = service.get_type()
        trigger_handler.check_type_usable(agent, service_type.type)
        service_type.check_sample_source(service)
        if not service_type.can_subject_read(service, user, agent.workspace):
            raise AgentTestNoAccess()
        identity = self.handler.get_run_identity(agent)
        trigger_handler.check_identity_can_read(trigger, identity)

        values = service_type.sample_event_serializer_class(data=sample)
        values.is_valid(raise_exception=True)
        payload = service_type.get_sample_event_payload(
            service, values.validated_data, user, identity
        )
        if not service_type.matches_event(service, identity, payload):
            raise AgentTestEventNotMatching()
        batch = service_type.split_event_payload(service, payload, trigger.batch_size)[
            0
        ]
        content, failure = trigger_handler.resolve_firing(
            trigger, batch, timezone.now()
        )
        return self._tell_readers(
            user,
            self.handler.start_trigger_conversation(
                trigger, content, failure=failure, tester=user
            ),
        )

    @transaction.atomic
    def test_channel(
        self, user: AbstractUser, agent_id: int, channel_id: int, content: str
    ) -> AgentMessageCreated:
        """
        Start the conversation a visitor's first message through the channel would.
        No visitor can reach it.

        :param user: The user running the test.
        :param agent_id: The id of the agent.
        :param channel_id: The id of the channel, which may be off.
        :param content: The visitor's message.
        :raises ApplicationDoesNotExist: When the agent doesn't exist or is trashed.
        :raises PermissionException: When the user may not test the agent.
        :raises AgentNotReady: When the agent isn't ready to reply.
        :raises rest_framework.exceptions.ValidationError: When the content is blank
            or too long.
        :raises AgentChannelDoesNotExist: When the agent has no such channel.
        :raises AgentChannelTypeNotAvailable: When the workspace can't use its type.
        :raises ChatRunLimitReached: When a reply limit is reached.
        :return: The conversation, the visitor's message, its reply and the run
            writing it.
        """

        agent = self._get_testable_agent(user, agent_id)
        validate_message_content(content)
        channel = AgentChannelHandler().get_channel(
            channel_id, base_queryset=AgentChannel.objects.filter(agent=agent)
        )
        if AgentChannelHandler().is_type_locked(channel, agent.workspace):
            raise AgentChannelTypeNotAvailable()
        return self._tell_readers(
            user,
            self.handler.start_channel_conversation(
                channel, uuid4(), content, tester=user
            ),
        )

    @transaction.atomic
    def continue_test(
        self,
        user: AbstractUser,
        agent_id: int,
        conversation_uuid: UUID,
        content: str,
    ) -> AgentMessageCreated:
        """
        Send the next message of the user's own test: as the visitor in the test of
        a channel, else as themselves.

        :param user: The user who started the test.
        :param agent_id: The id of the agent.
        :param conversation_uuid: The uuid of the test's conversation.
        :param content: The message.
        :raises ApplicationDoesNotExist: When the agent doesn't exist or is trashed.
        :raises PermissionException: When the user may not chat with the agent or
            read its conversations.
        :raises AgentNotReady: When the agent isn't ready to reply.
        :raises rest_framework.exceptions.ValidationError: When the content is blank
            or too long.
        :raises AgentConversationDoesNotExist: When the conversation isn't a test
            the user started.
        :raises AgentConversationWaitingForApproval: When its latest reply waits for
            decisions on its held calls.
        :raises ChatRunAlreadyActive: When the agent is still replying in it.
        :raises ChatRunLimitReached: When a reply limit is reached.
        :return: The conversation, the message, its reply and the run writing it.
        """

        service = AgentService()
        agent = service.get_authorized_agent(
            user, agent_id, ReadAgentConversationsOperationType.type
        )
        conversation = self.handler.get_conversation(
            agent, user, conversation_uuid, for_update=True
        )
        if not conversation.is_test or conversation.owner_user_id != user.id:
            raise AgentConversationDoesNotExist()
        if not conversation.started_by_channel:
            return service.create_message(
                user, agent_id, conversation_uuid, uuid4(), content
            )
        # Configuration may have changed while waiting for the conversation lock.
        agent = service.get_authorized_agent(
            user,
            agent_id,
            CreateAgentConversationOperationType.type,
            CreateAgentMessageOperationType.type,
        )
        validate_message_content(content)
        if self.handler.get_waiting_reply(conversation) is not None:
            raise AgentConversationWaitingForApproval()
        self.handler.require_ready(agent)
        return self._tell_readers(
            user, self.handler.create_visitor_message(conversation, uuid4(), content)
        )

    def _get_testable_agent(
        self, user: AbstractUser, agent_id: int
    ) -> AgentApplication:
        """
        :param user: The user starting a test.
        :param agent_id: The id of the agent.
        :raises ApplicationDoesNotExist: When the agent doesn't exist or is trashed.
        :raises PermissionException: When the user may not chat with the agent, read
            its conversations or read its configuration, which a test shows.
        :raises AgentNotReady: When the agent isn't ready to reply.
        :return: The agent, with its workspace.
        """

        agent = AgentService().get_authorized_agent(
            user,
            agent_id,
            CreateAgentConversationOperationType.type,
            CreateAgentMessageOperationType.type,
            ReadAgentConversationsOperationType.type,
            ReadAgentConfigurationOperationType.type,
        )
        self.handler.require_ready(agent)
        return agent

    def _tell_readers(
        self, user: AbstractUser, created: AgentMessageCreated
    ) -> AgentMessageCreated:
        """
        :param user: The user running the test.
        :param created: The message just sent in the test.
        :return: The same message, once the user's other sessions are told.
        """

        agent_conversation_activity.send(
            self,
            conversation=created.conversation,
            user=user,
            run_id=created.run_id,
        )
        return created
