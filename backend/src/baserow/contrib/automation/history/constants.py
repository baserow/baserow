from django.conf import settings
from django.db import models


class HistoryStatusChoices(models.TextChoices):
    SUCCESS = "success"
    ERROR = "error"
    DISABLED = "disabled"
    STARTED = "started"
    # The node ran without doing anything, e.g. a "Go to node" whose
    # condition resolved to false, so no jump was followed.
    SKIPPED = "skipped"
    # The run was stopped on request before all of its nodes were dispatched.
    CANCELLED = "cancelled"
    # Node level only: this attempt of the node failed and another one was
    # scheduled by the node's error policy. The run itself stays "started".
    RETRIED = "retried"
    # Node level only: the node suspended itself (e.g. a "Wait" node) and is
    # resumed at its `resume_at`. The run itself stays "started".
    WAITING = "waiting"


# The automation history cleanup deletes this many runs per transaction.
HISTORY_CLEANUP_BATCH_SIZE = 100

# A run has one node history per node and per iteration. When the runs of a batch
# have this many node histories or more, the history cleanup deletes them this
# many per transaction before the runs, so that no transaction grows with them.
HISTORY_CLEANUP_NODE_HISTORY_BATCH_SIZE = 5000

# How long one pass of the history cleanup keeps starting batches, the rest is
# left for the next pass. A batch and the published-copy cleanup can still run
# after it, so it stays well under the task's time limit.
HISTORY_CLEANUP_TIME_LIMIT_SECONDS = max(settings.CELERY_TASK_SOFT_TIME_LIMIT // 2, 30)
