import pytest

from baserow.ws.registries import page_registry


@pytest.mark.parametrize(
    "value", [None, "", "abc", "1 2", 0, -1, 2**63, 1.5, True, [1], {"a": 1}]
)
def test_restricted_view_page_refuses_invalid_view_id(value):
    page = page_registry.get("restricted_view")

    assert page.clean_parameters(restricted_view_id=value) is None


@pytest.mark.parametrize("value,expected", [(5, 5), ("5", 5)])
def test_restricted_view_page_converts_view_id(value, expected):
    page = page_registry.get("restricted_view")

    assert page.clean_parameters(restricted_view_id=value) == {
        "restricted_view_id": expected
    }
