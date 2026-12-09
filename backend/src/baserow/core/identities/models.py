from django.conf import settings
from django.db import models

from baserow.core.usage_permissions.models import UsagePermissionsPolicy


class IdentityUsagePermissions(UsagePermissionsPolicy):
    """An identity's explicit delegates; an absent policy allows everyone."""

    owner_field_name = "identity"

    identity = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="identity_usage_permissions",
    )
