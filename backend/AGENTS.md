# Backend guidelines

Applies to `backend/`, `premium/backend/` and `enterprise/backend/`. Run commands from the repo root.

## Tests and lint

- `just b test -n=auto` runs the backend suite in parallel.
- One file: `just b test tests/baserow/core/notifications/test_notification_types.py`. Paths are relative to `backend/`, so premium and enterprise tests start with `../premium/backend/tests/` or `../enterprise/backend/tests/`.
- `just b test-coverage` runs with coverage.
- `just b lint` and `just b fix` run Ruff. Its config lives in `backend/pyproject.toml`, so a bare `ruff` from the repo root does not pick it up.

## Secrets

Read `docs/technical/encrypted-secrets.md` before you store, return or log an API key, token, password or any other secret. New ones are encrypted from their first release, and never reach API responses, action params, realtime events or logs.

## Migrations

`just b migrate` runs them. Migrations must run with zero downtime: the new schema has to work with the previous application version during the deploy.

- A new field on an existing model needs a `db_default` or must accept `null`.
- Don't remove a field the previous version may still use. Keep it and add `# TODO ZDM: remove this field in the next version`, so it can go in a later release.
- In production, migrations run before the backend rollout, and old and new backends can overlap for up to three minutes. Only add mixed-version compatibility when that overlap could lose or corrupt data; if you find such a risk, ask the user whether to mitigate it.
- If your branch already added a migration, edit that migration instead of adding another one.
