from typing import List

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.contrib.contenttypes.models import ContentType
from django.db.models import CharField, Count, F, QuerySet, Value

from baserow.core.cache import local_cache
from baserow.core.models import Workspace
from baserow.core.registries import SubjectType
from baserow.core.types import Subject
from baserow_enterprise.api.role.serializers import SubjectTeamSerializer
from baserow_enterprise.teams.models import Team, TeamSubject
from baserow_enterprise.teams.operations import ListTeamsOperationType

User = get_user_model()


class TeamSubjectType(SubjectType):
    type = "baserow_enterprise.Team"
    model_class = Team
    options_list_operation_type = ListTeamsOperationType.type
    can_be_usage_delegate = True

    @classmethod
    def invalidate_usage_cache(cls, team_id: int) -> None:
        """Refresh request-local team metadata and membership data after writes."""
        local_cache.delete(f"subject_{cls.type}_{team_id}_*")
        local_cache.delete(f"subject_members_{cls.type}_{team_id}")

    def get_type_display_name(self):
        return "Team"

    def get_display_name(self, subject: Team) -> str:
        return subject.name

    def get_queryset(self, include_trash: bool = False) -> QuerySet[Team]:
        return (Team.objects_and_trash if include_trash else Team.objects).all()

    def get_trashed_subjects_queryset(self) -> QuerySet[Team]:
        return Team.trash.all()

    def get_options_queryset(
        self,
        workspace: Workspace | None = None,
        search: str = "",
        exclude_ids: List[int] | None = None,
    ):
        """Return searchable team options, optionally scoped to a workspace."""

        queryset = Team.objects.exclude(id__in=exclude_ids or [])
        if workspace is not None:
            queryset = queryset.filter(workspace=workspace)
        if search:
            queryset = queryset.filter(name__icontains=search)
        return queryset.annotate(
            subject_id=F("id"),
            subject_type=Value(self.type, output_field=CharField()),
            subject_name=F("name"),
            subject_label=F("name"),
            subject_email=Value(None, output_field=CharField()),
            subject_count=Count("subjects"),
            subject_user_type=Value(None, output_field=CharField()),
        ).values(
            "subject_id",
            "subject_type",
            "subject_name",
            "subject_label",
            "subject_email",
            "subject_count",
            "subject_user_type",
        )

    def are_in_workspace(
        self,
        subjects: List[Subject],
        workspace: Workspace,
        include_trash: bool = False,
    ) -> List[bool]:
        team_manager = Team.objects_and_trash if include_trash else Team.objects
        team_ids_in_workspace = set(
            team_manager.filter(
                id__in=[s.id for s in subjects],
                workspace=workspace,
            ).values_list("id", flat=True)
        )

        return [t.id in team_ids_in_workspace for t in subjects]

    def get_serializer(self, model_instance, **kwargs):
        return SubjectTeamSerializer(model_instance, **kwargs)

    def are_valid_usage_delegates(
        self, subjects: List[Team], workspace: Workspace
    ) -> List[bool]:
        """Check already loaded teams without querying their workspace again."""
        return [
            not team.trashed and team.workspace_id == workspace.id for team in subjects
        ]

    def get_user_ids_included_in_subjects(
        self, subjects: List[Team]
    ) -> dict[int, set[int]]:
        """Read human membership IDs in one batch, reusing request-local results."""
        missing = object()
        included = {}
        unresolved = []
        for team_id in {subject.id for subject in subjects}:
            user_ids = local_cache.get_if_cached(
                f"subject_members_{self.type}_{team_id}", missing
            )
            if user_ids is missing:
                unresolved.append(team_id)
                included[team_id] = set()
            else:
                included[team_id] = user_ids
        if not unresolved:
            return included
        memberships = TeamSubject.objects_and_trash.filter(
            team_id__in=unresolved,
            subject_type=ContentType.objects.get_for_model(User),
            subject_id__in=User.objects.values("id"),
        ).values_list("team_id", "subject_id")
        for team_id, user_id in memberships:
            included[team_id].add(user_id)
        for team_id in unresolved:
            local_cache.get(f"subject_members_{self.type}_{team_id}", included[team_id])
        return included

    def get_users_included_in_subject(self, subject: Team) -> List[AbstractUser]:
        return list(
            User.objects.filter(
                pk__in=TeamSubject.objects_and_trash.filter(
                    team_id=subject.id,
                    subject_type=ContentType.objects.get_for_model(User),
                ).values_list("subject_id", flat=True)
            )
        )
