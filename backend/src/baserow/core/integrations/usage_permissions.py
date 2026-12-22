from collections.abc import Iterable
from functools import partial

from baserow.core.cache import local_cache
from baserow.core.integrations.models import Integration, IntegrationUsagePermissions
from baserow.core.usage_permissions.handler import UsagePermissions


class IntegrationUsagePermissionsHandler(UsagePermissions):
    """Configure integration usage policy storage."""

    policy_model = IntegrationUsagePermissions

    @staticmethod
    def get_integrations(integration_ids: Iterable[int]) -> dict[int, Integration]:
        """Resolve current bindings and policies in bulk on the first cache miss.

        Only the input rows are shared across checks. The permission manager
        evaluates each actor using their current roles and delegate memberships.
        """
        from baserow.core.integrations.handler import IntegrationHandler

        ids = set(integration_ids)
        rows = None

        def load(integration_id):
            """Load the batch on the first miss and reuse it for later misses."""
            nonlocal rows
            if rows is None:
                rows = {
                    item.id: item
                    for item in IntegrationHandler().get_integrations(
                        base_queryset=Integration.objects_and_trash.filter(pk__in=ids)
                    )
                }
            return rows.get(integration_id)

        integrations = {}
        for integration_id in ids:
            integration = local_cache.get(
                Integration.usage_cache_key(integration_id),
                partial(load, integration_id),
            )
            if integration is not None:
                integrations[integration_id] = integration
        return integrations
