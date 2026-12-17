from typing import Any, Dict, List, Optional, Tuple

from django.contrib.auth.models import AbstractUser

from baserow.core.exceptions import CannotCalculateIntermediateOrder, PermissionDenied
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.handler import CoreHandler
from baserow.core.integrations.exceptions import (
    IntegrationEditorSelfExclusion,
    IntegrationNotInSameApplication,
)
from baserow.core.integrations.handler import IntegrationHandler
from baserow.core.integrations.models import Integration
from baserow.core.integrations.operations import (
    AssociateIntegrationOperationType,
    CreateIntegrationOperationType,
    CreateIntegrationWorkspaceOperationType,
    DeleteIntegrationOperationType,
    DeleteWorkspaceIntegrationOperationType,
    ListIntegrationsApplicationOperationType,
    ListIntegrationsWorkspaceOperationType,
    OrderIntegrationsWorkspaceOperationType,
    ReadIntegrationOperationType,
    UpdateIntegrationOperationType,
    UpdateWorkspaceIntegrationOperationType,
)
from baserow.core.integrations.registries import (
    IntegrationType,
    check_secret_targets_unchanged,
    integration_type_registry,
)
from baserow.core.integrations.signals import (
    integration_created,
    integration_moved,
    integration_orders_recalculated,
    integration_updated,
)
from baserow.core.integrations.types import IntegrationForUpdate, UpdatedIntegration
from baserow.core.integrations.usage_permissions import (
    IntegrationUsagePermissionsHandler,
)
from baserow.core.models import Application, SharedApplication, User, Workspace
from baserow.core.registries import ImportExportConfig, application_type_registry
from baserow.core.trash.handler import TrashHandler
from baserow.core.types import PermissionCheck
from baserow.core.usage_permissions.handler import UsagePermissions
from baserow.core.utils import extract_undo_redo_values


class IntegrationService:
    def __init__(self):
        self.handler = IntegrationHandler()

    @staticmethod
    def _validate_permissions(
        user: AbstractUser,
        application: Application,
        values: dict,
        integration: Integration | None = None,
    ) -> None:
        """Validate both policies and prevent an editor from locking themselves out."""
        from baserow.core.usage_permissions.permission_manager import (
            UsagePermissionsPermissionManagerType,
        )

        workspace = application.workspace
        for field in ("usage_permissions", "edit_permissions"):
            if field not in values:
                continue
            policy = values[field]
            UsagePermissions.validate(
                policy, workspace, getattr(integration, field, None), field_name=field
            )
            if (
                field == "edit_permissions"
                and policy
                and not UsagePermissionsPermissionManagerType.allows_edit_policy(
                    user, workspace, policy
                )
            ):
                raise IntegrationEditorSelfExclusion()

    @staticmethod
    def can_edit(user: AbstractUser, integration: Integration) -> bool:
        """Return the effective edit right for the current viewer."""
        application = integration.application
        workspace = application.workspace
        if workspace is None or not isinstance(user, User):
            return False
        return CoreHandler().check_permissions(
            user,
            IntegrationHandler().get_update_operation(integration),
            workspace=workspace,
            context=integration,
            raise_permission_exceptions=False,
        )

    @staticmethod
    def get_copy_binding_permissions(
        workspace: Workspace | None,
        serialized_integrations: list[dict],
        import_export_config: ImportExportConfig | None,
    ) -> dict[tuple[str, int], bool]:
        """Check typed authorization references once per application copy or restore."""
        from baserow.core.identities.service import IdentityService
        from baserow.core.user.identity import is_identity

        if (
            workspace is None
            or not import_export_config
            or not import_export_config.is_duplicate
        ):
            return {}
        references = set()
        for item in serialized_integrations:
            fields = integration_type_registry.get(item["type"]).usage_subject_fields
            if fields and all(item.get(field) for field in fields):
                references.add(tuple(item[field] for field in fields))
        subjects = CoreHandler.get_subjects(references, include_trash=True)
        identities = {
            subject.id for subject in subjects.values() if is_identity(subject)
        }
        allowed = set()
        if identities and IdentityService().can_copy_binding(
            workspace, import_export_config
        ):
            actor = import_export_config.copied_by or import_export_config.restored_by
            allowed = IdentityService.get_associable_identity_ids(
                actor, workspace, identities
            )
        return {
            reference: not is_identity(subject) or subject.id in allowed
            for reference, subject in subjects.items()
        }

    def get_default_integration(
        self, user: AbstractUser, application: Application, integration_type: str | None
    ) -> Integration | None:
        """Pick one readable integration, preferring the application's own.

        Workspace integrations are considered only when the application supports
        their type and the user may use them. An ambiguous choice stays empty.
        """
        if integration_type is None:
            return None
        application_type = application_type_registry.get_by_model(
            application.specific_class
        )
        if not application_type.supports_integration_type(
            integration_type_registry.get(integration_type)
        ):
            return None

        candidates = [
            item
            for item in self.handler.get_usable_integrations(application)
            if item.get_type().type == integration_type
        ]
        permissions = self.get_association_permissions(user, candidates)
        integrations = [item for item in candidates if permissions[item.id]]
        if not integrations:
            return None
        own = [
            integration
            for integration in integrations
            if integration.application_id == application.id
            and CoreHandler().check_permissions(
                user,
                ReadIntegrationOperationType.type,
                workspace=application.workspace,
                context=integration,
                raise_permission_exceptions=False,
            )
        ]
        if own:
            return own[0] if len(own) == 1 else None

        if integration_type not in self.handler.get_workspace_integration_types(
            application
        ) or not self.check_can_use_workspace_integrations(
            user, application, raise_permission_exceptions=False
        ):
            return None
        shared = [
            integration
            for integration in integrations
            if integration.application_id != application.id
        ]
        return shared[0] if len(shared) == 1 else None

    def _get_operation_and_context(
        self,
        application: Application,
        operation_name: str,
        workspace_operation_name: str,
    ) -> Tuple[str, Application | Workspace]:
        """
        Picks the operation to check on the integrations of the given application.
        Those of the shared application are the workspace integrations, so the
        workspace operation is checked on the workspace instead.

        :param application: The application that holds the integrations.
        :param operation_name: The operation on the integrations of an application.
        :param workspace_operation_name: The operation on the workspace integrations.
        :return: The operation name and the context to check it on.
        """

        if self.handler.is_shared_application(application):
            return workspace_operation_name, application.workspace
        return operation_name, application

    def check_integration_permission(
        self,
        user: AbstractUser,
        integration: Integration,
        operation_name: str,
        workspace_operation_name: str,
    ):
        """
        Checks an operation on the given integration. A workspace integration is
        checked with the workspace operation instead, because the operation on an
        integration of an application resolves through the shared application to
        the workspace, so it would let anyone allowed to manage the integrations of
        every application in the workspace manage it.

        :param user: The user to check.
        :param integration: The integration the operation is about.
        :param operation_name: The operation on an integration of an application.
        :param workspace_operation_name: The operation on a workspace integration.
        :raises PermissionException: When the user isn't allowed.
        """

        if self.handler.is_shared_application(integration.application):
            operation_name = workspace_operation_name

        CoreHandler().check_permissions(
            user,
            operation_name,
            workspace=integration.application.workspace,
            context=integration,
        )

    @classmethod
    def can_associate(cls, user: AbstractUser | None, integration: Integration) -> bool:
        """Check the viewer's eligibility or restrict shared events to public details."""
        if user is None:
            return cls.is_unrestricted(integration)
        return cls.get_association_permissions(user, [integration])[integration.id]

    @staticmethod
    def is_unrestricted(integration: Integration) -> bool:
        """Shared events can include details only when no recipient needs a grant."""
        from baserow.core.identities.usage_permissions import (
            IdentityUsagePermissionsHandler,
        )
        from baserow.core.user.identity import is_identity

        if not feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            return True
        current = IntegrationUsagePermissionsHandler.get_integrations(
            [integration.id]
        ).get(integration.id)
        if current is None or current.usage_permissions or current.edit_permissions:
            return False
        subject = IntegrationHandler.get_usage_subjects([current]).get(integration.id)
        if not is_identity(subject):
            return True
        rows = IdentityUsagePermissionsHandler.get_memberships([subject.id])[subject.id]
        return len(rows) == 1 and not IdentityUsagePermissionsHandler.get(rows[0].user)

    @staticmethod
    def get_association_permissions(
        user: AbstractUser, integrations: List[Integration]
    ) -> dict[int, bool]:
        """Resolve eligibility for one response without retaining actor decisions."""
        permissions = {}
        by_workspace = {}
        for integration in integrations:
            workspace = integration.application.workspace
            if workspace is None or not feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
                permissions[integration.id] = True
            else:
                by_workspace.setdefault(workspace.id, (workspace, []))[1].append(
                    integration
                )
        for workspace, items in by_workspace.values():
            checks = [
                PermissionCheck(user, AssociateIntegrationOperationType.type, item)
                for item in items
            ]
            decisions = CoreHandler().check_multiple_permissions(
                checks, workspace=workspace
            )
            for check in checks:
                permissions[check.context.id] = decisions[check]
        return permissions

    def get_integration(self, user: AbstractUser, integration_id: int) -> Integration:
        """
        Returns an integration instance from the database. Also checks the user
        permissions.

        :param user: The user trying to get the integration.
        :param integration_id: The ID of the integration.
        :return: The integration instance.
        """

        integration = self.handler.get_integration(integration_id, with_cache=True)

        CoreHandler().check_permissions(
            user,
            ReadIntegrationOperationType.type,
            workspace=integration.application.workspace,
            context=integration,
        )

        return integration

    def get_integrations(
        self, user: AbstractUser, application: Application
    ) -> List[Integration]:
        """
        Gets all the integrations of a given application visible to the given user.

        :param user: The user trying to get the integrations.
        :param application: The application that holds the integrations.
        :return: The integrations of that application.
        """

        operation_name, context = self._get_operation_and_context(
            application,
            ListIntegrationsApplicationOperationType.type,
            ListIntegrationsWorkspaceOperationType.type,
        )

        CoreHandler().check_permissions(
            user,
            operation_name,
            workspace=application.workspace,
            context=context,
        )

        user_integrations = CoreHandler().filter_queryset(
            user,
            operation_name,
            Integration.objects.all(),
            workspace=application.workspace,
        )

        integrations = list(
            self.handler.get_integrations(
                application=application,
                base_queryset=user_integrations,
                with_cache=True,
            )
        )

        # Prime the request-local inputs once for all serializer checks.
        self.get_association_permissions(user, integrations)
        return integrations

    def check_can_use_workspace_integrations(
        self,
        user: AbstractUser,
        application: Application,
        raise_permission_exceptions: bool = True,
    ) -> bool:
        """
        Checks that the user may see and use the workspace integrations from the
        given application. Anyone allowed to list the application's integrations is
        allowed, because an application offers the workspace integrations
        alongside its own. That includes a user with a role on the application
        only, even though they can't see the workspace integrations in the
        workspace settings.

        Templates are the exception. Anyone can open a template, but a template
        comes with its own copies of the workspace integrations it uses, so the
        integrations of its workspace are never shown.

        :param user: The user to check.
        :param application: The application the workspace integrations are used
            from.
        :param raise_permission_exceptions: Whether to raise when the user isn't
            allowed, rather than return False.
        :raises PermissionException: When the user isn't allowed and
            `raise_permission_exceptions` is set.
        :return: Whether the user is allowed.
        """

        if application.workspace is not None and application.workspace.has_template():
            if raise_permission_exceptions:
                raise PermissionDenied(user)
            return False

        return CoreHandler().check_permissions(
            user,
            ListIntegrationsApplicationOperationType.type,
            workspace=application.workspace,
            context=application,
            raise_permission_exceptions=raise_permission_exceptions,
        )

    def check_can_use_integration(
        self,
        user: AbstractUser,
        integration: Integration,
        application: Application,
        *,
        existing_integration_id: int | None = None,
    ) -> None:
        """
        Checks that the user may use the integration from the given application:
        read it when it is one of the application's own, and see the workspace
        integrations from the application otherwise. The caller has already checked
        that the application can use the integration, with
        `IntegrationHandler.check_integration_usable`.

        :param user: The user to check.
        :param integration: The integration the user wants to use.
        :param application: The application the integration is used from.
        :param existing_integration_id: The integration ID already stored on the
            consumer, if any. Retaining it skips association permissions while
            preserving the general read and workspace checks.
        :raises PermissionException: When the user isn't allowed.
        """

        if integration.id != existing_integration_id:
            if integration.application.workspace_id is not None:
                CoreHandler().check_permissions(
                    user,
                    AssociateIntegrationOperationType.type,
                    workspace=integration.application.workspace,
                    context=integration,
                )
        if integration.application_id == application.id:
            CoreHandler().check_permissions(
                user,
                ReadIntegrationOperationType.type,
                workspace=application.workspace,
                context=integration,
            )
        else:
            self.check_can_use_workspace_integrations(user, application)

    def get_workspace_integrations(
        self, user: AbstractUser, application: Application
    ) -> Tuple[Optional[SharedApplication], List[str], List[Integration]]:
        """
        Gets the workspace integrations the given application can use, for a user
        allowed to use them from it, see `check_can_use_workspace_integrations`.
        Only those of a type the application can use are returned, see
        `IntegrationHandler.get_workspace_integration_types`: a user with a role on
        a database only would otherwise see, in a Local Baserow integration, the
        tables of the whole workspace, through an application that can't use it.

        :param user: The user trying to get the integrations.
        :param application: The application the integrations are used from.
        :return: The shared application that owns the workspace integrations, the
            integration types the application can use, and the integrations of
            those types. No shared application and no integrations when the
            workspace has no shared application yet, or the application no
            workspace, like a published copy.
        """

        self.check_can_use_workspace_integrations(user, application)

        integration_types = self.handler.get_workspace_integration_types(application)
        shared_application = (
            SharedApplication.objects.filter(workspace_id=application.workspace_id)
            .select_related("workspace")
            .first()
            if application.workspace_id is not None
            else None
        )
        if shared_application is None:
            return None, integration_types, []

        integrations = [
            integration
            for integration in self.handler.get_integrations(
                application=shared_application, with_cache=True
            )
            if integration.get_type().type in integration_types
        ]
        self.get_association_permissions(user, integrations)
        return shared_application, integration_types, integrations

    def create_integration(
        self,
        user: AbstractUser,
        integration_type: IntegrationType,
        application: Application,
        before: Optional[Integration] = None,
        **kwargs,
    ) -> Integration:
        """
        Creates a new integration for a application given the user permissions.

        :param user: The user trying to create the integration.
        :param integration_type: The type of the integration.
        :param application: The application the integration exists in.
        :param before: If set, the new integration is inserted before this integration.
        :param kwargs: Additional attributes of the integration.
        :return: The created integration.
        """

        operation_name, context = self._get_operation_and_context(
            application,
            CreateIntegrationOperationType.type,
            CreateIntegrationWorkspaceOperationType.type,
        )

        CoreHandler().check_permissions(
            user,
            operation_name,
            workspace=application.workspace,
            context=context,
        )

        self._validate_permissions(user, application, kwargs)
        prepared_values = integration_type.prepare_values(
            kwargs, user, application=application
        )

        try:
            new_integration = self.handler.create_integration(
                integration_type, application, before=before, **prepared_values
            )
        except CannotCalculateIntermediateOrder:
            self.recalculate_full_orders(user, application)
            # If the `find_intermediate_order` fails with a
            # `CannotCalculateIntermediateOrder`, it means that it's not possible
            # calculate an intermediate fraction. Therefore, must reset all the
            # orders of the integrations (while respecting their original order),
            # so that we can then can find the fraction any many more after.
            before.refresh_from_db()
            new_integration = self.handler.create_integration(
                integration_type, application, before=before, **prepared_values
            )

        integration_created.send(
            self,
            integration=new_integration,
            user=user,
            before_id=before.id if before else None,
        )

        return new_integration

    def _check_secret_dependencies(
        self,
        integration: IntegrationForUpdate,
        integration_type: IntegrationType,
        values: Dict[str, Any],
    ):
        """
        Raises if a request-target field is being changed without the credential
        it protects being supplied in the same request. A secret that is not
        stored is skipped, so an integration that authenticates anonymously can
        still change its host.
        """

        dropped = integration_type.get_dropped_secrets(values, integration)
        for secret, targets in integration_type.secret_field_dependencies.items():
            if (
                not getattr(integration, secret, None)
                or secret in values
                or secret in dropped
            ):
                continue

            check_secret_targets_unchanged(
                secret,
                targets,
                values,
                lambda target: getattr(integration, target),
            )

    def update_integration(
        self,
        user: AbstractUser,
        integration: IntegrationForUpdate,
        allow_demotion: bool = False,
        **kwargs,
    ) -> UpdatedIntegration:
        """
        Updates and integration with values. Will also check if the values are allowed
        to be set on the integration first.

        An `application_id` other than the integration's moves it to that
        application. That's how it's promoted to the shared application of its
        workspace, and how undoing the promotion moves it back. Moving it also
        needs the permission to create an integration in that application. Where
        it may move is only checked after both permissions, so a user who may not
        move it can't tell from the error which kind of application an id is.

        :param user: The user trying to update the integration.
        :param integration: The integration that should be updated.
        :param allow_demotion: Whether it may move from the shared application of
            its workspace back to an application. Only undoing a promotion sets it,
            once it checked that nothing else started using the integration.
        :param kwargs: Additional attributes of the integration.
        :return: The updated integration together with the values that changed.
        :raises IntegrationCredentialRequired: When a request-target field changes
            without its credential.
        :raises ApplicationDoesNotExist: When the application to move it to
            doesn't exist.
        :raises IntegrationCannotMoveToApplication: When it can't move to that
            application.
        """

        self.check_integration_permission(
            user,
            integration,
            UpdateIntegrationOperationType.type,
            UpdateWorkspaceIntegrationOperationType.type,
        )

        application_id = kwargs.pop("application_id", None)
        target_application = None
        if application_id is not None and application_id != integration.application_id:
            target_application = CoreHandler().get_application(application_id)
            operation_name, context = self._get_operation_and_context(
                target_application,
                CreateIntegrationOperationType.type,
                CreateIntegrationWorkspaceOperationType.type,
            )
            CoreHandler().check_permissions(
                user,
                operation_name,
                workspace=target_application.workspace,
                context=context,
            )

        self._validate_permissions(
            user, target_application or integration.application, kwargs, integration
        )

        integration_type = integration.get_type()

        self._check_secret_dependencies(integration, integration_type, kwargs)

        # Capture the original and new values (in the service-level vocabulary, so
        # FK fields are stored as their ids) before `prepare_values` mutates them, so
        # the update can be undone/redone.
        original_values, new_values = extract_undo_redo_values(
            integration, kwargs, integration_type.get_action_log_excluded_fields()
        )

        if target_application is not None:
            original_values["application_id"] = integration.application_id
            new_values["application_id"] = target_application.id

        prepared_values = integration_type.prepare_values(
            kwargs,
            user,
            application=target_application or integration.application,
            instance=integration,
        )

        previous_application = (
            integration.application if target_application is not None else None
        )
        integration = self.handler.update_integration(
            integration_type,
            integration,
            application=target_application,
            allow_demotion=allow_demotion,
            **prepared_values,
        )

        integration_updated.send(
            self,
            integration=integration,
            user=user,
            previous_application=previous_application,
        )

        return UpdatedIntegration(integration, original_values, new_values)

    def delete_integration(self, user: AbstractUser, integration: IntegrationForUpdate):
        """
        Deletes an integration.

        :param user: The user trying to delete the integration.
        :param integration: The to-be-deleted integration.
        """

        application = integration.application

        self.check_integration_permission(
            user,
            integration,
            DeleteIntegrationOperationType.type,
            DeleteWorkspaceIntegrationOperationType.type,
        )

        # Soft-delete (trash) the integration so it can be restored via undo. The
        # `integration_deleted` realtime signal is emitted by the trashable item type.
        # A workspace integration is trashed in the workspace, so it's listed and
        # emptied with the workspace's trash, never with the shared application's.
        trash_application = (
            None if self.handler.is_shared_application(application) else application
        )
        TrashHandler.trash(user, application.workspace, trash_application, integration)

    def move_integration(
        self,
        user: AbstractUser,
        integration: IntegrationForUpdate,
        before: Optional[Integration] = None,
    ) -> Integration:
        """
        Moves an integration in the application before another integration. If the
        `before` integration is omitted the integration is moved at the end of the
        application.

        :param user: The user who move the integration.
        :param integration: The integration we want to move.
        :param before: The integration before which we want to move the given
            integration.
        :return: The integration with an updated order.
        """

        workspace = integration.application.workspace
        if self.handler.is_shared_application(integration.application):
            CoreHandler().check_permissions(
                user,
                OrderIntegrationsWorkspaceOperationType.type,
                workspace=workspace,
                context=workspace,
            )
        else:
            CoreHandler().check_permissions(
                user,
                UpdateIntegrationOperationType.type,
                workspace=workspace,
                context=integration,
            )

        # Check we are on the same application.
        if before and integration.application_id != before.application_id:
            raise IntegrationNotInSameApplication()

        try:
            integration = self.handler.move_integration(integration, before=before)
        except CannotCalculateIntermediateOrder:
            # If it's failing, we need to recalculate all orders then move again.
            self.recalculate_full_orders(user, integration.application)
            # Refresh the before integration as the order might have changed.
            before.refresh_from_db()
            integration = self.handler.move_integration(integration, before=before)

        integration_moved.send(self, integration=integration, before=before, user=user)

        return integration

    def recalculate_full_orders(self, user: AbstractUser, application: Application):
        """
        Recalculates the order to whole numbers of all integrations of the given
        application and send a signal.
        """

        self.handler.recalculate_full_orders(application)

        integration_orders_recalculated.send(self, application=application)
