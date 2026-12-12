from baserow.core.integrations.models import IntegrationUsagePermissions
from baserow.core.usage_permissions.handler import UsagePermissions


class IntegrationUsagePermissionsHandler(UsagePermissions):
    """Configure integration usage policy storage."""

    policy_model = IntegrationUsagePermissions
