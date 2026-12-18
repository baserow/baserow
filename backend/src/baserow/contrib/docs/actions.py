from dataclasses import dataclass

from django.contrib.auth.models import AbstractUser
from django.utils.translation import gettext_lazy as _

from baserow.contrib.docs.models import Docs, DocsPage
from baserow.contrib.docs.service import DocsService
from baserow.contrib.docs.trash_types import DocsPageTrashableItemType
from baserow.core.action.models import Action
from baserow.core.action.registries import (
    ActionScopeStr,
    ActionTypeDescription,
    UndoableActionType,
)
from baserow.core.action.scopes import ApplicationActionScopeType
from baserow.core.trash.handler import TrashHandler

DOCS_ACTION_CONTEXT = _('in docs "%(docs_name)s" (%(docs_id)s).')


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
        TrashHandler.restore_item(user, DocsPageTrashableItemType.type, params.page_id)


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
        TrashHandler.restore_item(user, DocsPageTrashableItemType.type, params.page_id)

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
