from time import thread_time
from timeit import repeat

import pytest

from baserow.core.utils import get_value_at_path, to_path


@pytest.mark.parametrize(
    "path, expected_result",
    [
        ("", []),
        (".", ["", ""]),
        ("a[0].b.c", ["a", "0", "b", "c"]),
        ("a[0].b..c", ["a", "0", "b", "", "c"]),
        ("a[1 2].b.c", ["a", "1 2", "b", "c"]),
        ("a[0].b[abc].c", ["a", "0", "b", "abc", "c"]),
        ("a[0].b['abc'].c", ["a", "0", "b", "'abc'", "c"]),
        ('a["abc"].b', ["a", '"abc"', "b"]),
        ("a[one.two].b", ["a", "one.two", "b"]),
        ("a['one.two'].b", ["a", "'one", "two'", "b"]),
        ("a[][].b.", ["a", "", "", "b", ""]),
        ("a['abc", ["a", "'abc"]),
        (r"a['x\2]", ["a", r"'x\2"]),
        ("person.name.first", ["person", "name", "first"]),
        (".person.name.first", ["", "person", "name", "first"]),
        ("person name.first", ["person name", "first"]),
        ("person  . name  .  first", ["person", "name", "first"]),
        ("person.friends[0].name.last", ["person", "friends", "0", "name", "last"]),
    ],
)
def test_to_path(path, expected_result):
    assert to_path(path) == expected_result


def test_to_path_parsing_cost_grows_linearly():
    def fastest_run(depth):
        path = "root" + "['child']" * depth
        assert to_path(path) == ["root"] + ["'child'"] * depth
        return min(repeat(lambda: to_path(path), timer=thread_time, number=1, repeat=5))

    # Allow headroom around 8x linear growth while ruling out 64x quadratic growth.
    assert fastest_run(512) < 24 * fastest_run(64)


@pytest.fixture
def obj():
    return {
        "a": {"b": {"c": 123}},
        "list": [
            {"d": 456},
            {"d": 789, "e": 111},
        ],
        "nested": [
            {"nested": [{"a": 1}, {"a": 2}]},
            {"nested": [{"a": 3}]},
        ],
        "b": ["1", "2", "3"],
        "empty_list": [],
    }


@pytest.mark.parametrize(
    "path, expected_result",
    [
        ("a.b.c", 123),
        ("list.1.d", 789),
        ("list[1]d", 789),
        ("a.b.x", None),
        ("list.5.d", None),
        ("a.b", {"c": 123}),
        ("a[b]", {"c": 123}),
        ("list", [{"d": 456}, {"d": 789, "e": 111}]),
        ("list.*", [{"d": 456}, {"d": 789, "e": 111}]),
        ("list.*.c", None),
        ("list.*.d", [456, 789]),
        ("list.*.e", [111]),
        ("nested.*.nested.*.a", [[1, 2], [3]]),
        ("nested[*].nested[*].a", [[1, 2], [3]]),
        ("nested.*.nested.0.a", [1, 3]),
        ("nested.*.nested.1.a", [2]),
        ("b", ["1", "2", "3"]),
        ("b.*", ["1", "2", "3"]),
        ("b.0", "1"),
        ("empty_list", []),
        ("empty_list.*", []),
        ("empty_list.*.0", None),
    ],
)
def test_get_value_at_path(obj, path, expected_result):
    assert get_value_at_path(obj, path) == expected_result


def test_empty_path_returns_the_object(obj):
    assert get_value_at_path(obj, "") == obj


def test_get_value_at_path_default():
    assert get_value_at_path({}, "does.not.exist", "test") == "test"
