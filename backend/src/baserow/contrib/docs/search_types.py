from django.db.models import (
    Case,
    CharField,
    F,
    FloatField,
    Q,
    QuerySet,
    TextField,
    Value,
    When,
)
from django.db.models.functions import (
    Cast,
    Coalesce,
    Greatest,
    JSONObject,
    Lower,
    NullIf,
    StrIndex,
    Substr,
)
from django.utils.translation import gettext

from baserow.core.feature_flags import FF_DOCS, feature_flag_is_enabled
from baserow.core.handler import CoreHandler
from baserow.core.search.data_types import SearchContext
from baserow.core.search.model_search_base import ModelSearchableItemType

from .models import Docs, DocsPage
from .operations import ReadDocsPagesOperationType

# The page text shown under each result, starting a little before the match.
# A page without text has none, which the search results don't accept empty.
DESCRIPTION_LENGTH = 160
DESCRIPTION_LEAD = 40


class DocsPageSearchType(ModelSearchableItemType):
    """
    Finds docs pages by their title or text. Pages whose title matches come
    first.
    """

    type = "docs_page"
    name = "Pages"
    model_class = DocsPage
    priority = 3

    def get_union_values_queryset(
        self, user, workspace, context: SearchContext
    ) -> QuerySet:
        # Selected from the docs, joined to their pages, because the results
        # need a `title` column and the page model already has a `title` field.
        docs = Docs.objects.filter(workspace=workspace, trashed=False)
        docs = CoreHandler().filter_queryset(
            user, ReadDocsPagesOperationType.type, docs, workspace=workspace
        )
        query = context.query
        # Where the shown text starts in the page text, counting from 1.
        description_start = Greatest(
            StrIndex(Lower("pages__text"), Lower(Value(query))) - DESCRIPTION_LEAD,
            1,
        )
        queryset = docs.filter(
            Q(pages__title__icontains=query) | Q(pages__text__icontains=query),
            pages__trashed=False,
        ).annotate(
            search_type=Value(self.type, output_field=TextField()),
            object_id=Cast(F("pages__id"), output_field=TextField()),
            sort_key=F("pages__id"),
            rank=Case(
                When(pages__title__icontains=query, then=Value(1.0)),
                default=Value(0.5),
                output_field=FloatField(),
            ),
            priority=Value(self.priority),
            # The search results don't accept an empty title.
            title=Coalesce(
                NullIf(F("pages__title"), Value("")),
                Value(gettext("Untitled")),
                output_field=TextField(),
            ),
            subtitle=Cast(F("name"), output_field=TextField()),
            payload=JSONObject(
                workspace_id=F("workspace_id"),
                docs_id=F("id"),
                page_id=F("pages__id"),
                description_start=description_start,
                description=NullIf(
                    Substr(
                        F("pages__text"),
                        description_start,
                        DESCRIPTION_LENGTH,
                        output_field=CharField(),
                    ),
                    Value(""),
                ),
            ),
        )
        if not query or not feature_flag_is_enabled(FF_DOCS, user=user):
            queryset = queryset.none()
        return queryset.values(
            "search_type",
            "object_id",
            "sort_key",
            "rank",
            "priority",
            "title",
            "subtitle",
            "payload",
        )
