import asyncio
import os
import sys

from django.apps import apps
from django.conf import settings
from django.core.handlers.asgi import ASGIHandler

from loguru import logger

# The deprecated names of the PostgreSQL connection settings, and their new names.
DEPRECATED_POSTGRESQL_ENV_NAMES = {
    "BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE": (
        "BASEROW_POSTGRESQL_PREVENT_CONNECTION_TO_DATABASE"
    ),
    "BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST": "BASEROW_POSTGRESQL_HOST_BLACKLIST",
}


def log_postgresql_env_deprecations() -> None:
    """
    Warns about each deprecated PostgreSQL connection environment variable that
    is set while its new name is empty or not set, so it's the one in use.

    :returns: None.
    """

    for old_name, new_name in DEPRECATED_POSTGRESQL_ENV_NAMES.items():
        if os.environ.get(old_name) and not os.environ.get(new_name):
            logger.warning(
                "{} is deprecated and will be removed in a future version. Set {} "
                "instead.",
                old_name,
                new_name,
            )


def log_ai_provider_env_deprecations() -> None:
    """
    Warn about configured legacy AI provider and Kuma environment variables.

    Called during Django startup for servers, workers, and management commands.
    Only variable names are logged; checking the environment requires no database
    access or provider connections and leaves compatibility fallbacks unchanged.
    The notice cannot say whether a given variable is still in use, because that
    depends on provider rows this must not query during startup.

    :returns: None.
    """

    from baserow.core.ai_provider.constants import PROVIDER_ENVIRONMENT_SETTINGS

    configured_provider_variables = sorted(
        name
        for provider_settings in PROVIDER_ENVIRONMENT_SETTINGS.values()
        for name in (
            provider_settings["api_key"],
            provider_settings["models"],
            *provider_settings["extra_settings"].values(),
        )
        if name and os.environ.get(name, "").strip()
    )
    if configured_provider_variables:
        logger.warning(
            "Deprecated AI provider environment variables are configured: {}. "
            "Upgrading imports them once into Admin tools > AI providers, which then "
            "takes precedence: editing these variables afterwards has no effect "
            "on a provider type configured there. Manage those providers in the "
            "admin instead, and verify the imported configuration before removing "
            "these variables. A provider type with no configuration there still "
            "falls back to its environment settings, and "
            "migrate_ai_provider_settings --scope instance imports one that the "
            "upgrade could not.",
            ", ".join(configured_provider_variables),
        )

    if apps.is_installed("baserow_enterprise"):
        configured_kuma_variables = [
            name
            for name in (
                "BASEROW_ENTERPRISE_ASSISTANT_LLM_MODEL",
                "UDSPY_LM_MODEL",
                "UDSPY_LM_API_KEY",
                "UDSPY_LM_OPENAI_COMPATIBLE_BASE_URL",
            )
            if os.environ.get(name, "").strip()
        ]
        if configured_kuma_variables:
            logger.warning(
                "Deprecated Kuma environment variables are "
                "configured: {}. Configure and test a provider and model under "
                "Admin tools > AI providers, then select it for Kuma under AI features. "
                "The automatic import does not migrate Kuma selectors or SDK "
                "credentials, and imported models are not Kuma-eligible until you "
                "mark them. Keep the environment fallback until a supported "
                "replacement is configured and verified.",
                ", ".join(configured_kuma_variables),
            )


def check_lazy_loaded_libraries():
    """
    Check if any libraries that should be lazy-loaded have been imported at startup.

    This function checks sys.modules against settings.BASEROW_LAZY_LOADED_LIBRARIES
    and emits a warning if any of them have been loaded prematurely. This helps
    catch accidental top-level imports that defeat the purpose of lazy loading
    these heavy libraries to reduce memory footprint.

    Only runs when DEBUG is True.
    """

    if not settings.DEBUG:
        return

    lazy_libs = getattr(settings, "BASEROW_LAZY_LOADED_LIBRARIES", [])
    loaded_early = []

    for lib in lazy_libs:
        if lib in sys.modules:
            loaded_early.append(lib)

    if loaded_early:
        libs_list = ", ".join(f'"{lib}"' for lib in loaded_early)
        logger.warning(
            f"The following libraries were loaded during startup but should be "
            f"lazy-loaded to reduce memory footprint: {', '.join(loaded_early)}. "
            f"Either import them inside functions/methods where they're used, or "
            f"remove them from BASEROW_LAZY_LOADED_LIBRARIES if they're legitimately "
            f"needed at startup. "
            f"To debug, add the following code at the very top of your settings file "
            f"(e.g., settings/dev.py, before any other imports):\n\n"
            f"import sys, traceback\n"
            f"class _T:\n"
            f"    def find_module(self, n, p=None):\n"
            f"        for lib in [{libs_list}]:\n"
            f"            if n == lib or n.startswith(lib + '.'):\n"
            f"                print(f'IMPORT: {{n}}'); traceback.print_stack(); sys.exit(1)\n"
            f"        return None\n"
            f"sys.meta_path.insert(0, _T())\n"
        )


class dummy_context:
    async def __aenter__(self):
        pass

    async def __aexit__(self, exc_type, exc, traceback):
        pass


class BaserowASGIHandler(ASGIHandler):
    """
    Django's disconnect watcher raises `RequestAborted`, whose traceback ends up in a
    reference cycle with the `handle` frame that pins the request and response in
    memory until a full garbage collection pass. On Django 5.2 completing the watcher
    normally is behavior-identical (`handle` ignores the result and cancels the
    in-flight request via `asyncio.wait`), and no cycle is created.

    Streaming responses are not covered: on mid-stream disconnect an iterator that
    references the view can still keep the response in a cycle.

    TODO: re-evaluate before Django >= 6.1, where only a raising watcher aborts the
    in-flight request. `test_handle_cancels_in_flight_request_on_disconnect` fails
    loudly in that case.
    """

    async def listen_for_disconnect(self, receive):
        message = await receive()
        if message["type"] == "http.disconnect":
            return
        # This should never happen.
        assert False, "Invalid ASGI message after request body: %s" % message["type"]


class ConcurrencyLimiterASGI:
    """
    Helper wrapper on ASGI app to limit the number of requests handled
    at the same time.
    """

    def __init__(self, app, max_concurrency: int | None = None):
        self.app = app
        logger.info(f"Setting ASGI app concurrency to {max_concurrency}")
        self.semaphore = (
            asyncio.Semaphore(max_concurrency)
            if (isinstance(max_concurrency, int) and max_concurrency > 0)
            else dummy_context()
        )

    async def __call__(self, scope, receive, send):
        async with self.semaphore:
            await self.app(scope, receive, send)


def log_env_warnings():
    from django.conf import settings

    if settings.BASEROW_PUBLIC_URL:
        if settings.BASEROW_PUBLIC_URL.startswith("http://localhost"):
            logger.warning(
                "WARNING: Baserow is configured to use a BASEROW_PUBLIC_URL of "
                f"{settings.BASEROW_PUBLIC_URL}. If you attempt to access Baserow on "
                "any other hostname requests to the backend will fail as they will be "
                "from an unknown host. "
                "Please set BASEROW_PUBLIC_URL if you will be accessing Baserow "
                f"from any other URL then {settings.BASEROW_PUBLIC_URL}."
            )
    else:
        if "PUBLIC_BACKEND_URL" not in os.environ:
            logger.warning(
                "WARNING: Baserow is configured to use a PUBLIC_BACKEND_URL of "
                f"{settings.PUBLIC_BACKEND_URL}. If you attempt to access Baserow on any other "
                "hostname requests to the backend will fail as they will be from an "
                "unknown host."
                "Please ensure you set PUBLIC_BACKEND_URL if you will be accessing "
                f"Baserow from any other URL then {settings.PUBLIC_BACKEND_URL}."
            )
        if "PUBLIC_WEB_FRONTEND_URL" not in os.environ:
            logger.warning(
                "WARNING: Baserow is configured to use a default PUBLIC_WEB_FRONTEND_URL "
                f"of {settings.PUBLIC_WEB_FRONTEND_URL}. Emails sent by Baserow will use links "
                f"pointing to {settings.PUBLIC_WEB_FRONTEND_URL} when telling users how to "
                "access your server. "
                "If this is incorrect please ensure you have set PUBLIC_WEB_FRONTEND_URL to "
                "the URL where users can access your Baserow server."
            )
