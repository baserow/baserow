from typing import Any

from django.utils.functional import lazy

from drf_spectacular.openapi import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from baserow.api.polymorphic import PolymorphicRequestSerializer, PolymorphicSerializer
from baserow.api.workspaces.serializers import WorkspaceSerializer
from baserow.core.ai_provider.resolution import load_ai_provider_state
from baserow.core.jobs.models import Job
from baserow.core.models import (
    Application,
    DuplicateApplicationJob,
    InstallTemplateJob,
)
from baserow.core.registries import application_type_registry
from baserow.core.service import CoreService


class LastViewedField(serializers.DateTimeField):
    """
    Read from the per user context instead of the instance. Not a
    `SerializerMethodField` because read only fields are always documented as
    required, while responses that are not for a specific user leave the key out.
    """

    def __init__(self, **kwargs):
        super().__init__(required=False, allow_null=True, source="*", **kwargs)

    def to_representation(self, value):
        last_viewed = self.context.get("last_viewed_per_application", {}).get(value.id)
        return super().to_representation(last_viewed) if last_viewed else None


class PendingCountField(serializers.IntegerField):
    """
    Read from the per user context instead of the instance, for the same reason as
    `LastViewedField`.
    """

    def __init__(self, **kwargs: Any) -> None:
        """
        :param kwargs: The remaining field arguments, such as the help text.
        """

        super().__init__(required=False, source="*", **kwargs)

    def to_representation(self, value: Application) -> int:
        """
        :param value: The application being serialized.
        :return: How many things wait for the requesting user in it, 0 if unknown.
        """

        return self.context.get("pending_count_per_application", {}).get(value.id, 0)


class ApplicationSerializer(serializers.ModelSerializer):
    type = serializers.SerializerMethodField()
    workspace = WorkspaceSerializer(
        help_text="The workspace that the application belongs to."
    )
    last_viewed = LastViewedField(
        help_text="When the requesting user last opened something in this "
        "application, or null if never. Only present in responses to a user."
    )
    pending_count = PendingCountField(
        help_text="How many things in this application wait for the requesting "
        "user to act, such as tool calls to approve. Only present in responses to "
        "a user."
    )

    class Meta:
        model = Application
        fields = (
            "id",
            "name",
            "order",
            "type",
            "workspace",
            "created_on",
            "last_viewed",
            "pending_count",
        )
        extra_kwargs = {"id": {"read_only": True}}

    @extend_schema_field(OpenApiTypes.STR)
    def get_type(self, instance):
        return application_type_registry.get_by_model(instance.specific_class).type

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Only the views that know the requesting user provide the values. Anything
        # else (realtime payloads, jobs) leaves the key out rather than sending a
        # `null` that would overwrite what the client already knows.
        if "last_viewed_per_application" not in self.context:
            data.pop("last_viewed", None)
        if "pending_count_per_application" not in self.context:
            data.pop("pending_count", None)
        return data


class PolymorphicApplicationResponseSerializer(PolymorphicSerializer):
    base_class = ApplicationSerializer
    registry = application_type_registry
    request = False


class PublicPolymorphicApplicationResponseSerializer(
    PolymorphicApplicationResponseSerializer
):
    name_prefix = "public_"
    extra_params = {"public": True}


def get_user_managed_application_types():
    """
    Returns the application types that people create and change through the API:
    every type but those Baserow keeps for a workspace, like the shared application
    that owns the workspace integrations.

    :return: The application types.
    """

    return [
        application_type
        for application_type in application_type_registry.get_all()
        if application_type.is_user_managed
    ]


class BaseApplicationCreatePolymorphicSerializer(serializers.ModelSerializer):
    # Lazy, so the types registered after this module is imported are included.
    type = serializers.ChoiceField(
        choices=lazy(
            lambda: [
                application_type.type
                for application_type in get_user_managed_application_types()
            ],
            list,
        )()
    )
    init_with_data = serializers.BooleanField(default=False)

    class Meta:
        model = Application
        fields = ("name", "type", "init_with_data")


class PolymorphicApplicationCreateSerializer(PolymorphicRequestSerializer):
    base_class = BaseApplicationCreatePolymorphicSerializer
    registry = application_type_registry

    @classmethod
    def get_request_types(cls):
        return get_user_managed_application_types()


class BaseApplicationUpdatePolymorphicSerializer(serializers.ModelSerializer):
    class Meta:
        model = Application
        fields = ("name",)


class PolymorphicApplicationUpdateSerializer(PolymorphicRequestSerializer):
    base_class = BaseApplicationUpdatePolymorphicSerializer
    registry = application_type_registry

    # Changing an application Baserow keeps for a workspace is refused, see
    # `ApplicationType.is_user_managed`.
    @classmethod
    def get_request_types(cls):
        return get_user_managed_application_types()


class OrderApplicationsSerializer(serializers.Serializer):
    application_ids = serializers.ListField(
        child=serializers.IntegerField(),
        help_text="Application ids in the desired order.",
    )


def _get_job_application_ids(job: Job) -> list[int]:
    """
    :param job: A specific job of any type.
    :return: The ids of the applications that the response of the job contains.
    """

    if isinstance(job, InstallTemplateJob):
        return job.installed_applications
    if isinstance(job, DuplicateApplicationJob):
        application_ids = [job.original_application_id, job.duplicated_application_id]
        return [app_id for app_id in application_ids if app_id is not None]
    return []


def get_job_applications(job: Job, context: dict[str, Any]) -> dict[int, Application]:
    """
    Returns the applications of the job that its user can list at the time of the
    response. When jobs are listed, the applications of all of them are loaded at once.

    :param job: The specific job being serialized.
    :param context: The serializer context, which the serializers of listed jobs share.
        The loaded applications are kept in it.
    :return: The specific applications per id. Can include those of other listed jobs
        of the same user.
    """

    applications_per_user = context.setdefault("job_applications_per_user", {})
    if job.user_id not in applications_per_user:
        application_ids = {
            application_id
            for other in context.get("jobs", [job])
            if other.user_id == job.user_id
            for application_id in _get_job_application_ids(other)
        }
        queryset = Application.objects.filter(id__in=application_ids)
        workspaces = list(
            CoreService()
            .list_workspaces(job.user)
            .filter(id__in=queryset.values("workspace_id"))
            .order_by("id")
        )
        applications = []
        if workspaces:
            applications = CoreService().filter_applications_in_workspaces(
                job.user,
                workspaces,
                queryset.filter(workspace__in=workspaces)
                .select_related("workspace")
                .order_by("workspace_id", "order", "id"),
            )
            context.setdefault("ai_provider_states", {}).update(
                load_ai_provider_state(workspaces)
            )
        applications_per_user[job.user_id] = {
            application.id: application for application in applications
        }
    return applications_per_user[job.user_id]


class JobApplicationSerializer(PolymorphicApplicationResponseSerializer):
    """
    Serializes the application that a foreign key of a job refers to, or `None` if the
    user of the job can't list it.
    """

    def get_attribute(self, job: Job) -> Application | None:
        application_id = getattr(job, f"{self.field_name}_id")
        if application_id is None:
            return None
        return get_job_applications(job, self.context).get(application_id)


class InstallTemplateJobApplicationsSerializer(serializers.JSONField):
    """
    Serializes the installed applications that the user of the job can list, or `None`
    as long as nothing is installed.
    """

    def get_attribute(self, job: InstallTemplateJob) -> list[Application] | None:
        if not job.installed_applications:
            return None
        return [
            application
            for application in get_job_applications(job, self.context).values()
            if application.id in job.installed_applications
        ]

    def to_representation(self, applications: list[Application]) -> list[dict]:
        return PolymorphicApplicationResponseSerializer(
            applications, many=True, context=self.context
        ).data
