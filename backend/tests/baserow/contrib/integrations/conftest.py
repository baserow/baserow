import os
from pathlib import Path

import pytest

from baserow.core.isolated_functions.registries import isolated_function_registry

from .isolated_fixture import EchoFunction, InspectFunction


@pytest.fixture
def adapters(monkeypatch):
    """Make test-only adapters importable by a fresh group interpreter."""
    root = Path(__file__).parents[len(EchoFunction.__module__.split(".")) - 1]
    monkeypatch.setenv(
        "PYTHONPATH", os.pathsep.join([str(root), os.environ.get("PYTHONPATH", "")])
    )
    monkeypatch.setattr(
        isolated_function_registry,
        "registry",
        isolated_function_registry.registry.copy(),
    )
    isolated_function_registry.register(EchoFunction())
    isolated_function_registry.register(InspectFunction())
