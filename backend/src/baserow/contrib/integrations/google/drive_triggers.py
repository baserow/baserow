"""Drive changes are snapshots. A file version can appear on multiple pages."""

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from baserow.core.services.exceptions import RemoteRefusedDispatchException
from baserow.core.services.registries import TriggerServiceTypeMixin

from . import drive_api as api
from .drive_service_types import GoogleDriveServiceType
from .models import (
    GoogleDriveNewFileService,
    GoogleDriveSubscription,
    GoogleDriveUpdatedFileService,
)


class GoogleDriveTriggerServiceType(TriggerServiceTypeMixin, GoogleDriveServiceType):
    """Reusable file subscription. Document types can constrain the MIME type."""

    fixed_mime_type = ""
    event_kind = ""
    option_fields = ["folder_id", "drive_id", "mime_type", "file_id"]
    events_can_be_skipped = False

    def can_be_immediately_dispatched(self, service):
        return True

    def on_activation_change(self, service, active):
        if active:
            self.arm(service)
        else:
            GoogleDriveSubscription.objects.filter(service=service).delete()

    def arm(self, service):
        """Schedule the initial cursor after publication without doing network I/O."""
        GoogleDriveSubscription.objects.filter(service=service).delete()
        if service.integration_id:
            integration = self.get_oauth_integration(service)
            GoogleDriveSubscription.objects.create(
                service=service, generation=integration.generation, due=timezone.now()
            )

    def matches_file(self, service, file):
        """Check the current location and type, including mandatory product filters."""
        mime = self.fixed_mime_type or service.mime_type
        return (
            not file.get("trashed")
            and (not mime or file.get("mimeType") == mime)
            and (not service.file_id or service.file_id == file.get("id"))
            and (not service.folder_id or service.folder_id in file.get("parents", []))
            and (file.get("driveId") or "") == service.drive_id
        )

    def dispatch_data(self, service, resolved_values, dispatch_context):
        """Tests and on-demand runs sample current metadata without touching a cursor."""
        if dispatch_context.event_payload is not None:
            return dispatch_context.event_payload
        if service.file_id:
            files = [api.get_file(self, service, service.file_id)]
        else:
            files, _ = api.list_files(
                self,
                service,
                folder_id=service.folder_id,
                drive_id=service.drive_id,
                mime_type=self.fixed_mime_type or service.mime_type,
                limit=10,
            )
        for file in files:
            if self.matches_file(service, file):
                return file
        raise RemoteRefusedDispatchException(
            "No accessible file matches the Drive trigger filters."
        )

    def fetch_page(self, service, cursor):
        """Read one bounded page. An empty cursor takes a baseline without replay."""
        params = {"supportsAllDrives": "true"}
        if service.drive_id:
            params["driveId"] = api.identifier(service.drive_id)
        if not cursor:
            result = api.request_json(
                self, service, "changes/startPageToken", params=params
            )
            token = result.get("startPageToken")
            changes = []
        else:
            result = api.request_json(
                self,
                service,
                "changes",
                params={
                    **params,
                    "pageToken": cursor,
                    "pageSize": 25,
                    "spaces": "drive",
                    "includeItemsFromAllDrives": "true"
                    if service.drive_id
                    else "false",
                    "fields": f"nextPageToken,newStartPageToken,changes(removed,file({api.FILE_FIELDS}))",
                },
            )
            token = result.get("nextPageToken") or result.get("newStartPageToken")
            changes = result.get("changes")
        if not isinstance(token, str) or not token or not isinstance(changes, list):
            raise RemoteRefusedDispatchException(
                "Drive returned an invalid change page."
            )
        return token, changes

    def observed_files(self, service, changes, baseline):
        """Only creation or modification timestamps after the baseline qualify."""
        for change in changes:
            file = change.get("file")
            if (
                change.get("removed")
                or not isinstance(file, dict)
                or not all(
                    file.get(key)
                    for key in (
                        "id",
                        "name",
                        "mimeType",
                        "version",
                        "createdTime",
                        "modifiedTime",
                    )
                )
                or not self.matches_file(service, file)
            ):
                continue
            created = parse_datetime(file.get("createdTime", ""))
            modified = parse_datetime(file.get("modifiedTime", ""))
            if (
                not created
                or not modified
                or timezone.is_naive(created)
                or timezone.is_naive(modified)
            ):
                continue
            if self.event_kind == "created":
                matches = created > baseline
            else:
                matches = modified > max(created, baseline)
            if matches:
                yield api.file_metadata(file)


class GoogleDriveNewFileServiceType(GoogleDriveTriggerServiceType):
    type = "google_drive_new_file"
    model_class = GoogleDriveNewFileService
    event_kind = "created"


class GoogleDriveUpdatedFileServiceType(GoogleDriveTriggerServiceType):
    type = "google_drive_updated_file"
    model_class = GoogleDriveUpdatedFileService
    event_kind = "updated"
