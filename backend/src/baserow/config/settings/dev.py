import os

from django.db.models.signals import post_migrate

import snoop

from .base import *  # noqa: F403, F401
from .utils import setup_dev_e2e, str_to_bool

SECRET_KEY = os.getenv("SECRET_KEY", "dev_hardcoded_secret_key")  # noqa: F405
BASEROW_ENCRYPTION_KEY = (
    os.getenv("BASEROW_ENCRYPTION_KEY") or "dev_hardcoded_encryption_key_0123456789"
)
SIMPLE_JWT["SIGNING_KEY"] = (  # noqa: F405
    os.getenv("BASEROW_JWT_SIGNING_KEY") or "dev_hardcoded_jwt_signing_key"
)


DEBUG = True
BUILDER_PREVIEW_HANDOFF_TTL_SECONDS = 5 * 60
BASEROW_WEBHOOKS_MAX_CONSECUTIVE_TRIGGER_FAILURES = 4
BASEROW_WEBHOOKS_MAX_RETRIES_PER_CALL = 4

# Optional development-only AI provider/model creation during populate_test_data.
# Set either/both variables to absolute paths to untracked UTF-8 API key files
# (chmod 600). Example: BASEROW_DEV_POPULATE_OPENAI_API_KEY_FILE=/path/to/openai-key
# Each file must contain only the key: its whole content, stripped of surrounding
# whitespace, is stored as the API key. Unset/empty means opt out for that provider. Existing instance providers are
# preserved; otherwise unreadable/empty files fail population. Creates low-cost
# gpt-5.6-luna (OpenAI) or claude-haiku-5-5 (Anthropic) models without discovery,
# testing, or network calls. Docker dev passes these variables to the backend;
# use paths inside the container and mount the key files read-only via a local
# Compose override when they are outside the existing bind mounts.
BASEROW_DEV_POPULATE_OPENAI_API_KEY_FILE = os.getenv(
    "BASEROW_DEV_POPULATE_OPENAI_API_KEY_FILE", ""
)
BASEROW_DEV_POPULATE_ANTHROPIC_API_KEY_FILE = os.getenv(
    "BASEROW_DEV_POPULATE_ANTHROPIC_API_KEY_FILE", ""
)

INSTALLED_APPS.insert(0, "daphne")  # noqa: F405
INSTALLED_APPS += ["django_extensions"]  # noqa: F405

# daphne imports numpy via autobahn -> flatbuffers, so we exclude it from the
# lazy-load check in dev mode. In production, numpy should still be lazy-loaded.
if "numpy" in BASEROW_LAZY_LOADED_LIBRARIES:  # noqa: F405
    BASEROW_LAZY_LOADED_LIBRARIES.remove("numpy")  # noqa: F405

BASEROW_ENABLE_SILK = str_to_bool(os.getenv("BASEROW_ENABLE_SILK", "on"))
if BASEROW_ENABLE_SILK:
    INSTALLED_APPS += ["silk"]  # noqa: F405
    MIDDLEWARE += [  # noqa: F405
        "silk.middleware.SilkyMiddleware",
    ]
    CACHALOT_UNCACHABLE_TABLES += [  # noqa: F405
        "silk_request",
        "silk_response",
        "silk_sqlquery",
        "silk_profile",
    ]

# Set this env var to any non-blank value in your dev env so django-silk will EXPLAIN
# all queries run.
# !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!! MASSIVE WARNING !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
# This setting is DANGEROUS and will cause ALL UPDATE statements run by Baserow to be
# run twice.
# Any update statements that are not idempotent will become buggy!
# Only turn it on to analyse performance, it will break Baserow's business
# logic and cause bugs and so don't ever have it on whilst testing Baserow's
# functionality.
# See https://github.com/jazzband/django-silk/issues/629.
# !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
SILKY_ANALYZE_QUERIES = bool(
    os.getenv("BASEROW_DANGEROUS_SILKY_ANALYZE_QUERIES", False)  # noqa: F405
)

snoop.install()

CELERY_EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_USE_TLS = False
# Use localhost for local dev (just dev up), mailhog for docker dev (just dc-dev up)
EMAIL_HOST = os.getenv("EMAIL_HOST", "mailhog")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "1025"))

BASEROW_MAX_ROW_REPORT_ERROR_COUNT = 10  # To trigger this exception easily

post_migrate.connect(setup_dev_e2e, dispatch_uid="setup_dev_e2e")


# Mirror logs to a file when BASEROW_LOG_FILE is set (e.g. for AI access when
# running locally). Truncated on each restart.
BASEROW_LOG_FILE = os.getenv("BASEROW_LOG_FILE", "")
if BASEROW_LOG_FILE:
    LOGGING["handlers"]["file"] = {  # noqa: F405
        "class": "logging.FileHandler",
        "filename": BASEROW_LOG_FILE,
        "formatter": "console",
        "mode": "w",
    }
    LOGGING["root"]["handlers"].append("file")  # noqa: F405

    # Also route loguru to the same file so modules using loguru (e.g.
    # the assistant telemetry) appear alongside stdlib log output.
    from loguru import logger as _loguru_logger

    _loguru_logger.add(BASEROW_LOG_FILE, mode="a")

try:
    from .local import *  # noqa: F403, F401
except ImportError:
    pass

# Containers in the dev stack reach a natively running backend (`just dev`)
# through Docker's host alias, so their requests arrive with a Host header of
# `host.docker.internal:8000`, which Django refuses with a 400 (DisallowedHost)
# unless the name is allowed. The opt-in inbound email receiver started by
# `just mox up` posts its webhooks that way. Dev only: production deployments
# reach the backend through PRIVATE_BACKEND_URL, whose hostname is allowed in
# the base settings.
ALLOWED_HOSTS.append("host.docker.internal")  # noqa: F405
