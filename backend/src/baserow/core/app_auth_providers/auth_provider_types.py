from contextlib import contextmanager
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Tuple,
    Type,
    Union,
)

from django.contrib.auth.models import AbstractUser

from loguru import logger
from rest_framework import serializers

from baserow.core.app_auth_providers.exceptions import IncompatibleUserSourceType
from baserow.core.app_auth_providers.types import AppAuthProviderTypeDict
from baserow.core.auth_provider.exceptions import UnverifiedEmailFromProvider
from baserow.core.auth_provider.registries import BaseAuthProviderType
from baserow.core.auth_provider.types import AuthProviderModelSubClass, UserInfo
from baserow.core.registry import (
    EasyImportExportMixin,
    PublicCustomFieldsInstanceMixin,
    SecretFieldsInstanceMixin,
)

if TYPE_CHECKING:
    from baserow.core.user_sources.types import UserSourceSubClass


class AppAuthProviderType(
    EasyImportExportMixin,
    SecretFieldsInstanceMixin,
    PublicCustomFieldsInstanceMixin,
    BaseAuthProviderType,
):
    """
    Authentication provider for application user sources.
    """

    default_create_allowed_fields = ["domain", "enabled", "user_source"]
    default_update_allowed_fields = ["domain", "enabled"]

    SerializedDict: Type[AppAuthProviderTypeDict]
    parent_property_name = "user_source"
    id_mapping_name = "app_auth_providers"

    compatible_user_source_types: List[
        Union[str, Callable[["UserSourceSubClass"], bool]]
    ] = []
    """
    Defines which user source types are compatible with the auth provider.
    Only the supported ones can be used in combination with the user source.
    The values in this list can either be the literal field_type.type string,
    or a callable which takes the user source being checked and returns True if
    compatible or False if not.
    """

    callback_token_query_param_prefix: str | None = None
    """
    The prefix of the query parameter that gives the frontend the refresh token after
    a login. It's None if this type doesn't redirect back to the frontend.
    """

    callback_error_query_param_prefix: str | None = None
    """
    The prefix of the query parameter that gives the frontend the error code of a
    failed login. It's None if this type doesn't redirect back to the frontend.
    """

    @classmethod
    def get_callback_token_query_param_name(cls, user_source_id: int) -> str:
        """
        :param user_source_id: The id of the user source the user logged in to.
        :return: The query parameter that gives the frontend the refresh token.
        """

        return f"{cls.callback_token_query_param_prefix}{user_source_id}"

    @classmethod
    def get_callback_error_query_param_name(cls, user_source_id: int) -> str:
        """
        :param user_source_id: The id of the user source the user tried to log in to.
        :return: The query parameter that gives the frontend the error code.
        """

        return f"{cls.callback_error_query_param_prefix}{user_source_id}"

    @classmethod
    def is_callback_query_param(cls, name: str) -> bool:
        """
        :param name: The name of a query parameter.
        :return: Whether the parameter carries the result of a login with this type,
            for any user source.
        """

        return any(
            prefix and name.startswith(prefix)
            for prefix in (
                cls.callback_token_query_param_prefix,
                cls.callback_error_query_param_prefix,
            )
        )

    def export_prepared_values(self, instance: AuthProviderModelSubClass) -> dict:
        """
        Returns a serializable dict of this auth provider's values in the
        `prepare_values` shape, so they can be re-created - e.g. to capture a user
        source's auth providers for undo/redo, since the generic
        `extract_undo_redo_values` cannot serialise related models. This is the
        counterpart of `prepare_values` (mirroring `ServiceType.export_prepared_values`);
        types with foreign-key fields override this to emit the `_id` form. The
        secrets are left out, because the values end up in the action log.
        """

        return self.exclude_secrets(
            {key: getattr(instance, key) for key in self.allowed_fields}
        )

    def exclude_secrets(self, values: Dict[str, Any]) -> Dict[str, Any]:
        """
        :param values: The values of an auth provider of this type.
        :return: The same values without the secrets.
        """

        return {
            name: value
            for name, value in values.items()
            if name not in self.secret_fields
        }

    def keep_stored_secrets(
        self,
        values: Dict[str, Any],
        stored_auth_providers: Iterable[AuthProviderModelSubClass],
    ) -> Dict[str, Any]:
        """
        Adds the secrets that the values leave out. A secret is only taken from an
        auth provider that sends it to the same place, see
        `secret_field_dependencies`.

        :param values: The new values of an auth provider of this type.
        :param stored_auth_providers: The auth providers that the user source has.
        :return: The values with the secrets that could be kept.
        """

        kept = {}
        for secret in self.secret_fields:
            if secret in values:
                continue
            for stored in stored_auth_providers:
                if isinstance(stored, self.model_class) and all(
                    values.get(target) == getattr(stored, target)
                    for target in self.secret_field_dependencies[secret]
                ):
                    kept[secret] = getattr(stored, secret)
        return {**values, **kept}

    def before_create(self, user: AbstractUser, **values):
        """
        :raises ValidationError: When a secret is neither provided nor stored.
        """

        super().before_create(user, **values)

        missing = [secret for secret in self.secret_fields if secret not in values]
        if missing:
            raise serializers.ValidationError(
                {
                    secret: {
                        "detail": "This secret is required for a new provider, and "
                        "when the provider it's sent to changes.",
                        "code": "required",
                    }
                    for secret in missing
                }
            )

    def check_user_source_compatibility(self, user_source):
        """
        Given a particular instance of a user source returns if it's compatible
        with this particular auth_provider type.

        :param user_source: The user_source to check.
        :param raise_exception: Whether to raise an exception instead of returning a
          value.
        :raises IncompatibleUserSourceType: If the user source and auth provider
          are incompatible.
        """

        from baserow.core.user_sources.registries import user_source_type_registry

        user_source_type = user_source_type_registry.get_by_model(
            user_source.specific_class
        )

        if not any(
            callable(t) and t(user_source) or t == user_source_type.type
            for t in self.compatible_user_source_types
        ):
            raise IncompatibleUserSourceType(user_source_type.type, self.type)

    def after_user_source_update(
        self,
        user: "AbstractUser",
        instance: AuthProviderModelSubClass,
        user_source: "UserSourceSubClass",
    ):
        """
        Hooks to act after a user source update.
        :param instance: The auth provider instance related to the user source.
        :param user_source: The user source being updated.
        """

    def get_or_create_user_and_sign_in(
        self, auth_provider: AuthProviderModelSubClass, user_info: UserInfo
    ) -> Tuple[AbstractUser, bool]:
        """
        Get or create a user for the given UserInfo. Calls the related userSource
        get_or_create_user.

        :raises UnverifiedEmailFromProvider: If the provider reports the
            email as unverified.
        """

        if not user_info.email_verified:
            logger.warning(
                "Rejecting Builder SSO login — provider reported email as "
                "unverified (provider_id={})",
                auth_provider.id,
            )
            raise UnverifiedEmailFromProvider()

        user_source = auth_provider.user_source.specific
        return user_source.get_type().get_or_create_user(
            user_source, email=user_info.email, name=user_info.name
        )

    def get_pytest_params(self, pytest_data_fixture) -> dict[str, Any]:
        """
        Returns a sample of params for this type. This can be used to tests the provider
        for instance.

        :param pytest_data_fixture: A Pytest data fixture which can be used to
            create related objects when the import / export functionality is tested.
        """

        return {}

    @contextmanager
    def apply_patch_pytest(self):
        """
        Hook to mock something during the tests.
        """

        yield
