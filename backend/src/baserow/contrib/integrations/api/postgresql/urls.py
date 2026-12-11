from django.urls import path

from .views import PostgreSQLTestConnectionView, PostgreSQLTestUnsavedConnectionView

app_name = "baserow.contrib.integrations.api.postgresql"

urlpatterns = [
    path(
        "test/",
        PostgreSQLTestUnsavedConnectionView.as_view(),
        name="test_unsaved",
    ),
    path(
        "<int:integration_id>/test/",
        PostgreSQLTestConnectionView.as_view(),
        name="test",
    ),
]
