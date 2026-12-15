from django.apps import apps
from django.conf import settings
from django.db import transaction
from django.db.models.signals import (
    class_prepared,
    post_delete,
    post_save,
    pre_delete,
)
from django.dispatch import receiver

from baserow.core.cache import invalidate_cached_settings
from baserow.core.models import Settings, UserProfile
from baserow.core.user.cache import invalidate_cached_user


@receiver(post_save, sender=settings.AUTH_USER_MODEL, dispatch_uid="cache_user_save")
def invalidate_user_cache_on_user_save(sender, instance, **kwargs):
    transaction.on_commit(lambda: invalidate_cached_user(instance.id))


@receiver(post_save, sender=UserProfile, dispatch_uid="cache_profile_save")
def invalidate_user_cache_on_profile_save(sender, instance, **kwargs):
    transaction.on_commit(lambda: invalidate_cached_user(instance.user_id))


@receiver(
    post_delete, sender=settings.AUTH_USER_MODEL, dispatch_uid="cache_user_delete"
)
def invalidate_user_cache_on_user_delete(sender, instance, **kwargs):
    transaction.on_commit(lambda: invalidate_cached_user(instance.id))


@receiver(post_delete, sender=UserProfile, dispatch_uid="cache_profile_delete")
def invalidate_user_cache_on_profile_delete(sender, instance, **kwargs):
    transaction.on_commit(lambda: invalidate_cached_user(instance.user_id))


@receiver(post_save, sender=Settings, dispatch_uid="cache_settings_save")
def invalidate_settings_cache_on_save(sender, **kwargs):
    transaction.on_commit(invalidate_cached_settings)


def _forward_to_concrete_model(sender, signal, **kwargs):
    signal.send(sender=sender._meta.concrete_model, **kwargs)


def _connect_proxy_delete_signals(model):
    if not model._meta.proxy or not getattr(
        model, "filter_proxy_by_content_type", False
    ):
        return

    for signal, name in ((pre_delete, "pre_delete"), (post_delete, "post_delete")):
        signal.connect(
            _forward_to_concrete_model,
            sender=model,
            dispatch_uid=f"polymorphic_proxy_{name}_{model._meta.label}",
        )


def _connect_prepared_proxy_delete_signals(sender, **kwargs):
    _connect_proxy_delete_signals(sender)


def connect_polymorphic_proxy_delete_signals():
    """
    Sends the delete signals of every polymorphic proxy model, such as a service or
    workflow action type, for its concrete model too. Deleting a multi-table child
    also deletes, and signals, its parent row, so the receivers connected to the
    base model ran for every type. A proxy row is deleted alone, and Django only
    signals it for the proxy class. Connected per proxy model, so the other models
    don't pay for it, including the models an app only defines in its `ready`.
    """

    for model in apps.get_models():
        _connect_proxy_delete_signals(model)
    class_prepared.connect(
        _connect_prepared_proxy_delete_signals,
        dispatch_uid="polymorphic_proxy_class_prepared",
    )
