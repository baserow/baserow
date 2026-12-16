"""Shared storage access, validation and evaluation of delegation policies."""

from functools import partial

from django.db.models import Model, QuerySet

from rest_framework import serializers

from baserow.core.cache import local_cache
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
    def get_roles(actors, workspace: Workspace) -> dict[tuple[int, int], str | None]:
        """Resolve direct roles in one query on the first request-local miss."""
        roles = None

        def load(actor_id):
            nonlocal roles
            if roles is None:
                roles = subject_type_registry.get("auth.User").get_workspace_role_uids(
                    list(actors), workspace
                )
            return roles.get(actor_id)

        return {
            (actor.id, workspace.id): local_cache.get(
                f"usage_role_{actor.id}_{workspace.id}", partial(load, actor.id)
            )
            for actor in actors
        }

    @classmethod
    def get_team_members(
        cls, policies: list[UsagePolicy]
    ) -> dict[tuple[int, int], set[int]]:
        """Resolve team grants in bulk, keeping each team's owning workspace."""
        entries = [
            entry
            for policy in policies
            for entry in policy or []
            if entry["subject_type"] == "baserow_enterprise.Team"
        ]
        teams = list(cls.subjects(entries, with_cache=True).values())
        if not teams:
            return {}
        team_type = subject_type_registry.get("baserow_enterprise.Team")
        members = team_type.get_user_ids_included_in_subjects(teams)
        return {(team.workspace_id, team.id): members[team.id] for team in teams}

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
                {
                    "usage_permissions": "Select existing people or teams in this workspace."
                }
            )
