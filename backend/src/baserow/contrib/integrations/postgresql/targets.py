"""
Finds the PostgreSQL query service of an object owning one, e.g. a builder data
source or an automation node, through the service target types, so the tables of
its database can be read and its query written for any of them.
"""

from typing import Any

from baserow.contrib.integrations.local_baserow.service_filters.exceptions import (
    ServiceFilterTargetDoesNotExist,
)
from baserow.contrib.integrations.local_baserow.service_filters.handler import (
    get_target_type,
)
from baserow.contrib.integrations.local_baserow.service_filters.registries import (
    ServiceFilterTargetType,
)
from baserow.contrib.integrations.postgresql.models import PostgreSQLQueryService
from baserow.core.handler import CoreHandler
from baserow.core.models import Workspace
from baserow.core.services.exceptions import (
    ServiceImproperlyConfiguredDispatchException,
)
from baserow.core.services.handler import ServiceHandler


def get_postgresql_query_target(
    user, kind: str, owner_id: int, workspace: Workspace | None = None
) -> tuple[ServiceFilterTargetType, Any, PostgreSQLQueryService]:
    """
    Returns an object running a PostgreSQL query, once the user may change it. Its
    database is read with the integration's credentials, which only someone who
    may change the object can use.

    :param user: Who reads the database.
    :param kind: The type of the object, e.g. `builder_data_source`.
    :param owner_id: Its id.
    :param workspace: When given, the workspace the object must belong to.
    :raises ServiceFilterTargetDoesNotExist: When the object can't be found.
    :raises PermissionException: When the user can't change it.
    :raises ServiceImproperlyConfiguredDispatchException: When it doesn't run a
        PostgreSQL query, or its integration can't be used, like a trashed one or
        one of another application, the same way a dispatch refuses it.
    :return: The object's type, the object and its PostgreSQL query service.
    """

    target_type = get_target_type(kind)
    owner = target_type.get_owner(owner_id)
    owner_workspace = target_type.get_workspace(owner)
    if workspace is not None and owner_workspace.id != workspace.id:
        raise ServiceFilterTargetDoesNotExist()

    CoreHandler().check_permissions(
        user,
        target_type.update_operation_type,
        workspace=owner_workspace,
        context=owner,
    )

    service = getattr(owner, "service", None)
    service = service.specific if service is not None else None
    if not isinstance(service, PostgreSQLQueryService):
        raise ServiceImproperlyConfiguredDispatchException(
            "It doesn't run a PostgreSQL query."
        )
    ServiceHandler()._check_service_integration(
        service, application_id=target_type.get_application_id(owner)
    )
    return target_type, owner, service
