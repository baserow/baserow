import json

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

import pytest
from rest_framework.status import (
    HTTP_200_OK,
    HTTP_400_BAD_REQUEST,
    HTTP_401_UNAUTHORIZED,
    HTTP_404_NOT_FOUND,
)

from baserow.contrib.database.api.views.grid import utils as grid_view_utils
from baserow.contrib.database.rows.handler import RowHandler
from baserow.contrib.database.views.handler import ViewHandler


def _get_only_page(response):
    response_json = response.json()
    assert set(response_json.keys()) == {"pages"}
    assert len(response_json["pages"]) == 1
    return response_json["pages"][0]


def _get_page_by_parent(response_json, parent):
    for page in response_json["pages"]:
        if page["parent"] == parent:
            return page
    pytest.fail(f"Could not find group-by data page for parent {parent}")


@pytest.mark.django_db
def test_get_group_by_data_computes_per_group_aggregations(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    group_by = data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{amount.id}": 5})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 20})

    result = ViewHandler().get_group_by_data(
        model.objects.all(),
        [group_by],
        aggregations=[(amount, "sum")],
    )

    groups = {group["path"][f"field_{color.id}"]: group for group in result["groups"]}
    assert groups["Blue"]["aggregations"] == {f"field_{amount.id}": 5}
    assert groups["Green"]["aggregations"] == {f"field_{amount.id}": 30}


@pytest.mark.django_db
def test_get_group_by_data_empty_count_aggregation_on_array_field(data_fixture):
    # empty_count on a lookup-of-file field filters by an AnnotatedQ; its annotation
    # must be applied or Django can't resolve it as an aggregate filter (500).
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    related_table = data_fixture.create_database_table(user=user, database=database)
    related_primary = data_fixture.create_text_field(
        table=related_table, name="Name", primary=True
    )
    related_file = data_fixture.create_file_field(table=related_table, name="File")
    related_row = related_table.get_model().objects.create(
        **{f"field_{related_primary.id}": "r"}
    )

    table = data_fixture.create_database_table(user=user, database=database)
    color = data_fixture.create_text_field(table=table, name="Color")
    link = data_fixture.create_link_row_field(
        name="Link", table=table, link_row_table=related_table
    )
    lookup = data_fixture.create_lookup_field(
        table=table,
        through_field=link,
        target_field=related_file,
        through_field_name=link.name,
        target_field_name=related_file.name,
    )
    grid = data_fixture.create_grid_view(table=table)
    group_by = data_fixture.create_view_group_by(view=grid, field=color)

    RowHandler().create_row(
        user, table, {f"field_{color.id}": "Blue", f"field_{link.id}": [related_row.id]}
    )
    RowHandler().create_row(user, table, {f"field_{color.id}": "Blue"})

    result = ViewHandler().get_group_by_data(
        table.get_model().objects.all(),
        [group_by],
        aggregations=[(lookup, "empty_count")],
    )

    groups = {group["path"][f"field_{color.id}"]: group for group in result["groups"]}
    assert groups["Blue"]["aggregations"] == {f"field_{lookup.id}": 2}


@pytest.mark.django_db
def test_get_group_by_data_for_depth_computes_per_group_aggregations(data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    color_group = data_fixture.create_view_group_by(view=grid, field=color)
    size_group = data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{size.id}": "S",
            f"field_{amount.id}": 10,
        }
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{size.id}": "S",
            f"field_{amount.id}": 20,
        }
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{size.id}": "L",
            f"field_{amount.id}": 100,
        }
    )

    handler = ViewHandler()
    aggregations = [(amount, "sum")]

    top = handler.get_group_by_data_for_depth(
        model.objects.all(),
        [color_group, size_group],
        depth=0,
        aggregations=aggregations,
    )
    top_groups = {g["path"][f"field_{color.id}"]: g for g in top["groups"]}
    assert top_groups["Green"]["aggregations"] == {f"field_{amount.id}": 130}

    leaf = handler.get_group_by_data_for_depth(
        model.objects.all(),
        [color_group, size_group],
        depth=1,
        aggregations=aggregations,
    )
    leaf_groups = {g["path"][f"field_{size.id}"]: g for g in leaf["groups"]}
    assert leaf_groups["S"]["aggregations"] == {f"field_{amount.id}": 30}
    assert leaf_groups["L"]["aggregations"] == {f"field_{amount.id}": 100}


@pytest.mark.django_db
def test_group_by_data_endpoint_returns_per_group_aggregations(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"}
        },
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{amount.id}": 5})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 20})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    groups = {g["path"][f"field_{color.id}"]: g for g in page["groups"]}
    assert groups["Blue"]["aggregations"] == {f"field_{amount.id}": 5}
    assert groups["Green"]["aggregations"] == {f"field_{amount.id}": 30}


@pytest.mark.django_db
def test_group_by_data_omits_distribution_aggregation(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    label = data_fixture.create_text_field(table=table, name="Label")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"},
            label.id: {
                "aggregation_type": "distribution",
                "aggregation_raw_type": "distribution",
            },
        },
    )

    model = table.get_model()
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{amount.id}": 10,
            f"field_{label.id}": "a",
        }
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{amount.id}": 20,
            f"field_{label.id}": "b",
        }
    )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    group = page["groups"][0]
    # The distribution aggregation isn't a scalar, so it's omitted per group while
    # the scalar sum is still returned.
    assert group["aggregations"] == {f"field_{amount.id}": 30}


@pytest.mark.django_db
def test_group_by_data_computes_link_row_not_empty_count_aggregation(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    related_table = data_fixture.create_database_table(
        user=user, database=table.database
    )
    color = data_fixture.create_text_field(table=table, name="Color")
    link = data_fixture.create_link_row_field(
        table=table, link_row_table=related_table, name="Link"
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    ViewHandler().update_field_options(
        view=grid,
        field_options={
            link.id: {
                "aggregation_type": "not_empty_count",
                "aggregation_raw_type": "not_empty_count",
            }
        },
    )

    related_model = related_table.get_model()
    related_row = related_model.objects.create()
    model = table.get_model()
    linked = model.objects.create(**{f"field_{color.id}": "Green"})
    getattr(linked, f"field_{link.id}").set([related_row.id])
    model.objects.create(**{f"field_{color.id}": "Green"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    group = page["groups"][0]
    # 1 of the 2 "Green" rows has a linked relation (link-row uses the
    # AnnotatedAggregation path).
    assert group["aggregations"] == {f"field_{link.id}": 1}


@pytest.mark.django_db
def test_group_by_data_excludes_aggregations_for_hidden_fields(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    visible_amount = data_fixture.create_number_field(
        table=table, name="Visible", number_decimal_places=0
    )
    hidden_amount = data_fixture.create_number_field(
        table=table, name="Hidden", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    ViewHandler().update_field_options(
        view=grid,
        field_options={
            visible_amount.id: {
                "aggregation_type": "sum",
                "aggregation_raw_type": "sum",
            },
            hidden_amount.id: {
                "hidden": True,
                "aggregation_type": "sum",
                "aggregation_raw_type": "sum",
            },
        },
    )

    model = table.get_model()
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{visible_amount.id}": 10,
            f"field_{hidden_amount.id}": 99,
        }
    )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    # The hidden field's aggregation is not exposed, matching the grid footer.
    assert page["groups"][0]["aggregations"] == {f"field_{visible_amount.id}": 10}


@pytest.mark.django_db
def test_public_group_by_data_returns_per_group_aggregations(api_client, data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table, public=True)
    data_fixture.create_view_group_by(view=grid, field=color)

    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"}
        },
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 20})

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url)

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert page["groups"][0]["aggregations"] == {f"field_{amount.id}": 30}


@pytest.mark.django_db
def test_group_by_data_aggregations_respect_view_filters(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"}
        },
    )
    data_fixture.create_view_filter(
        view=grid, field=amount, type="higher_than", value="15"
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 20})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 30})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    group = page["groups"][0]
    # Only rows with amount > 15 are counted, matching row_count: 20 + 30 = 50.
    assert group["row_count"] == 2
    assert group["aggregations"] == {f"field_{amount.id}": 50}


@pytest.mark.django_db
def test_group_by_data_average_aggregation_returns_decimal(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=2
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {
                "aggregation_type": "average",
                "aggregation_raw_type": "average",
            }
        },
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 20})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 30})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert page["groups"][0]["aggregations"][f"field_{amount.id}"] == 20


@pytest.mark.django_db
def test_group_by_data_aggregations_only_skips_layout(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"}
        },
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 20})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"aggregations_only": "true"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    group = page["groups"][0]
    assert group["path"] == {f"field_{color.id}": "Green"}
    assert group["row_count"] == 2
    assert group["aggregations"] == {f"field_{amount.id}": 30}
    # The expensive window-function layout is skipped in lean mode.
    assert "sibling_index" not in group
    assert "row_offset" not in group


@pytest.mark.django_db
def test_group_by_data_aggregations_only_with_descendants(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_number_field(
        table=table, name="Size", number_decimal_places=0
    )
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)
    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"}
        },
    )

    model = table.get_model()
    model.objects.create(
        **{f"field_{color.id}": "Blue", f"field_{size.id}": 1, f"field_{amount.id}": 10}
    )
    model.objects.create(
        **{f"field_{color.id}": "Blue", f"field_{size.id}": 1, f"field_{amount.id}": 20}
    )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    # Lean mode skips the layout, so descendant fan-out must not rely on row_offset.
    response = api_client.get(
        url,
        {"aggregations_only": "true", "include_descendants": "true"},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    root_page = _get_page_by_parent(response.json(), {})
    assert root_page["groups"][0]["aggregations"] == {f"field_{amount.id}": 30}
    blue_page = _get_page_by_parent(response.json(), {f"field_{color.id}": "Blue"})
    assert blue_page["groups"][0]["aggregations"] == {f"field_{amount.id}": 30}


@pytest.mark.django_db
def test_group_by_data_include_totals_bundles_table_totals(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"}
        },
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Red", f"field_{amount.id}": 20})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"include_totals": "true"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    # The cached table-level total is bundled top-level so the frontend updates the
    # footer from the same request.
    assert response.json()["aggregations"] == {f"field_{amount.id}": 30}


@pytest.mark.django_db
def test_public_group_by_data_include_totals_bundles_table_totals(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table, public=True)
    data_fixture.create_view_group_by(view=grid, field=color)
    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"}
        },
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{amount.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Red", f"field_{amount.id}": 20})

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url, {"include_totals": "true"})

    assert response.status_code == HTTP_200_OK
    # The publicly shared grouped view must bundle the footer totals the same way the
    # private endpoint does, otherwise its footer aggregations stay empty.
    assert response.json()["aggregations"] == {f"field_{amount.id}": 30}


@pytest.mark.django_db
def test_group_by_data_parents_chain_aggregations_only_with_totals(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_number_field(
        table=table, name="Size", number_decimal_places=0
    )
    amount = data_fixture.create_number_field(
        table=table, name="Amount", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)
    ViewHandler().update_field_options(
        view=grid,
        field_options={
            amount.id: {"aggregation_type": "sum", "aggregation_raw_type": "sum"}
        },
    )

    model = table.get_model()
    model.objects.create(
        **{f"field_{color.id}": "Blue", f"field_{size.id}": 1, f"field_{amount.id}": 10}
    )
    model.objects.create(
        **{f"field_{color.id}": "Blue", f"field_{size.id}": 1, f"field_{amount.id}": 20}
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{size.id}": 5,
            f"field_{amount.id}": 100,
        }
    )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    # Mirror the frontend targeted refetch for a row changed in Blue > 1: the root page
    # (the Blue group) plus the Blue parent page (the size groups under Blue).
    # Green is a second parent at that depth, so the two could be loaded together.
    parents = [
        {"parent": {}, "offset": 0, "limit": 40},
        {"parent": {f"field_{color.id}": "Blue"}, "offset": 0, "limit": 40},
        {"parent": {f"field_{color.id}": "Green"}, "offset": 0, "limit": 40},
    ]
    with CaptureQueriesContext(connection) as captured:
        response = api_client.get(
            url,
            {
                "parents": json.dumps(parents),
                "aggregations_only": "true",
                "include_totals": "true",
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )

    assert response.status_code == HTTP_200_OK
    body = response.json()
    root_page = _get_page_by_parent(body, {})
    blue_group = next(
        group
        for group in root_page["groups"]
        if group["path"] == {f"field_{color.id}": "Blue"}
    )
    assert blue_group["row_count"] == 2
    assert blue_group["aggregations"] == {f"field_{amount.id}": 30}
    # Lean mode omits the window-function layout, and doesn't look up any position.
    assert len(body["pages"]) == 3
    for page in body["pages"]:
        for group in page["groups"]:
            assert "sibling_index" not in group
            assert "row_offset" not in group
    assert not [q for q in captured if "windowed_grouped_data" in q["sql"]]
    blue_page = _get_page_by_parent(body, {f"field_{color.id}": "Blue"})
    assert blue_page["groups"][0]["path"] == {
        f"field_{color.id}": "Blue",
        f"field_{size.id}": "1",
    }
    assert blue_page["groups"][0]["row_count"] == 2
    assert blue_page["groups"][0]["aggregations"] == {f"field_{amount.id}": 30}
    # Footer total bundled in the same request.
    assert body["aggregations"] == {f"field_{amount.id}": 130}


@pytest.mark.django_db
def test_returns_empty_group_by_data_when_view_has_no_group_by(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    grid = data_fixture.create_grid_view(table=table)
    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})

    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "pages": [
            {
                "parent": {},
                "groups": [],
                "offset": 0,
                "limit": 40,
                "group_count": 0,
            }
        ]
    }


@pytest.mark.django_db
def test_returns_empty_root_page_with_descendants_when_no_rows_match(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_filter(
        view=grid, field=color, type="equal", value="nomatch"
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"include_descendants": "true"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    # The empty root page must still be reported, otherwise the client cannot
    # tell a loaded-empty tree apart from an unloaded one (and would render no
    # add-row line).
    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert page["parent"] == {}
    assert page["groups"] == []
    assert page["group_count"] == 0


@pytest.mark.django_db
@pytest.mark.parametrize(
    "query_params",
    [
        {"include_descendants": "true"},
        {"depth": "0"},
        {},
    ],
)
def test_returns_empty_page_when_filter_compiles_to_empty_result_set(
    api_client, data_fixture, query_params
):
    # An unparseable `single_select_is_any_of` filter compiles to an always-false
    # WHERE; the eager .as_sql() must catch EmptyResultSet instead of 500ing.
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    single_select = data_fixture.create_single_select_field(table=table, name="Status")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=single_select)
    data_fixture.create_view_filter(
        view=grid, field=single_select, type="single_select_is_any_of", value="abc"
    )

    model = table.get_model()
    model.objects.create()

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, query_params, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert page["parent"] == {}
    assert page["groups"] == []
    assert page["group_count"] == 0


@pytest.mark.django_db
def test_group_by_data_adhoc_group_by_overrides_saved_group_bys(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": "Small"})
    model.objects.create(**{f"field_{color.id}": "Red", f"field_{size.id}": "Large"})
    model.objects.create(**{f"field_{color.id}": "Red", f"field_{size.id}": "Small"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"group_by": f"field_{size.id}"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert [group["path"] for group in page["groups"]] == [
        {f"field_{size.id}": "Large"},
        {f"field_{size.id}": "Small"},
    ]
    assert [group["row_count"] for group in page["groups"]] == [1, 2]


@pytest.mark.django_db
def test_group_by_data_adhoc_group_by_without_saved_group_bys(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green"})
    model.objects.create(**{f"field_{color.id}": "Red"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"group_by": f"-field_{color.id}"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert [group["path"][f"field_{color.id}"] for group in page["groups"]] == [
        "Red",
        "Green",
    ]


@pytest.mark.django_db
def test_group_by_data_adhoc_group_by_rejects_unknown_field(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"group_by": "field_999999"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_ORDER_BY_FIELD_NOT_FOUND"


@pytest.mark.django_db
def test_returns_paged_top_level_group_by_data(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue"})
    model.objects.create(**{f"field_{color.id}": "Green"})
    model.objects.create(**{f"field_{color.id}": "Green"})
    model.objects.create(**{f"field_{color.id}": "Red"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"offset": 1, "limit": 1}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "pages": [
            {
                "parent": {},
                "groups": [
                    {
                        "path": {f"field_{color.id}": "Green"},
                        "depth": 0,
                        "row_count": 2,
                        "sibling_index": 1,
                        "row_offset": 1,
                    }
                ],
                "offset": 1,
                "limit": 1,
                "group_count": 3,
            }
        ]
    }


@pytest.mark.django_db
def test_returns_nested_child_group_by_data_with_absolute_offsets(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_number_field(
        table=table, name="Size", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": 1})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": 20})
    model.objects.create(**{f"field_{color.id}": "Red", f"field_{size.id}": 10})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url,
        {
            "parents": json.dumps(
                [{"parent": {f"field_{color.id}": "Green"}, "offset": 0, "limit": 40}]
            )
        },
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "pages": [
            {
                "parent": {f"field_{color.id}": "Green"},
                "groups": [
                    {
                        "path": {
                            f"field_{color.id}": "Green",
                            f"field_{size.id}": "10",
                        },
                        "depth": 1,
                        "row_count": 2,
                        "sibling_index": 0,
                        "row_offset": 1,
                    },
                    {
                        "path": {
                            f"field_{color.id}": "Green",
                            f"field_{size.id}": "20",
                        },
                        "depth": 1,
                        "row_count": 1,
                        "sibling_index": 1,
                        "row_offset": 3,
                    },
                ],
                "offset": 0,
                "limit": 40,
                "group_count": 2,
            }
        ]
    }


@pytest.mark.django_db
def test_group_by_data_depth_page_returns_total_limited_groups_split_by_parent(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    for color_value, size_value in [
        ("Blue", "Large"),
        ("Blue", "Medium"),
        ("Blue", "Small"),
        ("Green", "Large"),
        ("Green", "Small"),
        ("Red", "Large"),
    ]:
        model.objects.create(
            **{f"field_{color.id}": color_value, f"field_{size.id}": size_value}
        )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url,
        {"depth": 1, "offset": 1, "limit": 4},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert sum(len(page["groups"]) for page in response_json["pages"]) == 4

    blue_page = _get_page_by_parent(response_json, {f"field_{color.id}": "Blue"})
    assert blue_page["offset"] == 1
    assert blue_page["limit"] == 2
    assert blue_page["group_count"] == 3
    assert [
        (
            group["path"][f"field_{size.id}"],
            group["sibling_index"],
            group["row_offset"],
        )
        for group in blue_page["groups"]
    ] == [("Medium", 1, 1), ("Small", 2, 2)]

    green_page = _get_page_by_parent(response_json, {f"field_{color.id}": "Green"})
    assert green_page["offset"] == 0
    assert green_page["limit"] == 2
    assert green_page["group_count"] == 2
    assert [
        (
            group["path"][f"field_{size.id}"],
            group["sibling_index"],
            group["row_offset"],
        )
        for group in green_page["groups"]
    ] == [("Large", 0, 3), ("Small", 1, 4)]

    assert not any(
        page["parent"] == {f"field_{color.id}": "Red"}
        for page in response_json["pages"]
    )


@pytest.mark.django_db
def test_returns_group_by_data_for_multiple_parent_pages(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_number_field(
        table=table, name="Size", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": 1})
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": 2})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": 10})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": 20})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": 20})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    parents = [
        {
            "parent": {f"field_{color.id}": "Blue"},
            "offset": 0,
            "limit": 10,
        },
        {
            "parent": {f"field_{color.id}": "Green"},
            "offset": 1,
            "limit": 1,
        },
    ]
    response = api_client.get(
        url,
        {"parents": json.dumps(parents)},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "pages": [
            {
                "parent": {f"field_{color.id}": "Blue"},
                "groups": [
                    {
                        "path": {
                            f"field_{color.id}": "Blue",
                            f"field_{size.id}": "1",
                        },
                        "depth": 1,
                        "row_count": 1,
                        "sibling_index": 0,
                        "row_offset": 0,
                    },
                    {
                        "path": {
                            f"field_{color.id}": "Blue",
                            f"field_{size.id}": "2",
                        },
                        "depth": 1,
                        "row_count": 1,
                        "sibling_index": 1,
                        "row_offset": 1,
                    },
                ],
                "offset": 0,
                "limit": 10,
                "group_count": 2,
            },
            {
                "parent": {f"field_{color.id}": "Green"},
                "groups": [
                    {
                        "path": {
                            f"field_{color.id}": "Green",
                            f"field_{size.id}": "20",
                        },
                        "depth": 1,
                        "row_count": 2,
                        "sibling_index": 1,
                        "row_offset": 3,
                    }
                ],
                "offset": 1,
                "limit": 1,
                "group_count": 2,
            },
        ]
    }


@pytest.mark.django_db
@pytest.mark.parametrize("include_descendants", [False, True])
def test_group_by_data_query_count_does_not_grow_with_parents(
    api_client, data_fixture, include_descendants
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    status = data_fixture.create_text_field(table=table, name="Status")
    grid = data_fixture.create_grid_view(table=table)
    for field in (color, size, status):
        data_fixture.create_view_group_by(view=grid, field=field)

    model = table.get_model()
    for color_value in ("Blue", "Green"):
        for size_value in ("Large", "Medium", "Small"):
            for status_value in ("Done", "Todo"):
                model.objects.create(
                    **{
                        color.db_column: color_value,
                        size.db_column: size_value,
                        status.db_column: status_value,
                    }
                )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})

    def fetch(parents):
        params = {
            "parents": json.dumps(
                [{"parent": parent, "offset": 0, "limit": 40} for parent in parents]
            )
        }
        if include_descendants:
            params["include_descendants"] = "true"
        with CaptureQueriesContext(connection) as captured:
            response = api_client.get(url, params, HTTP_AUTHORIZATION=f"JWT {token}")
        assert response.status_code == HTTP_200_OK
        window_queries = [
            query for query in captured if "windowed_grouped_data" in query["sql"]
        ]
        return response.json()["pages"], len(window_queries)

    # Not in tree order, because the pages must come back in the requested order.
    parents = [
        {color.db_column: color_value, size.db_column: size_value}
        for size_value in ("Small", "Large", "Medium")
        for color_value in ("Green", "Blue")
    ]
    single_results = [fetch([parent]) for parent in parents]
    pages, query_count = fetch(parents)

    # One query per level to locate the parents, and one for all their pages.
    assert [count for _, count in single_results] == [3] * len(parents)
    assert query_count == 3

    single_pages = [page for result, _ in single_results for page in result]
    if include_descendants:
        # The descent returns the pages in tree order.
        single_pages.sort(key=lambda page: page["groups"][0]["row_offset"])
        pages.sort(key=lambda page: page["groups"][0]["row_offset"])
    assert pages == single_pages
    assert sorted(
        group["row_offset"] for page in pages for group in page["groups"]
    ) == list(range(12))


@pytest.mark.django_db
def test_group_by_data_parents_mix_loaded_empty_and_threaded_pages(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    for color_value in ("Blue", "Green", None):
        for size_value in ("Large", "Small"):
            model.objects.create(
                **{color.db_column: color_value, size.db_column: size_value}
            )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    requests = [
        {"parent": {color.db_column: "Green"}, "offset": 1, "limit": 1},
        {"parent": {color.db_column: "Unknown"}, "offset": 0, "limit": 10},
        {"parent": {}, "offset": 0, "limit": 10},
        {"parent": {color.db_column: "Blue"}, "offset": 5, "limit": 10},
        {"parent": {color.db_column: None}, "offset": 0, "limit": 10},
        {
            "parent": {color.db_column: "Blue"},
            "offset": 0,
            "limit": 10,
            "parent_row_offset": 2,
        },
    ]

    def fetch(parent_requests):
        response = api_client.get(
            url,
            {"parents": json.dumps(parent_requests)},
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK
        return response.json()["pages"]

    pages = fetch(requests)

    assert pages == [fetch([request])[0] for request in requests]
    assert [
        [(group["sibling_index"], group["row_offset"]) for group in page["groups"]]
        for page in pages
    ] == [
        [(1, 5)],
        [],
        [(0, 0), (1, 2), (2, 4)],
        [],
        [(0, 0), (1, 1)],
        [(0, 2), (1, 3)],
    ]
    assert [page["group_count"] for page in pages] == [2, 0, 3, 2, 2, 2]

    # Every page uses the offset of its own request, batched (limit 1) or not.
    blue, green = {color.db_column: "Blue"}, {color.db_column: "Green"}
    pages = fetch(
        [
            {"parent": blue, "offset": 0, "limit": 1, "parent_row_offset": 10},
            {"parent": green, "offset": 0, "limit": 1, "parent_row_offset": 20},
            {"parent": blue, "offset": 0, "limit": 2, "parent_row_offset": 30},
            {"parent": blue, "offset": 1, "limit": 2, "parent_row_offset": 40},
        ]
    )
    assert [[group["row_offset"] for group in page["groups"]] for page in pages] == [
        [10],
        [20],
        [30, 31],
        [41],
    ]


@pytest.mark.django_db
def test_group_by_data_can_include_bounded_descendant_pages(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_number_field(
        table=table, name="Size", number_decimal_places=0
    )
    status = data_fixture.create_text_field(table=table, name="Status")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)
    data_fixture.create_view_group_by(view=grid, field=status)

    model = table.get_model()
    model.objects.create(
        **{
            f"field_{color.id}": "Blue",
            f"field_{size.id}": 1,
            f"field_{status.id}": "Todo",
        }
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Blue",
            f"field_{size.id}": 2,
            f"field_{status.id}": "Done",
        }
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{size.id}": 10,
            f"field_{status.id}": "Todo",
        }
    )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url,
        {"include_descendants": "true", "descendant_limit": 1},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert "truncated" not in response_json
    assert len(response_json["pages"]) == 5

    root_page = _get_page_by_parent(response_json, {})
    assert root_page["group_count"] == 2
    assert [group["path"][f"field_{color.id}"] for group in root_page["groups"]] == [
        "Blue",
        "Green",
    ]

    blue_page = _get_page_by_parent(response_json, {f"field_{color.id}": "Blue"})
    assert blue_page["group_count"] == 2
    assert [group["path"][f"field_{size.id}"] for group in blue_page["groups"]] == ["1"]

    blue_status_page = _get_page_by_parent(
        response_json,
        {f"field_{color.id}": "Blue", f"field_{size.id}": "1"},
    )
    assert [
        group["path"][f"field_{status.id}"] for group in blue_status_page["groups"]
    ] == ["Todo"]
    assert not any(
        page["parent"] == {f"field_{color.id}": "Blue", f"field_{size.id}": "2"}
        for page in response_json["pages"]
    )


@pytest.mark.django_db
def test_group_by_data_descendants_respect_row_budget(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    for size_value in ["Large", "Medium", "Small"]:
        model.objects.create(
            **{f"field_{color.id}": "Blue", f"field_{size.id}": size_value}
        )
    for size_value in ["Large", "Small"]:
        model.objects.create(
            **{f"field_{color.id}": "Green", f"field_{size.id}": size_value}
        )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    # `limit` is the leaf-row budget: the depth-first walk descends Blue to its
    # leaves, and the 2 leaf rows reach the budget before the Green branch is
    # fetched. `descendant_limit` defaults to `limit`, so Blue's page caps at 2.
    response = api_client.get(
        url,
        {"include_descendants": "true", "limit": 2},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    returned_group_count = sum(len(page["groups"]) for page in response_json["pages"])
    assert returned_group_count == 4
    assert response_json["truncated"] is True

    root_page = _get_page_by_parent(response_json, {})
    assert [group["path"][f"field_{color.id}"] for group in root_page["groups"]] == [
        "Blue",
        "Green",
    ]

    blue_page = _get_page_by_parent(response_json, {f"field_{color.id}": "Blue"})
    assert blue_page["group_count"] == 3
    assert [group["path"][f"field_{size.id}"] for group in blue_page["groups"]] == [
        "Large",
        "Medium",
    ]
    assert not any(
        page["parent"] == {f"field_{color.id}": "Green"}
        for page in response_json["pages"]
    )


@pytest.mark.django_db
def test_group_by_data_descendant_row_budget_widens_window_to_one_request(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    for size_value in ["Large", "Medium", "Small"]:
        model.objects.create(
            **{f"field_{color.id}": "Blue", f"field_{size.id}": size_value}
        )
    for size_value in ["Large", "Small"]:
        model.objects.create(
            **{f"field_{color.id}": "Green", f"field_{size.id}": size_value}
        )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})

    # Without a client budget the window defaults to limit=2, so the walk stops inside
    # Blue (Green starts at row 3) and Green is left as a placeholder.
    without_budget = api_client.get(
        url,
        {"include_descendants": "true", "limit": 2, "descendant_limit": 40},
        HTTP_AUTHORIZATION=f"JWT {token}",
    ).json()
    assert without_budget["truncated"] is True
    assert not any(
        page["parent"] == {f"field_{color.id}": "Green"}
        for page in without_budget["pages"]
    )

    # A client budget spanning every leaf row pulls the whole visible tree, Green
    # included, in this single request with nothing left truncated.
    with_budget = api_client.get(
        url,
        {
            "include_descendants": "true",
            "limit": 2,
            "descendant_limit": 40,
            "descendant_row_budget": 10,
        },
        HTTP_AUTHORIZATION=f"JWT {token}",
    ).json()
    assert with_budget.get("truncated", False) is False
    green_page = _get_page_by_parent(with_budget, {f"field_{color.id}": "Green"})
    assert [group["path"][f"field_{size.id}"] for group in green_page["groups"]] == [
        "Large",
        "Small",
    ]


@pytest.mark.django_db
def test_group_by_data_reuses_parent_offsets_for_descendant_pages(
    api_client, data_fixture, monkeypatch
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    status = data_fixture.create_text_field(table=table, name="Status")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)
    data_fixture.create_view_group_by(view=grid, field=status)

    model = table.get_model()
    model.objects.create(
        **{
            f"field_{color.id}": "Blue",
            f"field_{size.id}": "Large",
            f"field_{status.id}": "Done",
        }
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Blue",
            f"field_{size.id}": "Small",
            f"field_{status.id}": "Todo",
        }
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{size.id}": "Medium",
            f"field_{status.id}": "Todo",
        }
    )

    looked_up_paths = []
    original_lookup = ViewHandler.get_group_by_path_row_offsets

    def spy_lookup(self, base_queryset, view_group_bys, paths):
        looked_up_paths.extend(path.copy() for path in paths)
        return original_lookup(self, base_queryset, view_group_bys, paths)

    monkeypatch.setattr(ViewHandler, "get_group_by_path_row_offsets", spy_lookup)

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url,
        {"include_descendants": "true", "descendant_limit": 1},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert len(response.json()["pages"]) == 5
    assert looked_up_paths == [{}]


@pytest.mark.django_db
def test_group_by_data_descendant_loading_is_capped(
    api_client, data_fixture, monkeypatch
):
    monkeypatch.setattr(grid_view_utils, "GROUP_BY_DATA_DESCENDANT_MAX_PAGES", 2)

    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_number_field(
        table=table, name="Size", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": 1})
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": 2})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url,
        {"include_descendants": "true"},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert response_json["truncated"] is True
    assert len(response_json["pages"]) == 2


@pytest.mark.django_db
def test_group_by_data_includes_descendants_for_multiple_parent_pages(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_number_field(
        table=table, name="Size", number_decimal_places=0
    )
    status = data_fixture.create_text_field(table=table, name="Status")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)
    data_fixture.create_view_group_by(view=grid, field=status)

    model = table.get_model()
    model.objects.create(
        **{
            f"field_{color.id}": "Blue",
            f"field_{size.id}": 1,
            f"field_{status.id}": "Todo",
        }
    )
    model.objects.create(
        **{
            f"field_{color.id}": "Green",
            f"field_{size.id}": 2,
            f"field_{status.id}": "Done",
        }
    )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    parents = [
        {"parent": {f"field_{color.id}": "Blue"}, "offset": 0, "limit": 40},
        {"parent": {f"field_{color.id}": "Green"}, "offset": 0, "limit": 40},
    ]
    response = api_client.get(
        url,
        {"parents": json.dumps(parents), "include_descendants": "true"},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert _get_page_by_parent(response_json, {f"field_{color.id}": "Blue"})
    assert _get_page_by_parent(response_json, {f"field_{color.id}": "Green"})
    assert _get_page_by_parent(
        response_json,
        {f"field_{color.id}": "Blue", f"field_{size.id}": "1"},
    )
    assert _get_page_by_parent(
        response_json,
        {f"field_{color.id}": "Green", f"field_{size.id}": "2"},
    )


@pytest.mark.django_db
@pytest.mark.parametrize("field_type", ["multiple_select", "empty", "date"])
def test_group_by_data_parent_sent_in_another_form(
    api_client, data_fixture, field_type
):
    """
    A parent sent with its related ids in another order, with null for no related ids,
    or with seconds in its date-time, is the same group. It must return the same pages,
    and return them once.
    """

    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    if field_type != "date":
        parent_field = data_fixture.create_multiple_select_field(table=table)
        option_a, option_b = [
            data_fixture.create_select_option(field=parent_field, value=value, order=i)
            for i, value in enumerate("AB")
        ]
        first, second = [option_a.id], [option_a.id, option_b.id]
        other_form = [option_b.id, option_a.id]
        if field_type == "empty":
            second, other_form = [], None
    else:
        parent_field = data_fixture.create_date_field(
            table=table, date_include_time=True
        )
        first, second = "2026-01-01T09:00:00Z", "2026-01-01T10:00:00Z"
        other_form = "2026-01-01T10:00:30Z"
    size = data_fixture.create_text_field(table=table)
    status = data_fixture.create_text_field(table=table)
    grid = data_fixture.create_grid_view(table=table)
    # The empty group comes last when descending.
    order = "DESC" if field_type == "empty" else "ASC"
    data_fixture.create_view_group_by(view=grid, field=parent_field, order=order)
    for field in (size, status):
        data_fixture.create_view_group_by(view=grid, field=field)

    RowHandler().force_create_rows(
        user=user,
        table=table,
        rows_values=[
            {
                parent_field.db_column: parent_value,
                size.db_column: size_value,
                status.db_column: status_value,
            }
            for parent_value in (first, second)
            for size_value in ("Large", "Small")
            for status_value in ("Done", "Todo")
        ],
    )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})

    def fetch(*parent_values, include_descendants):
        parents = [
            {"parent": {parent_field.db_column: value}, "offset": 0, "limit": 40}
            for value in parent_values
        ]
        response = api_client.get(
            url,
            {
                "parents": json.dumps(parents),
                "include_descendants": str(include_descendants).lower(),
            },
            HTTP_AUTHORIZATION=f"JWT {token}",
        )
        assert response.status_code == HTTP_200_OK
        pages = response.json()["pages"]
        return pages, [
            [group["row_offset"] for group in page["groups"]] for page in pages
        ]

    pages, row_offsets = fetch(other_form, include_descendants=True)
    assert row_offsets == [[4, 6], [4, 5], [6, 7]]
    assert pages == fetch(second, include_descendants=True)[0]

    pages, row_offsets = fetch(first, other_form, second, include_descendants=False)
    assert row_offsets == [[0, 2], [4, 6]]
    assert pages == fetch(first, second, include_descendants=False)[0]


@pytest.mark.django_db
def test_group_by_data_respects_filters_search_and_order(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color, order="DESC")
    data_fixture.create_view_filter(
        view=grid, field=color, type="not_equal", value="Red"
    )

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green"})
    model.objects.create(**{f"field_{color.id}": "Greenish"})
    model.objects.create(**{f"field_{color.id}": "Red"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"search": "Green"}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    values = [group["path"][f"field_{color.id}"] for group in page["groups"]]
    assert values == ["Greenish", "Green"]


@pytest.mark.django_db
def test_group_by_data_can_order_single_select_groups(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    select = data_fixture.create_single_select_field(table=table, name="Status")
    option_b = data_fixture.create_select_option(field=select, value="B", order=1)
    option_a = data_fixture.create_select_option(field=select, value="A", order=2)
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=select)

    model = table.get_model()
    model.objects.create(**{f"field_{select.id}_id": option_b.id})
    model.objects.create(**{f"field_{select.id}_id": option_a.id})
    model.objects.create(**{f"field_{select.id}_id": option_a.id})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    page = _get_only_page(response)
    assert [group["path"][f"field_{select.id}"] for group in page["groups"]] == [
        option_a.id,
        option_b.id,
    ]
    assert [group["row_offset"] for group in page["groups"]] == [0, 2]
    assert page["group_count"] == 2
    assert "total_rows" not in response_json


@pytest.mark.django_db
def test_group_by_data_orders_when_order_keys_are_not_projected(
    api_client, data_fixture, monkeypatch
):
    # The window query normally orders by projected "order key" aliases. When an
    # ordering can't be projected into one (e.g. a plugin field type whose
    # get_order returns a non-OrderBy), the handler falls back to compiling the
    # raw ordering SQL and rewriting its table alias. Forcing the projection to a
    # no-op leaves the field's real Collate(...) ordering in place, which
    # exercises that fallback end to end.
    monkeypatch.setattr(
        ViewHandler,
        "_add_group_by_data_order_key_annotations",
        lambda self, queryset, order_by_args: (queryset, [], order_by_args),
    )

    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue"})
    model.objects.create(**{f"field_{color.id}": "Green"})
    model.objects.create(**{f"field_{color.id}": "Green"})
    model.objects.create(**{f"field_{color.id}": "Red"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert [group["path"][f"field_{color.id}"] for group in page["groups"]] == [
        "Blue",
        "Green",
        "Red",
    ]
    assert [group["sibling_index"] for group in page["groups"]] == [0, 1, 2]
    assert [group["row_offset"] for group in page["groups"]] == [0, 1, 3]
    assert [group["row_count"] for group in page["groups"]] == [1, 2, 1]
    assert page["group_count"] == 3


@pytest.mark.django_db
def test_group_by_data_has_no_global_truncation_cap(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    for index in range(45):
        model.objects.create(**{f"field_{color.id}": f"Value {index:02d}"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"offset": 40, "limit": 10}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    page = _get_only_page(response)
    assert page["group_count"] == 45
    assert "total_rows" not in response_json
    assert [group["sibling_index"] for group in page["groups"]] == [
        40,
        41,
        42,
        43,
        44,
    ]
    assert [group["row_offset"] for group in page["groups"]] == [
        40,
        41,
        42,
        43,
        44,
    ]


@pytest.mark.django_db
def test_group_by_data_empty_page_returns_group_count(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    for value in ["Blue", "Green", "Red"]:
        model.objects.create(**{f"field_{color.id}": value})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url, {"offset": 10, "limit": 5}, HTTP_AUTHORIZATION=f"JWT {token}"
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    page = _get_only_page(response)
    assert page["groups"] == []
    assert page["offset"] == 10
    assert page["limit"] == 5
    assert page["group_count"] == 3
    assert "total_rows" not in response_json


@pytest.mark.django_db
def test_group_by_data_includes_empty_value_group(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    # Two rows have no value for the grouped field, exercising the null group.
    model.objects.create(**{f"field_{color.id}": None})
    model.objects.create(**{f"field_{color.id}": None})
    model.objects.create(**{f"field_{color.id}": "Blue"})
    model.objects.create(**{f"field_{color.id}": "Green"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert page["group_count"] == 3
    # The null group sorts first in ascending order, taking row offset 0.
    assert page["groups"] == [
        {
            "path": {f"field_{color.id}": None},
            "depth": 0,
            "row_count": 2,
            "sibling_index": 0,
            "row_offset": 0,
        },
        {
            "path": {f"field_{color.id}": "Blue"},
            "depth": 0,
            "row_count": 1,
            "sibling_index": 1,
            "row_offset": 2,
        },
        {
            "path": {f"field_{color.id}": "Green"},
            "depth": 0,
            "row_count": 1,
            "sibling_index": 2,
            "row_offset": 3,
        },
    ]


@pytest.mark.django_db
def test_group_by_data_returns_children_for_empty_value_parent(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": None, f"field_{size.id}": "Large"})
    model.objects.create(**{f"field_{color.id}": None, f"field_{size.id}": "Large"})
    model.objects.create(**{f"field_{color.id}": None, f"field_{size.id}": "Small"})
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": "Small"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url,
        {
            "parents": json.dumps(
                [{"parent": {f"field_{color.id}": None}, "offset": 0, "limit": 40}]
            )
        },
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    assert response.json() == {
        "pages": [
            {
                "parent": {f"field_{color.id}": None},
                "groups": [
                    {
                        "path": {
                            f"field_{color.id}": None,
                            f"field_{size.id}": "Large",
                        },
                        "depth": 1,
                        "row_count": 2,
                        "sibling_index": 0,
                        "row_offset": 0,
                    },
                    {
                        "path": {
                            f"field_{color.id}": None,
                            f"field_{size.id}": "Small",
                        },
                        "depth": 1,
                        "row_count": 1,
                        "sibling_index": 1,
                        "row_offset": 2,
                    },
                ],
                "offset": 0,
                "limit": 40,
                "group_count": 2,
            }
        ]
    }


@pytest.mark.django_db
def test_group_by_data_clamps_limit_to_row_page_size_limit(
    api_client, data_fixture, settings
):
    settings.ROW_PAGE_SIZE_LIMIT = 2

    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    for value in ["Blue", "Green", "Orange", "Red"]:
        model.objects.create(**{f"field_{color.id}": value})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, {"limit": 1000}, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    # The over-large limit is clamped to ROW_PAGE_SIZE_LIMIT.
    assert page["limit"] == 2
    assert len(page["groups"]) == 2
    assert page["group_count"] == 4
    assert [group["path"][f"field_{color.id}"] for group in page["groups"]] == [
        "Blue",
        "Green",
    ]


@pytest.mark.django_db
def test_group_by_data_clamps_descendant_limit_to_row_page_size_limit(
    api_client, data_fixture, settings
):
    settings.ROW_PAGE_SIZE_LIMIT = 2

    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    for size_value in ["Large", "Medium", "Small"]:
        model.objects.create(
            **{f"field_{color.id}": "Blue", f"field_{size.id}": size_value}
        )

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(
        url,
        {"include_descendants": "true", "descendant_limit": 1000},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    blue_page = _get_page_by_parent(response_json, {f"field_{color.id}": "Blue"})
    # The over-large descendant_limit is clamped to ROW_PAGE_SIZE_LIMIT.
    assert blue_page["limit"] == 2
    assert blue_page["group_count"] == 3


@pytest.mark.django_db
def test_group_by_data_malformed_parents_degrades_to_empty_page(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue"})
    model.objects.create(**{f"field_{color.id}": "Green"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    # ``parents`` must be a JSON list; a JSON object degrades silently.
    response = api_client.get(
        url,
        {"parents": json.dumps({"parent": {}})},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert page["groups"] == []
    assert page["group_count"] == 0


def test_group_by_data_does_not_use_python_offset_summing_helper():
    assert not hasattr(ViewHandler, "_sum_group_by_row_counts")


@pytest.mark.django_db
def test_private_group_by_data_view_does_not_exist(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": 9999})

    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_404_NOT_FOUND


@pytest.mark.django_db
def test_public_group_by_data(api_client, data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table, public=True)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green"})
    model.objects.create(**{f"field_{color.id}": "Red"})
    model.objects.create(**{f"field_{color.id}": "Red"})

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url)

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert page["groups"] == [
        {
            "path": {f"field_{color.id}": "Green"},
            "depth": 0,
            "row_count": 1,
            "sibling_index": 0,
            "row_offset": 0,
        },
        {
            "path": {f"field_{color.id}": "Red"},
            "depth": 0,
            "row_count": 2,
            "sibling_index": 1,
            "row_offset": 1,
        },
    ]


@pytest.mark.django_db
def test_public_group_by_data_adhoc_group_by_overrides_saved_group_bys(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table, public=True)
    data_fixture.create_view_group_by(view=grid, field=color)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green", f"field_{size.id}": "Small"})
    model.objects.create(**{f"field_{color.id}": "Red", f"field_{size.id}": "Large"})
    model.objects.create(**{f"field_{color.id}": "Red", f"field_{size.id}": "Small"})

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url, {"group_by": f"field_{size.id}"})

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert [group["path"] for group in page["groups"]] == [
        {f"field_{size.id}": "Large"},
        {f"field_{size.id}": "Small"},
    ]
    assert [group["row_count"] for group in page["groups"]] == [1, 2]


@pytest.mark.django_db
def test_public_group_by_data_adhoc_group_by_without_saved_group_bys(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(table=table, public=True)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Green"})
    model.objects.create(**{f"field_{color.id}": "Red"})

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url, {"group_by": f"-field_{color.id}"})

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    assert [group["path"][f"field_{color.id}"] for group in page["groups"]] == [
        "Red",
        "Green",
    ]


@pytest.mark.django_db
def test_public_group_by_data_adhoc_group_by_rejects_hidden_field(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    hidden = data_fixture.create_text_field(table=table, name="Hidden")
    grid = data_fixture.create_grid_view(table=table, public=True)
    data_fixture.create_grid_view_field_option(grid, hidden, hidden=True)
    data_fixture.create_view_group_by(view=grid, field=color)

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url, {"group_by": f"field_{hidden.id}"})

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_ORDER_BY_FIELD_NOT_FOUND"


@pytest.mark.django_db
def test_public_group_by_data_adhoc_group_by_rejects_non_groupable_field(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    linked_table = data_fixture.create_database_table(user=user)
    linked_primary = data_fixture.create_text_field(
        table=linked_table, name="Name", primary=True
    )
    link = data_fixture.create_link_row_field(
        table=table, link_row_table=linked_table, name="Links"
    )
    lookup = data_fixture.create_lookup_field(
        table=table,
        through_field=link,
        target_field=linked_primary,
        through_field_name=link.name,
        target_field_name=linked_primary.name,
    )
    grid = data_fixture.create_grid_view(table=table, public=True)

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url, {"group_by": f"field_{lookup.id}"})

    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_VIEW_GROUP_BY_FIELD_NOT_SUPPORTED"


@pytest.mark.django_db
def test_public_group_by_data_supports_depth_pages(api_client, data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table, public=True)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    for color_value, size_value in [
        ("Blue", "Large"),
        ("Blue", "Small"),
        ("Green", "Large"),
    ]:
        model.objects.create(
            **{f"field_{color.id}": color_value, f"field_{size.id}": size_value}
        )

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url, {"depth": 1, "offset": 1, "limit": 2})

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    assert sum(len(page["groups"]) for page in response_json["pages"]) == 2

    blue_page = _get_page_by_parent(response_json, {f"field_{color.id}": "Blue"})
    assert blue_page["offset"] == 1
    assert blue_page["limit"] == 1
    assert blue_page["group_count"] == 2
    assert [group["path"][f"field_{size.id}"] for group in blue_page["groups"]] == [
        "Small"
    ]

    green_page = _get_page_by_parent(response_json, {f"field_{color.id}": "Green"})
    assert green_page["offset"] == 0
    assert green_page["limit"] == 1
    assert green_page["group_count"] == 1
    assert [group["path"][f"field_{size.id}"] for group in green_page["groups"]] == [
        "Large"
    ]


@pytest.mark.django_db
def test_public_group_by_data_can_include_bounded_descendant_pages(
    api_client, data_fixture
):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_number_field(
        table=table, name="Size", number_decimal_places=0
    )
    grid = data_fixture.create_grid_view(table=table, public=True)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": 1})
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": 2})

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(
        url, {"include_descendants": "true", "descendant_limit": 1}
    )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()
    blue_page = _get_page_by_parent(response_json, {f"field_{color.id}": "Blue"})
    assert blue_page["group_count"] == 2
    assert [group["path"][f"field_{size.id}"] for group in blue_page["groups"]] == ["1"]


@pytest.mark.django_db
def test_public_group_by_data_requires_public_auth_token(api_client, data_fixture):
    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    grid = data_fixture.create_grid_view(
        table=table, public=True, public_view_password="password"
    )
    data_fixture.create_view_group_by(view=grid, field=color)

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url)

    assert response.status_code == HTTP_401_UNAUTHORIZED
    assert response.json()["error"] == "ERROR_NO_AUTHORIZATION_TO_PUBLICLY_SHARED_VIEW"

    public_view_token = ViewHandler().encode_public_view_token(grid)
    response = api_client.get(
        url, HTTP_BASEROW_VIEW_AUTHORIZATION=f"JWT {public_view_token}"
    )

    assert response.status_code == HTTP_200_OK


@pytest.mark.django_db
def test_group_by_data_threaded_parent_row_offset_is_a_pure_speedup(
    api_client, data_fixture, monkeypatch
):
    """
    Passing ``parent_row_offset`` should only save work. It must return the same
    child groups and row offsets as the normal path, while skipping the extra
    lookup that recalculates where the parent group starts.
    """

    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    color = data_fixture.create_text_field(table=table, name="Color")
    size = data_fixture.create_text_field(table=table, name="Size")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=color)
    data_fixture.create_view_group_by(view=grid, field=size)

    model = table.get_model()
    # "Aaa" sorts before "Blue", so Blue's first row is not at absolute offset 0 and a
    # wrong/skipped offset would be observable.
    model.objects.create(**{f"field_{color.id}": "Aaa", f"field_{size.id}": "Small"})
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": "Large"})
    model.objects.create(**{f"field_{color.id}": "Blue", f"field_{size.id}": "Small"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    blue_parent = {f"field_{color.id}": "Blue"}

    # Discover Blue's true absolute row offset from the top-level request.
    top = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}").json()
    blue = next(
        group
        for group in top["pages"][0]["groups"]
        if group["path"][f"field_{color.id}"] == "Blue"
    )
    assert blue["row_offset"] == 1  # the single "Aaa" row precedes Blue

    looked_up_paths = []
    original_lookup = ViewHandler.get_group_by_path_row_offsets

    def spy_lookup(self, base_queryset, view_group_bys, paths):
        looked_up_paths.extend(path.copy() for path in paths)
        return original_lookup(self, base_queryset, view_group_bys, paths)

    monkeypatch.setattr(ViewHandler, "get_group_by_path_row_offsets", spy_lookup)

    # Recursive path: only the parent path is supplied, so the server recomputes the
    # parent's absolute offset.
    looked_up_paths.clear()
    without_hint = api_client.get(
        url,
        {"parents": json.dumps([{"parent": blue_parent, "offset": 0, "limit": 40}])},
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    recursive_lookups = [path for path in looked_up_paths if path]

    # Threaded path: the client passes the already-known parent_row_offset.
    looked_up_paths.clear()
    with_hint = api_client.get(
        url,
        {
            "parents": json.dumps(
                [
                    {
                        "parent": blue_parent,
                        "offset": 0,
                        "limit": 40,
                        "parent_row_offset": blue["row_offset"],
                    }
                ]
            )
        },
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    threaded_lookups = [path for path in looked_up_paths if path]

    assert without_hint.status_code == HTTP_200_OK
    assert with_hint.status_code == HTTP_200_OK

    # (a) Consistency: identical child groups, including the absolute row offsets.
    without_groups = without_hint.json()["pages"][0]["groups"]
    with_groups = with_hint.json()["pages"][0]["groups"]
    assert with_groups == without_groups
    assert [group["row_offset"] for group in with_groups] == [1, 2]

    # (b) Profile: the recursive offset lookup fires without the hint and is skipped
    # with it.
    assert len(recursive_lookups) >= 1
    assert threaded_lookups == []


@pytest.mark.django_db
def test_group_by_data_includes_multiple_collaborators_display_values(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(user=user, database=database)
    collaborator = data_fixture.create_user(
        workspace=database.workspace, first_name="Davide"
    )
    field = data_fixture.create_multiple_collaborators_field(table=table, name="People")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=field)

    model = table.get_model()
    getattr(model.objects.create(), field.db_column).set([collaborator.id])

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    group = _get_only_page(response)["groups"][0]
    assert group["path"][f"field_{field.id}"] == [collaborator.id]
    assert group["display"][f"field_{field.id}"] == [
        {"id": collaborator.id, "name": "Davide"}
    ]


@pytest.mark.django_db
def test_group_by_data_includes_link_row_display_values(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(user=user, database=database)
    linked_table = data_fixture.create_database_table(user=user, database=database)
    linked_primary = data_fixture.create_text_field(
        table=linked_table, name="Name", primary=True
    )
    field = data_fixture.create_link_row_field(
        table=table, link_row_table=linked_table, name="Links"
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=field)

    linked_model = linked_table.get_model()
    linked = linked_model.objects.create(**{f"field_{linked_primary.id}": "Row A"})

    model = table.get_model()
    getattr(model.objects.create(), field.db_column).set([linked.id])

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    group = _get_only_page(response)["groups"][0]
    assert group["path"][f"field_{field.id}"] == [linked.id]
    assert group["display"][f"field_{field.id}"] == [
        {"id": linked.id, "value": "Row A"}
    ]


@pytest.mark.django_db
def test_group_by_data_link_row_display_values_with_m2m_primary(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(user=user, database=database)
    linked_table = data_fixture.create_database_table(user=user, database=database)
    linked_primary = data_fixture.create_multiple_select_field(
        table=linked_table, name="Tags", primary=True
    )
    option = data_fixture.create_select_option(
        field=linked_primary, value="Red", color="red", order=0
    )
    field = data_fixture.create_link_row_field(
        table=table, link_row_table=linked_table, name="Links"
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=field)

    linked_model = linked_table.get_model()
    linked = linked_model.objects.create()
    getattr(linked, f"field_{linked_primary.id}").set([option.id])

    model = table.get_model()
    getattr(model.objects.create(), field.db_column).set([linked.id])

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    group = _get_only_page(response)["groups"][0]
    assert group["path"][f"field_{field.id}"] == [linked.id]
    assert group["display"][f"field_{field.id}"] == [{"id": linked.id, "value": "Red"}]


@pytest.mark.django_db
def test_group_by_data_batches_link_row_display_across_pages(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    database = data_fixture.create_database_application(user=user)
    table = data_fixture.create_database_table(user=user, database=database)
    linked_table = data_fixture.create_database_table(user=user, database=database)
    linked_primary = data_fixture.create_text_field(
        table=linked_table, name="Name", primary=True
    )
    category = data_fixture.create_text_field(table=table, name="Category")
    link = data_fixture.create_link_row_field(
        table=table, link_row_table=linked_table, name="Links"
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=category)
    data_fixture.create_view_group_by(view=grid, field=link)

    linked_model = linked_table.get_model()
    row_x = linked_model.objects.create(**{f"field_{linked_primary.id}": "X"})
    row_y = linked_model.objects.create(**{f"field_{linked_primary.id}": "Y"})

    model = table.get_model()
    first = model.objects.create(**{f"field_{category.id}": "A"})
    getattr(first, link.db_column).set([row_x.id])
    second = model.objects.create(**{f"field_{category.id}": "B"})
    getattr(second, link.db_column).set([row_y.id])

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    with CaptureQueriesContext(connection) as captured:
        response = api_client.get(
            url, {"include_descendants": "true"}, HTTP_AUTHORIZATION=f"JWT {token}"
        )

    assert response.status_code == HTTP_200_OK
    response_json = response.json()

    # The link display values are resolved correctly on each descendant page (the two
    # link groups live on separate pages, one per category).
    a_page = _get_page_by_parent(response_json, {f"field_{category.id}": "A"})
    assert a_page["groups"][0]["display"][f"field_{link.id}"] == [
        {"id": row_x.id, "value": "X"}
    ]
    b_page = _get_page_by_parent(response_json, {f"field_{category.id}": "B"})
    assert b_page["groups"][0]["display"][f"field_{link.id}"] == [
        {"id": row_y.id, "value": "Y"}
    ]

    # The reference display values are resolved in a single id__in query across all
    # pages, not once per page (the per-page N+1 the descent would otherwise cause).
    linked_db_table = f"database_table_{linked_table.id}"
    display_queries = [
        q
        for q in captured.captured_queries
        if f'"{linked_db_table}"."id" IN' in q["sql"]
    ]
    assert len(display_queries) == 1


@pytest.mark.django_db
def test_group_by_data_includes_single_select_display_values(api_client, data_fixture):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_single_select_field(table=table, name="Status")
    option = data_fixture.create_select_option(
        field=field, value="Open", color="blue", order=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=field)

    model = table.get_model()
    model.objects.create(**{f"field_{field.id}_id": option.id})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    group = _get_only_page(response)["groups"][0]
    assert group["path"][f"field_{field.id}"] == option.id
    assert group["display"][f"field_{field.id}"] == {
        "id": option.id,
        "value": "Open",
        "color": "blue",
    }


@pytest.mark.django_db
def test_group_by_data_includes_multiple_select_display_values(
    api_client, data_fixture
):
    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    field = data_fixture.create_multiple_select_field(table=table, name="Tags")
    option = data_fixture.create_select_option(
        field=field, value="Red", color="red", order=0
    )
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=field)

    model = table.get_model()
    getattr(model.objects.create(), field.db_column).set([option.id])

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    group = _get_only_page(response)["groups"][0]
    assert group["path"][f"field_{field.id}"] == [option.id]
    assert group["display"][f"field_{field.id}"] == [
        {"id": option.id, "value": "Red", "color": "red"}
    ]


@pytest.mark.django_db
def test_group_by_data_saved_group_bys_exclude_hidden_fields(api_client, data_fixture):
    """
    When hidden_field_ids is non-None (enterprise restricted view), saved
    group-bys on hidden fields must not appear in the group tree.
    """

    from unittest.mock import patch

    user, token = data_fixture.create_user_and_token()
    table = data_fixture.create_database_table(user=user)
    visible = data_fixture.create_text_field(table=table, name="Visible")
    hidden = data_fixture.create_text_field(table=table, name="Hidden")
    grid = data_fixture.create_grid_view(table=table)
    data_fixture.create_view_group_by(view=grid, field=visible)
    data_fixture.create_view_group_by(view=grid, field=hidden)

    model = table.get_model()
    model.objects.create(**{f"field_{visible.id}": "A", f"field_{hidden.id}": "secret"})

    url = reverse("api:database:views:grid:group-by-data", kwargs={"view_id": grid.id})
    with patch(
        "baserow.contrib.database.api.views.grid.views.get_hidden_field_ids_for_view_user",
        return_value={hidden.id},
    ):
        response = api_client.get(url, HTTP_AUTHORIZATION=f"JWT {token}")

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    group = page["groups"][0]
    assert f"field_{visible.id}" in group["path"]
    assert f"field_{hidden.id}" not in group["path"]


@pytest.mark.django_db
def test_public_group_by_data_saved_group_bys_exclude_hidden_fields(
    api_client, data_fixture
):
    """Public saved group-bys on hidden fields must not appear in the group tree."""

    user = data_fixture.create_user()
    table = data_fixture.create_database_table(user=user)
    visible = data_fixture.create_text_field(table=table, name="Visible")
    hidden = data_fixture.create_text_field(table=table, name="Hidden")
    grid = data_fixture.create_grid_view(table=table, public=True)
    data_fixture.create_view_group_by(view=grid, field=visible)
    data_fixture.create_view_group_by(view=grid, field=hidden)
    data_fixture.create_grid_view_field_option(grid, hidden, hidden=True)

    model = table.get_model()
    model.objects.create(**{f"field_{visible.id}": "A", f"field_{hidden.id}": "secret"})

    url = reverse(
        "api:database:views:grid:public-group-by-data", kwargs={"slug": grid.slug}
    )
    response = api_client.get(url)

    assert response.status_code == HTTP_200_OK
    page = _get_only_page(response)
    group = page["groups"][0]
    assert f"field_{visible.id}" in group["path"]
    assert f"field_{hidden.id}" not in group["path"]
