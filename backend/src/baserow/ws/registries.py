import abc
import math
from typing import Any, Optional

from baserow.core.registry import Instance, Registry
from baserow.ws.tasks import broadcast_many_to_channel_group, broadcast_to_channel_group

# The largest value of a bigint id column.
MAX_ID = 2**63 - 1


def parse_page_id(value: Any) -> int | None:
    """
    Reads an object id from page parameters sent by the client.

    :param value: The value the client sent, which can be of any JSON type.
    :return: The id as an integer, or None when the value is not a whole number
        between 1 and the largest database id, given as a number or as a string
        of digits.
    """

    if isinstance(value, str) and value.isascii() and value.isdigit():
        if len(value) > len(str(MAX_ID)):
            return None
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if 0 < value <= MAX_ID:
        return value
    return None


def is_valid_page_string(value: Any) -> bool:
    """
    :param value: A page parameter value the client sent.
    :return: Whether it is a string the database can store, so without NUL
        characters or lone surrogates.
    """

    if not isinstance(value, str) or "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _is_plain_parameter(value: Any) -> bool:
    """
    :param value: A page parameter value the client sent.
    :return: Whether it is null, a valid string, a whole number or a finite
        decimal number. Booleans, NaN, infinity, lists and objects are not.
    """

    if value is None:
        return True
    if isinstance(value, str):
        return is_valid_page_string(value)
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value)


class PageType(Instance):
    """
    The page registry holds the pages where the users can subscribe/add himself to.
    When added they will receive real time updates related to that page.

    A user can subscribe by sending a message to the server containing the type as
    page name and the additional parameters. Example:

    {
        'page': 'database',
        'table_id': 1
    }
    """

    parameters = []
    """
    A list of parameter name strings which are required when calling all methods. If
    for example the parameter `test` is included, then you can expect that parameter
    to be passed in the can_add and get_group_name functions. This way you can create
    dynamic groups.
    """

    def clean_parameters(self, **kwargs: Any) -> dict[str, Any] | None:
        """
        Converts the parameters the client sent into the values that the other
        methods receive. It runs before `can_add`, `get_group_name` and the
        presence methods, so they can rely on the values.

        By default a parameter whose name ends with `_id` is converted to an
        integer with `parse_page_id`, so it can't be null or anything other than a
        positive whole number. Other parameters are kept as they are when they are
        a string the database can store, a whole number, a finite decimal number
        or null. Override it to check a parameter more strictly, or to allow an
        `_id` parameter that is optional or not a number.

        :param kwargs: The parameters as the client sent them, which can be of
            any JSON type.
        :return: The converted parameters, or None when a value is not valid, in
            which case the message is ignored.
        """

        cleaned = {}
        for name, value in kwargs.items():
            if name.endswith("_id"):
                value = parse_page_id(value)
                if value is None:
                    return None
            elif not _is_plain_parameter(value):
                return None
            cleaned[name] = value
        return cleaned

    def can_add(self, user: Any, web_socket_id: str, **kwargs: Any) -> bool:
        """
        Indicates whether the user can be added to the page group. Here can for
        example be checked if the user has access to a related group.

        :param user: The user requesting access.
        :param web_socket_id: The unique web socket id of the user.
        :param kwargs: The additional parameters including their provided values.
        :return: Should indicate if the user can join the page (yes=True and no=False).
        """

        raise NotImplementedError(
            "Each web socket page must have his own can_add method."
        )

    def get_group_name(self, **kwargs):
        """
        The generated name will be used by used by the core consumer to add the user
        to the correct group of the channel_layer. But only if the user is allowed to
        be added to the group. That is first determined by the can_add method.

        :param kwargs: The additional parameters including their provided values.
        :type kwargs: dict
        :return: The unique name of the group. This will be used as parameter to the
            channel_layer.group_add.
        :rtype: str
        """

        raise NotImplementedError(
            "Each web socket page must have his own get_group_name method."
        )

    def get_permission_channel_group_name(self, **kwargs) -> Optional[str]:
        """
        The generated name will be used by the core consumer to add the connected
        client to a permission channel group so that the consumer can then listen
        to permission changes and unsubscribe itself from channel groups where
        permissions have been revoked.

        The permission channel group is optional and so None can be returned which
        will not add the consumer subscribing to the page to any permission groups.

        :param kwargs: The additional parameters including their provided values.
        :return: The permission group name relevant to the page.
        """

        return None

    def get_presence_space_name(self, **kwargs) -> str | None:
        """
        Return the presence space name for this page, or None to opt out of
        presence tracking. Override to enable presence for a page type.

        :param kwargs: The additional parameters including their provided values.
        :return: A presence space name string, or None if this page type does
            not participate in presence.
        """

        return None

    def filter_focus_for_recipient(
        self,
        page_parameters: dict[str, Any],
        focus: dict[str, Any] | None,
        focus_type: "PresenceFocusType | None",
    ) -> bool:
        """
        Decide whether a recipient on this page should see the given focus
        event. Called per-recipient during focus broadcast and when building
        the members snapshot on subscribe.

        Focus delivery is opt-in: the default denies everything, so page
        types that enable presence (return a non-None space name) must
        override this to grant visibility.

        When focus is None (clear-focus), the page type should decide whether
        to deliver the "user stopped focusing" signal.

        :param page_parameters: The recipient's page subscription parameters.
        :param focus: The focus event payload, or None for clear-focus.
        :param focus_type: The focus type instance, or None for clear-focus.
        :return: True if the recipient should see this focus event.
        """

        return False

    def broadcast(
        self,
        payload: dict[str, Any],
        ignore_web_socket_id: str | None = None,
        exclude_user_ids: list[int] | None = None,
        **kwargs: Any,
    ) -> None:
        """
        Broadcasts a payload to everyone within the group.

        :param payload: A payload that must be broadcast to all the users in the group.
        :param ignore_web_socket_id: If provided then the payload will not be
            broadcast to that web socket id. This is often the sender.
        :param exclude_user_ids: A list of User ids which should be excluded from
            receiving the message.
        :param kwargs: The additional parameters including their provided values.
        """

        broadcast_to_channel_group.delay(
            self.get_group_name(**kwargs),
            payload,
            ignore_web_socket_id,
            exclude_user_ids,
        )

    def broadcast_many(
        self,
        payloads_with_groups: list[tuple[dict, dict]],
        ignore_web_socket_id: str | None = None,
        exclude_user_ids: list[int] | None = None,
        **kwargs,
    ):
        """
        Broadcasts a list of payloads to everyone within a group for each payload.

        :param payloads_with_groups: a list of pairs: group keyword args and payload
            itself
        :param ignore_web_socket_id: If provided then payloads will not be broad
            casted to that web socket id. This is often the sender.
        :type ignore_web_socket_id: Optional[str]
        :param exclude_user_ids: A list of User ids which should be excluded from
            receiving messages.
        :type exclude_user_ids: Optional[list]
        :param kwargs: dict
        :return:
        """

        prepared: list[tuple[str, dict]] = []
        for group_kw, payload in payloads_with_groups:
            prepared.append(
                (
                    self.get_group_name(**group_kw),
                    payload,
                )
            )
        broadcast_many_to_channel_group.delay(
            prepared,
            ignore_web_socket_id,
            exclude_user_ids,
        )


class PageRegistry(Registry):
    name = "ws_page"


page_registry = PageRegistry()


class InvalidFocusPayloadException(Exception):
    pass


class PresenceFocusType(abc.ABC, Instance):
    @abc.abstractmethod
    def validate(self, raw_focus: dict) -> dict:
        """
        Validate and normalize a raw focus payload from the client.

        :param raw_focus: The raw focus dict sent by the client. Always
            contains at least a ``"type"`` key matching this instance's type.
        :return: A normalized dict that must include a ``"type"`` key matching
            the registered type name. Extra keys are type-specific.
        :raises ValueError: If the payload is malformed.
        """

        ...


class PresenceFocusTypeRegistry(Registry):
    name = "presence_focus_type"

    def validate_focus(self, raw_focus: dict | None) -> tuple[dict | None, str | None]:
        """
        Validate and resolve a raw focus payload.

        Returns (validated_focus, focus_type_name) on success.
        Returns (None, None) for a clear-focus (null) payload.
        Raises InvalidFocusPayloadException if the payload is malformed
        or incompatible.
        """

        if raw_focus is None:
            return None, None

        if not isinstance(raw_focus, dict) or "type" not in raw_focus:
            raise InvalidFocusPayloadException("Missing type in focus payload")

        type_name = raw_focus["type"]
        if not isinstance(type_name, str):
            raise InvalidFocusPayloadException("Focus type must be a string")
        try:
            focus_type = self.get(type_name)
        except self.does_not_exist_exception_class:
            raise InvalidFocusPayloadException(f"Unknown focus type: {type_name}")

        try:
            return focus_type.validate(raw_focus), type_name
        except Exception as exc:
            raise InvalidFocusPayloadException(
                f"Validation failed for focus type {type_name}"
            ) from exc


presence_focus_type_registry = PresenceFocusTypeRegistry()
