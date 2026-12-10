import json
from unittest.mock import patch

from django.db import connection
from django.urls import reverse

import pytest
from rest_framework.status import HTTP_200_OK, HTTP_400_BAD_REQUEST

from baserow.core.services.exceptions import (
    ServiceFilterPropertyDoesNotExist,
    ServiceSortPropertyDoesNotExist,
)
from baserow.core.services.utils import ServiceAdhocRefinements
from baserow.test_utils.pytest_conftest import FakeDispatchContext
from tests.baserow.contrib.integrations.postgresql.test_postgresql_query_service_type import (
    create_query_service,
    create_test_database_integration,
)

TABLE = "postgresql_query_refinements"

# The ids the refinements refer to the query's columns by, their place from 1.
ID, NAME, SCORE, ACTIVE, JOINED, SEEN_AT, PAYLOAD, RATIO = range(1, 9)
QUERY = f"SELECT id, name, score, active, joined, seen_at, payload, ratio FROM {TABLE}"


@pytest.fixture
def refinements_table():
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {TABLE}")
        cursor.execute(
            f"CREATE TABLE {TABLE} (id INTEGER PRIMARY KEY, name TEXT, "
            "score NUMERIC(6, 2), active BOOLEAN, joined DATE, "
            "seen_at TIMESTAMPTZ, payload JSONB, ratio DOUBLE PRECISION)"
        )
        cursor.execute(
            f"INSERT INTO {TABLE} VALUES "
            "(1, 'Ada Lovelace', 9.50, true, '2026-01-15', "
            "'2026-01-15 23:30:00+00', '{}', 2), "
            "(2, 'Bob', 7.25, false, '2026-02-01', '2026-02-02 08:00:00.5+00', '{}', "
            "3), "
            "(3, 'Cy_%', 8.00, NULL, NULL, NULL, NULL, 4.5), "
            "(4, NULL, 4.00, true, '2025-12-31', '2025-12-31 12:00:00+00', NULL, 6)"
        )
    yield TABLE
    with connection.cursor() as cursor:
        cursor.execute(f"DROP TABLE IF EXISTS {TABLE}")


@pytest.fixture
def service(data_fixture, refinements_table):
    return create_query_service(data_fixture, QUERY, returns_list=True)


def dispatch(service, **kwargs):
    context = FakeDispatchContext(**kwargs)
    with patch.object(context, "validate_filter_search_sort_fields"):
        return service.get_type().dispatch(service, context).data


def ids(service, **kwargs):
    return [row["id"] for row in dispatch(service, **kwargs)["results"]]


def filters(*items, filter_type="AND", groups=None):
    return json.dumps(
        {
            "filter_type": filter_type,
            "filters": [
                {"field": field, "type": type_name, "value": value}
                for field, type_name, value in items
            ],
            "groups": groups or [],
        }
    )


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_schema_describes_each_column_as_a_field(service):
    properties = service.get_type().generate_schema(service)["items"]["properties"]

    assert properties["name"]["metadata"] == {
        "id": NAME,
        "name": "name",
        "type": "text",
        "primary": False,
        "read_only": True,
    }
    assert properties["score"]["metadata"]["type"] == "number"
    assert properties["score"]["metadata"]["number_decimal_places"] == 2
    assert properties["id"]["metadata"]["number_decimal_places"] == 0
    assert properties["active"]["metadata"]["type"] == "boolean"
    assert properties["joined"]["metadata"]["date_include_time"] is False
    assert properties["seen_at"]["metadata"]["date_include_time"] is True
    for name in ["id", "name", "score", "active", "joined", "seen_at"]:
        assert properties[name]["filterable"] is True
        assert properties[name]["sortable"] is True
    assert [name for name in properties if properties[name]["searchable"]] == [
        "id",
        "name",
        "score",
        "ratio",
    ]
    assert properties["payload"]["filterable"] is False
    assert properties["payload"]["sortable"] is False
    assert properties["payload"]["searchable"] is False
    assert "metadata" not in properties["payload"]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_refines_columns_named_like_placeholders(
    data_fixture, refinements_table
):
    service = create_query_service(
        data_fixture,
        f'SELECT id, name AS "label %(adhoc_0)s" FROM {TABLE}',
        returns_list=True,
    )

    assert ids(service, filters=filters((2, "equal", "Bob"))) == [2]
    assert ids(service, filters=filters((2, "equal", 'Bob" OR true --'))) == []
    assert ids(service, sortings="-field_2") == [3, 2, 1, 4]
    assert ids(
        service, search_query="ada", searchable_fields=["label %(adhoc_0)s"]
    ) == [1]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_single_row_schema_has_no_refinements(
    data_fixture, refinements_table
):
    service = create_query_service(data_fixture, QUERY)

    properties = service.get_type().generate_schema(service)["properties"]

    assert "filterable" not in properties["name"]
    assert "metadata" not in properties["name"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "field,filter_type,value,expected",
    [
        (NAME, "equal", "Bob", [2]),
        (NAME, "equal", "", [1, 2, 3, 4]),
        (NAME, "not_equal", "Bob", [1, 3, 4]),
        (NAME, "contains", "LOVE", [1]),
        (NAME, "contains", "_%", [3]),
        (NAME, "contains_not", "o", [3, 4]),
        (NAME, "contains_word", "ada", [1]),
        (NAME, "contains_word", "Lov", []),
        (NAME, "doesnt_contain_word", "Ada", [2, 3, 4]),
        (NAME, "starts_with", "bo", [2]),
        (NAME, "length_is_lower_than", "4", [2]),
        (NAME, "length_is_lower_than", "x", []),
        (NAME, "empty", "", [4]),
        (NAME, "not_empty", "", [1, 2, 3]),
        (SCORE, "equal", "8", [3]),
        (SCORE, "equal", "eight", []),
        (SCORE, "not_equal", "eight", [1, 2, 3, 4]),
        (SCORE, "higher_than", "7.25", [1, 3]),
        (SCORE, "higher_than_or_equal", "7.25", [1, 2, 3]),
        (SCORE, "lower_than", "7.25", [4]),
        (SCORE, "lower_than_or_equal", "7.25", [2, 4]),
        (SCORE, "contains", ".5", [1]),
        (SCORE, "starts_with", "9", [1]),
        (SCORE, "is_even_and_whole", "", [3, 4]),
        (RATIO, "is_even_and_whole", "", [1, 4]),
        (ACTIVE, "boolean", "1", [1, 4]),
        (ACTIVE, "boolean", "0", [2, 3]),
        (ACTIVE, "empty", "", [3]),
        (JOINED, "date_is", "UTC?2026-01-15?exact_date", [1]),
        (JOINED, "date_is", "UTC??exact_date", [1, 2, 3, 4]),
        (JOINED, "date_is", "UTC?not a date?exact_date", []),
        (JOINED, "date_is_within", "UTC?9999-12-31?exact_date", []),
        (JOINED, "date_is_not", "UTC?2026-01-15?exact_date", [2, 3, 4]),
        (JOINED, "date_is_before", "UTC?2026-01-15?exact_date", [4]),
        (JOINED, "date_is_on_or_before", "UTC?2026-01-15?exact_date", [1, 4]),
        (JOINED, "date_is_after", "UTC?2026-01-15?exact_date", [2]),
        (JOINED, "date_is_on_or_after", "UTC?2026-01-15?exact_date", [1, 2]),
        (JOINED, "date_equals_day_of_month", "UTC?15", [1]),
        (JOINED, "contains", "2026-02", [2]),
        (JOINED, "empty", "", [3]),
        (SEEN_AT, "date_is", "UTC?2026-01-15?exact_date", [1]),
        (SEEN_AT, "date_is", "Europe/Paris?2026-01-16?exact_date", [1]),
        (SEEN_AT, "date_is_before", "UTC?2026-01-15?exact_date", [4]),
        (SEEN_AT, "date_equals_day_of_month", "UTC?2", [2]),
        (SEEN_AT, "date_is", "UTC?9999-12-31T23:00?exact_date", []),
        (SEEN_AT, "contains", "2026-01-15T23:30:00+00:00", [1]),
        (SEEN_AT, "contains", "T08:00:00.500000+", [2]),
        (SEEN_AT, "contains", "2026-01-15 23", []),
        (SEEN_AT, "contains_not", "2026-01-15T", [2, 3, 4]),
    ],
)
def test_postgresql_query_filters_like_a_baserow_table(
    service, field, filter_type, value, expected
):
    assert ids(service, filters=filters((field, filter_type, value))) == expected


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_filters_in_groups(service):
    grouped = filters(
        (NAME, "equal", "Bob"),
        filter_type="OR",
        groups=[
            {
                "filter_type": "AND",
                "filters": [
                    {"field": SCORE, "type": "higher_than", "value": "9"},
                    {"field": ACTIVE, "type": "boolean", "value": "1"},
                ],
            }
        ],
    )

    assert ids(service, filters=grouped) == [1, 2]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_filter_value_is_never_sql(service):
    value = f"'; DROP TABLE {TABLE}; --"

    assert ids(service, filters=filters((NAME, "equal", value))) == []
    assert ids(service) == [1, 2, 3, 4]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "refinement",
    [
        filters((PAYLOAD, "equal", "{}")),
        filters((99, "equal", "Bob")),
        filters((NAME, "higher_than", "1")),
        "not json",
        "[]",
    ],
)
def test_postgresql_query_refuses_a_filter_it_cant_apply(service, refinement):
    with pytest.raises(ServiceFilterPropertyDoesNotExist):
        dispatch(service, filters=refinement)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "sortings,expected",
    [
        (f"-field_{SCORE}", [1, 3, 2, 4]),
        (f"field_{NAME}", [4, 1, 2, 3]),
        (f"-field_{NAME}", [3, 2, 1, 4]),
        (f"field_{ACTIVE},-field_{SCORE}", [3, 2, 1, 4]),
    ],
)
def test_postgresql_query_sorts(service, sortings, expected):
    assert ids(service, sortings=sortings) == expected


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("sortings", [f"field_{PAYLOAD}", "field_99", "name"])
def test_postgresql_query_refuses_a_sort_it_cant_apply(service, sortings):
    with pytest.raises(ServiceSortPropertyDoesNotExist):
        dispatch(service, sortings=sortings)


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_searches_the_searchable_columns(service):
    assert ids(service, search_query="BO", searchable_fields=["name"]) == [2]
    assert ids(service, search_query="9.5", searchable_fields=["score"]) == [1]
    assert ids(service, search_query="%", searchable_fields=["name"]) == [3]
    # The search only looks in the columns the element allows.
    assert ids(service, search_query="Bob", searchable_fields=["score"]) == []
    assert ids(service, search_query="Bob", searchable_fields=[]) == []
    assert ids(service, search_query="B\x00ob", searchable_fields=["name"]) == [2]
    assert ids(service, search_query="\x00", searchable_fields=["name"]) == [
        1,
        2,
        3,
        4,
    ]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_checks_the_element_allows_each_refinement(service):
    context = FakeDispatchContext(
        filters=filters((NAME, "equal", "Bob"), (NAME, "contains", "o")),
        sortings=f"-field_{SCORE}",
    )

    with patch.object(context, "validate_filter_search_sort_fields") as validate:
        service.get_type().dispatch(service, context)

    validate.assert_any_call(["name"], ServiceAdhocRefinements.FILTER)
    validate.assert_any_call(["score"], ServiceAdhocRefinements.SORT)


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_refinements_only_apply_to_the_requested_service(service):
    context = FakeDispatchContext(
        filters=filters((NAME, "equal", "Bob")), sortings=f"-field_{SCORE}"
    )

    with patch.object(context, "is_adhoc_refinable", return_value=False):
        data = service.get_type().dispatch(service, context).data

    assert [row["id"] for row in data["results"]] == [1, 2, 3, 4]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_refined_rows_keep_their_position(
    data_fixture, refinements_table
):
    service = create_query_service(
        data_fixture, f"SELECT name FROM {TABLE} ORDER BY id", returns_list=True
    )

    data = dispatch(service, sortings="-field_1", filters=filters((1, "not_empty", "")))

    assert data["results"] == [
        {"name": "Cy_%", "_id": 2},
        {"name": "Bob", "_id": 1},
        {"name": "Ada Lovelace", "_id": 0},
    ]
    # The position finds the same row again.
    context = FakeDispatchContext(only_record_id=2)
    with patch.object(context, "is_adhoc_refinable", return_value=True):
        found = service.get_type().dispatch(service, context).data
    assert found["results"] == [{"name": "Cy_%", "_id": 2}]


@pytest.mark.django_db(transaction=True)
def test_postgresql_query_refined_rows_are_paged(service):
    first = dispatch(service, count=2, sortings=f"-field_{ID}")
    assert [row["id"] for row in first["results"]] == [4, 3]
    assert first["has_next_page"] is True


@pytest.mark.django_db(transaction=True)
def test_dispatch_postgresql_table_with_adhoc_refinements(
    api_client, data_fixture, refinements_table
):
    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    page = data_fixture.create_builder_page(builder=builder)
    integration = create_test_database_integration(
        data_fixture, user=user, application=builder
    )
    service = create_query_service(
        data_fixture, QUERY, returns_list=True, integration=integration
    )
    data_source = data_fixture.create_builder_data_source(page=page, service=service)
    element = data_fixture.create_builder_table_element(
        page=page, data_source=data_source
    )
    element.property_options.create(
        schema_property="name", filterable=True, searchable=True
    )
    element.property_options.create(schema_property="score", sortable=True)
    url = reverse(
        "api:builder:data_source:dispatch", kwargs={"data_source_id": data_source.id}
    )
    body = {"metadata": {"data_source": {"element": element.id}}}

    response = api_client.post(
        f"{url}?filters={filters((NAME, 'contains', 'o'))}&order_by=field_{SCORE}",
        body,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    assert [row["name"] for row in response.json()["results"]] == [
        "Bob",
        "Ada Lovelace",
    ]

    response = api_client.post(
        f"{url}?search_query=ada",
        body,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_200_OK, response.json()
    assert [row["name"] for row in response.json()["results"]] == ["Ada Lovelace"]

    response = api_client.post(
        f"{url}?filters={filters((SCORE, 'equal', '8'))}",
        body,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_DATA_SOURCE_REFINEMENT_FORBIDDEN"

    response = api_client.post(
        f"{url}?order_by=-field_{NAME}",
        body,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_DATA_SOURCE_REFINEMENT_FORBIDDEN"

    response = api_client.post(
        f"{url}?filters={filters((PAYLOAD, 'equal', '1'))}",
        body,
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )
    assert response.status_code == HTTP_400_BAD_REQUEST
    assert response.json()["error"] == "ERROR_SERVICE_FILTER_PROPERTY_DOES_NOT_EXIST"


@pytest.mark.django_db(transaction=True)
def test_dispatch_page_postgresql_table_without_an_element(
    api_client, data_fixture, refinements_table
):
    user, token = data_fixture.create_user_and_token()
    builder = data_fixture.create_builder_application(user=user)
    page = data_fixture.create_builder_page(builder=builder)
    integration = create_test_database_integration(
        data_fixture, user=user, application=builder
    )
    service = create_query_service(
        data_fixture, QUERY, returns_list=True, integration=integration
    )
    data_source = data_fixture.create_builder_data_source(page=page, service=service)
    element = data_fixture.create_builder_table_element(
        page=page, data_source=data_source
    )
    element.property_options.create(
        schema_property="name", filterable=True, sortable=True, searchable=True
    )
    url = reverse("api:builder:data_source:dispatch-all", kwargs={"page_id": page.id})

    response = api_client.post(
        url,
        {"metadata": {"data_source": None}},
        format="json",
        HTTP_AUTHORIZATION=f"JWT {token}",
    )

    assert response.status_code == HTTP_200_OK, response.json()
    assert len(response.json()[str(data_source.id)]["results"]) == 4
