from opentelemetry import metrics

from baserow.core.telemetry.dispatch import DURATION_BUCKETS_MS

meter = metrics.get_meter(__name__)

# No ids in any attribute: a builder or data source id per series would give the
# backend one series per data source.
builder_data_source_dispatch_counter = meter.create_counter(
    "baserow.builder.data_source.dispatch",
    unit="1",
    description="Builder data sources dispatched, by service type and outcome.",
)
builder_data_source_dispatch_duration = meter.create_histogram(
    "baserow.builder.data_source.dispatch.duration",
    unit="ms",
    description="How long dispatching a page's data sources took.",
    explicit_bucket_boundaries_advisory=DURATION_BUCKETS_MS,
)


def record_data_sources_dispatched(sender, outcomes, duration_ms, **kwargs):
    if not outcomes:
        return

    is_published = outcomes[0][0].page.builder.workspace_id is None
    for data_source, outcome in outcomes:
        service = data_source.service
        builder_data_source_dispatch_counter.add(
            1,
            {
                "service_type": service.get_type().type if service else "none",
                "outcome": str(outcome),
                "is_published": is_published,
            },
        )
    builder_data_source_dispatch_duration.record(
        duration_ms, {"is_published": is_published}
    )
