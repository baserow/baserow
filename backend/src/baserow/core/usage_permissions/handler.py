"""Shared storage access, validation and evaluation of delegation policies."""

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db.models import Model, QuerySet

from rest_framework import serializers

from baserow.core.cache import local_cache
from baserow.core.exceptions import PermissionDenied
from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.models import Workspace
from baserow.core.registries import subject_type_registry
from baserow.core.usage_permissions.models import UsagePermissionsPolicy
from baserow.core.usage_permissions.types import UsagePolicy, UsageSubject

USAGE_SUBJECT_TYPES = {"auth.User", "baserow_enterprise.Team"}


class UsagePermissions:
    """Evaluate delegation policies; owner-specific subclasses configure storage."""

    policy_model: type[UsagePermissionsPolicy]

    @staticmethod
    def list_subjects(
        workspace: Workspace, search: str = ""
    ) -> QuerySet[Model, UsageSubject]:
        """Build a searchable queryset of eligible workspace people and teams.

        Identity accounts are excluded. Results remain lazy and are ordered by
        display name, subject type and ID for deterministic pagination.

        :param workspace: The workspace containing the candidate delegates.
        :param search: Search text handled by each registered subject type.
        :return: Rows containing subject_type, subject_id and subject_name.
        """
        options = []
        for type_name in sorted(USAGE_SUBJECT_TYPES):
            subject_type = subject_type_registry.registry.get(type_name)
            if subject_type is None:
                continue
            queryset = subject_type.get_options_queryset(workspace, search=search)
            if type_name == "auth.User":
                queryset = queryset.filter(profile__user_type="human")
            options.append(
                queryset.values("subject_type", "subject_id", "subject_name")
            )
        return (
            options[0]
            .union(*options[1:])
            .order_by("subject_name", "subject_type", "subject_id")
        )

    @classmethod
    def get(cls, owner: Model, *, with_cache: bool = False) -> UsagePolicy:
        """Read the owner's policy using the configured policy model.

        :param owner: The object referenced by the configured policy model.
        :return: Explicit delegates, or None when everyone may use the owner.
        """
        return cls.policy_model.objects.get_for(owner, with_cache=with_cache)

    @classmethod
    def set(cls, owner: Model, policy: UsagePolicy) -> None:
        """Store the owner's policy using the configured policy model.

        An absent or empty policy removes the restriction. Cached policy reads
        on this owner are invalidated by the policy manager.

        :param owner: The object referenced by the configured policy model.
        :param policy: Explicit delegates, or None to restore Everyone.
        """
        cls.policy_model.objects.set_for(owner, policy)

    @staticmethod
    def subjects(
        policy: list[UsageSubject], *, with_cache: bool = False
    ) -> dict[tuple[str, int], Model]:
        """Resolve delegate references once per subject type, optionally per request.

        Missing subjects are cached too. Standalone validation keeps reading
        current state; response fields reuse data prepared by their list handler.
        """
        from baserow.core.handler import CoreHandler

        references = {
            (entry["subject_type"], entry["subject_id"])
            for entry in policy
            if entry["subject_type"] in USAGE_SUBJECT_TYPES
        }
        return {
            reference: subject
            for reference, subject in CoreHandler.get_subjects(
                references, with_cache=with_cache
            ).items()
            if subject is not None
        }

    @classmethod
    def get_named_policy(cls, policy: UsagePolicy) -> UsagePolicy:
        """Return display names on new policy entries without modifying stored data."""
        if not policy:
            return None
        subjects = cls.subjects(policy, with_cache=True)
        named = []
        for entry in policy:
            subject = subjects.get((entry["subject_type"], entry["subject_id"]))
            subject_type = subject_type_registry.registry.get(entry["subject_type"])
            named.append(
                {
                    **entry,
                    "subject_name": subject_type.get_display_name(subject)
                    if subject is not None
                    else str(entry["subject_id"]),
                }
            )
        return named

    @classmethod
    def prepare_subject_names(cls, policies: list[UsagePolicy]) -> None:
        """Load unique delegate references for the policies in one response."""
        if not settings.BASEROW_USE_LOCAL_CACHE:
            return
        cls.subjects(
            [entry for policy in policies if policy for entry in policy],
            with_cache=True,
        )

    @classmethod
    def prepare_usage_permissions(cls, policies: list[UsagePolicy]) -> None:
        """Preload raw team membership data shared by response policy checks."""
        if (
            not feature_flag_is_enabled(FF_USAGE_PERMISSIONS)
            or not settings.BASEROW_USE_LOCAL_CACHE
        ):
            return
        team_entries = [
            entry
            for policy in policies
            if policy
            for entry in policy
            if entry["subject_type"] == "baserow_enterprise.Team"
        ]
        subjects = cls.subjects(team_entries, with_cache=True)
        subject_type = subject_type_registry.registry.get("baserow_enterprise.Team")
        if subject_type is None or not subjects:
            return
        missing = object()
        unresolved = [
            subject
            for (type_name, _), subject in subjects.items()
            if local_cache.get_if_cached(
                f"usage_members_{type_name}_{subject.id}", missing
            )
            is missing
        ]
        if unresolved:
            included = subject_type.get_user_ids_included_in_subjects(unresolved)
            for subject_id, user_ids in included.items():
                local_cache.get(
                    f"usage_members_{subject_type.type}_{subject_id}", user_ids
                )

    @classmethod
    def validate(
        cls,
        policy: UsagePolicy,
        workspace: Workspace,
        previous_policy: UsagePolicy = None,
    ) -> None:
        """Validate delegate references against their authoritative workspace.

        An absent or empty policy allows everyone. Explicit policies may contain
        only existing people or teams from this workspace, excluding identities.
        Existing references may remain when a delegate is no longer available.

        :param policy: The proposed delegate references.
        :param workspace: The workspace whose members may be selected.
        :param previous_policy: Stored references retained by an update, if any.
        :raises serializers.ValidationError: If any reference is ineligible.
        """
        if policy:
            feature_flag_is_enabled(FF_USAGE_PERMISSIONS, raise_if_disabled=True)
        previous = {
            (entry["subject_type"], entry["subject_id"])
            for entry in previous_policy or []
        }
        policy = [
            entry
            for entry in policy or []
            if (entry["subject_type"], entry["subject_id"]) not in previous
        ]
        if not policy:
            return
        subjects = cls.subjects(policy)
        valid = len(subjects) == len(
            {(entry["subject_type"], entry["subject_id"]) for entry in policy}
        )
        for type_name in USAGE_SUBJECT_TYPES:
            subject_type = subject_type_registry.registry.get(type_name)
            selected = [
                subject for (kind, _), subject in subjects.items() if kind == type_name
            ]
            if not selected:
                continue
            valid = valid and all(
                subject_type.are_valid_usage_delegates(selected, workspace)
            )
        if not valid:
            raise serializers.ValidationError(
                {
                    "usage_permissions": "Select existing people or teams in this workspace."
                }
            )

    @staticmethod
    def allows(
        policy: UsagePolicy,
        user: AbstractUser | None,
        workspace: Workspace,
        *,
        with_cache: bool = False,
    ) -> bool:
        """Evaluate a policy using current workspace and team membership.

        Empty policies allow everyone; callers enforce general access separately.
        Explicit policies require an active authenticated workspace member, either
        named directly or included in a selected team. Workspace administrators
        always have access. Optional request-local caching reuses actor roles;
        default callers read current membership.

        :param policy: The restriction to evaluate, or None for Everyone.
        :param user: The actor requesting access, if one is available.
        :param workspace: The workspace owning the delegated resource.
        :param with_cache: Reuse role data within the current request.
        :return: Whether this policy permits the actor.
        """
        if not feature_flag_is_enabled(FF_USAGE_PERMISSIONS):
            return True
        if not policy:
            return True
        if user is None or not user.is_authenticated or not user.is_active:
            return False
        user_type = subject_type_registry.get("auth.User")

        def get_role() -> str | None:
            return user_type.get_workspace_role_uids([user], workspace).get(user.id)

        role_uid = (
            local_cache.get(f"usage_role_{user.id}_{workspace.id}", get_role)
            if with_cache
            else get_role()
        )
        if role_uid is None:
            return False
        if role_uid == "ADMIN":
            return True
        if with_cache and settings.BASEROW_USE_LOCAL_CACHE:
            UsagePermissions.prepare_usage_permissions([policy])
        for entry in policy:
            if entry["subject_type"] == "auth.User":
                if entry["subject_id"] == user.id:
                    return True
            elif entry["subject_type"] == "baserow_enterprise.Team":
                subject_type = subject_type_registry.registry.get(entry["subject_type"])
                if subject_type is None:
                    continue
                if with_cache and settings.BASEROW_USE_LOCAL_CACHE:
                    team = UsagePermissions.subjects([entry], with_cache=True).get(
                        (entry["subject_type"], entry["subject_id"])
                    )
                    if team is None:
                        continue
                    user_ids = local_cache.get_if_cached(
                        f"usage_members_{entry['subject_type']}_{entry['subject_id']}"
                    )
                    if user_ids is not None:
                        if team.workspace_id == workspace.id and user.id in user_ids:
                            return True
                        continue
                team = (
                    subject_type.get_queryset().filter(pk=entry["subject_id"]).first()
                )
                if (
                    team is not None
                    and subject_type.is_in_workspace(team, workspace)
                    and user in subject_type.get_users_included_in_subject(team)
                ):
                    return True
        return False

    @classmethod
    def check(
        cls, policy: UsagePolicy, user: AbstractUser | None, workspace: Workspace
    ) -> None:
        """Enforce a usage policy without replacing general access checks.

        :param policy: The restriction to evaluate, or None for Everyone.
        :param user: The actor requesting access, if one is available.
        :param workspace: The workspace owning the delegated resource.
        :raises PermissionDenied: If the policy excludes the actor.
        """
        if not cls.allows(policy, user, workspace):
            raise PermissionDenied(user)
