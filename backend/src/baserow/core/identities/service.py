from collections.abc import Iterable

from django.contrib.auth.models import AbstractUser
from django.db import transaction

from baserow.core.exceptions import PermissionDenied
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.handler import CoreHandler
from baserow.core.identities.exceptions import IdentityRoleDoesNotExist
from baserow.core.identities.handler import IdentityHandler
from baserow.core.identities.operations import (
    AssociateIdentityOperationType,
    BindIdentityOperationType,
    CreateIdentityOperationType,
    CreateScopedIdentityOperationType,
    DeleteIdentityOperationType,
    ListIdentitiesWorkspaceOperationType,
    UpdateIdentityOperationType,
)
from baserow.core.identities.registries import identity_extension_type_registry
from baserow.core.identities.signals import (
    identity_created,
    identity_deleted,
    identity_updated,
)
from baserow.core.identities.types import UpdatedIdentity
from baserow.core.identities.usage_permissions import IdentityUsagePermissionsHandler
from baserow.core.models import User, Workspace
from baserow.core.registries import ImportExportConfig
from baserow.core.types import PermissionCheck
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.core.user.identity import is_identity


class IdentityService:
    """Provides permission-aware operations for managing workspace identities."""

    def list_identities(
        self, user: AbstractUser, workspace: Workspace, *, for_selection: bool = False
    ):
        """
        Lists the identities in a workspace that the user is allowed to access.

        :param user: The user requesting the identities.
        :param workspace: The workspace whose identities should be returned.
        :param for_selection: Whether to limit the result to selectable identities.
        :return: A queryset containing the workspace identities.
        """

        CoreHandler().check_permissions(
            user,
            ListIdentitiesWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )
        queryset = IdentityHandler().get_queryset(
            workspace, for_selection=for_selection
        )
        if for_selection and feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            queryset = queryset.filter(
                id__in=self.get_associable_identity_ids(
                    user, workspace, queryset.values_list("id", flat=True)
                )
            )
        return queryset

    @transaction.atomic
    def create_identity(
        self, user: AbstractUser, workspace: Workspace, **values
    ) -> User:
        """
        Creates an identity and its registered extension data in a workspace.

        :param user: The user creating the identity.
        :param workspace: The workspace in which to create the identity.
        :param values: The core and extension field values for the identity.
        :raises IdentityRoleDoesNotExist: If the requested role does not exist.
        :return: The newly created identity with its extension data loaded.
        """

        CoreHandler().check_permissions(
            user,
            CreateIdentityOperationType.type,
            workspace=workspace,
            context=workspace,
        )
        UsagePermissions.validate(values.get("usage_permissions"), workspace)
        values.setdefault(
            "role_uid", identity_extension_type_registry.get_default_role_uid(workspace)
        )
        if not identity_extension_type_registry.role_uid_exists(
            values["role_uid"], workspace
        ):
            raise IdentityRoleDoesNotExist()
        identity = self._create_with_extensions(user, workspace, values)
        return self._send_created(user, workspace, identity)

    def _create_with_extensions(
        self, user: AbstractUser, workspace: Workspace, values: dict
    ) -> User:
        """Creates an identity and the data of every registered extension."""

        identity = IdentityHandler().create_identity(workspace, **values)
        for extension in identity_extension_type_registry.get_all():
            extension.create(identity, values, user)
        return identity

    def _send_created(
        self, user: AbstractUser, workspace: Workspace, identity: User
    ) -> User:
        """Reloads a new identity with its extension data and announces it."""

        identity = IdentityHandler().get_identity(
            identity.id, IdentityHandler().get_queryset(workspace)
        )
        identity_created.send(self, user=user, identity=identity)
        return identity

    @transaction.atomic
    def update_identity(
        self, user: AbstractUser, identity: User, **values
    ) -> UpdatedIdentity:
        """
        Updates an identity and its registered extension data.

        :param user: The user updating the identity.
        :param identity: The identity to update.
        :param values: The core and extension field values to update.
        :raises IdentityRoleDoesNotExist: If the requested role does not exist.
        :return: The updated identity with its extension data loaded, and its name
            and role before and after the update.
        """

        workspace = IdentityHandler.get_workspace(identity)
        CoreHandler().check_permissions(
            user,
            UpdateIdentityOperationType.type,
            workspace=workspace,
            context=workspace,
        )
        # A membership lock can't serialize team edits when the team set is empty.
        identity = IdentityHandler().get_identity(identity.id, for_update=True)
        if "usage_permissions" in values:
            UsagePermissions.validate(
                values["usage_permissions"],
                workspace,
                previous_policy=IdentityUsagePermissionsHandler.get(identity),
            )
        # A license change can hide the stored role; resubmitting it must keep it.
        if (
            "role_uid" in values
            and values["role_uid"] != IdentityHandler.get_role_uid(identity)
            and not identity_extension_type_registry.role_uid_exists(
                values["role_uid"], workspace
            )
        ):
            raise IdentityRoleDoesNotExist()
        original_values = {
            "usage_permissions": IdentityUsagePermissionsHandler.get(identity),
            "name": identity.first_name,
            "role_uid": IdentityHandler.get_role_uid(identity),
        }
        IdentityHandler().update_identity(identity, **values)
        for extension in identity_extension_type_registry.get_all():
            extension.update(identity, values, user)
        identity = IdentityHandler().get_identity(
            identity.id, IdentityHandler().get_queryset(workspace)
        )
        new_values = {
            "usage_permissions": IdentityUsagePermissionsHandler.get(identity),
            "name": identity.first_name,
            "role_uid": IdentityHandler.get_role_uid(identity),
        }
        identity_updated.send(
            self,
            user=user,
            identity=identity,
            updated_fields=[
                key
                for key, value in original_values.items()
                if new_values[key] != value
            ],
        )
        return UpdatedIdentity(identity, original_values, new_values)

    @transaction.atomic
    def delete_identity(self, user: AbstractUser, identity: User) -> None:
        """
        Deletes an identity after preparing all registered extensions for deletion.

        :param user: The user deleting the identity.
        :param identity: The identity to delete.
        """

        workspace = IdentityHandler.get_workspace(identity)
        CoreHandler().check_permissions(
            user,
            DeleteIdentityOperationType.type,
            workspace=workspace,
            context=workspace,
        )
        for extension in identity_extension_type_registry.get_all():
            extension.before_delete(identity, user)
        IdentityHandler().delete_identity(user, identity)
        identity_deleted.send(self, user=user, identity=identity)

    def check_can_bind(
        self,
        user: AbstractUser,
        workspace: Workspace,
        raise_permission_exceptions: bool = True,
    ) -> bool:
        """
        Checks whether the user may make an application act as an existing identity
        of the workspace. Builders may, although the identity can reach data they
        can't; creating and managing identities stays with admins. Keeping or
        clearing an existing binding needs no check.

        :param user: The user binding the identity.
        :param workspace: The workspace of the identity and the application.
        :param raise_permission_exceptions: Raise when the user may not bind.
        :raises PermissionException: When the user may not bind and
            raise_permission_exceptions is True.
        :return: Whether the user may bind an identity of the workspace.
        """

        return CoreHandler().check_permissions(
            user,
            BindIdentityOperationType.type,
            workspace=workspace,
            context=workspace,
            raise_permission_exceptions=raise_permission_exceptions,
        )

    def can_create_scoped_identity(
        self, user: AbstractUser, workspace: Workspace
    ) -> bool:
        """
        Checks whether the user may create an identity that has access to only some
        applications of the workspace, and bind an application to it.

        :param user: The user who would create the identity.
        :param workspace: The workspace of the identity.
        :return: Whether `create_scoped_identity` is allowed for the user.
        """

        return (
            CoreHandler().check_permissions(
                user,
                CreateScopedIdentityOperationType.type,
                workspace=workspace,
                context=workspace,
                raise_permission_exceptions=False,
            )
            and self.check_can_bind(user, workspace, raise_permission_exceptions=False)
            and identity_extension_type_registry.get_application_scoper(user, workspace)
            is not None
        )

    @transaction.atomic
    def create_scoped_identity(
        self, user: AbstractUser, workspace: Workspace, name: str
    ) -> User:
        """
        Creates an identity with no access to the workspace, to give access to some
        applications with `scope_identity`. It's never made a member of the whole
        workspace: without an extension that can scope it, nothing is created.
        Unlike `create_identity`, builders may, because the identity can't reach
        more than they can change.

        :param user: The user creating the identity.
        :param workspace: The workspace in which to create the identity.
        :param name: The name of the identity.
        :raises PermissionDenied: If no extension can scope the identity for the
            user, or the user may not create it.
        :return: The newly created identity.
        """

        CoreHandler().check_permissions(
            user,
            CreateScopedIdentityOperationType.type,
            workspace=workspace,
            context=workspace,
        )
        if (
            identity_extension_type_registry.get_application_scoper(user, workspace)
            is None
        ):
            raise PermissionDenied()
        # The default role of an extension that can scope has no workspace access.
        identity = self._create_with_extensions(user, workspace, {"name": name})
        return self._send_created(user, workspace, identity)

    @transaction.atomic
    def scope_identity(
        self,
        user: AbstractUser,
        identity: User,
        applications: list,
        roles: list[tuple[int, str]],
    ) -> None:
        """
        Gives an identity made by `create_scoped_identity` its access to some
        applications.

        :param user: The user who created the identity.
        :param identity: The identity, which has no access yet.
        :param applications: The applications of the workspace it may get a role
            on.
        :param roles: The role to give on each of them, by application id. An
            application without one, or with a role that can't be given on a
            single application, gets none.
        :raises PermissionDenied: If no extension can scope the identity for the
            user, or the user may not scope it or change one of the applications.
        :raises IdentityCannotBeScoped: If the identity has workspace access.
        """

        workspace = IdentityHandler.get_workspace(identity)
        CoreHandler().check_permissions(
            user,
            CreateScopedIdentityOperationType.type,
            workspace=workspace,
            context=workspace,
        )
        scoper = identity_extension_type_registry.get_application_scoper(
            user, workspace
        )
        if scoper is None:
            raise PermissionDenied()
        scoper.scope_to_applications(identity, applications, user, roles)

    def can_copy_binding(
        self,
        workspace: Workspace,
        import_export_config: ImportExportConfig,
        identity: User | None = None,
    ) -> bool:
        """
        Checks whether a duplicate or a restored snapshot keeps the identity its
        original acts as. The copy is a new binding, also when the original lost
        its own since, so the person who makes it must be allowed to bind.

        :param workspace: The workspace the copy is made in.
        :param import_export_config: Says who duplicates or restores.
        :return: Whether the copy keeps acting as the identity.
        """

        binder = import_export_config.copied_by or import_export_config.restored_by
        if binder is None or not self.check_can_bind(
            binder, workspace, raise_permission_exceptions=False
        ):
            return False
        return identity is None or (
            is_identity(identity)
            and identity.id
            in self.get_associable_identity_ids(binder, workspace, {identity.id})
        )

    @staticmethod
    def get_associable_identity_ids(
        actor: AbstractUser, workspace: Workspace, identity_ids: Iterable[int]
    ) -> set[int]:
        """Resolve identity restrictions in bulk after the caller checks general access."""
        memberships = IdentityUsagePermissionsHandler.get_memberships(identity_ids)
        checks = [
            PermissionCheck(actor, AssociateIdentityOperationType.type, rows[0])
            for rows in memberships.values()
            if len(rows) == 1 and rows[0].workspace_id == workspace.id
        ]
        decisions = CoreHandler().check_multiple_permissions(
            checks, workspace=workspace
        )
        return {check.context.user_id for check in checks if decisions[check]}
