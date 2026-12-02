import pytest

from baserow.test_utils.helpers import AnyStr
from baserow.test_utils.pytest_conftest import FakeDispatchContext


@pytest.mark.django_db
def test_core_iterator_service_type_dispatch_data_simple_value(data_fixture):
    service = data_fixture.create_core_iterator_service(source="get('test')")

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext()

    dispatch_result = service_type.dispatch(service, dispatch_context)

    assert dispatch_result.data == {"results": [2], "has_next_page": False}


@pytest.mark.django_db
def test_core_iterator_service_type_dispatch_data_array(data_fixture):
    service = data_fixture.create_core_iterator_service(source="get('array')")

    service_type = service.get_type()
    dispatch_context = FakeDispatchContext(
        context={"array": [{"test": "data"}, {"test": "data2"}]}
    )

    dispatch_result = service_type.dispatch(service, dispatch_context)

    assert dispatch_result.data == {
        "results": [{"test": "data"}, {"test": "data2"}],
        "has_next_page": False,
    }


@pytest.mark.django_db
def test_core_iterator_service_type_schema(data_fixture):
    service = data_fixture.create_core_iterator_service(
        sample_data={
            "data": {
                "results": [{"test": "data"}, {"test": "data2"}],
                "has_next_page": False,
            }
        }
    )

    service_type = service.get_type()
    assert service_type.generate_schema(service) == {
        "$schema": AnyStr(),
        "title": AnyStr(),
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"test": {"type": "string"}},
            "required": ["test"],
        },
    }


@pytest.mark.django_db
def test_core_iterator_service_types_simple_schema(data_fixture):
    service = data_fixture.create_core_iterator_service(
        sample_data={"data": {"results": ["string"]}}
    )

    service_type = service.get_type()
    assert service_type.generate_schema(service) == {
        "$schema": AnyStr(),
        "title": AnyStr(),
        "type": "array",
        "items": {
            "type": "string",
        },
    }


@pytest.mark.django_db
def test_core_iterator_service_type_empty_schema(data_fixture):
    service = data_fixture.create_core_iterator_service(
        sample_data={"data": {"results": []}}
    )

    service_type = service.get_type()
    assert service_type.generate_schema(service) is None


@pytest.mark.django_db
def test_core_iterator_service_type_error_sample_data_schema(data_fixture):
    """
    A failed simulated dispatch stores an `{"_error": ...}` sentinel as sample
    data. Generating the schema should return `None` instead of raising.
    """

    service = data_fixture.create_core_iterator_service(
        sample_data={"_error": "Value error for 'source' property"}
    )

    service_type = service.get_type()
    assert service_type.generate_schema(service) is None


@pytest.mark.parametrize(
    "path,expected",
    [
        (["item", "field_1"], ["item", "field_2"]),
        (["item", "field_1", "*", "value"], ["item", "field_2", "*", "value"]),
        # A field missing from the mapping keeps its reference.
        (["item", "field_3"], ["item", "field_3"]),
        # Keys that aren't field ids are left alone.
        (["item", "id"], ["item", "id"]),
        (["item", "Name"], ["item", "Name"]),
        (["item", "field_name"], ["item", "field_name"]),
        (["item"], ["item"]),
        (["index"], ["index"]),
    ],
)
def test_core_iterator_service_type_import_context_path(path, expected):
    from baserow.contrib.integrations.core.service_types import (
        CoreIteratorServiceType,
    )

    assert (
        CoreIteratorServiceType().import_context_path(path, {"database_fields": {1: 2}})
        == expected
    )


def test_core_iterator_service_type_import_context_path_without_fields():
    from baserow.contrib.integrations.core.service_types import (
        CoreIteratorServiceType,
    )

    assert CoreIteratorServiceType().import_context_path(["item", "field_1"], {}) == [
        "item",
        "field_1",
    ]
