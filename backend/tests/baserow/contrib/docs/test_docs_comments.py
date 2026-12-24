import json
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_400_BAD_REQUEST,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
)

from baserow.contrib.docs.actions import (
    CreateDocsCommentThreadActionType,
    UpdateDocsCommentActionType,
    UpdateDocsCommentThreadActionType,
)
from baserow.contrib.docs.application_types import DocsApplicationType
from baserow.contrib.docs.models import DocsComment, DocsCommentThread, DocsPage
from baserow.core.action.handler import ActionHandler
from baserow.core.action.scopes import ApplicationActionScopeType
from baserow.core.handler import CoreHandler
from baserow.core.models import TrashEntry, WorkspaceUser
from baserow.core.notifications.models import Notification, NotificationRecipient
from baserow.core.notifications.registries import notification_type_registry
from baserow.core.registries import ImportExportConfig
from baserow.core.trash.exceptions import (
    CannotRestoreChildBeforeParent,
    CannotRestoreItemNotOwnedByUser,
)
from baserow.core.trash.handler import TrashHandler
from baserow.core.user_templates.handler import user_template_copy_config


def message(text: str, *mentioned) -> dict:
    """A comment like the editor sends it, mentioning the given users."""

    content = [{"type": "text", "text": text}]
    for user in mentioned:
        content.append(
            {"type": "mention", "attrs": {"id": user.id, "label": user.first_name}}
        )
    return {"type": "doc", "content": [{"type": "paragraph", "content": content}]}


def auth(token):
    return {"HTTP_AUTHORIZATION": f"JWT {token}"}


def create_thread(api_client, token, page_id, body):
    return api_client.post(
        reverse("api:docs:page_comment_threads", kwargs={"page_id": page_id}),
        body,
        format="json",
        **auth(token),
    )


def reply(api_client, token, thread_id, body):
    return api_client.post(
        reverse("api:docs:comment_thread_comments", kwargs={"thread_id": thread_id}),
        {"message": body},
        format="json",
        **auth(token),
    )


def edit(api_client, token, comment_id, body):
    return api_client.patch(
        reverse("api:docs:comment", kwargs={"comment_id": comment_id}),
        {"message": body},
        format="json",
        **auth(token),
    )


def delete(api_client, token, comment_id):
    return api_client.delete(
        reverse("api:docs:comment", kwargs={"comment_id": comment_id}), **auth(token)
    )


def resolve(api_client, token, thread_id, resolved):
    return api_client.patch(
        reverse("api:docs:comment_thread", kwargs={"thread_id": thread_id}),
        {"resolved": resolved},
        format="json",
        **auth(token),
    )


def list_threads(api_client, token, page_id):
    return api_client.get(
        reverse("api:docs:page_comment_threads", kwargs={"page_id": page_id}),
        **auth(token),
    )


def notified(user, notification_type):
    return list(
        NotificationRecipient.objects.filter(
            recipient=user, notification__type=notification_type
        ).values_list("notification__data__comment_id", flat=True)
    )


@pytest.mark.django_db
def test_comment_thread_flow(api_client, data_fixture):
    author, author_token = data_fixture.create_user_and_token(first_name="Ann")
    docs = data_fixture.create_docs_application(user=author)
    member, member_token = data_fixture.create_user_and_token(
        workspace=docs.workspace, first_name="Bob"
    )
    page = DocsPage.objects.create(docs=docs, order=1)
    other_page = DocsPage.objects.create(docs=docs, order=2)

    response = create_thread(
        api_client,
        author_token,
        page.id,
        {
            "quote": "x" * 1200,
            "anchor": "encoded-anchor",
            "message": message("Is this right?"),
        },
    )
    assert response.status_code == HTTP_200_OK, response.json()
    thread = response.json()
    first_comment = thread["comments"][0]
    assert thread == {
        "id": thread["id"],
        "page_id": page.id,
        "anchor": "encoded-anchor",
        # Long selections are cut.
        "quote": "x" * 1000,
        "resolved": False,
        "resolved_on": None,
        "resolved_by": None,
        "created_on": thread["created_on"],
        "created_by": {"id": author.id, "first_name": "Ann"},
        "updated_on": thread["updated_on"],
        "comments": [
            {
                "id": first_comment["id"],
                "thread_id": thread["id"],
                "user": {"id": author.id, "first_name": "Ann"},
                "message": message("Is this right?"),
                "created_on": first_comment["created_on"],
                "updated_on": first_comment["updated_on"],
                "edited": False,
            }
        ],
    }

    response = create_thread(
        api_client, author_token, other_page.id, {"message": message("Elsewhere")}
    )
    assert response.status_code == HTTP_200_OK
    other_thread_id = response.json()["id"]

    deeply_nested = message("Deep")
    # Deeper than Python can walk recursively.
    for _ in range(1000):
        deeply_nested = {"type": "blockquote", "content": [deeply_nested]}
    deeply_nested["type"] = "doc"
    for invalid in [
        {"type": "nope"},
        {"type": "doc"},
        {"type": "doc", "content": []},
        {"foo": 1},
        {"type": "doc", "content": [1]},
        {
            "type": "doc",
            "content": [{"type": "paragraph", "content": [{"type": "text"}]}],
        },
        deeply_nested,
    ]:
        response = create_thread(
            api_client, author_token, page.id, {"message": invalid}
        )
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json()["error"] == "ERROR_INVALID_DOCS_COMMENT"

    # Pasted text may hold NUL characters, which PostgreSQL can't store.
    response = create_thread(
        api_client,
        author_token,
        page.id,
        {"message": message("Flour\x00 list"), "quote": "Sugar\x00 list"},
    )
    assert response.status_code == HTTP_200_OK
    assert response.json()["quote"] == "Sugar list"
    assert response.json()["comments"][0]["message"] == message("Flour list")
    DocsCommentThread.objects.filter(id=response.json()["id"]).delete()

    response = reply(api_client, member_token, thread["id"], message("Yes"))
    assert response.status_code == HTTP_200_OK
    # Every change moves the thread's `updated_on` on, so the editor can skip
    # an older copy that arrives late.
    assert response.json()["updated_on"] > thread["updated_on"]
    assert [c["message"] for c in response.json()["comments"]] == [
        message("Is this right?"),
        message("Yes"),
    ]
    reply_id = response.json()["comments"][1]["id"]

    response = edit(api_client, member_token, reply_id, message("Yes, it is"))
    assert response.status_code == HTTP_200_OK
    assert [(c["message"], c["edited"]) for c in response.json()["comments"]] == [
        (message("Is this right?"), False),
        (message("Yes, it is"), True),
    ]

    # Only the author may change or delete a comment.
    for response in (
        edit(api_client, author_token, reply_id, message("No")),
        delete(api_client, author_token, reply_id),
    ):
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json()["error"] == "ERROR_USER_NOT_DOCS_COMMENT_AUTHOR"
    assert DocsComment.objects.get(id=reply_id).message == message("Yes, it is")

    response = resolve(api_client, member_token, thread["id"], True)
    assert response.status_code == HTTP_200_OK
    assert response.json()["resolved"] is True
    assert response.json()["resolved_on"] is not None
    assert response.json()["resolved_by"] == {"id": member.id, "first_name": "Bob"}

    # Resolved threads are listed too, only the ones of the page.
    response = list_threads(api_client, member_token, page.id)
    assert response.status_code == HTTP_200_OK
    assert [(t["id"], t["resolved"]) for t in response.json()] == [(thread["id"], True)]
    assert [len(t["comments"]) for t in response.json()] == [2]

    response = resolve(api_client, author_token, thread["id"], False)
    assert response.json()["resolved"] is False
    assert response.json()["resolved_on"] is None
    assert response.json()["resolved_by"] is None

    response = delete(api_client, member_token, reply_id)
    assert response.status_code == HTTP_200_OK
    assert [c["id"] for c in response.json()["comments"]] == [first_comment["id"]]
    response = delete(api_client, author_token, first_comment["id"])
    assert response.status_code == HTTP_200_OK
    # The thread is gone with its last comment.
    assert response.json()["comments"] == []
    assert list_threads(api_client, author_token, page.id).json() == []
    response = reply(api_client, member_token, thread["id"], message("Late"))
    assert response.status_code == HTTP_404_NOT_FOUND
    assert response.json()["error"] == "ERROR_DOCS_COMMENT_THREAD_DOES_NOT_EXIST"
    assert DocsCommentThread.objects.filter(id=other_thread_id).exists()


@pytest.mark.django_db
def test_listing_threads_takes_the_same_queries_for_any_number(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    member, member_token = data_fixture.create_user_and_token(workspace=docs.workspace)
    page = DocsPage.objects.create(docs=docs, order=1)

    def add_thread():
        thread_id = create_thread(
            api_client, token, page.id, {"message": message("Hi")}
        ).json()["id"]
        reply(api_client, member_token, thread_id, message("Hello"))
        resolve(api_client, member_token, thread_id, True)

    def count_queries():
        with CaptureQueriesContext(connection) as queries:
            response = list_threads(api_client, token, page.id)
        assert response.status_code == HTTP_200_OK
        return len(response.json()), len(queries)

    add_thread()
    threads, queries = count_queries()
    for _ in range(3):
        add_thread()
    assert count_queries() == (threads + 3, queries)


@pytest.mark.django_db
def test_comments_need_access_the_feature_flag_and_a_page(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    _, outsider_token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    DocsPage.objects.create(docs=docs, order=2)
    thread = create_thread(api_client, token, page.id, {"message": message("Hi")})
    thread = thread.json()
    comment_id = thread["comments"][0]["id"]

    def all_requests(token):
        return [
            list_threads(api_client, token, page.id),
            create_thread(api_client, token, page.id, {"message": message("x")}),
            resolve(api_client, token, thread["id"], True),
            reply(api_client, token, thread["id"], message("x")),
            edit(api_client, token, comment_id, message("x")),
            delete(api_client, token, comment_id),
        ]

    for response in all_requests(outsider_token):
        assert response.status_code == HTTP_400_BAD_REQUEST
        assert response.json()["error"] == "ERROR_USER_NOT_IN_GROUP"

    with override_settings(FEATURE_FLAGS=[]):
        for response in all_requests(token):
            assert response.status_code == HTTP_403_FORBIDDEN
            assert response.json()["error"] == "ERROR_FEATURE_DISABLED"

    TrashHandler.trash(user, docs.workspace, docs, page)
    errors = [response.json()["error"] for response in all_requests(token)]
    assert errors == [
        "ERROR_DOCS_PAGE_DOES_NOT_EXIST",
        "ERROR_DOCS_PAGE_DOES_NOT_EXIST",
        "ERROR_DOCS_COMMENT_THREAD_DOES_NOT_EXIST",
        "ERROR_DOCS_COMMENT_THREAD_DOES_NOT_EXIST",
        "ERROR_DOCS_COMMENT_DOES_NOT_EXIST",
        "ERROR_DOCS_COMMENT_DOES_NOT_EXIST",
    ]

    TrashHandler.restore_item(user, "docs_page", page.id)
    TrashHandler.trash(user, docs.workspace, docs, docs)
    for response in all_requests(token):
        assert response.status_code == HTTP_404_NOT_FOUND

    # Nothing changed while access was refused.
    assert DocsComment.objects.get(id=comment_id).message == message("Hi")
    assert DocsCommentThread.objects.get(id=thread["id"]).resolved_on is None
    assert DocsComment.objects.count() == 1


@pytest.mark.django_db
def test_mentioned_members_are_notified(api_client, data_fixture):
    author, author_token = data_fixture.create_user_and_token(first_name="Ann")
    docs = data_fixture.create_docs_application(user=author, name="Handbook")
    workspace = docs.workspace
    first = data_fixture.create_user(workspace=workspace)
    second = data_fixture.create_user(workspace=workspace)
    blocked = data_fixture.create_user(workspace=workspace)
    outsider = data_fixture.create_user()
    page = DocsPage.objects.create(docs=docs, title="Plan", order=1)

    # Someone mentioned outside the workspace isn't notified, like in row comments.
    response = create_thread(
        api_client, author_token, page.id, {"message": message("Hi ", outsider)}
    )
    assert response.status_code == HTTP_200_OK
    assert not DocsComment.objects.get().mentions.exists()
    assert not Notification.objects.exists()

    from baserow.core.handler import CoreHandler as RealCoreHandler

    original = RealCoreHandler.check_multiple_permissions

    def check_multiple_permissions(self, checks, *args, **kwargs):
        # Like a role that can't read comments.
        result = original(self, checks, *args, **kwargs)
        return {
            check: allowed if check.actor != blocked else False
            for check, allowed in result.items()
        }

    with patch.object(
        RealCoreHandler, "check_multiple_permissions", check_multiple_permissions
    ):
        response = create_thread(
            api_client,
            author_token,
            page.id,
            {"message": message("Hi ", first, author, blocked)},
        )
    assert response.status_code == HTTP_200_OK
    thread = response.json()
    comment_id = thread["comments"][0]["id"]
    assert notified(first, "docs_comment_mention") == [comment_id]
    assert notified(author, "docs_comment_mention") == []
    assert notified(blocked, "docs_comment_mention") == []

    notification = Notification.objects.get(type="docs_comment_mention")
    assert notification.sender == author
    assert notification.data == {
        "docs_id": docs.id,
        "docs_name": "Handbook",
        "page_id": page.id,
        "page_title": "Plan",
        "thread_id": thread["id"],
        "comment_id": comment_id,
        "message": message("Hi ", first, author, blocked),
    }
    notification_type = notification_type_registry.get(notification.type)
    assert notification_type.get_notification_title_for_email(notification, {}) == (
        "Ann mentioned you in a comment on Plan in Handbook."
    )
    assert notification_type.get_notification_description_for_email(
        notification, {}
    ) == ("Hi @%s@%s@%s" % (first.first_name, author.first_name, blocked.first_name))

    # An edit only notifies the users it newly mentions.
    response = edit(
        api_client, author_token, comment_id, message("Hi again ", first, second)
    )
    assert response.status_code == HTTP_200_OK
    assert notified(first, "docs_comment_mention") == [comment_id]
    assert notified(second, "docs_comment_mention") == [comment_id]

    # Deleting the thread deletes its notifications.
    delete(api_client, author_token, comment_id)
    assert not Notification.objects.filter(type="docs_comment_mention").exists()


@pytest.mark.django_db
def test_restored_comments_bring_back_unread_notifications(
    api_client, data_fixture, django_capture_on_commit_callbacks
):
    author, author_token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=author)
    workspace = docs.workspace
    unread = data_fixture.create_user(workspace=workspace)
    mailed = data_fixture.create_user(workspace=workspace)
    reader = data_fixture.create_user(workspace=workspace)
    leaver = data_fixture.create_user(workspace=workspace)
    page = DocsPage.objects.create(docs=docs, order=1)
    thread = create_thread(
        api_client,
        author_token,
        page.id,
        {"message": message("Hi ", unread, mailed, reader, leaver)},
    ).json()
    comment_id = thread["comments"][0]["id"]
    recipients = NotificationRecipient.objects.filter(
        notification__type="docs_comment_mention"
    )
    recipients.filter(recipient=reader).update(read=True)
    recipients.filter(recipient=mailed).update(email_scheduled=False)

    with (
        patch(
            "baserow.contrib.docs.notification_types."
            "broadcast_to_users_individual_payloads.delay"
        ) as broadcast,
        django_capture_on_commit_callbacks(execute=True),
    ):
        delete(api_client, author_token, comment_id)
    assert not recipients.exists()
    # Open browsers drop the notification, and count it if it was unread.
    payloads = broadcast.call_args.args[0]
    assert {
        user_id: [n["unread"] for n in payload["notifications"]]
        for user_id, payload in payloads.items()
    } == {
        str(unread.id): [True],
        str(mailed.id): [True],
        str(reader.id): [False],
        str(leaver.id): [True],
    }
    WorkspaceUser.objects.filter(user=leaver).delete()
    TrashHandler.restore_item(author, "docs_comment", comment_id)

    # Nobody gets a second e-mail about the same comment.
    assert set(recipients.values_list("recipient", "read", "email_scheduled")) == {
        (unread.id, False, True),
        (mailed.id, False, False),
    }


@pytest.mark.django_db
def test_replies_notify_the_others_in_the_thread(api_client, data_fixture):
    author, author_token = data_fixture.create_user_and_token(first_name="Ann")
    docs = data_fixture.create_docs_application(user=author, name="Handbook")
    workspace = docs.workspace
    replier, replier_token = data_fixture.create_user_and_token(
        workspace=workspace, first_name="Bob"
    )
    mentioned, mentioned_token = data_fixture.create_user_and_token(workspace=workspace)
    leaver, leaver_token = data_fixture.create_user_and_token(workspace=workspace)
    bystander = data_fixture.create_user(workspace=workspace)
    page = DocsPage.objects.create(docs=docs, title="Plan", order=1)

    thread_id = create_thread(
        api_client, author_token, page.id, {"message": message("Start")}
    ).json()["id"]
    reply(api_client, mentioned_token, thread_id, message("Me too"))
    reply(api_client, leaver_token, thread_id, message("Bye"))
    WorkspaceUser.objects.filter(user=leaver).delete()
    response = reply(
        api_client, replier_token, thread_id, message("Agreed ", mentioned)
    )
    assert response.status_code == HTTP_200_OK
    comment_id = response.json()["comments"][-1]["id"]

    # The creator and the mentioned user's earlier reply would both notify, but
    # the mentioned user gets the mention instead.
    assert comment_id in notified(author, "docs_comment")
    assert comment_id not in notified(mentioned, "docs_comment")
    assert notified(mentioned, "docs_comment_mention") == [comment_id]
    assert comment_id not in notified(replier, "docs_comment")
    assert comment_id not in notified(leaver, "docs_comment")
    assert notified(bystander, "docs_comment") == []

    notification = Notification.objects.get(
        type="docs_comment", data__comment_id=comment_id
    )
    assert notification_type_registry.get(
        notification.type
    ).get_notification_title_for_email(notification, {}) == (
        "Bob replied to a comment on Plan in Handbook."
    )

    # Deleting the reply deletes its notifications, but not the thread's others.
    assert delete(api_client, replier_token, comment_id).status_code == 200
    assert not Notification.objects.filter(data__comment_id=comment_id).exists()
    assert Notification.objects.filter(type="docs_comment").exists()

    # Deleting the page for good deletes the rest.
    DocsPage.objects.create(docs=docs, order=2)
    TrashHandler.trash(author, workspace, docs, page)
    TrashHandler.permanently_delete(DocsPage.objects_and_trash.get(id=page.id))
    assert not Notification.objects.filter(
        type__in=["docs_comment", "docs_comment_mention"]
    ).exists()


@pytest.mark.django_db
def test_comment_changes_are_broadcast_to_the_docs(
    api_client, data_fixture, django_capture_on_commit_callbacks
):
    user, token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=user)
    page = DocsPage.objects.create(docs=docs, order=1)
    group = f"docs-{docs.id}"

    def broadcasts(request):
        with patch(
            "baserow.contrib.docs.service.broadcast_to_channel_group"
        ) as broadcast:
            with django_capture_on_commit_callbacks(execute=True):
                response = request()
        assert response.status_code == HTTP_200_OK
        return response, [call.args for call in broadcast.delay.call_args_list]

    # The sender's own tab already shows the change.
    response, calls = broadcasts(
        lambda: api_client.post(
            reverse("api:docs:page_comment_threads", kwargs={"page_id": page.id}),
            {"message": message("Hi")},
            format="json",
            HTTP_WEBSOCKETID="socket-1",
            **auth(token),
        )
    )
    thread = response.json()
    assert calls == [
        (
            group,
            {
                "type": "docs_comment_thread_updated",
                "docs_id": docs.id,
                "page_id": page.id,
                "thread": thread,
            },
            "socket-1",
        )
    ]

    for request in (
        lambda: reply(api_client, token, thread["id"], message("Two")),
        lambda: resolve(api_client, token, thread["id"], True),
        lambda: edit(api_client, token, thread["comments"][0]["id"], message("One")),
        lambda: delete(api_client, token, thread["comments"][0]["id"]),
    ):
        response, calls = broadcasts(request)
        [(name, payload, _)] = calls
        assert name == group
        assert payload["type"] == "docs_comment_thread_updated"
        assert payload["thread"] == response.json()
    [left] = response.json()["comments"]

    # Without comments left the thread is gone.
    response, calls = broadcasts(lambda: delete(api_client, token, left["id"]))
    [(_, payload, _)] = calls
    assert payload["thread"]["comments"] == []

    # Restoring it from the trash brings it back for everyone.
    with patch("baserow.contrib.docs.service.broadcast_to_channel_group") as broadcast:
        with django_capture_on_commit_callbacks(execute=True):
            TrashHandler.restore_item(user, "docs_comment", left["id"])
    [(name, payload, web_socket_id)] = [c.args for c in broadcast.delay.call_args_list]
    assert (name, web_socket_id) == (group, None)
    assert payload["type"] == "docs_comment_thread_updated"
    assert [c["id"] for c in payload["thread"]["comments"]] == [left["id"]]


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_comment_changes_can_be_undone_and_redone(api_client, data_fixture):
    session_id = "session"
    user, token = data_fixture.create_user_and_token(session_id=session_id)
    docs = data_fixture.create_docs_application(user=user, name="Handbook")
    page = DocsPage.objects.create(docs=docs, title="Plan", order=1)
    headers = {**auth(token), "HTTP_CLIENTSESSIONID": session_id}
    scope = [ApplicationActionScopeType.value(docs.id)]

    def state():
        return [
            (thread["resolved"], [c["message"] for c in thread["comments"]])
            for thread in list_threads(api_client, token, page.id).json()
        ]

    def request(method, name, kwargs, body=None):
        response = getattr(api_client, method)(
            reverse(f"api:docs:{name}", kwargs=kwargs), body, format="json", **headers
        )
        assert response.status_code == HTTP_200_OK
        return response.json()

    states = [state()]
    thread = request(
        "post",
        "page_comment_threads",
        {"page_id": page.id},
        {"message": message("One")},
    )
    states.append(state())
    in_thread = {"thread_id": thread["id"]}
    thread = request(
        "post", "comment_thread_comments", in_thread, {"message": message("Two")}
    )
    states.append(state())
    first, second = [{"comment_id": c["id"]} for c in thread["comments"]]
    request("patch", "comment", second, {"message": message("Three")})
    states.append(state())
    request("patch", "comment_thread", in_thread, {"resolved": True})
    states.append(state())
    request("delete", "comment", first)
    states.append(state())
    request("delete", "comment", second)
    states.append(state())
    assert states == [
        [],
        [(False, [message("One")])],
        [(False, [message("One"), message("Two")])],
        [(False, [message("One"), message("Three")])],
        [(True, [message("One"), message("Three")])],
        [(True, [message("Three")])],
        [],
    ]

    for expected in reversed(states[:-1]):
        ActionHandler.undo(user, scope, session_id)
        assert state() == expected
    for expected in states[1:]:
        ActionHandler.redo(user, scope, session_id)
        assert state() == expected


@pytest.mark.django_db
@pytest.mark.undo_redo
def test_undo_leaves_what_others_did_alone(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token(session_id="session")
    docs = data_fixture.create_docs_application(user=user)
    member, member_token = data_fixture.create_user_and_token(workspace=docs.workspace)
    page = DocsPage.objects.create(docs=docs, order=1)
    scope = [ApplicationActionScopeType.value(docs.id)]
    thread = create_thread(
        api_client, member_token, page.id, {"message": message("Hi")}
    ).json()

    # Both resolve the thread at the same time, so the second changes nothing.
    resolve(api_client, member_token, thread["id"], True)
    UpdateDocsCommentThreadActionType.do(user, thread["id"], True)
    ActionHandler.undo(user, scope, "session")
    resolved = DocsCommentThread.objects.get(id=thread["id"])
    assert resolved.resolved_by == member

    # Undoing a reopen brings back who resolved it, and when.
    UpdateDocsCommentThreadActionType.do(user, thread["id"], False)
    ActionHandler.undo(user, scope, "session")
    undone = DocsCommentThread.objects.get(id=thread["id"])
    assert undone.resolved_by == member
    assert undone.resolved_on == resolved.resolved_on

    # Bringing back an old mention doesn't notify the member again.
    comment_id = (
        CreateDocsCommentThreadActionType.do(user, page.id, message("Hi ", member))
        .comments.get()
        .id
    )
    UpdateDocsCommentActionType.do(user, comment_id, message("Hi"))
    ActionHandler.undo(user, scope, "session")
    assert DocsComment.objects.get(id=comment_id).message == message("Hi ", member)
    assert notified(member, "docs_comment_mention") == [comment_id]


@pytest.mark.django_db
def test_deleted_comments_are_in_the_trash_of_their_author(api_client, data_fixture):
    author, author_token = data_fixture.create_user_and_token()
    docs = data_fixture.create_docs_application(user=author)
    admin, admin_token = data_fixture.create_user_and_token(workspace=docs.workspace)
    page = DocsPage.objects.create(docs=docs, title="Plan", order=1)
    DocsPage.objects.create(docs=docs, order=2)
    thread = create_thread(
        api_client, author_token, page.id, {"message": message("Mine")}
    ).json()
    reply(api_client, author_token, thread["id"], message("Also mine"))
    comments = list(DocsComment.objects.order_by("id"))
    for comment in comments:
        delete(api_client, author_token, comment.id)

    def trashed_comments(user):
        return list(
            TrashHandler.get_trash_contents(user, docs.workspace_id, docs.id)
            .order_by("id")
            .values_list("trash_item_id", "name")
        )

    # Named without their text, which others could otherwise read once the
    # author's account is deleted.
    assert trashed_comments(author) == [(comment.id, "") for comment in comments]
    assert trashed_comments(admin) == []
    with pytest.raises(CannotRestoreItemNotOwnedByUser):
        TrashHandler.restore_item(admin, "docs_comment", comments[0].id)

    # A copy leaves out what's in the trash.
    duplicate = CoreHandler().duplicate_application(author, docs).specific
    assert not DocsCommentThread.objects.filter(page__docs=duplicate).exists()

    # Deleting one for good keeps the thread for the other.
    TrashHandler.permanently_delete(comments[0])
    TrashHandler.restore_item(author, "docs_comment", comments[1].id)
    [restored] = list_threads(api_client, admin_token, page.id).json()
    assert [c["message"] for c in restored["comments"]] == [message("Also mine")]

    # With its page in the trash too, the page has to be restored first.
    delete(api_client, author_token, comments[1].id)
    TrashHandler.trash(author, docs.workspace, docs, page)
    with pytest.raises(CannotRestoreChildBeforeParent):
        TrashHandler.restore_item(author, "docs_comment", comments[1].id)
    TrashHandler.restore_item(author, "docs_page", page.id)

    # Nobody else can restore it once the account of its author is deleted.
    DocsComment.trash.filter(id=comments[1].id).update(user=None)
    TrashEntry.objects.update(trash_item_owner=None)
    with pytest.raises(CannotRestoreItemNotOwnedByUser):
        TrashHandler.restore_item(admin, "docs_comment", comments[1].id)

    # The thread goes for good with its last comment.
    TrashHandler.permanently_delete(DocsComment.trash.get(id=comments[1].id))
    assert not DocsCommentThread.objects.filter(id=thread["id"]).exists()


def export_threads(page: DocsPage):
    return [
        {
            "anchor": thread.anchor,
            "quote": thread.quote,
            "created_by": thread.created_by,
            "created_on": thread.created_on,
            "resolved_on": thread.resolved_on,
            "resolved_by": thread.resolved_by,
            "comments": [
                (
                    comment.user,
                    comment.message,
                    comment.created_on,
                    comment.edited_on,
                    set(comment.mentions.all()),
                )
                for comment in thread.comments.all()
            ],
        }
        for thread in page.comment_threads.all()
    ]


@pytest.mark.django_db
def test_export_import_and_duplicate_keep_comments(api_client, data_fixture):
    author, author_token = data_fixture.create_user_and_token(email="ann@test.nl")
    docs = data_fixture.create_docs_application(user=author)
    member, member_token = data_fixture.create_user_and_token(
        workspace=docs.workspace, email="bob@test.nl", first_name="Bob"
    )
    page = DocsPage.objects.create(docs=docs, title="Plan", order=1)
    DocsPage.objects.create(docs=docs, title="Empty", order=2)
    response = create_thread(
        api_client,
        author_token,
        page.id,
        {"anchor": "a1", "quote": "the text", "message": message("Hi ", member)},
    )
    thread_id = response.json()["id"]
    reply_id = reply(api_client, member_token, thread_id, message("Yes")).json()[
        "comments"
    ][1]["id"]
    edit(api_client, member_token, reply_id, message("Yes!"))
    resolve(api_client, member_token, thread_id, True)
    create_thread(
        api_client, member_token, page.id, {"message": message("Page comment")}
    )
    expected = export_threads(page)
    assert expected[0]["resolved_by"] == member

    # A duplicate stays in the workspace, so everyone is found again.
    duplicate = CoreHandler().duplicate_application(author, docs).specific
    [copy, empty_copy] = duplicate.pages.all()
    assert export_threads(copy) == expected
    assert export_threads(empty_copy) == []

    # Imported into another workspace with only the author, the member becomes
    # unknown and their mention plain text.
    other_workspace = data_fixture.create_workspace(user=author)
    config = ImportExportConfig(include_permission_data=False)
    application_type = DocsApplicationType()
    exported = application_type.export_serialized(docs, config)
    # Exports from before comments have none.
    del exported["pages"][1]["comment_threads"]
    imported = application_type.import_serialized(other_workspace, exported, config, {})
    [copy, _] = imported.pages.all()
    [first, second] = export_threads(copy)
    assert first["anchor"] == "a1"
    assert first["quote"] == "the text"
    assert first["created_by"] == author
    assert first["created_on"] == expected[0]["created_on"]
    assert first["resolved_on"] == expected[0]["resolved_on"]
    assert first["resolved_by"] is None
    assert first["comments"] == [
        (
            author,
            {
                "type": "doc",
                "content": [
                    {
                        "type": "paragraph",
                        "content": [
                            {"type": "text", "text": "Hi "},
                            {"type": "text", "text": "@Bob"},
                        ],
                    }
                ],
            },
            expected[0]["comments"][0][2],
            None,
            set(),
        ),
        (None, message("Yes!"), *expected[0]["comments"][1][2:4], set()),
    ]
    assert second["created_by"] is None
    assert second["comments"][0][1] == message("Page comment")

    # Someone who left the workspace is unknown in the export too.
    WorkspaceUser.objects.filter(user=member).delete()
    exported = json.dumps(application_type.export_serialized(docs, config))
    assert "ann@test.nl" in exported
    assert "bob@test.nl" not in exported

    # Comments belong to the source workspace's people, so templates and
    # structure-only copies leave them out.
    for config in [
        user_template_copy_config(),
        ImportExportConfig(include_permission_data=False, only_structure=True),
    ]:
        exported = application_type.export_serialized(docs, config)
        assert [p["comment_threads"] for p in exported["pages"]] == [[], []]
