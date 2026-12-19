"""Offline functions that can be imported without initializing Django."""

from abc import ABC, abstractmethod
from importlib import import_module

from baserow.core.registry_instance import Instance

from .protocol import CALL_TIMEOUT, MAX_BYTES


class IsolatedFunction(Instance, ABC):
    """Persistent functions in the same group share a process."""

    group: str = ""
    max_bytes = MAX_BYTES
    call_timeout = CALL_TIMEOUT
    inputs: dict[str, type] = {}
    outputs: dict[str, type]
    exceptions: tuple[type[Exception], ...] = ()
    safe_error_messages: tuple[str, ...] = ()

    @classmethod
    def run(cls, **params) -> dict:
        """Only callers need the Django registry. Workers call execute directly."""
        from baserow.core.isolated_functions.registries import (
            isolated_function_registry,
        )

        return isolated_function_registry.run(cls, params)

    @abstractmethod
    def execute(self, **params) -> dict:
        """Prepare a result offline without retaining account-specific data."""

    @staticmethod
    def validate(value, schema):
        if (
            not isinstance(value, dict)
            or value.keys() != schema.keys()
            or any(type(value[key]) is not expected for key, expected in schema.items())
        ):
            raise ValueError


def manifest(functions):
    """Only trusted registry entries can select Python modules and classes."""
    return {
        name: (function.__module__, function.__name__)
        for name, function in functions.items()
    }


def load_functions(entries):
    """Resolve the startup manifest before accepting requests."""
    functions = {}
    for name, (module, attribute) in entries.items():
        function = getattr(import_module(module), attribute)
        if not issubclass(function, IsolatedFunction) or function.type != name:
            raise ValueError("Invalid isolated function registration")
        functions[name] = function
    return functions
