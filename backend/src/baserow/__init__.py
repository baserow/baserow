"""Keep standalone imports such as offline SDK adapters free of Django and Celery."""

__all__ = ["celery_app"]


def __getattr__(name):
    # Celery's '-A baserow' looks for app. Keep the existing public alias too.
    if name in {"app", "celery_app"}:
        from baserow.config import celery_app

        return celery_app
    raise AttributeError(name)
