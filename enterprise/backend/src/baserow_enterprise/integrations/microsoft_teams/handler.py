"""
The team, channel and chat pickers of the Teams actions. They ask Microsoft
Graph live, as the integration's account, so they aren't part of the
integration's context data, which every editor load reads.
"""

import time
from typing import Any
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.cache import cache

from baserow.contrib.integrations.microsoft.models import MicrosoftIntegration
from baserow.contrib.integrations.microsoft.service_types import (
    GRAPH_API_VERSION,
    graph_url,
)
from baserow.contrib.integrations.oauth_account.exceptions import ProviderAPIError
from baserow.contrib.integrations.oauth_account.service_types import (
    API_OPERATION_TIMEOUT_SECONDS,
    BUSY_STATUS_CODES,
)
from baserow.core.handler import CoreHandler
from baserow.core.integrations.exceptions import IntegrationDoesNotExist
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.integrations.operations import ReadIntegrationOperationType
from baserow.core.services.exceptions import DispatchException
from baserow.core.services.registries import service_type_registry
from baserow_enterprise.integrations.microsoft_teams.exceptions import (
    MicrosoftTeamsPickerError,
)
from baserow_enterprise.integrations.microsoft_teams.service_types import (
    PERSONAL_ACCOUNT_MESSAGE,
    MicrosoftTeamsWriteMessageServiceType,
)
from baserow_isolated_runner.protocol import RunnerError

from .isolated_functions import CHATS_LIMIT, GRAPH_TEMPLATE_ROOT, TeamsPreparePicker

# Long enough for opening the dropdowns of one form, short enough that a new
# team or chat shows up soon.
PICKER_CACHE_SECONDS = 60
# Graph can split a long list, e.g. a team's channels, in pages. More than
# this means something is wrong: the pages read so far are shown.
PICKER_MAX_PAGES = 10
# For reading a whole list, all its pages included.
PICKER_DEADLINE_SECONDS = API_OPERATION_TIMEOUT_SECONDS * 3


class MicrosoftTeamsHandler:
    def get_integration(
        self, user: AbstractUser, integration_id: int
    ) -> MicrosoftIntegration:
        """
        :param user: Who asks.
        :param integration_id: The Microsoft integration.
        :raises IntegrationDoesNotExist: When it doesn't exist or isn't a
            Microsoft integration.
        :raises PermissionDenied: When the user can't read it.
        :raises FeaturesNotAvailableError: When the workspace can't send Teams
            messages.
        :return: The integration.
        """

        integration = IntegrationHandler().get_integration(integration_id).specific
        workspace = integration.application.workspace
        # Before the type check, so it doesn't tell outsiders which integrations
        # are Microsoft ones.
        CoreHandler().check_permissions(
            user,
            ReadIntegrationOperationType.type,
            workspace=workspace,
            context=integration,
        )
        if not isinstance(integration, MicrosoftIntegration):
            raise IntegrationDoesNotExist()
        self.get_service_type().raise_if_deactivated(workspace)
        return integration

    def get_service_type(self) -> MicrosoftTeamsWriteMessageServiceType:
        return service_type_registry.get(MicrosoftTeamsWriteMessageServiceType.type)

    def list_teams(self, integration: MicrosoftIntegration) -> list[dict]:
        """
        :return: The teams the account is a member of, by name.
        """

        # `joinedTeams` takes no query parameters.
        answer = self._get(integration, "me", "joinedTeams", all_pages=True)
        teams = [
            {"id": team["id"], "name": team.get("displayName") or ""}
            for team in self._values(answer)
        ]
        return sorted(teams, key=lambda team: team["name"].lower())

    def list_channels(
        self, integration: MicrosoftIntegration, team_id: str
    ) -> list[dict]:
        """
        :param team_id: The team, as Graph names it.
        :return: The channels of the team the account can see, by name.
        """

        answer = self._get(
            integration,
            "teams",
            team_id,
            "channels",
            params={"$select": "id,displayName,membershipType"},
            all_pages=True,
        )
        channels = [
            {
                "id": channel["id"],
                "name": channel.get("displayName") or "",
                "membership_type": channel.get("membershipType") or "",
            }
            for channel in self._values(answer)
        ]
        return sorted(channels, key=lambda channel: channel["name"].lower())

    def list_chats(self, integration: MicrosoftIntegration) -> list[dict]:
        """
        :return: The account's most recent chats, the latest first. A chat
            without a topic is named after its other members.
        """

        answer = self._get(
            integration,
            "me",
            "chats",
            params={
                "$top": str(CHATS_LIMIT),
                "$orderby": "lastMessagePreview/createdDateTime desc",
                "$expand": "members",
            },
        )
        return [
            {
                "id": chat["id"],
                "name": self._chat_name(integration, chat),
                "chat_type": chat.get("chatType") or "",
            }
            for chat in self._values(answer)
        ]

    def _chat_name(self, integration: MicrosoftIntegration, chat: dict) -> str:
        if chat.get("topic"):
            return chat["topic"]
        members = chat.get("members") if isinstance(chat.get("members"), list) else []
        others = [
            member.get("displayName") or member.get("email") or ""
            for member in members
            if isinstance(member, dict)
            and member.get("userId") != integration.account_id
        ]
        return ", ".join(name for name in others if name)

    @staticmethod
    def _values(answer: Any) -> list[dict]:
        values = answer.get("value") if isinstance(answer, dict) else None
        if not isinstance(values, list):
            return []
        return [
            value
            for value in values
            if isinstance(value, dict) and isinstance(value.get("id"), str)
        ]

    @staticmethod
    def _prepare_picker(resource, params):
        """Check the SDK's user placeholder and query before using the account."""
        try:
            template = TeamsPreparePicker.run(resource=resource)
        except RunnerError:
            raise MicrosoftTeamsPickerError(
                "Teams request preparation failed."
            ) from None

        # Graph's SDK models /me through the user request builders.
        path = (
            "teams/team_id/channels"
            if resource == "channels"
            else f"users/ME/{resource}"
        )
        if template != {
            "method": "GET",
            "url": f"{GRAPH_TEMPLATE_ROOT}/{path}",
            "params": params or {},
        }:
            raise MicrosoftTeamsPickerError("Teams request preparation failed.")
        return template

    def _get(
        self,
        integration: MicrosoftIntegration,
        *segments: str,
        params=None,
        all_pages: bool = False,
    ) -> Any:
        """
        A cached Graph read as the integration's account. The cache key holds
        the integration's generation, so signing in again or out starts afresh.

        :param all_pages: Whether to read the next pages of a list too, see
            `_with_next_pages`. The whole list is cached.
        :raises MicrosoftTeamsPickerError: With a message safe to show.
        """

        if integration.is_personal_account:
            raise MicrosoftTeamsPickerError(PERSONAL_ACCOUNT_MESSAGE)

        try:
            key = ":".join(
                [
                    "microsoft_teams_picker",
                    str(integration.id),
                    str(integration.generation),
                    # Quoted like the request, so ids can't collide.
                    graph_url(*segments),
                ]
            )
        except ValueError as exc:
            raise MicrosoftTeamsPickerError("This id is empty or invalid.") from exc

        cached = cache.get(key)
        if cached is not None:
            return cached
        template = self._prepare_picker(segments[-1], params)
        service_type = self.get_service_type()
        # Never saved: it only says which account to act as, so the picker
        # gets the token refresh and the safe messages of the action itself.
        service = service_type.model_class(integration=integration)
        deadline = time.monotonic() + PICKER_DEADLINE_SECONDS
        try:
            answer = service_type.graph_request(
                service,
                template["method"],
                *segments,
                params=template["params"] or None,
                deadline=deadline,
            )
            if all_pages:
                answer = self._with_next_pages(service, answer, deadline)
        except DispatchException as exc:
            if isinstance(exc.__cause__, ProviderAPIError):
                message = self._api_error_message(exc.__cause__)
            else:
                message = str(exc)
            raise MicrosoftTeamsPickerError(message) from exc
        cache.set(key, answer, PICKER_CACHE_SECONDS)
        return answer

    def _with_next_pages(self, service, answer: Any, deadline: float) -> dict:
        """
        Follows the `@odata.nextLink` of a Graph list, up to `PICKER_MAX_PAGES`
        pages in all, and only to the Graph address configured, so the token
        never goes anywhere else.

        :param service: The unsaved service that says which account to act as.
        :param answer: The first page.
        :param deadline: The `time.monotonic()` all the pages must be read by.
        :raises DispatchException: When a page can't be read.
        :return: The list, its `value` holding the values of all its pages.
        """

        service_type = self.get_service_type()
        values = []
        for page in range(1, PICKER_MAX_PAGES + 1):
            page_values = answer.get("value") if isinstance(answer, dict) else None
            if isinstance(page_values, list):
                values.extend(page_values)
            next_link = (
                answer.get("@odata.nextLink") if isinstance(answer, dict) else None
            )
            if page == PICKER_MAX_PAGES or not self._is_graph_link(next_link):
                break
            response = service_type.request_as_account(
                service, "GET", next_link, deadline=deadline
            )
            try:
                answer = response.json() if response.content else None
            except ValueError:
                answer = None
        return {"value": values}

    @staticmethod
    def _is_graph_link(link: Any) -> bool:
        """
        :param link: A link Graph answered with.
        :return: Whether it's on the Graph address configured, under the API
            version used.
        """

        if not isinstance(link, str):
            return False
        base = urlparse(
            f"{settings.INTEGRATIONS_MICROSOFT_GRAPH_URL}/{GRAPH_API_VERSION}/"
        )
        parsed = urlparse(link)
        return (
            parsed.scheme == base.scheme
            and parsed.netloc == base.netloc
            and parsed.path.startswith(base.path)
            and ".." not in parsed.path.split("/")
        )

    @staticmethod
    def _api_error_message(exc: ProviderAPIError) -> str:
        if exc.status_code in BUSY_STATUS_CODES:
            return "Microsoft asked for this to be asked again later."
        if exc.status_code == 403:
            return "The connected Microsoft account isn't allowed to list these."
        if exc.status_code == 404:
            return "The team wasn't found."
        return f"Microsoft refused the request: {exc.code or exc.status_code}."
