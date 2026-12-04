from django.db import models

from .managers import UsagePermissionsPolicyManager


class UsagePermissionsPolicy(models.Model):
    """Shared storage for explicit delegates; an absent policy means Everyone."""

    subjects = models.JSONField(default=list, db_default=[])
    objects = UsagePermissionsPolicyManager()

    class Meta:
        abstract = True
