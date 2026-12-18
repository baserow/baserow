import base64
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse

import pytest
from pycrdt import Doc, XmlElement, XmlFragment, XmlText
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_204_NO_CONTENT,
    HTTP_400_BAD_REQUEST,
    HTTP_403_FORBIDDEN,
)

from baserow.contrib.docs.application_types import DocsApplicationType
from baserow.contrib.docs.exceptions import DocsPageContentTooLarge
from baserow.contrib.docs.models import DocsPage
from baserow.core.notifications.models import NotificationRecipient
from baserow.core.registries import ImportExportConfig


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def paragraph_texts(content: bytes) -> list[str]:
    doc = Doc()
    doc.apply_update(content)
    fragment = doc.get("default", type=XmlFragment)
    return [str(child.children[0]) for child in fragment.children]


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


@pytest.mark.django_db
def test_invalid_update_is_rejected_and_content_kept(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    post_update(api_client, token, page.id, add_paragraph(Doc(), "Kept"))

    response = post_update(api_client, token, page.id, b"not a yjs update")

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_INVALID_DOCS_PAGE_UPDATE"
    assert paragraph_texts(get_content(api_client, token, page.id)) == ["Kept"]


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
def test_mentioned_members_are_notified_once(api_client, data_fixture):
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
