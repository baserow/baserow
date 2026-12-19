import base64

from django.core.files.storage import Storage
from django.db import transaction
from django.db.models import Prefetch
from django.db.transaction import Atomic
from django.urls import include, path

from pycrdt import Doc, XmlElement

from baserow.core.feature_flags import FF_DOCS, feature_flag_is_enabled
from baserow.core.models import Application, Workspace
from baserow.core.registries import ApplicationType, ImportExportConfig
from baserow.core.storage import ExportZipFile
from baserow.core.utils import ChildProgressBuilder

from .exceptions import DocsPageContentTooLarge, InvalidDocsPageUpdate
from .handler import MAX_PAGE_CONTENT_SIZE, get_page_text, iter_elements
from .models import Docs, DocsPage


class DocsApplicationType(ApplicationType):
    type = "docs"
    model_class = Docs
    serializer_field_names = ["pages"]
    request_serializer_field_names = []

    @property
    def serializer_field_overrides(self):
        from .api.serializers import DocsPageSerializer

        return {"pages": DocsPageSerializer(many=True, read_only=True)}

    request_serializer_field_overrides = {}

    def get_api_urls(self):
        from .api import urls as api_urls

        return [path("docs/", include(api_urls, namespace=self.type))]

    def export_safe_transaction_context(self, application: Application) -> Atomic:
        return transaction.atomic()

    def enhance_queryset(self, queryset):
        # The page list only needs titles. Content is loaded per page.
        return queryset.prefetch_related(
            Prefetch("pages", queryset=DocsPage.objects.defer("content", "text"))
        )

    def enhance_and_filter_queryset_for_workspaces(self, queryset, user, workspaces):
        return self.enhance_queryset(queryset)

    def pre_delete(self, application: Docs):
        from baserow.contrib.docs.notification_types import (
            DocsPageMentionNotificationType,
        )

        page_ids = application.pages(manager="objects_and_trash").values_list(
            "id", flat=True
        )
        DocsPageMentionNotificationType.delete_page_notifications(list(page_ids))

    def is_enabled_for_user(self, user) -> bool:
        return feature_flag_is_enabled(FF_DOCS, user=user)

    def create_application(self, user, workspace, init_with_data=False, **kwargs):
        feature_flag_is_enabled(FF_DOCS, user=user, raise_if_disabled=True)
        return super().create_application(user, workspace, init_with_data, **kwargs)

    def init_application(self, user, application: Docs) -> None:
        DocsPage.objects.create(docs=application, title="", order=1)

    def export_serialized(
        self,
        docs: Docs,
        import_export_config: ImportExportConfig,
        files_zip: ExportZipFile | None = None,
        storage: Storage | None = None,
        progress_builder: ChildProgressBuilder | None = None,
    ):
        serialized = super().export_serialized(
            docs, import_export_config, files_zip, storage, progress_builder
        )
        serialized["pages"] = [
            {
                "id": page.id,
                "title": page.title,
                "order": page.order,
                "content": base64.b64encode(bytes(page.content)).decode(),
            }
            for page in docs.pages.all()
        ]
        return serialized

    def import_serialized(
        self,
        workspace: Workspace,
        serialized_values: dict,
        import_export_config: ImportExportConfig,
        id_mapping: dict,
        files_zip: ExportZipFile | None = None,
        storage: Storage | None = None,
        progress_builder: ChildProgressBuilder | None = None,
    ) -> Application:
        user = (
            import_export_config.copied_by
            or import_export_config.imported_by
            or import_export_config.restored_by
        )
        feature_flag_is_enabled(FF_DOCS, user=user, raise_if_disabled=True)
        serialized_pages = serialized_values.pop("pages", [])
        docs = super().import_serialized(
            workspace,
            serialized_values,
            import_export_config,
            id_mapping,
            files_zip,
            storage,
            progress_builder,
        )
        id_mapping.setdefault("docs_pages", {})
        for serialized_page in serialized_pages:
            content = self._import_page_content(
                serialized_page["content"], id_mapping, import_export_config
            )
            page = DocsPage.objects.create(
                docs=docs,
                title=serialized_page["title"],
                order=serialized_page["order"],
                content=content,
                text=get_page_text(content),
            )
            id_mapping["docs_pages"][serialized_page["id"]] = page.id
        return docs

    def _import_page_content(
        self,
        serialized_content: str,
        id_mapping: dict,
        import_export_config: ImportExportConfig,
    ) -> bytes:
        """
        Rejects content that isn't valid Yjs, which every later edit of the page
        would fail to merge into, or that is too large to edit. Database view
        blocks are pointed at the imported copy of their table.
        """

        try:
            update = base64.b64decode(serialized_content, validate=True)
        except (ValueError, TypeError) as exc:
            raise InvalidDocsPageUpdate(str(exc)) from exc
        # A page nobody typed in has no content yet.
        if not update:
            return b""
        doc = Doc()
        try:
            doc.apply_update(update)
        except ValueError as exc:
            raise InvalidDocsPageUpdate(str(exc)) from exc
        for element in iter_elements(doc):
            if element.tag == "databaseView":
                self._import_database_view(element, id_mapping, import_export_config)
        content = doc.get_update()
        if len(content) > MAX_PAGE_CONTENT_SIZE:
            raise DocsPageContentTooLarge
        return content

    def _import_database_view(
        self,
        element: XmlElement,
        id_mapping: dict,
        import_export_config: ImportExportConfig,
    ):
        """
        Points a database view block at the table and view imported with it. A
        block whose table isn't part of the import keeps it only in a duplicate,
        which stays on this instance. Otherwise it's cleared, so it can't show the
        rows of an unrelated table that happens to have the same id.
        """

        def old_id(name):
            try:
                return int(float(element.attributes.get(name)))
            except (TypeError, ValueError, OverflowError):
                return None

        table_id = old_id("tableId")
        tables = id_mapping.get("database_tables", {})
        if table_id in tables:
            new_ids = {
                "databaseId": id_mapping.get("applications", {}).get(
                    old_id("databaseId")
                ),
                "tableId": tables[table_id],
                "viewId": id_mapping.get("database_views", {}).get(old_id("viewId")),
            }
        elif import_export_config.keeps_unmapped_references:
            return
        else:
            new_ids = {"databaseId": None, "tableId": None, "viewId": None}
        for name, value in new_ids.items():
            # Floats, because the editor reads Yjs integers as BigInt.
            element.attributes[name] = None if value is None else float(value)
