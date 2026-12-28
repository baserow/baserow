import uuid

from django.test.utils import override_settings

import pytest

from baserow.contrib.docs.actions import (
    CreateDocsPageActionType,
    DeleteDocsPageActionType,
    OrderDocsPagesActionType,
    UpdateDocsPageActionType,
)
from baserow.contrib.docs.exceptions import DocsLastPageCannotBeDeleted
from baserow.contrib.docs.models import DocsPage
from baserow.contrib.docs.trash_types import DocsPageTrashableItemType
from baserow.core.action.handler import ActionHandler
from baserow.core.action.scopes import ApplicationActionScopeType
from baserow.core.trash.handler import TrashHandler


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_deleted_pages_go_to_the_trash_and_page_changes_can_be_undone(data_fixture):
    session_id = str(uuid.uuid4())
    user = data_fixture.create_user(session_id=session_id)
    docs = data_fixture.create_docs_application(user=user)
    first, second, third = (
        DocsPage.objects.create(docs=docs, title=title, order=order)
        for order, title in enumerate(["First", "Second", "Third"], start=1)
    )
    scope = [ApplicationActionScopeType.value(docs.id)]

    def visible_pages():
        return list(docs.pages.values_list("title", flat=True))

    DeleteDocsPageActionType.do(user, second.id)
    assert visible_pages() == ["First", "Third"]
    assert DocsPage.trash.filter(id=second.id).exists()

    # Ordering only the visible pages, then undoing it, keeps the trashed page
    # in its place for when it's restored.
    OrderDocsPagesActionType.do(user, docs.id, [third.id, first.id])
    assert visible_pages() == ["Third", "First"]
    # The trashed page still follows the page it followed before.
    assert list(
        DocsPage.objects_and_trash.filter(docs=docs).values_list("title", flat=True)
    ) == ["Third", "First", "Second"]
    ActionHandler.undo(user, scope, session_id)
    assert visible_pages() == ["First", "Third"]

    ActionHandler.undo(user, scope, session_id)
    assert visible_pages() == ["First", "Second", "Third"]
    ActionHandler.redo(user, scope, session_id)
    assert visible_pages() == ["First", "Third"]

    # Anyone who can edit the docs can restore it from the trash too.
    TrashHandler.restore_item(user, DocsPageTrashableItemType.type, second.id)
    assert visible_pages() == ["First", "Second", "Third"]

    created = CreateDocsPageActionType.do(user, docs.id, "Created")
    ActionHandler.undo(user, scope, session_id)
    assert visible_pages() == ["First", "Second", "Third"]
    ActionHandler.redo(user, scope, session_id)
    assert visible_pages() == ["First", "Second", "Third", "Created"]
    assert created.id == docs.pages.last().id

    UpdateDocsPageActionType.do(user, first.id, "Renamed")
    ActionHandler.undo(user, scope, session_id)
    first.refresh_from_db()
    assert first.title == "First"
    ActionHandler.redo(user, scope, session_id)
    first.refresh_from_db()
    assert first.title == "Renamed"


@pytest.mark.django_db
def test_the_last_page_of_a_docs_cannot_be_deleted(data_fixture):
    user = data_fixture.create_user()
    docs = data_fixture.create_docs_application(user=user)
    first = DocsPage.objects.create(docs=docs, order=1)
    second = DocsPage.objects.create(docs=docs, order=2)

    DeleteDocsPageActionType.do(user, first.id)
    with pytest.raises(DocsLastPageCannotBeDeleted):
        DeleteDocsPageActionType.do(user, second.id)


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_page_undo_needs_the_feature_flag(data_fixture):
    session_id = str(uuid.uuid4())
    user = data_fixture.create_user(session_id=session_id)
    docs = data_fixture.create_docs_application(user=user)
    DocsPage.objects.create(docs=docs, order=1)
    page = DocsPage.objects.create(docs=docs, order=2)
    scope = [ApplicationActionScopeType.value(docs.id)]

    DeleteDocsPageActionType.do(user, page.id)
    with override_settings(FEATURE_FLAGS=[]):
        ActionHandler.undo(user, scope, session_id)

    assert DocsPage.trash.filter(id=page.id).exists()
