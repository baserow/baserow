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
