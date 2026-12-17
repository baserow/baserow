from baserow.contrib.integrations.nested_results import NestedResultMixin
from baserow.contrib.integrations.oauth_account.service_types import (
    API_OPERATION_TIMEOUT_SECONDS,
)
from baserow.core.formula.validator import ensure_string
from baserow.core.services.exceptions import (
    DispatchException,
    InvalidContextContentDispatchException,
    RemoteBusyDispatchException,
    RemoteRefusedDispatchException,
    RuntimeDispatchException,
)
from baserow.core.services.registries import DispatchTypes
from baserow.core.services.types import FormulaToResolve

from . import docs_models as models
from .docs import (
    MAX_TEXT,
    document_id,
    document_info,
    project_document,
    replace_request,
    template_requests,
)
from .drive_api import DRIVE_FILE_SCOPE, copy_file
from .drive_service_types import GoogleDriveServiceType
from .drive_triggers import GoogleDriveTriggerServiceType

DOCS_MIME = "application/vnd.google-apps.document"
DOCS_API = "https://docs.googleapis.com/v1/documents"
DOCS_SCOPE = "https://www.googleapis.com/auth/documents"


def required(value, field, limit=MAX_TEXT):
    if not value or len(value) > limit:
        raise InvalidContextContentDispatchException(
            f"Enter {field} (up to {limit} characters)."
        )
    return value


class GoogleDocsServiceType(GoogleDriveServiceType):
    """Reuse Drive account validation, formula serialization and request limits."""

    dispatch_types = [DispatchTypes.ACTION]
    permission_description = "edit Google documents"
    required_scopes = [DOCS_SCOPE]
    request_count = 1

    def outdates_sample_data(self, changes):
        return bool(set(changes) & {*self.allowed_fields, "integration"})

    def formulas_to_resolve(self, service):
        return [
            FormulaToResolve(
                name,
                getattr(service, name),
                (lambda value: value) if name == "variables" else ensure_string,
                f'property "{name}"',
            )
            for name in self.simple_formula_fields
        ]

    def api_error_exception(self, exc):
        """Keep provider messages private and respect long backoffs across runs."""
        if exc.retry_after is not None:
            return RemoteRefusedDispatchException(
                f"Google asked to wait {exc.retry_after} seconds. Check the document before retrying."
            )
        if exc.code in (
            "rateLimitExceeded",
            "userRateLimitExceeded",
            "dailyLimitExceeded",
        ):
            return RemoteBusyDispatchException(
                "Google Docs quota exceeded. Try again later."
            )
        if exc.status_code == 403:
            return RemoteRefusedDispatchException(
                "Google refused access. Check sharing, granted scopes, API enablement and quota."
            )
        if exc.status_code == 400:
            return RemoteRefusedDispatchException(
                "Check the document type, tab ID and input text."
            )
        if exc.status_code == 404:
            return RemoteRefusedDispatchException(
                "Check the document ID and sharing with the connected account."
            )
        if exc.status_code in (429, 503, 504):
            return RemoteBusyDispatchException("Google Docs is busy. Try again later.")
        return RemoteRefusedDispatchException(
            f"Google refused the request (HTTP {exc.status_code})."
        )

    def request_json(self, service, method, suffix="", **kwargs):
        """Accept only object responses from the fixed Docs endpoint."""
        response = self.request_as_account(
            service, method, DOCS_API + suffix, response_limit=5_000_000, **kwargs
        )
        try:
            data = response.json()
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise RemoteRefusedDispatchException(
                "Google Docs returned an invalid response."
            )
        return data

    def dispatch_data(self, service, resolved_values, dispatch_context):
        """Prevent Automation retries after a write with an unknown outcome."""
        try:
            return self.execute(service, resolved_values)
        except RuntimeDispatchException as exc:
            if DispatchTypes.DATA in self.dispatch_types:
                raise
            raise RemoteRefusedDispatchException(
                "Could not confirm the Google Docs write. Check Drive before trying again."
            ) from exc

    def batch_update(self, service, identifier, requests):
        """Send the complete edit as one atomic batch."""
        data = self.request_json(
            service, "POST", f"/{identifier}:batchUpdate", json={"requests": requests}
        )
        if data.get("documentId") != identifier:
            raise RemoteRefusedDispatchException(
                "Check the document. Google did not confirm the update."
            )

    def get_schema_name(self, service):
        return f"{self.model_class.__name__}{service.id}Schema"

    def generate_schema(self, service, allowed_fields=None):
        """Expose metadata on every operation and tab contents on reads."""
        properties = {
            key: {"type": "string", "title": title}
            for key, title in (
                ("document_id", "Document ID"),
                ("file_id", "File ID"),
                ("title", "Title"),
                ("url", "URL"),
            )
        }
        properties.update(self.extra_properties())
        if allowed_fields is not None:
            properties = {k: v for k, v in properties.items() if k in allowed_fields}
        return {
            "title": self.get_schema_name(service),
            "type": "object",
            "properties": properties,
        }

    def extra_properties(self):
        return {}

    def max_dispatch_seconds(self, service):
        return API_OPERATION_TIMEOUT_SECONDS * (2 * self.request_count + 1)


class GoogleDocsCreateDocumentServiceType(GoogleDocsServiceType):
    type = "google_docs_create_document"
    model_class = models.GoogleDocsCreateDocumentService
    simple_formula_fields = ["title"]
    required_scopes = [DRIVE_FILE_SCOPE]
    permission_description = "create Google documents"

    def execute(self, service, values):
        title = required(values["title"].strip(), "a title", 255)
        data = self.request_json(service, "POST", json={"title": title})
        return document_info(data.get("documentId"), data.get("title"))


class GoogleDocsReadDocumentServiceType(NestedResultMixin, GoogleDocsServiceType):
    type = "google_docs_read_document"
    model_class = models.GoogleDocsReadDocumentService
    simple_formula_fields = ["document_id"]
    dispatch_types = [DispatchTypes.DATA, DispatchTypes.ACTION]
    required_scopes = [DOCS_SCOPE + ".readonly"]
    permission_description = "read Google documents"

    def execute(self, service, values):
        """Fetch all tabs, including nested tabs, in one bounded response."""
        identifier = document_id(values["document_id"])
        data = self.request_json(
            service,
            "GET",
            f"/{identifier}",
            params={"includeTabsContent": "true", "fields": "documentId,title,tabs"},
        )
        return project_document(data)

    def generate_schema(self, service, allowed_fields=None):
        return self._filter_properties(super().generate_schema(service), allowed_fields)

    def extra_properties(self):
        """Expose plain text and individual tab results for downstream formulas."""
        return {
            "text": {"type": "string", "title": "Text"},
            "truncated": {"type": "boolean", "title": "Truncated"},
            "tabs": {
                "type": "array",
                "title": "Tabs",
                "items": {
                    "type": "object",
                    "properties": {
                        name: {"type": "string", "title": title}
                        for name, title in (
                            ("tab_id", "Tab ID"),
                            ("title", "Title"),
                            ("text", "Text"),
                        )
                    },
                },
            },
        }


class GoogleDocsEditServiceType(GoogleDocsServiceType):
    request_count = 2

    def execute(self, service, values):
        """Read metadata before editing so a failed read never follows a write."""
        identifier = document_id(values["document_id"])
        tab_id = values["tab_id"].strip()
        if len(tab_id) > 256:
            raise InvalidContextContentDispatchException("Invalid tab ID.")
        request = self.edit_request(values, tab_id)
        data = self.request_json(
            service, "GET", f"/{identifier}", params={"fields": "documentId,title"}
        )
        info = document_info(identifier, data.get("title"))
        self.batch_update(service, identifier, [request])
        return info


class GoogleDocsAppendTextServiceType(GoogleDocsEditServiceType):
    type = "google_docs_append_text"
    model_class = models.GoogleDocsAppendTextService
    simple_formula_fields = ["document_id", "tab_id", "text"]

    def edit_request(self, values, tab_id):
        return {
            "insertText": {
                "endOfSegmentLocation": {"tabId": tab_id} if tab_id else {},
                "text": required(values["text"], "text"),
            }
        }


class GoogleDocsReplaceTextServiceType(GoogleDocsEditServiceType):
    type = "google_docs_replace_text"
    model_class = models.GoogleDocsReplaceTextService
    simple_formula_fields = ["document_id", "tab_id", "search_text", "replacement"]

    def edit_request(self, values, tab_id):
        if len(values["replacement"]) > MAX_TEXT:
            raise InvalidContextContentDispatchException(
                "Replacement exceeds 100,000 characters."
            )
        return replace_request(
            required(values["search_text"], "search text"),
            values["replacement"],
            tab_id,
        )


class GoogleDocsCreateFromTemplateServiceType(GoogleDocsServiceType):
    type = "google_docs_create_from_template"
    model_class = models.GoogleDocsCreateFromTemplateService
    simple_formula_fields = ["template_id", "title", "variables"]
    required_scopes = [DRIVE_FILE_SCOPE]
    permission_description = "copy and edit files shared with this app"
    request_count = 3

    def execute(self, service, values):
        """Validate the source and all replacements before creating a private copy."""
        source = document_id(values["template_id"])
        title = required(values["title"].strip(), "a title", 255)
        requests = template_requests(values["variables"])
        template = self.request_json(
            service, "GET", f"/{source}", params={"fields": "documentId"}
        )
        if template.get("documentId") != source:
            raise RemoteRefusedDispatchException(
                "Google did not confirm the template ID."
            )
        copied = copy_file(self, service, source, name=title, folder_id="root")
        info = document_info(copied.get("id"), copied.get("name", title))
        if info["file_id"] == source or copied["mimeType"] != DOCS_MIME:
            raise RemoteRefusedDispatchException(
                "Drive did not return a separate template copy."
            )
        if requests:
            try:
                self.batch_update(service, info["file_id"], requests)
            except DispatchException as exc:
                raise RemoteRefusedDispatchException(
                    f"Drive created {info['url']} but replacement was not confirmed. "
                    "Inspect and finish this copy before retrying to avoid duplicates."
                ) from exc
        return info


class GoogleDocsTriggerServiceType(GoogleDriveTriggerServiceType):
    option_fields = ["folder_id", "drive_id", "file_id"]
    fixed_mime_type = DOCS_MIME

    def outdates_sample_data(self, changes):
        return bool(set(changes) & {*self.allowed_fields, "integration"})

    def dispatch_data(self, service, resolved_values, dispatch_context):
        event = dispatch_context.event_payload
        if event is not None and (
            not isinstance(event, dict) or not self.matches_file(service, event)
        ):
            raise RemoteRefusedDispatchException(
                "This event does not match the document filters."
            )
        return super().dispatch_data(service, resolved_values, dispatch_context)


class GoogleDocsDocumentCreatedTriggerServiceType(GoogleDocsTriggerServiceType):
    type = "google_docs_document_created"
    model_class = models.GoogleDocsDocumentCreatedTriggerService
    event_kind = "created"


class GoogleDocsDocumentUpdatedTriggerServiceType(GoogleDocsTriggerServiceType):
    type = "google_docs_document_updated"
    model_class = models.GoogleDocsDocumentUpdatedTriggerService
    event_kind = "updated"
