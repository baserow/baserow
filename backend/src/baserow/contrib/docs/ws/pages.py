from baserow.contrib.docs.exceptions import DocsDoesNotExist
from baserow.contrib.docs.handler import DocsHandler
from baserow.contrib.docs.operations import ReadDocsPagesOperationType
from baserow.contrib.docs.service import DocsService
from baserow.contrib.docs.ws.presence_focus_types import DocsPageFocusType
from baserow.core.exceptions import FeatureDisabledException, PermissionException
from baserow.ws.registries import PageType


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

    def get_permission_channel_group_name(self, docs_id, **kwargs):
        return f"permissions-docs-{docs_id}"

    def get_presence_space_name(self, docs_id, **kwargs):
        """
        Everyone with the docs open shares one presence space, like the edits
        they receive. The page each one is on is part of their focus, so moving
        to another page doesn't resubscribe.
        """

        return f"docs-{docs_id}"

    def filter_focus_for_recipient(self, page_parameters, focus, focus_type):
        # Everyone in the space can read every page of the docs.
        return focus is None or isinstance(focus_type, DocsPageFocusType)
