import os
from unittest.mock import patch

import pytest
from loguru import logger

from baserow.config.helpers import log_postgresql_env_deprecations
from baserow.config.settings.utils import getenv_with_fallback

NEW = "BASEROW_POSTGRESQL_HOST_BLACKLIST"
OLD = "BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST"


@pytest.mark.parametrize(
    "environ,expected",
    [
        ({NEW: "new.example.com", OLD: "old.example.com"}, "new.example.com"),
        ({NEW: "", OLD: "old.example.com"}, "old.example.com"),
        ({NEW: "", OLD: ""}, "default"),
        ({OLD: "old.example.com"}, "old.example.com"),
        ({}, "default"),
    ],
)
def test_getenv_with_fallback_reads_the_new_name_then_the_old_one(environ, expected):
    with patch.dict(os.environ, environ, clear=True):
        assert getenv_with_fallback(NEW, OLD, "default") == expected


@pytest.fixture
def warnings():
    messages = []
    sink_id = logger.add(
        lambda message: messages.append(str(message)), format="{message}"
    )
    try:
        yield messages
    finally:
        logger.remove(sink_id)


def test_a_deprecated_postgresql_name_in_use_is_warned_about(warnings):
    with patch.dict(
        os.environ,
        {
            NEW: "",
            OLD: "old.example.com",
            "BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE": "false",
            "BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE": "true",
        },
        clear=True,
    ):
        log_postgresql_env_deprecations()

    assert warnings == [
        f"{OLD} is deprecated and will be removed in a future version. "
        f"Set {NEW} instead.\n"
    ]


def test_no_warning_when_the_new_postgresql_names_are_set(warnings):
    with patch.dict(
        os.environ, {NEW: "new.example.com", OLD: "old.example.com"}, clear=True
    ):
        log_postgresql_env_deprecations()

    assert warnings == []
