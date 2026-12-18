from baserow.core.exceptions import FeatureDisabledException, PermissionException
from baserow.ws.registries import PageType

from ..exceptions import DocsDoesNotExist
from ..handler import DocsHandler
from ..operations import ReadDocsPagesOperationType
from ..service import DocsService


class DocsPageType(PageType):
    """
    Delivers the edits of every page of a docs application to the people who have
    it open.
    """

    type = "docs"
    parameters = ["docs_id"]

    def can_add(self, user, web_socket_id, docs_id, **kwargs):
        if not docs_id:
            return False

        try:
            docs = DocsHandler().get_docs(docs_id)
            DocsService().check_access(
                user, ReadDocsPagesOperationType.type, docs.workspace, docs
            )
        except (DocsDoesNotExist, PermissionException, FeatureDisabledException):
            return False

        return True

    def get_group_name(self, docs_id, **kwargs):
        return f"docs-{docs_id}"
