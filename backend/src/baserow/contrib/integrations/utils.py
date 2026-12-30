import time
from typing import Optional
from urllib.parse import SplitResult, urljoin, urlsplit

from django.conf import settings

import requests
from requests import exceptions as request_exceptions
from urllib3.exceptions import (
    DecodeError,
    ProtocolError,
    ReadTimeoutError,
    SSLError,
)

from baserow.core.http_client import (
    DeadlineAdvocateSession,
    DeadlineSession,
    RequestDeadline,
    watch_request,
)
from baserow.core.services.exceptions import (
    RedirectNotAllowedDispatchException,
    ResponseTooLargeDispatchException,
)
from baserow.core.task_limits import task_deadline


def _read_body(response, request_deadline: "RequestDeadline") -> None:
    """
    Pulls the body in with a ceiling on its size and a deadline on how long it
    may take, and hangs up on an endpoint that goes past either.

    Buffering it whole and measuring afterwards is too late: the memory is
    already spent. The size ceiling is on what arrives after decompression, so
    a small answer that unpacks into a big one is caught. The deadline is wall
    clock, unlike the timeout Requests applies, which only starts again on
    every byte: a server sending one every few seconds would otherwise hold
    the dispatch open for as long as it liked, past the lock that guards the
    row.

    :param response: The streamed response.
    :param request_deadline: The request the response belongs to: the body
        must have arrived by its deadline, and its watchdog may hang up mid
        read.
    :raises ResponseTooLargeDispatchException: When the body is larger than the
        ceiling.
    :raises requests.exceptions.Timeout: When it takes longer than the
        deadline, or a single read times out.
    """

    # Read whatever the ceiling is set to. Returning early with the ceiling
    # off would leave the body unread under `stream=True`, so `response.json()`
    # would pull it in later, outside the block that maps a truncated or
    # corrupt answer onto a message the caller can use, and the deadline below
    # would never be armed either.
    max_bytes = settings.INTEGRATIONS_HTTP_MAX_RESPONSE_BYTES or None

    content = bytearray()

    deadline = request_deadline.deadline

    def timed_out():
        return request_deadline.hung_up or time.monotonic() > deadline

    try:
        while True:
            try:
                # `read1` hands back whatever has arrived, however little, so
                # the deadline below is checked as the body comes in. Reading
                # `raw` skips the translation `iter_content` does, so its
                # errors are translated here.
                chunk = response.raw.read1(64 * 1024, decode_content=True)
            except ReadTimeoutError as e:
                raise request_exceptions.Timeout(e) from e
            except ProtocolError as e:
                # The deadline watchdog hanging up the socket can surface here
                # as a broken connection rather than as `read1` simply
                # returning nothing, so it is answered the same way.
                if timed_out():
                    raise request_exceptions.Timeout(e) from e
                raise request_exceptions.ConnectionError(e) from e
            except SSLError as e:
                # `SSLError` subclasses `HTTPError`, the same as
                # `ProtocolError`, not `ProtocolError` itself, so a broken TLS
                # record is not caught by the branch above; the deadline can
                # still be why the connection failed.
                if timed_out():
                    raise request_exceptions.Timeout(e) from e
                raise request_exceptions.SSLError(e) from e
            except DecodeError as e:
                # A compressed body cut off by the watchdog is incomplete, and
                # the decoder says so when `read1` reaches the end of it.
                if timed_out():
                    raise request_exceptions.Timeout(e) from e
                raise request_exceptions.ContentDecodingError(e) from e
            if not chunk:
                break
            content += chunk
            if max_bytes is not None and len(content) > max_bytes:
                raise ResponseTooLargeDispatchException(
                    f"The response is larger than the {max_bytes} bytes this "
                    f"installation accepts."
                )
            if time.monotonic() > deadline:
                raise request_exceptions.Timeout(
                    "The response body did not arrive in time."
                )
        # The watchdog hanging up the socket can also end the loop above: a
        # shut-down connection makes `read1` return an empty chunk, which
        # looks the same here as a body that finished normally, so a body cut
        # short past the deadline is still caught.
        if timed_out():
            raise request_exceptions.Timeout(
                "The response body did not arrive in time."
            )
    finally:
        response.close()

    # What `response.json()` and `response.text` read, so the rest of the
    # dispatch is unchanged.
    response._content = bytes(content)
    response._content_consumed = True


# Enough for http to https to a canonical host to a locale. The deadline is what
# bounds how long a request takes; this only stops an endless chain early.
MAX_REDIRECTS = 10


def _effective_port(parts: SplitResult) -> int | None:
    return parts.port or {"http": 80, "https": 443}.get(parts.scheme)


def _check_redirect_stays_on_host(response: requests.Response) -> None:
    """
    :raises RedirectNotAllowedDispatchException: When the redirect points to
        another host or port, or from https to http.
    """

    current = urlsplit(response.url)
    try:
        target = urlsplit(urljoin(response.url, response.headers["location"]))
        same_host = target.hostname == current.hostname and (
            _effective_port(target) == _effective_port(current)
            # Moving from http to https on the default ports.
            or (
                (current.scheme, target.scheme) == ("http", "https")
                and current.port is None
                and target.port is None
            )
        )
    except ValueError:
        same_host = False
    if not same_host or (current.scheme == "https" and target.scheme != "https"):
        response.close()
        raise RedirectNotAllowedDispatchException(
            "The request was redirected to another server."
        )


def _check_redirect_stays_on_base_url(
    response: requests.Response, base_url: str
) -> None:
    """
    :raises RedirectNotAllowedDispatchException: When the redirect leaves the
        base URL, which the request's key may not be sent outside of.
    """

    from baserow.contrib.integrations.core.http_auth import is_url_on_base_url

    try:
        target = urljoin(response.url, response.headers["location"])
    except ValueError:
        target = ""
    if not is_url_on_base_url(target, base_url):
        response.close()
        raise RedirectNotAllowedDispatchException(
            "The request was redirected outside the base URL of its HTTP "
            "authentication."
        )


def _no_auth(request):
    return request


def send_http_request(
    method: str,
    url: str,
    deadline: float,
    operation_timeout: Optional[float] = None,
    redirects_stay_on_host: bool = False,
    refuse_private_addresses: bool = False,
    send_netrc_credentials: bool = True,
    redirects_stay_on_base_url: Optional[str] = None,
    **kwargs,
) -> requests.Response:
    """
    Sends a request and reads its body, both over by `deadline`, redirects
    included, and returns the final response with its body in.

    :param method: The HTTP method.
    :param url: Where to send it.
    :param deadline: Absolute monotonic deadline, capped at the next task limit.
    :param operation_timeout: The longest a single connect or read may wait,
        when that is shorter than what is left until `deadline`.
    :param redirects_stay_on_host: Only follow a redirect to the same host,
        and never from https to http.
    :param refuse_private_addresses: Check every hop's address even when
        `INTEGRATIONS_ALLOW_PRIVATE_ADDRESS` is on, for URLs a model picks.
    :param send_netrc_credentials: Whether Requests may add the credentials of
        the worker's `.netrc` for a matching host, redirects included.
    :param redirects_stay_on_base_url: Only follow a redirect to this base URL,
        or below it, for a request carrying the key of an HTTP authentication
        integration.
    :param kwargs: Anything else `requests.Session.request` accepts, except
        `timeout`, `stream` and `hooks`, which this function sets itself and
        must not be passed in.
    :return: The final response, its body already read.
    :raises requests.exceptions.Timeout: When the deadline passes.
    :raises requests.exceptions.TooManyRedirects: Past `MAX_REDIRECTS`.
    :raises UnacceptableAddressException: When a hop resolves to an address
        this installation does not allow.
    :raises ResponseTooLargeDispatchException: When a body, the final one or a
        redirect's, is larger than this installation accepts.
    :raises RedirectNotAllowedDispatchException: When `redirects_stay_on_host`
        or `redirects_stay_on_base_url` and a redirect points elsewhere.
    """

    session_class = (
        DeadlineSession
        if settings.INTEGRATIONS_ALLOW_PRIVATE_ADDRESS is True
        and not refuse_private_addresses
        else DeadlineAdvocateSession
    )
    request_deadline = RequestDeadline(task_deadline(deadline))

    def read_redirect_body(response, *args, **hook_kwargs):
        # Requests reads a redirect's body itself before following it, with no
        # deadline and no size ceiling. Hooks run first, so reading it here
        # puts it under both.
        if response.is_redirect:
            _read_body(response, request_deadline)
            if redirects_stay_on_host:
                _check_redirect_stays_on_host(response)
            if redirects_stay_on_base_url is not None:
                _check_redirect_stays_on_base_url(response, redirects_stay_on_base_url)

    with watch_request(request_deadline):
        # Closed on return, the same as `requests.request` does: that only
        # drops the idle connections in the pool, not the one the response is
        # streaming from.
        with session_class() as session:
            session.request_deadline = request_deadline
            session.operation_timeout = operation_timeout
            session.max_redirects = MAX_REDIRECTS
            if not send_netrc_credentials:
                session.send_netrc_credentials = False
                # Requests only looks in `.netrc` when no auth is set.
                session.auth = _no_auth
            response = session.request(
                method=method,
                url=url,
                stream=True,
                hooks={"response": [read_redirect_body]},
                **kwargs,
            )
        # A redirect that ends up the final response was already read by the
        # hook; reading again would find the socket empty.
        if not response._content_consumed:
            _read_body(response, request_deadline)

    return response
