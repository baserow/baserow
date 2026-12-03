from typing import TYPE_CHECKING

from django.db import models

from baserow.core.usage_permissions.types import UsagePolicy

if TYPE_CHECKING:
    from django.db.models import Model, OneToOneField


class UsagePermissionsPolicyManager(models.Manager):
    @property
    def owner_field(self) -> "OneToOneField":
        """Return the configured relation connecting a policy to its owner."""
        return self.model._meta.get_field(self.model.owner_field_name)

    def get_for(self, owner: "Model") -> UsagePolicy:
        """Read the owner's policy, including prefetched or absent configurations."""
        policy = getattr(owner, self.owner_field.remote_field.get_accessor_name(), None)
        return (policy.subjects or None) if policy is not None else None

    def set_for(self, owner: "Model", subjects: UsagePolicy) -> None:
        """Store explicit delegates or restore Everyone, invalidating cached reads.

        :param owner: The object referenced by this model's owner field.
        :param subjects: Delegate references; None or an empty list removes the
            policy row and restores unrestricted usage.
        """
        lookup = {self.owner_field.name: owner}
        if not subjects:
            self.filter(**lookup).delete()
        else:
            self.update_or_create(**lookup, defaults={"subjects": subjects})
        owner._state.fields_cache.pop(
            self.owner_field.remote_field.get_accessor_name(), None
        )
