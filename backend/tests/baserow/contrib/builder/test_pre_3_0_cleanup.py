from django.db import IntegrityError, transaction

import pytest


@pytest.mark.once_per_day_in_ci
def test_styles_backfill_preserves_overrides_and_rejects_null(migrator):
    """Direct upgrades normalize NULL while retaining existing field styles."""
    old = migrator.migrate([("builder", "0083_durationinputelement")])
    Field = old.apps.get_model("builder", "CollectionField")
    empty = Field.objects.create(order=1, type="text", styles=None)
    custom = Field.objects.create(order=2, type="text", styles={"color": "red"})
    new = migrator.migrate([("builder", "0084_styles_not_null")])
    Field = new.apps.get_model("builder", "CollectionField")
    assert Field.objects.get(pk=empty.pk).styles == {}
    assert Field.objects.get(pk=custom.pk).styles == {"color": "red"}
    with pytest.raises(IntegrityError), transaction.atomic():
        Field.objects.filter(pk=empty.pk).update(styles=None)


@pytest.mark.django_db
@pytest.mark.parametrize("styles", [None, {}, {"color": "red"}])
def test_legacy_collection_styles_import(styles):
    """Legacy exports with NULL styles remain importable after the constraint."""
    from baserow.contrib.builder.elements.collection_field_types import (
        TextCollectionFieldType,
    )

    field = TextCollectionFieldType().create_instance_from_serialized(
        {"order": 1, "type": "text", "styles": styles}
    )
    field.save()
    field.refresh_from_db()
    assert field.styles == ({} if styles is None else styles)
