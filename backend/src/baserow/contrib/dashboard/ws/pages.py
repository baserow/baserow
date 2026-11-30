from baserow.contrib.dashboard.exceptions import DashboardDoesNotExist
from baserow.contrib.dashboard.handler import DashboardHandler
from baserow.contrib.dashboard.widgets.operations import ListWidgetsOperationType
from baserow.core.exceptions import PermissionException
from baserow.core.handler import CoreHandler
from baserow.ws.registries import PageType, parse_page_id


class DashboardPageType(PageType):
    type = "dashboard"
    parameters = ["dashboard_id"]

    def clean_parameters(self, dashboard_id=None, **kwargs):
        """
        :return: The dashboard id as an integer, or None when it is not valid.
        """

        dashboard_id = parse_page_id(dashboard_id)
        return None if dashboard_id is None else {"dashboard_id": dashboard_id}

    def can_add(self, user, web_socket_id, dashboard_id, **kwargs):
        """
        The user should only have access to this page if the dashboard
        exists and if they have access to it.
        """

        if not dashboard_id:
            return False

        try:
            dashboard = DashboardHandler().get_dashboard(dashboard_id)
            CoreHandler().check_permissions(
                user,
                ListWidgetsOperationType.type,
                workspace=dashboard.workspace,
                context=dashboard,
            )
        except (DashboardDoesNotExist, PermissionException):
            return False

        return True

    def get_group_name(self, dashboard_id, **kwargs):
        return f"dashboard-{dashboard_id}"

    def get_permission_channel_group_name(self, dashboard_id, **kwargs):
        return f"permissions-dashboard-{dashboard_id}"
