from django.contrib.auth import get_user_model
from django.db import models

from rest_framework import serializers

from baserow.contrib.docs.handler import without_nul
from baserow.contrib.docs.models import DocsComment, DocsCommentThread, DocsPage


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


class TextWithoutNulField(serializers.CharField):
    """
    Pasted text may hold NUL characters that can't be stored, so they're
    dropped instead of failing the request.
    """

    def to_internal_value(self, data):
        if isinstance(data, str):
            data = without_nul(data)
        return super().to_internal_value(data)


class CreateDocsPageSerializer(serializers.Serializer):
    title = TextWithoutNulField(max_length=255, allow_blank=True, default="")


class UpdateDocsPageSerializer(serializers.Serializer):
    title = TextWithoutNulField(max_length=255, allow_blank=True)


class OrderDocsPagesSerializer(serializers.Serializer):
    page_ids = serializers.ListField(
        child=serializers.IntegerField(), help_text="Page ids in the new order."
    )

    def validate_page_ids(self, page_ids):
        if len(set(page_ids)) != len(page_ids):
            raise serializers.ValidationError("Each page can only be listed once.")
        return page_ids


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


class DocsCommentUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = get_user_model()
        fields = ("id", "first_name")


class DocsCommentSerializer(serializers.ModelSerializer):
    user = DocsCommentUserSerializer(read_only=True, allow_null=True)
    edited = serializers.SerializerMethodField(
        help_text="Whether the message was edited after it was posted."
    )

    class Meta:
        model = DocsComment
        fields = (
            "id",
            "thread_id",
            "user",
            "message",
            "created_on",
            "updated_on",
            "edited",
        )
        extra_kwargs = {"thread_id": {"read_only": True}}

    def get_edited(self, comment: DocsComment) -> bool:
        return comment.edited_on is not None


class DocsCommentThreadSerializer(serializers.ModelSerializer):
    resolved = serializers.SerializerMethodField()
    resolved_by = DocsCommentUserSerializer(read_only=True, allow_null=True)
    created_by = DocsCommentUserSerializer(read_only=True, allow_null=True)
    comments = DocsCommentSerializer(many=True, read_only=True)

    class Meta:
        model = DocsCommentThread
        fields = (
            "id",
            "page_id",
            "anchor",
            "quote",
            "resolved",
            "resolved_on",
            "resolved_by",
            "created_on",
            "created_by",
            "updated_on",
            "comments",
        )
        extra_kwargs = {"page_id": {"read_only": True}}

    def get_resolved(self, thread: DocsCommentThread) -> bool:
        return thread.resolved_on is not None


class CreateDocsCommentThreadSerializer(serializers.Serializer):
    anchor = serializers.CharField(
        max_length=10000,
        allow_blank=True,
        default="",
        trim_whitespace=False,
        help_text="Where the commented text is, as the editor encodes it. Empty "
        "for comments on the whole page.",
    )
    quote = TextWithoutNulField(
        allow_blank=True,
        default="",
        trim_whitespace=False,
        help_text="The commented text, cut at 1000 characters.",
    )
    message = serializers.JSONField(
        help_text="The first comment, as a ProseMirror document."
    )


class UpdateDocsCommentThreadSerializer(serializers.Serializer):
    resolved = serializers.BooleanField()


class DocsCommentMessageSerializer(serializers.Serializer):
    message = serializers.JSONField(help_text="The comment, as a ProseMirror document.")
