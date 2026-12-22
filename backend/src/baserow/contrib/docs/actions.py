from dataclasses import dataclass

from django.contrib.auth.models import AbstractUser
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext_lazy as _

from baserow.contrib.docs.models import Docs, DocsComment, DocsCommentThread, DocsPage
from baserow.contrib.docs.service import DocsService
from baserow.core.action.models import Action
from baserow.core.action.registries import (
    ActionScopeStr,
    ActionTypeDescription,
    UndoableActionType,
)
from baserow.core.action.scopes import ApplicationActionScopeType

DOCS_ACTION_CONTEXT = _('in docs "%(docs_name)s" (%(docs_id)s).')
DOCS_PAGE_ACTION_CONTEXT = _(
    'on page "%(page_title)s" (%(page_id)s) in docs "%(docs_name)s" (%(docs_id)s).'
)


class DocsActionType(UndoableActionType):
    @classmethod
    def scope(cls, docs_id: int) -> ActionScopeStr:
        return ApplicationActionScopeType.value(docs_id)

    @classmethod
    def register(cls, user: AbstractUser, docs: Docs, params):
        cls.register_action(
            user=user,
            params=params,
            scope=cls.scope(docs.id),
            workspace=docs.workspace,
        )


class CreateDocsPageActionType(DocsActionType):
    type = "create_docs_page"
    analytics_params = ["docs_id", "page_id"]
    description = ActionTypeDescription(
        _("Create page"),
        _('Page "%(page_title)s" (%(page_id)s) created'),
        DOCS_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        docs_id: int
        docs_name: str
        page_id: int
        page_title: str

    @classmethod
    def do(cls, user: AbstractUser, docs_id: int, title: str) -> DocsPage:
        page = DocsService().create_page(user, docs_id, title)
        docs = page.docs
        cls.register(user, docs, cls.Params(docs.id, docs.name, page.id, title))
        return page

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        DocsService().delete_page(user, params.page_id)

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().restore_page(user, params.page_id)


class UpdateDocsPageActionType(DocsActionType):
    type = "update_docs_page"
    analytics_params = ["docs_id", "page_id"]
    description = ActionTypeDescription(
        _("Rename page"),
        _('Page "%(original_title)s" (%(page_id)s) renamed to "%(page_title)s"'),
        DOCS_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        docs_id: int
        docs_name: str
        page_id: int
        page_title: str
        original_title: str

    @classmethod
    def do(cls, user: AbstractUser, page_id: int, title: str) -> DocsPage:
        # Read before the rename, which checks the permissions and raises if
        # the page doesn't exist.
        original_title = (
            DocsPage.objects.filter(id=page_id).values_list("title", flat=True).first()
        )
        page = DocsService().update_page(user, page_id, title)
        docs = page.docs
        cls.register(
            user,
            docs,
            cls.Params(docs.id, docs.name, page.id, title, original_title),
        )
        return page

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        DocsService().update_page(user, params.page_id, params.original_title)

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().update_page(user, params.page_id, params.page_title)


class DeleteDocsPageActionType(DocsActionType):
    type = "delete_docs_page"
    analytics_params = ["docs_id", "page_id"]
    description = ActionTypeDescription(
        _("Delete page"),
        _('Page "%(page_title)s" (%(page_id)s) deleted'),
        DOCS_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        docs_id: int
        docs_name: str
        page_id: int
        page_title: str

    @classmethod
    def do(cls, user: AbstractUser, page_id: int) -> None:
        page = DocsService().delete_page(user, page_id)
        docs = page.docs
        cls.register(user, docs, cls.Params(docs.id, docs.name, page.id, page.title))

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        DocsService().restore_page(user, params.page_id)

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().delete_page(user, params.page_id)


class OrderDocsPagesActionType(DocsActionType):
    type = "order_docs_pages"
    analytics_params = ["docs_id"]
    description = ActionTypeDescription(
        _("Order pages"),
        _("Pages ordered"),
        DOCS_ACTION_CONTEXT,
    )

    @dataclass
    class Params:
        docs_id: int
        docs_name: str
        pages_order: list[int]
        original_pages_order: list[int]

    @classmethod
    def do(cls, user: AbstractUser, docs_id: int, order: list[int]) -> list[int]:
        # Trashed pages included, so undoing puts them back in their place too.
        original_order = list(
            DocsPage.objects_and_trash.filter(docs_id=docs_id).values_list(
                "id", flat=True
            )
        )
        full_order = DocsService().order_pages(user, docs_id, order)
        docs = Docs.objects.get(id=docs_id)
        cls.register(
            user,
            docs,
            cls.Params(docs.id, docs.name, full_order, original_order),
        )
        return full_order

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        DocsService().order_pages(user, params.docs_id, params.original_pages_order)

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().order_pages(user, params.docs_id, params.pages_order)


class DocsCommentActionType(DocsActionType):
    analytics_params = ["docs_id", "page_id", "thread_id"]

    @dataclass
    class Params:
        docs_id: int
        docs_name: str
        page_id: int
        page_title: str
        thread_id: int

    @classmethod
    def register_for_thread(
        cls, user: AbstractUser, thread: DocsCommentThread, **params
    ):
        page = thread.page
        docs = page.docs
        cls.register(
            user,
            docs,
            cls.Params(docs.id, docs.name, page.id, page.title, thread.id, **params),
        )


class CreateDocsCommentThreadActionType(DocsCommentActionType):
    type = "create_docs_comment_thread"
    description = ActionTypeDescription(
        _("Start comment thread"),
        _("Comment thread (%(thread_id)s) started"),
        DOCS_PAGE_ACTION_CONTEXT,
    )

    @dataclass
    class Params(DocsCommentActionType.Params):
        comment_id: int

    @classmethod
    def do(
        cls,
        user: AbstractUser,
        page_id: int,
        message: dict,
        quote: str = "",
        anchor: str = "",
    ) -> DocsCommentThread:
        thread = DocsService().create_comment_thread(
            user, page_id, message, quote=quote, anchor=anchor
        )
        [comment] = thread.comments.all()
        cls.register_for_thread(user, thread, comment_id=comment.id)
        return thread

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        DocsService().delete_comment(user, params.comment_id)

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().restore_comment(user, params.comment_id)


class UpdateDocsCommentThreadActionType(DocsCommentActionType):
    type = "update_docs_comment_thread"
    description = ActionTypeDescription(
        _("Resolve or reopen comment thread"),
        _("Comment thread (%(thread_id)s) updated, resolved: %(resolved)s"),
        DOCS_PAGE_ACTION_CONTEXT,
    )

    @dataclass
    class Params(DocsCommentActionType.Params):
        resolved: bool
        # Who had resolved the thread and when, to bring back with undo.
        original_resolver_id: int | None
        original_resolved_on: str | None

    @classmethod
    def do(
        cls, user: AbstractUser, thread_id: int, resolved: bool
    ) -> DocsCommentThread:
        # Read before the change, which checks the permissions. Someone else may
        # have resolved it already, and undo then keeps it resolved.
        original_resolver_id, original_resolved_on = DocsCommentThread.objects.filter(
            id=thread_id
        ).values_list("resolved_by_id", "resolved_on").first() or (None, None)
        thread = DocsService().resolve_comment_thread(user, thread_id, resolved)
        cls.register_for_thread(
            user,
            thread,
            resolved=resolved,
            original_resolver_id=original_resolver_id,
            original_resolved_on=(
                original_resolved_on and original_resolved_on.isoformat()
            ),
        )
        return thread

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        resolved_on = params.original_resolved_on
        DocsService().resolve_comment_thread(
            user,
            params.thread_id,
            resolved_on is not None,
            original_resolver_id=params.original_resolver_id,
            original_resolved_on=resolved_on and parse_datetime(resolved_on),
        )

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().resolve_comment_thread(user, params.thread_id, params.resolved)


class CreateDocsCommentActionType(DocsCommentActionType):
    type = "create_docs_comment"
    description = ActionTypeDescription(
        _("Reply to comment"),
        _("Comment (%(comment_id)s) added to comment thread (%(thread_id)s)"),
        DOCS_PAGE_ACTION_CONTEXT,
    )

    @dataclass
    class Params(DocsCommentActionType.Params):
        comment_id: int

    @classmethod
    def do(cls, user: AbstractUser, thread_id: int, message: dict) -> DocsCommentThread:
        thread, comment = DocsService().create_comment(user, thread_id, message)
        cls.register_for_thread(user, thread, comment_id=comment.id)
        return thread

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        DocsService().delete_comment(user, params.comment_id)

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().restore_comment(user, params.comment_id)


class UpdateDocsCommentActionType(DocsCommentActionType):
    type = "update_docs_comment"
    description = ActionTypeDescription(
        _("Edit comment"),
        _("Comment (%(comment_id)s) edited in comment thread (%(thread_id)s)"),
        DOCS_PAGE_ACTION_CONTEXT,
    )

    @dataclass
    class Params(DocsCommentActionType.Params):
        comment_id: int
        message: dict
        original_message: dict

    @classmethod
    def do(
        cls, user: AbstractUser, comment_id: int, message: dict
    ) -> DocsCommentThread:
        # Read before the edit, which checks the permissions and raises if the
        # comment doesn't exist.
        original_message = (
            DocsComment.objects.filter(id=comment_id)
            .values_list("message", flat=True)
            .first()
        )
        thread, comment = DocsService().update_comment(user, comment_id, message)
        cls.register_for_thread(
            user,
            thread,
            comment_id=comment.id,
            message=comment.message,
            original_message=original_message,
        )
        return thread

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        DocsService().update_comment(user, params.comment_id, params.original_message)

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().update_comment(user, params.comment_id, params.message)


class DeleteDocsCommentActionType(DocsCommentActionType):
    type = "delete_docs_comment"
    description = ActionTypeDescription(
        _("Delete comment"),
        _("Comment (%(comment_id)s) deleted from comment thread (%(thread_id)s)"),
        DOCS_PAGE_ACTION_CONTEXT,
    )

    @dataclass
    class Params(DocsCommentActionType.Params):
        comment_id: int

    @classmethod
    def do(cls, user: AbstractUser, comment_id: int) -> DocsCommentThread:
        thread, comment = DocsService().delete_comment(user, comment_id)
        cls.register_for_thread(user, thread, comment_id=comment.id)
        return thread

    @classmethod
    def undo(cls, user: AbstractUser, params: Params, action_to_undo: Action):
        DocsService().restore_comment(user, params.comment_id)

    @classmethod
    def redo(cls, user: AbstractUser, params: Params, action_to_redo: Action):
        DocsService().delete_comment(user, params.comment_id)
