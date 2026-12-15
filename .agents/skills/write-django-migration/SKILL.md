---
name: write-django-migration
description: Create, modify or review a backend Django migration: zero-downtime compatibility, batching, locks, reversibility and tests. Use whenever a migration file is created or changed.
---

# Write Django Migration

Use `builder.0071_migrate_element_hierarchy_to_graph` as a useful bounded-data
migration pattern, not a template to copy blindly.

Re-apply this whole checklist after every change to a migration, not only when
first writing it: a fix for a review comment or a new rollout strategy can break
lock, batching, retry or reverse guarantees that held before.

## Before Editing

- Read `AGENTS.md` and `MEMORY.md`; inspect the branch, status, models, adjacent
  migrations, and migration tests.
- Update or merge a migration created on the same unshipped branch. Do not rewrite a
  migration that may have shipped.
- Use historical models from `apps.get_model()`; do not import live Django models.
- Preserve unrelated worktree changes.

## Schema Checklist

- Give every new field an appropriate `db_default`.
- Keep the schema compatible with both old and new application versions during rollout.
- Prefer additive changes. Keep fields still used by old code and mark them
  `# TODO ZDM: remove this field in the next version`.
- Check PostgreSQL lock and table-rewrite behavior for every operation.
- Set class-level `atomic = False` when DDL must commit before long data work or an
  operation must run outside a transaction. `RunPython(atomic=False)` alone does not
  release locks acquired by earlier operations in an atomic migration.
- When a non-atomic backfill follows schema changes, prefer sequential migrations:
  commit the transactional schema migration first, then run the retryable data migration.
  This prevents a failed backfill from leaving unrecorded-but-applied DDL that blocks retries.
- Use `SeparateDatabaseAndState` for state-only changes. Preserve unchanged physical
  columns with `db_column`.
- For large indexes, combine class-level `atomic = False`, `CREATE INDEX CONCURRENTLY`,
  and `state_operations=[migrations.AddIndex(...)]`. Make reverse SQL equally safe.
- Add nullable/additive state first, backfill it, then tighten constraints in a later
  operation or release when rollout compatibility requires it.

## Data Checklist

- Filter to qualifying rows, select only needed columns, and order deterministically.
- Bound reads, writes, memory, and transaction duration. Use documented chunk sizes,
  per-chunk `transaction.atomic()`, and set-based updates or `bulk_update`.
- Prefer a single filtered `update()` with `F`, `Q`, and database functions when the
  transformation fits in SQL. For large sets, update deterministic primary-key ranges
  without loading rows into Python.
- Avoid `.iterator()` plus writes when its server-side cursor would keep a transaction
  and accumulated locks open. Snapshot IDs when they fit in memory; otherwise use
  keyset pagination that closes each read transaction between batches.
- Make long migrations observable without logging per row.
- Make non-atomic SQL resilient to partial retries with narrowly scoped `IF EXISTS` or
  `IF NOT EXISTS` where appropriate.
- Consider concurrent old-code inserts, updates, and deletes. A one-time ID snapshot
  can miss later writes; use dual writes, fallback reads, repair, or reconciliation.
- Keep transformations deterministic and independent of registries, settings, signals,
  permissions, and external services.
- Prefer migration-local helpers. If importing a stable compatibility helper, protect
  its historical behavior with tests; changing `builder.compat.PageGraphMigrator`
  would change `0071` on fresh installs.

## Reverse And Review Checklist

- Make forward behavior retry-safe where practical.
- Ensure reverse is honest and bounded; use `RunPython.noop` when lossless reversal is
  impossible. Review reverse locks and rows created after the forward migration.
- Use `migrations.swappable_dependency(settings.AUTH_USER_MODEL)` when migration state
  references the configured user model.
- Verify dependencies, historical field state, database/state alignment, rollout
  compatibility, query count, memory estimates, and production cardinality.
- Inspect generated SQL or query plans when scans or locks matter.

## Tests And Baserow Practices

- With the `migrator` fixture, create legacy rows at the preceding state, migrate
  forward, assert the complete result, and test rollback when supported.
- Cover no-op data, null/default normalization, ordering boundaries, multiple chunks,
  and deployment-window writes when relevant.
- Add a representative performance test for large backfills.
- Run the focused migration test, `just b check-migrations`, and pre-commit on changed
  files. Use `just fix`, not Ruff or formatters directly.
- Add docstrings to non-obvious helpers longer than roughly ten lines.
- Respect module boundaries: core depends on nothing; builder, dashboard, and automation
  depend only on core/integrations; database depends on core/integrations; only the
  Local Baserow integration may make integrations depend on database.
- Report checks run and anything not verified.
