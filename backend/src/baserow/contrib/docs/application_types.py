import base64
from typing import TYPE_CHECKING

from django.core.files.storage import Storage
from django.db import transaction
from django.db.models import Prefetch
from django.db.transaction import Atomic
from django.urls import include, path

from pycrdt import Doc, XmlElement

from baserow.core.exceptions import InstanceTypeDoesNotExist
from baserow.core.feature_flags import FF_DOCS, feature_flag_is_enabled
from baserow.core.models import Application, Workspace
from baserow.core.registries import ApplicationType, ImportExportConfig
from baserow.core.storage import ExportZipFile, get_default_storage
from baserow.core.user_files.handler import UserFileHandler
from baserow.core.user_files.models import UserFile, deconstruct_user_file_regex
from baserow.core.utils import ChildProgressBuilder

from .exceptions import DocsPageContentTooLarge, InvalidDocsPageUpdate
from .handler import MAX_PAGE_CONTENT_SIZE, get_page_text, iter_elements
from .models import Docs, DocsPage

if TYPE_CHECKING:
    from baserow.contrib.database.views.registries import ViewFilterType


def _to_int(value) -> int | None:
    # Yjs returns numbers as floats.
    try:
        return int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _block_filters(element: XmlElement) -> list[tuple[dict, "ViewFilterType"]]:
    """
    The filters a database view block stores with their types, skipping
    malformed ones and types this instance doesn't know.
    """

    from baserow.contrib.database.views.registries import view_filter_type_registry

    filters = element.attributes.get("filters")
    result = []
    for view_filter in filters if isinstance(filters, list) else []:
        if not isinstance(view_filter, dict):
            continue
        try:
            filter_type = view_filter_type_registry.get(view_filter.get("type"))
        except InstanceTypeDoesNotExist:
            continue
        result.append((view_filter, filter_type))
    return result


def _exports_users(filter_type: "ViewFilterType") -> bool:
    """Whether the export turns the filter's user ids into e-mails."""

    from baserow.contrib.database.views.registries import ViewFilterType

    return (
        type(filter_type).get_export_serialized_value
        is not ViewFilterType.get_export_serialized_value
    )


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
        cache = {}
        # Turns user ids in filters into e-mails, like database views do.
        user_cache = {"workspace_id": docs.workspace_id}
        serialized["pages"] = [
            self._export_page(page, files_zip, storage, cache, user_cache)
            for page in docs.pages.all()
        ]
        return serialized

    def _export_page(
        self,
        page: DocsPage,
        files_zip: ExportZipFile | None,
        storage: Storage | None,
        cache: dict,
        user_cache: dict,
    ) -> dict:
        """
        Serializes a page, adding the files of its image blocks to the export.
        The import re-creates them and points the blocks at the copies.
        """

        content = bytes(page.content)
        images = []
        if content:
            doc = Doc()
            doc.apply_update(content)
            names = set()
            changed = False
            for element in iter_elements(doc):
                if element.tag == "docsImage":
                    name = element.attributes.get("userFileName")
                    if isinstance(name, str) and deconstruct_user_file_regex.match(
                        name
                    ):
                        names.add(name)
                elif element.tag == "databaseView" and element.attributes.get(
                    "filters"
                ):
                    element.attributes["filters"] = [
                        {
                            **view_filter,
                            "value": filter_type.get_export_serialized_value(
                                view_filter.get("value"), user_cache
                            ),
                        }
                        for view_filter, filter_type in _block_filters(element)
                    ]
                    changed = True
            if changed:
                content = doc.get_update()
            if names:
                images = [
                    UserFileHandler().export_user_file(
                        user_file, files_zip, storage, cache
                    )
                    for user_file in UserFile.objects.all().name(*names)
                ]
        return {
            "id": page.id,
            "title": page.title,
            "order": page.order,
            "content": base64.b64encode(content).decode(),
            "images": images,
        }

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
        # Filters of database view blocks look their users up in it.
        id_mapping.setdefault("workspace_id", workspace.id)
        # Links between pages need the ids of all imported pages, so the pages
        # are created first and get their content after.
        pages = []
        for serialized_page in serialized_pages:
            page = DocsPage.objects.create(
                docs=docs,
                title=serialized_page["title"],
                order=serialized_page["order"],
            )
            id_mapping["docs_pages"][serialized_page["id"]] = page.id
            pages.append(page)
        for page, serialized_page in zip(pages, serialized_pages):
            page.content = self._import_page_content(
                serialized_page,
                id_mapping,
                import_export_config,
                files_zip,
                storage,
            )
            page.text = get_page_text(page.content)
        DocsPage.objects.bulk_update(pages, ["content", "text"])
        return docs

    def _import_page_content(
        self,
        serialized_page: dict,
        id_mapping: dict,
        import_export_config: ImportExportConfig,
        files_zip: ExportZipFile | None = None,
        storage: Storage | None = None,
    ) -> bytes:
        """
        Rejects content that isn't valid Yjs, which every later edit of the page
        would fail to merge into, or that is too large to edit. Database view
        blocks are pointed at the imported copy of their table, links at the
        imported copy of their page and images at the imported copy of their file.
        """

        serialized_content = serialized_page["content"]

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
        images = self._import_images(
            serialized_page.get("images", []), files_zip, storage
        )
        pages = id_mapping["docs_pages"]
        for element in iter_elements(doc):
            if element.tag == "databaseView":
                self._import_database_view(element, id_mapping, import_export_config)
            elif element.tag == "pageLink":
                # Links only point at pages of the same docs, so a page that
                # wasn't exported, like a trashed one, is gone in the copy.
                page_id = pages.get(_to_int(element.attributes.get("pageId")))
                element.attributes["pageId"] = (
                    None if page_id is None else float(page_id)
                )
            elif element.tag == "docsImage":
                name = element.attributes.get("userFileName")
                if isinstance(name, str) and name in images:
                    element.attributes["userFileName"] = images[name][0]
                    element.attributes["src"] = images[name][1]
        content = doc.get_update()
        if len(content) > MAX_PAGE_CONTENT_SIZE:
            raise DocsPageContentTooLarge
        return content

    def _import_images(
        self,
        serialized_images: list[dict],
        files_zip: ExportZipFile | None,
        storage: Storage | None,
    ) -> dict[str, tuple[str, str]]:
        """
        Re-creates the files of a page's image blocks from the export. Without a
        files zip, like in a duplicate, the blocks keep the files they have.

        :return: The new name and URL of each imported file, by its old name.
        """

        if files_zip is None:
            return {}
        storage = storage or get_default_storage()
        handler = UserFileHandler()
        images = {}
        for serialized_image in serialized_images:
            user_file = handler.import_user_file(serialized_image, files_zip, storage)
            if user_file is not None:
                url = storage.url(handler.user_file_path(user_file.name))
                images[serialized_image["name"]] = (user_file.name, url)
        return images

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
            # Still the same table, so only the user ids the export turned into
            # e-mails need to come back.
            if not element.attributes.get("filters"):
                return
            element.attributes["filters"] = [
                {
                    **view_filter,
                    "value": filter_type.set_import_serialized_value(
                        view_filter.get("value"), id_mapping
                    ),
                }
                if _exports_users(filter_type)
                else view_filter
                for view_filter, filter_type in _block_filters(element)
            ]
            return
        else:
            new_ids = {"databaseId": None, "tableId": None, "viewId": None}
        for name, value in new_ids.items():
            # Floats, because the editor reads Yjs integers as BigInt.
            element.attributes[name] = None if value is None else float(value)
        filters, sorts = [], []
        if new_ids["tableId"] is not None:
            filters, sorts = self._import_block_filters_and_sorts(
                element, new_ids["tableId"], id_mapping
            )
        element.attributes["filters"] = filters
        element.attributes["sorts"] = sorts

    def _import_block_filters_and_sorts(
        self, element: XmlElement, table_id: int, id_mapping: dict
    ) -> tuple[list, list]:
        """
        Points the block's own filters and sorts at the imported fields of its
        table, dropping the ones whose field wasn't imported.
        """

        from baserow.contrib.database.fields.models import Field
        from baserow.core.db import specific_iterator

        fields = id_mapping.get("database_fields", {})
        block_filters = _block_filters(element)
        table_fields = {}
        if block_filters:
            table_fields = {
                field.id: field
                for field in specific_iterator(Field.objects.filter(table_id=table_id))
            }
        filters = []
        for view_filter, filter_type in block_filters:
            field_id = fields.get(_to_int(view_filter.get("field")))
            if field_id not in table_fields:
                continue
            value = filter_type.set_import_serialized_value(
                view_filter.get("value"), id_mapping, table_fields[field_id]
            )
            filters.append({**view_filter, "field": float(field_id), "value": value})
        sorts = []
        block_sorts = element.attributes.get("sorts")
        for sort in block_sorts if isinstance(block_sorts, list) else []:
            if not isinstance(sort, dict):
                continue
            field_id = fields.get(_to_int(sort.get("field")))
            if field_id is not None:
                sorts.append({**sort, "field": float(field_id)})
        return filters, sorts
