"""Shared shapes for stored usage policies and workspace subject options."""

from typing import NotRequired, TypedDict


class UsageSubject(TypedDict):
    """A delegate reference, optionally enriched with a display name for the API."""

    subject_type: str
    subject_id: int
    subject_name: NotRequired[str]


UsagePolicy = list[UsageSubject] | None


class UsageSubjectQueryParams(TypedDict):
    """Validated subject search parameters; pagination fields are optional."""

    application_id: NotRequired[int]
    integration_id: NotRequired[int]
    search: str
    page: NotRequired[int]
    size: NotRequired[int]
