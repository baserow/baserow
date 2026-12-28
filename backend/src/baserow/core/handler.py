import hashlib
import json
import os
import re
from collections import defaultdict
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import dataclass
from functools import partial
from io import BufferedReader, BytesIO
from pathlib import Path
from time import monotonic
from typing import IO, Any, Callable, Dict, List, NewType, Optional, Tuple, Union, cast
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser, AnonymousUser
from django.core.files.storage import Storage
from django.db import OperationalError, transaction
from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    Model,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Value,
    When,
)
from django.utils import translation
from django.utils.translation import gettext as _

import zipstream
from itsdangerous import BadSignature, URLSafeSerializer
from loguru import logger
from opentelemetry import trace
from tqdm import tqdm

from baserow.core.cache import get_cached_settings, local_cache, set_cached_settings
from baserow.core.db import specific_queryset
from baserow.core.deferred_callbacks import deferred_callback_context
from baserow.core.import_export.id_mapping import seed_id_mappings
from baserow.core.registries import plugin_registry
from baserow.core.user.identity import (
    active_identity_q,
    collaborator_q,
    load_user_types,
)
from baserow.core.user.utils import normalize_email_address
from baserow.core.user_files.exceptions import TemplateImportWithoutFilesZip
from baserow.core.user_files.template_files import template_file_owner

from .context import clear_current_workspace_id, set_current_workspace_id
from .emails import WorkspaceInvitationEmail, can_deliver_emails
from .exceptions import (
    ApplicationDoesNotExist,
    ApplicationNotInWorkspace,
    ApplicationOperationNotSupported,
    CannotChangeYourOwnWorkspaceRole,
    CannotDeleteYourselfFromWorkspace,
    DuplicateApplicationMaxLocksExceededException,
    InstanceTypeDoesNotExist,
    InvalidPermissionContext,
    InvalidWorkspaceRole,
    LastAdminOfWorkspace,
    PermissionDenied,
    PermissionException,
    TemplateDoesNotExist,
    TemplateFileDoesNotExist,
    UserNotInWorkspace,
    WorkspaceDoesNotExist,
    WorkspaceInvitationDoesNotExist,
    WorkspaceInvitationEmailMismatch,
    WorkspaceInvitationEmailNotVerified,
    WorkspaceInvitationLinkDoesNotExist,
    WorkspaceInvitationLinkPasswordRequired,
    WorkspaceInvitationLinkSignupsDisabled,
    WorkspaceUserAlreadyExists,
    WorkspaceUserDoesNotExist,
    WorkspaceUserIsLastAdmin,
    is_max_lock_exceeded_exception,
)
from .models import (
    SHARED_APPLICATION_NAME,
    WORKSPACE_USER_PERMISSION_ADMIN,
    WORKSPACE_USER_PERMISSION_MEMBER,
    Application,
    Settings,
    SharedApplication,
    Template,
    TemplateCategory,
    Workspace,
    WorkspaceInvitation,
    WorkspaceInvitationLink,
    WorkspaceUser,
)
from .operations import (
    CreateApplicationsWorkspaceOperationType,
    CreateInvitationLinkWorkspaceOperationType,
    CreateInvitationsWorkspaceOperationType,
    CreateWorkspaceOperationType,
    DeleteApplicationOperationType,
    DeleteWorkspaceInvitationLinkOperationType,
    DeleteWorkspaceInvitationOperationType,
    DeleteWorkspaceOperationType,
    DeleteWorkspaceUserOperationType,
    DuplicateApplicationOperationType,
    ListInvitationLinksWorkspaceOperationType,
    OrderApplicationsOperationType,
    ReadApplicationOperationType,
    ReadWorkspaceOperationType,
    UpdateApplicationOperationType,
    UpdateSettingsOperationType,
    UpdateWorkspaceInvitationLinkOperationType,
    UpdateWorkspaceInvitationType,
    UpdateWorkspaceOperationType,
    UpdateWorkspaceUserOperationType,
)
from .public_sharing import encode_public_access_token, is_public_access_token_valid
from .registries import (
    ImportExportConfig,
    InvitationLinkScopeType,
    application_type_registry,
    invitation_link_scope_type_registry,
    object_scope_type_registry,
    operation_type_registry,
    permission_manager_type_registry,
    subject_type_registry,
)
from .signals import (
    application_created,
    application_deleted,
    application_imported,
    application_updated,
    applications_reordered,
    before_workspace_deleted,
    before_workspace_user_deleted,
    before_workspace_user_updated,
    settings_updated,
    workspace_created,
    workspace_deleted,
    workspace_invitation_accepted,
    workspace_invitation_rejected,
    workspace_invitation_updated_or_created,
    workspace_updated,
    workspace_user_added,
    workspace_user_deleted,
    workspace_user_joined_via_invitation_link,
    workspace_user_updated,
    workspaces_reordered,
)
from .storage import get_default_storage
from .telemetry.utils import (
    baserow_trace,
    baserow_trace_handler,
    disable_instrumentation,
)
from .trash.handler import TrashHandler
from .types import (
    Actor,
    ContextObject,
    Email,
    PermissionCheck,
    PermissionObjectResult,
    Subject,
    UserEmailMapping,
)
from .utils import (
    ChildProgressBuilder,
    atomic_if_not_already,
    extract_allowed,
    find_unused_name,
    get_embedded_share_url,
    set_allowed_attrs,
)

User = get_user_model()

WorkspaceForUpdate = NewType("WorkspaceForUpdate", Workspace)

tracer = trace.get_tracer(__name__)

WORKSPACE_INVITATION_CREATED_METRIC_OBSERVATION = "workspace_invitation_created"


@dataclass
class ApplicationUpdatedResult:
    updated_application_instance: Application
    original_app_allowed_values: Dict[str, Any]
    updated_app_allowed_values: Dict[str, Any]


@baserow_trace_handler
class CoreHandler:
    @staticmethod
    def get_subjects(
        references: Iterable[tuple[str, int]],
        *,
        include_trash: bool = False,
        with_cache: bool = True,
    ) -> dict[tuple[str, int], Subject | None]:
        """Resolve typed subjects in bulk using request-local data when available.

        Missing references are cached too. Active and display-only trashed reads
        stay separate; unknown or non-persistent subject types resolve to None.
        Uncached reads neither consume nor replace the request's data snapshot.
        """
        subjects = {}
        ids_by_type = defaultdict(set)
        for type_name, subject_id in references:
            ids_by_type[type_name].add(subject_id)

        for type_name, ids in ids_by_type.items():
            load_subject = CoreHandler._get_subject_batch_loader(
                type_name, ids, include_trash
            )
            for subject_id in ids:
                subjects[(type_name, subject_id)] = (
                    local_cache.get(
                        f"subject_{type_name}_{subject_id}_{include_trash}",
                        partial(load_subject, subject_id),
                    )
                    if with_cache
                    else load_subject(subject_id)
                )
        return subjects

    @staticmethod
    def _get_subject_batch_loader(
        type_name: str, ids: set[int], include_trash: bool
    ) -> Callable[[int], Subject | None]:
        """Return a loader that fetches one subject type's batch on its first miss.

        Each loader owns its batch, so a deferred call cannot read another type's
        state.

        :param type_name: The registered subject type of the requested IDs.
        :param ids: Every ID of this type requested by the caller.
        :param include_trash: Whether trashed subjects can be resolved.
        :return: A function returning the subject for an ID, or None if missing.
        """
        loaded: dict[int, Subject] | None = None

        def load_subject(subject_id: int) -> Subject | None:
            nonlocal loaded
            if loaded is None:
                subject_type = subject_type_registry.registry.get(type_name)
                queryset = (
                    subject_type.get_queryset(include_trash=include_trash)
                    if subject_type
                    else None
                )
                loaded = (
                    {subject.id: subject for subject in queryset.filter(id__in=ids)}
                    if queryset is not None
                    else {}
                )
            return loaded.get(subject_id)

        return load_subject

    default_create_allowed_fields = ["name", "init_with_data"]
    default_update_allowed_fields = ["name"]

    def clear_context(self):
        """
        Clears the context of the current request. This is useful when the CoreHandler
        needs to set a context for a specific request, but it should be cleared after
        the request is done.
        """

        clear_current_workspace_id()

    def get_settings(self) -> Settings:
        """
        Returns a settings model instance containing all the admin configured settings.
        The result is cached in Redis and invalidated by a ``post_save`` receiver
        on the ``Settings`` model (see ``baserow.core.receivers``).

        :return: The settings instance.
        """

        cached = get_cached_settings()
        if cached is not None:
            return cached

        try:
            instance = (
                Settings.objects.all().select_related("co_branding_logo")[:1].get()
            )
        except Settings.DoesNotExist:
            instance = Settings.objects.create()

        set_cached_settings(instance)
        return instance

    def update_settings(
        self, user: User, settings_instance: Optional[Settings] = None, **kwargs
    ) -> Tuple[Settings, Dict[str, Any]]:
        """
        Updates one or more setting values if the user has staff permissions.

        :param user: The user on whose behalf the settings are updated.
        :param settings_instance: The settings, if already fetched. The update reads
            the row again, locked, so a stale instance is fine.
        :param kwargs: An dict containing the settings that need to be updated.
        :return: The updated settings instance, and the new values of the settings
            that changed, by name, a file as its id.
        """

        CoreHandler().check_permissions(
            user, UpdateSettingsOperationType.type, context=settings_instance
        )

        if not settings_instance:
            settings_instance = self.get_settings()

        fields = [
            name
            for name in [
                "allow_new_signups",
                "allow_signups_via_workspace_invitations",
                "allow_reset_password",
                "allow_global_workspace_creation",
                "account_deletion_grace_delay",
                "track_workspace_usage",
                "show_baserow_help_request",
                "co_branding_logo",
                "email_verification",
                "verify_import_signature",
                "allow_reporting_abuse",
                "user_templates_require_approval",
                "allow_user_templates",
            ]
            if name in kwargs
        ]
        with transaction.atomic():
            # The previous values are the stored ones: a cached instance can be stale.
            settings_instance = Settings.objects.select_for_update().get(
                id=settings_instance.id
            )
            old_values = self._get_settings_values(settings_instance, fields)
            set_allowed_attrs(kwargs, fields, settings_instance)
            settings_instance.save(update_fields=fields)
            settings_updated.send(
                self, user=user, settings=settings_instance, old_values=old_values
            )
        changed = {
            name: value
            for name, value in self._get_settings_values(
                settings_instance, fields
            ).items()
            if value != old_values[name]
        }
        return settings_instance, changed

    def _get_settings_values(
        self, settings_instance: Settings, fields: List[str]
    ) -> Dict[str, Any]:
        """
        The values of settings, in the form they're stored in.

        :param settings_instance: The settings.
        :param fields: The names of the settings to read.
        :return: The values of the settings by name, a file as its id.
        """

        return {
            name: Settings._meta.get_field(name).value_from_object(settings_instance)
            for name in fields
        }

    @baserow_trace(tracer, allow_nested=True)
    def check_multiple_permissions(
        self,
        checks: List[PermissionCheck],
        workspace: Optional[Workspace] = None,
        include_trash: bool = False,
        return_permissions_exceptions: bool = False,
        raise_exception: bool = False,
    ) -> Dict[PermissionCheck, Union[bool, PermissionException]]:
        """
        Given a list of permission to check, returns True for each check for which the
        triplet (actor, permission_name, scope) is allowed.

        When we check the permissions, all permission managers listed in
        `settings.PERMISSION_MANAGERS` are called successively to determine the policy
        for each given check.

        For each check, each permission manager can answer with `True` if the operation
        is permitted, False operation is disallowed and return `None` if it can't take
        a definitive answer.

        If None of the permission managers replied with a final answer for a check,
        the check is recorded as denied in the returned mapping.

        Use check_permissions(), or set raise_exception=True, if you want a denied
        permission to raise a PermissionException.

        :param checks: The list of checks to do. Each check is a triplet of
            (actor, permission_name, scope).
        :param workspace: The optional workspace in which the operations take place.
        :param include_trash: If true, then also checks if the given workspace has been
            trashed instead of raising a DoesNotExist exception.
        :param return_permissions_exceptions: When True, a denied check is recorded
            in the returned mapping as the corresponding PermissionException instance.
            Otherwise, a denied check is recorded as False.
        :param raise_exception: When True, the first PermissionException encountered
            among the denied checks is raised instead of being returned in the mapping.
        :raises PermissionException: If `raise_exception` is True and at least one
            check is denied.
        :return: A dictionary with one entry for each check of the parameter as key and
            whether the operation is allowed (True) or denied (False, or the
            PermissionException instance when return_permissions_exceptions=True)
            as value.
        """

        result = {}
        undetermined_checks = set(checks)
        load_user_types(check.actor for check in checks)

        for permission_manager_name in settings.PERMISSION_MANAGERS:
            if not undetermined_checks:
                break

            permission_manager_type = permission_manager_type_registry.get(
                permission_manager_name
            )
            supported_checks = [
                c
                for c in undetermined_checks
                if permission_manager_type.actor_is_supported(c.actor)
            ]

            manager_result = permission_manager_type.check_multiple_permissions(
                supported_checks,
                workspace=workspace,
                include_trash=include_trash,
            )

            for check, check_result in manager_result.items():
                if check_result is not None:
                    if isinstance(check_result, PermissionException) and not (
                        return_permissions_exceptions or raise_exception
                    ):
                        result[check] = False
                    else:
                        result[check] = check_result

                    undetermined_checks.remove(check)

        # Permission denied by default to all non handled check
        for undetermined_check in undetermined_checks:
            result[undetermined_check] = (
                PermissionDenied(undetermined_check.actor)
                if (return_permissions_exceptions or raise_exception)
                else False
            )

        if raise_exception:
            for check_result in result.values():
                if isinstance(check_result, PermissionException):
                    raise check_result

        return result

    @baserow_trace(tracer, allow_nested=True)
    def check_permission_for_multiple_actors(
        self,
        actors: List[Actor],
        operation_name: str,
        workspace: Optional[Workspace] = None,
        context: Optional[ContextObject] = None,
        include_trash: bool = False,
    ) -> List[Actor]:
        """
        Helper method for a common use case with multiple permission checking when you
        want to check the same permission for multiple users at once.

        :param actor: The actor who wants to execute the operation. Generally a `User`,
            but can be a `Token`.
        :param operation_name: The operation name the actor wants to execute.
        :param workspace: The optional workspace in which  the operation takes place.
        :param context: The optional object affected by the operation. For instance
            if you are updating a `Table` object, the context is this `Table` object.
        :param include_trash: If true then also checks if the given workspace has been
            trashed instead of raising a DoesNotExist exception.
        :return: The list of allowed actors.
        """

        checks = [PermissionCheck(actor, operation_name, context) for actor in actors]
        checked = self.check_multiple_permissions(
            checks, workspace, include_trash=include_trash
        )

        return [actor for (actor, _, _), result in checked.items() if result is True]

    @baserow_trace(tracer, allow_nested=True)
    def check_permissions(
        self,
        actor: Actor,
        operation_name: str,
        workspace: Optional[Workspace] = None,
        context: Optional[ContextObject] = None,
        include_trash: bool = False,
        raise_permission_exceptions: bool = True,
    ) -> bool:
        """
        Checks whether a specific Actor has the Permission to execute an Operation
        on the given Context.

        When we check a permission, all permission managers listed in
        `settings.PERMISSION_MANAGERS` are called successively until one
        gives a final answer (permitted or disallowed).

        Each permission manager can answer with `True` if the operation is permitted,
        raise a PermissionDenied subclass exception if the operation is disallowed and
        return `None` if it can't take a definitive answer.

        If None of the permission manager replied with a final answer, the operation is
        denied by default.

        :param actor: The actor who wants to execute the operation. Generally a `User`,
            but can be a `Token`.
        :param operation_name: The operation name the actor wants to execute.
        :param workspace: The optional workspace in which  the operation takes place.
        :param context: The optional object affected by the operation. For instance
            if you are updating a `Table` object, the context is this `Table` object.
        :param include_trash: If true then also checks if the given workspace has been
            trashed instead of raising a DoesNotExist exception.
        :param raise_permission_exceptions: Raise an exception when the permission is
            disallowed when `True`. Return `False` instead when `False`.
            `True` by default.
        :raise PermissionException: If the operation is disallowed.
        :return: `True` if the operation is permitted or `False` if the operation is
            disallowed AND raise_permission_exceptions is `False`.
        """

        if settings.DEBUG or settings.TESTS:
            self._ensure_context_matches_operation(context, operation_name)

        check = PermissionCheck(actor, operation_name, context)

        allowed = self.check_multiple_permissions(
            [check],
            workspace,
            include_trash=include_trash,
            return_permissions_exceptions=True,
        ).get(check, None)

        if allowed is True:
            # FIXME: Temporarily setting the current workspace ID for URL generation in
            # storage backends, enabling permission checks at download time.
            if workspace:
                set_current_workspace_id(workspace.id)
            return True

        if isinstance(allowed, PermissionException):
            if raise_permission_exceptions:
                raise allowed
            else:
                return False

        # If we get there, the result of the check is probably None so it should be
        # denied.
        if raise_permission_exceptions:
            raise PermissionDenied(actor=actor)
        else:
            return False

    def _ensure_context_matches_operation(self, context, operation_name):
        context_types = {
            t.type
            for t in object_scope_type_registry.get_all_by_model_isinstance(context)
        }
        expected_operation_context_type = operation_type_registry.get(
            operation_name
        ).context_scope_name
        if expected_operation_context_type not in context_types:
            raise InvalidPermissionContext(
                f"Incorrect context object {context} matching {context_types} provided "
                "to check_permissions call. Was expected instead one of type "
                f"{expected_operation_context_type} based on the operation type of "
                f"{operation_name}."
            )

    @baserow_trace(tracer, allow_nested=True)
    def get_permissions(
        self, actor: Actor, workspace: Optional[Workspace] = None
    ) -> List[PermissionObjectResult]:
        """
        Generates the object sent to a client to easily check the actor permissions over
        the given workspace.

        This object is generated by going over all permission managers listed in
        `settings.PERMISSION_MANAGERS` and aggregating the results in a list of dict
        containing permission manager type name and the value returned from the
        permission manager. For example:

        ```python
        [
            {
                "name": "core",
                "permissions": ["perm1", "perm2"]
            },
            {
                "name": "staff"
                "permissions": {
                    "staff_only_permissions": ["perm3", "perm4"],
                    "is_staff": True
                }
            },
            ...
        ]
        ```

        If the permission manager return value is None, it's ignored and not included
        in the final result. This permission will therefore not be checked on the
        frontend side at all.

        :param actor: The actor whom we want to compute the permission object for.
        :param workspace: The optional workspace into which we want to compute the
            permission object.
        :return: The full permission object.
        """

        result = []
        for permission_manager_name in settings.PERMISSION_MANAGERS:
            permission_manager_type = permission_manager_type_registry.get(
                permission_manager_name
            )

            perms = permission_manager_type.get_permissions_object(
                actor, workspace=workspace
            )
            if perms is not None:
                result.append(
                    PermissionObjectResult(
                        name=permission_manager_name, permissions=perms
                    )
                )

        return result

    @baserow_trace(tracer, allow_nested=True)
    def filter_queryset(
        self,
        actor: Actor,
        operation_name: str,
        queryset: QuerySet,
        workspace: Optional[Workspace] = None,
    ) -> QuerySet:
        """
        filters a given queryset accordingly to the actor permissions in the specified
        context.

        All permission managers listed in `settings.PERMISSION_MANAGERS` are called
        to let them the opportunity to filter the queryset if it's relevant for them.

        :param actor: The actor whom we want to filter the queryset for.
        :param operation_name: The list operation name we want the queryset to be
            filtered for.
        :param queryset: The queryset we want to filter. The queryset should contains
            object that are in the same `ObjectScopeType` as the one described in the
            `OperationType` corresponding to the given `operation_name`.
        :param workspace: An optional workspace into which the operation occurs.
        :return: The queryset, potentially filtered.
        """

        workspaces = [workspace] if workspace is not None else []
        return self.filter_queryset_for_workspaces(
            actor, operation_name, queryset, workspaces
        )

    def _filter_queryset_without_workspace(
        self,
        actor: Actor,
        operation_name: str,
        queryset: QuerySet,
    ) -> QuerySet:
        """
        Filters a queryset that has no workspace context, for example the list of
        workspaces itself. Every permission manager gets a single opportunity to filter
        the queryset globally via its `filter_queryset` method with `workspace=None`.

        :param actor: The actor whom we want to filter the queryset for.
        :param operation_name: The list operation name we want the queryset to be
            filtered for.
        :param queryset: The queryset to filter.
        :return: The queryset, potentially filtered.
        """

        for permission_manager_name in settings.PERMISSION_MANAGERS:
            permission_manager_type = permission_manager_type_registry.get(
                permission_manager_name
            )
            if not permission_manager_type.actor_is_supported(actor):
                continue

            filtered_queryset = permission_manager_type.filter_queryset(
                actor, operation_name, queryset, workspace=None
            )

            if filtered_queryset is None:
                continue

            # a permission can return a tuple in which case the second value
            # indicate whether it should be the last permission manager to be applied.
            # If True, then no other permission manager are applied and the queryset
            # is returned.
            if isinstance(filtered_queryset, tuple):
                queryset, stop = filtered_queryset
                if stop:
                    break
            else:
                queryset = filtered_queryset

        return queryset

    def filter_queryset_for_workspaces(
        self,
        actor: Actor,
        operation_name: str,
        queryset: QuerySet,
        workspaces: List[Workspace],
    ) -> QuerySet:
        """
        Multi workspace version of `filter_queryset`. Filters a queryset containing rows
        of the given workspaces in a single pass by asking every permission manager for
        a per workspace `WorkspaceFilterDecision` instead of calling `filter_queryset`
        once per workspace. This keeps the number of queries independent of the number
        of workspaces.

        :param actor: The actor whom we want to filter the queryset for.
        :param operation_name: The list operation name we want the queryset to be
            filtered for.
        :param queryset: The queryset to filter. It should contain objects that are in
            the same `ObjectScopeType` as the one described in the `OperationType`
            corresponding to the given `operation_name`, spanning the given workspaces.
        :param workspaces: The workspaces the rows of the queryset belong to. If empty,
            there is no workspace context and the permission managers filter the
            queryset globally instead. To keep the number of queries independent of the
            number of workspaces, the workspace instances should come from
            `get_enhanced_workspace_queryset` so their memberships and templates are
            prefetched.
        :return: The queryset, potentially filtered.
        """

        if actor is None:
            actor = AnonymousUser

        workspaces = list(workspaces)
        if not workspaces:
            return self._filter_queryset_without_workspace(
                actor, operation_name, queryset
            )

        # Workspaces for which no permission manager gave a final (`stop` or `deny`)
        # decision yet.
        pending = {workspace.id: workspace for workspace in workspaces}
        filters_per_workspace: Dict[int, List[Q]] = defaultdict(list)
        denied_workspace_ids = set()

        for permission_manager_name in settings.PERMISSION_MANAGERS:
            if not pending:
                break

            permission_manager_type = permission_manager_type_registry.get(
                permission_manager_name
            )
            if not permission_manager_type.actor_is_supported(actor):
                continue

            # The full workspace list is passed, and not only the pending ones,
            # because the queryset always spans all the workspaces and the default
            # `filter_queryset_for_workspaces` fallback relies on the list matching the
            # queryset. Decisions for already resolved workspaces are ignored below.
            decisions = permission_manager_type.filter_queryset_for_workspaces(
                actor, operation_name, queryset, workspaces
            )

            if not decisions:
                continue

            for workspace_id, decision in decisions.items():
                if workspace_id not in pending:
                    continue

                if decision.deny:
                    # Later managers can only further restrict the rows, so a denied
                    # workspace is final.
                    denied_workspace_ids.add(workspace_id)
                    filters_per_workspace.pop(workspace_id, None)
                    del pending[workspace_id]
                    continue

                if decision.q is not None:
                    filters_per_workspace[workspace_id].append(decision.q)

                if decision.stop:
                    del pending[workspace_id]

        if not filters_per_workspace and not denied_workspace_ids:
            return queryset

        if len(workspaces) == 1:
            # With a single workspace the queryset only contains its rows, so the
            # decisions can be applied directly, exactly like the per workspace
            # `filter_queryset` chain used to do.
            if denied_workspace_ids:
                return queryset.none()
            for q_filter in filters_per_workspace[workspaces[0].id]:
                queryset = queryset.filter(q_filter)
            return queryset

        if len(denied_workspace_ids) == len(workspaces):
            return queryset.none()

        # The queryset rows are partitioned per workspace via the object scope of the
        # operation, so the per workspace conditions can be combined into a single WHERE
        # clause.
        object_scope = operation_type_registry.get(operation_name).object_scope

        unrestricted_workspaces = [
            workspace
            for workspace in workspaces
            if workspace.id not in denied_workspace_ids
            and workspace.id not in filters_per_workspace
        ]

        combined_filter = Q(pk__in=[])
        if unrestricted_workspaces:
            combined_filter |= object_scope.get_filter_for_scopes(
                unrestricted_workspaces
            )

        workspaces_by_id = {workspace.id: workspace for workspace in workspaces}
        for workspace_id, q_filters in filters_per_workspace.items():
            workspace_filter = object_scope.get_filter_for_scopes(
                [workspaces_by_id[workspace_id]]
            )
            for q_filter in q_filters:
                workspace_filter &= q_filter
            combined_filter |= workspace_filter

        return queryset.filter(combined_filter)

    def get_workspace_for_update(self, workspace_id: int) -> WorkspaceForUpdate:
        return cast(
            WorkspaceForUpdate,
            self.get_workspace(
                workspace_id,
                base_queryset=Workspace.objects.select_for_update(of=("self",)),
            ),
        )

    def list_user_workspaces(
        self, user: AbstractUser, base_queryset: QuerySet[Workspace] = None
    ) -> QuerySet[Workspace]:
        """
        Returns a queryset of all workspaces the user is in.

        :param user: The user for which to get the workspaces.
        :param base_queryset: The base queryset from where to select the workspaces
            object. This can for example be used to do a `prefetch_related`.
        :return: A queryset of all workspaces the user is in.
        """

        workspace_qs = self.get_enhanced_workspace_queryset(base_queryset)
        return workspace_qs.filter(workspaceuser__user=user)

    def get_enhanced_workspace_queryset(
        self, queryset: QuerySet[Workspace] | None = None
    ) -> QuerySet[Workspace]:
        """
        Enhances the workspace queryset with additional prefetches and filters based on
        the plugins registered in the plugin registry.

        :param queryset: The Workspace queryset to enhance.
        :return: The enhanced queryset.
        """

        if queryset is None:
            queryset = Workspace.objects.all()

        queryset = queryset.prefetch_related(
            "workspaceuser_set", "template_set", "template_set__root"
        )

        for plugin in plugin_registry.registry.values():
            queryset = plugin.enhance_workspace_queryset(queryset)
        return queryset

    def get_workspace(
        self, workspace_id: int, base_queryset: QuerySet = None
    ) -> Workspace:
        """
        Selects a workspace with a given id from the database.

        :param workspace_id: The identifier of the workspace that must be returned.
        :param base_queryset: The base queryset from where to select the workspace
            object. This can for example be used to do a `prefetch_related`.
        :raises WorkspaceDoesNotExist: When the workspace with the
            provided id does not exist.
        :return: The requested workspace instance of the provided id.
        """

        workspace_qs = self.get_enhanced_workspace_queryset(base_queryset)

        try:
            workspace = workspace_qs.get(id=workspace_id)
        except Workspace.DoesNotExist:
            raise WorkspaceDoesNotExist(
                f"The workspace with id {workspace_id} does not exist."
            )

        return workspace

    def get_workspaceuser_workspace_queryset(self) -> QuerySet[WorkspaceUser]:
        """
        Returns WorkspaceUser queryset that will prefetch workspaces and their users.
        """

        from baserow.core.two_factor_auth.models import TwoFactorAuthProviderModel

        workspaceusers_with_user_and_profile = (
            WorkspaceUser.objects.select_related("user")
            .select_related("user__profile")
            .prefetch_related(
                Prefetch(
                    "user__two_factor_auth_provider",
                    queryset=specific_queryset(
                        TwoFactorAuthProviderModel.objects.all()
                    ),
                )
            )
        )
        workspaceuser_workspaces = WorkspaceUser.objects.select_related(
            "workspace"
        ).annotate(
            workspace_identity_count=Count(
                "workspace__workspaceuser",
                filter=Q(
                    workspace__workspaceuser__user__profile__user_type="identity",
                    workspace__workspaceuser__user__profile__trashed=False,
                ),
                distinct=True,
            )
        )
        workspaceuser_workspaces = workspaceuser_workspaces.prefetch_related(
            Prefetch(
                "workspace__workspaceuser_set",
                queryset=workspaceusers_with_user_and_profile,
            ),
            Prefetch(
                "workspace__workspaceuser_set",
                queryset=WorkspaceUser.objects_and_identities.filter(
                    active_identity_q("user__")
                ).select_related("user"),
                to_attr="collaborator_identity_memberships",
            ),
        )
        return workspaceuser_workspaces

    def create_workspace(self, user: User, name: str) -> WorkspaceUser:
        """
        Creates a new workspace for an existing user.

        :param user: The user that must be in the workspace.
        :param name: The name of the workspace.
        :return: The newly created WorkspaceUser object
        """

        CoreHandler().check_permissions(user, CreateWorkspaceOperationType.type)

        # In one transaction, so that `create_missing_shared_applications` never
        # finds the workspace without its shared application and creates a second.
        with transaction.atomic():
            workspace = Workspace.objects.create(name=name)
            self.create_shared_application(workspace)

        last_order = WorkspaceUser.get_last_order(user)
        workspace_user = WorkspaceUser.objects.create(
            workspace=workspace,
            user=user,
            order=last_order,
            permissions=WORKSPACE_USER_PERMISSION_ADMIN,
        )

        workspace_created.send(self, workspace=workspace, user=user)

        return workspace_user

    def create_shared_application(self, workspace: Workspace) -> SharedApplication:
        """
        Creates the shared application of a workspace, which owns its workspace
        integrations. The caller makes sure that the workspace doesn't have one yet.

        :param workspace: The workspace that gets the shared application.
        :return: The new shared application.
        """

        return SharedApplication.objects.create(
            workspace=workspace, name=SHARED_APPLICATION_NAME, order=0
        )

    def _workspaces_without_shared_application(self) -> QuerySet[Workspace]:
        """
        :return: The non-trashed workspaces that don't have a shared application.
        """

        return Workspace.objects.filter(
            ~Exists(
                SharedApplication.objects_and_trash.filter(workspace=OuterRef("pk"))
            )
        )

    def create_missing_shared_applications(
        self, workspace_ids: Iterable[int], skip_locked: bool = False
    ) -> list[SharedApplication]:
        """
        Creates the shared application of each given workspace that doesn't have one,
        because it was created before shared applications existed. Trashed workspaces
        are skipped. Each workspace row is locked while its shared application is
        looked up again and created, so concurrent calls create only one. Only short
        transactions hold that row, like renaming or trashing the workspace: a long
        import doesn't, because the foreign keys of the applications it inserts are
        checked when it commits.

        TODO ZDM: transitional, like its callers, the application listing and the
        backfill task. All are removed once a data migration has created the shared
        application of every workspace: https://github.com/baserow/baserow/issues/6758

        :param workspace_ids: The ids of the workspaces to check.
        :param skip_locked: Skips a workspace whose row another transaction has
            locked instead of waiting for it. The backfill sets it; the listing
            doesn't, because it must return the shared application.
        :return: The shared applications created.
        """

        missing_workspace_ids = list(
            self._workspaces_without_shared_application()
            .filter(id__in=workspace_ids)
            .order_by("id")
            .values_list("id", flat=True)
        )

        created = []
        for workspace_id in missing_workspace_ids:
            with transaction.atomic():
                # None when the workspace was trashed since, or with `skip_locked`
                # when another transaction holds a lock on it.
                workspace = (
                    Workspace.objects.select_for_update(
                        of=("self",), skip_locked=skip_locked
                    )
                    .filter(id=workspace_id)
                    .first()
                )
                # Looked up again under the lock: the first lookup can come from a
                # lagging read replica, and a concurrent call may have created it.
                existing = SharedApplication.objects_and_trash.filter(
                    workspace_id=workspace_id
                )
                if workspace is None or existing.exists():
                    continue
                created.append(self.create_shared_application(workspace))

        return created

    def create_all_missing_shared_applications(
        self, batch_size: int = 100, deadline: float | None = None
    ) -> int:
        """
        Creates the missing shared application of every workspace, a batch of
        workspaces at a time. Run by the transitional backfill task. A workspace
        locked by another transaction is skipped and left for the next call, so a
        call never waits on a row lock.

        TODO ZDM: removed with the backfill task,
        https://github.com/baserow/baserow/issues/6758

        :param batch_size: How many workspaces without one are looked up at a time.
        :param deadline: A `time.monotonic()` value. Once it has passed, no further
            batch is started and the workspaces left are left for the next call.
        :return: The number of shared applications created.
        """

        created_count = 0
        last_workspace_id = 0
        while True:
            # Walked by id, so that a workspace that is skipped is never looked up
            # again.
            workspace_ids = list(
                self._workspaces_without_shared_application()
                .filter(id__gt=last_workspace_id)
                .order_by("id")
                .values_list("id", flat=True)[:batch_size]
            )
            if not workspace_ids:
                if created_count:
                    logger.info(
                        "Created {} missing shared applications, none is left.",
                        created_count,
                    )
                return created_count

            if deadline is not None and monotonic() >= deadline:
                logger.info(
                    "Created {} missing shared applications, stopped at the "
                    "deadline. The next run creates the ones left.",
                    created_count,
                )
                return created_count

            created_count += len(
                self.create_missing_shared_applications(workspace_ids, skip_locked=True)
            )
            last_workspace_id = workspace_ids[-1]

    def update_workspace(
        self,
        user: AbstractUser,
        workspace: WorkspaceForUpdate,
        name: Optional[str] = None,
    ) -> Workspace:
        """
        Updates the values of a workspace if the user has admin
        permissions to the workspace.

        :param user: The user on whose behalf the change is made.
        :param workspace: The workspace instance that must be updated.
        :param name: The new name to give the workspace.
        :raises ValueError: If one of the provided parameters is invalid.
        :return: The updated workspace
        """

        if not isinstance(workspace, Workspace):
            raise ValueError("The workspace is not an instance of Workspace.")
        elif name is None:
            raise ValueError("Nothing to update.")

        CoreHandler().check_permissions(
            user,
            UpdateWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        updated_fields = []
        if name is not None:
            workspace.name = name
            updated_fields.append("name")

        workspace.save(update_fields=updated_fields)
        workspace_updated.send(
            self,
            workspace=workspace,
            user=user,
            updated_fields=updated_fields,
        )

        return workspace

    def leave_workspace(self, user, workspace):
        """
        Called when a user of workspace wants to leave a workspace.

        :param user: The user that wants to leave the workspace.
        :type user: User
        :param workspace: The workspace that the user wants to leave.
        :type workspace: Workspace
        """

        if not isinstance(workspace, Workspace):
            raise ValueError("The workspace is not an instance of Workspace.")

        self._raise_if_not_a_person(user.pk)
        try:
            workspace_user = WorkspaceUser.objects.get(user=user, workspace=workspace)
        except WorkspaceUser.DoesNotExist:
            raise UserNotInWorkspace(user, self)

        # If the current user is an admin and they are the last admin left, they are not
        # allowed to leave the workspace otherwise no one will have control over it.
        # They need to give someone else admin permissions first or they must
        # leave the workspace.
        if (
            workspace_user.permissions == WORKSPACE_USER_PERMISSION_ADMIN
            and WorkspaceUser.objects.filter(
                workspace=workspace, permissions=WORKSPACE_USER_PERMISSION_ADMIN
            )
            .exclude(user__profile__to_be_deleted=True)
            .count()
            == 1
        ):
            raise WorkspaceUserIsLastAdmin(
                "The user is the last admin left in the workspace and "
                "can therefore not leave it."
            )

        before_workspace_user_deleted.send(
            self, user=user, workspace=workspace, workspace_user=workspace_user
        )

        # If the user is not the last admin, we can safely delete the user from the
        # workspace.
        workspace_user_id = workspace_user.id
        workspace_user.delete()
        workspace_user_deleted.send(
            self,
            workspace_user_id=workspace_user_id,
            workspace_user=workspace_user,
            user=user,
        )

    def delete_workspace_by_id(self, user: AbstractUser, workspace_id: int):
        """
        Deletes a workspace by id and it's related applications instead of using an
        instance. Only if the user has admin permissions for the workspace.

        :param user: The user on whose behalf the delete is done.
        :param workspace_id: The workspace id that must be deleted.
        :raises ValueError: If one of the provided parameters is invalid.
        """

        locked_workspace = self.get_workspace_for_update(workspace_id)
        self.delete_workspace(user, locked_workspace)

    def delete_workspace(self, user: AbstractUser, workspace: WorkspaceForUpdate):
        """
        Deletes an existing workspace and related applications if the user has admin
        permissions for the workspace. The workspace can be restored after deletion
        using the trash handler.

        :param user: The user on whose behalf the delete is done.
        :type: user: User
        :param workspace: The workspace instance that must be deleted.
        :type: workspace: Workspace
        :raises ValueError: If one of the provided parameters is invalid.
        """

        if not isinstance(workspace, Workspace):
            raise ValueError("The workspace is not an instance of Workspace.")

        CoreHandler().check_permissions(
            user,
            DeleteWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        # Load the workspace users before the workspace is deleted so that we can
        # pass those along with the signal.
        workspace_id = workspace.id
        workspace_users = list(workspace.users.all())

        before_workspace_deleted.send(
            self,
            workspace_id=workspace_id,
            workspace=workspace,
            workspace_users=workspace_users,
            user=user,
        )

        TrashHandler.trash(user, workspace, None, workspace)

        workspace_deleted.send(
            self,
            workspace_id=workspace_id,
            workspace=workspace,
            workspace_users=workspace_users,
            user=user,
        )

    def order_workspaces(self, user: AbstractUser, workspace_ids: List[int]):
        """
        Changes the order of workspaces for a user.

        :param user: The user on whose behalf the ordering is done.
        :param workspace_ids: A list of workspace ids ordered the way they
            need to be ordered.
        """

        for index, workspace_id in enumerate(workspace_ids):
            WorkspaceUser.objects.filter(user=user, workspace_id=workspace_id).update(
                order=index + 1
            )
        workspaces_reordered.send(self, user=user, workspace_ids=workspace_ids)

    def get_workspaces_order(self, user: AbstractUser) -> List[int]:
        """
        Returns the order of workspaces for a user.

        :param user: The user on whose behalf the ordering is done.
        :return: A list of workspace ids ordered the way they need to be ordered.
        """

        return [
            workspace_user.workspace_id
            for workspace_user in WorkspaceUser.objects.filter(user=user).order_by(
                "order"
            )
        ]

    def get_workspace_user(self, workspace_user_id, base_queryset=None):
        """
        Fetches a workspace user object related to the provided id from the database.

        :param workspace_user_id: The identifier of the workspace user that
            must be returned.
        :type workspace_user_id: int
        :param base_queryset: The base queryset from where to select the workspace user
            object. This can for example be used to do a `select_related`.
        :type base_queryset: Queryset
        :raises WorkspaceDoesNotExist: When the workspace with the provided
            id does not exist.
        :return: The requested workspace user instance of the provided workspace_id.
        :rtype: WorkspaceUser
        """

        if base_queryset is None:
            base_queryset = WorkspaceUser.objects

        try:
            workspace_user = base_queryset.select_related("workspace").get(
                id=workspace_user_id
            )
        except WorkspaceUser.DoesNotExist:
            raise WorkspaceUserDoesNotExist(
                f"The workspace user with id {workspace_user_id} does not exist."
            )

        return workspace_user

    def get_workspace_users(
        self, workspace: Workspace, users: List[User], include_trash: bool = False
    ) -> QuerySet:
        """
        Returns a queryset to get all WorkspaceUser for the given
        workspace for all users.

        :param workspace: The workspace the WorkspaceUser must belong to.
        :param users: The user list we want the WorkspaceUsers for.
        :param include_trash: Whether or not we want to include trashed Workspace
            in the result.
        """

        workspace_user_queryset = (
            WorkspaceUser.objects_and_trash if include_trash else WorkspaceUser.objects
        )
        return workspace_user_queryset.filter(user__in=users, workspace=workspace)

    def get_users_in_workspace(self, workspace: Workspace) -> list[User]:
        wk_users = WorkspaceUser.objects.filter(workspace=workspace).select_related(
            "user"
        )
        return [wk_user.user for wk_user in wk_users]

    def get_workspace_role_uid(self, role_uid: str, workspace: Workspace) -> str:
        """Resolve a role alias using the workspace's active permission managers."""

        for manager_name in settings.PERMISSION_MANAGERS:
            manager = permission_manager_type_registry.get(manager_name)
            resolved_role_uid = manager.get_workspace_role_uid(role_uid, workspace)
            if resolved_role_uid is not None:
                return resolved_role_uid
        return role_uid

    def raise_if_invalid_workspace_role(
        self, role_uid: str, workspace: Workspace
    ) -> None:
        """
        Checks that the role uid is one of the roles available in the workspace. The
        first permission manager that answers decides, otherwise only the basic
        ADMIN and MEMBER roles are available.

        :param role_uid: The role uid stored in the `permissions` value.
        :param workspace: The workspace the role is given in.
        :raises InvalidWorkspaceRole: If the role is not available.
        """

        for permission_manager_name in settings.PERMISSION_MANAGERS:
            is_valid = permission_manager_type_registry.get(
                permission_manager_name
            ).is_workspace_role_uid_valid(role_uid, workspace)
            if is_valid is not None:
                break
        else:
            is_valid = role_uid in {
                WORKSPACE_USER_PERMISSION_ADMIN,
                WORKSPACE_USER_PERMISSION_MEMBER,
            }

        if not is_valid:
            raise InvalidWorkspaceRole(f"The role {role_uid} is not available.")

    def get_workspace_user_role_uid(self, workspace_user: WorkspaceUser) -> str:
        """
        Returns the role of a workspace member as the first permission manager that
        answers names it, which can differ from the stored `permissions` value.

        :param workspace_user: The membership of a person or an identity.
        :return: The resolved role uid.
        """

        for permission_manager_name in settings.PERMISSION_MANAGERS:
            role_uid = permission_manager_type_registry.get(
                permission_manager_name
            ).get_workspace_user_role_uid(workspace_user)
            if role_uid is not None:
                return role_uid
        return workspace_user.permissions

    def get_workspace_user_role_uids(
        self, workspace_users: List[WorkspaceUser]
    ) -> Dict[int, str]:
        """
        Bulk variant of `get_workspace_user_role_uid`.

        :param workspace_users: The memberships, possibly of different workspaces, with
            their workspace already loaded.
        :return: The resolved role uid per membership id.
        """

        role_uids = {}
        for permission_manager_name in settings.PERMISSION_MANAGERS:
            unresolved = [user for user in workspace_users if user.id not in role_uids]
            if not unresolved:
                break
            role_uids = (
                permission_manager_type_registry.get(
                    permission_manager_name
                ).get_workspace_user_role_uids(unresolved)
                | role_uids
            )
        return {user.id: user.permissions for user in workspace_users} | role_uids

    @staticmethod
    def get_stored_workspace_role_uid(role_uid: str) -> str:
        """
        Returns the value a workspace role is stored with on the membership. Builder
        is stored under its basic name, so switching permission managers keeps it.

        :param role_uid: The role uid given to a person or an identity.
        :return: The `permissions` value of the membership.
        """

        return WORKSPACE_USER_PERMISSION_MEMBER if role_uid == "BUILDER" else role_uid

    def is_workspace_role_upgrade(
        self, current_role_uid: str, new_role_uid: str, workspace: Workspace
    ) -> bool:
        """
        Checks whether the new role gives a workspace member everything their current
        role does and more. The first permission manager that answers decides,
        otherwise only becoming ADMIN is an upgrade.

        :param current_role_uid: The role uid the member currently has.
        :param new_role_uid: The role uid the member would get instead.
        :param workspace: The workspace the roles are given in.
        :return: True if the new role is an upgrade.
        """

        for permission_manager_name in settings.PERMISSION_MANAGERS:
            is_upgrade = permission_manager_type_registry.get(
                permission_manager_name
            ).is_workspace_role_upgrade(current_role_uid, new_role_uid, workspace)
            if is_upgrade is not None:
                return is_upgrade

        return (
            new_role_uid == WORKSPACE_USER_PERMISSION_ADMIN
            and current_role_uid != WORKSPACE_USER_PERMISSION_ADMIN
        )

    def update_workspace_user(
        self,
        user: AbstractUser,
        workspace_user: WorkspaceUser,
        **kwargs,
    ) -> WorkspaceUser:
        """
        Updates the values of an existing workspace user.

        :param user: The user on whose behalf the workspace user is updated.
        :param workspace_user: The workspace user that must be updated.
        :raises CannotChangeYourOwnWorkspaceRole: If the user tries to change their
            own role in the workspace.
        :raises InvalidWorkspaceRole: If the new role is not available.
        :return: The updated workspace user instance.
        """

        if not isinstance(workspace_user, WorkspaceUser):
            raise ValueError("The workspace user is not an instance of WorkspaceUser.")

        CoreHandler().check_permissions(
            user,
            UpdateWorkspaceUserOperationType.type,
            workspace=workspace_user.workspace,
            context=workspace_user,
        )

        if user.id == workspace_user.user_id:
            # Otherwise an admin could demote themselves and lose access.
            raise CannotChangeYourOwnWorkspaceRole(
                "Cannot change your own role in the workspace."
            )

        if "permissions" in kwargs:
            self.raise_if_invalid_workspace_role(
                kwargs["permissions"], workspace_user.workspace
            )

        return self.force_update_workspace_user(user, workspace_user, **kwargs)

    def force_update_workspace_user(
        self, user: Optional[AbstractUser], workspace_user: WorkspaceUser, **kwargs
    ) -> WorkspaceUser:
        """
        Forcibly updates the workspace users attributes without checking permissions
        whilst sending all the appropriate signals that an update has been done.
        """

        with atomic_if_not_already():
            self._raise_if_not_a_person(workspace_user.user_id)
            if kwargs["permissions"] != "ADMIN":
                CoreHandler.raise_if_user_is_last_admin_of_workspace(workspace_user)

            before_workspace_user_updated.send(
                self, workspace_user=workspace_user, **kwargs
            )
            permissions_before = workspace_user.permissions
            workspace_user = set_allowed_attrs(kwargs, ["permissions"], workspace_user)
            workspace_user.save()
            workspace_user_updated.send(
                self,
                workspace_user=workspace_user,
                user=user,
                permissions_before=permissions_before,
            )
            return workspace_user

    def delete_workspace_user(self, user, workspace_user):
        """
        Deletes the provided workspace user.

        :param user: The user on whose behalf the workspace user is deleted.
        :type user: User
        :param workspace_user: The workspace user that must be deleted.
        :type workspace_user: WorkspaceUser
        :raises CannotDeleteYourselfFromWorkspace; If the user tries to delete himself
            from the workspace.
        """

        if not isinstance(workspace_user, WorkspaceUser):
            raise ValueError("The workspace user is not an instance of WorkspaceUser.")

        CoreHandler().check_permissions(
            user,
            DeleteWorkspaceUserOperationType.type,
            workspace=workspace_user.workspace,
            context=workspace_user,
        )

        if user.id == workspace_user.user_id:
            raise CannotDeleteYourselfFromWorkspace(
                "Cannot delete yourself from workspace."
            )

        self._raise_if_not_a_person(workspace_user.user_id)

        before_workspace_user_deleted.send(
            self,
            user=workspace_user.user,
            workspace=workspace_user.workspace,
            workspace_user=workspace_user,
        )

        workspace_user_id = workspace_user.id
        workspace_user.delete()

        workspace_user_deleted.send(
            self,
            workspace_user_id=workspace_user_id,
            workspace_user=workspace_user,
            user=user,
        )

    def get_workspace_invitation_signer(self):
        """
        Returns the workspace invitation signer. This is for example used to create
        a url safe signed version of the invitation id which is used when sending a
        public accept link to the user.

        :return: The itsdangerous serializer.
        :rtype: URLSafeSerializer
        """

        return URLSafeSerializer(settings.SECRET_KEY, "workspace-invite")

    def _is_workspace_invitation_token(
        self, token: str | None, invitation: WorkspaceInvitation
    ) -> bool:
        """
        Returns whether the token is the signed id of the given invitation.
        """

        if not token:
            return False

        try:
            return self.get_workspace_invitation_signer().loads(token) == invitation.id
        except BadSignature:
            return False

    def send_workspace_invitation_email(self, invitation):
        """
        Sends out a workspace invitation email to the user based on the provided
        invitation instance.

        :param invitation: The invitation instance for which the email must be send.
        :type invitation: WorkspaceInvitation
        """

        signer = self.get_workspace_invitation_signer()
        signed_invitation_id = signer.dumps(invitation.id)
        public_accept_url = get_embedded_share_url(
            f"workspace-invitation/{signed_invitation_id}"
        )

        # Send the email in the language of the user that has send the invitation.
        with translation.override(invitation.invited_by.profile.language):
            email = WorkspaceInvitationEmail(
                invitation, public_accept_url, to=[invitation.email]
            )
            email.send()

    def get_workspace_invitation_by_token(self, token, base_queryset=None):
        """
        Returns the workspace invitation instance if a valid signed token of the id is
        provided. It can be signed using the signer returned by the
        `get_workspace_invitation_signer` method.

        :param token: The signed invitation id of related to the workspace invitation
            that must be fetched. Must be signed using the signer returned by the
            `get_workspace_invitation_signer`.
        :type token: str
        :param base_queryset: The base queryset from where to select the invitation.
            This can for example be used to do a `select_related`.
        :type base_queryset: Queryset
        :raises BadSignature: When the provided token has a bad signature.
        :raises WorkspaceInvitationDoesNotExist: If the invitation does not exist.
        :return: The requested workspace invitation instance related to the
            provided token.
        :rtype: WorkspaceInvitation
        """

        signer = self.get_workspace_invitation_signer()
        workspace_invitation_id = signer.loads(token)

        if base_queryset is None:
            base_queryset = WorkspaceInvitation.objects

        try:
            workspace_invitation = base_queryset.select_related(
                "workspace", "invited_by"
            ).get(id=workspace_invitation_id)
        except WorkspaceInvitation.DoesNotExist:
            raise WorkspaceInvitationDoesNotExist(
                f"The workspace invitation with id {workspace_invitation_id} "
                "does not exist."
            )

        return workspace_invitation

    def get_workspace_invitation(self, workspace_invitation_id, base_queryset=None):
        """
        Selects a workspace invitation with a given id from the database.

        :param workspace_invitation_id: The identifier of the invitation that must be
            returned.
        :type workspace_invitation_id: int
        :param base_queryset: The base queryset from where to select the invitation.
            This can for example be used to do a `select_related`.
        :type base_queryset: Queryset
        :raises WorkspaceInvitationDoesNotExist: If the invitation does not exist.
        :return: The requested field instance of the provided id.
        :rtype: WorkspaceInvitation
        """

        if base_queryset is None:
            base_queryset = WorkspaceInvitation.objects

        try:
            workspace_invitation = base_queryset.select_related(
                "workspace", "invited_by"
            ).get(id=workspace_invitation_id)
        except WorkspaceInvitation.DoesNotExist:
            raise WorkspaceInvitationDoesNotExist(
                f"The workspace invitation with id {workspace_invitation_id} "
                "does not exist."
            )

        return workspace_invitation

    def create_workspace_invitation(
        self,
        user: AbstractUser,
        workspace: Workspace,
        email: str,
        permissions: str,
    ) -> WorkspaceInvitation:
        """
        Creates a new workspace invitation for the given email address and sends out an
        email containing the invitation.

        :param user: The user on whose behalf the invitation is created.
        :param workspace: The workspace for which the user is invited.
        :param email: The email address of the person that is invited to the workspace.
            Can be an existing or not existing user.
        :param permissions: The workspace permissions that the user will get once they
            have accepted the invitation.
        :raises InvalidWorkspaceRole: If the provided permissions are not available.
        :raises UserInvalidWorkspacePermissionsError: If the user does not belong to the
            workspace or doesn't have right permissions in the workspace.
        :return: The created workspace invitation.
        """

        CoreHandler().check_permissions(
            user,
            CreateInvitationsWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        self.raise_if_invalid_workspace_role(permissions, workspace)

        email = normalize_email_address(email)

        if WorkspaceUser.objects.filter(
            workspace=workspace, user__email=email
        ).exists():
            raise WorkspaceUserAlreadyExists(
                f"The user {email} is already part of the workspace."
            )

        invitation, created = WorkspaceInvitation.objects.update_or_create(
            workspace=workspace,
            email=email,
            defaults={
                "permissions": permissions,
                "invited_by": user,
            },
        )

        try:
            invited_user = User.objects.select_related("profile").get(
                email=invitation.email
            )
        except User.DoesNotExist:
            invited_user = None

        workspace_invitation_updated_or_created.send(
            sender=self,
            invitation=invitation,
            invited_user=invited_user,
            created=created,
        )

        self.send_workspace_invitation_email(invitation)

        # Emit a sampling-independent metric observation without retaining another
        # application span in the trace. The Collector turns this short-lived span
        # into a cardinality-bounded per-user counter and then discards the span.
        tracer.start_span(
            "WorkspaceInvitation.created",
            attributes={
                "baserow.metric.observation": (
                    WORKSPACE_INVITATION_CREATED_METRIC_OBSERVATION
                ),
                "user.id": user.id,
            },
        ).end()

        return invitation

    def update_workspace_invitation(
        self, user: AbstractUser, invitation: WorkspaceInvitation, permissions: str
    ) -> WorkspaceInvitation:
        """
        Updates the permissions of an existing invitation if the user has ADMIN
        permissions to the related workspace.

        :param user: The user on whose behalf the invitation is updated.
        :param invitation: The invitation that must be updated.
        :param permissions: The new permissions of the invitation that the user must
            has after accepting.
        :raises InvalidWorkspaceRole: If the provided permissions are not available.
        :raises UserInvalidWorkspacePermissionsError: If the user does not belong to the
            workspace or doesn't have right permissions in the workspace.
        :return: The updated workspace permissions instance.
        """

        CoreHandler().check_permissions(
            user,
            UpdateWorkspaceInvitationType.type,
            workspace=invitation.workspace,
            context=invitation,
        )

        self.raise_if_invalid_workspace_role(permissions, invitation.workspace)

        invitation.permissions = permissions
        invitation.save()

        return invitation

    def delete_workspace_invitation(
        self, user: AbstractUser, invitation: WorkspaceInvitation
    ) -> None:
        """
        Deletes an existing workspace invitation if the user has ADMIN permissions to
        the related workspace.

        :param user: The user on whose behalf the invitation is deleted.
        :param invitation: The invitation that must be deleted.
        :raises UserInvalidWorkspacePermissionsError: If the user does not belong to the
            workspace or doesn't have right permissions in the workspace.
        """

        CoreHandler().check_permissions(
            user,
            DeleteWorkspaceInvitationOperationType.type,
            workspace=invitation.workspace,
            context=invitation,
        )

        invitation.delete()

    def reject_workspace_invitation(self, user, invitation):
        """
        Rejects a workspace invitation by deleting the invitation so that can't be
        reused again. It can only be rejected if the invitation was addressed to the
        email address of the user.

        :param user: The user who wants to reject the invitation.
        :type user: User
        :param invitation: The invitation that must be rejected.
        :type invitation: WorkspaceInvitation
        :raises WorkspaceInvitationEmailMismatch: If the invitation email does not match
            the one of the user.
        """

        if user.username != invitation.email:
            raise WorkspaceInvitationEmailMismatch(
                "The email address of the invitation does not match the one of the "
                "user."
            )

        workspace_invitation_rejected.send(
            sender=self, invitation=invitation, user=user
        )

        invitation.delete()

    def add_user_to_workspace(
        self,
        workspace: Workspace,
        user: AbstractUser,
        permissions: str = WORKSPACE_USER_PERMISSION_MEMBER,
    ) -> WorkspaceUser:
        """
        Adds a user to the workspace by creating the appropriate `WorkspaceUser`.
        If the user is already a member of the workspace the existing membership is
        returned unchanged, so their permissions are never overwritten.

        :param workspace: the workspace in which we want to add the user.
        :param user: the user we want to add.
        :param permissions: the permissions of the user in this workspace. 'member' by
            default if not specified.
        :raises ValueError: When the user is not a person.
        :return: The created or existing `WorkspaceUser` object.
        """

        self._raise_if_not_a_person(user.pk)
        workspace_user, created = WorkspaceUser.objects.get_or_create(
            user=user,
            workspace=workspace,
            defaults={
                "order": WorkspaceUser.get_last_order(user),
                "permissions": permissions,
            },
        )

        if created:
            workspace_user_added.send(
                self,
                workspace_user_id=workspace_user.id,
                workspace_user=workspace_user,
                user=user,
            )

        return workspace_user

    def accept_workspace_invitation(
        self,
        user: User,
        invitation: WorkspaceInvitation,
        token: str | None = None,
    ) -> WorkspaceUser:
        """
        Accepts a workspace invitation by adding the user to the correct workspace with
        the right permissions. It can only be accepted if the invitation was
        addressed to the email address of the user, and if the user either provides
        the token from the invitation email or has a verified email address. The
        latter is only required when this instance can deliver emails, because
        otherwise neither the invitation nor a verification email arrives. Because
        the invitation has been accepted it can then be deleted. If the user is
        already a member of the workspace the invitation is consumed without changing
        their existing permissions, so a stale invitation can never lower an existing
        member's role.

        :param user: The user who has accepted the invitation.
        :param invitation: The invitation that must be accepted.
        :param token: The signed invitation id from the invitation email. It proves
            that the user received the email, so their email address is marked as
            verified.
        :raises WorkspaceInvitationEmailMismatch: If the invitation email does not match
            the one of the user.
        :raises WorkspaceInvitationEmailNotVerified: If no valid token is provided,
            the email address of the user is not verified and this instance can
            deliver emails.
        :return: The workspace user relationship related to the invite.
        """

        if user.username != invitation.email:
            raise WorkspaceInvitationEmailMismatch(
                "The email address of the invitation does not match the one of the "
                "user."
            )

        profile = user.profile
        if self._is_workspace_invitation_token(token, invitation):
            if not profile.email_verified:
                profile.email_verified = True
                profile.save(update_fields=["email_verified"])
        elif not profile.email_verified and can_deliver_emails():
            raise WorkspaceInvitationEmailNotVerified(
                "The invitation can only be accepted with the token from the "
                "invitation email or with a verified email address."
            )

        workspace_user = self.add_user_to_workspace(
            invitation.workspace, user, permissions=invitation.permissions
        )

        workspace_invitation_accepted.send(
            sender=self, invitation=invitation, user=user
        )
        invitation.delete()

        return workspace_user

    def get_workspace_invitation_link(
        self, invitation_link_id: int, base_queryset: Optional[QuerySet] = None
    ) -> WorkspaceInvitationLink:
        """
        Selects a workspace invitation link with a given id from the database. By
        default only links to the workspace itself are selected, links to an object
        of the workspace are managed where the roles on that object are.

        :param invitation_link_id: The identifier of the link that must be returned.
        :param base_queryset: The base queryset from where to select the link.
        :raises WorkspaceInvitationLinkDoesNotExist: If the link does not exist.
        :return: The requested workspace invitation link.
        """

        if base_queryset is None:
            base_queryset = WorkspaceInvitationLink.objects.filter(
                scope_type__isnull=True
            )

        try:
            return base_queryset.select_related("workspace").get(id=invitation_link_id)
        except WorkspaceInvitationLink.DoesNotExist as e:
            raise WorkspaceInvitationLinkDoesNotExist(
                f"The workspace invitation link with id {invitation_link_id} does "
                "not exist."
            ) from e

    def invitation_link_signups_allowed(self) -> bool:
        """
        Whether the instance settings let new people sign up through an invitation
        link, which links need to be created or used.
        """

        settings = self.get_settings()
        return bool(
            settings.allow_new_signups
            or settings.allow_signups_via_workspace_invitations
        )

    def get_workspace_invitation_link_by_slug(
        self,
        slug: str,
        access_token: Optional[str] = None,
        check_password: bool = True,
    ) -> WorkspaceInvitationLink:
        """
        Returns the workspace invitation link of the given slug, which is what the
        public link URL contains. Links of a trashed workspace can't be used, and
        no link can be used while the instance doesn't let anyone sign up through
        it. The links are kept, so they work again once signups are allowed.

        A password protected link is only returned with the access token handed
        out for its password, see `encode_invitation_link_access_token`.

        :param slug: The slug of the link.
        :param access_token: The token handed out for the password of the link.
        :param check_password: Whether a password protected link requires the
            token. Only the endpoint that checks the password itself skips it.
        :raises WorkspaceInvitationLinkDoesNotExist: If no usable link has the slug.
        :raises WorkspaceInvitationLinkPasswordRequired: If the link is password
            protected and the token is missing or invalid.
        :return: The workspace invitation link.
        """

        if not self.invitation_link_signups_allowed():
            raise WorkspaceInvitationLinkDoesNotExist(
                "Invitation links can't be used while signups are disabled."
            )

        try:
            invitation_link = WorkspaceInvitationLink.objects.select_related(
                "workspace", "created_by", "scope_type"
            ).get(slug=slug, workspace__trashed=False)
        except WorkspaceInvitationLink.DoesNotExist as e:
            raise WorkspaceInvitationLinkDoesNotExist(
                "The workspace invitation link does not exist."
            ) from e

        if invitation_link.scope_type_id is not None:
            scope_type = self.get_invitation_link_scope_type(invitation_link)
            if scope_type is None or not scope_type.is_usable(invitation_link):
                raise WorkspaceInvitationLinkDoesNotExist(
                    "The object of the workspace invitation link can't be joined."
                )

        if (
            check_password
            and invitation_link.has_password
            and not self.is_invitation_link_access_token_valid(
                invitation_link, access_token
            )
        ):
            raise WorkspaceInvitationLinkPasswordRequired(
                "The workspace invitation link is password protected."
            )

        return invitation_link

    def encode_invitation_link_access_token(
        self, invitation_link: WorkspaceInvitationLink
    ) -> str:
        """
        Returns the token that grants access to a password protected link. It is
        tied to the slug and the password of the link, so changing the password
        invalidates every token handed out before.

        :param invitation_link: The password protected link.
        :return: The access token.
        """

        return encode_public_access_token(
            invitation_link.slug, invitation_link.password
        )

    def is_invitation_link_access_token_valid(
        self, invitation_link: WorkspaceInvitationLink, access_token: Optional[str]
    ) -> bool:
        if not access_token:
            return False
        return is_public_access_token_valid(
            invitation_link.slug, invitation_link.password, access_token
        )

    def get_invitation_link_scope_type(
        self, invitation_link: WorkspaceInvitationLink
    ) -> Optional[InvitationLinkScopeType]:
        """
        Returns the type that handles the object an invitation link targets.

        :param invitation_link: A link that targets an object of the workspace.
        :return: The type of the object of the link, or None if links can't target
            objects of that type, for example because the module that handles them
            isn't installed.
        """

        model_class = invitation_link.scope_type.model_class()
        if model_class is None:
            return None
        try:
            object_scope_type = object_scope_type_registry.get_by_model(model_class)
            return invitation_link_scope_type_registry.get(object_scope_type.type)
        except InstanceTypeDoesNotExist:
            return None

    def list_workspace_invitation_links(
        self, user: AbstractUser, workspace: Workspace
    ) -> QuerySet[WorkspaceInvitationLink]:
        """
        Returns the invitation links to the workspace itself if the user is allowed
        to manage them. Links to an object of the workspace aren't included.

        :param user: The user on whose behalf the links are listed.
        :param workspace: The workspace of which the links must be returned.
        :raises PermissionException: If the user isn't allowed to list the links.
        :return: The invitation links of the workspace.
        """

        CoreHandler().check_permissions(
            user,
            ListInvitationLinksWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        return WorkspaceInvitationLink.objects.filter(
            workspace=workspace, scope_type__isnull=True
        ).select_related("workspace")

    def list_manageable_workspace_invitation_links(
        self, user: AbstractUser, workspace: Workspace
    ) -> List[WorkspaceInvitationLink]:
        """
        Returns every invitation link of the workspace that the user is allowed to
        manage: the links to the workspace itself and the links to an object of
        the workspace, like a table or a team. A link is included when the user
        passes the same permission checks that guard changing and deleting it.
        Links whose object can't be managed anymore, because it was trashed or
        its type isn't available, are left out.

        :param user: The user on whose behalf the links are listed.
        :param workspace: The workspace of which the links must be returned.
        :raises UserNotInWorkspace: If the user isn't a member of the workspace.
        :return: The links the user can manage, oldest first.
        """

        CoreHandler().check_permissions(
            user,
            ReadWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        invitation_links = (
            WorkspaceInvitationLink.objects.filter(workspace=workspace)
            .select_related("workspace", "scope_type")
            .prefetch_related("scope")
            .order_by("id")
        )

        # Each type of object checks all its links at once whether they are usable.
        scope_type_per_link = {}
        links_per_scope_type = defaultdict(list)
        for invitation_link in invitation_links:
            if invitation_link.scope_type_id is not None:
                scope_type = self.get_invitation_link_scope_type(invitation_link)
                if scope_type is not None:
                    scope_type_per_link[invitation_link.id] = scope_type
                    links_per_scope_type[scope_type].append(invitation_link)
        usable_link_ids = {
            link.id
            for scope_type, links in links_per_scope_type.items()
            for link in scope_type.get_usable_invitation_links(links)
        }

        checks_per_link = []
        for invitation_link in invitation_links:
            if invitation_link.scope_type_id is None:
                checks = [
                    PermissionCheck(
                        user, ListInvitationLinksWorkspaceOperationType.type, workspace
                    )
                ]
            elif invitation_link.id in usable_link_ids:
                checks = scope_type_per_link[
                    invitation_link.id
                ].get_manage_permission_checks(user, invitation_link)
            else:
                continue
            checks_per_link.append((invitation_link, checks))

        results = self.check_multiple_permissions(
            [check for _, checks in checks_per_link for check in checks],
            workspace=workspace,
        )

        return [
            invitation_link
            for invitation_link, checks in checks_per_link
            if checks and all(results.get(check) is True for check in checks)
        ]

    def get_invitation_links_scope_data(
        self, invitation_links: List[WorkspaceInvitationLink]
    ) -> Dict[int, Dict[str, Any]]:
        """
        Returns what the frontend needs to show the object of each link that
        targets one, like its name, by link id. Each type of object gives its own
        data, in one go for all its links.

        :param invitation_links: Links with their `scope` loaded.
        :return: A dict with the data of the object of each link, by link id.
        """

        links_per_scope_type = defaultdict(list)
        for invitation_link in invitation_links:
            if invitation_link.scope_type_id is None:
                continue
            scope_type = self.get_invitation_link_scope_type(invitation_link)
            if scope_type is not None:
                links_per_scope_type[scope_type].append(invitation_link)

        scope_data = {}
        for scope_type, links in links_per_scope_type.items():
            scope_data.update(scope_type.get_scope_data(links))
        return scope_data

    def create_workspace_invitation_link(
        self,
        user: AbstractUser,
        workspace: Workspace,
        permissions: str,
        name: str = "",
    ) -> WorkspaceInvitationLink:
        """
        Creates a new permanent link that anyone can use to join the workspace with
        the given permissions.

        :param user: The user on whose behalf the link is created.
        :param workspace: The workspace that people join through the link.
        :param permissions: The workspace permissions people get when joining.
        :param name: A name that reminds the admins what the link is for.
        :raises PermissionException: If the user isn't allowed to create links.
        :raises InvalidWorkspaceRole: If the provided permissions are not available.
        :raises WorkspaceInvitationLinkSignupsDisabled: If the instance settings
            don't let anyone sign up through the link.
        :return: The created workspace invitation link.
        """

        CoreHandler().check_permissions(
            user,
            CreateInvitationLinkWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        if not self.invitation_link_signups_allowed():
            raise WorkspaceInvitationLinkSignupsDisabled(
                "Invitation links can't be created while signups are disabled."
            )

        self.raise_if_invalid_workspace_role(permissions, workspace)

        return WorkspaceInvitationLink.objects.create(
            workspace=workspace, created_by=user, permissions=permissions, name=name
        )

    def update_workspace_invitation_link(
        self,
        user: AbstractUser,
        invitation_link: WorkspaceInvitationLink,
        permissions: str | None = None,
        name: str | None = None,
        password: str | None = None,
    ) -> WorkspaceInvitationLink:
        """
        Changes the name of the link, the permissions that people get when joining
        through it or its password. It doesn't change the permissions of people who
        already joined.

        :param user: The user on whose behalf the link is updated.
        :param invitation_link: The link that must be updated.
        :param permissions: The new workspace permissions of the link, if they
            change.
        :param name: The new name of the link, if it changes.
        :param password: The new password of the link, or an empty string to
            remove it. Changing it invalidates the access tokens handed out for
            the previous password.
        :raises PermissionException: If the user isn't allowed to update the link.
        :raises InvalidWorkspaceRole: If the provided permissions are not available.
        :return: The updated workspace invitation link.
        """

        CoreHandler().check_permissions(
            user,
            UpdateWorkspaceInvitationLinkOperationType.type,
            workspace=invitation_link.workspace,
            context=invitation_link,
        )

        update_fields = ["updated_on"]
        if permissions is not None:
            self.raise_if_invalid_workspace_role(permissions, invitation_link.workspace)
            invitation_link.permissions = permissions
            update_fields.append("permissions")
        if name is not None:
            invitation_link.name = name
            update_fields.append("name")
        if password is not None:
            invitation_link.set_password(password)
            update_fields.append("password")
        invitation_link.save(update_fields=update_fields)

        return invitation_link

    def delete_workspace_invitation_link(
        self, user: AbstractUser, invitation_link: WorkspaceInvitationLink
    ) -> None:
        """
        Deletes a workspace invitation link, after which it can't be used anymore.

        :param user: The user on whose behalf the link is deleted.
        :param invitation_link: The link that must be deleted.
        :raises PermissionException: If the user isn't allowed to delete the link.
        """

        CoreHandler().check_permissions(
            user,
            DeleteWorkspaceInvitationLinkOperationType.type,
            workspace=invitation_link.workspace,
            context=invitation_link,
        )

        invitation_link.delete()

    def _invitation_link_raises_permissions(
        self, permissions: str, invitation_link: WorkspaceInvitationLink
    ) -> bool:
        return permissions != invitation_link.permissions and (
            self.is_workspace_role_upgrade(
                permissions, invitation_link.permissions, invitation_link.workspace
            )
        )

    def get_permissions_raised_by_invitation_link(
        self, user: AbstractUser, invitation_link: WorkspaceInvitationLink
    ) -> Optional[str]:
        """
        Returns the current permissions of a member of the workspace of the link
        when joining through the link would raise them. For a link to an object of
        the workspace, these are the permissions the member has on that object.

        :param user: The user who opened the link, possibly anonymous.
        :param invitation_link: The link the user opened.
        :return: The current permissions of the member, or None if the user isn't a
            member or joining wouldn't change their permissions.
        """

        if not user.is_authenticated:
            return None

        permissions = (
            WorkspaceUser.objects.filter(
                user=user, workspace_id=invitation_link.workspace_id
            )
            .values_list("permissions", flat=True)
            .first()
        )
        if permissions is None:
            return None

        if invitation_link.scope_type_id is not None:
            return self.get_invitation_link_scope_type(invitation_link).get_raised_role(
                user, invitation_link
            )

        if not self._invitation_link_raises_permissions(permissions, invitation_link):
            return None
        return permissions

    def invitation_link_adds_member(
        self, user: AbstractUser, invitation_link: WorkspaceInvitationLink
    ) -> bool:
        """
        Whether joining through a link to an object of the workspace would add a
        member of the workspace to that object, like a team they aren't in yet.

        :param user: The user who opened the link, possibly anonymous.
        :param invitation_link: The link the user opened.
        :return: True if the user is a member and joining would add them to the
            object of the link.
        """

        if not user.is_authenticated or invitation_link.scope_type_id is None:
            return False

        if not WorkspaceUser.objects.filter(
            user=user, workspace_id=invitation_link.workspace_id
        ).exists():
            return False

        scope_type = self.get_invitation_link_scope_type(invitation_link)
        return scope_type is not None and scope_type.adds_member(user, invitation_link)

    def join_workspace_via_invitation_link(
        self, user: AbstractUser, invitation_link: WorkspaceInvitationLink
    ) -> WorkspaceUser:
        """
        Adds the user to the workspace of the link with the permissions of the
        link. Someone who is already a member gets the permissions of the link when
        they are an upgrade, and otherwise keeps their current permissions. A link
        to an object of the workspace gives its permissions on that object only,
        and with the same rule: they're never lowered. A link that adds members
        to its object, like a team, adds anyone who isn't in it yet, which can
        change their access to what the object gives access to, and lower it.

        :param user: The user who joins the workspace.
        :param invitation_link: The link the user joins through.
        :return: The workspace user of the user in the workspace of the link.
        """

        if invitation_link.scope_type_id is not None:
            scope_type = self.get_invitation_link_scope_type(invitation_link)
            workspace_user = self.add_user_to_workspace(
                invitation_link.workspace,
                user,
                permissions=scope_type.get_newcomer_permissions(invitation_link),
            )
            # A link can raise the role of a member on its object, but never
            # lowers it. A link that adds members to its object, like a team,
            # adds anyone who isn't in it yet, even if the role of the object
            # gives them less access somewhere.
            if scope_type.get_raised_role(
                user, invitation_link
            ) is not None or scope_type.adds_member(user, invitation_link):
                scope_type.give_role(user, invitation_link)
        else:
            workspace_user = self.add_user_to_workspace(
                invitation_link.workspace,
                user,
                permissions=invitation_link.permissions,
            )
            # A link can raise the role of a member, but never lowers it.
            if self._invitation_link_raises_permissions(
                workspace_user.permissions, invitation_link
            ):
                workspace_user = self.force_update_workspace_user(
                    user, workspace_user, permissions=invitation_link.permissions
                )

        workspace_user_joined_via_invitation_link.send(
            sender=self,
            invitation_link=invitation_link,
            user=user,
            workspace_user=workspace_user,
        )

        return workspace_user

    def get_workspace_collaborators(
        self, workspace: Workspace | int | None, include_identities: bool = False
    ) -> QuerySet[User]:
        """
        Returns the users who can be assigned or mentioned in a workspace.

        :param workspace: The workspace or its ID. None, as in an import without a
            workspace, has no collaborators.
        :param include_identities: Whether the active identities of the workspace
            are returned along with its human members.
        :return: The collaborators, with their profile loaded.
        """

        if workspace is None:
            return User.objects.none()
        return User.objects_and_identities.filter(
            collaborator_q(include_identities), workspaceuser__workspace=workspace
        ).select_related("profile")

    @classmethod
    def get_user_email_mapping(
        cls, workspace_id: int, only_emails: list[Email]
    ) -> UserEmailMapping:
        """
        Returns the people and identities of a workspace by email, so a copy can
        resolve the users its rows are attributed to.

        :param workspace_id: The workspace the copy is imported into.
        :param only_emails: Limits the mapping to these emails when not empty.
        :return: The member of the workspace for each email.
        """

        workspace_users = WorkspaceUser.objects_and_identities.filter(
            workspace_id=workspace_id
        ).select_related("user__profile")

        if only_emails:
            workspace_users = workspace_users.filter(user__email__in=only_emails)

        return {
            workspace_user.user.email: workspace_user.user
            for workspace_user in workspace_users
        }

    def get_application(
        self,
        application_id: int,
        base_queryset: Optional[QuerySet] = None,
    ) -> Application:
        """
        Selects an application with a given id from the database.

        :param application_id: The identifier of the application that must be returned.
        :param base_queryset: The base queryset from where to select the application
            object. This can for example be used to do a `select_related`.
        :raises ApplicationDoesNotExist: When the application with the provided id
            does not exist.
        :return: The requested application instance of the provided id.
        """

        if base_queryset is None:
            base_queryset = Application.objects

        try:
            application = (
                base_queryset.select_related("workspace")
                .exclude(workspace__trashed=True)
                .get(id=application_id)
            )
        except Application.DoesNotExist as e:
            raise ApplicationDoesNotExist(
                f"The application with id {application_id} does not exist."
            ) from e

        return application

    def get_application_for_url(self, url) -> Application | None:
        """
        Returns the application instance related to the given URL if any.

        :param url: the url to search the application for.
        """

        for app_type in application_type_registry.get_all():
            if found_id := app_type.get_application_id_for_url(url):
                return self.get_application(found_id)

        return None

    def list_applications_in_workspace(
        self,
        workspace: Workspace,
        base_queryset: Optional[QuerySet] = None,
    ) -> QuerySet[Application]:
        """
        Return a list of applications in a workspace.

        :param workspace_id: The workspace to list the applications from.
        :param base_queryset: The base queryset from where to select the application
        :return: A list of applications in the workspace.
        """

        return self.list_applications_in_workspaces([workspace], base_queryset)

    def list_applications_in_workspaces(
        self,
        workspaces: List[Workspace],
        base_queryset: Optional[QuerySet] = None,
    ) -> QuerySet[Application]:
        """
        Return a list of applications of multiple workspaces in a single queryset. The
        result is ordered by workspace id first, regardless of the order of the given
        workspaces, so it equals concatenating the per workspace listings for workspaces
        sorted by id.

        A workspace created before shared applications existed gets its shared
        application here if the backfill task hasn't reached it yet, because the
        frontend learns the shared application's id from this listing.

        :param workspaces: The workspaces to list the applications from.
        :param base_queryset: The base queryset from where to select the applications.
        :return: A queryset of applications in the workspaces.
        """

        # TODO ZDM: remove with https://github.com/baserow/baserow/issues/6758
        self.create_missing_shared_applications(
            [workspace.id for workspace in workspaces]
        )

        if base_queryset is None:
            base_queryset = Application.objects

        return (
            base_queryset.filter(workspace__in=workspaces, workspace__trashed=False)
            .select_related("workspace")
            .order_by("workspace_id", "order", "id")
        )

    def filter_specific_applications(
        self,
        queryset: QuerySet[Application],
        per_content_type_queryset_hook: Optional[
            Callable[[Model, QuerySet], QuerySet]
        ] = None,
    ) -> QuerySet[Application]:
        if per_content_type_queryset_hook is None:
            per_content_type_queryset_hook = lambda model, qs: (
                application_type_registry.get_by_model(model).enhance_queryset(qs)
            )
        return specific_queryset(queryset, per_content_type_queryset_hook)

    def get_pending_counts_per_user_and_application(
        self,
        users: Iterable[AbstractUser | AnonymousUser],
        applications: Iterable[Application],
    ) -> dict[int, dict[int, int]]:
        """
        Asks each application type how many things wait for the users in its
        applications, with one call per type whatever the number of users and
        applications.

        :param users: The users to count for. Nothing waits for an anonymous
            visitor of a template, so they are left out.
        :param applications: The applications to count in, of any type.
        :return: The count per application id, per user id. Users and applications
            with nothing waiting may be left out.
        """

        signed_in = [user for user in users if user.is_authenticated]
        if not signed_in:
            return {}

        applications_per_model: dict[type[Application], list[Application]] = (
            defaultdict(list)
        )
        for application in applications:
            applications_per_model[application.specific_class].append(application)

        pending_counts: dict[int, dict[int, int]] = defaultdict(dict)
        for model, model_applications in applications_per_model.items():
            application_type = application_type_registry.get_by_model(model)
            counts = application_type.get_pending_counts(signed_in, model_applications)
            for user_id, user_counts in counts.items():
                pending_counts[user_id].update(user_counts)
        return dict(pending_counts)

    def create_application(
        self,
        user: AbstractUser,
        workspace: Workspace,
        type_name: str,
        init_with_data: bool = False,
        **kwargs,
    ) -> Application:
        """
        Creates a new application based on the provided type.

        :param user: The user on whose behalf the application is created.
        :param workspace: The workspace that the application instance belongs to.
        :param type_name: The type name of the application. ApplicationType can be
            registered via the ApplicationTypeRegistry.
        :param init_with_data: Whether the application should be initialized with
            some default data. Defaults to False.
        :param kwargs: Additional parameters to pass to the application creation.
        :return: The created application instance.
        """

        CoreHandler().check_permissions(
            user,
            CreateApplicationsWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        application_type = application_type_registry.get(type_name)
        allowed_values = extract_allowed(
            kwargs, self.default_create_allowed_fields + application_type.allowed_fields
        )
        prepared_values = application_type.prepare_value_for_db(allowed_values)

        application = application_type.create_application(
            user, workspace, init_with_data=init_with_data, **prepared_values
        )

        application_type.after_create(application, kwargs)

        application_created.send(self, application=application, user=user)
        return application

    def find_unused_application_name(
        self, workspace_id: int, proposed_name: str
    ) -> str:
        """
        Finds an unused name for an application.

        :param workspace_id: The workspace id that the application belongs to.
        :param proposed_name: The name that is proposed to be used.
        :return: A unique name to use.
        """

        existing_applications_names = Application.objects.filter(
            workspace_id=workspace_id, workspace__trashed=False
        ).values_list("name", flat=True)
        return find_unused_name(
            [proposed_name], existing_applications_names, max_length=255
        )

    def update_application(
        self, user: AbstractUser, application: Application, **kwargs
    ) -> ApplicationUpdatedResult:
        """
        Updates an existing application instance.

        :param user: The user on whose behalf the application is updated.
        :param application: The application instance that needs to be updated.
        :param kwargs: Additional parameters to pass to the application update.
        :raises ApplicationOperationNotSupported: When the application type isn't
            managed by users, like the shared application.
        :return: The updated application instance.
        """

        CoreHandler().check_permissions(
            user,
            UpdateApplicationOperationType.type,
            workspace=application.workspace,
            context=application,
        )

        application_type = application_type_registry.get_by_model(application)
        if not application_type.is_user_managed:
            raise ApplicationOperationNotSupported()

        allowed_values = extract_allowed(
            kwargs, self.default_update_allowed_fields + application_type.allowed_fields
        )
        prepared_values = application_type.prepare_value_for_db(
            allowed_values, application
        )

        original_allowed_values = {
            allowed_value: getattr(application, allowed_value)
            for allowed_value in prepared_values
        }

        for key, value in prepared_values.items():
            setattr(application, key, value)

        application.save()

        application_type.after_update(application, kwargs)

        application_updated.send(self, application=application, user=user)

        return ApplicationUpdatedResult(
            updated_application_instance=application,
            original_app_allowed_values=original_allowed_values,
            updated_app_allowed_values=allowed_values,
        )

    def duplicate_application(
        self,
        user: AbstractUser,
        application: Application,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ) -> Application:
        """
        Duplicates an existing application instance.

        :param user: The user on whose behalf the application is duplicated.
        :param application: The application instance that needs to be duplicated.
        :param progress_builder: If provided will be used to build a child progress bar
            and report on this methods progress to the parent of the progress_builder.
        :raises ApplicationOperationNotSupported: When the application type isn't
            managed by users, like the shared application.
        :return: The new (duplicated) application instance.
        """

        workspace = application.workspace

        CoreHandler().check_permissions(
            user,
            DuplicateApplicationOperationType.type,
            workspace=application.workspace,
            context=application,
        )

        if not application.get_type().is_user_managed:
            raise ApplicationOperationNotSupported()

        start_progress, export_progress, import_progress = 10, 30, 60
        progress = ChildProgressBuilder.build(progress_builder, child_total=100)
        progress.increment(by=start_progress)

        duplicate_import_export_config = ImportExportConfig(
            include_permission_data=True,
            reduce_disk_space_usage=False,
            is_duplicate=True,
            exclude_sensitive_data=False,
            copied_by=user,
            rows_in_temporary_file=True,
        )
        # export the application
        specific_application = application.specific
        application_type = application_type_registry.get_by_model(specific_application)
        try:
            serialized = application_type.export_serialized(
                specific_application, duplicate_import_export_config
            )
        except OperationalError as e:
            # Detect if this `OperationalError` is due to us exceeding the
            # lock count in `max_locks_per_transaction`. If it is, we'll
            # raise a different exception so that we can catch this scenario.

            if is_max_lock_exceeded_exception(e):
                raise DuplicateApplicationMaxLocksExceededException()
            raise e

        progress.increment(by=export_progress)

        # Set a new unique name for the new application
        serialized["name"] = self.find_unused_application_name(
            workspace.id, serialized["name"]
        )
        serialized["order"] = application_type.model_class.get_last_order(workspace)

        # import it back as a new application
        id_mapping: Dict[str, Any] = {}
        with deferred_callback_context():
            new_application_clone = application_type.import_serialized(
                workspace,
                serialized,
                duplicate_import_export_config,
                id_mapping,
                progress_builder=progress.create_child_builder(
                    represents_progress=import_progress
                ),
            )

        # broadcast the application_created signal
        application_created.send(
            self,
            application=new_application_clone,
            user=user,
            type_name=application_type.type,
        )

        return new_application_clone

    def order_applications(
        self, user: AbstractUser, workspace: Workspace, order: List[int]
    ) -> List[int]:
        """
        Updates the order of the applications in the given workspace. The order of the
        applications that are not in the `order` parameter set to `0`.

        :param user: The user on whose behalf the tables are ordered.
        :param workspace: The workspace of which the applications must be updated.
        :param order: A list containing the application ids in the desired order.
        :raises ApplicationNotInWorkspace: If one of the applications ids in the order
            does not belong to the database.
        :return: The old order of application ids.
        """

        CoreHandler().check_permissions(
            user,
            OrderApplicationsOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        all_applications = Application.objects.filter(
            workspace_id=workspace.id
        ).order_by("order")

        users_applications = CoreHandler().filter_queryset(
            user,
            ReadApplicationOperationType.type,
            all_applications,
            workspace=workspace,
        )

        users_application_ids = list(users_applications.values_list("id", flat=True))

        # Check that all ordered ids can be ordered by the user
        for application_id in order:
            if application_id not in users_application_ids:
                raise ApplicationNotInWorkspace(application_id)

        new_order = Application.order_objects(all_applications, order)

        applications_reordered.send(
            self, workspace=workspace, order=new_order, user=user
        )

        return users_application_ids

    def delete_application(self, user: AbstractUser, application: Application):
        """
        Deletes an existing application instance if the user has access to the
        related workspace. The `application_deleted` signal is also called.

        :param user: The user on whose behalf the application is deleted.
        :param application: The application instance that needs to be deleted.
        :raises ValueError: If one of the provided parameters is invalid.
        :raises ApplicationOperationNotSupported: When the application type isn't
            managed by users, like the shared application.
        """

        if not isinstance(application, Application):
            raise ValueError("The application is not an instance of Application")

        CoreHandler().check_permissions(
            user,
            DeleteApplicationOperationType.type,
            workspace=application.workspace,
            context=application,
        )

        if not application.get_type().is_user_managed:
            raise ApplicationOperationNotSupported()

        application_id = application.id
        TrashHandler.trash(
            user, application.workspace, application, application.specific
        )

        application_deleted.send(
            self, application_id=application_id, application=application, user=user
        )

    def export_workspace_applications(
        self,
        workspace,
        files_buffer,
        import_export_config: ImportExportConfig,
        storage=None,
    ):
        """
        Exports the applications of a workspace to a list. They can later be imported
        via the `import_applications_to_workspace` method. The result can be
        serialized to JSON.

        @TODO look into speed optimizations by streaming to a JSON file instead of
            generating the entire file in memory.

        :param workspace: The workspace of which the applications must be exported.
        :type workspace: Workspace
        :param files_buffer: A file buffer where the files must be written to in ZIP
            format.
        :type files_buffer: IOBase
        :param storage: The storage where the files can be loaded from.
        :type storage: Storage or None
        :param import_export_config: provides configuration options for the
            import/export process to customize how it works.
        :return: A list containing the exported applications.
        :rtype: list
        """

        storage = storage or get_default_storage()
        zip_stream = zipstream.ZipStream(
            compress_level=settings.BASEROW_DEFAULT_ZIP_COMPRESS_LEVEL,
            compress_type=zipstream.ZIP_DEFLATED,
        )

        exported_applications = []
        applications = workspace.application_set_without_shared()
        for a in applications:
            application = a.specific
            application_type = application_type_registry.get_by_model(application)
            with application_type.export_safe_transaction_context(application):
                exported_application = application_type.export_serialized(
                    application, import_export_config, zip_stream, storage
                )
            exported_applications.append(exported_application)

        for chunk in zip_stream:
            files_buffer.write(chunk)

        return exported_applications

    def import_applications_to_workspace(
        self,
        workspace: Workspace,
        exported_applications: List[Dict[str, Any]],
        files_buffer: Optional[IO[bytes]],
        import_export_config: ImportExportConfig,
        storage: Optional[Storage] = None,
        progress_builder: Optional[ChildProgressBuilder] = None,
        *,
        atomic_per_application: bool = False,
        workspace_objects: Optional[Dict[str, Any]] = None,
    ) -> Tuple[List[Application], Dict[str, Any]]:
        """
        Imports multiple exported applications into the given workspace. It is
        compatible with an export of the `export_workspace_applications` method.

        @TODO look into speed optimizations by streaming from a JSON file instead of
            loading the entire file into memory.

        :param workspace: The workspace that the applications must be imported to.
        :param exported_applications: A list containing the applications generated by
            the `export_workspace_applications` method.
        :param files_buffer: A file buffer containing the exported files in ZIP
            format, an object that reads them like a zip, or None when the files
            are already in the storage, for example when the applications are
            duplicated within this instance. Required when
            `user_files_belong_to_workspace` is set.
        :param storage: The storage where the files can be copied to.
        :param progress_builder: If provided will be used to build a child progress bar
            and report on this methods progress to the parent of the progress_builder.
        :param import_export_config: provides configuration options for the
            import/export process to customize how it works.
        :param atomic_per_application: Whether each application is imported in its
            own atomic block, so that a failure leaves no half-imported application
            behind when the caller has no transaction of its own.
        :param workspace_objects: What the export holds beside its applications,
            like the identities they act as. See `IdentityImport`. When the
            config has an `imported_by`, the call must be inside a transaction,
            which is what removes the identities when the import fails.
        :raises TemplateImportWithoutFilesZip: If the files must belong to the
            workspace but none are provided, so the copy would share them.
        :raises FeatureDisabledException: If the installing user can't use any of
            the applications.
        :return: The newly created applications based on the import and a dict
            containing a mapping of old ids to new ids.
        """

        files_belong_to_workspace = import_export_config.user_files_belong_to_workspace
        if files_belong_to_workspace and files_buffer is None:
            raise TemplateImportWithoutFilesZip(
                "Imports into a template workspace must provide the files."
            )

        if import_export_config.imported_by is not None:
            enabled_types = application_type_registry.filter_enabled_for_user(
                import_export_config.imported_by,
                [application["type"] for application in exported_applications],
            )
            exported_applications = [
                application
                for application in exported_applications
                if application["type"] in enabled_types
            ]

        progress = ChildProgressBuilder.build(
            progress_builder, len(exported_applications) * 1000
        )
        id_mapping: Dict[str, Any] = {}
        if not import_export_config.keeps_unmapped_references:
            # The applications may come without the ones they reference, for example
            # a user template holds only some applications of its source. Such
            # references must be cleared, not kept as ids of the source.
            seed_id_mappings(id_mapping)

        from baserow.core.identities.import_export import IdentityImport

        identity_import = IdentityImport(
            workspace, workspace_objects, import_export_config
        )

        storage = storage or get_default_storage()

        # Sort the serialized applications so that we import:
        # Database first
        # Applications second
        # Everything else after that.
        def application_priority_sort(application_to_sort):
            return application_type_registry.get(
                application_to_sort["type"]
            ).import_application_priority

        prioritized_applications = sorted(
            exported_applications, key=application_priority_sort, reverse=True
        )

        # If files_buffer is a bytes object, decompress it. Otherwise, use it directly
        # as a file-like object. This can be used when files are not saved in a zip
        # file, but the object provides a way to download and used them on the fly.
        if isinstance(
            files_buffer, (bytes, bytearray, memoryview, BytesIO, BufferedReader)
        ):
            files_zip = ZipFile(files_buffer, "a", ZIP_DEFLATED, False)
        else:
            files_zip = files_buffer
        try:
            with (
                template_file_owner(workspace.id)
                if files_belong_to_workspace
                else nullcontext(),
                deferred_callback_context(),
            ):
                imported_applications = []
                next_application_order_value = Application.get_last_order(workspace)
                # Before the applications, whose data refers to the identities.
                identity_import.before_applications(
                    id_mapping, prioritized_applications
                )
                for application in prioritized_applications:
                    application_type = application_type_registry.get(
                        application["type"]
                    )
                    with (
                        transaction.atomic()
                        if atomic_per_application
                        else nullcontext()
                    ):
                        imported_application = application_type.import_serialized(
                            workspace,
                            application,
                            import_export_config,
                            id_mapping,
                            files_zip,
                            storage,
                            progress_builder=progress.create_child_builder(
                                represents_progress=1000
                            ),
                        )
                    imported_application.order = next_application_order_value
                    next_application_order_value += 1
                    imported_applications.append(imported_application)
                Application.objects.bulk_update(imported_applications, ["order"])
            # After the deferred callbacks, so that every application is complete.
            identity_import.after_applications(id_mapping, imported_applications)
        finally:
            if files_zip is not None:
                files_zip.close()

        return imported_applications, id_mapping

    def get_template(self, template_id, base_queryset=None):
        """
        Selects a template with the given id from the database.

        :param template_id: The identifier of the template that must be returned.
        :type template_id: int
        :param base_queryset: The base queryset from where to select the workspace
            object. This can for example be used to do a `prefetch_related`.
        :type base_queryset: Queryset
        :raises TemplateDoesNotExist: When the workspace with the provided id does not
            exist.
        :return: The requested template instance related to the provided id.
        :rtype: Template
        """

        if base_queryset is None:
            base_queryset = Template.objects.official()

        try:
            template = base_queryset.get(id=template_id)
        except Template.DoesNotExist:
            raise TemplateDoesNotExist(
                f"The template with id {template_id} does not exist."
            )

        return template

    def list_templates(
        self,
        actor: AbstractUser | AnonymousUser,
        template_type: Optional[str] = None,
        owned: bool = False,
        listed: bool = False,
        category_id: Optional[int] = None,
    ) -> QuerySet[Template]:
        """
        Returns the latest revision the actor can open of every template, most
        recently changed first: a user template by the creation of that revision,
        an official one by its last update. With `listed`, the listed revision
        instead, see `listed`. The fields of the template as a whole are on the
        selected `root`, or on the row itself when it's the root. Equal dates are
        ordered by id, newest first.

        :param actor: The user or anonymous user listing the templates.
        :param template_type: Only the templates of this `Template.Type`.
        :param owned: Only the templates owned by the actor.
        :param listed: Only what everybody can open, as everybody sees it: every
            official template, unless `template_type` leaves them out, and the
            public revision of every public user template. The actor's own come
            first, then the most recently listed: a user template by when its
            revision was listed, which is when it was made public or approved, an
            official one by its last update.
        :param category_id: Only the rows in this category.
        :return: The templates.
        """

        templates = Template.objects.openable(actor, include_own=owned)
        if template_type == Template.Type.USER:
            templates = templates.user()
        elif template_type == Template.Type.OFFICIAL:
            templates = templates.official()
        if owned:
            templates = (
                templates.filter_by_root(owner_id=actor.id)
                if actor.is_authenticated
                else templates.none()
            )
        templates = (
            templates.listed() if listed else templates.latest_revisions()
        ).with_template_state()

        # A revision isn't changed after it's created, an official template is.
        # A listed revision is dated by when it was listed, see `submit_revision`.
        changed_on = Case(
            When(
                type=Template.Type.USER,
                then=F("reviewed_on" if listed else "created_on"),
            ),
            default=F("updated_on"),
        )
        # The actor's own come first in the listing.
        order = [changed_on.desc(nulls_last=True), "-id"]
        if listed and actor.is_authenticated:
            is_own = Case(
                When(
                    Q(root__isnull=True, owner_id=actor.id)
                    | Q(root__owner_id=actor.id),
                    then=Value(True),
                ),
                default=Value(False),
            )
            order.insert(0, is_own.desc())
        if category_id is not None:
            # The categories of the listed row itself, which an edit can change.
            templates = templates.filter(categories__id=category_id)
        return (
            templates.select_related("author", "root__author")
            .prefetch_related("categories")
            .order_by(*order)
        )

    def list_public_template_categories(
        self, actor: AbstractUser | AnonymousUser
    ) -> QuerySet[TemplateCategory]:
        """
        Returns the categories of the listed revisions of the public user
        templates, see `list_templates`. Official templates aren't taken into
        account.

        :param actor: The user or anonymous user listing the templates.
        :return: The categories holding at least one listed revision.
        """

        listed = Template.objects.openable(actor).user().public_revisions()
        return TemplateCategory.objects.filter(
            Exists(listed.filter(categories=OuterRef("pk")))
        )

    # This single function generates a huge number of spans and events, we know it
    # is slow, and so we disable instrumenting it to save significant resources in
    # telemetry platforms receiving the instrumentation.
    @disable_instrumentation
    def sync_templates(
        self, storage=None, pattern: str | None = None, force: bool = False
    ):
        """
        Synchronizes the JSON template files with the templates stored in the database.
        We need to have a copy in the database so that the user can live preview a
        template before installing. It will also make sure that the right categories
        exist and that old ones are deleted.

        If the template doesn't exist, a workspace can be created and we can import the
        export in that workspace. If the template already exists we check if the
        `export_hash` has changed, if so it means the export has changed. Because we
        don't have updating capability, we delete the old workspace and create a new one
        where we can import the export into.

        :param storage: Storage to use to get the files.
        :param pattern: A regular expression to match names to sync. If None then
            all found templates will be synced.
        :param force: Force template sync even if they already exist.
        """

        clean_templates = False
        if pattern is None:
            # We clean the template list only if we have the full list of templates
            clean_templates = True

        installed_templates = (
            Template.objects.official()
            .filter(root__isnull=True)
            .prefetch_related("categories")
            .select_related("workspace")
        )
        installed_categories = list(TemplateCategory.objects.all())

        sync_templates_import_export_config = ImportExportConfig(
            include_permission_data=False,
            is_template=True,
            is_template_storage=True,
            # Without reducing disk space usage Baserow after first time install
            # takes up over 1GB of disk space.
            reduce_disk_space_usage=True,
        )

        # Loop over the JSON template files in the directory to see which database
        # templates need to be created or updated.
        template_files_paths = [
            p
            for p in Path(settings.APPLICATION_TEMPLATES_DIR).glob("*.json")
            if pattern is None or re.search(pattern, p.stem)
        ]

        for template_file_path in tqdm(
            template_files_paths,
            desc="Syncing Baserow templates. Disable by setting "
            "BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION=false.",
        ):
            with transaction.atomic():
                self._sync_template(
                    template_file_path,
                    sync_templates_import_export_config,
                    installed_templates,
                    installed_categories,
                    storage,
                    force=force,
                )

        if clean_templates:
            # Delete all the installed templates that were installed, but don't exist in
            # the template directory anymore.
            logger.info(
                "Deleting templates that were installed but no longer exist in the "
                "templates dir..."
            )

            slugs = [
                ".".join(template_file_path.name.split(".")[:-1])
                for template_file_path in template_files_paths
            ]

            for template in (
                Template.objects.official()
                .filter(root__isnull=True)
                .filter(~Q(slug__in=slugs))
            ):
                with transaction.atomic():
                    # The listed revision is protected, so it must be cleared first.
                    template.public_revision = None
                    template.save(update_fields=["public_revision"])
                    TrashHandler.permanently_delete(template.workspace)
                    template.delete()

            # Delete all the categories that don't have any templates anymore.
            TemplateCategory.objects.annotate(num_templates=Count("templates")).filter(
                num_templates=0
            ).delete()

    def _sync_template(
        self,
        template_file_path,
        config,
        installed_templates,
        installed_categories,
        storage,
        force: bool = False,
    ):
        """
        Sync a specific template to the database.

        :param template_file_path: Path of the template that should be synced.
        :type template_file_path: Path
        :param config: Configuration to use when syncing the template.
        :type config: ImportExportConfig
        :param installed_templates: List of installed Templates.
        :type installed_templates: List[Template]
        :param installed_categories: List of installed Template Categories.
        :type installed_categories: List[TemplateCategory]
        :param storage: The storage where the files can be loaded from.
        :type storage: Storage or None
        :param force: Force template sync even if they already exist.
        :return: None
        """

        content = Path(template_file_path).read_text()
        parsed_json = json.loads(content)

        if "baserow_template_version" not in parsed_json:
            return

        slug = ".".join(template_file_path.name.split(".")[:-1])

        logger.info(f"Importing template {slug}")

        installed_template = next(
            (t for t in installed_templates if t.slug == slug), None
        )
        hash_json = json.dumps(parsed_json["export"])
        if parsed_json.get("workspace_objects"):
            # Only added when present, so the hash of every other template is kept.
            hash_json += json.dumps(parsed_json["workspace_objects"])
        export_hash = hashlib.sha256(hash_json.encode("utf-8")).hexdigest()
        keywords = (
            ",".join(parsed_json["keywords"]) if "keywords" in parsed_json else ""
        )

        # If the installed template and workspace exist, and if there is a hash
        # mismatch, we need to delete the old workspace and all the related
        # applications in it. This is because a new workspace will be created.
        if (
            installed_template
            and installed_template.workspace
            and (installed_template.export_hash != export_hash or force)
        ):
            TrashHandler.permanently_delete(installed_template.workspace)

        # If the installed template does not yet exist or if there is a export
        # hash mismatch, which means the workspace has already been deleted, we can
        # create a new workspace and import the exported applications into that
        # workspace.
        imported_id_mapping = None
        if (
            not installed_template
            or installed_template.export_hash != export_hash
            or force
        ):
            # It is optionally possible for a template to have additional files.
            # They are stored in a ZIP file and are generated when the template
            # is exported. They for example contain file field files.
            try:
                files_file_path = f"{os.path.splitext(template_file_path)[0]}.zip"
                files_buffer = open(files_file_path, "rb")
            except FileNotFoundError:
                # If the file is not found, we provide a BytesIO buffer to
                # maintain backward compatibility and to not brake anything.
                files_buffer = BytesIO()

            workspace = Workspace.objects.create(name=parsed_json["name"])
            _, id_mapping = self.import_applications_to_workspace(
                workspace,
                parsed_json["export"],
                files_buffer=files_buffer,
                import_export_config=config,
                storage=storage,
                workspace_objects=parsed_json.get("workspace_objects"),
            )
            imported_id_mapping = id_mapping

            if files_buffer:
                files_buffer.close()
        else:
            workspace = installed_template.workspace
            workspace.name = parsed_json["name"]
            workspace.save()

        kwargs = {
            "type": Template.Type.OFFICIAL,
            "name": parsed_json["name"],
            "description": parsed_json.get("description", ""),
            "icon": parsed_json["icon"],
            "export_hash": export_hash,
            "keywords": keywords,
            "workspace": workspace,
        }

        # If the template was imported, then we'll map the desired open_application
        # id to the actually imported application id.
        if "open_application" in parsed_json and imported_id_mapping is not None:
            kwargs["open_application"] = imported_id_mapping["applications"].get(
                parsed_json["open_application"], None
            )

        if not installed_template:
            installed_template = Template.objects.create(
                slug=slug, review_state=Template.ReviewState.APPROVED, **kwargs
            )
            # Official templates are approved and listed from the start.
            installed_template.public_revision = installed_template
            installed_template.save(update_fields=["public_revision"])
        else:
            # If the installed template already exists, we only need to update the
            # values to the latest version according to the JSON template. Only these
            # fields are saved, so changes made to other fields since the template was
            # loaded, like `install_count`, aren't reverted.
            for key, value in kwargs.items():
                setattr(installed_template, key, value)
            installed_template.save(update_fields=[*kwargs, "updated_on"])

        # Loop over the categories related to the template and check which ones
        # already exist and which need to be created. Based on that we can create
        # a list of category ids that we can set for the template.
        template_category_ids = []
        for category_name in parsed_json["categories"]:
            installed_category = next(
                (c for c in installed_categories if c.name == category_name), None
            )
            if not installed_category:
                installed_category = TemplateCategory.objects.create(name=category_name)
                installed_categories.append(installed_category)
            template_category_ids.append(installed_category.id)

        installed_template.categories.set(template_category_ids)

    def get_valid_template_path_or_raise(self, template):
        file_name = f"{template.slug}.json"
        template_path = Path(
            os.path.join(settings.APPLICATION_TEMPLATES_DIR, file_name)
        )

        if not template_path.exists():
            raise TemplateFileDoesNotExist(
                f"The template with file name {file_name} does not exist. You might "
                f"need to run the `sync_templates` management command."
            )
        return template_path

    def install_template(
        self,
        user: AbstractUser,
        workspace: Workspace,
        template: Template,
        storage: Optional[Storage] = None,
        progress_builder: Optional[ChildProgressBuilder] = None,
    ) -> Tuple[List[Application], Dict[str, Any]]:
        """
        Installs the exported applications of a template into the given workspace if the
        provided user has access to that workspace.

        :param user: The user on whose behalf the template installed.
        :param workspace: The workspace where the template applications must be
            imported into.
        :param template: The template that must be installed.
        :param storage: The storage where the files can be copied to.
        :return: The imported applications.
        """

        CoreHandler().check_permissions(
            user,
            CreateApplicationsWorkspaceOperationType.type,
            workspace=workspace,
            context=workspace,
        )

        template_path = self.get_valid_template_path_or_raise(template)

        content = template_path.read_text()
        parsed_json = json.loads(content)

        # It is optionally possible for a template to have additional files. They are
        # stored in a ZIP file and are generated when the template is exported. They
        # for example contain file field files.
        try:
            files_path = f"{os.path.splitext(template_path)[0]}.zip"
            files_buffer = open(files_path, "rb")
        except FileNotFoundError:
            # If the file is not found, we provide a BytesIO buffer to
            # maintain backward compatibility and to not brake anything.
            files_buffer = BytesIO()

        applications, id_mapping = self.import_applications_to_workspace(
            workspace,
            parsed_json["export"],
            files_buffer=files_buffer,
            import_export_config=ImportExportConfig(
                include_permission_data=False,
                reduce_disk_space_usage=False,
                is_duplicate=True,
                is_template=True,
                imported_by=user,
            ),
            storage=storage,
            progress_builder=progress_builder,
            workspace_objects=parsed_json.get("workspace_objects"),
        )

        if files_buffer:
            files_buffer.close()

        self.mark_applications_installed_from_template(user, applications, template)

        return applications, id_mapping

    def mark_applications_installed_from_template(
        self,
        user: AbstractUser,
        applications: List[Application],
        template: Template,
    ) -> None:
        """
        Finishes the install of a template: links the installed applications to the
        template they were installed from, and sends the signals of applications a
        user created. Used by both the official and the user template install.

        :param user: The user who installed the template.
        :param applications: The applications the install created.
        :param template: The installed template, or for a user template the
            installed revision.
        """

        # Because a user has initiated the creation of applications, we need to
        # call the `application_created` signal for each created application.
        #
        # The `application_imported` signal is sent to ensure that any
        # post-import logic is executed, e.g. configuring integrations.
        for application in applications:
            application_type = application_type_registry.get_by_model(application)
            application.installed_from_template = template
            for signal in [application_created, application_imported]:
                signal.send(
                    self,
                    application=application,
                    user=user,
                    type_name=application_type.type,
                )

        Application.objects.bulk_update(applications, ["installed_from_template"])

    @staticmethod
    def _raise_if_not_a_person(user_id: int) -> None:
        """
        Refuses to write the membership of a user who is not a person. Only a person
        joins, leaves or changes role this way, the membership of an identity follows
        the identity.

        :param user_id: The id of the user whose membership is written.
        :raises ValueError: When the user is not a person.
        """

        if not User.objects.filter(pk=user_id).exists():
            raise ValueError(
                "Only a person joins, leaves or changes role this way. The membership "
                "of an identity follows the identity."
            )

    @classmethod
    def raise_if_user_is_last_admin_of_workspace(cls, workspace_user: WorkspaceUser):
        """
        Checks if a user that's about to be removed is the last admin of the workspace.

        :param workspace_user: The workspace user we are checking for
        :return:
        """

        admins_in_workspace_count = len(
            WorkspaceUser.objects.filter(
                workspace=workspace_user.workspace, permissions="ADMIN"
            ).select_for_update(of=("self",))
        )

        is_subject_admin = workspace_user.permissions == "ADMIN"
        is_subject_last_admin = is_subject_admin and admins_in_workspace_count == 1

        if is_subject_last_admin:
            raise LastAdminOfWorkspace()

    def create_initial_workspace(self, user: AbstractUser) -> Workspace:
        """
        Creates an initial workspace with example data.

        :param user: The user for whom the workspace must be created.
        :return: The newly created workspace.
        """

        with translation.override(user.profile.language):
            workspace_user = self.create_workspace(
                user=user, name=_("%(name)s's workspace") % {"name": user.first_name}
            )

        for plugin in plugin_registry.registry.values():
            plugin.create_initial_workspace(user, workspace_user.workspace)

        return workspace_user

    @staticmethod
    def is_max_lock_exceeded_exception(exception: OperationalError) -> bool:
        """
        Returns whether the `OperationalError` which we've been given
        is due to `max_locks_per_transaction` being exceeded.
        """

        return (
            "You might need to increase max_locks_per_transaction" in exception.args[0]
        )
