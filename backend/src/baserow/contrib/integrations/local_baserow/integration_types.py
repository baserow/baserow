import logging
from collections import defaultdict
from copy import copy
from typing import Any, Dict, List, Optional

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.db.models import Prefetch

from rest_framework import serializers

from baserow.contrib.database.models import Database
from baserow.contrib.database.table.handler import TableHandler
from baserow.contrib.database.views.handler import ViewHandler
from baserow.contrib.database.views.registries import view_ownership_type_registry
from baserow.contrib.integrations.api.local_baserow.serializers import (
    LocalBaserowContextDataSerializer,
)
from baserow.contrib.integrations.local_baserow.models import LocalBaserowIntegration
from baserow.core.cache import local_cache
from baserow.core.identities.service import IdentityService
from baserow.core.identities.usage_permissions import IdentityUsagePermissionsHandler
from baserow.core.integrations.exceptions import IntegrationImproperlyConfigured
from baserow.core.integrations.registries import IntegrationType
from baserow.core.integrations.types import IntegrationDict
from baserow.core.models import Application, Workspace, WorkspaceUser
from baserow.core.registries import ImportExportConfig, subject_type_registry
from baserow.core.types import Subject
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.core.user.identity import is_identity

logger = logging.getLogger(__name__)
User = get_user_model()


class AuthorizedSubjectSerializerField(serializers.Field):
    """Serialize a Local Baserow integration's authorization subject."""

    def get_attribute(self, instance: LocalBaserowIntegration) -> Subject | None:
        if hasattr(instance, "authorized_subject_for_response"):
            return instance.authorized_subject_for_response
        return super().get_attribute(instance)

    def to_representation(self, subject):
        if subject is None:
            return None
        serialized = subject_type_registry.get_serializer(subject).data
        serialized["type"] = subject_type_registry.get_by_model(subject).type
        if getattr(subject, "can_associate", None) is False:
            serialized["can_associate"] = False
        return serialized


class LocalBaserowIntegrationType(IntegrationType):
    type = "local_baserow"
    model_class = LocalBaserowIntegration

    class SerializedDict(IntegrationDict):
        authorized_subject_type: Optional[str]
        authorized_subject_id: Optional[int]

    serializer_field_names = [
        "context_data",
        "authorized_subject",
    ]
    allowed_fields = [
        "authorized_subject_type",
        "authorized_subject_id",
    ]
    sensitive_fields = ["authorized_subject_type", "authorized_subject_id"]

    serializer_field_overrides = {
        "context_data": LocalBaserowContextDataSerializer(read_only=True),
        # Include a trashed identity so clients can show the integration in error.
        "authorized_subject": AuthorizedSubjectSerializerField(
            source="authorized_subject_including_trash", read_only=True
        ),
    }

    request_serializer_field_names = [
        "authorized_subject_id",
        "authorized_subject_type",
    ]
    request_serializer_field_overrides = {
        "authorized_subject_id": serializers.IntegerField(
            required=False,
            allow_null=True,
            help_text="The ID of the subject whose permissions authenticate the integration.",
        ),
        "authorized_subject_type": serializers.ChoiceField(
            choices=["auth.User"], required=False, allow_null=True
        ),
    }

    def prepare_values(
        self,
        values: Dict[str, Any],
        user: AbstractUser,
        application: Optional[Application] = None,
        instance: Optional[LocalBaserowIntegration] = None,
    ) -> Dict[str, Any]:
        """Resolve and validate the typed authorization subject in this workspace.

        A person can only authorize an integration as themselves, and moving it
        changes which applications can act as them. Unless an authorization is
        explicitly supplied, a move therefore binds it to the user making the
        move instead of keeping another person's account. The same applies when
        no subject is stored or the stored user no longer exists: permanently
        deleting a user can leave its ID on the integration.

        Workspace identities keep their binding, even when trashed. They belong
        to the workspace rather than to the person sharing the integration.

        Undoing a promotion doesn't restore the previous person's authorization:
        it isn't in the action log, and only that person can authorize it again.
        The promotion modal explains this, see getPromotionHint in the frontend.
        These changes are returned as prepared values, without mutating instance.
        """

        if (
            instance is not None
            and application is not None
            and instance.application_id != application.id
            and not is_identity(instance.authorized_subject_including_trash)
            and values.get("authorized_subject_id") is None
            and values.get("authorized_subject_type") is None
        ):
            # Sharing changes which applications can act as this person. Only
            # the user making the move can authorize their own account; workspace
            # identities keep their binding, including when they are trashed.
            subject_type = subject_type_registry.get_by_model(user)
            values = {
                **values,
                "authorized_subject_type": subject_type.type,
                "authorized_subject_id": user.id,
            }

        subject_id = values.get("authorized_subject_id")
        subject_type_name = values.get("authorized_subject_type")
        if subject_id is None and subject_type_name is None:
            authorization_not_updated = not {
                "authorized_subject_id",
                "authorized_subject_type",
            }.intersection(values)
            has_existing_authorization = instance is not None and (
                instance.authorized_subject_type and instance.authorized_subject_id
            )
            if has_existing_authorization and (
                authorization_not_updated or instance.authorized_subject is None
            ):
                # An unavailable subject must not silently grant the editor's authority.
                values.pop("authorized_subject_id", None)
                values.pop("authorized_subject_type", None)
            else:
                subject_type = subject_type_registry.get_by_model(user)
                values["authorized_subject_type"] = subject_type.type
                values["authorized_subject_id"] = user.id
        elif subject_id is None or subject_type_name is None:
            raise serializers.ValidationError(
                "authorized_subject_id and authorized_subject_type must be provided together."
            )
        else:
            subject_type = subject_type_registry.get(subject_type_name)
            subject = subject_type_registry.get_subject(subject_type_name, subject_id)
            if subject_id != user.id and not is_identity(subject):
                raise serializers.ValidationError(
                    {
                        "authorized_subject_id": (
                            "Only the current user can authorize this integration."
                        )
                    }
                )
            workspace = application.workspace
            if subject is None or not subject_type.is_in_workspace(subject, workspace):
                raise serializers.ValidationError(
                    {"authorized_subject_id": "The subject does not exist."}
                )
            is_current_binding = instance is not None and (
                instance.authorized_subject_type,
                instance.authorized_subject_id,
            ) == (subject_type_name, subject_id)
            if is_identity(subject) and not is_current_binding:
                IdentityService().check_can_bind(user, workspace)
                UsagePermissions.check(
                    IdentityUsagePermissionsHandler.get(subject), user, workspace
                )

        return super().prepare_values(
            values, user, application=application, instance=instance
        )

    def export_serialized(
        self,
        instance: LocalBaserowIntegration,
        import_export_config: Optional[ImportExportConfig] = None,
        files_zip=None,
        storage=None,
        cache=None,
    ):
        """Preserve canonical authorization only in same-workspace publications."""

        if import_export_config and import_export_config.is_publishing:
            subject = instance.authorized_subject_including_trash
            if is_identity(subject) and subject.profile.trashed:
                raise IntegrationImproperlyConfigured(
                    "The authorized subject is trashed."
                )

        serialized = super().export_serialized(
            instance,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )
        if import_export_config and import_export_config.is_publishing:
            serialized["authorized_subject_type"] = instance.authorized_subject_type
            serialized["authorized_subject_id"] = instance.authorized_subject_id
        return serialized

    def after_import(
        self, user: AbstractUser, instance: LocalBaserowIntegration
    ) -> None:
        """
        After an application has been successfully imported, run all integration
        specific post-import logic.
        """

        if (
            instance.application.workspace_id is None
            and instance.authorized_subject_type
            and instance.authorized_subject_id
        ):
            return

        # Imports from another workspace are always reauthorized to the importer.
        instance.authorized_subject_type = subject_type_registry.get_by_model(user).type
        instance.authorized_subject_id = user.id
        instance.save(
            update_fields=[
                "authorized_subject_type",
                "authorized_subject_id",
            ]
        )

    @staticmethod
    def _copy_loses_identity(
        workspace: Optional[Workspace],
        serialized_values: Dict[str, Any],
        import_export_config: Optional[ImportExportConfig],
    ) -> bool:
        """
        Says whether a copy may not keep the identity its original acts as. A
        duplicate or a restored snapshot is a new binding, so it keeps the identity
        only when the person who makes it may bind identities.

        :param workspace: The workspace of the copy, or None for a snapshot or a
            published application, which keep their subject.
        :param serialized_values: The exported integration.
        :param import_export_config: How the integration is imported.
        :return: Whether the copy must be authorized as someone else.
        """

        subject_type = serialized_values.get("authorized_subject_type")
        subject_id = serialized_values.get("authorized_subject_id")
        if (
            workspace is None
            or import_export_config is None
            or not import_export_config.is_duplicate
            or not subject_type
            or not subject_id
        ):
            return False
        subject = subject_type_registry.get_subject(
            subject_type, subject_id, include_trash=True
        )
        return is_identity(subject) and not IdentityService().can_copy_binding(
            workspace, import_export_config, identity=subject
        )

    def import_serialized(
        self,
        application: Application,
        serialized_values: Dict[str, Any],
        id_mapping: Dict,
        files_zip=None,
        storage=None,
        cache=None,
        import_export_config: Optional[ImportExportConfig] = None,
    ) -> LocalBaserowIntegration:
        """
        Import a serialized integration, accepting legacy user authorization.

        Workspace exports made before typed subjects stored the user email in
        ``authorized_user``. Resolve it to the matching workspace user and convert
        it to the canonical subject pair before importing.
        """

        if cache is None:
            cache = {}

        serialized_values = serialized_values.copy()
        if serialized_values.get("authorized_subject_type") == "core.Agent":
            raise IntegrationImproperlyConfigured(
                "Legacy agent authorization is unsupported. Reauthorize the integration "
                "before exporting it."
            )
        username = serialized_values.pop("authorized_user", None)
        if username:
            if "local_baserow_workspace_users" not in cache:
                cache["local_baserow_workspace_users"] = {
                    user.username: user
                    for user in User.objects.filter(
                        workspaceuser__workspace_id=id_mapping["import_workspace_id"]
                    )
                }
            legacy_authorized_user = cache["local_baserow_workspace_users"].get(
                username
            )
            if legacy_authorized_user:
                serialized_values["authorized_subject_type"] = "auth.User"
                serialized_values["authorized_subject_id"] = legacy_authorized_user.id

        if self._copy_loses_identity(
            application.workspace, serialized_values, import_export_config
        ):
            person = import_export_config.copied_by or import_export_config.restored_by
            serialized_values["authorized_subject_type"] = (
                subject_type_registry.get_by_model(person).type if person else None
            )
            serialized_values["authorized_subject_id"] = person.id if person else None

        integration = super().import_serialized(
            application,
            serialized_values,
            id_mapping,
            import_export_config=import_export_config,
            files_zip=files_zip,
            storage=storage,
            cache=cache,
        )
        return integration

    def prepare_usage_permissions(
        self,
        integrations: list[LocalBaserowIntegration],
    ) -> None:
        """Load typed users, identity policies and authoritative memberships in bulk.

        Both active and display-only trashed lookups are prepared, preserving the
        distinction made by the integration's existing authorization properties.
        Only request-local data is cached. ORM relation snapshots are discarded
        after preparation so later mutations cannot leave stale policy reads.
        """
        if not settings.BASEROW_USE_LOCAL_CACHE:
            return
        ids = {
            integration.authorized_subject_id
            for integration in integrations
            if integration.authorized_subject_type == "auth.User"
            and integration.authorized_subject_id is not None
        }
        if not ids:
            return
        subjects = subject_type_registry.get("auth.User").get_queryset(
            include_trash=True
        )
        subjects = (
            subjects.filter(id__in=ids)
            .select_related("identity_usage_permissions")
            .prefetch_related(
                Prefetch(
                    "workspaceuser_set",
                    queryset=WorkspaceUser.objects_and_identities_and_trash.filter(
                        user__profile__user_type="identity"
                    ).select_related("workspace"),
                )
            )
        )
        by_id = {subject.id: subject for subject in subjects}
        for subject_id in ids:
            subject = by_id.get(subject_id)
            for include_trash in (True, False):
                local_cache.get(
                    f"local_baserow_authorized_subject_auth.User_{subject_id}_{include_trash}",
                    subject
                    if include_trash or subject is None or not subject.profile.trashed
                    else None,
                )
        IdentityUsagePermissionsHandler.prepare_subjects(list(by_id.values()))

    def enhance_instance(
        self, instance: LocalBaserowIntegration, user: AbstractUser
    ) -> None:
        """Keep the display subject's decision separate from cached domain subjects."""
        subject = instance.authorized_subject_including_trash
        if subject is not None:
            subject = copy(subject)
            if is_identity(subject):
                subject.can_associate = (
                    True
                    if instance.application.workspace_id is not None
                    and instance.authorized_subject == subject
                    else IdentityUsagePermissionsHandler.allows_association(
                        subject, user, with_cache=True
                    )
                )
        instance.authorized_subject_for_response = subject

    def get_usage_subject(self, instance: LocalBaserowIntegration) -> Subject | None:
        """Return the authorization subject whose usage policy also applies."""
        return instance.specific.authorized_subject

    def get_context_data(self, instance: LocalBaserowIntegration) -> Optional[Dict]:
        try:
            databases = LocalBaserowIntegrationType.get_local_baserow_databases(
                instance
            )
        except Exception:
            logger.exception(
                "Failed to compute context_data for integration %s; "
                "returning empty databases list.",
                instance.id,
                exc_info=True,
            )
            databases = []
        return {"databases": databases}

    @staticmethod
    def get_local_baserow_databases(
        integration: LocalBaserowIntegration,
    ) -> List[Database]:
        """
        The databases the integration's authorized subject has access to.

        :param integration: The Local Baserow integration.
        :return: The databases with their tables and views, see
            `get_local_baserow_databases_for`.
        """

        if not integration.application.workspace_id:
            return []

        return LocalBaserowIntegrationType.get_local_baserow_databases_for(
            integration.specific.authorized_subject,
            integration.application.workspace,
        )

    @staticmethod
    def get_local_baserow_databases_for(
        subject: Optional[Subject], workspace: Workspace, with_views: bool = True
    ) -> List[Database]:
        """
        This method returns the databases that the subject has access to in a query
        efficient way while also checking for permissions. It will do so by fetching
        all the tables at ones, and then group them by database.

        A side effect of this solution is that databases without tables don't show up
        in this list.

        :param subject: The subject the tables and views are listed for.
        :param workspace: The workspace the databases are in.
        :param with_views: Whether the views are listed; a caller offering only
            tables saves reading every view of the workspace.
        :return: The databases, each with its `tables` and `views` set, the
            latter empty without views.
        """

        tables = TableHandler().list_workspace_tables(subject, workspace)

        views_by_table = defaultdict(list)
        if with_views:
            views = (
                ViewHandler()
                .list_workspace_views(subject, workspace, specific=False)
                .only(
                    "id", "name", "table_id", "order", "content_type", "ownership_type"
                )
            )
            for view in views:
                # The integration is shared, so only views of an ownership type
                # that integrations may use are offered.
                if not view_ownership_type_registry.get(
                    view.ownership_type
                ).can_be_used_by_integrations:
                    continue
                if view.get_type().can_filter or view.get_type().can_sort:
                    views_by_table[view.table_id].append(view)

        database_map = {}
        for table in tables:
            if table.database not in database_map:
                database_map[table.database] = table.database
                database_map[table.database].tables = []
                database_map[table.database].views = []

            database_map[table.database].tables.append(table)
            database_map[table.database].views += views_by_table.get(table.id, [])

        databases = list(database_map.values())
        databases.sort(key=lambda x: x.order)

        # Sort views. Tables are already sorted.
        [db.views.sort(key=lambda x: x.order) for db in databases]

        return databases
