from django.db.models import Q, QuerySet

from baserow.core.object_scopes import (
    ApplicationObjectScopeType,
    WorkspaceObjectScopeType,
)
from baserow.core.registries import ObjectScopeType, object_scope_type_registry

from .models import Docs


class DocsObjectScopeType(ObjectScopeType):
    type = "docs"
    model_class = Docs

    def get_parent_scope(self):
        return object_scope_type_registry.get("application")

    def get_enhanced_queryset(self, include_trash: bool = False) -> QuerySet:
        return self.get_base_queryset(include_trash).select_related("workspace")

    def get_filter_for_scope_type(self, scope_type, scopes):
        if scope_type.type == WorkspaceObjectScopeType.type:
            return Q(workspace__in=[s.id for s in scopes])
        if scope_type.type in (ApplicationObjectScopeType.type, self.type):
            return Q(id__in=[s.id for s in scopes])

        raise TypeError("The given type is not handled.")
