from typing import TYPE_CHECKING

from django.db import models

from baserow.core.cache import local_cache
from baserow.core.usage_permissions.types import UsagePolicy

if TYPE_CHECKING:
    from django.db.models import Model, OneToOneField


class UsagePermissionsPolicyManager(models.Manager):
    @property
    def owner_field(self) -> "OneToOneField":
        """Return the configured relation connecting a policy to its owner."""
        return self.model._meta.get_field(self.model.owner_field_name)

    def cache_key(self, owner_id: int) -> str:
        """Keep policy data separate from owner instances and ORM relation caches."""
        return f"usage_policy_{self.model._meta.label_lower}_{owner_id}"

    def get_for(self, owner: "Model", *, with_cache: bool = False) -> UsagePolicy:
        """Read the owner's policy, including prefetched or absent configurations."""
        if with_cache:
            return local_cache.get(
                self.cache_key(owner.pk),
                lambda: (
                    self.filter(**{self.owner_field.attname: owner.pk})
                    .values_list("subjects", flat=True)
                    .first()
                    or None
                ),
            )
        policy = getattr(owner, self.owner_field.remote_field.get_accessor_name(), None)
        return (policy.subjects or None) if policy is not None else None

    def set_for(self, owner: "Model", subjects: UsagePolicy) -> None:
        """Store explicit delegates or restore Everyone, invalidating cached reads.

        :param owner: The object referenced by this model's owner field.
        :param subjects: Delegate references; None or an empty list removes the
            policy row and restores unrestricted usage.
        """
        local_cache.delete(self.cache_key(owner.pk))
        owner.__dict__.pop("usage_permissions_for_response", None)
        lookup = {self.owner_field.name: owner}
        if not subjects:
            self.filter(**lookup).delete()
        else:
            self.update_or_create(**lookup, defaults={"subjects": subjects})
        owner._state.fields_cache.pop(
            self.owner_field.remote_field.get_accessor_name(), None
        )
