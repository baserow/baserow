from django.contrib.auth.models import AbstractUser
from django.db import transaction
from django.dispatch import receiver

from baserow.contrib.builder.data_sources import signals as data_source_signals
from baserow.contrib.builder.data_sources.models import DataSource
from baserow.contrib.builder.data_sources.operations import (
    ListDataSourcesPageOperationType,
)
from baserow.contrib.builder.pages.models import Page
from baserow.contrib.builder.pages.object_scopes import BuilderPageObjectScopeType
from baserow.contrib.builder.ws.data_sources.tasks import (
    broadcast_data_source_to_permitted_users,
)
from baserow.ws.tasks import broadcast_to_permitted_users


@receiver(data_source_signals.data_source_created)
def data_source_created(
    sender, data_source: DataSource, user: AbstractUser, before_id=None, **kwargs
):
    transaction.on_commit(
        lambda: broadcast_data_source_to_permitted_users.delay(
            data_source.id,
            "data_source_created",
            getattr(user, "web_socket_id", None),
            before_id,
        )
    )


@receiver(data_source_signals.data_source_updated)
def data_source_updated(sender, data_source: DataSource, user: AbstractUser, **kwargs):
    transaction.on_commit(
        lambda: broadcast_data_source_to_permitted_users.delay(
            data_source.id,
            "data_source_updated",
            getattr(user, "web_socket_id", None),
        )
    )


@receiver(data_source_signals.data_source_deleted)
def data_source_deleted(
    sender, data_source_id: int, page: Page, user: AbstractUser, **kwargs
):
    transaction.on_commit(
        lambda: broadcast_to_permitted_users.delay(
            page.builder.workspace_id,
            ListDataSourcesPageOperationType.type,
            BuilderPageObjectScopeType.type,
            page.id,
            {
                "type": "data_source_deleted",
                "data_source_id": data_source_id,
                "page_id": page.id,
            },
            getattr(user, "web_socket_id", None),
        )
    )
