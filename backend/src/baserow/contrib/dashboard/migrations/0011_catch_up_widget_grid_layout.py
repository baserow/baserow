from importlib import import_module

from django.db import migrations, models


class Migration(migrations.Migration):
    # Catch widgets created by old processes after the original backfill. Reuse
    # its resumable, locked batches, including trashed rows and summary heights.
    atomic = False
    dependencies = [("dashboard", "0010_date_filter_widget")]
    operations = [
        migrations.RunPython(
            import_module(
                "baserow.contrib.dashboard.migrations.0005_populate_widget_grid_layout"
            ).populate_widget_grid_layout,
            migrations.RunPython.noop,
        ),
        migrations.SeparateDatabaseAndState(
            # Keep the physical column for overlapping 3.0 backends. New writers
            # omit it, so their widgets must also appear initialized to 3.0.
            # TODO ZDM: drop the retained column after this release is deployed.
            database_operations=[
                migrations.AlterField(
                    model_name="widget",
                    name="grid_layout_initialized",
                    field=models.BooleanField(default=True, db_default=True),
                ),
            ],
            state_operations=[
                migrations.RemoveField(
                    model_name="widget", name="grid_layout_initialized"
                ),
            ],
        ),
    ]
