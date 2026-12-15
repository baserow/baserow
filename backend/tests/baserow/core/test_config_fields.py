from types import SimpleNamespace

import pytest

from baserow.contrib.integrations.slack.models import (
    SlackWriteMessageService,
)
from baserow.core.config_fields import (
    BooleanConfigField,
    CharConfigField,
    FormulaConfigField,
    IntegerConfigField,
    get_config_field,
)
from baserow.core.formula.types import BaserowFormulaObject


class Settings:
    name = CharConfigField(default="unnamed")
    enabled = BooleanConfigField()
    retries = IntegerConfigField()
    body = FormulaConfigField()

    def __init__(self, config=None):
        self.config = config


def test_a_config_field_reads_its_default_until_it_is_set():
    settings = Settings({})

    assert settings.name == "unnamed"
    assert settings.enabled is False
    assert settings.retries is None
    assert settings.body == BaserowFormulaObject.create("")

    settings.name = "Bob"
    settings.retries = "3"

    assert settings.config == {"name": "Bob", "retries": 3}
    assert settings.retries == 3


def test_a_config_field_creates_a_missing_config():
    settings = Settings(None)

    settings.enabled = 1

    assert settings.config == {"enabled": True}


def test_a_formula_config_field_stores_the_minified_formula():
    settings = Settings({})

    settings.body = {"formula": "get('x')", "mode": "advanced", "version": "0.1"}

    assert settings.config["body"] == {"f": "get('x')", "m": "advanced", "v": "0.1"}
    assert settings.body["formula"] == "get('x')"
    assert settings.body["mode"] == "advanced"


def test_a_formula_config_field_wraps_a_raw_formula_string():
    settings = Settings({})

    settings.body = "'hello'"

    assert settings.body["formula"] == "'hello'"
    assert settings.body["mode"] == "simple"


def test_a_formula_config_field_keeps_its_format():
    settings = Settings(
        {"body": {"f": "'**b**'", "m": "simple", "v": "0.1", "fmt": "markdown"}}
    )

    assert settings.body["format"] == "markdown"


def test_get_config_field_only_returns_config_fields():
    assert get_config_field(SlackWriteMessageService, "channel").max_length == 80

    with pytest.raises(AttributeError):
        get_config_field(SlackWriteMessageService, "integration")
    with pytest.raises(AttributeError):
        get_config_field(SimpleNamespace, "channel")


@pytest.mark.django_db
def test_config_fields_are_constructor_arguments_and_survive_a_save(data_fixture):
    integration = data_fixture.create_slack_bot_integration(token="xoxb-1")
    service = SlackWriteMessageService.objects.create(
        integration=integration, channel="general", text="'hi'"
    )

    service = SlackWriteMessageService.objects.get(id=service.id)

    assert service.channel == "general"
    assert service.text["formula"] == "'hi'"
