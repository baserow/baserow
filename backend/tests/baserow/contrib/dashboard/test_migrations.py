from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.db.models.query import QuerySet

import pytest


@pytest.mark.once_per_day_in_ci
def test_widget_grid_layout_backfill_resumes_after_a_failed_batch(
    migrator, monkeypatch
):
    migrate_from = [("dashboard", "0003_widget_dashboarddatasource_summarywidget")]
    migrate_to = [("dashboard", "0005_populate_widget_grid_layout")]
    old_state = migrator.migrate(migrate_from)

    ContentType = old_state.apps.get_model("contenttypes", "ContentType")
    Workspace = old_state.apps.get_model("core", "Workspace")
    Dashboard = old_state.apps.get_model("dashboard", "Dashboard")
    Widget = old_state.apps.get_model("dashboard", "Widget")
    SummaryWidget = old_state.apps.get_model("dashboard", "SummaryWidget")

    workspace = Workspace.objects.create(name="Workspace")
    dashboard_content_type = ContentType.objects.get_for_model(Dashboard)
    summary_content_type = ContentType.objects.get_for_model(SummaryWidget)
    other_content_type = ContentType.objects.get_for_model(Widget)
    mixed_dashboard = Dashboard.objects.create(
        workspace=workspace,
        order=1,
        name="Mixed dashboard",
        content_type=dashboard_content_type,
    )
    large_dashboard = Dashboard.objects.create(
        workspace=workspace,
        order=2,
        name="Large dashboard",
        content_type=dashboard_content_type,
    )
    Widget.objects.create(
        dashboard=mixed_dashboard,
        content_type=summary_content_type,
        title="Summary",
        order=1,
    )
    trashed_widget = Widget.objects.create(
        dashboard=mixed_dashboard,
        content_type=other_content_type,
        title="Trashed",
        order=1,
        trashed=True,
    )
    Widget.objects.create(
        dashboard=mixed_dashboard,
        content_type=other_content_type,
        title="Other",
        order=1,
    )
    Widget.objects.bulk_create(
        [
            Widget(
                dashboard=large_dashboard,
                content_type=summary_content_type,
                title=f"Summary {index}",
                order=index,
                # A trashed widget at the batch boundary must not reserve space
                # when the next batch resumes from the initialized layout.
                trashed=index == 999,
            )
            for index in range(1_001)
        ]
    )

    bulk_update = QuerySet.bulk_update

    def fail_second_large_batch(queryset, objects, *args, **kwargs):
        if (
            queryset.model._meta.label_lower == "dashboard.widget"
            and objects[0].title == "Summary 1000"
        ):
            raise RuntimeError("Interrupted backfill")
        return bulk_update(queryset, objects, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(QuerySet, "bulk_update", fail_second_large_batch)
        with pytest.raises(RuntimeError, match="Interrupted backfill"):
            migrator.migrate(migrate_to)

    applied = MigrationRecorder.Migration.objects.filter(app="dashboard")
    assert applied.filter(name="0004_widget_grid_layout").exists()
    assert not applied.filter(name="0005_populate_widget_grid_layout").exists()

    partial_state = migrator.migrate([("dashboard", "0004_widget_grid_layout")])
    Widget = partial_state.apps.get_model("dashboard", "Widget")
    assert (
        Widget.objects.filter(
            dashboard_id=large_dashboard.id, grid_layout_initialized=True
        ).count()
        == 1_000
    )

    new_state = migrator.migrate(migrate_to)
    Widget = new_state.apps.get_model("dashboard", "Widget")

    mixed_widgets = list(
        Widget.objects.filter(dashboard_id=mixed_dashboard.id, trashed=False).order_by(
            "order", "id"
        )
    )
    assert [
        (
            widget.grid_y,
            widget.grid_width,
            widget.grid_height,
            widget.grid_layout_initialized,
        )
        for widget in mixed_widgets
    ] == [(0, 6, 4, True), (4, 6, 9, True)]
    trashed_widget = Widget._base_manager.get(id=trashed_widget.id)
    assert trashed_widget.grid_layout_initialized
    assert trashed_widget.grid_height == 9

    large_widgets = Widget.objects.filter(dashboard_id=large_dashboard.id).order_by(
        "order", "id"
    )
    assert large_widgets.count() == 1_001
    assert large_widgets.first().grid_y == 0
    assert large_widgets.last().grid_y == 3_996
    assert not large_widgets.filter(grid_layout_initialized=False).exists()


@pytest.mark.once_per_day_in_ci
def test_dashboard_sharing_fields_give_every_existing_dashboard_its_own_slug(
    migrator,
):
    migrate_from = [("dashboard", "0005_populate_widget_grid_layout")]
    migrate_to = [("dashboard", "0006_dashboard_sharing")]
    old_state = migrator.migrate(migrate_from)

    ContentType = old_state.apps.get_model("contenttypes", "ContentType")
    Workspace = old_state.apps.get_model("core", "Workspace")
    Dashboard = old_state.apps.get_model("dashboard", "Dashboard")

    workspace = Workspace.objects.create(name="Workspace")
    dashboard_content_type = ContentType.objects.get_for_model(Dashboard)
    dashboard_ids = [
        Dashboard.objects.create(
            workspace=workspace,
            order=index,
            name=f"Dashboard {index}",
            content_type=dashboard_content_type,
        ).id
        for index in range(3)
    ]

    new_state = migrator.migrate(migrate_to)

    Dashboard = new_state.apps.get_model("dashboard", "Dashboard")
    dashboards = list(Dashboard.objects.filter(id__in=dashboard_ids).order_by("id"))
    slugs = [dashboard.slug for dashboard in dashboards]
    assert all(slugs)
    assert len(set(slugs)) == len(dashboard_ids)
    for dashboard in dashboards:
        assert dashboard.public is False
        assert dashboard.public_password == ""
        assert dashboard.show_logo is True


@pytest.mark.once_per_day_in_ci
def test_text_filter_relational_schema_preserves_existing_widgets(migrator):
    old = migrator.migrate([("dashboard", "0006_dashboard_sharing")])
    Workspace = old.apps.get_model("core", "Workspace")
    Dashboard = old.apps.get_model("dashboard", "Dashboard")
    Widget = old.apps.get_model("dashboard", "Widget")
    ContentType = old.apps.get_model("contenttypes", "ContentType")
    workspace = Workspace.objects.create(name="Workspace")
    dashboard = Dashboard.objects.create(
        workspace=workspace,
        order=1,
        name="Dashboard",
        content_type=ContentType.objects.get_for_model(Dashboard),
    )
    target = Widget.objects.create(
        dashboard=dashboard,
        content_type=ContentType.objects.get_for_model(Widget),
        title="Existing widget",
        order=1,
    )
    new = migrator.migrate([("dashboard", "0007_textfilterwidget")])
    Widget = new.apps.get_model("dashboard", "Widget")
    TextFilter = new.apps.get_model("dashboard", "TextFilterWidget")
    Target = new.apps.get_model("dashboard", "WidgetFilterTarget")
    Group = new.apps.get_model("dashboard", "WidgetFilterGroup")
    Condition = new.apps.get_model("dashboard", "WidgetFilterCondition")
    ContentType = new.apps.get_model("contenttypes", "ContentType")
    owner = TextFilter.objects.create(
        dashboard_id=dashboard.id,
        content_type=ContentType.objects.get_for_model(TextFilter),
        title="Filter",
        order=2,
    )
    link = Target.objects.create(widget_id=owner.pk, target_widget_id=target.pk)
    group = Group.objects.create(target=link)
    condition = Condition.objects.create(
        group=group, field_id=123, type="equal", value="France"
    )
    condition.refresh_from_db()
    assert condition.value["formula"] == "France"
    existing = Widget.objects.get(pk=target.pk)
    assert existing.title == "Existing widget"
    existing.delete()
    assert TextFilter.objects.filter(pk=owner.pk).exists()
    assert not Target.objects.exists()
    assert not Group.objects.exists()
    assert not Condition.objects.exists()


@pytest.mark.once_per_day_in_ci
def test_grid_cleanup_catches_late_legacy_widgets(migrator, data_fixture):
    """Catch late writes without moving configured widgets or losing trash."""
    old = migrator.migrate([("dashboard", "0010_date_filter_widget")])
    dashboard = data_fixture.create_dashboard_application()
    Widget = old.apps.get_model("dashboard", "Widget")
    ContentType = old.apps.get_model("contenttypes", "ContentType")
    Summary = old.apps.get_model("dashboard", "SummaryWidget")
    summary_type = ContentType.objects.get_for_model(Summary)
    other_type = ContentType.objects.get_for_model(Widget)
    configured = Widget.objects.create(
        dashboard_id=dashboard.pk,
        content_type=other_type,
        order=1,
        grid_layout_initialized=True,
        grid_x=2,
        grid_y=3,
        grid_width=2,
        grid_height=5,
    )
    summary = Widget.objects.create(
        dashboard_id=dashboard.pk,
        content_type=summary_type,
        order=2,
        grid_layout_initialized=False,
    )
    trashed = Widget.objects.create(
        dashboard_id=dashboard.pk,
        content_type=other_type,
        order=3,
        trashed=True,
        grid_layout_initialized=False,
    )
    last = Widget.objects.create(
        dashboard_id=dashboard.pk,
        content_type=other_type,
        order=4,
        grid_layout_initialized=False,
    )
    new = migrator.migrate([("dashboard", "0011_catch_up_widget_grid_layout")])
    Widget = new.apps.get_model("dashboard", "Widget")
    assert list(
        Widget._base_manager.filter(
            pk__in=[configured.pk, summary.pk, trashed.pk, last.pk]
        )
        .order_by("order")
        .values_list(
            "grid_x",
            "grid_y",
            "grid_width",
            "grid_height",
            "trashed",
        )
    ) == [
        (2, 3, 2, 5, False),
        (0, 8, 6, 4, False),
        (0, 12, 6, 9, True),
        (0, 12, 6, 9, False),
    ]

    # The next backend omits the marker; 3.0 can still read it as initialized.
    modern = Widget.objects.create(
        dashboard_id=dashboard.pk, content_type_id=other_type.pk, order=5
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT grid_layout_initialized FROM dashboard_widget WHERE id = %s",
            [modern.pk],
        )
        assert cursor.fetchone() == (True,)

    reversed_state = migrator.migrate([("dashboard", "0010_date_filter_widget")])
    Widget = reversed_state.apps.get_model("dashboard", "Widget")
    assert Widget.objects.get(pk=modern.pk).grid_layout_initialized is True
    assert Widget.objects.get(pk=configured.pk).grid_y == 3
    assert Widget.objects.get(pk=summary.pk).grid_height == 4
