import base64
import threading
import time
from unittest.mock import patch

from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse

import pytest
from pycrdt import Doc, XmlElement, XmlFragment, XmlText
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
)

from baserow.contrib.dashboard.application_types import DashboardApplicationType
from baserow.contrib.database.application_types import DatabaseApplicationType
from baserow.contrib.database.table.tasks import (
    unsubscribe_subject_from_tables_currently_subscribed_to,
)
from baserow.contrib.docs import handler as docs_handler
from baserow.contrib.docs.application_types import DocsApplicationType
from baserow.contrib.docs.exceptions import (
    DocsPageContentTooLarge,
    InvalidDocsPageUpdate,
)
from baserow.contrib.docs.handler import DocsHandler
from baserow.contrib.docs.models import DocsPage
from baserow.contrib.docs.tasks import unsubscribe_subject_from_docs
from baserow.core.exceptions import FeatureDisabledException
from baserow.core.handler import CoreHandler
from baserow.core.models import TrashEntry
from baserow.core.notifications.models import NotificationRecipient
from baserow.core.object_scopes import ApplicationObjectScopeType
from baserow.core.registries import ImportExportConfig
from baserow.core.snapshots.handler import SnapshotHandler
from baserow.core.subjects import UserSubjectType
from baserow.core.trash.handler import TrashHandler
from baserow.core.utils import Progress


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def paragraph_texts(content: bytes) -> list[str]:
    """The paragraphs with text; a new page starts with an empty one."""

    doc = Doc()
    doc.apply_update(content)
    fragment = doc.get("default", type=XmlFragment)
    return [str(p.children[0]) for p in fragment.children if len(p.children)]


def add_paragraph(doc: Doc, text: str) -> bytes:
    """Adds a paragraph like the editor does and returns the Yjs update."""

    fragment = doc.get("default", type=XmlFragment)
    before = doc.get_state()
    fragment.children.append(XmlElement("paragraph", {}, [XmlText(text)]))
    return doc.get_update(before)


def add_mention(doc: Doc, user_id: int) -> bytes:
    """Adds a paragraph with a mention like the editor does, returns the update."""

    fragment = doc.get("default", type=XmlFragment)
    before = doc.get_state()
    paragraph = fragment.children.append(XmlElement("paragraph"))
    mention = paragraph.children.append(XmlElement("mention"))
    # The editor stores the id as a number, which Yjs reads back as a float.
    mention.attributes["id"] = user_id
    mention.attributes["label"] = "Someone"
    return doc.get_update(before)


def get_content(api_client, token, page_id) -> bytes:
    response = api_client.get(
        reverse("api:docs:page_content", kwargs={"page_id": page_id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    return base64.b64decode(response.json()["content"])


def post_update(api_client, token, page_id, update: bytes):
    return api_client.post(
        reverse("api:docs:page_content", kwargs={"page_id": page_id}),
        {"content": b64(update)},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )


@pytest.mark.django_db
def test_edits_made_at_the_same_time_are_all_kept(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)

    first = Doc()
    post_update(api_client, token, page.id, add_paragraph(first, "Intro"))

    # Two editors start from the same saved state and both add a paragraph
    # before seeing each other's edit.
    alice, bob = Doc(), Doc()
    saved = get_content(api_client, token, page.id)
    alice.apply_update(saved)
    bob.apply_update(saved)
    alice_update = add_paragraph(alice, "Alice")
    bob_update = add_paragraph(bob, "Bob")

    assert post_update(api_client, token, page.id, bob_update).status_code == (
        HTTP_204_NO_CONTENT
    )
    assert post_update(api_client, token, page.id, alice_update).status_code == (
        HTTP_204_NO_CONTENT
    )
    # A retried update changes nothing.
    post_update(api_client, token, page.id, alice_update)

    texts = paragraph_texts(get_content(api_client, token, page.id))
    assert texts[0] == "Intro"
    assert sorted(texts[1:]) == ["Alice", "Bob"]


# A corrupted update that decodes, but whose blocks point at a parent that
# doesn't exist. pycrdt raises RuntimeError for it instead of ValueError.
ORPHAN_BLOCK_UPDATE = bytes.fromhex(
    "010ec7daa69fcd9c870b0007010764656661756c7403097061726135726170680700c7daa69f"
    "cd9c870b00060400c7daa69fcd9c870b010b68656c6c6f0f776f726c6487c7daa69fcd9c870b"
    "0003097061726167726170680700c7daa69fcd9c870b0d060400c7daa69fcd9c870b0e0b7365"
    "636f6e64207061726187c7daa69fcd9c870b0d03097061726167726170680700c7daa69fcd9c"
    "870b1a060400c7daa69fcd9c870b0305746869726487c7daa69fcd9c870b1a030a62756c6c65"
    "744c6973740700c7daa69fcd9c870b2103086c6973744974656d0700c7daa69fcd9c870b2203"
    "097061726167726170680700c7daa69fcd9c870b23060400c7daa69fcd9c870b24046974656d"
    "00"
)


@pytest.mark.django_db
@pytest.mark.parametrize("update", [b"not a yjs update", ORPHAN_BLOCK_UPDATE])
def test_invalid_update_is_rejected_and_content_kept(api_client, data_fixture, update):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    post_update(api_client, token, page.id, add_paragraph(Doc(), "Kept"))

    response = post_update(api_client, token, page.id, update)

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INVALID_DOCS_PAGE_UPDATE"
    assert paragraph_texts(get_content(api_client, token, page.id)) == ["Kept"]


@pytest.mark.django_db
def test_pasted_nul_character_does_not_stop_the_page_from_saving(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    doc = Doc()
    post_update(api_client, token, page.id, add_mention(doc, user.id))

    response = post_update(
        api_client, token, page.id, add_paragraph(doc, "Flour\x00 list")
    )

    assert response.status_code == HTTP_204_NO_CONTENT
    response = api_client.patch(
        reverse("api:docs:page", kwargs={"page_id": page.id}),
        {"title": "Shopping\x00 list"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK
    page.refresh_from_db()
    assert page.text == "@Someone\nFlour list"
    assert page.title == "Shopping list"


@pytest.mark.django_db
def test_update_building_on_missing_edits_is_refused(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)

    editor = Doc()
    first = add_paragraph(editor, "First")
    second = add_paragraph(editor, "Second")
    # Deletes the first paragraph, which the server doesn't have either.
    before = editor.get_state()
    del editor.get("default", type=XmlFragment).children[0]
    delete_first = editor.get_update(before)

    for update in (second, delete_first):
        response = post_update(api_client, token, page.id, update)
        assert response.status_code == HTTP_409_CONFLICT
        assert response.json()["error"] == "ERROR_DOCS_PAGE_UPDATE_OUT_OF_SYNC"
    assert paragraph_texts(get_content(api_client, token, page.id)) == []

    for update in (first, second, delete_first):
        response = post_update(api_client, token, page.id, update)
        assert response.status_code == HTTP_204_NO_CONTENT
    assert paragraph_texts(get_content(api_client, token, page.id)) == ["Second"]


@pytest.mark.django_db
def test_docs_are_hidden_and_not_duplicated_without_the_feature_flag(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    docs = data_fixture.create_docs_application(user=user, workspace=workspace)
    page = DocsPage.objects.create(docs=docs, order=1)
    TrashHandler.trash(user, workspace, docs, page)
    trashed_docs = data_fixture.create_docs_application(workspace=workspace)
    TrashHandler.trash(user, workspace, trashed_docs, trashed_docs)

    def listed_ids():
        response = api_client.get(
            reverse("api:applications:list"), HTTP_AUTHORIZATION=f"JWT {token}"
        )
        return [app["id"] for app in response.json() if app["type"] != "shared"]

    with override_settings(FEATURE_FLAGS=[]):
        assert listed_ids() == [database.id]

        response = api_client.post(
            reverse(
                "api:applications:async_duplicate",
                kwargs={"application_id": docs.id},
            ),
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_403_FORBIDDEN
        assert response.json()["error"] == "ERROR_FEATURE_DISABLED"
        with pytest.raises(FeatureDisabledException):
            CoreHandler().duplicate_application(user, docs)
        [trash] = TrashHandler.get_trash_structure(user)["workspaces"]
        assert [app.id for app in trash["applications"]] == [database.id]
        with pytest.raises(FeatureDisabledException):
            TrashHandler.restore_item(user, "docs_page", page.id)
        with pytest.raises(FeatureDisabledException):
            TrashHandler.restore_item(user, "application", trashed_docs.id)

    assert listed_ids() == [database.id, docs.id]
    TrashHandler.restore_item(user, "docs_page", page.id)
    TrashHandler.restore_item(user, "application", trashed_docs.id)
    assert listed_ids() == [database.id, docs.id, trashed_docs.id]


@pytest.mark.django_db
def test_pages_need_workspace_access_and_the_feature_flag(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    _, other_token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    url = reverse("api:docs:pages", kwargs={"docs_id": docs.id})

    response = api_client.post(url, {}, HTTP_AUTHORIZATION=f"JWT {other_token}")
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_USER_NOT_IN_GROUP"

    page = DocsPage.objects.create(docs=docs, order=1)
    with override_settings(FEATURE_FLAGS=[]):
        responses = [
            api_client.post(url, {}, HTTP_AUTHORIZATION=f"JWT {token}"),
            api_client.get(
                reverse("api:docs:page_content", kwargs={"page_id": page.id}),
                HTTP_AUTHORIZATION=f"JWT {token}",
            ),
            post_update(api_client, token, page.id, add_paragraph(Doc(), "No")),
        ]
    for response in responses:
        assert response.status_code == HTTP_403_FORBIDDEN
        assert response.json()["error"] == "ERROR_FEATURE_DISABLED"

    response = api_client.post(
        url, {"title": "Notes"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["title"] == "Notes"


@pytest.mark.django_db
def test_export_and_import_keep_pages_and_content(data_fixture):
    user = data_fixture.create_user()
    docs = data_fixture.create_docs_application(user=user)
    DocsPage.objects.create(
        docs=docs, title="Second", order=2, content=add_paragraph(Doc(), "Two")
    )
    DocsPage.objects.create(
        docs=docs, title="First", order=1, content=add_paragraph(Doc(), "One")
    )
    application_type = DocsApplicationType()
    config = ImportExportConfig(include_permission_data=False)

    exported = application_type.export_serialized(docs, config)
    imported = application_type.import_serialized(docs.workspace, exported, config, {})

    pages = list(imported.pages.all())
    assert [page.title for page in pages] == ["First", "Second"]
    assert [paragraph_texts(bytes(page.content)) for page in pages] == [
        ["One"],
        ["Two"],
    ]

    # Pages too large to edit are refused, like they are when editing.
    with patch("baserow.contrib.docs.application_types.MAX_PAGE_CONTENT_SIZE", 10):
        with pytest.raises(DocsPageContentTooLarge):
            application_type.import_serialized(
                docs.workspace,
                application_type.export_serialized(docs, config),
                config,
                {},
            )


@pytest.mark.django_db
def test_mentioned_members_are_notified_once(
    api_client, data_fixture, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    member = data_fixture.create_user(workspace=docs.workspace)
    outsider = data_fixture.create_user()
    page = DocsPage.objects.create(docs=docs, title="Plan", order=1)

    def notified(recipient):
        return NotificationRecipient.objects.filter(
            recipient=recipient, notification__type="docs_page_mention"
        ).count()

    doc = Doc()
    # The member's mention sits in a sentence that is partly bold.
    fragment = doc.get("default", type=XmlFragment)
    before = doc.get_state()
    paragraph = fragment.children.append(XmlElement("paragraph"))
    paragraph.children.append(XmlText("Hi "))
    mention = paragraph.children.append(XmlElement("mention"))
    mention.attributes["id"] = member.id
    mention.attributes["label"] = "Someone"
    tail = paragraph.children.append(XmlText(", see the plan"))
    tail.format(6, 14, {"bold": {}})
    post_update(api_client, token, page.id, doc.get_update(before))
    for mentioned in (member, outsider, user):
        post_update(api_client, token, page.id, add_mention(doc, mentioned.id))
    # Later edits to a page that still mentions the member notify nobody.
    post_update(api_client, token, page.id, add_paragraph(doc, "More text"))

    assert notified(member) == 1
    assert notified(outsider) == 0
    assert notified(user) == 0
    notification = NotificationRecipient.objects.get(recipient=member).notification
    assert notification.data["page_id"] == page.id
    assert notification.sender == user
    # The email shows the paragraph the member is mentioned in, as plain text.
    assert notification.data["snippet"] == "Hi @Someone, see the plan"

    # Removing the mention and adding it back, as an undo does, doesn't notify
    # the member again while the first notification is unread.
    fragment = doc.get("default", type=XmlFragment)
    before = doc.get_state()
    del fragment.children[0]
    post_update(api_client, token, page.id, doc.get_update(before))
    post_update(api_client, token, page.id, add_mention(doc, member.id))
    assert notified(member) == 1

    # Deleting the page for good removes its notifications.
    # A second page, because the last one can't be deleted.
    DocsPage.objects.create(docs=docs, order=2)
    response = api_client.delete(
        reverse("api:docs:page", kwargs={"page_id": page.id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_204_NO_CONTENT
    assert TrashEntry.objects.filter(
        trash_item_type="docs_page", trash_item_id=page.id
    ).exists()
    with (
        patch(
            "baserow.contrib.docs.notification_types."
            "broadcast_to_users_individual_payloads.delay"
        ) as broadcast,
        django_capture_on_commit_callbacks(execute=True),
    ):
        TrashHandler.permanently_delete(DocsPage.objects_and_trash.get(id=page.id))
    assert notified(member) == 0
    # Open browsers lower the member's unread count too.
    broadcast.assert_called_once_with(
        {
            str(member.id): {
                "type": "notifications_deleted",
                "notifications": [
                    {
                        "id": notification.id,
                        "workspace_id": docs.workspace_id,
                        "unread": True,
                    }
                ],
            }
        }
    )


@pytest.mark.django_db
def test_ordering_pages_of_another_docs_is_rejected(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    other = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    other_page = DocsPage.objects.create(docs=other, order=1)

    response = api_client.post(
        reverse("api:docs:order_pages", kwargs={"docs_id": docs.id}),
        {"page_ids": [other_page.id, page.id]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_DOCS_PAGE_NOT_IN_DOCS"

    response = api_client.post(
        reverse("api:docs:order_pages", kwargs={"docs_id": docs.id}),
        {"page_ids": [page.id, page.id]},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_REQUEST_BODY_VALIDATION"


@pytest.mark.django_db
def test_listing_applications_does_not_query_each_docs(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)
    url = reverse("api:applications:list")

    def list_applications():
        with CaptureQueriesContext(connection) as queries:
            response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")
        assert response.status_code == HTTP_200_OK
        return queries

    def add_docs():
        docs = data_fixture.create_docs_application(user=user, workspace=workspace)
        DocsPage.objects.create(
            docs=docs, order=1, content=add_paragraph(Doc(), "Page")
        )

    add_docs()
    list_applications()  # The first request caches things the next ones reuse.
    one = list_applications()
    add_docs()
    add_docs()
    three = list_applications()

    assert len(three) == len(one)
    # Page content is only loaded when a page is opened.
    page_queries = [q["sql"] for q in three if "docs_docspage" in q["sql"]]
    assert page_queries
    assert all('"content"' not in sql for sql in page_queries)


def add_database_view(doc: Doc, view) -> bytes:
    """Adds a database view block like the editor does, returns the update."""

    fragment = doc.get("default", type=XmlFragment)
    before = doc.get_state()
    fragment.children.append(
        XmlElement(
            "databaseView",
            {
                "databaseId": float(view.table.database_id),
                "tableId": float(view.table_id),
                "viewId": float(view.id),
            },
        )
    )
    return doc.get_update(before)


def add_dashboard_view(doc: Doc, dashboard) -> None:
    doc.get("default", type=XmlFragment).children.append(
        XmlElement("dashboardView", {"dashboardId": float(dashboard.id)})
    )


def dashboard_ids(content: bytes) -> list:
    doc = Doc()
    doc.apply_update(content)
    return [
        element.attributes.get("dashboardId")
        for element in docs_handler.iter_elements(doc)
        if element.tag == "dashboardView"
    ]


def database_view_ids(content: bytes) -> list[tuple]:
    doc = Doc()
    doc.apply_update(content)
    return [
        tuple(
            element.attributes.get(name) for name in ("databaseId", "tableId", "viewId")
        )
        for element in docs_handler.iter_elements(doc)
        if element.tag == "databaseView"
    ]


@pytest.mark.django_db
def test_docs_with_a_page_nobody_typed_in_can_be_duplicated(data_fixture):
    user = data_fixture.create_user()
    docs = data_fixture.create_docs_application(user=user)
    DocsApplicationType().init_application(user, docs)

    copy = CoreHandler().duplicate_application(user, docs)

    assert [bytes(page.content) for page in copy.specific.pages.all()] == [b""]


@pytest.mark.django_db
def test_import_points_database_view_blocks_at_the_imported_table(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    table = data_fixture.create_database_table(database=database)
    view = data_fixture.create_grid_view(table=table)
    other_view = data_fixture.create_grid_view(user=user)
    dashboard = data_fixture.create_dashboard_application(workspace=workspace)
    other_dashboard = data_fixture.create_dashboard_application(user=user)
    docs = data_fixture.create_docs_application(workspace=workspace)
    doc = Doc()
    add_database_view(doc, view)
    add_database_view(doc, other_view)
    add_dashboard_view(doc, dashboard)
    add_dashboard_view(doc, other_dashboard)
    DocsPage.objects.create(docs=docs, order=1, content=doc.get_update())
    config = ImportExportConfig(include_permission_data=False)
    # Docs first, so the import has to wait for the apps its pages point at.
    exported = [
        DocsApplicationType().export_serialized(docs, config),
        DashboardApplicationType().export_serialized(dashboard, config),
        DatabaseApplicationType().export_serialized(database, config),
    ]

    applications, _ = CoreHandler().import_applications_to_workspace(
        data_fixture.create_workspace(user=user), exported, None, config
    )

    copies = {app.get_type().type: app.specific for app in applications}
    database_copy, dashboard_copy, docs_copy = (
        copies["database"],
        copies["dashboard"],
        copies["docs"],
    )
    table_copy = database_copy.table_set.get()
    view_copy = table_copy.view_set.get()
    page = docs_copy.pages.get()
    assert database_view_ids(bytes(page.content)) == [
        (database_copy.id, table_copy.id, view_copy.id),
        # Its table isn't part of the import.
        (None, None, None),
    ]
    assert dashboard_ids(bytes(page.content)) == [dashboard_copy.id, None]

    # A duplicate stays on this instance, so blocks keep tables it didn't copy.
    duplicate = CoreHandler().duplicate_application(user, docs)
    assert database_view_ids(bytes(duplicate.specific.pages.get().content)) == [
        (database.id, table.id, view.id),
        (other_view.table.database_id, other_view.table_id, other_view.id),
    ]
    assert dashboard_ids(bytes(duplicate.specific.pages.get().content)) == [
        dashboard.id,
        other_dashboard.id,
    ]


@pytest.mark.django_db
def test_import_rejects_content_that_is_not_base64(data_fixture):
    docs = data_fixture.create_docs_application(user=data_fixture.create_user())
    config = ImportExportConfig(include_permission_data=False)
    exported = DocsApplicationType().export_serialized(docs, config)
    exported["pages"] = [{"id": 1, "title": "", "order": 1, "content": "abc"}]

    with pytest.raises(InvalidDocsPageUpdate):
        DocsApplicationType().import_serialized(docs.workspace, exported, config, {})


@pytest.mark.django_db
def test_changing_the_page_list_does_not_load_page_content(
    api_client, data_fixture, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(
        docs=docs, order=1, content=add_paragraph(Doc(), "Page")
    )
    DocsPage.objects.create(docs=docs, order=2, content=add_paragraph(Doc(), "Two"))

    with CaptureQueriesContext(connection) as queries:
        with django_capture_on_commit_callbacks(execute=True):
            response = api_client.patch(
                reverse("api:docs:page", kwargs={"page_id": page.id}),
                {"title": "Renamed"},
                format="json",
                HTTP_AUTHORIZATION=f"JWT {token}",
            )

    assert response.status_code == HTTP_200_OK
    assert not [q for q in queries if '"docs_docspage"."content"' in q["sql"]]


@pytest.mark.django_db
def test_saving_past_the_size_limit_is_refused(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    post_update(api_client, token, page.id, add_paragraph(Doc(), "Kept"))

    with patch.object(docs_handler, "MAX_PAGE_CONTENT_SIZE", 100):
        response = post_update(
            api_client, token, page.id, add_paragraph(Doc(), "x" * 200)
        )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_DOCS_PAGE_CONTENT_TOO_LARGE"
    assert paragraph_texts(get_content(api_client, token, page.id)) == ["Kept"]


@pytest.mark.django_db
def test_pages_of_trashed_docs_cannot_be_opened(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    docs.trashed = True
    docs.save()

    response = api_client.get(
        reverse("api:docs:page_content", kwargs={"page_id": page.id}),
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_DOCS_PAGE_DOES_NOT_EXIST"


@pytest.mark.django_db(transaction=True)
def test_saves_running_at_the_same_time_are_all_kept(data_fixture):
    user = data_fixture.create_user()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    merge = docs_handler.merge_content

    def slow_merge(content, update):
        # Gives the other save time to read the page before this one writes.
        time.sleep(0.3)
        return merge(content, update)

    def save(text):
        try:
            with transaction.atomic():
                DocsHandler().update_page_content(page.id, add_paragraph(Doc(), text))
        finally:
            connection.close()

    with patch.object(docs_handler, "merge_content", slow_merge):
        threads = [threading.Thread(target=save, args=(t,)) for t in ("A", "B")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    page.refresh_from_db()
    assert sorted(paragraph_texts(bytes(page.content))) == ["A", "B"]


@pytest.mark.django_db
def test_pages_are_found_by_title_and_text(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    _, outsider_token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user, name="Handbook")
    in_text = DocsPage.objects.create(docs=docs, title="", order=1)
    in_title = DocsPage.objects.create(docs=docs, title="Laptop setup", order=2)
    trashed = DocsPage.objects.create(docs=docs, title="Old laptop", order=3)
    in_caption = DocsPage.objects.create(docs=docs, title="Desk photos", order=4)
    TrashHandler.trash(user, docs.workspace, docs, trashed)
    long_intro = "Welcome aboard. " * 10
    post_update(
        api_client,
        token,
        in_text.id,
        add_paragraph(Doc(), f"{long_intro}Pick up your LAPTOP at the desk."),
    )
    image_doc = Doc()
    image_doc.get("default", type=XmlFragment).children.append(
        XmlElement("docsImage", {"caption": "A laptop on the desk", "alt": ""})
    )
    post_update(api_client, token, in_caption.id, image_doc.get_update())
    url = reverse(
        "api:search:workspace_search", kwargs={"workspace_id": docs.workspace_id}
    )

    response = api_client.get(f"{url}?query=laptop", HTTP_AUTHORIZATION=f"JWT {token}")
    assert response.status_code == HTTP_200_OK, response.json()
    results = [r for r in response.json()["results"] if r["type"] == "docs_page"]

    # Title matches come first; the text shown starts near the match. Neither
    # the untitled page nor the page without text breaks the results.
    assert [r["title"] for r in results] == ["Laptop setup", "Untitled", "Desk photos"]
    assert results[1]["subtitle"] == "Handbook"
    assert results[1]["metadata"]["page_id"] == in_text.id
    assert "Pick up your LAPTOP" in results[1]["description"]
    assert not results[1]["description"].startswith("Welcome")

    response = api_client.get(
        f"{url}?query=laptop", HTTP_AUTHORIZATION=f"JWT {outsider_token}"
    )
    assert response.status_code != HTTP_200_OK or not [
        r for r in response.json()["results"] if r["type"] == "docs_page"
    ]


@pytest.mark.django_db
def test_docs_created_without_example_data_have_a_page(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    workspace = data_fixture.create_workspace(user=user)

    response = api_client.post(
        reverse("api:applications:list", kwargs={"workspace_id": workspace.id}),
        {"name": "Wiki", "type": "docs"},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert DocsPage.objects.filter(docs_id=response.json()["id"]).count() == 1


@pytest.mark.django_db
def test_snapshots_keep_pages_and_comments(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    docs = data_fixture.create_docs_application(workspace=workspace)
    page = DocsPage.objects.create(
        docs=docs, title="Plan", order=1, content=add_paragraph(Doc(), "Ship it")
    )
    DocsHandler().create_comment_thread(
        user,
        page,
        {
            "type": "doc",
            "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "Ok"}]}
            ],
        },
    )
    snapshot = data_fixture.create_snapshot(
        snapshot_from_application=docs, name="Before launch", created_by=user
    )

    # Without the instance flag, as when Docs are enabled per user: snapshots
    # have no user to check the flag for.
    with override_settings(FEATURE_FLAGS=[]):
        SnapshotHandler().perform_create(snapshot, Progress(total=100))
        snapshot.refresh_from_db()
        restored = SnapshotHandler().perform_restore(snapshot, Progress(total=100))

    restored_page = restored.specific.pages.get()
    assert restored_page.title == "Plan"
    assert paragraph_texts(bytes(restored_page.content)) == ["Ship it"]
    thread = restored_page.comment_threads.get()
    assert thread.comments.get().user == user


@pytest.mark.django_db
def test_role_changes_on_trashed_docs_close_their_pages(data_fixture):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    docs = data_fixture.create_docs_application(workspace=workspace)
    TrashHandler.trash(user, workspace, docs, docs)

    # The role task closes table pages first, then docs pages.
    with patch("baserow.ws.unsubscribe.send_messages_to_channel_group") as send:
        for unsubscribe in (
            unsubscribe_subject_from_tables_currently_subscribed_to,
            unsubscribe_subject_from_docs,
        ):
            unsubscribe(
                user.id,
                UserSubjectType.type,
                docs.id,
                ApplicationObjectScopeType.type,
                workspace.id,
            )

    [(_, messages), _] = send.call_args
    assert [m.message["user_ids_to_remove"] for m in messages] == [[user.id]]


@pytest.mark.django_db
def test_import_keeps_only_mentions_of_members_of_the_workspace(data_fixture):
    user = data_fixture.create_user()
    stays = data_fixture.create_user()
    left_behind = data_fixture.create_user()
    workspace = data_fixture.create_workspace(members=[user, stays, left_behind])
    docs = data_fixture.create_docs_application(workspace=workspace)
    doc = Doc()
    add_mention(doc, stays.id)
    add_mention(doc, left_behind.id)
    DocsPage.objects.create(docs=docs, order=1, content=doc.get_update())
    # Mention ids come from the editor, so they can point at anyone.
    outsider = data_fixture.create_user()
    add_mention(doc, outsider.id)
    DocsPage.objects.filter(docs=docs).update(content=doc.get_update())
    other = data_fixture.create_workspace(members=[user, stays])
    application_type = DocsApplicationType()
    config = ImportExportConfig(include_permission_data=False)
    [exported_page] = application_type.export_serialized(docs, config)["pages"]
    assert exported_page["mentions"] == {
        str(stays.id): stays.email,
        str(left_behind.id): left_behind.email,
    }

    def copy_to(target, config=config):
        exported = application_type.export_serialized(docs, config)
        return application_type.import_serialized(target, exported, config, {})

    copy = copy_to(other)
    duplicate = copy_to(workspace)
    # Templates don't carry anyone's e-mail, so no mention links to a person.
    template = copy_to(
        workspace,
        ImportExportConfig(include_permission_data=False, is_user_template=True),
    )

    content = bytes(copy.pages.get().content)
    assert docs_handler.get_mentioned_user_ids(content) == {stays.id}
    # The other mention keeps its name, so the text still reads the same.
    assert docs_handler.get_page_text(content).count("@Someone") == 3
    assert docs_handler.get_mentioned_user_ids(
        bytes(duplicate.pages.get().content)
    ) == {stays.id, left_behind.id}
    # Nor the names of the people mentioned, like mentions in cells.
    template_content = bytes(template.pages.get().content)
    assert docs_handler.get_mentioned_user_ids(template_content) == set()
    assert docs_handler.get_page_text(template_content) == "@user\n@user\n@user"


@pytest.mark.django_db
def test_installing_without_docs_enabled_skips_only_the_docs(data_fixture):
    user = data_fixture.create_user()
    source = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=source)
    docs = data_fixture.create_docs_application(workspace=source)
    DocsPage.objects.create(docs=docs, order=1)
    config = ImportExportConfig(include_permission_data=False)
    exported = [
        DatabaseApplicationType().export_serialized(database, config),
        DocsApplicationType().export_serialized(docs, config),
    ]

    def install(granted_flags, exported=exported):
        workspace = data_fixture.create_workspace(user=user)
        with (
            override_settings(FEATURE_FLAGS=[]),
            patch(
                "baserow.core.feature_flags.get_user_feature_flags",
                return_value=granted_flags,
            ),
        ):
            applications, _ = CoreHandler().import_applications_to_workspace(
                workspace,
                exported,
                None,
                ImportExportConfig(include_permission_data=False, imported_by=user),
            )
        return sorted(application.get_type().type for application in applications)

    # Docs enabled for this user only still installs, without it they're left out.
    assert install({"docs"}) == ["database", "docs"]
    assert install(set()) == ["database"]
    # Nothing left to install isn't a successful install.
    with pytest.raises(FeatureDisabledException):
        install(set(), exported[1:])


@pytest.mark.import_export_workspace
@pytest.mark.django_db(transaction=True)
def test_importing_a_file_without_docs_enabled_skips_only_the_docs(
    data_fixture, use_tmp_media_root
):
    user = data_fixture.create_user()
    workspace = data_fixture.create_workspace(user=user)
    database = data_fixture.create_database_application(workspace=workspace)
    docs = data_fixture.create_docs_application(workspace=workspace)
    DocsPage.objects.create(docs=docs, order=1)
    export_path = data_fixture.export_workspace_applications_file([database, docs])

    with override_settings(FEATURE_FLAGS=[]):
        [imported] = data_fixture.import_workspace_applications_file(export_path)
        assert imported.get_type().type == "database"
        # Only picking the Docs leaves nothing to import.
        with pytest.raises(FeatureDisabledException):
            data_fixture.import_workspace_applications_file(export_path, [docs.id])
