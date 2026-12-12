from django.db import models


class HTTP_METHOD(models.TextChoices):
    GET = "GET", "GET"
    POST = "POST", "POST"
    PUT = "PUT", "PUT"
    DELETE = "DELETE", "DELETE"
    PATCH = "PATCH", "PATCH"
    HEAD = "HEAD", "HEAD"
    OPTIONS = "OPTIONS", "OPTIONS"


class HTTP_AUTH_TYPE(models.TextChoices):
    # `Authorization: <scheme> <key>`, the scheme being `Bearer` by default.
    BEARER = "bearer", "Authorization header"
    HEADER = "header", "Custom header"
    QUERY = "query", "Query parameter"
    BASIC = "basic", "Basic auth"


class BODY_TYPE(models.TextChoices):
    JSON = "json", "JSON"
    FORM = "form", "Form Data"
    RAW = "raw", "Raw"
    NONE = "none", "None"


class RESPONSE_BODY_TYPE(models.TextChoices):
    EMPTY = "empty", "Empty"
    JSON = "json", "JSON"
    TEXT = "text", "Text"


DISALLOWED_WORKFLOW_RESPONSE_HEADERS = frozenset(
    {
        "clear-site-data",
        "content-security-policy",
        "set-cookie",
        "strict-transport-security",
    }
)


# Credentials a caller sends with an HTTP trigger request. They are dropped
# before the request reaches the workflow, so they are never stored in its run
# history or sample data.
HTTP_TRIGGER_DROPPED_REQUEST_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "proxy-authorization",
    }
)


class CSV_FILE_READER_INPUT_TYPE(models.TextChoices):
    FILE = "file", "File"
    CONTENT = "content", "Content"


PERIODIC_INTERVAL_MINUTE = "MINUTE"
PERIODIC_INTERVAL_HOUR = "HOUR"
PERIODIC_INTERVAL_DAY = "DAY"
PERIODIC_INTERVAL_WEEK = "WEEK"
PERIODIC_INTERVAL_MONTH = "MONTH"
PERIODIC_INTERVAL_CHOICES = [
    (PERIODIC_INTERVAL_MINUTE, PERIODIC_INTERVAL_MINUTE),
    (PERIODIC_INTERVAL_HOUR, PERIODIC_INTERVAL_HOUR),
    (PERIODIC_INTERVAL_DAY, PERIODIC_INTERVAL_DAY),
    (PERIODIC_INTERVAL_WEEK, PERIODIC_INTERVAL_WEEK),
    (PERIODIC_INTERVAL_MONTH, PERIODIC_INTERVAL_MONTH),
]

# Services created before the schedule became timezone aware stored their fields
# already converted to UTC, so UTC is the default which keeps them running at
# exactly the same instants.
PERIODIC_TIMEZONE_DEFAULT = "UTC"


# A Wait node either pauses for a number of seconds or until a date and time.
class WAIT_MODE(models.TextChoices):
    DURATION = "duration", "Duration"
    UNTIL = "until", "Until"


# The zone a date and time without an offset is read in, until the node says
# otherwise.
WAIT_TIMEZONE_DEFAULT = "UTC"

# The random delay added after the target of a Wait node in "until" mode is at
# most this fraction of the wait, and at most
# `AUTOMATION_WAIT_UNTIL_JITTER_MAX_SECONDS`.
WAIT_UNTIL_JITTER_FRACTION = 0.1

SMTP_EMAIL_TIMEOUT = 30

# An HTTP data source is dispatched while a page loads, so it waits less than
# the action does.
HTTP_DATA_SOURCE_TIMEOUT_DEFAULT = 10
HTTP_DATA_SOURCE_TIMEOUT_MAX = 30

# The records an HTTP list data source returns per page. The whole response is
# fetched either way, these only bound what a collection element shows at once.
HTTP_DATA_SOURCE_DEFAULT_RESULT_LIMIT = 20
HTTP_DATA_SOURCE_MAX_RESULT_LIMIT = 100

# The items of each list kept in the response an HTTP list data source stores
# when tested: enough to show the shape of the response and choose the list.
HTTP_DATA_SOURCE_SAMPLE_RESPONSE_LIST_LENGTH = 3
