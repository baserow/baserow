from argparse import ArgumentTypeError
from collections import Counter

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import Model

from baserow.core.encryption import (
    DecryptionError,
    KeyRing,
    decrypt,
    get_key_id,
    get_key_ring,
)
from baserow.core.fields import EncryptedFieldMixin
from baserow.core.stored_secrets import (
    BATCH_SIZE,
    Failure,
    convert_column,
    encrypted_columns,
    reencryption,
    secrets_in,
    stored_rows,
)

PLAIN_TEXT = "plain text"
MISSING_KEY = "missing key"
UNREADABLE = "can't be decrypted"
OPTIONAL_MODULES = ["baserow_premium", "baserow_enterprise"]


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise ArgumentTypeError("must be at least 1")
    return number


class Command(BaseCommand):
    help = (
        "Encrypts every stored secret with the current BASEROW_ENCRYPTION_KEY, "
        "including plain text written before it was encrypted. Run it after "
        "changing the key, then remove the old key from the fallbacks. Every "
        "stored secret is decrypted first, and the command fails when any of them "
        "can't be."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help="Only decrypt every secret and count them by the key that "
            "encrypted them. Fails when any of them can't be decrypted.",
        )
        parser.add_argument("--batch-size", type=positive_int, default=BATCH_SIZE)

    def handle(self, *args, **options):
        self._raise_if_modules_are_missing()
        ring = get_key_ring()
        self.stdout.write(f"Main key: {ring.primary_id}.")
        failed = 0
        for model, field in encrypted_columns():
            label = f"{model._meta.label}.{field.name}"
            counts, unreadable = self._count(model, field, ring)
            summary = ", ".join(f"{key}: {n}" for key, n in sorted(counts.items()))
            self.stdout.write(f"{label}: {summary or 'empty'}")
            failures = []
            if not options["check"]:
                done, failures = convert_column(
                    model, field, reencryption(field), options["batch_size"]
                )
                self.stdout.write(f"{label}: re-encrypted {done}")
            problems = Counter(unreadable) | Counter(failures)
            for pk, error in problems.elements():
                self.stderr.write(f"{model._meta.label} {pk}: {error}")
            failed += problems.total()
        if failed:
            raise CommandError(
                f"{failed} secrets can't be decrypted. Keep the key that "
                "encrypted them in BASEROW_ENCRYPTION_KEY_FALLBACKS, or enter "
                "them again."
            )

    def _raise_if_modules_are_missing(self):
        """
        Stops when the database holds data of a module that isn't loaded, like with
        BASEROW_OSS_ONLY, because the secrets of that module would be skipped.

        :raises CommandError: When such a module isn't loaded.
        """

        missing = [
            module
            for module in OPTIONAL_MODULES
            if not apps.is_installed(module)
            and MigrationRecorder.Migration.objects.filter(app=module).exists()
        ]
        if missing:
            raise CommandError(
                f"The database has data of {', '.join(missing)}, which isn't loaded, "
                "so its secrets would be skipped. Run this without BASEROW_OSS_ONLY."
            )

    def _count(
        self, model: type[Model], field: EncryptedFieldMixin, ring: KeyRing
    ) -> tuple[Counter, list[Failure]]:
        """
        Decrypts every stored secret, so one is only counted for its key when that
        key really reads it.

        :return: The number of secrets by key, and those that can't be decrypted.
        """

        counts = Counter()
        unreadable = []
        rows = stored_rows(model, field).values_list("pk", "stored")
        for pk, stored in rows.iterator():
            for secret in secrets_in(field, stored):
                key_id = get_key_id(secret)
                if key_id is None:
                    counts[PLAIN_TEXT] += 1
                    continue
                try:
                    decrypt(secret, field.context)
                except DecryptionError as exc:
                    reason = UNREADABLE if key_id in ring.keys else MISSING_KEY
                    counts[f"{key_id} ({reason})"] += 1
                    unreadable.append((pk, str(exc)))
                else:
                    counts[key_id] += 1
        return counts, unreadable
