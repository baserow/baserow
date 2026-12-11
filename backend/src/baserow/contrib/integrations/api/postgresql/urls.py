from django.urls import path

from .views import (
    PostgreSQLTablesView,
    PostgreSQLTableView,
    PostgreSQLTestConnectionView,
    PostgreSQLTestUnsavedConnectionView,
)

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
    path(
        "target/<str:kind>/<int:owner_id>/tables/",
        PostgreSQLTablesView.as_view(),
        name="tables",
    ),
    path(
        "target/<str:kind>/<int:owner_id>/table/",
        PostgreSQLTableView.as_view(),
        name="table",
    ),
]
