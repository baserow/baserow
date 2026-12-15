from django.db import models

from django_cte import CTEManager


def get_proxy_content_type_ids(model) -> list[int] | None:
    """
    Returns the content type ids a manager of a polymorphic proxy model must be
    limited to: the proxy and every proxy subclassing it. Proxy models share the
    table of their concrete model, so without this filter `SomeProxy.objects.all()`
    would return the rows of every type.

    :param model: The model the manager belongs to.
    :return: The content type ids, or None when the model isn't a polymorphic
        proxy and the queryset must not be filtered.
    """

    if not model._meta.proxy or not getattr(
        model, "filter_proxy_by_content_type", False
    ):
        return None

    from django.contrib.contenttypes.models import ContentType

    models_to_include, pending = [], [model]
    while pending:
        current = pending.pop()
        if current._meta.proxy and not current._meta.abstract:
            models_to_include.append(current)
        pending.extend(current.__subclasses__())

    return [
        content_type.id
        for content_type in ContentType.objects.get_for_models(
            *models_to_include, for_concrete_models=False
        ).values()
    ]


class ProxyContentTypeManagerMixin:
    """
    Limits the queryset of a polymorphic proxy model to the rows of its own type.
    Models that aren't proxies are left untouched.
    """

    def get_queryset(self):
        queryset = super().get_queryset()
        content_type_ids = get_proxy_content_type_ids(self.model)
        if content_type_ids is not None:
            queryset = queryset.filter(content_type_id__in=content_type_ids)
        return queryset


class ProxyAwareManager(ProxyContentTypeManagerMixin, models.Manager):
    """A plain manager that limits polymorphic proxy models to their own type."""


class ProxyAwareCTEManager(ProxyContentTypeManagerMixin, CTEManager):
    """A CTE manager that limits polymorphic proxy models to their own type."""


def make_trash_manager(trashed, parent=None):
    """
    Constructs a Django Queryset Manager which filters down it's base queryset according
    to the provided parameters.

    We need to use a method to construct a closed class rather than say, __init__
    parameters given to a single base class as Django will init a models managers
    without providing any kwargs breaking things horribly. This way django can init
    the manager without providing any kwargs and it will still filter correctly.

    :param trashed: If true the manager will only return trashed entries, if false then
        only returns non-trashed entries.
    :param parent: If specified will use the trashed column in a related model where
        parent is the name of the FK to the related model.
    :return: A manager with an override get_queryset filtered accordingly.
    """

    filter_kwargs = {}

    if parent is None:
        filter_kwargs["trashed"] = trashed
    else:
        filter_kwargs[f"{parent}__trashed"] = trashed

    class Manager(ProxyContentTypeManagerMixin, CTEManager):
        def get_queryset(self):
            return super().get_queryset().filter(**filter_kwargs)

    return Manager


TrashOnlyManager = make_trash_manager(trashed=True)
NoTrashManager = make_trash_manager(trashed=False)
