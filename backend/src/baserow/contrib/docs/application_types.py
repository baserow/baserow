import base64
from typing import TYPE_CHECKING

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AbstractUser
from django.core.files.storage import Storage
from django.db import transaction
from django.db.models import Prefetch
from django.db.transaction import Atomic
from django.urls import include, path
from django.utils.dateparse import parse_datetime

from pycrdt import Doc, XmlElement

from baserow.core.exceptions import InstanceTypeDoesNotExist
from baserow.core.feature_flags import FF_DOCS, feature_flag_is_enabled
from baserow.core.handler import CoreHandler
from baserow.core.models import Application, Workspace
from baserow.core.registries import ApplicationType, ImportExportConfig
from baserow.core.storage import ExportZipFile, get_default_storage
from baserow.core.user_files.handler import UserFileHandler
from baserow.core.user_files.models import UserFile, deconstruct_user_file_regex
from baserow.core.utils import ChildProgressBuilder

from .exceptions import DocsPageContentTooLarge, InvalidDocsPageUpdate
from .handler import (
    MAX_PAGE_CONTENT_SIZE,
    _mention_user_id,
    apply_update,
    get_page_text,
    iter_elements,
    without_nul,
)
from .models import Docs, DocsComment, DocsCommentThread, DocsPage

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


def _date(value) -> str | None:
    return value.isoformat() if value else None


def _parse_date(value: str | None):
    return parse_datetime(value) if value else None


def _import_mentions(node, user_ids: dict[str, int], mentioned: set[int]):
    """
    Points the mentions of an imported comment at the users with the same
    e-mail. A mention of someone who isn't in the workspace becomes "@name".

    :param node: A node of a ProseMirror document.
    :param user_ids: The new user ids by the old ones, as strings.
    :param mentioned: Gets the new ids of the mentioned users.
    :return: The node with its mentions changed.
    """

    if isinstance(node, list):
        return [_import_mentions(child, user_ids, mentioned) for child in node]
    if not isinstance(node, dict):
        return node
    if node.get("type") == "mention":
        attrs = node.get("attrs") or {}
        user_id = user_ids.get(str(_to_int(attrs.get("id"))))
        if user_id is None:
            return {"type": "text", "text": f"@{attrs.get('label') or ''}"}
        mentioned.add(user_id)
        return {**node, "attrs": {**attrs, "id": user_id}}
    if "content" in node:
        return {
            **node,
            "content": _import_mentions(node["content"], user_ids, mentioned),
        }
    return node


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
    # Pages point at databases and dashboards, so those are imported first.
    import_application_priority = -1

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
        from baserow.contrib.docs.notification_types import delete_page_notifications

        page_ids = list(
            application.pages(manager="objects_and_trash").values_list("id", flat=True)
        )
        delete_page_notifications(page_ids)

    def is_enabled_for_user(self, user) -> bool:
        return feature_flag_is_enabled(FF_DOCS, user=user)

    def create_application(self, user, workspace, init_with_data=False, **kwargs):
        feature_flag_is_enabled(FF_DOCS, user=user, raise_if_disabled=True)
        # Docs always have a page, even when created without example data.
        return super().create_application(user, workspace, True, **kwargs)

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
        # Comments belong to the people of the source workspace, like rows do,
        # so templates and structure-only copies leave them out.
        with_comments = not (
            import_export_config.is_user_template or import_export_config.only_structure
        )
        # The import finds mentioned members by e-mail, like comments do. Only
        # members of the workspace are written, and templates and
        # structure-only copies leave them out.
        member_emails = (
            dict(
                CoreHandler()
                .get_workspace_collaborators(docs.workspace, include_identities=True)
                .values_list("id", "email")
            )
            if with_comments
            else {}
        )
        pages = docs.pages.all()
        if with_comments:
            comments = DocsComment.objects.prefetch_related(
                Prefetch(
                    "mentions", queryset=get_user_model().objects_and_identities.all()
                )
            )
            threads = DocsCommentThread.objects.prefetch_related(
                Prefetch("comments", queryset=comments)
            )
            pages = pages.prefetch_related(Prefetch("comment_threads", threads))
        serialized["pages"] = [
            self._export_page(
                page,
                files_zip,
                storage,
                cache,
                user_cache,
                with_comments,
                member_emails,
                import_export_config.is_user_template,
            )
            for page in pages
        ]
        return serialized

    def _export_comment_threads(
        self, page: DocsPage, member_emails: dict[int, str]
    ) -> list[dict]:
        """
        Serializes the comment threads of a page. Users are exported by e-mail,
        so an import into another workspace finds the same people, and
        `mentions` holds the e-mail of each user id the messages mention. People
        who left the workspace become unknown.

        :param member_emails: The e-mail of each member of the workspace by id.
        """

        serialized = []
        for thread in page.comment_threads.all():
            # Its comments are all in the trash.
            if not thread.comments.all():
                continue
            mentions = {}
            serialized_comments = []
            for comment in thread.comments.all():
                for user in comment.mentions.all():
                    if user.id in member_emails:
                        mentions[str(user.id)] = member_emails[user.id]
                serialized_comments.append(
                    {
                        "user": member_emails.get(comment.user_id),
                        "message": comment.message,
                        "created_on": _date(comment.created_on),
                        "updated_on": _date(comment.updated_on),
                        "edited_on": _date(comment.edited_on),
                    }
                )
            serialized.append(
                {
                    "anchor": thread.anchor,
                    "quote": thread.quote,
                    "created_by": member_emails.get(thread.created_by_id),
                    "created_on": _date(thread.created_on),
                    "resolved_on": _date(thread.resolved_on),
                    "resolved_by": member_emails.get(thread.resolved_by_id),
                    "mentions": mentions,
                    "comments": serialized_comments,
                }
            )
        return serialized

    def _export_page(
        self,
        page: DocsPage,
        files_zip: ExportZipFile | None,
        storage: Storage | None,
        cache: dict,
        user_cache: dict,
        with_comments: bool,
        member_emails: dict[int, str],
        is_user_template: bool,
    ) -> dict:
        """
        Serializes a page, adding the files of its image blocks to the export.
        The import re-creates them and points the blocks at the copies.

        :param member_emails: The e-mail of each member of the workspace by id.
        :param is_user_template: Templates are public, so mentions lose the
            names of the people they point at, like mentions in cells do.
        """

        content = bytes(page.content)
        images = []
        mentioned = set()
        if content:
            doc = Doc()
            doc.apply_update(content)
            names = set()
            changed = False
            for element in iter_elements(doc):
                if element.tag == "mention":
                    mentioned.add(_mention_user_id(element))
                    if is_user_template:
                        element.attributes["id"] = None
                        element.attributes["label"] = "user"
                        changed = True
                elif element.tag == "docsImage":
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
        mentions = {
            str(user_id): member_emails[user_id]
            for user_id in mentioned
            if user_id in member_emails
        }
        return {
            "id": page.id,
            "title": page.title,
            "order": page.order,
            "content": base64.b64encode(content).decode(),
            "images": images,
            "mentions": mentions,
            "comment_threads": (
                self._export_comment_threads(page, member_emails)
                if with_comments
                else []
            ),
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
        # Snapshots and published templates are made by the system, of docs
        # that already exist, so there's no user to check Docs is enabled for.
        if user is not None:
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
        # Snapshots are imported without a workspace.
        workspace = workspace or import_export_config.workspace_for_user_references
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
        members = self._get_members_by_email(workspace, serialized_pages)
        for page, serialized_page in zip(pages, serialized_pages):
            page.content = self._import_page_content(
                serialized_page,
                members,
                id_mapping,
                import_export_config,
                files_zip,
                storage,
            )
            page.text = get_page_text(page.content)
        DocsPage.objects.bulk_update(pages, ["content", "text"])
        self._import_comment_threads(members, pages, serialized_pages)
        return docs

    def _get_members_by_email(
        self, workspace: Workspace, serialized_pages: list[dict]
    ) -> dict[str, AbstractUser]:
        """
        :return: The members of the workspace among the users the pages and their
            comments refer to, by e-mail.
        """

        emails = set()
        for serialized_page in serialized_pages:
            emails.update(serialized_page.get("mentions", {}).values())
            for thread in serialized_page.get("comment_threads", []):
                emails.update(thread.get("mentions", {}).values())
                emails.update([thread.get("created_by"), thread.get("resolved_by")])
                emails.update(comment.get("user") for comment in thread["comments"])
        emails.discard(None)
        if not emails:
            return {}
        return {
            user.email: user
            for user in CoreHandler()
            .get_workspace_collaborators(workspace, include_identities=True)
            .filter(email__in=emails)
        }

    def _import_comment_threads(
        self,
        users: dict[str, AbstractUser],
        pages: list[DocsPage],
        serialized_pages: list[dict],
    ):
        """
        Creates the comment threads of the imported pages with their dates. Older
        exports have no comments.

        :param users: The members of the workspace by e-mail. Anyone else becomes
            unknown.
        """

        serialized_threads = [
            (page, serialized_thread)
            for page, serialized_page in zip(pages, serialized_pages)
            for serialized_thread in serialized_page.get("comment_threads", [])
        ]
        if not serialized_threads:
            return

        threads = DocsCommentThread.objects.bulk_create(
            [
                DocsCommentThread(
                    page=page,
                    anchor=serialized_thread.get("anchor", ""),
                    quote=without_nul(serialized_thread.get("quote", "")),
                    created_by=users.get(serialized_thread.get("created_by")),
                    resolved_on=_parse_date(serialized_thread.get("resolved_on")),
                    resolved_by=users.get(serialized_thread.get("resolved_by")),
                )
                for page, serialized_thread in serialized_threads
            ]
        )
        comments, comment_mentions, comment_dates = [], [], []
        for thread, (_, serialized_thread) in zip(threads, serialized_threads):
            thread.created_on = _parse_date(serialized_thread["created_on"])
            thread.updated_on = thread.created_on
            user_ids = {
                old_id: users[email].id
                for old_id, email in serialized_thread.get("mentions", {}).items()
                if email in users
            }
            for serialized_comment in serialized_thread["comments"]:
                mentioned = set()
                comment = DocsComment(
                    thread=thread,
                    user=users.get(serialized_comment.get("user")),
                    message=_import_mentions(
                        without_nul(serialized_comment["message"]),
                        user_ids,
                        mentioned,
                    ),
                    edited_on=_parse_date(serialized_comment.get("edited_on")),
                )
                comments.append(comment)
                comment_mentions.append(mentioned)
                comment_dates.append(
                    (
                        _parse_date(serialized_comment["created_on"]),
                        _parse_date(serialized_comment["updated_on"]),
                    )
                )
        DocsComment.objects.bulk_create(comments)

        # Creating sets the dates to now, so the exported ones are put back.
        DocsCommentThread.objects.bulk_update(threads, ["created_on", "updated_on"])
        for comment, (created_on, updated_on) in zip(comments, comment_dates):
            comment.created_on, comment.updated_on = created_on, updated_on
        DocsComment.objects.bulk_update(comments, ["created_on", "updated_on"])
        DocsComment.mentions.through.objects.bulk_create(
            [
                DocsComment.mentions.through(docscomment_id=comment.id, user_id=user_id)
                for comment, mentioned in zip(comments, comment_mentions)
                for user_id in mentioned
            ]
        )

    def _import_page_content(
        self,
        serialized_page: dict,
        members: dict[str, AbstractUser],
        id_mapping: dict,
        import_export_config: ImportExportConfig,
        files_zip: ExportZipFile | None = None,
        storage: Storage | None = None,
    ) -> bytes:
        """
        Rejects content that isn't valid Yjs, which every later edit of the page
        would fail to merge into, or that is too large to edit. Mentions are
        pointed at the `members` with the mentioned e-mails. Database view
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
        apply_update(doc, update)
        images = self._import_images(
            serialized_page.get("images", []), files_zip, storage
        )
        pages = id_mapping["docs_pages"]
        mention_emails = serialized_page.get("mentions", {})
        for element in iter_elements(doc):
            if element.tag == "databaseView":
                self._import_database_view(element, id_mapping, import_export_config)
            elif element.tag == "dashboardView":
                self._import_dashboard_view(element, id_mapping, import_export_config)
            elif element.tag == "mention":
                # Someone outside the workspace keeps their name, without a link.
                email = mention_emails.get(str(_mention_user_id(element)))
                user = members.get(email)
                element.attributes["id"] = None if user is None else float(user.id)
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

    def _import_dashboard_view(
        self,
        element: XmlElement,
        id_mapping: dict,
        import_export_config: ImportExportConfig,
    ):
        """
        Points a dashboard block at the dashboard imported with it. Like a
        database view block, it keeps a dashboard that wasn't imported only in a
        duplicate, and is cleared otherwise.
        """

        old_id = _to_int(element.attributes.get("dashboardId"))
        new_id = id_mapping.get("applications", {}).get(old_id)
        if new_id is None and import_export_config.keeps_unmapped_references:
            return
        # A float, because the editor reads Yjs integers as BigInt.
        element.attributes["dashboardId"] = None if new_id is None else float(new_id)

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
