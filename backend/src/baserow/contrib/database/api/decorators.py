from functools import wraps
from typing import Any, Callable

from baserow.contrib.database.table.cache import is_any_local_table_model_outdated
from baserow.core.cache import local_cache


def rerun_when_fields_changed(func: Callable) -> Callable:
    """
    Decorator that runs an endpoint once more if it failed while the fields of a table
    it reads were being changed. Its rows query waits for that change to finish, and by
    then the columns no longer match the table model it was built with.

    The decorated endpoint must only read, and must not be called in a transaction,
    because the failed query would have broken it.
    """

    @wraps(func)
    def wrapper(*args, **kwargs) -> Any:
        try:
            return func(*args, **kwargs)
        except Exception:
            if not is_any_local_table_model_outdated():
                raise

        local_cache.clear()
        return func(*args, **kwargs)

    return wrapper
