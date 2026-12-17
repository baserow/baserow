"""Shared storage access, validation and evaluation of delegation policies."""

from collections import defaultdict

from django.db.models import Model, QuerySet

from rest_framework import serializers

from baserow.core.feature_flags import FF_USAGE_PERMISSIONS, feature_flag_is_enabled
from baserow.core.models import Workspace
from baserow.core.registries import SubjectType, subject_type_registry
from baserow.core.usage_permissions.models import UsagePermissionsPolicy
from baserow.core.usage_permissions.types import UsagePolicy, UsageSubject


def get_usage_subject_types() -> list[SubjectType]:
    """Return the registered subject types that can receive delegation.

    :return: The delegate-capable subject types, sorted by type name.
    """
    return sorted(
        (
            subject_type
            for subject_type in subject_type_registry.get_all()
            if subject_type.can_be_usage_delegate
        ),
        key=lambda subject_type: subject_type.type,
    )


class UsagePermissions:
    """Evaluate delegation policies; owner-specific subclasses configure storage."""

    policy_model: type[UsagePermissionsPolicy]

    @staticmethod
    def get_roles(actors, workspace: Workspace) -> dict[tuple[Model, int], str | None]:
        """Resolve workspace roles for all actors in one batch."""
        roles = subject_type_registry.get_workspace_role_uids_by_actor(
            actors, workspace
        )
        return {(actor, workspace.id): role for actor, role in roles.items()}

    @staticmethod
    def get_delegate_members(
        policies: list[UsagePolicy], workspace: Workspace, actors
    ) -> dict[tuple[int, str, int], set[int]]:
        """Resolve distinct delegates once per type, preserving their workspace scope."""
        ids_by_type = defaultdict(set)
        for policy in policies:
            for entry in policy or []:
                ids_by_type[entry["subject_type"]].add(entry["subject_id"])

        members = {}
        for subject_type in get_usage_subject_types():
            ids = ids_by_type.get(subject_type.type)
            if not ids:
                continue
            included = subject_type.get_usage_delegate_members(ids, workspace, actors)
            for subject_id, user_ids in included.items():
                members[workspace.id, subject_type.type, subject_id] = user_ids
        return members

    @staticmethod
    def list_subjects(
        workspace: Workspace, search: str = ""
    ) -> QuerySet[Model, UsageSubject]:
        """Build a searchable queryset of eligible workspace delegates.

        Identity accounts are excluded. Results remain lazy and are ordered by
        display name, subject type and ID for deterministic pagination.

        :param workspace: The workspace containing the candidate delegates.
        :param search: Search text handled by each registered subject type.
        :return: Rows containing subject_type, subject_id and subject_name.
        """
        options = []
        for subject_type in get_usage_subject_types():
            queryset = subject_type.get_human_subject_type().get_options_queryset(
                workspace, search=search
            )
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

        type_names = {subject_type.type for subject_type in get_usage_subject_types()}
        references = {
            (entry["subject_type"], entry["subject_id"])
            for entry in policy
            if entry["subject_type"] in type_names
        }
        return {
            reference: subject
            for reference, subject in CoreHandler.get_subjects(
                references, with_cache=with_cache
            ).items()
            if subject is not None
        }

    @classmethod
    def validate(
        cls,
        policy: UsagePolicy,
        workspace: Workspace,
        previous_policy: UsagePolicy = None,
        *,
        field_name: str = "usage_permissions",
    ) -> None:
        """Validate delegate references against their authoritative workspace.

        An absent or empty policy allows everyone. Explicit policies may contain
        only eligible delegates from this workspace, excluding identities.
        Existing references may remain when a delegate is no longer available.

        :param policy: The proposed delegate references.
        :param workspace: The workspace whose members may be selected.
        :param previous_policy: Stored references retained by an update, if any.
        :param field_name: The request field to associate validation errors with.
        :raises serializers.ValidationError: If any reference is ineligible.
        """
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
        feature_flag_is_enabled(FF_USAGE_PERMISSIONS, raise_if_disabled=True)
        subjects = cls.subjects(policy)
        valid = len(subjects) == len(
            {(entry["subject_type"], entry["subject_id"]) for entry in policy}
        )
        for subject_type in get_usage_subject_types():
            selected = [
                subject
                for (kind, _), subject in subjects.items()
                if kind == subject_type.type
            ]
            if not selected:
                continue
            valid = valid and all(
                subject_type.are_valid_usage_delegates(selected, workspace)
            )
        if not valid:
            raise serializers.ValidationError(
                {field_name: "Select eligible delegates from this workspace."}
            )
