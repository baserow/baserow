from baserow.config.celery import app


@app.task(bind=True)
def broadcast_data_source_to_permitted_users(
    self,
    data_source_id: int,
    event_type: str,
    ignore_web_socket_id: str | None = None,
    before_id: int | None = None,
) -> None:
    """Render current draft source data for each permitted recipient at send time.

    Reload from the primary database and serialize with each recipient's
    permissions, so cached sample data follows the current integration grants.
    Deleted sources and published copies produce no draft editor event.

    :param data_source_id: The source to reload after the originating commit.
    :param event_type: The WebSocket event name to deliver.
    :param ignore_web_socket_id: The originating connection to skip.
    :param before_id: The insertion position for a source-created event.
    """
    from django.db import DEFAULT_DB_ALIAS

    from baserow.config.db_routers import set_db_alias
    from baserow.contrib.builder.api.data_sources.serializers import (
        DataSourceSerializer,
    )
    from baserow.contrib.builder.data_sources.models import DataSource
    from baserow.contrib.builder.data_sources.operations import (
        ReadDataSourceOperationType,
    )
    from baserow.core.handler import CoreHandler
    from baserow.core.models import WorkspaceUser
    from baserow.core.services.registries import service_type_registry
    from baserow.ws.tasks import broadcast_to_users_individual_payloads

    # Read grants and sample data from the primary after the originating commit.
    set_db_alias(DEFAULT_DB_ALIAS)
    source = (
        DataSource.objects.select_related(
            "page__builder__workspace", "service__integration"
        )
        .filter(id=data_source_id)
        .first()
    )
    if source is None or source.page.builder.workspace_id is None:
        return
    workspace = source.page.builder.workspace
    members = [
        membership.user
        for membership in WorkspaceUser.objects.filter(
            workspace=workspace
        ).select_related("user")
    ]
    permitted = CoreHandler().check_permission_for_multiple_actors(
        members, ReadDataSourceOperationType.type, workspace, context=source
    )
    payloads = {}
    for user in permitted:
        context = {"data_source": source, "user": user}
        serializer = (
            service_type_registry.get_serializer(
                source.service, DataSourceSerializer, context=context
            )
            if source.service
            else DataSourceSerializer(source, context=context)
        )
        payload = {"type": event_type, "data_source": serializer.data}
        if event_type == "data_source_created":
            payload["before_id"] = before_id
        payloads[str(user.id)] = payload
    if payloads:
        broadcast_to_users_individual_payloads(
            payloads, ignore_web_socket_id=ignore_web_socket_id
        )
