from django.core.management.base import BaseCommand

from baserow.contrib.database.fields.tasks import run_periodic_fields_updates


class Command(BaseCommand):
    help = "Manually runs the periodic update job for fields"

    def add_arguments(self, parser):
        parser.add_argument(
            "--workspace_id",
            nargs="?",
            type=int,
            help=(
                "Only update this workspace, when it is due for an update, even if "
                "it only holds old user template revisions. Without it, every "
                "workspace due for an update is updated, except those holding only "
                "old user template revisions nobody opened lately."
            ),
            default=None,
        )
        parser.add_argument(
            "--dont-update-now",
            action="store_true",
            help=(
                "If set, formulas keep the workspace's previous `now` value instead "
                "of the current time."
            ),
        )

    def handle(self, *args, **options):
        # Runs inline (dispatch=False), which bypasses the per-cycle run lock, so this
        # can process a workspace concurrently with an in-flight scheduled beat cycle.
        run_periodic_fields_updates(
            options["workspace_id"],
            not options["dont_update_now"],
            dispatch=False,
        )
