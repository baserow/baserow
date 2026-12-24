from baserow.config.celery import app
from baserow.contrib.docs.models import Docs
from baserow.contrib.docs.object_scopes import DocsObjectScopeType
from baserow.contrib.docs.operations import ReadDocsPagesOperationType
from baserow.contrib.docs.ws.pages import DocsPageType
from baserow.core.object_scopes import (
    ApplicationObjectScopeType,
    WorkspaceObjectScopeType,
)
from baserow.core.registries import (
    PermissionManagerType,
    object_scope_type_registry,
)
from baserow.core.subjects import UserSubjectType
from baserow.ws.unsubscribe import unsubscribe_subject_from_pages


def unsubscribe_subject_from_docs(
    subject_id: int,
    subject_type_name: str,
    scope_id: int,
    scope_type_name: str,
    workspace_id: int,
    permission_manager: PermissionManagerType | None = None,
):
    """
    Closes the docs pages that the users of a subject have open within a scope,
    so their sockets stop receiving edits. With a permission manager, only users
    who can no longer read the docs are removed.

    :param subject_id: The id of the subject, such as a user or a team.
    :param subject_type_name: The name of the subject type.
    :param scope_id: The id of the scope they lost access to.
    :param scope_type_name: The name of the scope type.
    :param workspace_id: The id of the workspace of the scope.
    :param permission_manager: Checks who still has access, if given.
    """

    # A role on a database or a table doesn't reach any docs.
    if scope_type_name not in (
        WorkspaceObjectScopeType.type,
        ApplicationObjectScopeType.type,
        DocsObjectScopeType.type,
    ):
        return

    def get_objects(scope):
        # Trashed docs too: one restored later would otherwise reach them again.
        return Docs.objects_and_trash.filter(
            DocsObjectScopeType().get_filter_for_scope_type(
                object_scope_type_registry.get(scope_type_name), [scope]
            )
        )

    unsubscribe_subject_from_pages(
        subject_id,
        subject_type_name,
        scope_id,
        scope_type_name,
        workspace_id,
        get_objects=get_objects,
        page_type=DocsPageType(),
        operation_type_name=ReadDocsPagesOperationType.type,
        permission_manager=permission_manager,
    )


@app.task(bind=True)
def unsubscribe_user_from_docs_of_workspace(self, user_id: int, workspace_id: int):
    """
    Closes the docs pages a user has open in a workspace they were removed from,
    so their sockets stop receiving the edits.

    :param user_id: The id of the removed user.
    :param workspace_id: The id of the workspace they were removed from.
    """

    unsubscribe_subject_from_docs(
        user_id,
        UserSubjectType.type,
        workspace_id,
        WorkspaceObjectScopeType.type,
        workspace_id,
    )
