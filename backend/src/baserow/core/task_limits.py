"""Cooperative limits for synchronous work on a Celery pool thread."""

import math
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

# Only the owning thread may consume a Celery limit or touch its database handles.
_current = threading.local()


@contextmanager
def _bind_checkpoint(check: Callable[[float], float | None]) -> Iterator[None]:
    previous = getattr(_current, "check", None)
    _current.check = check
    try:
        yield
    finally:
        _current.check = previous


def task_checkpoint() -> float | None:
    """
    Raise a reached Celery limit at a safe stopping point. Return the next
    monotonic deadline, or None outside a timed task.
    """
    check = getattr(_current, "check", None)
    return check(time.monotonic()) if check else None


def task_deadline(deadline: float) -> float:
    """Cap a local monotonic deadline at the next task limit."""
    if not math.isfinite(deadline):
        raise ValueError("A deadline must be finite.")
    limit = task_checkpoint()
    return min(deadline, limit) if limit is not None else deadline


def task_timeout(seconds: float) -> float:
    """Cap one positive, finite wait at the time left in this task."""
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("A timeout must be positive and finite.")
    now = time.monotonic()
    check = getattr(_current, "check", None)
    limit = check(now) if check else None
    return min(seconds, limit - now) if limit is not None else seconds


@contextmanager
def use_task_deadline(deadline: float | None) -> Iterator[None]:
    """
    Pass the parent's task_checkpoint() result to a child thread. The child
    raises TimeoutError independently, leaving Celery delivery to the parent.
    """
    if deadline is None:
        yield
        return

    outer = getattr(_current, "check", None)

    def check(now: float) -> float:
        limit = outer(now) if outer else None
        if now >= deadline:
            raise TimeoutError("The parent task's deadline has passed.")
        return min(deadline, limit) if limit is not None else deadline

    with _bind_checkpoint(check):
        task_checkpoint()
        yield
