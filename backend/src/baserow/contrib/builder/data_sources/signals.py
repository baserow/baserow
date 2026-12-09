from django.dispatch import Signal

from baserow.core.signals import ObservingSignal

data_source_created = Signal()
data_source_deleted = Signal()
data_source_updated = Signal()
data_source_moved = Signal()
data_source_orders_recalculated = Signal()

# Once per call to `DataSourceService.dispatch_data_sources`, which every page
# load makes, with `outcomes`, a list of `(data_source, outcome)` pairs, and the
# `duration_ms` of the whole call. Sent with `send_robust`: a receiver must not
# fail the dispatch, nor read what the data sources returned. Recorded as
# OpenTelemetry metrics only, never PostHog, because of its volume.
data_sources_dispatched = ObservingSignal()
