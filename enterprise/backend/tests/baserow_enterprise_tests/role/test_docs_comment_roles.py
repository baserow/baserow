from django.shortcuts import reverse
from django.test import override_settings

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_401_UNAUTHORIZED

from baserow.contrib.docs.models import DocsCommentThread, DocsPage
from baserow.core.trash.handler import TrashHandler
from baserow_enterprise.role.handler import RoleAssignmentHandler
from baserow_enterprise.role.models import Role


def message(text):
    return {
        "type": "doc",
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


@pytest.mark.django_db
@override_settings(DEBUG=True)
@pytest.mark.parametrize(
    "role,can_comment,can_edit_page",
    [("VIEWER", False, False), ("COMMENTER", True, False), ("EDITOR", True, True)],
)
def test_docs_comments_follow_the_workspace_role(
    api_client, enterprise_data_fixture, synced_roles, role, can_comment, can_edit_page
):
    enterprise_data_fixture.enable_enterprise()
    admin = enterprise_data_fixture.create_user()
    member, token = enterprise_data_fixture.create_user_and_token()
    workspace = enterprise_data_fixture.create_workspace(user=admin, members=[member])
    docs = enterprise_data_fixture.create_docs_application(workspace=workspace)
    page = DocsPage.objects.create(docs=docs, title="Plan", order=1)
    thread = DocsCommentThread.objects.create(page=page, created_by=admin)
    thread.comments.create(user=admin, message=message("Hi"))
    RoleAssignmentHandler().assign_role(member, workspace, Role.objects.get(uid=role))
    headers = {"HTTP_AUTHORIZATION": f"JWT {token}"}
    threads_url = reverse("api:docs:page_comment_threads", kwargs={"page_id": page.id})

    # Everyone who can see the page sees its comments.
    response = api_client.get(threads_url, **headers)
    assert response.status_code == HTTP_200_OK
    assert [t["id"] for t in response.json()] == [thread.id]

    responses = [
        api_client.post(
            threads_url, {"message": message("New")}, format="json", **headers
        ),
        api_client.post(
            reverse(
                "api:docs:comment_thread_comments", kwargs={"thread_id": thread.id}
            ),
            {"message": message("Reply")},
            format="json",
            **headers,
        ),
        api_client.patch(
            reverse("api:docs:comment_thread", kwargs={"thread_id": thread.id}),
            {"resolved": True},
            format="json",
            **headers,
        ),
    ]
    expected = HTTP_200_OK if can_comment else HTTP_401_UNAUTHORIZED
    assert [r.status_code for r in responses] == [expected] * 3

    # Someone who may no longer comment can't bring a deleted comment back either.
    own = thread.comments.create(user=member, message=message("Mine"))
    TrashHandler.trash(member, workspace, docs, own)
    response = api_client.patch(
        reverse("api:trash:restore"),
        {"trash_item_type": "docs_comment", "trash_item_id": own.id},
        format="json",
        **headers,
    )
    assert response.status_code == (204 if can_comment else HTTP_401_UNAUTHORIZED)

    # Commenting doesn't let anyone change the page itself.
    response = api_client.patch(
        reverse("api:docs:page", kwargs={"page_id": page.id}),
        {"title": "Renamed"},
        format="json",
        **headers,
    )
    assert response.status_code == (
        HTTP_200_OK if can_edit_page else HTTP_401_UNAUTHORIZED
    )
