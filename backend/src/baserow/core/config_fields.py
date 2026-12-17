"""
Typed attributes stored in the `config` JSON column of a polymorphic model.

A type whose settings don't need their own database columns, foreign keys or
indexes can be a proxy model of `Service` and declare its settings as config
fields:

    class SlackWriteMessageService(Service):
        channel = CharConfigField(max_length=80, help_text="...")
        text = FormulaConfigField(help_text="...")

        class Meta:
            proxy = True

`service.channel` and `service.text` then read and write `service.config`, and can
be passed to the model's constructor like regular fields. They can't be used in
queryset lookups: a setting that has to be filtered on needs a real column.
"""

import json
from typing import Any, Optional

from baserow.core.formula.field import FormulaField
from baserow.core.formula.types import BaserowFormulaObject

CONFIG_COLUMN = "config"


class ConfigField(property):
    """
    A setting stored under its own name in the instance's `config` dict.

    It subclasses `property` because Django only accepts properties, besides real
    fields, as keyword arguments of a model's constructor.
    """

    def __init__(self, default: Any = None, help_text: str = ""):
        super().__init__()
        self.name: Optional[str] = None
        self.default = default
        self.help_text = help_text

    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, instance, owner=None):
        if instance is None:
            return self
        config = getattr(instance, CONFIG_COLUMN) or {}
        if self.name not in config:
            return self.get_default()
        return self.to_python(config[self.name])

    def __set__(self, instance, value):
        config = getattr(instance, CONFIG_COLUMN)
        if config is None:
            config = {}
            setattr(instance, CONFIG_COLUMN, config)
        config[self.name] = self.to_json(value)

    def __delete__(self, instance):
        (getattr(instance, CONFIG_COLUMN) or {}).pop(self.name, None)

    def get_default(self) -> Any:
        """
        :return: The value of the setting when the config doesn't hold it.
        """

        return self.default() if callable(self.default) else self.default

    def to_python(self, value: Any) -> Any:
        """
        :param value: The value stored in the config.
        :return: The value the attribute returns.
        """

        return value

    def to_json(self, value: Any) -> Any:
        """
        :param value: The value assigned to the attribute.
        :return: The JSON serializable value stored in the config.
        """

        return value


class CharConfigField(ConfigField):
    """A text setting."""

    def __init__(self, max_length: Optional[int] = None, default: str = "", **kwargs):
        super().__init__(default=default, **kwargs)
        self.max_length = max_length

    def to_python(self, value: Any) -> str:
        return "" if value is None else str(value)

    def to_json(self, value: Any) -> str:
        return self.to_python(value)


class BooleanConfigField(ConfigField):
    """A boolean setting."""

    def __init__(self, default: bool = False, **kwargs):
        super().__init__(default=default, **kwargs)

    def to_python(self, value: Any) -> bool:
        return bool(value)

    def to_json(self, value: Any) -> bool:
        return bool(value)


class IntegerConfigField(ConfigField):
    """An integer setting, which can be None when it has no default."""

    def to_python(self, value: Any) -> Optional[int]:
        return None if value is None else int(value)

    def to_json(self, value: Any) -> Optional[int]:
        return self.to_python(value)


class JSONConfigField(ConfigField):
    """A setting holding any JSON serializable value, such as a list or a dict."""


_formula_field = FormulaField()


class FormulaConfigField(ConfigField):
    """
    A formula setting. It reads and writes values like a `FormulaField`: the
    attribute is always a `BaserowFormulaObject`, and it accepts a formula object or
    a raw formula string. The config stores the minified form, e.g.
    `{"f": "get('x')", "m": "simple", "v": "0.1"}`.
    """

    def get_default(self) -> BaserowFormulaObject:
        return BaserowFormulaObject.create("")

    def to_python(self, value: Any) -> BaserowFormulaObject:
        if isinstance(value, dict) and "f" in value:
            return _formula_field._minified_to_object(value)
        return _formula_field.to_python(value)

    def to_json(self, value: Any) -> dict:
        if isinstance(value, dict) and "f" in value:
            return value
        return json.loads(_formula_field.get_prep_value(value))


def get_config_field(model_class, name: str) -> ConfigField:
    """
    Returns a config field declared on a model, to read its `help_text` or
    `max_length` when building a serializer.

    :param model_class: The model declaring the config field.
    :param name: The name of the config field.
    :raises AttributeError: When the model has no config field with this name.
    :return: The config field.
    """

    field = getattr(model_class, name, None)
    if not isinstance(field, ConfigField):
        raise AttributeError(f"{model_class.__name__} has no config field {name}.")
    return field
