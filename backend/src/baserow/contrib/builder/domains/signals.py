from django.dispatch import Signal

from baserow.core.signals import ObservingSignal

domain_created = Signal()
domain_deleted = Signal()
domain_updated = Signal()
domains_reordered = Signal()

# Once per publish of a builder to a domain that passed its permission check,
# whether it succeeded or not, with `outcome`, `is_first_publish` and
# `duration_ms`. Sent with `send_robust`: a receiver must not fail the publish.
domain_published = ObservingSignal()
