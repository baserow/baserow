from abc import ABC
from typing import Any, Callable, Dict, List, Optional, Set, Type, TypeVar

from django.contrib.auth.models import AbstractUser

from baserow.api.integrations.fields import HasSecretField
from baserow.core.registries import ImportExportConfig
from baserow.core.registry import (
    APIUrlsInstanceMixin,
    APIUrlsRegistryMixin,
    CustomFieldsInstanceMixin,
    CustomFieldsRegistryMixin,
    EasyImportExportMixin,
    Instance,
    ModelInstanceMixin,
    ModelRegistryMixin,
    Registry,
)
from baserow.core.types import Subject

from .exceptions import IntegrationCredentialRequired
from .models import Integration
from .types import IntegrationDictSubClass, IntegrationSubClass


def check_secret_targets_unchanged(
    secret: str,
    targets: List[str],
    values: Dict[str, Any],
    get_stored: Callable[[str], Any],
):
    """
    Raises if a request-target field protecting a stored secret is being changed
    while the secret is omitted. A target that is omitted is not a change.

    :param secret: The secret's name, used in the error message.
    :param targets: The fields that choose where the secret is sent.
    :param values: The new values, without the secret.
    :param get_stored: Returns the stored value of a target.
    :raises IntegrationCredentialRequired: When a target changes.
    """

    if any(
        target in values and values[target] != get_stored(target) for target in targets
    ):
        raise IntegrationCredentialRequired(
            f"The `{secret}` must be supplied again when the connection target changes."
        )


class IntegrationType(
    APIUrlsInstanceMixin,
    ModelInstanceMixin[Integration],
    EasyImportExportMixin[IntegrationSubClass],
    CustomFieldsInstanceMixin,
    Instance,
    ABC,
):
    SerializedDict: Type[IntegrationDictSubClass]
    parent_property_name = "application"
    id_mapping_name = "integrations"

    """
    An integration type define a specific integration with a given external service.
    """

    secret_fields: List[str] = []
    """
    Credentials that are write-only: they can be set and overwritten, but are
    never serialized back to any user, the creator included.

    This is deliberately narrower than `sensitive_fields`, which is stripped
    from workspace exports and kept out of the action log, and which for some
    types covers ordinary configuration such as the host and port.
    """

    secret_field_dependencies: Dict[str, List[str]] = {}
    """
    Maps a secret field to the request-target fields it protects. If any target
    field changes value, the secret must be re-supplied in the same request,
    otherwise the stored credential would be sent to a destination its owner
    never chose.

    Example: {"password": ["host", "port", "use_tls"]}

    `DataSyncType.secret_field_dependencies` is the same concept for data syncs.
    Unlike that check, this one skips a secret that is not stored, because an
    integration may authenticate anonymously.
    """

    def get_dropped_secrets(
        self, values: Dict[str, Any], instance: IntegrationSubClass
    ) -> Set[str]:
        """
        The secrets an update clears, such as a credential of a sign-in method
        the integration no longer uses. They aren't asked for again when the
        fields they protect change, since they won't be sent anywhere.

        :param values: The values of the update.
        :param instance: The integration as it is.
        :return: The names of the secret fields the update clears.
        """

        return set()

    def supports_application_type(self, application_type) -> bool:
        """
        Whether this integration can be created on applications of the given type.
        Every type accepts every application that holds integrations, unless it is
        only useful to some of them.

        :param application_type: The application type in question.
        :return: True when it may be created on such an application.
        """

        return True

    def enhance_queryset(self, queryset):
        """
        Allow to enhance the queryset when querying the integration mainly to improve
        performances.
        """

        return queryset

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        application: Optional[Any] = None,
        instance: Optional[IntegrationSubClass] = None,
    ) -> Dict[str, Any]:
        """
        The prepare_values hook gives the possibility to change the provided values
        that just before they are going to be used to create or update the instance. For
        example if an ID is provided, it can be converted to a model instance. Or to
        convert a certain date string to a date object. It's also an opportunity to add
        specific validations.

        :param values: The provided values.
        :param user: The user on whose behalf the change is made.
        :param application: The destination application, including when moving an
            existing integration to another application.
        :param instance: The current instance if it exists.
        :return: The updated values.
        """

        return values

    def get_action_log_excluded_fields(self) -> List[str]:
        """
        Returns the fields kept out of the update action log. Undo and redo replay
        the log without any credential, so a secret and every target it protects
        stay out: replaying a host change would send a password stored later to a
        host someone else chose. A type that declares no secrets keeps all its
        sensitive fields out, because they may hold credentials of their own,
        such as the AI integration's `ai_settings`.
        """

        if not self.secret_fields:
            return self.sensitive_fields

        targets = [
            target
            for targets in self.secret_field_dependencies.values()
            for target in targets
        ]
        return [*self.secret_fields, *targets]

    def get_field_names(
        self, request_serializer: bool, extra_params=None, **kwargs
    ) -> List[str]:
        """
        Removes the secret fields from the response serializer and replaces each
        with a `has_<name>` boolean. The request serializer keeps them, because
        setting a credential is the only thing a user may do with it. A secret
        the serializer does not list gets no flag.
        """

        field_names = super().get_field_names(
            request_serializer, extra_params, **kwargs
        )

        if request_serializer or not self.secret_fields:
            return field_names

        serialised_secrets = [n for n in field_names if n in self.secret_fields]

        return [name for name in field_names if name not in self.secret_fields] + [
            f"has_{name}" for name in serialised_secrets
        ]

    def get_field_overrides(
        self, request_serializer: bool, extra_params=None, **kwargs
    ) -> Dict:
        """
        Declares the `has_<name>` booleans on the response serializer.
        """

        overrides = super().get_field_overrides(
            request_serializer, extra_params, **kwargs
        )

        if request_serializer or not self.secret_fields:
            return overrides

        # DRF asserts if a declared field is missing from the name list.
        field_names = self.get_field_names(request_serializer, extra_params, **kwargs)
        return {
            **overrides,
            **{
                f"has_{name}": HasSecretField(name)
                for name in self.secret_fields
                if f"has_{name}" in field_names
            },
        }

    def serialize_property(
        self,
        integration: Integration,
        prop_name: str,
        import_export_config=None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        if prop_name == "order":
            return str(integration.order)

        return super().serialize_property(
            integration,
            prop_name,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def import_serialized(
        self,
        parent: Any,
        serialized_values: Dict[str, Any],
        id_mapping: Dict[str, Any],
        files_zip=None,
        storage=None,
        cache=None,
        import_export_config: Optional[ImportExportConfig] = None,
    ) -> IntegrationSubClass:
        return super().import_serialized(
            parent,
            serialized_values,
            id_mapping,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )

    def after_import(self, user: AbstractUser, instance: Integration) -> None:
        """
        Hook to trigger any post import logic.
        """

    def prepare_usage_permissions(self, integrations: list[Integration]) -> None:
        """Bulk-load subjects needed by one integration serialization request."""

    def enhance_instance(self, instance: Integration, user: AbstractUser) -> None:
        """Add actor-specific fields to a freshly loaded response instance, if needed."""

    def get_usage_subject(self, instance: Integration) -> Subject | None:
        """Return the identity supplying usage permissions, if this type has one.

        The default does not resolve the subtype: credential-based integrations
        have no subject whose usage policy needs checking.
        """
        return None

    def get_context_data(self, instance: Integration) -> Optional[Dict]:
        """
        Get all the context data for an integration that is required by the editor to
        configure a service.

        :return: Context data
        """

        return None


IntegrationTypeSubClass = TypeVar("IntegrationTypeSubClass", bound=IntegrationType)


class IntegrationTypeRegistry(
    APIUrlsRegistryMixin,
    ModelRegistryMixin[IntegrationSubClass, IntegrationTypeSubClass],
    Registry[IntegrationTypeSubClass],
    CustomFieldsRegistryMixin,
):
    """
    Contains all the integration types.
    """

    name = "integration"


integration_type_registry: IntegrationTypeRegistry = IntegrationTypeRegistry()
