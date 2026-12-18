import base64

from django.core.files.storage import Storage
from django.db import transaction
from django.db.models import Prefetch
from django.db.transaction import Atomic
from django.urls import include, path

from baserow.core.feature_flags import FF_DOCS, feature_flag_is_enabled
from baserow.core.models import Application, Workspace
from baserow.core.registries import ApplicationType, ImportExportConfig
from baserow.core.storage import ExportZipFile
from baserow.core.utils import ChildProgressBuilder

from .exceptions import DocsPageContentTooLarge
from .handler import MAX_PAGE_CONTENT_SIZE, merge_content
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
            Prefetch("pages", queryset=DocsPage.objects.defer("content"))
        )

    def enhance_and_filter_queryset_for_workspaces(self, queryset, user, workspaces):
        return self.enhance_queryset(queryset)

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
            # Rejects content that isn't valid Yjs, which every later edit of
            # the page would fail to merge into, or that is too large to edit.
            content = merge_content(b"", base64.b64decode(serialized_page["content"]))
            if len(content) > MAX_PAGE_CONTENT_SIZE:
                raise DocsPageContentTooLarge
            page = DocsPage.objects.create(
                docs=docs,
                title=serialized_page["title"],
                order=serialized_page["order"],
                content=content,
            )
            id_mapping["docs_pages"][serialized_page["id"]] = page.id
        return docs
