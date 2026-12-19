from django.db.models import QuerySet

from pycrdt import Doc, XmlElement, XmlFragment

from baserow.core.exceptions import IdDoesNotExist
from baserow.core.telemetry.utils import baserow_trace_handler

from .exceptions import (
    DocsDoesNotExist,
    DocsPageContentTooLarge,
    DocsPageDoesNotExist,
    DocsPageNotInDocs,
    InvalidDocsPageUpdate,
)
from .models import Docs, DocsPage

# The largest Yjs state a page may hold. Every update rewrites the whole state,
# so a much larger page would make each keystroke slow to save.
MAX_PAGE_CONTENT_SIZE = 20 * 1024 * 1024


def merge_content(content: bytes, update: bytes) -> bytes:
    """
    Merges a Yjs update into the Yjs state of a page. Updates can be merged more
    than once, and edits that several people make at the same time are all kept.
    An update that builds on edits the page doesn't have yet is dropped, so
    editors must send their updates in order, as the docs editor does.

    :param content: The current Yjs state of the page, empty for a new page.
    :param update: The Yjs update sent by an editor.
    :raises InvalidDocsPageUpdate: If the update isn't a valid Yjs update.
    :return: The merged Yjs state.
    """

    doc = Doc()
    try:
        if content:
            doc.apply_update(content)
        doc.apply_update(update)
    except ValueError as exc:
        raise InvalidDocsPageUpdate(str(exc)) from exc
    return doc.get_update()


def iter_elements(doc: Doc):
    """
    :param doc: The Yjs document of a page.
    :return: Every element of the page, such as paragraphs, mentions and
        database view blocks, depth first.
    """

    def walk(node):
        for child in node.children:
            if isinstance(child, XmlElement):
                yield child
                yield from walk(child)

    return walk(doc.get("default", type=XmlFragment))


def get_mentioned_user_ids(content: bytes) -> set[int]:
    """
    :param content: The Yjs state of a page.
    :return: The ids of the users mentioned anywhere in the page.
    """

    doc = Doc()
    if content:
        doc.apply_update(content)

    user_ids = set()
    for element in iter_elements(doc):
        if element.tag != "mention":
            continue
        user_id = _mention_user_id(element)
        if user_id is not None:
            user_ids.add(user_id)
    return user_ids


# Mention snippets in emails are cut to about two lines.
MAX_SNIPPET_LENGTH = 200


def _mention_user_id(element: XmlElement) -> int | None:
    # Yjs returns numbers as floats, and older clients may send strings.
    try:
        return int(float(element.attributes.get("id")))
    except (TypeError, ValueError, OverflowError):
        return None


def get_mention_snippets(content: bytes) -> dict[int, str]:
    """
    :param content: The Yjs state of a page.
    :return: For each mentioned user, the text of the first paragraph or other
        block they're mentioned in, with mentions written as "@name".
    """

    doc = Doc()
    if content:
        doc.apply_update(content)

    def text_of(element: XmlElement) -> str:
        parts = []
        for child in element.children:
            if isinstance(child, XmlElement) and child.tag == "mention":
                parts.append(f"@{child.attributes.get('label') or ''}")
            elif not isinstance(child, XmlElement):
                # `str()` would write formatting such as bold as tags.
                parts.extend(text for text, _ in child.diff() if isinstance(text, str))
        return "".join(parts).strip()

    snippets = {}
    for element in iter_elements(doc):
        for child in element.children:
            if not (isinstance(child, XmlElement) and child.tag == "mention"):
                continue
            user_id = _mention_user_id(child)
            if user_id is not None and user_id not in snippets:
                text = text_of(element)
                if len(text) > MAX_SNIPPET_LENGTH:
                    text = text[: MAX_SNIPPET_LENGTH - 1].rstrip() + "…"
                snippets[user_id] = text
    return snippets


@baserow_trace_handler
class DocsHandler:
    def get_docs(self, docs_id: int, base_queryset: QuerySet | None = None) -> Docs:
        """
        :param docs_id: The Id of the docs application.
        :param base_queryset: Optional queryset to select the docs from.
        :raises DocsDoesNotExist: If the docs application doesn't exist.
        :return: The docs application with its workspace.
        """

        if base_queryset is None:
            base_queryset = Docs.objects
        try:
            return base_queryset.select_related("workspace").get(id=docs_id)
        except Docs.DoesNotExist:
            raise DocsDoesNotExist

    def get_page(self, page_id: int, base_queryset: QuerySet | None = None) -> DocsPage:
        """
        :param page_id: The Id of the page.
        :param base_queryset: Optional queryset to select the page from, for
            example one that locks the row.
        :raises DocsPageDoesNotExist: If the page doesn't exist or its docs
            application is trashed.
        :return: The page with its docs application and workspace.
        """

        if base_queryset is None:
            base_queryset = DocsPage.objects
        try:
            return base_queryset.select_related("docs__workspace").get(
                id=page_id,
                docs__trashed=False,
                docs__workspace__trashed=False,
            )
        except DocsPage.DoesNotExist:
            raise DocsPageDoesNotExist

    def create_page(self, docs: Docs, title: str = "") -> DocsPage:
        return DocsPage.objects.create(
            docs=docs, title=title, order=DocsPage.get_last_order(docs)
        )

    def update_page(self, page: DocsPage, title: str) -> DocsPage:
        page.title = title
        page.save(update_fields=["title", "updated_on"])
        return page

    def order_pages(self, docs: Docs, order: list[int]) -> list[int]:
        """
        Orders the pages of a docs application. A trashed page left out of the
        order keeps its place after the page it followed, so it comes back there
        when it's restored.

        :param docs: The docs application.
        :param order: Page ids in the new order. Trashed pages may be left out.
        :raises DocsPageNotInDocs: If a page isn't in the docs application.
        :return: The ids of all pages, trashed ones included, in the new order.
        """

        queryset = DocsPage.objects_and_trash.filter(docs=docs)
        previous = list(queryset.values_list("id", "trashed"))
        all_ids = {page_id for page_id, _ in previous}
        for page_id in order:
            if page_id not in all_ids:
                raise DocsPageNotInDocs(page_id)

        new_order = list(order)
        after = None
        for page_id, trashed in previous:
            if trashed and page_id not in new_order:
                index = new_order.index(after) + 1 if after in new_order else 0
                new_order.insert(index, page_id)
            after = page_id
        try:
            return DocsPage.order_objects(queryset, new_order)
        except IdDoesNotExist as error:
            raise DocsPageNotInDocs(error.not_existing_id)

    def update_page_content(
        self, page_id: int, update: bytes
    ) -> tuple[DocsPage, set[int]]:
        """
        Merges a Yjs update into the content of a page. The page row is locked so
        two updates arriving at the same time can't overwrite each other's merge.

        :param page_id: The Id of the page to update.
        :param update: The Yjs update sent by an editor.
        :raises DocsPageDoesNotExist: If the page doesn't exist.
        :raises InvalidDocsPageUpdate: If the update isn't a valid Yjs update.
        :raises DocsPageContentTooLarge: If the merged content is too large.
        :return: The updated page, and the ids of the users the update mentions
            that weren't mentioned on the page before.
        """

        page = self.get_page(
            page_id, base_queryset=DocsPage.objects.select_for_update(of=("self",))
        )
        previous = bytes(page.content)
        page.content = merge_content(previous, update)
        if len(page.content) > MAX_PAGE_CONTENT_SIZE:
            raise DocsPageContentTooLarge
        page.save(update_fields=["content", "updated_on"])
        newly_mentioned = get_mentioned_user_ids(page.content) - get_mentioned_user_ids(
            previous
        )
        return page, newly_mentioned
