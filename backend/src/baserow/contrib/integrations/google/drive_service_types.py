import base64

from rest_framework import serializers

from baserow.contrib.integrations.oauth_account.service_types import (
    OAuthAccountServiceTypeMixin,
)
from baserow.core.feature_flags import FF_GOOGLE_INTEGRATION, feature_flag_is_enabled
from baserow.core.formula.serializers import FormulaSerializerField
from baserow.core.formula.validator import ensure_file, ensure_string
from baserow.core.services.exceptions import (
    InvalidContextContentDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.registries import (
    DispatchTypes,
    ListServiceTypeMixin,
    ServiceType,
)
from baserow.core.services.types import DispatchResult, FormulaToResolve, ServiceDict

from . import drive_api as api
from . import models


class GoogleDriveServiceType(OAuthAccountServiceTypeMixin, ServiceType):
    """Common consent, configuration and file metadata for Drive v3 operations."""

    integration_type = "google"
    required_scopes = [api.DRIVE_METADATA_SCOPE]
    permission_description = "read Google Drive file metadata"
    dispatch_types = [DispatchTypes.DATA, DispatchTypes.ACTION]
    simple_formula_fields = []
    option_fields = []
    SerializedDict = ServiceDict
    public_serializer_field_names = ["integration_id"]
    binary = False

    def get_property_names(self):
        return list(dict.fromkeys([*ServiceDict.__annotations__, *self.allowed_fields]))

    @property
    def allowed_fields(self):
        return ["integration_id", *self.simple_formula_fields, *self.option_fields]

    @property
    def serializer_field_names(self):
        return self.allowed_fields

    @property
    def sensitive_fields(self):
        return self.simple_formula_fields

    @property
    def serializer_field_overrides(self):
        return {
            "integration_id": serializers.IntegerField(required=False, allow_null=True),
            **{name: FormulaSerializerField() for name in self.simple_formula_fields},
        }

    @property
    def public_serializer_field_overrides(self):
        return {"integration_id": self.serializer_field_overrides["integration_id"]}

    def formulas_to_resolve(self, service):
        return [
            FormulaToResolve(
                name,
                getattr(service, name),
                ensure_file if name == "file" else ensure_string,
                f'property "{name}"',
            )
            for name in self.simple_formula_fields
        ]

    def check_enabled(self, service):
        integration = self.get_oauth_integration(service)
        if not feature_flag_is_enabled(
            FF_GOOGLE_INTEGRATION, user=integration.connected_by
        ):
            raise ServiceImproperlyConfiguredDispatchException(
                "Google integrations are disabled."
            )
        return integration

    def request_as_account(self, service, *args, **kwargs):
        self.check_enabled(service)
        return super().request_as_account(service, *args, **kwargs)

    def get_api_error_code(self, response):
        try:
            return response.json()["error"]["errors"][0]["reason"]
        except (ValueError, KeyError, TypeError, IndexError):
            return ""

    def api_error_exception(self, exc):
        """Keep provider messages private and pass quota delays to the poller."""
        if exc.status_code in (429, 503, 504) or exc.code in (
            "rateLimitExceeded",
            "userRateLimitExceeded",
            "dailyLimitExceeded",
        ):
            error = RemoteBusyDispatchException(
                "Google Drive is busy. Try again later."
            )
            error.retry_after = exc.retry_after
            return error
        if exc.status_code in (403, 404):
            return RemoteRefusedDispatchException(
                "Check the Drive ID, account access and granted permissions. Reconnect Google if necessary."
            )
        return RemoteRefusedDispatchException(
            f"Drive refused the request (HTTP {exc.status_code})."
        )

    def dispatch_transform(self, data):
        return DispatchResult(data=data)

    def max_dispatch_seconds(self, service):
        return 120

    def generate_schema(self, service, allowed_fields=None):
        """Match Drive's string IDs, int64 strings and optional parent list."""
        fields = {
            key: {"type": "string", "title": title}
            for key, title in [
                ("id", "File ID"),
                ("name", "Name"),
                ("mimeType", "MIME type"),
                ("webViewLink", "Web link"),
                ("createdTime", "Created at"),
                ("modifiedTime", "Modified at"),
                ("version", "Version"),
                ("driveId", "Shared drive ID"),
            ]
        }
        fields["parents"] = {
            "type": "array",
            "items": {"type": "string"},
            "title": "Parent folder IDs",
        }
        fields["trashed"] = {"type": "boolean", "title": "In trash"}
        if self.binary:
            fields["content"] = {"type": "string", "title": "Base64 content"}
            fields["contentType"] = {"type": "string", "title": "Content MIME type"}
        if allowed_fields is not None:
            fields = self.remove_unused_field_names(fields, allowed_fields)
        schema = {"type": "object", "properties": fields}
        if self.returns_list(service):
            schema = {"type": "array", "items": schema}
        return {"title": self.get_schema_name(service), **schema}


class GoogleDriveListFilesServiceType(ListServiceTypeMixin, GoogleDriveServiceType):
    type = "google_drive_list_files"
    model_class = models.GoogleDriveListFilesService
    simple_formula_fields = [
        "folder_id",
        "drive_id",
        "mime_type",
        "search",
        "page_token",
    ]

    def get_max_result_limit(self, service):
        return 100

    def get_default_result_limit(self, service):
        return 50

    def prepare_record_ids(self, record_ids):
        return [str(value) for value in record_ids]

    def dispatch_data(self, service, resolved_values, dispatch_context):
        """Translate offset pagination into at most five bounded Drive requests."""
        offset, count = dispatch_context.range(service)
        count = min(count or 50, 100)
        values = dict(resolved_values)
        files = []
        # A selector may reference a later page. Search within the same bounded
        # query so a supplied record ID cannot bypass the configured filters.
        select_one = (
            dispatch_context.only_record_id is not None
            and dispatch_context.is_adhoc_refinable(service)
        )
        if select_one:
            offset, count = 0, 1
        for _ in range(5):
            page, token = api.list_files(self, service, **values)
            if select_one:
                page = [
                    row
                    for row in page
                    if row["id"] == str(dispatch_context.only_record_id)
                ]
            files.extend(page)
            if not token or len(files) >= offset + count:
                break
            values["page_token"] = token
        if select_one:
            token = ""
        return {
            "results": files[offset : offset + count],
            "has_next_page": len(files) > offset + count
            or bool(token and len(files) == offset + count and offset + count < 500),
        }


class GoogleDriveGetFileServiceType(GoogleDriveServiceType):
    type = "google_drive_get_file"
    model_class = models.GoogleDriveGetFileService
    simple_formula_fields = ["file_id"]

    def dispatch_data(self, service, resolved_values, dispatch_context):
        return api.get_file(self, service, resolved_values["file_id"])


class GoogleDriveDownloadFileServiceType(GoogleDriveGetFileServiceType):
    type = "google_drive_download_file"
    model_class = models.GoogleDriveDownloadFileService
    required_scopes = [api.DRIVE_READONLY_SCOPE]
    permission_description = "read Google Drive file contents"
    binary = True
    export_pdf = False

    def dispatch_data(self, service, resolved_values, dispatch_context):
        """Keep binary data JSON-safe and distinguish PDF from source metadata."""
        metadata = super().dispatch_data(service, resolved_values, dispatch_context)
        file_id = api.identifier(resolved_values["file_id"])
        if self.export_pdf:
            content = api.export_file(self, service, file_id)
        else:
            content = self.request_as_account(
                service,
                "GET",
                f"{api.API}/files/{file_id}",
                params={"alt": "media", "supportsAllDrives": "true"},
                response_limit=api.MAX_BYTES,
            ).content
        return {
            **metadata,
            "content": base64.b64encode(content).decode(),
            "contentType": "application/pdf"
            if self.export_pdf
            else metadata["mimeType"],
        }


class GoogleDriveExportFileServiceType(GoogleDriveDownloadFileServiceType):
    type = "google_drive_export_file"
    model_class = models.GoogleDriveExportFileService
    export_pdf = True


class GoogleDriveWriteServiceType(GoogleDriveServiceType):
    dispatch_types = [DispatchTypes.ACTION]
    required_scopes = [api.DRIVE_FILE_SCOPE]
    permission_description = "create files and use files shared with this Google app"


class GoogleDriveUploadFileServiceType(GoogleDriveWriteServiceType):
    type = "google_drive_upload_file"
    model_class = models.GoogleDriveUploadFileService
    simple_formula_fields = ["file", "name", "folder_id"]

    def dispatch_data(self, service, resolved_values, dispatch_context):
        return api.upload_file(self, service, **resolved_values)


class GoogleDriveCopyFileServiceType(GoogleDriveWriteServiceType):
    type = "google_drive_copy_file"
    model_class = models.GoogleDriveCopyFileService
    simple_formula_fields = ["file_id", "name", "folder_id"]

    def dispatch_data(self, service, resolved_values, dispatch_context):
        return api.copy_file(self, service, **resolved_values)


class GoogleDriveCreateFolderServiceType(GoogleDriveWriteServiceType):
    type = "google_drive_create_folder"
    model_class = models.GoogleDriveCreateFolderService
    simple_formula_fields = ["name", "folder_id"]

    def dispatch_data(self, service, resolved_values, dispatch_context):
        if not resolved_values["name"].strip():
            raise InvalidContextContentDispatchException("Enter a folder name.")
        return api.file_metadata(
            api.request_json(
                self,
                service,
                "files",
                method="POST",
                params={"supportsAllDrives": "true", "fields": api.FILE_FIELDS},
                json={**api.destination(**resolved_values), "mimeType": api.FOLDER},
            )
        )
