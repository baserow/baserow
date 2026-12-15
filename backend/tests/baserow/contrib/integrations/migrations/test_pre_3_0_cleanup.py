from django.db import IntegrityError, transaction

import pytest


@pytest.mark.once_per_day_in_ci
def test_mapping_null_remains_disabled(migrator, data_fixture, teardown_table_metadata):
    """NULL mappings were excluded by enabled=True; do not activate them."""
    old = migrator.migrate(
        [("integrations", "0050_googlegmailsendemailservice_googleintegration")]
    )
    service = data_fixture.create_local_baserow_upsert_row_service()
    field = data_fixture.create_text_field()
    Mapping = old.apps.get_model("integrations", "LocalBaserowTableServiceFieldMapping")
    rows = [
        Mapping._base_manager.create(service_id=service.pk, field_id=field.pk, enabled=value)
        for value in (None, False, True)
    ]
    new = migrator.migrate([("integrations", "0051_enabled_not_null")])
    Mapping = new.apps.get_model("integrations", "LocalBaserowTableServiceFieldMapping")
    assert list(
        Mapping._base_manager.filter(pk__in=[r.pk for r in rows])
        .order_by("pk")
        .values_list("enabled", flat=True)
    ) == [False, False, True]
    with pytest.raises(IntegrityError), transaction.atomic():
        Mapping._base_manager.filter(pk=rows[0].pk).update(enabled=None)
