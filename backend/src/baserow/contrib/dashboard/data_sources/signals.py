from django.dispatch import Signal

from baserow.core.signals import ObservingSignal

dashboard_data_source_created = Signal()
dashboard_data_source_deleted = Signal()
dashboard_data_source_updated = Signal()

# Once per dispatch of a dashboard data source, refused and failed ones
# included, with the `data_source`, its `outcome`, `duration_ms` and whether it
# came from a public dashboard (`is_public`). Sent with `send_robust`: a
# receiver must not fail the dispatch, nor read what it returned or the
# filters it applied. Recorded as OpenTelemetry metrics only, never PostHog,
# because every widget of every open dashboard sends one.
dashboard_data_source_dispatched = ObservingSignal()
