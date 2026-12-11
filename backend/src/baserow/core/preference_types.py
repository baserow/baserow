from rest_framework import serializers

from baserow.core.user.registries import (
    ChoiceUserPreferenceType,
    UserPreferenceType,
)


class AllWorkspacesSortByPreferenceType(ChoiceUserPreferenceType):
    """
    Sort order of the all workspaces page. Must stay in sync with the `SORT_BY_*`
    constants in `web-frontend/modules/core/utils/allWorkspaces.js`.
    """

    type = "all_workspaces_sort_by"
    choices = ["created", "last_viewed", "name_asc", "name_desc"]
    default = "last_viewed"


class AllWorkspacesViewModePreferenceType(ChoiceUserPreferenceType):
    type = "all_workspaces_view_mode"
    choices = ["expanded", "compact"]
    default = "expanded"


class RecentlyViewedViewModePreferenceType(ChoiceUserPreferenceType):
    type = "recently_viewed_view_mode"
    choices = ["table", "cards"]
    default = "table"


class WorkspaceRecentlyViewedViewModePreferenceType(ChoiceUserPreferenceType):
    """
    Same switch as `recently_viewed_view_mode`, remembered separately for the list
    on the workspace homepage.
    """

    type = "workspace_recently_viewed_view_mode"
    choices = ["table", "cards"]
    default = "table"


class WhatsNewSeenPreferenceType(UserPreferenceType):
    """
    The ids of the features on the What's new page the user has already seen. The
    features themselves ship with the web-frontend, which only keeps the ids that
    still exist, so the list stays small.
    """

    type = "whats_new_seen"
    default = []

    def get_serializer_field(self) -> serializers.Field:
        return serializers.ListField(
            child=serializers.CharField(max_length=64), max_length=200
        )
