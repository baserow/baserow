from django.db import models

from rest_framework import serializers

from baserow.contrib.docs.models import DocsPage


class DocsPageListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        # Pages are listed without their content, which can be megabytes. Pages
        # prefetched for the applications list already leave it out.
        if isinstance(data, models.Manager) and "pages" not in getattr(
            data.instance, "_prefetched_objects_cache", {}
        ):
            data = data.defer("content", "text")
        return super().to_representation(data)


class DocsPageSerializer(serializers.ModelSerializer):
    class Meta:
        list_serializer_class = DocsPageListSerializer
        model = DocsPage
        fields = ("id", "docs_id", "title", "order")
        extra_kwargs = {"docs_id": {"read_only": True}}


class CreateDocsPageSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=255, allow_blank=True, default="")


class UpdateDocsPageSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=255, allow_blank=True)


class OrderDocsPagesSerializer(serializers.Serializer):
    page_ids = serializers.ListField(
        child=serializers.IntegerField(), help_text="Page ids in the new order."
    )


# The largest update one request may send, base64 encoded. The editor sends a
# few edits at a time, so only a huge paste comes near it.
MAX_UPDATE_SIZE = 5 * 1024 * 1024


class DocsPageContentResponseSerializer(serializers.Serializer):
    content = serializers.CharField(
        help_text="The Yjs state of the page, base64 encoded."
    )
    image_urls = serializers.DictField(
        child=serializers.URLField(),
        help_text="The current URL of each image file on the page, by file name.",
    )


class DocsPageContentSerializer(serializers.Serializer):
    content = serializers.CharField(
        max_length=MAX_UPDATE_SIZE,
        help_text="The Yjs state or update of the page, base64 encoded.",
    )
