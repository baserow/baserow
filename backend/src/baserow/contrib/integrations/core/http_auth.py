"""
How an HTTP authentication integration adds its key to a request, and keeps it
on the base URL the key was saved for.
"""

import base64
import re
from typing import Dict, Optional, Tuple
from urllib.parse import (
    parse_qsl,
    quote,
    quote_plus,
    unquote,
    urlencode,
    urlsplit,
    urlunsplit,
)

from baserow.contrib.integrations.core.constants import HTTP_AUTH_TYPE

# The characters RFC 9110 allows in a header name (a `token`).
RE_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")

# A URL that names its own scheme, `https://`, rather than a path.
RE_ABSOLUTE_URL = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")

DEFAULT_PORTS = {"http": 80, "https": 443}


class URLNotOnBaseURL(Exception):
    """Raised when a request URL is not on the base URL of its integration."""


def _effective_port(parts) -> Optional[int]:
    """
    :return: The port of the URL, the scheme's default when it names none.
    :raises ValueError: When the port isn't a number in range.
    """

    return parts.port or DEFAULT_PORTS.get(parts.scheme)


def _has_unsafe_characters(url: str) -> bool:
    """
    Backslashes, whitespace and control characters are read differently by
    different URL parsers, so the address checked might not be the one sent.
    """

    return any(c == "\\" or c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url)


def _has_dot_segments(path: str) -> bool:
    """
    `/v1/../admin` starts with `/v1/` but reaches `/admin` once a client or a
    server resolves it, encoded or not. Some servers read a segment up to its
    first `;`, so `/v1/..;/admin` counts as one too.
    """

    decoded = unquote(unquote(path))
    return any(
        segment.split(";", 1)[0] in (".", "..")
        for segment in re.split(r"[/\\]", decoded)
    )


def normalize_base_url(value: str) -> str:
    """
    Checks a base URL and returns it without a trailing slash.

    :param value: The base URL as entered.
    :return: The base URL to store.
    :raises ValueError: When it isn't an http(s) address with a host, or carries
        credentials, a query string, a fragment or dot segments.
    """

    value = (value or "").strip()
    if not value:
        return ""
    if _has_unsafe_characters(value):
        raise ValueError("The base URL contains characters that aren't allowed.")

    parts = urlsplit(value)
    try:
        _effective_port(parts)
    except ValueError as exc:
        raise ValueError("The base URL has an invalid port.") from exc

    if parts.scheme not in DEFAULT_PORTS or not parts.hostname:
        raise ValueError("The base URL must start with http:// or https://.")
    if parts.username is not None or parts.password is not None:
        raise ValueError("The base URL can't contain a username or password.")
    if parts.query or parts.fragment or value.endswith(("?", "#")):
        raise ValueError("The base URL can't contain a query string or fragment.")
    if _has_dot_segments(parts.path):
        raise ValueError("The base URL can't contain `.` or `..` segments.")

    return urlunsplit(
        (parts.scheme.lower(), parts.netloc, parts.path.rstrip("/"), "", "")
    )


def is_url_on_base_url(url: str, base_url: str) -> bool:
    """
    Whether the key of an integration may be sent to `url`: same scheme, host
    and port as the base URL, and a path at or below the base URL's path.

    :param url: An absolute URL.
    :param base_url: The base URL of the integration.
    """

    if not base_url or _has_unsafe_characters(url):
        return False

    try:
        target = urlsplit(url)
        base = urlsplit(base_url)
        same_origin = (
            target.scheme.lower() == base.scheme.lower()
            and target.hostname is not None
            and target.hostname == base.hostname
            and _effective_port(target) == _effective_port(base)
        )
    except ValueError:
        return False

    if not same_origin or target.username is not None or target.password is not None:
        return False
    if _has_dot_segments(target.path):
        return False

    base_path = base.path.rstrip("/")
    return (
        not base_path
        or target.path == base_path
        or target.path.startswith(f"{base_path}/")
    )


def join_url(url: str, base_url: str) -> str:
    """
    Joins a request URL to the base URL of its integration. A path, such as
    `/users` or `users?page=2`, is appended to the base URL. An absolute URL is
    kept as it is, as long as it's on the base URL.

    :param url: The resolved URL of the request.
    :param base_url: The base URL of the integration.
    :return: The URL to send the request to.
    :raises URLNotOnBaseURL: When the URL leads anywhere but the base URL.
    """

    url = (url or "").strip()
    base_url = (base_url or "").rstrip("/")

    if url.startswith("//") or RE_ABSOLUTE_URL.match(url):
        joined = url
    elif not url or url.startswith(("?", "#")):
        joined = f"{base_url}{url}"
    else:
        joined = f"{base_url}/{url.lstrip('/')}"

    # A space, such as in `?q=hello world`, is sent as `%20`, so it's encoded
    # the same way before checking that the URL is on the base URL.
    joined = joined.replace(" ", "%20")

    if not is_url_on_base_url(joined, base_url):
        raise URLNotOnBaseURL()

    return joined


def _without_query_param(url: str, name: str) -> str:
    """
    :return: The URL without any query parameter called `name`, so that the
        key isn't sent next to a value somebody typed in the URL.
    """

    parts = urlsplit(url)
    if not parts.query:
        return url

    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key != name
    ]
    return urlunsplit(parts._replace(query=urlencode(query)))


def _basic_credentials(integration) -> str:
    """
    :return: The `username:password` of basic auth, base64 encoded: the key is
        the password, or the username for APIs that expect it there.
    """

    key = integration.key or ""
    if integration.key_as_username:
        username, password = key, integration.basic_password or ""
    else:
        username, password = integration.username or "", key
    return base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")


def get_key_placement(integration) -> Tuple[str, str]:
    """
    Where an HTTP authentication integration sends its key, without the key.

    :param integration: The `HTTPAuthIntegration`.
    :return: `"header"` or `"query"`, and the header or query parameter name.
    """

    if integration.auth_type == HTTP_AUTH_TYPE.QUERY:
        return "query", integration.key_name
    if integration.auth_type == HTTP_AUTH_TYPE.HEADER:
        return "header", integration.key_name
    return "header", "Authorization"


def apply_http_auth(
    integration,
    url: str,
    headers: Dict[str, str],
    params: Dict[str, str],
) -> Tuple[str, Dict[str, str], Dict[str, str]]:
    """
    Adds the key of an HTTP authentication integration to a request. It wins
    over a header or query parameter of the same name set on the request.

    :param integration: The `HTTPAuthIntegration`.
    :param url: The URL, already joined to the base URL.
    :param headers: The request's headers.
    :param params: The request's query parameters.
    :return: The URL, headers and params to send.
    """

    key = integration.key or ""
    auth_type = integration.auth_type
    place, name = get_key_placement(integration)

    if place == "query":
        params = {k: v for k, v in params.items() if k != name}
        params[name] = key
        return _without_query_param(url, name), headers, params

    header_name = name
    if auth_type == HTTP_AUTH_TYPE.BEARER:
        # `Bearer`, `Token` or another scheme, or the key alone without one.
        scheme = (integration.scheme or "").strip()
        header_value = f"{scheme} {key}" if scheme else key
    elif auth_type == HTTP_AUTH_TYPE.BASIC:
        header_value = f"Basic {_basic_credentials(integration)}"
    else:
        header_value = key

    headers = {k: v for k, v in headers.items() if k.lower() != header_name.lower()}
    headers[header_name] = header_value
    return url, headers, params


HIDDEN_KEY = "[hidden]"


def hide_key(message: str, integration) -> str:
    """
    Removes the key of an integration from a message, such as a failure that
    quotes the URL a query parameter key was sent in.

    :param message: The message.
    :param integration: The `HTTPAuthIntegration` whose key was sent.
    :return: The message, with the key in each form it's sent in replaced.
    """

    key = integration.key or ""
    if not key:
        return message

    forms = {key, quote(key, safe=""), quote_plus(key)}
    if integration.auth_type == HTTP_AUTH_TYPE.BASIC:
        forms.add(_basic_credentials(integration))
    # The longest first, so a form that contains another is replaced whole.
    for form in sorted(forms, key=len, reverse=True):
        message = message.replace(form, HIDDEN_KEY)
    return message
