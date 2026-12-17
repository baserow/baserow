from datetime import timedelta
from uuid import uuid4

from django.conf import settings

from loguru import logger

from baserow.celery_singleton_backend import SingletonAutoRescheduleFlag
from baserow.config.celery import app

PURGE_RUN_LOCK_KEY = "permanently_delete_marked_trash_running"


# noinspection PyUnusedLocal
@app.task(
    bind=True,
)
def mark_old_trash_for_permanent_deletion(self):
    from baserow.core.trash.handler import TrashHandler

    TrashHandler.mark_old_trash_for_permanent_deletion()


@app.task(
    bind=True,
)
def permanently_delete_marked_trash(self):
    from baserow.core.trash.handler import TrashHandler

    token = self.request.id or uuid4().hex
    run_lock = SingletonAutoRescheduleFlag(
        PURGE_RUN_LOCK_KEY, timeout=settings.CELERY_TASK_TIME_LIMIT + 60
    )
    if not run_lock.acquire(token):
        logger.info(
            "permanently_delete_marked_trash skipped: the previous run is still "
            "running, the next scheduled run will purge what is left."
        )
        return

    try:
        TrashHandler.permanently_delete_marked_trash()
    finally:
        run_lock.clear_if(token)


# noinspection PyUnusedLocal
@app.on_after_finalize.connect
def setup_period_trash_tasks(sender, **kwargs):
    sender.add_periodic_task(
        timedelta(minutes=settings.OLD_TRASH_CLEANUP_CHECK_INTERVAL_MINUTES),
        mark_old_trash_for_permanent_deletion.s(),
    )
    sender.add_periodic_task(
        timedelta(minutes=settings.OLD_TRASH_CLEANUP_CHECK_INTERVAL_MINUTES),
        permanently_delete_marked_trash.s(),
    )
