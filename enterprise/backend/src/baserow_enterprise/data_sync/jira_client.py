import logging
import math
from typing import Any, Iterator, List, Optional

from atlassian import Jira
from requests.exceptions import HTTPError, RequestException

from advocate.exceptions import UnacceptableAddressException
from baserow.contrib.database.data_sync.exceptions import SyncError
from baserow.contrib.database.data_sync.utils import (
    get_data_sync_blocked_url_error,
    get_data_sync_session,
)
from baserow.core.utils import ChildProgressBuilder

from .models import (
    JIRA_ISSUES_DATA_SYNC_API_TOKEN,
    JIRA_ISSUES_DATA_SYNC_PERSONAL_ACCESS_TOKEN,
    JiraIssuesDataSync,
)

logger = logging.getLogger(__name__)

JIRA_MAX_RESULTS_PER_PAGE = 100

JIRA_NO_ISSUES_ERROR = (
    "No issues found. This is usually because the authentication details are wrong."
)


def _first_error_message(http_error: HTTPError) -> str:
    """Extract the first error message from a Jira HTTP error response."""

    response = http_error.response
    if response is not None:
        try:
            data = response.json()
            messages = data.get("errorMessages", [])
            if messages:
                return messages[0]
        except Exception:
            pass
        return (
            "Could not fetch Jira issues: Jira answered with status "
            f"{response.status_code}."
        )
    return "Could not fetch Jira issues from the provided URL."


def _is_cloud_from_server_info(info: Optional[dict[str, Any]]) -> bool:
    """Detect whether the Jira instance is Cloud based on serverInfo response."""

    if not isinstance(info, dict):
        return False

    deployment_type = info.get("deploymentType")
    if deployment_type == "Cloud":
        return True
    elif deployment_type == "Server":
        return False

    # Jira Cloud uses version numbers >= 1000 (e.g. 1001.0.0),
    # while on-prem/Data Center stays below 1000.
    version = info.get("version", "0")
    try:
        major_version = int(version.split(".")[0])
        if major_version >= 1000:
            return True
    except (ValueError, IndexError):
        pass
    return False


def _create_jira(instance: JiraIssuesDataSync) -> Jira:
    """Create a Jira client with auto-detected cloud/on-prem mode."""

    kwargs = {
        "url": instance.jira_url,
        "cloud": False,
        "timeout": 10,
        # The URL is user configured, so the session must block private addresses
        # unless the setting explicitly allows them (SSRF protection).
        "session": get_data_sync_session(),
    }

    if instance.jira_authentication == JIRA_ISSUES_DATA_SYNC_API_TOKEN:
        kwargs["username"] = instance.jira_username
        kwargs["password"] = instance.jira_api_token
    elif instance.jira_authentication == JIRA_ISSUES_DATA_SYNC_PERSONAL_ACCESS_TOKEN:
        kwargs["token"] = instance.jira_api_token

    jira = Jira(**kwargs)

    try:
        server_info = jira.get_server_info()
        if _is_cloud_from_server_info(server_info):
            jira.cloud = True
    except (HTTPError, RequestException):
        pass
    return jira


def _approximate_total(jira: Jira, jql: str) -> int:
    """Get approximate issue count for Cloud progress tracking."""

    try:
        result = jira.approximate_issue_count(jql)
        if isinstance(result, dict):
            return int(result.get("count") or 0)
        return 0
    except (HTTPError, RequestException) as e:
        logger.debug("Could not fetch Jira approximate count: %s", e)
        return 0


def _iter_pages(jira: Jira, jql: str, fields: str) -> Iterator[dict]:
    """Yield issue pages from Jira, handling cloud/on-prem pagination differences.

    `fields` is the comma separated list of issue fields to request; the Jira API
    always returns `id` and `key` regardless of it.

    On-prem responses include 'total'. For Cloud, we look it up once via
    approximate_issue_count and stamp it onto every page so callers can
    build progress identically for both deployments.
    """

    if jira.cloud:
        total = _approximate_total(jira, jql)
        token: Optional[str] = None
        while True:
            page = jira.enhanced_jql(
                jql,
                fields=fields,
                limit=JIRA_MAX_RESULTS_PER_PAGE,
                nextPageToken=token,
            )
            if not isinstance(page, dict):
                raise SyncError("The request to Jira did not return a valid response.")
            page.setdefault("total", total)
            yield page
            token = page.get("nextPageToken")
            if not token:
                return
    else:
        start = 0
        while True:
            page = jira.jql(
                jql,
                fields=fields,
                start=start,
                limit=JIRA_MAX_RESULTS_PER_PAGE,
            )
            if not isinstance(page, dict):
                raise SyncError("The request to Jira did not return a valid response.")
            yield page
            page_issues = page.get("issues", [])
            start += len(page_issues)
            total = int(page.get("total") or 0)
            # A short page is not the last page: Jira Server caps the page size at
            # `jira.search.views.default.max`, which can be below what we ask for.
            if total <= start or not page_issues:
                return


def fetch_issues(
    instance: JiraIssuesDataSync,
    jql: str,
    fields: List[str],
    progress_builder: Optional[ChildProgressBuilder] = None,
) -> List[dict]:
    """
    Fetch all issues matching a JQL query from a Jira instance, requesting only
    the given issue fields.
    """

    issues: List[dict] = []
    progress = None

    try:
        # Creating the client already probes the server info, so it must be inside
        # the try block to convert a blocked private address into a sync error.
        jira = _create_jira(instance)
        for i, page in enumerate(_iter_pages(jira, jql, ",".join(fields))):
            if progress is None:
                total = int(page.get("total") or 0)
                # Jira Server reports the page size it applied, Cloud doesn't.
                page_size = int(page.get("maxResults") or JIRA_MAX_RESULTS_PER_PAGE)
                child_total = math.ceil(total / page_size) if total else 1
                progress = ChildProgressBuilder.build(
                    progress_builder, child_total=child_total
                )
            progress.increment(by=1)

            page_issues = page.get("issues") or []
            if i == 0 and not page_issues:
                raise SyncError(JIRA_NO_ISSUES_ERROR)
            issues.extend(page_issues)
        return issues
    except SyncError:
        raise
    except UnacceptableAddressException:
        raise SyncError(
            get_data_sync_blocked_url_error(
                "The provided Jira URL is not allowed because it points to a private "
                "address or non-standard port."
            )
        )
    except HTTPError as e:
        raise SyncError(_first_error_message(e))
    except RequestException:
        raise SyncError("Could not fetch Jira issues from the provided URL.")
    finally:
        if progress is None:
            ChildProgressBuilder.build(progress_builder, child_total=1)
