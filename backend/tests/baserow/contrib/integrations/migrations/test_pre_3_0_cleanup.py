from django.db import IntegrityError, transaction

import pytest


@pytest.mark.once_per_day_in_ci
def test_mapping_null_remains_disabled(migrator, data_fixture, teardown_table_metadata):
    """Disable NULL mappings, keep configured ones, and enforce NOT NULL."""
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
    null_rows = Mapping._base_manager.bulk_create([
        Mapping(service_id=service.pk, field_id=field.pk, enabled=None)
        for _ in range(1001)
    ])
    new = migrator.migrate([("integrations", "0051_normalize_mapping_enabled")])
    Mapping = new.apps.get_model("integrations", "LocalBaserowTableServiceFieldMapping")
    assert list(
        Mapping._base_manager.filter(pk__in=[r.pk for r in rows])
        .order_by("pk")
        .values_list("enabled", flat=True)
    ) == [False, False, True]
    assert Mapping._base_manager.filter(pk__in=[r.pk for r in null_rows], enabled=False).count() == 1001
    assert Mapping._meta.get_field("enabled").null is False
    with pytest.raises(IntegrityError), transaction.atomic():
        Mapping._base_manager.filter(pk=rows[0].pk).update(enabled=None)
    reversed_state = migrator.migrate(
        [("integrations", "0050_googlegmailsendemailservice_googleintegration")]
    )
    Mapping = reversed_state.apps.get_model("integrations", "LocalBaserowTableServiceFieldMapping")
    assert Mapping._meta.get_field("enabled").null is True
    assert Mapping._base_manager.get(pk=rows[0].pk).enabled is False
    Mapping._base_manager.filter(pk=rows[0].pk).update(enabled=None)
    assert Mapping._base_manager.get(pk=rows[0].pk).enabled is None
