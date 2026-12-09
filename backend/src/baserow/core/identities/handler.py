import uuid
from collections.abc import Iterable
from typing import Any

from django.db import transaction
from django.db.models import Prefetch, QuerySet, prefetch_related_objects
from django.utils import timezone

from baserow.core.cache import global_cache
from baserow.core.handler import CoreHandler
from baserow.core.identities.exceptions import IdentityDoesNotExist
from baserow.core.identities.registries import identity_extension_type_registry
from baserow.core.identities.usage_permissions import IdentityUsagePermissionsHandler
from baserow.core.models import User, UserProfile, Workspace, WorkspaceUser
from baserow.core.trash.handler import TrashHandler
from baserow.core.user.identity import (
    IDENTITY_EMAIL_DOMAIN,
    active_identity_q,
    is_identity,
)

IDENTITY_LAST_ACTIVE_CACHE_TTL_SECONDS = 60
IDENTITY_LAST_ACTIVE_CACHE_KEY = "identity_{identity_id}_last_active"


class IdentityHandler:
    """Handles identities and their single workspace membership."""

    @staticmethod
    def get_workspace_user(identity: User) -> WorkspaceUser:
        prefetched = getattr(identity, "_prefetched_objects_cache", {})
        memberships = prefetched.get("workspaceuser_set")
        if memberships is None:
            memberships = WorkspaceUser.objects_and_identities_and_trash.filter(
                user_id=identity.id
            ).select_related("workspace")[:2]
        memberships = list(memberships)
        if not is_identity(identity) or len(memberships) != 1:
            raise IdentityDoesNotExist()
        return memberships[0]

    @classmethod
    def get_workspace(cls, identity: User) -> Workspace:
        return cls.get_workspace_user(identity).workspace

    @classmethod
    def get_role_uid(cls, identity: User) -> str:
        return CoreHandler().get_workspace_user_role_uid(
            cls.get_workspace_user(identity)
        )

    @staticmethod
    def _identities() -> QuerySet[User]:
        """
        Returns the untrashed identities with their membership loaded, so reading
        their workspace or role doesn't query again.

        :return: The identities of every workspace.
        """

        return (
            User.objects_and_identities.filter(
                profile__user_type=UserProfile.UserType.IDENTITY,
                profile__trashed=False,
            )
            .select_related("profile", "identity_usage_permissions")
            .prefetch_related(
                Prefetch(
                    "workspaceuser_set",
                    queryset=WorkspaceUser.objects_and_identities_and_trash.select_related(
                        "workspace"
                    ),
                )
            )
        )

    @staticmethod
    def get_identities(base_queryset: Iterable[User]) -> list[User]:
        """Resolve a filtered identity page with its delegate display data.

        Existing queryset relation loading is retained, and materialized pages
        keep their instances and ordering without another identity query.
        """
        identities = list(base_queryset)
        prefetch_related_objects(identities, "identity_usage_permissions")
        IdentityUsagePermissionsHandler.prepare_subject_names(
            [IdentityUsagePermissionsHandler.get(identity) for identity in identities]
        )
        for identity in identities:
            identity.usage_permissions_for_response = (
                IdentityUsagePermissionsHandler.get_named_policy(
                    IdentityUsagePermissionsHandler.get(identity)
                )
            )
        return identities

    def get_queryset(
        self, workspace: Workspace, *, for_selection: bool = False
    ) -> QuerySet[User]:
        """
        Returns the identities in the workspace with all registered extensions applied.

        :param workspace: The workspace whose identities should be returned.
        :param for_selection: Whether to exclude inactive and deletion-scheduled
            identities from the result.
        :return: A queryset containing the workspace identities.
        """

        queryset = (
            self._identities()
            .filter(workspaceuser__workspace=workspace)
            .order_by("first_name", "id")
        )
        if for_selection:
            queryset = queryset.filter(active_identity_q())
        return identity_extension_type_registry.enhance_queryset(queryset, workspace)

    def get_identity(
        self, identity_id: int, base_queryset=None, for_update: bool = False
    ) -> User:
        """
        Returns the identity with the given ID.

        :param identity_id: The ID of the identity to return.
        :param base_queryset: An optional queryset to use when retrieving the identity.
        :param for_update: Lock the identity until the surrounding transaction ends.
        :raises IdentityDoesNotExist: If an identity with the given ID does not exist in
            the queryset.
        :return: The requested identity.
        """

        queryset = base_queryset if base_queryset is not None else self._identities()
        if for_update:
            queryset = queryset.select_for_update(of=("self",), no_key=True)
        try:
            identity = queryset.get(id=identity_id)
        except User.DoesNotExist as exc:
            raise IdentityDoesNotExist() from exc
        self.get_workspace_user(identity)
        return identity if for_update else self.get_identities([identity])[0]

    @transaction.atomic
    def create_identity(self, workspace: Workspace, **values: Any) -> User:
        """
        Creates an identity with its single membership in the workspace.

        :param workspace: The workspace in which to create the identity.
        :param values: The identity field values.
        :return: The newly created identity.
        """

        email = f"identity-{uuid.uuid4().hex}@{IDENTITY_EMAIL_DOMAIN}"
        identity = User(
            username=email, email=email, first_name=values["name"], is_active=True
        )
        identity.set_unusable_password()
        identity.save()
        UserProfile.objects.create(
            user=identity,
            user_type=UserProfile.UserType.IDENTITY,
            timezone="UTC",
            email_notification_frequency=UserProfile.EmailNotificationFrequencyOptions.NEVER,
        )
        IdentityUsagePermissionsHandler.set(identity, values.get("usage_permissions"))
        WorkspaceUser.objects.create(
            user=identity,
            workspace=workspace,
            order=0,
            permissions=CoreHandler.get_stored_workspace_role_uid(
                values.get("role_uid")
                or identity_extension_type_registry.get_default_role_uid(workspace)
            ),
        )
        return identity

    @transaction.atomic
    def update_identity(self, identity: User, **values: Any) -> User:
        """
        Updates the identity's name and workspace role.

        :param identity: The identity to update.
        :param values: The identity field values to update.
        :return: The updated identity.
        """

        membership = self.get_workspace_user(identity)
        if "usage_permissions" in values:
            IdentityUsagePermissionsHandler.set(identity, values["usage_permissions"])
        if "name" in values:
            identity.first_name = values["name"]
            identity.save(update_fields=["first_name"])
        if "role_uid" in values:
            membership.permissions = CoreHandler.get_stored_workspace_role_uid(
                values["role_uid"]
            )
            membership.save(update_fields=["permissions", "updated_on"])
        return identity

    def update_last_active(self, identity: User) -> User:
        """
        Sets the identity's last active time at most once per cache interval.

        :param identity: The identity whose last active time should be updated.
        :return: The updated identity.
        """

        def update_timestamp():
            identity.profile.last_active = timezone.now()
            UserProfile.objects_and_trash.filter(user_id=identity.id).update(
                last_active=identity.profile.last_active
            )
            return True

        global_cache.get(
            IDENTITY_LAST_ACTIVE_CACHE_KEY.format(identity_id=identity.id),
            default=update_timestamp,
            timeout=IDENTITY_LAST_ACTIVE_CACHE_TTL_SECONDS,
        )
        return identity

    def delete_identity(self, user, identity: User) -> None:
        """
        Moves an identity to the trash.

        :param user: The user deleting the identity.
        :param identity: The identity to delete.
        """

        TrashHandler.trash(user, self.get_workspace(identity), None, identity.profile)
