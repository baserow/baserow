from unittest.mock import patch

from django.conf import settings
from django.core.cache import cache

import pytest

from baserow.celery_singleton_backend import SingletonAutoRescheduleFlag
from baserow.contrib.database.models import Database
from baserow.core.models import TrashEntry
from baserow.core.trash.handler import TrashHandler
from baserow.core.trash.tasks import (
    PURGE_RUN_LOCK_KEY,
    permanently_delete_marked_trash,
)


@pytest.mark.django_db
def test_trash_purge_does_not_start_while_another_purge_is_running(data_fixture):
    user = data_fixture.create_user()
    database = data_fixture.create_database_application(user=user)
    data_fixture.create_database_table(user=user, database=database)
    TrashHandler.trash(user, database.workspace, database, database)
    TrashEntry.objects.update(should_be_permanently_deleted=True)

    running_purge = SingletonAutoRescheduleFlag(PURGE_RUN_LOCK_KEY, timeout=60)
    running_purge.acquire("running-purge")
    try:
        with patch("baserow.core.trash.tasks.logger") as logger:
            permanently_delete_marked_trash.delay()
        logger.info.assert_called_once()
        assert TrashEntry.objects.count() == 1
        assert Database.objects_and_trash.filter(id=database.id).exists()
    finally:
        running_purge.clear_if("running-purge")

    permanently_delete_marked_trash.delay()
    assert not TrashEntry.objects.exists()
    assert not Database.objects_and_trash.filter(id=database.id).exists()
    assert cache.get(PURGE_RUN_LOCK_KEY) is None


@pytest.mark.django_db
def test_trash_purge_holds_its_run_lock_past_its_time_limit():
    lock_ttl_during_run = []

    with patch.object(
        TrashHandler,
        "permanently_delete_marked_trash",
        side_effect=lambda: lock_ttl_during_run.append(cache.ttl(PURGE_RUN_LOCK_KEY)),
    ):
        permanently_delete_marked_trash.delay()

    limit = settings.CELERY_TASK_TIME_LIMIT
    assert limit < lock_ttl_during_run[0] <= limit + 60
