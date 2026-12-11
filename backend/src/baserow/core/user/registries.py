from typing import Any

from rest_framework import serializers

from baserow.core.registry import Instance, Registry


class UserPreferenceType(Instance):
    """
    A per user, cross device setting such as the sort order of a listing page. The
    values live in a single JSON dict on the user profile; registering a type here
    is what makes a key valid, gives it a default and validates the values that
    can be stored for it.
    """

    default: Any = None

    def get_serializer_field(self) -> serializers.Field:
        """
        :return: The field that validates a value submitted for this preference.
        """

        raise NotImplementedError

    def get_value(self, stored: dict[str, Any]) -> Any:
        """
        :param stored: The preferences as stored on the user's profile.
        :return: The stored value when it is still valid for this type, otherwise
            the default. A choice can have been renamed or removed since the
            value was stored.
        """

        if self.type not in stored:
            return self.default
        try:
            return self.get_serializer_field().run_validation(stored[self.type])
        except serializers.ValidationError:
            return self.default

    def get_value_to_store(self, stored: dict[str, Any], value: Any) -> Any:
        """
        :param stored: The preferences as stored on the user's profile, read under
            a row lock.
        :param value: The validated value submitted for this preference.
        :return: The value to store. Replaces the stored one by default.
        """

        return value


class ChoiceUserPreferenceType(UserPreferenceType):
    """
    A preference that accepts one value out of a fixed list.
    """

    choices: list[str] = []

    def get_serializer_field(self) -> serializers.Field:
        return serializers.ChoiceField(choices=self.choices)


class UserPreferenceTypeRegistry(Registry[UserPreferenceType]):
    name = "user_preference"

    def get_defaults(self) -> dict[str, Any]:
        """
        :return: The default value of every registered preference, keyed by type.
        """

        return {
            preference_type.type: preference_type.default
            for preference_type in self.get_all()
        }


user_preference_type_registry: UserPreferenceTypeRegistry = UserPreferenceTypeRegistry()
