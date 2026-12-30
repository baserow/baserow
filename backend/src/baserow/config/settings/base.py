import importlib
import json
import os
import re
import socket
from datetime import timedelta
from decimal import Decimal
from ipaddress import ip_network
from pathlib import Path
from urllib.parse import urljoin, urlparse

from django.core.exceptions import ImproperlyConfigured

import dj_database_url
from corsheaders.defaults import default_headers
from drf_spectacular_sidecar import __version__ as sidecar_version
from redis.backoff import EqualJitterBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ReadOnlyError as RedisReadOnlyError
from redis.retry import Retry

from baserow.config.settings.utils import (
    Setting,
    crontab,
    get_crontab_from_env,
    read_file,
    set_settings_from_env_if_present,
    str_to_bool,
    try_float,
    try_int,
)
from baserow.core.telemetry.utils import otel_is_enabled
from baserow.throttling.types import RateLimit
from baserow.version import VERSION

# A comma separated list of feature flags used to enable in-progress or not ready
# features for developers. See docs/development/feature-flags.md for more info.
FEATURE_FLAGS = [
    flag.strip().lower() for flag in os.getenv("FEATURE_FLAGS", "").split(",")
]

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BASEROW_PLUGIN_DIR_PATH = Path(os.environ.get("BASEROW_PLUGIN_DIR", "/baserow/plugins"))

if BASEROW_PLUGIN_DIR_PATH.exists():
    BASEROW_PLUGIN_FOLDERS = [
        file
        for file in BASEROW_PLUGIN_DIR_PATH.iterdir()
        if file.is_dir() and Path(file, "backend").exists()
    ]
else:
    BASEROW_PLUGIN_FOLDERS = []

BASEROW_BACKEND_PLUGIN_NAMES = [d.name for d in BASEROW_PLUGIN_FOLDERS]
BASEROW_OSS_ONLY = bool(os.getenv("BASEROW_OSS_ONLY", ""))
if BASEROW_OSS_ONLY:
    BASEROW_BUILT_IN_PLUGINS = []
else:
    BASEROW_BUILT_IN_PLUGINS = ["baserow_premium", "baserow_enterprise"]

# SECURITY WARNING: keep the secret key used in production secret!
if "SECRET_KEY" in os.environ:
    SECRET_KEY = os.environ.get("SECRET_KEY")


def _read_keys(name: str) -> list[str]:
    """
    :param name: The environment variable holding a JSON array of keys, which
        unlike a comma separated list keeps a key's commas and spaces.
    :return: The keys, empty when the variable is unset or blank.
    :raises ImproperlyConfigured: When it isn't a JSON array of keys.
    """

    try:
        keys = json.loads((os.getenv(name) or "").strip() or "[]")
    except json.JSONDecodeError:
        keys = None
    if not isinstance(keys, list) or not all(
        isinstance(key, str) and key for key in keys
    ):
        raise ImproperlyConfigured(
            f'{name} must be a JSON array of keys, such as ["old-secret-key"].'
        )
    return keys


# Old values of SECRET_KEY, still accepted while rotating it.
SECRET_KEY_FALLBACKS = _read_keys("SECRET_KEY_FALLBACKS")

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.getenv("BASEROW_BACKEND_DEBUG", "off") == "on"

# The `testserver` is needed for the
# `src/baserow/core/mcp/utils.py::internal_api_request`.
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]
ALLOWED_HOSTS += os.getenv("BASEROW_EXTRA_ALLOWED_HOSTS", "").split(",")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework_simplejwt",
    "corsheaders",
    "oauth2_provider",
    "drf_spectacular",
    "djcelery_email",
    "health_check",
    "health_check.db",
    "health_check.cache",
    "health_check.contrib.migrations",
    "health_check.contrib.redis",
    "health_check.contrib.celery_ping",
    "health_check.contrib.psutil",
    "health_check.contrib.s3boto3_storage",
    "baserow.core",
    "baserow.api",
    "baserow.ws",
    "baserow.contrib.database",
    "baserow.contrib.integrations",
    "baserow.contrib.builder",
    "baserow.contrib.dashboard",
    "baserow.contrib.automation",
    "baserow.contrib.agent",
    *BASEROW_BUILT_IN_PLUGINS,
]


ADDITIONAL_APPS = os.getenv("ADDITIONAL_APPS", "").split(",")
if ADDITIONAL_APPS is not None:
    INSTALLED_APPS += [app.strip() for app in ADDITIONAL_APPS if app.strip() != ""]

if BASEROW_BACKEND_PLUGIN_NAMES:
    print(f"Loaded backend plugins: {','.join(BASEROW_BACKEND_PLUGIN_NAMES)}")
    INSTALLED_APPS.extend(BASEROW_BACKEND_PLUGIN_NAMES)

MIDDLEWARE = [
    # Keep this before CorsMiddleware so it can post-process the broad CORS
    # headers after django-cors-headers has added them.
    "baserow.middleware.BaserowCredentialedCorsMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "baserow.core.cache.LocalCacheMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "baserow.api.user_sources.middleware.AddUserSourceUserMiddleware",
    "baserow.api.templates.middleware.TemplatePrivateLinkMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "baserow.middleware.BaserowCustomHttp404Middleware",
    "baserow.middleware.ClearContextMiddleware",
    "baserow.middleware.ClearDBStateMiddleware",
]

if otel_is_enabled():
    MIDDLEWARE += ["baserow.core.telemetry.middleware.BaserowOTELMiddleware"]

ROOT_URLCONF = "baserow.config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "baserow.config.wsgi.application"
ASGI_APPLICATION = "baserow.config.asgi.application"


# `ASGI_HTTP_MAX_CONCURRENCY` sets max concurrent asgi requests to be processed by
# the asgi application. It's configurable with `BASEROW_ASGI_HTTP_MAX_CONCURRENCY`
# env variable.
# The default is None - no concurrency limit
ASGI_HTTP_MAX_CONCURRENCY = (
    int(os.getenv("BASEROW_ASGI_HTTP_MAX_CONCURRENCY") or 0) or None
)
ASGI_HTTP_MAX_CONCURRENT_STREAMS = int(
    os.getenv("BASEROW_ASGI_HTTP_MAX_CONCURRENT_STREAMS") or 100
)
if ASGI_HTTP_MAX_CONCURRENT_STREAMS <= 0:
    raise ImproperlyConfigured(
        "BASEROW_ASGI_HTTP_MAX_CONCURRENT_STREAMS must be greater than zero."
    )

REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = os.getenv("REDIS_PORT", "6379")
REDIS_USERNAME = os.getenv("REDIS_USER", "")
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", "")
REDIS_PROTOCOL = os.getenv("REDIS_PROTOCOL", "redis")
REDIS_SSL_CERT_REQS = os.getenv("REDIS_SSL_CERT_REQS", "required")
REDIS_SSL_CA_CERTS = os.getenv("REDIS_SSL_CA_CERTS", "")

redis_auth = f"{REDIS_USERNAME}:{REDIS_PASSWORD}@" if REDIS_PASSWORD else ""
redis_url_suffix = ""
if REDIS_PROTOCOL == "rediss":
    redis_url_suffix = f"?ssl_cert_reqs={REDIS_SSL_CERT_REQS}"
    if REDIS_SSL_CA_CERTS:
        redis_url_suffix += f"&ssl_ca_certs={REDIS_SSL_CA_CERTS}"

REDIS_URL = os.getenv(
    "REDIS_URL",
    f"{REDIS_PROTOCOL}://{redis_auth}{REDIS_HOST}:{REDIS_PORT}/0{redis_url_suffix}",
)

BASEROW_GROUP_STORAGE_USAGE_QUEUE = os.getenv(
    "BASEROW_GROUP_STORAGE_USAGE_QUEUE", "export"
)
BASEROW_ROLE_USAGE_QUEUE = os.getenv("BASEROW_GROUP_STORAGE_USAGE_QUEUE", "export")

CELERY_BROKER_URL = REDIS_URL
# Without these, a broker connection that is dropped silently (e.g. by a NAT or
# conntrack timeout) is never detected and the worker keeps waiting on the dead
# socket forever without consuming new tasks. TCP keepalive probes detect the dead
# peer, the socket timeout makes blocked reads fail instead of hanging and the
# health check pings idle connections. The socket timeout must stay well above
# kombu's BRPOP timeout of 1 second.
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "socket_keepalive": True,
    # Start probing after 60s idle and give up after 3 unanswered probes 10s apart.
    # TCP_KEEPIDLE is Linux only, so skip the options the platform doesn't have.
    "socket_keepalive_options": {
        getattr(socket, option): value
        for option, value in (
            ("TCP_KEEPIDLE", 60),
            ("TCP_KEEPINTVL", 10),
            ("TCP_KEEPCNT", 3),
        )
        if hasattr(socket, option)
    },
    "socket_timeout": 30,
    "socket_connect_timeout": 30,
    "health_check_interval": 25,
}
CELERY_TASK_ROUTES = {
    "baserow.contrib.database.export.tasks.run_export_job": {"queue": "export"},
    "baserow.contrib.database.export.tasks.clean_up_old_jobs": {"queue": "export"},
    "baserow.core.trash.tasks.mark_old_trash_for_permanent_deletion": {
        "queue": "export"
    },
    "baserow.core.trash.tasks.permanently_delete_marked_trash": {"queue": "export"},
    "baserow.core.usage.tasks": {"queue": BASEROW_GROUP_STORAGE_USAGE_QUEUE},
    "baserow.contrib.database.table.tasks.run_row_count_job": {"queue": "export"},
    "baserow.core.jobs.tasks.clean_up_jobs": {"queue": "export"},
}
CELERY_TASK_SOFT_TIME_LIMIT = int(
    os.getenv("CELERY_TASK_SOFT_TIME_LIMIT") or 60 * 5
)  # default 5 minutes
CELERY_TASK_TIME_LIMIT = CELERY_TASK_SOFT_TIME_LIMIT + 60  # default 6 minutes

CELERY_REDBEAT_REDIS_URL = REDIS_URL
# Explicitly set the same value as the default loop interval here so we can use it
# later. CELERY_BEAT_MAX_LOOP_INTERVAL < CELERY_REDBEAT_LOCK_TIMEOUT must be kept true
# as otherwise a beat instance will acquire the lock, do scheduling, go to sleep for
# CELERY_BEAT_MAX_LOOP_INTERVAL before waking up where it assumes it still owns the lock
# however if the lock timeout is less than the interval the lock will have been released
# and the beat instance will crash as it attempts to extend the lock which it no longer
# owns.
CELERY_BEAT_MAX_LOOP_INTERVAL = os.getenv("CELERY_BEAT_MAX_LOOP_INTERVAL", 20)
# By default CELERY_REDBEAT_LOCK_TIMEOUT = 5 * CELERY_BEAT_MAX_LOOP_INTERVAL
# Only one beat instance can hold this lock and schedule tasks at any one time.
# This means if one celery-beat instance crashes any other replicas waiting to take over
# will by default wait 25 minutes until the lock times out and they can acquire
# the lock to start scheduling tasks again.
# Instead we just set it to be slightly longer than the loop interval that beat uses.
# This means beat wakes up, checks the schedule and extends the lock every
# CELERY_BEAT_MAX_LOOP_INTERVAL seconds. If it crashes or fails to wake up
# then 80 seconds after the lock was last extended it will be released and a new
# scheduler will acquire the lock and take over.
CELERY_REDBEAT_LOCK_TIMEOUT = os.getenv(
    "CELERY_REDBEAT_LOCK_TIMEOUT", CELERY_BEAT_MAX_LOOP_INTERVAL + 60
)

CELERY_RESULT_BACKEND = REDIS_URL
# Like the broker transport options above, so a dropped connection is detected
# instead of blocking until Celery's default 120 second socket timeout.
CELERY_REDIS_SOCKET_TIMEOUT = 30
CELERY_REDIS_SOCKET_CONNECT_TIMEOUT = 30
CELERY_REDIS_BACKEND_HEALTH_CHECK_INTERVAL = 25
CELERY_RESULT_EXPIRES = int(
    # default 1 hour
    os.getenv("CELERY_RESULT_EXPIRES") or 3600
)

# channels-redis blocks for five seconds while waiting for messages. Leave headroom
# above that wait so redis-py's socket deadline does not close idle WebSockets.
CHANNELS_REDIS_SOCKET_TIMEOUT = 10
# Short, because the connections of a killed or restarted process keep receiving a
# copy of every group message until this passes. The channel layer renews the
# memberships of live connections, so those are not affected.
CHANNELS_REDIS_GROUP_EXPIRY = 15 * 60
# Whether large realtime messages are compressed before they are written to Redis.
# Only turn this on once every backend process runs a version that can read them.
REALTIME_COMPRESSION_ENABLED = str_to_bool(
    os.getenv("BASEROW_REALTIME_COMPRESSION_ENABLED", "false")
)
CHANNEL_LAYERS = {
    "default": {
        # Retries what is safe to retry and detects pooled connections Redis
        # already closed, see `RetryingRedisChannelLayer`.
        "BACKEND": "baserow.ws.channel_layer.RetryingRedisChannelLayer",
        "CONFIG": {
            "hosts": [
                {
                    "address": REDIS_URL,
                    "socket_timeout": CHANNELS_REDIS_SOCKET_TIMEOUT,
                }
            ],
            "serializer_format": "compressed_msgpack",
            "group_expiry": CHANNELS_REDIS_GROUP_EXPIRY,
        },
    },
}

# Database
# https://docs.djangoproject.com/en/2.2/ref/settings/#databases
if "DATABASE_URL" in os.environ:
    DATABASES = {
        "default": dj_database_url.parse(
            os.getenv("DATABASE_URL"), conn_health_checks=True
        )
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("DATABASE_NAME", "baserow"),
            "USER": os.getenv("DATABASE_USER", "baserow"),
            "PASSWORD": os.getenv("DATABASE_PASSWORD", "baserow"),
            "HOST": os.getenv("DATABASE_HOST", "db"),
            "PORT": os.getenv("DATABASE_PORT", "5432"),
        }
    }
    if "DATABASE_OPTIONS" in os.environ:
        DATABASES["default"]["OPTIONS"] = json.loads(
            os.getenv("DATABASE_OPTIONS", "{}")
        )

DATABASE_READ_REPLICAS = []

# Loop over all environment variables to extract read only replicas. Multiple nodes can
# be added providing `DATABASE_READ_{n}_URL`, or DATABASE_READ_{n}_NAME, where {n} is
# the key of the read-only instance.
for key, value in os.environ.items():
    if key.startswith("DATABASE_READ_REPLICA_") and key.endswith("_URL"):
        suffix = key[len("DATABASE_READ_REPLICA_") : -len("_URL")]
        db_key = f"read_{suffix}"
        DATABASES[db_key] = dj_database_url.parse(value, conn_health_checks=True)
        DATABASE_READ_REPLICAS.append(db_key)
    elif key.startswith("DATABASE_READ_") and key.endswith("_NAME"):
        suffix = key[len("DATABASE_READ_") : -len("_NAME")]
        db_key = f"read_{suffix}"

        DATABASES[db_key] = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv(f"DATABASE_READ_{suffix}_NAME"),
            "USER": os.getenv(f"DATABASE_READ_{suffix}_USER"),
            "PASSWORD": os.getenv(f"DATABASE_READ_{suffix}_PASSWORD"),
            "HOST": os.getenv(f"DATABASE_READ_{suffix}_HOST"),
            "PORT": os.getenv(f"DATABASE_READ_{suffix}_PORT"),
        }

        options = os.getenv(f"DATABASE_READ_{suffix}_OPTIONS")
        if options:
            DATABASES[db_key]["OPTIONS"] = json.loads(options)

        DATABASE_READ_REPLICAS.append(db_key)

# Default 0 = new connection per request; each runs a locale-setting query.
# Increase in WSGI to save those round-trips. In ASGI be careful: async tasks
# open their own connections and persistent ones can exhaust the pool.
BASEROW_CONN_MAX_AGE = int(os.getenv("BASEROW_CONN_MAX_AGE", 0))

# Apply the configured connection reuse timeout consistently to every database.
# Also enable connection health checks by default so Django verifies that a
# connection is still usable before each request/task, which prevents
# "connection already closed" errors when connections are dropped by the server,
# a load balancer, or a connection pooler. URL configs are parsed with health
# checks on, as dj_database_url sets them to False otherwise.
for _db_key in DATABASES:
    DATABASES[_db_key]["CONN_MAX_AGE"] = BASEROW_CONN_MAX_AGE
    DATABASES[_db_key].setdefault("CONN_HEALTH_CHECKS", True)

DATABASE_ROUTERS = ["baserow.config.db_routers.ReadReplicaRouter"]


def _django_redis_cache_options():
    # redis-py doesn't retry on pools created from a URL, like django-redis does, so
    # a Redis restart or failover would fail the call right away. The retries wait
    # 2.5 to 5 seconds in total, enough to bridge a restart or Sentinel failover
    # without stalling requests long when Redis is down.
    # Connection errors are only retried while connecting, before a command is sent.
    # Once sent, a dropped connection or timeout leaves it unknown whether Redis ran
    # it, and running a non-idempotent one like RPUSH again would duplicate it.
    # Read-only errors are safe to retry on a new connection, because Redis rejected
    # the command. After a failover a proxy can still route to the demoted primary
    # until its health check notices.
    def retry(*errors):
        return Retry(EqualJitterBackoff(base=0.5, cap=2), 3, supported_errors=errors)

    return {
        "CLIENT_CLASS": "django_redis.client.DefaultClient",
        "CONNECTION_POOL_CLASS": "baserow.core.redis.RetryingConnectionPool",
        "SOCKET_CONNECT_TIMEOUT": 5,
        "SOCKET_TIMEOUT": 10,
        "CONNECTION_POOL_KWARGS": {
            "checkout_retry": retry(RedisConnectionError),
            "retry": retry(RedisReadOnlyError),
        },
    }


GENERATED_MODEL_CACHE_NAME = "generated-models"
CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": _django_redis_cache_options(),
        "KEY_PREFIX": "baserow-default-cache",
        "VERSION": VERSION,
    },
    GENERATED_MODEL_CACHE_NAME: {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": {
            **_django_redis_cache_options(),
            "SERIALIZER": "baserow.core.redis.BytesSerializer",
        },
        "KEY_PREFIX": f"baserow-{GENERATED_MODEL_CACHE_NAME}-cache",
        "VERSION": None,
    },
}

BUILDER_PUBLICLY_USED_PROPERTIES_CACHE_TTL_SECONDS = int(
    # Default TTL is 2 hours
    os.getenv("BASEROW_BUILDER_PUBLICLY_USED_PROPERTIES_CACHE_TTL_SECONDS")
    or 60 * 60 * 2
)
BUILDER_DISPATCH_ACTION_CACHE_TTL_SECONDS = int(
    # Default TTL is 5 minutes
    os.getenv("BASEROW_BUILDER_DISPATCH_ACTION_CACHE_TTL_SECONDS") or 300
)
# How long a button field click holds its lock. A backstop for a process that
# dies mid-click; normally the lock goes as soon as the sequence finishes. Raise
# it if a button's actions can legitimately run for longer.
DATABASE_BUTTON_DISPATCH_LOCK_TTL_SECONDS = int(
    # A floor rather than the answer: a click whose actions may wait longer
    # than this takes a lock sized to what they are allowed to wait for. Raise
    # it for a button whose actions are slow for some other reason.
    os.getenv("BASEROW_DATABASE_BUTTON_DISPATCH_LOCK_TTL_SECONDS") or 120
)
# The most a click may remember of an external answer, so a large response
# cannot bloat the field's configuration. Only the editor's copy is capped.
DATABASE_BUTTON_SAMPLE_DATA_MAX_BYTES = int(
    os.getenv("BASEROW_DATABASE_BUTTON_SAMPLE_DATA_MAX_BYTES") or 64 * 1024
)
# How often a button that reaches outside Baserow may be clicked. Both keys are
# needed: an abuser can make workspaces, and one workspace should not drown the
# rest. Local clicks are not counted. Leaving a variable empty keeps the
# default; a single comma switches its limits off.
try:
    DATABASE_BUTTON_DISPATCH_USER_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_DATABASE_BUTTON_DISPATCH_USER_RATE_LIMITS")
            or "30/m,300/h"
        ).split(",")
        if value.strip()
    )
    DATABASE_BUTTON_DISPATCH_WORKSPACE_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_DATABASE_BUTTON_DISPATCH_WORKSPACE_RATE_LIMITS")
            or "120/m,1200/h"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        "BASEROW_DATABASE_BUTTON_DISPATCH_USER_RATE_LIMITS and "
        "BASEROW_DATABASE_BUTTON_DISPATCH_WORKSPACE_RATE_LIMITS must be a comma "
        f"separated list of rate limits, for example '30/m,300/h'. {exc}"
    ) from exc


CELERY_SINGLETON_BACKEND_CLASS = (
    "baserow.celery_singleton_backend.RedisBackendForSingleton"
)

# This flag enable automatic index creation for table views based on sortings.
AUTO_INDEX_VIEW_ENABLED = os.getenv("BASEROW_AUTO_INDEX_VIEW_ENABLED", "true") == "true"
AUTO_INDEX_LOCK_EXPIRY = os.getenv("BASEROW_AUTO_INDEX_LOCK_EXPIRY", 60 * 2)

# Should contain the database connection name of the database where the user tables
# are stored. This can be different than the default database because there are not
# going to be any relations between the application schema and the user schema.
USER_TABLE_DATABASE = "default"

# Password validation
# https://docs.djangoproject.com/en/2.2/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "baserow.core.user.password_validation.MaximumLengthValidator",
    },
]

# We need the `AllowAllUsersModelBackend` in order to respond with a proper error
# message when the user is not active. The only thing it does, is allowing non active
# users to authenticate, but the user still can't obtain or use a JWT token or database
# token because the user needs to be active to use that.
AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.AllowAllUsersModelBackend"]

# Internationalization
# https://docs.djangoproject.com/en/2.2/topics/i18n/

LANGUAGE_CODE = "en"

LANGUAGES = [
    ("en", "English"),
    ("fr", "French"),
    ("nl", "Dutch"),
    ("de", "German"),
    ("es", "Spanish"),
    ("it", "Italian"),
    ("pl", "Polish"),
    ("ko", "Korean"),
    ("uk", "Ukrainian"),
]

TIME_ZONE = "UTC"

USE_I18N = True

USE_L10N = True

USE_TZ = True

# Collation that the backend database should
# support in order to make front end and back end
# collations as close as possible to match sorting and
# other operations.
EXPECTED_COLLATION = "en-x-icu"

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/2.2/howto/static-files/

STATIC_URL = "/static/"

SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"

REST_FRAMEWORK = {
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "baserow.api.authentication.JSONWebTokenAuthentication",
    ),
    "DEFAULT_RENDERER_CLASSES": ("baserow.api.renderers.BaserowJSONRenderer",),
    "DEFAULT_SCHEMA_CLASS": "baserow.api.openapi.AutoSchema",
    # Preserve positional list-validation errors in the public API. DRF 3.18
    # defaults to dictionaries; migrate this contract before upgrading to 3.20.
    "LIST_SERIALIZER_ERRORS_AS_DICT": False,
}

# Throttling / rate-limiting — see docs/installation/configuration.md
BASEROW_MAX_CONCURRENT_USER_REQUESTS = int(
    os.getenv("BASEROW_MAX_CONCURRENT_USER_REQUESTS", "") or -1
)
BASEROW_CONCURRENT_USER_REQUESTS_THROTTLE_TIMEOUT = int(
    os.getenv("BASEROW_CONCURRENT_USER_REQUESTS_THROTTLE_TIMEOUT", 180)
)
BASEROW_THROTTLE_BLACKLIST_TTL_SECONDS = int(
    os.getenv("BASEROW_THROTTLE_BLACKLIST_TTL_SECONDS", "") or -1
)
BASEROW_THROTTLE_IP_ENABLED = str_to_bool(os.getenv("BASEROW_THROTTLE_IP_ENABLED", ""))

try:
    BASEROW_WORKSPACE_INVITATION_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in os.getenv("BASEROW_WORKSPACE_INVITATION_RATE_LIMITS", "").split(
            ","
        )
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_WORKSPACE_INVITATION_RATE_LIMITS is invalid. It must be a comma "
        f"separated list of rate limits, for example '30/m,100/h'. {exc}"
    ) from exc

# The number of letters and digits in the code of a permanent workspace invite
# link. Shorter codes are easier to guess, so 7 is the minimum, and the code
# must fit the 50 characters of its column.
BASEROW_WORKSPACE_INVITATION_LINK_LENGTH = min(
    50,
    max(7, int(os.getenv("BASEROW_WORKSPACE_INVITATION_LINK_LENGTH", "") or 12)),
)

if BASEROW_MAX_CONCURRENT_USER_REQUESTS > 0:
    REST_FRAMEWORK["DEFAULT_THROTTLE_CLASSES"] = [
        "baserow.throttling.handler.ConcurrentUserRequestsThrottle",
    ]

    REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {
        "concurrent_user_requests": BASEROW_MAX_CONCURRENT_USER_REQUESTS
    }

    if BASEROW_THROTTLE_BLACKLIST_TTL_SECONDS > 0:
        # Insert after SecurityMiddleware so 429s still get security/CORS headers.
        _security_idx = MIDDLEWARE.index(
            "django.middleware.security.SecurityMiddleware"
        )
        MIDDLEWARE.insert(
            _security_idx + 1,
            "baserow.throttling.middleware.ThrottleBlacklistMiddleware",
        )

    MIDDLEWARE += [
        "baserow.throttling.middleware.ConcurrentUserRequestsMiddleware",
    ]

BASEROW_ABUSE_REPORT_THROTTLE_RATE = os.getenv(
    "BASEROW_ABUSE_REPORT_THROTTLE_RATE", "5/h"
)
BASEROW_ABUSE_REPORT_NOTIFICATION_COOLDOWN_SECONDS = int(
    os.getenv("BASEROW_ABUSE_REPORT_NOTIFICATION_COOLDOWN_SECONDS", 60 * 60 * 24)
)

BASEROW_CACHE_TTL_SECONDS = int(os.getenv("BASEROW_CACHE_TTL_SECONDS", 120))

PUBLIC_VIEW_AUTHORIZATION_HEADER = "Baserow-View-Authorization"
PUBLIC_DASHBOARD_AUTHORIZATION_HEADER = "Baserow-Dashboard-Authorization"
PUBLIC_AGENT_CHAT_AUTHORIZATION_HEADER = "Baserow-Agent-Chat-Authorization"
TEMPLATE_PRIVATE_LINK_TOKEN_HEADER = "Baserow-Template-Authorization"
INVITATION_LINK_AUTHORIZATION_HEADER = "Baserow-Invitation-Link-Authorization"

CORS_ORIGIN_ALLOW_ALL = True
CLIENT_SESSION_ID_HEADER = "ClientSessionId"
MAX_CLIENT_SESSION_ID_LENGTH = 256

CLIENT_UNDO_REDO_ACTION_GROUP_ID_HEADER = "ClientUndoRedoActionGroupId"
MAX_UNDOABLE_ACTIONS_PER_ACTION_GROUP = 20
WEBSOCKET_ID_HEADER = "WebsocketId"

USER_SOURCE_AUTHENTICATION_HEADER = "UserSourceAuthorization"
REALTIME_RECOVERY_HEADER = "X-Baserow-Realtime-Recovery"

CORS_ALLOW_HEADERS = list(default_headers) + [
    WEBSOCKET_ID_HEADER,
    PUBLIC_VIEW_AUTHORIZATION_HEADER,
    PUBLIC_DASHBOARD_AUTHORIZATION_HEADER,
    PUBLIC_AGENT_CHAT_AUTHORIZATION_HEADER,
    TEMPLATE_PRIVATE_LINK_TOKEN_HEADER,
    INVITATION_LINK_AUTHORIZATION_HEADER,
    CLIENT_SESSION_ID_HEADER,
    CLIENT_UNDO_REDO_ACTION_GROUP_ID_HEADER,
    USER_SOURCE_AUTHENTICATION_HEADER,
    REALTIME_RECOVERY_HEADER,
]

BUILDER_GRAPH_PATCH_HEADER = "X-Baserow-Builder-Graph-Patch"

# Response headers the browser is allowed to read on cross-origin requests
CORS_EXPOSE_HEADERS = [
    BUILDER_GRAPH_PATCH_HEADER,
    # Lets the web frontend honor the throttling cooldown on 429 responses.
    "Retry-After",
]

ACCESS_TOKEN_LIFETIME = timedelta(
    minutes=int(os.getenv("BASEROW_ACCESS_TOKEN_LIFETIME_MINUTES", 10))  # 10 minutes
)
REFRESH_TOKEN_LIFETIME = timedelta(
    hours=int(os.getenv("BASEROW_REFRESH_TOKEN_LIFETIME_HOURS", 24 * 7))  # 7 days
)
# Every refresh returns a new refresh token and revokes the one that was used.
ROTATE_REFRESH_TOKENS = str_to_bool(
    os.getenv("BASEROW_ROTATE_REFRESH_TOKENS") or "true"
)
# A revoked refresh token keeps working for this long, so tabs that refresh at the
# same time don't log each other out. Using it later revokes the whole session.
REFRESH_TOKEN_REUSE_GRACE_PERIOD = timedelta(seconds=30)

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": ACCESS_TOKEN_LIFETIME,
    "REFRESH_TOKEN_LIFETIME": REFRESH_TOKEN_LIFETIME,
    "AUTH_HEADER_TYPES": ("JWT",),
    # It is recommended that you set BASEROW_JWT_SIGNING_KEY so it is independent
    # from the Django SECRET_KEY. This will make changing the signing key used for
    # tokens easier in the event that it is compromised.
    "SIGNING_KEY": os.getenv("BASEROW_JWT_SIGNING_KEY") or os.getenv("SECRET_KEY"),
    "USER_AUTHENTICATION_RULE": lambda user: user is not None,
}

# Encrypts the secrets Baserow stores to send to other services, such as the
# tokens of MCP servers. Independent from SECRET_KEY, which only derives the key
# while this isn't set. Old keys stay in the fallbacks until no secret uses them.
BASEROW_ENCRYPTION_KEY = (os.getenv("BASEROW_ENCRYPTION_KEY") or "").strip()
BASEROW_ENCRYPTION_KEY_FALLBACKS = _read_keys("BASEROW_ENCRYPTION_KEY_FALLBACKS")
# Also encrypts the columns that earlier releases stored as plain text.
BASEROW_ENCRYPT_ALL_SECRETS = str_to_bool(
    os.getenv("BASEROW_ENCRYPT_ALL_SECRETS") or "false"
)
if BASEROW_ENCRYPT_ALL_SECRETS and not BASEROW_ENCRYPTION_KEY:
    raise ImproperlyConfigured(
        "BASEROW_ENCRYPT_ALL_SECRETS needs BASEROW_ENCRYPTION_KEY. Set it on every "
        "Baserow service and back it up: the secrets can't be read without it."
    )

SPECTACULAR_SETTINGS = {
    "TITLE": "Baserow API spec",
    "DESCRIPTION": "For more information about our REST API, please visit "
    "[this page](https://baserow.io/docs/apis%2Frest-api).\n\n"
    "For more information about our deprecation policy, please visit "
    "[this page](https://baserow.io/docs/apis%2Fdeprecations).",
    "CONTACT": {"url": "https://baserow.io/contact"},
    "LICENSE": {
        "name": "MIT",
        "url": "https://github.com/baserow/baserow/blob/develop/LICENSE",
    },
    "VERSION": "3.0.2",
    "SERVE_INCLUDE_SCHEMA": False,
    "REDOC_DIST": f"./{sidecar_version}",
    "TAGS": [
        {"name": "Settings"},
        {"name": "User"},
        {"name": "User files"},
        {"name": "Workspaces"},
        {"name": "Workspace invitations"},
        {"name": "Templates"},
        {"name": "Trash"},
        {"name": "Applications"},
        {"name": "Snapshots"},
        {"name": "Jobs"},
        {"name": "Integrations"},
        {"name": "User sources"},
        {"name": "Database tables"},
        {"name": "Database table fields"},
        {"name": "Database table views"},
        {"name": "Database table view filters"},
        {"name": "Database table view sortings"},
        {"name": "Database table view decorations"},
        {"name": "Database table view groupings"},
        {"name": "Database table view export"},
        {"name": "Database table grid view"},
        {"name": "Database table gallery view"},
        {"name": "Database table form view"},
        {"name": "Database table kanban view"},
        {"name": "Database table calendar view"},
        {"name": "Database table rows"},
        {"name": "Database table export"},
        {"name": "Database table webhooks"},
        {"name": "Database tokens"},
        {"name": "Builder pages"},
        {"name": "Builder elements"},
        {"name": "Builder domains"},
        {"name": "Builder public"},
        {"name": "Builder data sources"},
        {"name": "Builder workflow actions"},
        {"name": "Builder theme"},
        {"name": "Admin"},
    ],
    "ENUM_NAME_OVERRIDES": {
        "NumberDecimalPlacesEnum": [
            (0, "1"),
            (1, "1.0"),
            (2, "1.00"),
            (3, "1.000"),
            (4, "1.0000"),
            (5, "1.00000"),
        ],
        "ViewTypesEnum": [
            "grid",
            "gallery",
            "form",
            "kanban",
            "calendar",
        ],
        "FieldTypesEnum": [
            "text",
            "long_text",
            "url",
            "email",
            "number",
            "rating",
            "boolean",
            "date",
            "last_modified",
            "created_on",
            "link_row",
            "file",
            "single_select",
            "multiple_select",
            "phone_number",
            "formula",
            "count",
            "lookup",
            "url",
        ],
        "ViewFilterTypesEnum": [
            "equal",
            "not_equal",
            "filename_contains",
            "has_file_type",
            "files_lower_than",
            "contains",
            "contains_not",
            "length_is_lower_than",
            "higher_than",
            "lower_than",
            "date_equal",
            "date_before",
            "date_after",
            "date_not_equal",
            "date_equals_today",
            "date_equals_days_ago",
            "date_equals_week",
            "date_equals_month",
            "date_equals_day_of_month",
            "date_equals_year",
            "single_select_equal",
            "single_select_not_equal",
            "link_row_has",
            "link_row_has_not",
            "boolean",
            "empty",
            "not_empty",
            "multiple_select_has",
            "multiple_select_has_not",
        ],
        "EventTypesEnum": ["rows.created", "rows.updated", "rows.deleted"],
        "UserTemplateStateEnum": "baserow.core.models.UserTemplateState.choices",
    },
}

BASEROW_FILE_UPLOAD_SIZE_LIMIT_MB = int(
    Decimal(os.getenv("BASEROW_FILE_UPLOAD_SIZE_LIMIT_MB", 1024 * 1024)) * 1024 * 1024
)  # ~1TB by default

# The max size of a JSON or form encoded request body.
_body_limit_mb = os.getenv("BASEROW_REQUEST_BODY_SIZE_LIMIT_MB", "").strip()
DATA_UPLOAD_MAX_MEMORY_SIZE = (
    int(Decimal(_body_limit_mb) * 1024 * 1024) if _body_limit_mb else None
)
if DATA_UPLOAD_MAX_MEMORY_SIZE is not None and DATA_UPLOAD_MAX_MEMORY_SIZE <= 0:
    raise ImproperlyConfigured(
        "BASEROW_REQUEST_BODY_SIZE_LIMIT_MB must be greater than zero. Unset it "
        "to allow request bodies of any size."
    )

FILE_UPLOAD_ACTIVE_CONTENT_POLICY = os.getenv(
    "BASEROW_FILE_UPLOAD_ACTIVE_CONTENT_POLICY", "download"
).lower()
if FILE_UPLOAD_ACTIVE_CONTENT_POLICY not in ("download", "block"):
    raise ImproperlyConfigured(
        "BASEROW_FILE_UPLOAD_ACTIVE_CONTENT_POLICY must be set to "
        "'download' or 'block'."
    )

BASEROW_OPENAI_UPLOADED_FILE_SIZE_LIMIT_MB = int(
    os.getenv("BASEROW_OPENAI_UPLOADED_FILE_SIZE_LIMIT_MB", 512)
)

# Allows accessing and setting values on a dictionary like an object. Using this
# we can pass plugin authors and other functions a `settings` object which can modify
# the settings like they expect (settings.SETTING = 'test') etc.


class AttrDict(dict):
    def __getattr__(self, item):
        return super().__getitem__(item)

    def __setattr__(self, item, value):
        globals()[item] = value

    def __setitem__(self, key, value):
        globals()[key] = value


BASE_FILE_STORAGE = "django.core.files.storage.FileSystemStorage"

AWS_STORAGE_ENABLED = os.getenv("AWS_STORAGE_BUCKET_NAME", "") != ""
GOOGLE_STORAGE_ENABLED = os.getenv("GS_BUCKET_NAME", "") != ""
AZURE_STORAGE_ENABLED = os.getenv("AZURE_ACCOUNT_NAME", "") != ""

ALL_STORAGE_ENABLED_VARS = [
    AZURE_STORAGE_ENABLED,
    GOOGLE_STORAGE_ENABLED,
    AWS_STORAGE_ENABLED,
]
if sum(ALL_STORAGE_ENABLED_VARS) > 1:
    raise ImproperlyConfigured(
        "You have enabled more than one user file storage backend, please make sure "
        "you set only one of AWS_ACCESS_KEY_ID, GS_BUCKET_NAME and AZURE_ACCOUNT_NAME."
    )

if AWS_STORAGE_ENABLED:
    BASE_FILE_STORAGE = "storages.backends.s3boto3.S3Boto3Storage"
    AWS_S3_FILE_OVERWRITE = False
    # This is needed to write the media file in a single call to `files_zip.writestr`
    # as described here: https://github.com/kobotoolbox/kobocat/issues/475
    AWS_S3_FILE_BUFFER_SIZE = BASEROW_FILE_UPLOAD_SIZE_LIMIT_MB
    set_settings_from_env_if_present(
        AttrDict(vars()),
        [
            "AWS_S3_SESSION_PROFILE",
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_STORAGE_BUCKET_NAME",
            Setting(
                "AWS_S3_OBJECT_PARAMETERS",
                parser=json.loads,
                default={
                    "CacheControl": "max-age=86400",
                },
            ),
            Setting("AWS_DEFAULT_ACL", default="public-read"),
            Setting("AWS_QUERYSTRING_AUTH", parser=str_to_bool),
            # A larger file is read into a temporary file instead of into memory.
            Setting("AWS_S3_MAX_MEMORY_SIZE", parser=int, default=10 * 1024 * 1024),
            Setting("AWS_QUERYSTRING_EXPIRE", parser=int),
            "AWS_S3_URL_PROTOCOL",
            "AWS_S3_REGION_NAME",
            "AWS_S3_ENDPOINT_URL",
            "AWS_S3_CUSTOM_DOMAIN",
            "AWS_LOCATION",
            Setting("AWS_IS_GZIPPED", parser=str_to_bool),
            "GZIP_CONTENT_TYPES",
            Setting("AWS_S3_USE_SSL", parser=str_to_bool),
            Setting("AWS_S3_VERIFY", parser=str_to_bool),
            Setting(
                "AWS_SECRET_ACCESS_KEY_FILE_PATH",
                setting_name="AWS_SECRET_ACCESS_KEY",
                parser=read_file,
            ),
            "AWS_S3_ADDRESSING_STYLE",
            Setting("AWS_S3_PROXIES", parser=json.loads),
            "AWS_S3_SIGNATURE_VERSION",
            Setting("AWS_CLOUDFRONT_KEY", parser=lambda s: s.encode("ascii")),
            "AWS_CLOUDFRONT_KEY_ID",
        ],
    )


if GOOGLE_STORAGE_ENABLED:
    from google.oauth2 import service_account

    # See https://django-storages.readthedocs.io/en/latest/backends/gcloud.html for
    # details on what these env variables do

    BASE_FILE_STORAGE = "storages.backends.gcloud.GoogleCloudStorage"
    GS_FILE_OVERWRITE = False
    set_settings_from_env_if_present(
        AttrDict(vars()),
        [
            "GS_BUCKET_NAME",
            "GS_PROJECT_ID",
            Setting("GS_IS_GZIPPED", parser=str_to_bool),
            "GZIP_CONTENT_TYPES",
            Setting("GS_DEFAULT_ACL", default="publicRead"),
            Setting("GS_QUERYSTRING_AUTH", parser=str_to_bool),
            # A larger file is read into a temporary file instead of into memory.
            Setting("GS_MAX_MEMORY_SIZE", parser=int, default=10 * 1024 * 1024),
            Setting("GS_BLOB_CHUNK_SIZE", parser=int),
            Setting("GS_OBJECT_PARAMETERS", parser=json.loads),
            "GS_CUSTOM_ENDPOINT",
            "GS_LOCATION",
            Setting("GS_EXPIRATION", parser=int),
            Setting(
                "GS_CREDENTIALS_FILE_PATH",
                setting_name="GS_CREDENTIALS",
                parser=service_account.Credentials.from_service_account_file,
            ),
        ],
    )

if AZURE_STORAGE_ENABLED:
    BASE_FILE_STORAGE = "storages.backends.azure_storage.AzureStorage"
    AZURE_OVERWRITE_FILES = False
    set_settings_from_env_if_present(
        AttrDict(vars()),
        [
            "AZURE_ACCOUNT_NAME",
            "AZURE_ACCOUNT_KEY",
            Setting(
                "AZURE_ACCOUNT_KEY_FILE_PATH",
                setting_name="AZURE_ACCOUNT_KEY",
                parser=read_file,
            ),
            "AZURE_CONTAINER",
            Setting("AZURE_SSL", parser=str_to_bool),
            Setting("AZURE_UPLOAD_MAX_CONN", parser=int),
            Setting("AZURE_CONNECTION_TIMEOUT_SECS", parser=int),
            Setting("AZURE_URL_EXPIRATION_SECS", parser=int),
            "AZURE_LOCATION",
            "AZURE_ENDPOINT_SUFFIX",
            "AZURE_CUSTOM_DOMAIN",
            "AZURE_CONNECTION_STRING",
            "AZURE_TOKEN_CREDENTIAL",
            "AZURE_CACHE_CONTROL",
            Setting("AZURE_OBJECT_PARAMETERS", parser=json.loads),
            "AZURE_API_VERSION",
        ],
    )

STORAGES = {
    "default": {
        "BACKEND": BASE_FILE_STORAGE,
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

BASEROW_PUBLIC_URL = os.getenv("BASEROW_PUBLIC_URL", "")
if BASEROW_PUBLIC_URL:
    PUBLIC_BACKEND_URL = BASEROW_PUBLIC_URL
    PUBLIC_WEB_FRONTEND_URL = BASEROW_PUBLIC_URL
else:
    PUBLIC_BACKEND_URL = os.getenv("PUBLIC_BACKEND_URL", "http://localhost:8000")
    PUBLIC_WEB_FRONTEND_URL = os.getenv(
        "PUBLIC_WEB_FRONTEND_URL", "http://localhost:3000"
    )


def _canonical_url(url: str) -> str:
    """
    Lowercases the scheme and host and drops a default port, like a browser URL.
    MCP SDK clients send the resource normalized this way, and it's compared as a
    string.
    """

    parsed = urlparse(url.rstrip("/"))
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parsed.port
    if port is not None and (scheme, port) not in (("https", 443), ("http", 80)):
        host = f"{host}:{port}"
    return parsed._replace(scheme=scheme, netloc=host).geturl()


MCP_AUTHORIZATION_SERVER_URL = _canonical_url(PUBLIC_BACKEND_URL)
MCP_RESOURCE_URL = f"{MCP_AUTHORIZATION_SERVER_URL}/mcp"
BASEROW_MCP_OAUTH_CIMD_ENABLED = str_to_bool(
    os.getenv("BASEROW_MCP_OAUTH_CIMD_ENABLED") or "true"
)
BASEROW_MCP_OAUTH_CIMD_ALLOWED_HOSTS = [
    host.strip()
    for host in (os.getenv("BASEROW_MCP_OAUTH_CIMD_ALLOWED_HOSTS") or "*").split(",")
    if host.strip()
]
MCP_REFRESH_TOKEN_EXPIRE_SECONDS = 60 * 60 * 24 * 30
try:
    BASEROW_MCP_OAUTH_TOKEN_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_MCP_OAUTH_TOKEN_RATE_LIMITS") or "30/m,300/h"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_MCP_OAUTH_TOKEN_RATE_LIMITS is invalid. It must be a comma "
        f"separated list of rate limits, for example '30/m,300/h'. {exc}"
    ) from exc
try:
    BASEROW_MCP_OAUTH_AUTHORIZE_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_MCP_OAUTH_AUTHORIZE_RATE_LIMITS") or "30/m,300/h"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_MCP_OAUTH_AUTHORIZE_RATE_LIMITS is invalid. It must be a comma "
        f"separated list of rate limits, for example '30/m,300/h'. {exc}"
    ) from exc
BASEROW_MCP_OAUTH_DCR_ENABLED = str_to_bool(
    os.getenv("BASEROW_MCP_OAUTH_DCR_ENABLED") or "true"
)
try:
    BASEROW_MCP_OAUTH_REGISTRATION_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_MCP_OAUTH_REGISTRATION_RATE_LIMITS") or "10/m,60/h"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_MCP_OAUTH_REGISTRATION_RATE_LIMITS is invalid. It must be a comma "
        f"separated list of rate limits, for example '10/m,60/h'. {exc}"
    ) from exc
MCP_OAUTH_UNUSED_CLIENT_DAYS = 30
# The domain verification token OpenAI shows when submitting the app. It's served
# at /.well-known/openai-apps-challenge.
BASEROW_MCP_OPENAI_APPS_CHALLENGE = (
    os.getenv("BASEROW_MCP_OPENAI_APPS_CHALLENGE") or ""
).strip()
MCP_OAUTH_UNUSED_CIMD_CLIENT_DAYS = 1

# django-oauth-toolkit's migrations declare swappable dependencies on these settings,
# and `migrate` resolves them when it checks for model changes, so they must exist.
OAUTH2_PROVIDER_APPLICATION_MODEL = "oauth2_provider.Application"
OAUTH2_PROVIDER_ACCESS_TOKEN_MODEL = "oauth2_provider.AccessToken"
OAUTH2_PROVIDER_REFRESH_TOKEN_MODEL = "oauth2_provider.RefreshToken"
OAUTH2_PROVIDER_ID_TOKEN_MODEL = "oauth2_provider.IDToken"
OAUTH2_PROVIDER_GRANT_MODEL = "oauth2_provider.Grant"
OAUTH2_PROVIDER_DEVICE_GRANT_MODEL = "oauth2_provider.DeviceGrant"

OAUTH2_PROVIDER = {
    "OAUTH2_VALIDATOR_CLASS": "baserow.core.mcp.oauth.validators.MCPOAuth2Validator",
    "SCOPES": {
        "mcp": "Use Baserow through an MCP endpoint",
        "offline_access": "Ask for a refresh token (always issued)",
    },
    "DEFAULT_SCOPES": ["mcp"],
    "PKCE_REQUIRED": True,
    "COMPLIANT_BCP_RFC9700_PKCE_METHOD": True,
    "COMPLIANT_BCP_RFC9700_AUTHZ_RESPONSE_ISS": True,
    "COMPLIANT_BCP_RFC9700_PASSWORD_GRANT": True,
    "COMPLIANT_BCP_RFC9700_IMPLICIT_GRANT": True,
    "ROTATE_REFRESH_TOKEN": True,
    # Store token hashes only; `/mcp` already looks tokens up by checksum.
    "COMPLIANT_BCP_RFC9700_TOKEN_STORAGE": True,
    "REFRESH_TOKEN_EXPIRE_SECONDS": MCP_REFRESH_TOKEN_EXPIRE_SECONDS,
    # OAuth 2.1 requires detecting refresh token replay for public clients.
    "REFRESH_TOKEN_REUSE_PROTECTION": True,
    "ACCESS_TOKEN_EXPIRE_SECONDS": 3600,
    # The management endpoint isn't mounted, so registration tokens are never used;
    # expiring them lets the cleanup task delete them.
    "DCR_REGISTRATION_TOKEN_EXPIRE_SECONDS": 3600,
    "ALLOW_LOCALHOST_LOOPBACK": True,
    "ALLOWED_REDIRECT_URI_SCHEMES": ["http", "https"],
    "OIDC_ISS_ENDPOINT": MCP_AUTHORIZATION_SERVER_URL,
    # Registration only accepts public clients.
    "OAUTH2_TOKEN_ENDPOINT_AUTH_METHODS_SUPPORTED": ["none"],
    "OAUTH2_GRANT_TYPES_SUPPORTED": ["authorization_code", "refresh_token"],
    "OAUTH2_RESPONSE_TYPES_SUPPORTED": ["code"],
    "OAUTH2_PROTECTED_RESOURCE_IDENTIFIER": MCP_RESOURCE_URL,
    "OAUTH2_PROTECTED_RESOURCE_AUTHORIZATION_SERVERS": [MCP_AUTHORIZATION_SERVER_URL],
    "OAUTH2_PROTECTED_RESOURCE_NAME": "Baserow MCP",
    "DCR_ENABLED": BASEROW_MCP_OAUTH_DCR_ENABLED,
    # MCP clients register before the user signs in, so registration is open.
    # MCPRegistrationView rate-limits it and restricts redirect URIs.
    "DCR_REGISTRATION_PERMISSION_CLASSES": (
        "oauth2_provider.dcr.AllowAllDCRPermission",
    ),
    "CIMD_ENABLED": BASEROW_MCP_OAUTH_CIMD_ENABLED,
    "CIMD_REGISTRATION_PERMISSION_CLASSES": (
        "oauth2_provider.cimd.HostAllowlistCIMDPermission",
    ),
    "CIMD_ALLOWED_HOSTS": BASEROW_MCP_OAUTH_CIMD_ALLOWED_HOSTS,
    "CIMD_METADATA_FETCHER": "baserow.core.mcp.oauth.cimd.MCPMetadataFetcher",
}

BASEROW_EMBEDDED_SHARE_URL = os.getenv("BASEROW_EMBEDDED_SHARE_URL")
if not BASEROW_EMBEDDED_SHARE_URL:
    BASEROW_EMBEDDED_SHARE_URL = PUBLIC_WEB_FRONTEND_URL

BUILDER_PREVIEW_URL = os.getenv("BASEROW_BUILDER_PREVIEW_URL")
if not BUILDER_PREVIEW_URL:
    BUILDER_PREVIEW_URL = PUBLIC_WEB_FRONTEND_URL


def _get_origin_from_url(url):
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


BASEROW_CORS_ALLOWED_CREDENTIAL_ORIGINS = [
    origin
    for origin in {
        _get_origin_from_url(PUBLIC_WEB_FRONTEND_URL),
        _get_origin_from_url(BUILDER_PREVIEW_URL),
    }
    if origin is not None
]

BUILDER_PREVIEW_GRANT_TTL = timedelta(
    seconds=int(os.getenv("BASEROW_BUILDER_PREVIEW_GRANT_TTL_SECONDS", 60 * 30))
)
BUILDER_PREVIEW_HANDOFF_TTL_SECONDS = 60
FRONTEND_COOKIE_PREFIX = os.getenv("BASEROW_FRONTEND_COOKIE_PREFIX", "")

MEDIA_URL_PATH = "/media/"
MEDIA_URL = os.getenv("MEDIA_URL", urljoin(PUBLIC_BACKEND_URL, MEDIA_URL_PATH))

PRIVATE_BACKEND_URL = os.getenv("PRIVATE_BACKEND_URL", "http://backend:8000")
PUBLIC_BACKEND_HOSTNAME = urlparse(PUBLIC_BACKEND_URL).hostname
PUBLIC_WEB_FRONTEND_HOSTNAME = urlparse(PUBLIC_WEB_FRONTEND_URL).hostname
BASEROW_EMBEDDED_SHARE_HOSTNAME = urlparse(BASEROW_EMBEDDED_SHARE_URL).hostname
BUILDER_PREVIEW_HOSTNAME = urlparse(BUILDER_PREVIEW_URL).hostname
MEDIA_URL_HOSTNAME = urlparse(MEDIA_URL).hostname
PRIVATE_BACKEND_HOSTNAME = urlparse(PRIVATE_BACKEND_URL).hostname

if PUBLIC_BACKEND_HOSTNAME:
    ALLOWED_HOSTS.append(PUBLIC_BACKEND_HOSTNAME)

if MEDIA_URL_HOSTNAME:
    ALLOWED_HOSTS.append(MEDIA_URL_HOSTNAME)

if BUILDER_PREVIEW_HOSTNAME:
    ALLOWED_HOSTS.append(BUILDER_PREVIEW_HOSTNAME)

if PRIVATE_BACKEND_HOSTNAME:
    ALLOWED_HOSTS.append(PRIVATE_BACKEND_HOSTNAME)

# Parse BASEROW_EXTRA_PUBLIC_URLS - comma-separated list of additional public URLs
# where Baserow will be accessible. It's the same as the `BASEROW_PUBLIC_URL`, the
# only difference is that the `BASEROW_PUBLIC_URL` is used in emails.
BASEROW_EXTRA_PUBLIC_URLS = os.getenv("BASEROW_EXTRA_PUBLIC_URLS", "")
EXTRA_PUBLIC_BACKEND_HOSTNAMES = []
EXTRA_PUBLIC_WEB_FRONTEND_HOSTNAMES = []

if BASEROW_EXTRA_PUBLIC_URLS:
    extra_urls = [
        url.strip() for url in BASEROW_EXTRA_PUBLIC_URLS.split(",") if url.strip()
    ]

    for url in extra_urls:
        # Validate URL format - must start with http:// or https://
        if not url.startswith(("http://", "https://")):
            print(
                f"WARNING: BASEROW_EXTRA_PUBLIC_URLS contains invalid URL '{url}'. "
                "URLs must start with http:// or https://. Skipping."
            )
            continue

        parsed_url = urlparse(url)
        hostname = parsed_url.hostname

        if not hostname:
            print(f"WARNING: URL '{url}' has no hostname. Skipping.")
            continue

        if hostname not in ALLOWED_HOSTS:
            ALLOWED_HOSTS.append(hostname)
        if hostname not in EXTRA_PUBLIC_BACKEND_HOSTNAMES:
            EXTRA_PUBLIC_BACKEND_HOSTNAMES.append(hostname)
        if hostname not in EXTRA_PUBLIC_WEB_FRONTEND_HOSTNAMES:
            EXTRA_PUBLIC_WEB_FRONTEND_HOSTNAMES.append(hostname)

FROM_EMAIL = os.getenv("FROM_EMAIL", "no-reply@localhost")
# Align Django's built-in senders with the Baserow configured sender so that any
# code relying on Django defaults (e.g. the `Send email` action using instance
# SMTP) uses the configured FROM_EMAIL instead of `webmaster@localhost`.
DEFAULT_FROM_EMAIL = FROM_EMAIL
SERVER_EMAIL = FROM_EMAIL
RESET_PASSWORD_TOKEN_MAX_AGE = 60 * 60 * 2  # 2 hours
CHANGE_EMAIL_TOKEN_MAX_AGE = 60 * 60 * 12  # 12 hours

ROW_PAGE_SIZE_LIMIT = int(os.getenv("BASEROW_ROW_PAGE_SIZE_LIMIT", 200))
BATCH_ROWS_SIZE_LIMIT = int(
    os.getenv("BATCH_ROWS_SIZE_LIMIT", 200)
)  # How many rows can be modified at once.

MAX_FIELD_TEXT_LENGTH = int(os.getenv("BASEROW_MAX_FIELD_TEXT_LENGTH") or 1_000_000)

# Per table, how many rows changed by a dependency cascade (formulas, lookups,
# link row display values in other tables) are broadcast as exact realtime row
# updates. Above the limit subscribers receive a whole-table refresh event
# instead. Zero disables realtime events for dependant rows entirely.
DEPENDANT_ROWS_REALTIME_UPDATE_LIMIT = int(
    os.getenv("BASEROW_DEPENDANT_ROWS_REALTIME_UPDATE_LIMIT", 200)
)

SEARCH_UPDATE_BATCH_SIZE = int(
    os.getenv("BASEROW_SEARCH_UPDATE_BATCH_SIZE", 2000)
)  # How many rows to process per batch in search index updates.

# Maximum count of records considered as a 'small table' during field rule operations.
FIELD_RULE_ROWS_LIMIT = int(os.getenv("FIELD_RULE_ROWS_LIMIT", BATCH_ROWS_SIZE_LIMIT))

# Maximum count of records returned by local baserow data source
INTEGRATION_LOCAL_BASEROW_PAGE_SIZE_LIMIT = int(
    os.getenv("BASEROW_INTEGRATION_LOCAL_BASEROW_PAGE_SIZE_LIMIT", 200)
)
INTEGRATION_LOCAL_BASEROW_BATCH_OPERATION_SIZE_LIMIT = int(
    os.getenv("BASEROW_INTEGRATION_LOCAL_BASEROW_BATCH_OPERATION_SIZE_LIMIT", 1000)
)
INTEGRATION_ALLOW_SMTP_SERVICE_TO_USE_INSTANCE_SETTINGS = str_to_bool(
    os.getenv("BASEROW_INTEGRATION_ALLOW_SMTP_SERVICE_TO_USE_INSTANCE_SETTINGS", "true")
)

# The domain used to generate inbound email addresses for email triggers, e.g.
# "inbound.baserow.io" results in addresses like "{token}@inbound.baserow.io".
# When empty, the email trigger feature is not configured on this instance.
INBOUND_EMAIL_DOMAIN = os.getenv("BASEROW_INBOUND_EMAIL_DOMAIN", "")
# The shared secret the inbound mail server must send in the Authorization
# header when delivering inbound email webhooks to this instance. When empty,
# the inbound email webhook endpoint rejects all requests.
INBOUND_EMAIL_WEBHOOK_SECRET = os.getenv("BASEROW_INBOUND_EMAIL_WEBHOOK_SECRET", "")
# The password the backend authenticates with when deleting handed-over messages
# through the bundled mail server's web API. Empty means the webhook secret is
# used (see `inbound_email_receiver.py`), so one secret configures the whole
# feature; set it to keep the secret that travels in every webhook request out
# of the receiver's credentials.
INBOUND_EMAIL_RECEIVER_PASSWORD = os.getenv(
    "BASEROW_INBOUND_EMAIL_RECEIVER_PASSWORD", ""
)
# The largest raw email, in MB, the bundled inbound mail server accepts. The
# limit itself is enforced by the mail server (see generate-mox-config.sh); it
# is mirrored here so it can be shown next to the trigger's address.
INBOUND_EMAIL_MAX_MESSAGE_SIZE_MB = int(
    os.getenv("BASEROW_INBOUND_EMAIL_MAX_MESSAGE_SIZE_MB") or 25
)
# Where the backend reaches the bundled inbound mail server's web API. Mox keeps
# every accepted message on disk and has no retention setting, so the backend
# deletes each message through this API shortly after receiving its webhook.
# Empty disables that (see `inbound_email_receiver.py`).
INBOUND_EMAIL_RECEIVER_URL = os.getenv("BASEROW_INBOUND_EMAIL_RECEIVER_URL", "").rstrip(
    "/"
)

AUTOMATION_HISTORY_PAGE_SIZE_LIMIT = int(
    os.getenv("BASEROW_AUTOMATION_HISTORY_PAGE_SIZE_LIMIT", 100)
)
AUTOMATION_WORKFLOW_RESPONSE_TIMEOUT_MAX_SECONDS = int(
    os.getenv("BASEROW_AUTOMATION_WORKFLOW_RESPONSE_TIMEOUT_MAX_SECONDS", 20)
)
# The longest a single Wait node may pause a run; a longer wait fails the node
# rather than being shortened. This bounds one node, not the run: the waits of
# a run (and the work between them) still count towards
# AUTOMATION_WORKFLOW_TIMEOUT_HOURS, and the hourly sweep times out a run that
# exceeds it. 6 hours leaves room for a few waits inside the default 24.
AUTOMATION_WAIT_MAX_SECONDS = int(
    os.getenv("BASEROW_AUTOMATION_WAIT_MAX_SECONDS", 6 * 60 * 60)
)
# The largest request body the HTTP trigger accepts. Every accepted body is kept
# in the workflow's history and sample data, so larger ones are refused.
AUTOMATION_HTTP_TRIGGER_MAX_BODY_SIZE_BYTES = int(
    os.getenv("BASEROW_AUTOMATION_HTTP_TRIGGER_MAX_BODY_SIZE_BYTES") or 1024 * 1024
)
# How often one HTTP trigger may be called. Leaving it empty keeps the default;
# a single comma switches the limits off.
try:
    AUTOMATION_HTTP_TRIGGER_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_AUTOMATION_HTTP_TRIGGER_RATE_LIMITS") or "300/m,6000/h"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        "BASEROW_AUTOMATION_HTTP_TRIGGER_RATE_LIMITS must be a comma separated "
        f"list of rate limits, for example '300/m,6000/h'. {exc}"
    ) from exc
_legacy_workflow_rate_limit_max_runs = os.getenv(
    "BASEROW_AUTOMATION_WORKFLOW_RATE_LIMIT_MAX_RUNS"
)
_legacy_workflow_rate_limit_window_seconds = os.getenv(
    "BASEROW_AUTOMATION_WORKFLOW_RATE_LIMIT_CACHE_EXPIRY_SECONDS"
)
_automation_workflow_rate_limits_env = os.getenv(
    "BASEROW_AUTOMATION_WORKFLOW_RATE_LIMITS"
)
_automation_workflow_error_limits_env = os.getenv(
    "BASEROW_AUTOMATION_WORKFLOW_ERROR_LIMITS"
)

if _automation_workflow_rate_limits_env is not None:
    _automation_workflow_rate_limit_values = [
        int(value.strip())
        for value in _automation_workflow_rate_limits_env.split(",")
        if value.strip()
    ]
elif (
    _legacy_workflow_rate_limit_max_runs is not None
    or _legacy_workflow_rate_limit_window_seconds is not None
):
    _automation_workflow_rate_limit_values = [
        int(_legacy_workflow_rate_limit_max_runs or 10),
        int(_legacy_workflow_rate_limit_window_seconds or 5),
    ]
else:
    _automation_workflow_rate_limit_values = [10, 5, 30, 60 * 5, 100, 60 * 60]

if len(_automation_workflow_rate_limit_values) % 2 != 0:
    raise ImproperlyConfigured(
        "BASEROW_AUTOMATION_WORKFLOW_RATE_LIMITS must contain an even number of "
        "comma-separated integers formatted as max_runs,window_seconds pairs."
    )

AUTOMATION_WORKFLOW_RATE_LIMITS = tuple(
    (
        _automation_workflow_rate_limit_values[index],
        _automation_workflow_rate_limit_values[index + 1],
    )
    for index in range(0, len(_automation_workflow_rate_limit_values), 2)
)
AUTOMATION_WORKFLOW_HISTORY_RATE_LIMIT_CACHE_EXPIRY_SECONDS = int(
    os.getenv(
        "BASEROW_AUTOMATION_WORKFLOW_HISTORY_RATE_LIMIT_CACHE_EXPIRY_SECONDS",
        _legacy_workflow_rate_limit_window_seconds or 5,
    )
)
if _automation_workflow_error_limits_env is not None:
    _automation_workflow_error_limit_values = [
        int(value.strip())
        for value in _automation_workflow_error_limits_env.split(",")
        if value.strip()
    ]
else:
    _automation_workflow_error_limit_values = [20, 300]

if len(_automation_workflow_error_limit_values) % 2 != 0:
    raise ImproperlyConfigured(
        "BASEROW_AUTOMATION_WORKFLOW_ERROR_LIMITS must contain an even number of "
        "comma-separated integers formatted as max_errors,window_seconds pairs."
    )

AUTOMATION_WORKFLOW_ERROR_LIMITS = tuple(
    (
        _automation_workflow_error_limit_values[index],
        _automation_workflow_error_limit_values[index + 1],
    )
    for index in range(0, len(_automation_workflow_error_limit_values), 2)
)
AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS = int(
    os.getenv("BASEROW_AUTOMATION_WORKFLOW_MAX_CONSECUTIVE_ERRORS", 5)
)
AUTOMATION_WORKFLOW_TIMEOUT_HOURS = int(
    os.getenv("BASEROW_AUTOMATION_WORKFLOW_TIMEOUT_HOURS", 24)
)
AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS = int(
    os.getenv("BASEROW_AUTOMATION_WORKFLOW_HISTORY_MAX_DAYS", 30)
)
AUTOMATION_WORKFLOW_HISTORY_MAX_ENTRIES = int(
    os.getenv("BASEROW_AUTOMATION_WORKFLOW_HISTORY_MAX_ENTRIES", 200)
)
AUTOMATION_WORKFLOW_HISTORY_MIN_RETENTION_DAYS = int(
    os.getenv("BASEROW_AUTOMATION_WORKFLOW_HISTORY_MIN_RETENTION_DAYS", 2)
)
AUTOMATION_WORKFLOW_HISTORY_CLEANUP_INTERVAL_MINUTES = int(
    os.getenv("BASEROW_AUTOMATION_WORKFLOW_HISTORY_CLEANUP_INTERVAL_MINUTES", 60)
)
# A started run that made no progress (no node started or completed) for this
# many minutes lost its next task (a lost publish or a dead worker) and is
# failed by the stall sweep. Elapsed time cannot tell a lost task from one
# stuck in a queue backlog, so this stays well above a normal backlog. It must
# also stay above the broker's visibility timeout (3600 s by default with
# Redis): a task a hard-killed worker had reserved but not started is only
# redelivered after it, and the run then recovers. 75 minutes is that timeout
# plus the same margin as AUTOMATION_PENDING_NODE_STALE_SECONDS.
AUTOMATION_RUN_STALL_TIMEOUT_MINUTES = int(
    os.getenv("BASEROW_AUTOMATION_RUN_STALL_TIMEOUT_MINUTES", 75)
)
# A started run that made no progress for this many minutes is only counted in
# a warning log, to tell a backed-up queue apart from a lost task.
AUTOMATION_RUN_STALL_WARNING_MINUTES = int(
    os.getenv("BASEROW_AUTOMATION_RUN_STALL_WARNING_MINUTES", 5)
)
AUTOMATION_RUN_STALL_SWEEP_INTERVAL_MINUTES = int(
    os.getenv("BASEROW_AUTOMATION_RUN_STALL_SWEEP_INTERVAL_MINUTES", 5)
)
# The maximum number of node dispatches allowed in a single workflow run.
# This protects against infinite dispatches due to a misconfigured node.
AUTOMATION_MAX_NODE_DISPATCHES_PER_RUN = int(
    os.getenv("BASEROW_AUTOMATION_MAX_NODE_DISPATCHES_PER_RUN", 1000)
)

TRASH_PAGE_SIZE_LIMIT = 200  # How many trash entries can be requested at once.

# How many unique row values can be requested at once.
BASEROW_UNIQUE_ROW_VALUES_SIZE_LIMIT = int(
    os.getenv("BASEROW_UNIQUE_ROW_VALUES_SIZE_LIMIT", 100)
)

# The amount of rows that can be imported when creating a table or data sync.
INITIAL_TABLE_DATA_LIMIT = None
if "INITIAL_TABLE_DATA_LIMIT" in os.environ:
    INITIAL_TABLE_DATA_LIMIT = int(os.getenv("INITIAL_TABLE_DATA_LIMIT"))

BASEROW_INITIAL_CREATE_SYNC_TABLE_DATA_LIMIT = int(
    os.getenv("BASEROW_INITIAL_CREATE_SYNC_TABLE_DATA_LIMIT", 5000)
)

MEDIA_ROOT = os.getenv("MEDIA_ROOT", "/baserow/media")

# Indicates the directory where the user files and user thumbnails are stored.
USER_FILES_DIRECTORY = "user_files"
USER_THUMBNAILS_DIRECTORY = "thumbnails"

EXPORT_FILES_DIRECTORY = "export_files"
EXPORT_CLEANUP_INTERVAL_MINUTES = 5
EXPORT_FILE_EXPIRE_MINUTES = 60

IMPORT_FILES_DIRECTORY = "import_files"

# The interval in minutes that the mentions cleanup job should run. This job will
# remove mentions that are no longer used.
STALE_MENTIONS_CLEANUP_INTERVAL_MINUTES = int(
    os.getenv("BASEROW_STALE_MENTIONS_CLEANUP_INTERVAL_MINUTES", "") or 360
)

# Indicates how frequently the workspace storage should be updated. Once every X number
# of hours.
BASEROW_UPDATE_WORKSPACE_STORAGE_USAGE_HOURS = 24

ONE_AM_CRONTAB_STR = "0 1 * * *"
BASEROW_SEAT_USAGE_JOB_CRONTAB = get_crontab_from_env(
    "BASEROW_SEAT_USAGE_JOB_CRONTAB", default_crontab=ONE_AM_CRONTAB_STR
)

EMAIL_BACKEND = "djcelery_email.backends.CeleryEmailBackend"

if os.getenv("EMAIL_SMTP", ""):
    CELERY_EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    # EMAIL_SMTP_USE_TLS OR EMAIL_SMTP_USE_TLS for backwards compatibility after
    # fixing #448.
    EMAIL_USE_TLS = bool(os.getenv("EMAIL_SMTP_USE_TLS", "")) or bool(
        os.getenv("EMAIL_SMPT_USE_TLS", "")
    )
    EMAIL_HOST = os.getenv("EMAIL_SMTP_HOST", "localhost")
    EMAIL_PORT = os.getenv("EMAIL_SMTP_PORT", "25")
    EMAIL_HOST_USER = os.getenv("EMAIL_SMTP_USER", "")
    EMAIL_HOST_PASSWORD = os.getenv("EMAIL_SMTP_PASSWORD", "")

    EMAIL_USE_SSL = bool(os.getenv("EMAIL_SMTP_USE_SSL", ""))
    if EMAIL_USE_SSL and EMAIL_USE_TLS:
        raise ImproperlyConfigured(
            "EMAIL_SMTP_USE_SSL and EMAIL_SMTP_USE_TLS are "
            "mutually exclusive and both cannot be set at once."
        )

    EMAIL_SSL_CERTFILE = os.getenv("EMAIL_SMTP_SSL_CERTFILE_PATH", None)
    EMAIL_SSL_KEYFILE = os.getenv("EMAIL_SMTP_SSL_KEYFILE_PATH", None)
    # A silent SMTP server would block a threads-pool worker forever.
    EMAIL_TIMEOUT = 60
else:
    CELERY_EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Enable email notifications globally. If disabled, tasks will reset the
# email_scheduled field without sending any emails.
EMAIL_NOTIFICATIONS_ENABLED = str_to_bool(
    os.getenv("BASEROW_EMAIL_NOTIFICATIONS_ENABLED", "true")
)
# The maximum amount of email notifications that can be sent per task. This
# equals the amount of users that will receive an email, since all the
# notifications for a user are sent in one email. If you want to limit the
# number of emails sent per minute, look at MAX_EMAILS_PER_MINUTE.
EMAIL_NOTIFICATIONS_LIMIT_PER_TASK = {
    "instant": int(os.getenv("BASEROW_EMAIL_NOTIFICATIONS_LIMIT_INSTANT", 50)),
    "daily": int(os.getenv("BASEROW_EMAIL_NOTIFICATIONS_LIMIT_DAILY", 1000)),
    "weekly": int(os.getenv("BASEROW_EMAIL_NOTIFICATIONS_LIMIT_WEEKLY", 5000)),
}
# The crontab used to schedule the instant email notifications task.
EMAIL_NOTIFICATIONS_INSTANT_CRONTAB = get_crontab_from_env(
    "BASEROW_EMAIL_NOTIFICATIONS_INSTANT_CRONTAB", default_crontab="* * * * *"
)
# The hour of the day (between 0 and 23) when the daily and weekly email
# notifications task is scheduled, according to the user timezone. Every hour a
# task is scheduled and only the users in the correct timezone will receive an
# email.
EMAIL_NOTIFICATIONS_DAILY_HOUR_OF_DAY = int(
    os.getenv("BASEROW_EMAIL_NOTIFICATIONS_DAILY_HOUR_OF_DAY", 0)
)
# The day of the week when the weekly email notifications task is scheduled,
# according to the user timezone (0: Monday, ..., 6: Sunday).
EMAIL_NOTIFICATIONS_WEEKLY_DAY_OF_WEEK = int(
    os.getenv("BASEROW_EMAIL_NOTIFICATIONS_WEEKLY_DAY_OF_WEEK", 0)
)
# 0 seconds means that the task will not be retried if the limit of users being
# notified is reached. Provide a positive number to enable retries after this many
# seconds.
EMAIL_NOTIFICATIONS_AUTO_RETRY_IF_LIMIT_REACHED_AFTER = (
    int(os.getenv("BASEROW_EMAIL_NOTIFICATIONS_AUTO_RETRY_IF_LIMIT_REACHED_AFTER", 0))
    or None
)

# The maximum number of notifications that are going to be listed in a single email.
# All the additional notifications are going to be included in a single "and x more"
MAX_NOTIFICATIONS_LISTED_PER_EMAIL = int(
    os.getenv("BASEROW_MAX_NOTIFICATIONS_LISTED_PER_EMAIL", 10)
)

# Look into `CeleryEmailBackend` for more information about these settings.
CELERY_EMAIL_CHUNK_SIZE = int(os.getenv("CELERY_EMAIL_CHUNK_SIZE", 10))
# Use a multiple of CELERY_EMAIL_CHUNK_SIZE to have a sensible rate limit.
MAX_EMAILS_PER_MINUTE = int(os.getenv("BASEROW_MAX_EMAILS_PER_MINUTE", 50))
CELERY_EMAIL_TASK_CONFIG = {
    "rate_limit": f"{int(MAX_EMAILS_PER_MINUTE / CELERY_EMAIL_CHUNK_SIZE)}/m",
}

try:
    BASEROW_SEND_VERIFY_EMAIL_RATE_LIMIT = RateLimit.from_string(
        os.getenv("BASEROW_SEND_VERIFY_EMAIL_RATE_LIMIT") or "5/h"
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_SEND_VERIFY_EMAIL_RATE_LIMIT is invalid. It must be a rate "
        f"limit, for example '5/h'. {exc}"
    ) from exc
try:
    BASEROW_SEND_RESET_PASSWORD_EMAIL_RATE_LIMIT = RateLimit.from_string(
        os.getenv("BASEROW_SEND_RESET_PASSWORD_EMAIL_RATE_LIMIT") or "5/h"
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_SEND_RESET_PASSWORD_EMAIL_RATE_LIMIT is invalid. It must be a "
        f"rate limit, for example '5/h'. {exc}"
    ) from exc
# Only applies when BASEROW_THROTTLE_IP_ENABLED is set. Leaving it empty keeps the
# default; a single comma switches the limits off.
try:
    BASEROW_ANONYMOUS_EMAIL_IP_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_ANONYMOUS_EMAIL_IP_RATE_LIMITS") or "5/m,30/h"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_ANONYMOUS_EMAIL_IP_RATE_LIMITS is invalid. It must be a comma "
        f"separated list of rate limits, for example '5/m,30/h'. {exc}"
    ) from exc

# How many logins with a wrong password are accepted per email address, and per client
# IP when BASEROW_THROTTLE_IP_ENABLED is set. The periods are short because the owner of
# the account has to wait as well. Leaving them empty keeps the default; a single comma
# switches the limits off.
try:
    BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS") or "10/m"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_LOGIN_FAILED_ATTEMPTS_RATE_LIMITS is invalid. It must be a comma "
        f"separated list of rate limits, for example '10/m'. {exc}"
    ) from exc
try:
    BASEROW_LOGIN_FAILED_ATTEMPTS_IP_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_LOGIN_FAILED_ATTEMPTS_IP_RATE_LIMITS") or "30/m"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_LOGIN_FAILED_ATTEMPTS_IP_RATE_LIMITS is invalid. It must be a comma "
        f"separated list of rate limits, for example '30/m'. {exc}"
    ) from exc

# The same for the password of a shared link, per shared object, and per client IP when
# BASEROW_THROTTLE_IP_ENABLED is set. Everybody who opens the link shares its limit, so
# it's higher than the one of an account. The one per IP is lower, so that where it
# applies one client doesn't use up the limit of the link.
try:
    BASEROW_SHARED_LINK_FAILED_ATTEMPTS_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_SHARED_LINK_FAILED_ATTEMPTS_RATE_LIMITS") or "30/m"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_SHARED_LINK_FAILED_ATTEMPTS_RATE_LIMITS is invalid. It must be a "
        f"comma separated list of rate limits, for example '30/m'. {exc}"
    ) from exc
try:
    BASEROW_SHARED_LINK_FAILED_ATTEMPTS_IP_RATE_LIMITS = tuple(
        RateLimit.from_string(value.strip())
        for value in (
            os.getenv("BASEROW_SHARED_LINK_FAILED_ATTEMPTS_IP_RATE_LIMITS") or "10/m"
        ).split(",")
        if value.strip()
    )
except ValueError as exc:
    raise ImproperlyConfigured(
        f"BASEROW_SHARED_LINK_FAILED_ATTEMPTS_IP_RATE_LIMITS is invalid. It must be a "
        f"comma separated list of rate limits, for example '10/m'. {exc}"
    ) from exc

login_action_limit_from_env = os.getenv("BASEROW_LOGIN_ACTION_LOG_LIMIT")
BASEROW_LOGIN_ACTION_LOG_LIMIT = (
    RateLimit.from_string(login_action_limit_from_env)
    if login_action_limit_from_env
    else RateLimit(period_in_seconds=60 * 5, number_of_calls=1)
)

# Configurable thumbnails that are going to be generated when a user uploads an image
# file.
USER_THUMBNAILS = {"tiny": [None, 21], "small": [48, 48], "card_cover": [300, 160]}

# The directory that contains the all the templates in JSON format. When for example
# the `sync_templates` management command is called, then the templates in the
# database will be synced with these files.
APPLICATION_TEMPLATES_DIR = os.path.join(BASE_DIR, "../../../templates")
# The template that must be selected when the user first opens the templates select
# modal.
# IF CHANGING KEEP IN SYNC WITH e2e-tests/wait-for-services.sh
DEFAULT_APPLICATION_TEMPLATES = ["project-tracker", "ab_ivory_theme"]
BASEROW_SYNC_TEMPLATES_PATTERN = os.getenv("BASEROW_SYNC_TEMPLATES_PATTERN", None)

MAX_FIELD_LIMIT = int(os.getenv("BASEROW_MAX_FIELD_LIMIT", 600))


# set max events to be returned by every ICal feed. Empty value means no limit.
BASEROW_ICAL_VIEW_MAX_EVENTS = try_int(
    os.getenv("BASEROW_ICAL_VIEW_MAX_EVENTS", None), None
)


# If you change this default please also update the default for the web-frontend found
# in web-frontend/modules/core/module.js:55
HOURS_UNTIL_TRASH_PERMANENTLY_DELETED = int(
    os.getenv("HOURS_UNTIL_TRASH_PERMANENTLY_DELETED", 24 * 3)
)
OLD_TRASH_CLEANUP_CHECK_INTERVAL_MINUTES = 5

DEFAULT_AUTO_FIELD = "django.db.models.AutoField"

# For now force the old os dependant behaviour of file uploads as users might be relying
# on it. See
# https://docs.djangoproject.com/en/3.2/releases/3.0/#new-default-value-for-the-file-upload-permissions-setting
FILE_UPLOAD_PERMISSIONS = None

MAX_FORMULA_STRING_LENGTH = 10000
FORMULA_RANGE_MAX_ITEMS = int(os.getenv("BASEROW_FORMULA_RANGE_MAX_ITEMS", 10000))
MAX_FIELD_REFERENCE_DEPTH = 1000
DONT_UPDATE_FORMULAS_AFTER_MIGRATION = bool(
    os.getenv("DONT_UPDATE_FORMULAS_AFTER_MIGRATION", "")
)
EVERY_TEN_MINUTES = "*/10 * * * *"
PERIODIC_FIELD_UPDATE_TIMEOUT_MINUTES = int(
    os.getenv("BASEROW_PERIODIC_FIELD_UPDATE_TIMEOUT_MINUTES", 9)
)
PERIODIC_FIELD_UPDATE_CRONTAB = get_crontab_from_env(
    "BASEROW_PERIODIC_FIELD_UPDATE_CRONTAB", default_crontab=EVERY_TEN_MINUTES
)
BASEROW_PERIODIC_FIELD_UPDATE_UNUSED_WORKSPACE_INTERVAL_MIN = int(
    os.getenv("BASEROW_PERIODIC_FIELD_UPDATE_UNUSED_WORKSPACE_INTERVAL_MIN", 60)
)
PERIODIC_FIELD_UPDATE_QUEUE_NAME = os.getenv(
    "BASEROW_PERIODIC_FIELD_UPDATE_QUEUE_NAME", "export"
)
# Number of tasks the periodic field update is split into. Defaults to 1 (a single
# task, like the original job); raise it to spread the work across more workers.
PERIODIC_FIELD_UPDATE_BATCH_COUNT = int(
    os.getenv("BASEROW_PERIODIC_FIELD_UPDATE_BATCH_COUNT") or 1
)

BASEROW_WEBHOOKS_MAX_CONSECUTIVE_TRIGGER_FAILURES = int(
    os.getenv("BASEROW_WEBHOOKS_MAX_CONSECUTIVE_TRIGGER_FAILURES", 8)
)
BASEROW_WEBHOOKS_MAX_RETRIES_PER_CALL = int(
    os.getenv("BASEROW_WEBHOOKS_MAX_RETRIES_PER_CALL", 8)
)
BASEROW_WEBHOOKS_MAX_PER_TABLE = int(os.getenv("BASEROW_WEBHOOKS_MAX_PER_TABLE", 20))
BASEROW_WEBHOOKS_MAX_CALL_LOG_ENTRIES = int(
    os.getenv("BASEROW_WEBHOOKS_MAX_CALL_LOG_ENTRIES", 10)
)
BASEROW_WEBHOOKS_REQUEST_TIMEOUT_SECONDS = int(
    os.getenv("BASEROW_WEBHOOKS_REQUEST_TIMEOUT_SECONDS", 5)
)
BASEROW_WEBHOOKS_ALLOW_PRIVATE_ADDRESS = str_to_bool(
    os.getenv("BASEROW_WEBHOOKS_ALLOW_PRIVATE_ADDRESS") or "false"
)
BASEROW_WEBHOOKS_IP_BLACKLIST = [
    ip_network(ip.strip())
    for ip in os.getenv("BASEROW_WEBHOOKS_IP_BLACKLIST", "").split(",")
    if ip.strip() != ""
]
BASEROW_WEBHOOKS_IP_WHITELIST = [
    ip_network(ip.strip())
    for ip in os.getenv("BASEROW_WEBHOOKS_IP_WHITELIST", "").split(",")
    if ip.strip() != ""
]
BASEROW_WEBHOOKS_URL_REGEX_BLACKLIST = [
    re.compile(url_regex.strip())
    for url_regex in os.getenv("BASEROW_WEBHOOKS_URL_REGEX_BLACKLIST", "").split(",")
    if url_regex.strip() != ""
]
BASEROW_WEBHOOKS_URL_CHECK_TIMEOUT_SECS = int(
    os.getenv("BASEROW_WEBHOOKS_URL_CHECK_TIMEOUT_SECS", "10")
)
BASEROW_MAX_WEBHOOK_CALLS_IN_QUEUE_PER_WEBHOOK = (
    int(os.getenv("BASEROW_MAX_WEBHOOK_CALLS_IN_QUEUE_PER_WEBHOOK", "0")) or None
)
BASEROW_WEBHOOKS_BATCH_LIMIT = int(os.getenv("BASEROW_WEBHOOKS_BATCH_LIMIT", 5))
BASEROW_WEBHOOK_ROWS_ENTER_VIEW_BATCH_SIZE = int(
    os.getenv("BASEROW_WEBHOOK_ROWS_ENTER_VIEW_BATCH_SIZE", BATCH_ROWS_SIZE_LIMIT)
)

OAUTH_BACKEND_URL = os.getenv("BASEROW_OAUTH_BACKEND_URL") or PUBLIC_BACKEND_URL

INTEGRATIONS_ALLOW_PRIVATE_ADDRESS = str_to_bool(
    os.getenv("BASEROW_INTEGRATIONS_ALLOW_PRIVATE_ADDRESS") or "false"
)
BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS = str_to_bool(
    os.getenv("BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS") or "true"
)
# The most an HTTP request service will read of an answer, measured while the
# body arrives so an endpoint cannot decide how much memory a worker spends.
# Zero reads it whole, with only the timeout bounding it.
INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES = int(
    os.getenv("BASEROW_INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES") or 32 * 1024 * 1024
)

# Optional installation-wide Google OAuth client; secrets stay on the backend.
GOOGLE_OAUTH_CLIENT_ID = os.getenv("BASEROW_GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("BASEROW_GOOGLE_OAUTH_CLIENT_SECRET", "")

# Where the Slack service posts. Only an environment with no way to reach
# slack.com, the e2e stack for one, points it somewhere else.
INTEGRATIONS_SLACK_API_URL = (
    os.getenv("BASEROW_INTEGRATIONS_SLACK_API_URL") or "https://slack.com/api"
).rstrip("/")

# The Entra app Microsoft integrations sign in through. One per instance: the
# people connecting their account never see it. Without a client id and secret,
# Microsoft accounts can't be connected.
INTEGRATIONS_MICROSOFT_CLIENT_ID = os.getenv(
    "BASEROW_INTEGRATIONS_MICROSOFT_CLIENT_ID", ""
)
INTEGRATIONS_MICROSOFT_CLIENT_SECRET = os.getenv(
    "BASEROW_INTEGRATIONS_MICROSOFT_CLIENT_SECRET", ""
)
# `common` accepts work, school and personal accounts. A single-tenant Entra app
# sets its tenant id, or `organizations` for work and school accounts only.
INTEGRATIONS_MICROSOFT_TENANT = (
    os.getenv("BASEROW_INTEGRATIONS_MICROSOFT_TENANT") or "common"
)
# Only national clouds, or a stub in a stack without access to Microsoft, point
# these somewhere else. Graph scopes are then asked for of that cloud's Graph.
INTEGRATIONS_MICROSOFT_LOGIN_URL = (
    os.getenv("BASEROW_INTEGRATIONS_MICROSOFT_LOGIN_URL")
    or "https://login.microsoftonline.com"
).rstrip("/")
INTEGRATIONS_MICROSOFT_GRAPH_URL = (
    os.getenv("BASEROW_INTEGRATIONS_MICROSOFT_GRAPH_URL")
    or "https://graph.microsoft.com"
).rstrip("/")
# How often one user may start signing in to connect an account to an
# integration, whatever the provider. Each start keeps a pending sign-in in the
# cache for ten minutes.
INTEGRATIONS_OAUTH_START_RATE_LIMITS = (
    RateLimit.from_string("20/m"),
    RateLimit.from_string("200/h"),
)

INTEGRATIONS_PERIODIC_TASK_CRONTAB = crontab(minute="*")
# The minimum amount of minutes the periodic task's "minute" interval
# supports. Self-hosters can run every minute, if they choose to.
INTEGRATIONS_PERIODIC_MINUTE_MIN = int(
    os.getenv("BASEROW_INTEGRATIONS_PERIODIC_MINUTE_MIN") or 1
)

TOTP_ISSUER_NAME = os.getenv("BASEROW_TOTP_ISSUER_NAME", "Baserow")

# ======== WARNING ========
# Please read and understand everything at:
# https://docs.djangoproject.com/en/3.2/ref/settings/#secure-proxy-ssl-header
# before enabling this setting otherwise you can compromise your site’s security.
# This setting will ensure the "next" urls provided by the various paginated API
# endpoints will be returned with https when appropriate.
# If using gunicorn also behind the proxy you might also need to set
# --forwarded-allow-ips='*'. See the following link for more information:
# https://stackoverflow.com/questions/62337379/how-to-append-nginx-ip-to-x-forwarded
# -for-in-kubernetes-nginx-ingress-controller

if bool(os.getenv("BASEROW_ENABLE_SECURE_PROXY_SSL_HEADER", False)):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

DISABLE_ANONYMOUS_PUBLIC_VIEW_WS_CONNECTIONS = bool(
    os.getenv("DISABLE_ANONYMOUS_PUBLIC_VIEW_WS_CONNECTIONS", "")
)

PRESENCE_VISIBLE_USERS = int(os.getenv("BASEROW_PRESENCE_VISIBLE_USERS") or 3)

BASEROW_BACKEND_LOG_LEVEL = os.getenv("BASEROW_BACKEND_LOG_LEVEL", "INFO")
BASEROW_BACKEND_DATABASE_LOG_LEVEL = os.getenv(
    "BASEROW_BACKEND_DATABASE_LOG_LEVEL", "ERROR"
)
BASEROW_OTEL_LOG_LEVEL = os.getenv("BASEROW_OTEL_LOG_LEVEL") or "WARNING"
BASEROW_OTEL_SLOW_REQUEST_THRESHOLD_SECONDS = float(
    os.getenv("BASEROW_OTEL_SLOW_REQUEST_THRESHOLD_SECONDS") or 10
)
BASEROW_OTEL_SLOW_CELERY_TASK_THRESHOLD_SECONDS = float(
    os.getenv("BASEROW_OTEL_SLOW_CELERY_TASK_THRESHOLD_SECONDS") or 60
)

BASEROW_JOB_EXPIRATION_TIME_LIMIT = int(
    os.getenv("BASEROW_JOB_EXPIRATION_TIME_LIMIT", 30 * 24 * 60)  # 30 days
)
BASEROW_JOB_SOFT_TIME_LIMIT = int(
    os.getenv("BASEROW_JOB_SOFT_TIME_LIMIT", 60 * 30)  # 30 minutes
)
BASEROW_JOB_CLEANUP_INTERVAL_MINUTES = int(
    os.getenv("BASEROW_JOB_CLEANUP_INTERVAL_MINUTES", 5)  # 5 minutes
)
BASEROW_ROW_HISTORY_CLEANUP_INTERVAL_MINUTES = int(
    os.getenv("BASEROW_ROW_HISTORY_CLEANUP_INTERVAL_MINUTES", 30)  # 30 minutes
)
BASEROW_ROW_HISTORY_RETENTION_DAYS = int(
    os.getenv("BASEROW_ROW_HISTORY_RETENTION_DAYS", 180)
)
# Delay between a user opening an item and the "last viewed" write, so bursts of
# requests for the same item collapse into one database write.
BASEROW_LAST_VIEWED_DEBOUNCE_SECONDS = int(
    os.getenv("BASEROW_LAST_VIEWED_DEBOUNCE_SECONDS") or 2
)
# Minimum age of a stored "last viewed" value before it is refreshed again.
BASEROW_LAST_VIEWED_UPDATE_INTERVAL_SECONDS = int(
    os.getenv("BASEROW_LAST_VIEWED_UPDATE_INTERVAL_SECONDS") or 60
)
BASEROW_LAST_VIEWED_CLEANUP_INTERVAL_MINUTES = int(
    os.getenv("BASEROW_LAST_VIEWED_CLEANUP_INTERVAL_MINUTES") or 60 * 24
)
BASEROW_MAX_ROW_REPORT_ERROR_COUNT = int(
    os.getenv("BASEROW_MAX_ROW_REPORT_ERROR_COUNT", 30)
)
BASEROW_MAX_SNAPSHOTS_PER_WORKSPACE = int(
    os.getenv("BASEROW_MAX_SNAPSHOTS_PER_WORKSPACE")
    or os.getenv("BASEROW_MAX_SNAPSHOTS_PER_GROUP")
    or 50
)
# Backward-compatible alias for plugins using the former Django setting name.
BASEROW_MAX_SNAPSHOTS_PER_GROUP = BASEROW_MAX_SNAPSHOTS_PER_WORKSPACE
# The most snapshots one application can keep. A negative value means no maximum.
BASEROW_MAX_SNAPSHOTS_PER_APPLICATION = int(
    os.getenv("BASEROW_MAX_SNAPSHOTS_PER_APPLICATION", -1)
)
BASEROW_SNAPSHOT_EXPIRATION_TIME_DAYS = int(
    os.getenv("BASEROW_SNAPSHOT_EXPIRATION_TIME_DAYS", 360)  # 360 days
)
BASEROW_USER_LOG_ENTRY_CLEANUP_INTERVAL_MINUTES = int(
    os.getenv("BASEROW_USER_LOG_ENTRY_CLEANUP_INTERVAL_MINUTES", 60)  # 60 minutes
)
# 61 days to accommodate timezone changes in admin dashboard
BASEROW_USER_LOG_ENTRY_RETENTION_DAYS = int(
    os.getenv("BASEROW_USER_LOG_ENTRY_RETENTION_DAYS", 61)
)
BASEROW_IMPORT_EXPORT_RESOURCE_CLEANUP_INTERVAL_MINUTES = int(
    os.getenv("BASEROW_IMPORT_EXPORT_RESOURCE_CLEANUP_INTERVAL_MINUTES", 5)
)
BASEROW_IMPORT_EXPORT_RESOURCE_REMOVAL_AFTER_DAYS = int(
    os.getenv("BASEROW_IMPORT_EXPORT_RESOURCE_REMOVAL_AFTER_DAYS", 5)
)

# The maximum number of rows that will be exported when exporting a table.
# If `0` then all rows will be exported.
BASEROW_IMPORT_EXPORT_TABLE_ROWS_COUNT_LIMIT = int(
    os.getenv("BASEROW_IMPORT_EXPORT_TABLE_ROWS_COUNT_LIMIT", 0)
)

PERMISSION_MANAGERS = [
    "workspace_role_availability",
    "view_ownership",
    "core",
    "setting_operation",
    "staff",
    "allow_if_template",
    "allow_builder_preview",
    # Must run before `allow_public_builder`, which allows every dispatch on a
    # published builder and would leave hidden elements' actions dispatchable.
    "element_visibility",
    "allow_public_builder",
    "member",
    "token",
    "agent_participation",
    "write_field_values",
    "role",
    "basic",
    "automation_workflow",
    "automation_node",
]

if "baserow_enterprise" not in INSTALLED_APPS:
    PERMISSION_MANAGERS.remove("write_field_values")
    PERMISSION_MANAGERS.remove("role")
if "baserow_premium" not in INSTALLED_APPS:
    PERMISSION_MANAGERS.remove("view_ownership")


OLD_ACTION_CLEANUP_INTERVAL_MINUTES = os.getenv(
    "OLD_ACTION_CLEANUP_INTERVAL_MINUTES", 5
)
MINUTES_UNTIL_ACTION_CLEANED_UP = os.getenv("MINUTES_UNTIL_ACTION_CLEANED_UP", "120")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "console": {
            "format": "%(levelname)s %(asctime)s %(name)s.%(funcName)s:%(lineno)s- %("
            "message)s "
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "console",
        },
    },
    "loggers": {
        "django.db.backends": {
            "handlers": ["console"],
            "level": BASEROW_BACKEND_DATABASE_LOG_LEVEL,
            "propagate": True,
        },
        # Default to ERROR to suppress 429 spam under heavy throttling.
        "django.request": {
            "handlers": ["console"],
            "level": os.getenv("BASEROW_DJANGO_REQUEST_LOG_LEVEL", "ERROR"),
            "propagate": False,
        },
    },
    "root": {
        "handlers": ["console"],
        "level": BASEROW_BACKEND_LOG_LEVEL,
    },
}


# Now incorrectly named old variable, previously we would run `sync_templates` prior
# to starting the gunicorn server in Docker. This variable would prevent that from
# happening. Now we sync_templates in an async job triggered after migration.
# This variable if not true will now stop the async job from being triggered.
SYNC_TEMPLATES_ON_STARTUP = os.getenv("SYNC_TEMPLATES_ON_STARTUP", "true") == "true"
BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION = os.getenv(
    "BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION", None
)

if BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION is None:
    # If the new correctly named environment variable is not set, default to using
    # the old now incorrectly named SYNC_TEMPLATES_ON_STARTUP.
    BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION = SYNC_TEMPLATES_ON_STARTUP
else:
    # The new correctly named environment variable is set, so use that instead of
    # the old.
    BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION = (
        BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION == "true"
    )

BASEROW_SYNC_TEMPLATES_TIME_LIMIT = int(
    os.getenv("BASEROW_SYNC_TEMPLATES_TIME_LIMIT", 60 * 30)
)

APPEND_SLASH = False

BASEROW_DISABLE_MODEL_CACHE = bool(os.getenv("BASEROW_DISABLE_MODEL_CACHE", ""))
BASEROW_NOWAIT_FOR_LOCKS = not bool(
    os.getenv("BASEROW_WAIT_INSTEAD_OF_409_CONFLICT_ERROR", False)
)

BASEROW_PERSONAL_VIEW_LOWEST_ROLE_ALLOWED = (
    os.getenv("BASEROW_PERSONAL_VIEW_LOWEST_ROLE_ALLOWED", "viewer").strip().upper()
)

LICENSE_AUTHORITY_CHECK_TIMEOUT_SECONDS = 10
ADDITIONAL_INFORMATION_TIMEOUT_SECONDS = 10

MAX_NUMBER_CALENDAR_DAYS = 45

MIGRATION_LOCK_ID = os.getenv("BASEROW_MIGRATION_LOCK_ID", 123456)
DEFAULT_SEARCH_MODE = os.getenv("BASEROW_DEFAULT_SEARCH_MODE", "compat")


# Search specific configuration settings.
CELERY_SEARCH_UPDATE_HARD_TIME_LIMIT = int(
    os.getenv("BASEROW_CELERY_SEARCH_UPDATE_HARD_TIME_LIMIT", 60 * 60)  # 1 hour
)
# By default, Baserow will use Postgres full-text as its
# search backend. If the product is installed on a system
# with limited disk space, and less accurate results / degraded
# search performance is acceptable, then switch this setting off.
PG_FULLTEXT_SEARCH_ENABLED = str_to_bool(
    (os.getenv("BASEROW_USE_PG_FULLTEXT_SEARCH", "true"))
)
PG_FULLTEXT_SEARCH_CONFIG = os.getenv("BASEROW_PG_SEARCH_CONFIG", "simple")
PG_FULLTEXT_SEARCH_UPDATE_DATA_THROTTLE_SECONDS = float(
    os.getenv("BASEROW_PG_FULLTEXT_SEARCH_UPDATE_DATA_THROTTLE_SECONDS", 2)  # seconds
)

POSTHOG_PROJECT_API_KEY = os.getenv("POSTHOG_PROJECT_API_KEY", "")
POSTHOG_HOST = os.getenv("POSTHOG_HOST") or None
POSTHOG_ENABLED = bool(POSTHOG_PROJECT_API_KEY)

BASEROW_BUILDER_DOMAINS = os.getenv("BASEROW_BUILDER_DOMAINS", None)
BASEROW_BUILDER_DOMAINS = (
    BASEROW_BUILDER_DOMAINS.split(",") if BASEROW_BUILDER_DOMAINS is not None else []
)

# Indicates whether we are running the tests or not. Set to True in the test.py settings
# file used by pytest.ini
TESTS = False


for plugin in [*BASEROW_BUILT_IN_PLUGINS, *BASEROW_BACKEND_PLUGIN_NAMES]:
    try:
        mod = importlib.import_module(plugin + ".config.settings.settings")
        # The plugin should have a setup function which accepts a 'settings' object.
        # This settings object is an AttrDict shadowing our local variables so the
        # plugin can access the Django settings and modify them prior to startup.
        result = mod.setup(AttrDict(vars()))
    except ImportError as e:
        print("Could not import %s", plugin)
        print(e)


# Libraries that should be lazy-loaded (imported inside functions/methods) to reduce
# memory footprint at startup. If any of these are found in sys.modules during startup,
# a warning will be shown suggesting to either lazy-load them or remove them from this
# list if they're legitimately needed at startup.
BASEROW_LAZY_LOADED_LIBRARIES = [
    "openai",
    "anthropic",
    "mistralai",
    "ollama",
    "jira2markdown",
    "saml2",
    "openpyxl",
    "numpy",
]


SENTRY_BACKEND_DSN = os.getenv("SENTRY_BACKEND_DSN")
SENTRY_DSN = SENTRY_BACKEND_DSN or os.getenv("SENTRY_DSN")

if SENTRY_DSN:
    import sentry_sdk
    import sentry_sdk.integrations as _sentry_integrations
    from loguru import logger
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.scrubber import DEFAULT_DENYLIST, EventScrubber

    from baserow.core.sentry import before_send, redact_private_link_tokens
    from baserow.core.sentry_transport import ConsoleSentryTransport

    # Exclude integrations whose module-level imports are incompatible:
    # - pydantic_ai: sentry-sdk patches ToolManager._call_tool which was
    #   removed in pydantic-ai >= 1.x (now execute_tool_call)

    _sentry_integrations._AUTO_ENABLING_INTEGRATIONS[:] = [
        entry
        for entry in _sentry_integrations._AUTO_ENABLING_INTEGRATIONS
        if "pydantic_ai" not in entry
    ]

    SENTRY_DENYLIST = DEFAULT_DENYLIST + [
        "username",
        "email",
        "name",
        # OAuth token endpoint form fields; the denylist only matches exact keys.
        "code",
        "code_verifier",
        "refresh_token",
        "access_token",
        TEMPLATE_PRIVATE_LINK_TOKEN_HEADER.lower(),
        "private_link_token",
    ]
    sentry_transport = None

    if SENTRY_DSN == "fake":
        logger.info(
            "[SENTRY] Using fake backend Sentry DSN, events will be logged to the "
            "console."
        )
        SENTRY_DSN = "https://public@example.invalid/1"
        sentry_transport = ConsoleSentryTransport()

    # Sample rate for performance tracing (transactions), disabled when the console transport is used
    # (fake DSN in dev) to avoid spamming transaction envelopes to the console.
    sentry_traces_sample_rate = (
        0 if sentry_transport else float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", 0.01))
    )

    # Auto-create Sentry cron monitors for celery beat tasks. Beat dispatches tasks
    # with sentry-monitor-* headers and workers send the check-ins, so both processes
    # need this integration; they all load these settings. Disabled with the console
    # transport (fake DSN in dev) to avoid spamming check-in envelopes to the console.
    sentry_monitor_beat_tasks = not sentry_transport and str_to_bool(
        os.getenv("SENTRY_MONITOR_BEAT_TASKS") or "true"
    )
    # Validate patterns here: sentry-sdk matches them unguarded on every beat
    # dispatch, so one invalid regex would stop all periodic tasks from being sent.
    sentry_exclude_beat_tasks = []
    for task in (os.getenv("SENTRY_EXCLUDE_BEAT_TASKS") or "").split(","):
        task = task.strip()
        if not task:
            continue
        try:
            re.compile(task)
            sentry_exclude_beat_tasks.append(task)
        except re.error:
            logger.warning(f"[SENTRY] Ignoring invalid exclude beat task: {task}")

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[
            DjangoIntegration(signals_spans=False, middleware_spans=False),
            CeleryIntegration(
                monitor_beat_tasks=sentry_monitor_beat_tasks,
                exclude_beat_tasks=sentry_exclude_beat_tasks,
            ),
        ],
        traces_sample_rate=sentry_traces_sample_rate,
        send_default_pii=False,
        before_send=before_send,
        before_send_transaction=redact_private_link_tokens,
        event_scrubber=EventScrubber(recursive=True, denylist=SENTRY_DENYLIST),
        environment=os.getenv("SENTRY_ENVIRONMENT", ""),
        transport=sentry_transport,
    )
else:
    BASEROW_LAZY_LOADED_LIBRARIES.append("sentry_sdk")


def _parse_int_pairs(env_name: str, default: str) -> tuple[tuple[int, int], ...]:
    """
    Read comma-separated ``max_runs,window_seconds`` integer pairs from the
    environment. Unset or empty keeps the default; a single comma means none.

    :param env_name: The environment variable to read.
    :param default: The pairs used when the variable is unset or empty.
    :raises ImproperlyConfigured: When the value isn't positive integers in pairs.
    :return: The pairs, in the given order.
    """

    message = (
        f"{env_name} must contain an even number of comma-separated positive "
        "integers formatted as max_runs,window_seconds pairs."
    )
    try:
        values = [
            int(value)
            for value in (os.getenv(env_name) or default).split(",")
            if value.strip()
        ]
    except ValueError as exc:
        raise ImproperlyConfigured(message) from exc
    if len(values) % 2 or any(value < 1 for value in values):
        raise ImproperlyConfigured(message)
    return tuple(zip(values[::2], values[1::2]))


AGENT_TRIGGER_RATE_LIMITS = _parse_int_pairs(
    "BASEROW_AGENT_TRIGGER_RATE_LIMITS", "10,5,30,300,100,3600"
)
AGENT_TRIGGER_AGENT_RATE_LIMITS = _parse_int_pairs(
    "BASEROW_AGENT_TRIGGER_AGENT_RATE_LIMITS", "20,60,300,3600"
)
# 0 or less lets runs wait without limit.
AGENT_TRIGGER_MAX_QUEUED_RUNS = int(
    os.getenv("BASEROW_AGENT_TRIGGER_MAX_QUEUED_RUNS") or 10
)
# 0 or less lets a trigger set to run in parallel start runs without limit.
AGENT_TRIGGER_MAX_PARALLEL_RUNS = int(
    os.getenv("BASEROW_AGENT_TRIGGER_MAX_PARALLEL_RUNS") or 5
)
AGENT_TRIGGER_MAX_BATCHES_PER_EVENT = max(
    1, int(os.getenv("BASEROW_AGENT_TRIGGER_MAX_BATCHES_PER_EVENT") or 10)
)

# 0 or less is no limit for all three.
BASEROW_AGENT_MAX_ACTIVE_RUNS_PER_WORKSPACE = (
    max(int(os.getenv("BASEROW_AGENT_MAX_ACTIVE_RUNS_PER_WORKSPACE") or 0), 0) or None
)
BASEROW_AGENT_MAX_ACTIVE_RUNS_PER_USER = (
    max(int(os.getenv("BASEROW_AGENT_MAX_ACTIVE_RUNS_PER_USER") or 0), 0) or None
)
BASEROW_AGENT_MAX_ACTIONS_PER_AGENT = (
    max(int(os.getenv("BASEROW_AGENT_MAX_ACTIONS_PER_AGENT") or 0), 0) or None
)

# Deprecated provider connection/model environment variables. Manage providers and
# models under AI providers instead. Keep these settings for compatibility and the
# migrate_ai_provider_settings import command; runtime fallback remains supported.
BASEROW_OPENAI_API_KEY = os.getenv("BASEROW_OPENAI_API_KEY", None)
BASEROW_OPENAI_ORGANIZATION = os.getenv("BASEROW_OPENAI_ORGANIZATION", "") or None
BASEROW_OPENAI_BASE_URL = os.getenv("BASEROW_OPENAI_BASE_URL", None) or None
BASEROW_OPENAI_MODELS = os.getenv("BASEROW_OPENAI_MODELS", "")
BASEROW_OPENAI_MODELS = (
    BASEROW_OPENAI_MODELS.split(",") if BASEROW_OPENAI_MODELS else []
)

BASEROW_OPENROUTER_API_KEY = os.getenv("BASEROW_OPENROUTER_API_KEY", None)
BASEROW_OPENROUTER_ORGANIZATION = (
    os.getenv("BASEROW_OPENROUTER_ORGANIZATION", "") or None
)
BASEROW_OPENROUTER_MODELS = os.getenv("BASEROW_OPENROUTER_MODELS", "")
BASEROW_OPENROUTER_MODELS = (
    BASEROW_OPENROUTER_MODELS.split(",") if BASEROW_OPENROUTER_MODELS else []
)

BASEROW_ANTHROPIC_API_KEY = os.getenv("BASEROW_ANTHROPIC_API_KEY", None)
BASEROW_ANTHROPIC_MODELS = os.getenv("BASEROW_ANTHROPIC_MODELS", "")
BASEROW_ANTHROPIC_MODELS = (
    BASEROW_ANTHROPIC_MODELS.split(",") if BASEROW_ANTHROPIC_MODELS else []
)

BASEROW_MISTRAL_API_KEY = os.getenv("BASEROW_MISTRAL_API_KEY", None)
BASEROW_MISTRAL_MODELS = os.getenv("BASEROW_MISTRAL_MODELS", "")
BASEROW_MISTRAL_MODELS = (
    BASEROW_MISTRAL_MODELS.split(",") if BASEROW_MISTRAL_MODELS else []
)

BASEROW_OLLAMA_HOST = os.getenv("BASEROW_OLLAMA_HOST", None)
BASEROW_OLLAMA_MODELS = os.getenv("BASEROW_OLLAMA_MODELS", "")
BASEROW_OLLAMA_MODELS = (
    BASEROW_OLLAMA_MODELS.split(",") if BASEROW_OLLAMA_MODELS else []
)

BASEROW_TWO_WAY_SYNC_MAX_CONSECUTIVE_FAILURES = int(
    os.getenv("BASEROW_TWO_WAY_SYNC_MAX_CONSECUTIVE_FAILURES", "") or 8
)
BASEROW_TWO_WAY_SYNC_MAX_RETRIES = int(
    os.getenv("BASEROW_TWO_WAY_SYNC_MAX_RETRIES", "") or 3
)

BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE = str_to_bool(
    os.getenv("BASEROW_PREVENT_POSTGRESQL_DATA_SYNC_CONNECTION_TO_DATABASE", "true")
)
BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST = os.getenv(
    "BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST", ""
)
BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST = (
    BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST.split(",")
    if BASEROW_POSTGRESQL_DATA_SYNC_BLACKLIST
    else []
)
BASEROW_POSTGRESQL_DATA_SYNC_STATEMENT_TIMEOUT = int(
    os.getenv("BASEROW_POSTGRESQL_DATA_SYNC_STATEMENT_TIMEOUT", "") or 180
)

# Default compression level for creating zip files. This setting balances the need to
# save resources when compressing media files with the need to save space when
# compressing text files.
BASEROW_DEFAULT_ZIP_COMPRESS_LEVEL = 5

BASEROW_MAX_HEALTHY_CELERY_QUEUE_SIZE = int(
    os.getenv("BASEROW_MAX_HEALTHY_CELERY_QUEUE_SIZE", "") or 10
)

# Development/debugging only. Keep enabled in normal operation: disabling it can break
# features that rely on shared request-local state, beyond changing query performance.
BASEROW_USE_LOCAL_CACHE = str_to_bool(os.getenv("BASEROW_USE_LOCAL_CACHE", "true"))

BASEROW_EMBEDDINGS_API_URL = os.getenv("BASEROW_EMBEDDINGS_API_URL", "")
# An embeddings service on a GPU is faster with more. It accepts at most 256.
BASEROW_EMBEDDINGS_TEXTS_PER_REQUEST = min(
    max(int(os.getenv("BASEROW_EMBEDDINGS_TEXTS_PER_REQUEST", "") or 8), 1), 256
)

# -- CACHALOT SETTINGS --

CACHALOT_TIMEOUT = int(os.getenv("BASEROW_CACHALOT_TIMEOUT", 60 * 60 * 24 * 7))
BASEROW_CACHALOT_ONLY_CACHABLE_TABLES = os.getenv(
    "BASEROW_CACHALOT_ONLY_CACHABLE_TABLES", None
)
BASEROW_CACHALOT_MODE = os.getenv("BASEROW_CACHALOT_MODE", "default")
if BASEROW_CACHALOT_MODE == "full":
    CACHALOT_ONLY_CACHABLE_TABLES = []

elif BASEROW_CACHALOT_ONLY_CACHABLE_TABLES:
    # Please avoid to add tables with more than 50 modifications per minute to this
    # list, as described here:
    # https://django-cachalot.readthedocs.io/en/latest/limits.html
    CACHALOT_ONLY_CACHABLE_TABLES = BASEROW_CACHALOT_ONLY_CACHABLE_TABLES.split(",")
else:
    CACHALOT_ONLY_CACHABLE_TABLES = [
        "auth_user",
        "django_content_type",
        "core_settings",
        "core_userprofile",
        "core_application",
        "core_operation",
        "core_template",
        "core_trashentry",
        "core_workspace",
        "core_workspaceuser",
        "core_workspaceuserinvitation",
        "core_authprovidermodel",
        "core_passwordauthprovidermodel",
        "database_database",
        "database_table",
        "database_field",
        "database_fieldependency",
        "database_linkrowfield",
        "database_selectoption",
        "baserow_premium_license",
        "baserow_premium_licenseuser",
        "baserow_enterprise_role",
        "baserow_enterprise_roleassignment",
        "baserow_enterprise_team",
        "baserow_enterprise_teamsubject",
    ]

# This list will have priority over CACHALOT_ONLY_CACHABLE_TABLES.
BASEROW_CACHALOT_UNCACHABLE_TABLES = os.getenv(
    "BASEROW_CACHALOT_UNCACHABLE_TABLES", None
)

if BASEROW_CACHALOT_UNCACHABLE_TABLES:
    CACHALOT_UNCACHABLE_TABLES = list(
        filter(bool, BASEROW_CACHALOT_UNCACHABLE_TABLES.split(","))
    )

CACHALOT_ENABLED = str_to_bool(os.getenv("BASEROW_CACHALOT_ENABLED", ""))
CACHALOT_CACHE = "cachalot"
CACHALOT_UNCACHABLE_TABLES = [
    "django_migrations",
    "core_action",
    "database_token",
    "baserow_enterprise_auditlogentry",
]


def install_cachalot():
    from baserow.cachalot_patch import patch_cachalot_for_baserow

    global INSTALLED_APPS

    INSTALLED_APPS.append("cachalot")

    patch_cachalot_for_baserow()


if CACHALOT_ENABLED:
    install_cachalot()

    CACHES[CACHALOT_CACHE] = {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": _django_redis_cache_options(),
        "KEY_PREFIX": f"baserow-{CACHALOT_CACHE}-cache",
        "VERSION": VERSION,
    }
# -- END CACHALOT SETTINGS --


BASEROW_DEADLOCK_MAX_RETRIES = max(
    try_int(os.getenv("BASEROW_DEADLOCK_MAX_RETRIES"), 1),
    1,
)
BASEROW_DEADLOCK_INITIAL_BACKOFF = max(
    try_float(os.getenv("BASEROW_DEADLOCK_INITIAL_BACKOFF"), 0.2),
    0.1,
)

# Set to "all" to enable captcha everywhere, or comma-separated contexts like
# "signup,invitations" to enable only in specific places.
BASEROW_ENABLE_CAPTCHA = os.getenv("BASEROW_ENABLE_CAPTCHA", "")
BASEROW_CAPTCHA_PROVIDER = os.getenv("BASEROW_CAPTCHA_PROVIDER", "cloudflare_turnstile")
BASEROW_CLOUDFLARE_TURNSTILE_SITE_KEY = os.getenv(
    "BASEROW_CLOUDFLARE_TURNSTILE_SITE_KEY", ""
)
BASEROW_CLOUDFLARE_TURNSTILE_SECRET_KEY = os.getenv(
    "BASEROW_CLOUDFLARE_TURNSTILE_SECRET_KEY", ""
)

BASEROW_REALTIME_REPLAY_MAX_EVENTS = int(
    os.getenv("BASEROW_REALTIME_REPLAY_MAX_EVENTS", 200)
)

REALTIME_REPLAY_RETENTION_HOURS = int(
    os.getenv("BASEROW_REALTIME_REPLAY_RETENTION_HOURS", 24)
)
if REALTIME_REPLAY_RETENTION_HOURS <= 0:
    raise ImproperlyConfigured(
        "BASEROW_REALTIME_REPLAY_RETENTION_HOURS must be a positive integer."
    )
