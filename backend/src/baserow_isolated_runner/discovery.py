"""Read the isolated function registry in a short-lived interpreter."""

import json
import os
import secrets
import sys
from contextlib import redirect_stdout
from importlib.util import find_spec

from .functions import manifest


def discover():
    """Initialize the registry without requiring any deployment signing keys."""
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "baserow.config.settings.base")
    os.environ.setdefault("SECRET_KEY", secrets.token_urlsafe(48))
    if find_spec("baserow_premium") is None:
        os.environ.setdefault("BASEROW_OSS_ONLY", "1")

    import django

    django.setup()
    from baserow.core.isolated_functions.registries import isolated_function_registry

    return manifest(isolated_function_registry.get_functions())


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        entries = discover()
    print(json.dumps(entries))
