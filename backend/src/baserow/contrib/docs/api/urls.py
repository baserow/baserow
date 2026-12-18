from django.urls import re_path

from .views import DocsPageContentView, DocsPagesView, DocsPageView, OrderDocsPagesView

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
]
