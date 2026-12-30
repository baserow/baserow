from importlib import import_module

from django.db import migrations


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
    ]
