from django.db import DEFAULT_DB_ALIAS

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from baserow.api.applications.serializers import (
    PolymorphicApplicationResponseSerializer,
)
from baserow.api.serializers import FileURLSerializerMixin
from baserow.config.db_routers import set_db_alias
from baserow.core.import_export.handler import ImportExportHandler
from baserow.core.jobs.constants import JOB_FINISHED
from baserow.core.models import Application, ImportExportResource
from baserow.core.service import CoreService


class ImportResourceSerializer(serializers.ModelSerializer):
    name = serializers.SerializerMethodField()

    def get_name(self, instance):
        return (
            instance.original_name
            if instance.original_name
            else instance.get_archive_name()
        )

    class Meta:
        model = ImportExportResource
        fields = ("id", "name", "size")


class ExportWorkspaceExportedFileURLSerializerMixin(FileURLSerializerMixin):
    exported_file_name = serializers.SerializerMethodField()

    def _get_exported_file_name(self, instance):
        resource = instance.resource
        return resource.get_archive_name() if resource else None

    @extend_schema_field(OpenApiTypes.STR)
    def get_exported_file_name(self, instance):
        resource_file_name = self._get_exported_file_name(instance)
        return f"export_{resource_file_name}" if resource_file_name else None

    def get_handler(self):
        return ImportExportHandler()


class InstalledApplicationsSerializer(serializers.JSONField):
    """
    Serializes the applications that an import job installed. Must be used with
    `source="*"`, because the `application_ids` of a job are the requested ids of the
    export file until the job is finished.
    """

    def to_representation(self, job):
        # The response has the cached state, which can be ahead of the loaded job. The
        # cache is cleared once the job is saved, so it's read before the job is.
        if job.state != JOB_FINISHED:
            cached_state = job.get_cached_state()
            # A read replica can be behind the cache, for the applications too.
            set_db_alias(DEFAULT_DB_ALIAS)
            job.refresh_from_db(fields=["state", "application_ids"])
            if cached_state == JOB_FINISHED:
                job.state = JOB_FINISHED

        if job.state != JOB_FINISHED:
            return None

        if job.workspace is None or not job.application_ids:
            return []

        applications = CoreService().list_applications_in_workspace(
            job.user,
            job.workspace,
            base_queryset=Application.objects.filter(id__in=job.application_ids),
        )
        return PolymorphicApplicationResponseSerializer(
            applications, many=True, context={"user": job.user}
        ).data
