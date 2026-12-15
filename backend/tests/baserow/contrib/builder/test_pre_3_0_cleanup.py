from importlib import import_module

from django.db import IntegrityError, connection, transaction
from django.test.utils import CaptureQueriesContext

import pytest


@pytest.mark.once_per_day_in_ci
def test_styles_backfill_batches_resumes_and_enforces_not_null(migrator, monkeypatch):
    """Bound and resume backfills, enforce NOT NULL, and restore nullability on rollback."""
    from django.db.models.query import QuerySet

    old = migrator.migrate([("builder", "0084_google_gmail_send_email")])
    Field = old.apps.get_model("builder", "CollectionField")
    empty = Field.objects.bulk_create(
        [Field(order=i, type="text", styles=None) for i in range(2001)]
    )
    custom = Field.objects.create(order=3000, type="text", styles={"color": "red"})
    original_update = QuerySet.update
    batches = []
    failed = False

    def fail_second_batch(queryset, **kwargs):
        """Interrupt after one committed batch to verify resumable forward work."""
        nonlocal failed
        if queryset.model._meta.label_lower == "builder.collectionfield" and kwargs == {
            "styles": {}
        }:
            if batches and not failed:
                failed = True
                raise RuntimeError("Interrupted backfill")
            count = original_update(queryset, **kwargs)
            batches.append(count)
            return count
        return original_update(queryset, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(QuerySet, "update", fail_second_batch)
        with pytest.raises(RuntimeError, match="Interrupted backfill"):
            migrator.migrate([("builder", "0085_normalize_collection_styles")])
        assert Field.objects.filter(styles__isnull=True).count() == 1001
        new = migrator.migrate([("builder", "0085_normalize_collection_styles")])
    assert batches == [1000, 1000, 1]
    Field = new.apps.get_model("builder", "CollectionField")
    assert Field.objects.filter(pk__in=[f.pk for f in empty], styles={}).count() == 2001
    assert Field.objects.get(pk=custom.pk).styles == {"color": "red"}
    assert Field._meta.get_field("styles").null is False
    migration = import_module(
        "baserow.contrib.builder.migrations.0085_normalize_collection_styles"
    )
    with (
        connection.schema_editor(atomic=False) as editor,
        CaptureQueriesContext(connection) as queries,
    ):
        migration.normalize_nulls(new.apps, editor)
    assert sum(q["sql"].startswith("SELECT") for q in queries) == 1
    assert not any(q["sql"].startswith("UPDATE") for q in queries)
    with pytest.raises(IntegrityError), transaction.atomic():
        Field.objects.filter(pk=empty[0].pk).update(styles=None)
    reversed_state = migrator.migrate([("builder", "0084_google_gmail_send_email")])
    Field = reversed_state.apps.get_model("builder", "CollectionField")
    assert Field._meta.get_field("styles").null is True
    assert Field.objects.get(pk=empty[0].pk).styles == {}
    Field.objects.filter(pk=empty[0].pk).update(styles=None)
    assert Field.objects.get(pk=empty[0].pk).styles is None
    assert Field.objects.get(pk=custom.pk).styles == {"color": "red"}


@pytest.mark.django_db
@pytest.mark.parametrize("styles", [None, {}, {"color": "red"}])
def test_legacy_collection_styles_import(styles):
    """Legacy exports with NULL styles remain importable after ORM tightening."""
    from baserow.contrib.builder.elements.collection_field_types import (
        TextCollectionFieldType,
    )

    field = TextCollectionFieldType().create_instance_from_serialized(
        {"order": 1, "type": "text", "styles": styles}
    )
    field.save()
    field.refresh_from_db()
    assert field.styles == ({} if styles is None else styles)
