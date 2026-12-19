from django.urls import re_path

from .views import (
    DocsCommentThreadCommentsView,
    DocsCommentThreadView,
    DocsCommentView,
    DocsPageCommentThreadsView,
    DocsPageContentView,
    DocsPagesView,
    DocsPageView,
    OrderDocsPagesView,
)

app_name = "baserow.contrib.docs.api"

urlpatterns = [
    re_path(r"(?P<docs_id>[0-9]+)/pages/$", DocsPagesView.as_view(), name="pages"),
    re_path(
        r"(?P<docs_id>[0-9]+)/pages/order/$",
        OrderDocsPagesView.as_view(),
        name="order_pages",
    ),
    re_path(r"pages/(?P<page_id>[0-9]+)/$", DocsPageView.as_view(), name="page"),
    re_path(
        r"pages/(?P<page_id>[0-9]+)/content/$",
        DocsPageContentView.as_view(),
        name="page_content",
    ),
    re_path(
        r"pages/(?P<page_id>[0-9]+)/comment-threads/$",
        DocsPageCommentThreadsView.as_view(),
        name="page_comment_threads",
    ),
    re_path(
        r"comment-threads/(?P<thread_id>[0-9]+)/$",
        DocsCommentThreadView.as_view(),
        name="comment_thread",
    ),
    re_path(
        r"comment-threads/(?P<thread_id>[0-9]+)/comments/$",
        DocsCommentThreadCommentsView.as_view(),
        name="comment_thread_comments",
    ),
    re_path(
        r"comments/(?P<comment_id>[0-9]+)/$",
        DocsCommentView.as_view(),
        name="comment",
    ),
]
