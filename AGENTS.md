# Repository Guidelines

Baserow is a monorepo: Django backend on Python 3.14 in `backend/`, Nuxt frontend in `web-frontend/`, paid extensions with the same layout in `premium/` and `enterprise/`, Playwright tests in `e2e-tests/`. The rules below apply to the matching code in `premium/` and `enterprise/` too.

## Commands

Run `just` from the repo root. `just b <recipe>` runs from `backend/`, `just f <recipe>` from `web-frontend/`.

- `just init` installs dependencies and creates `.env.local`; `just dev up` starts the local stack.
- `just b test -n=auto` runs the backend suite. One file: `just b test tests/baserow/core/notifications/test_notification_types.py`. Paths are relative to `backend/`, so premium and enterprise tests start with `../premium/backend/tests/` or `../enterprise/backend/tests/`.
- `just f test` runs the core and premium Vitest suites, not enterprise (`just f yarn test:enterprise`). One file: `just f yarn test:core path/to/test`. Coverage: `just f ci-test`.
- `just lint` and `just fix` lint and auto-fix both sides. Ruff's config lives in `backend/pyproject.toml`, so a bare `ruff` from the repo root does not pick it up.
- `just b run pre-commit run --files $(git diff --name-only HEAD)` lints only the files you changed; use `origin/develop...HEAD` for the whole branch.
- `just b migrate` runs migrations.

More in `docs/development/`: `running-tests.md`, `running-the-dev-env-locally.md`, `e2e-testing.md`, `debugging.md`.

## Migrations

Migrations must run with zero downtime: the new schema has to work with the previous application version during the deploy.

- A new field on an existing model needs a `db_default` or must accept `null`.
- Don't remove a field the previous version may still use. Keep it and add `# TODO ZDM: remove this field in the next version`, so it can go in a later release.
- In production, migrations run before the backend rollout, and old and new backends can overlap for up to three minutes. Only add mixed-version compatibility when that overlap could lose or corrupt data; if you find such a risk, ask the user whether to mitigate it.
- If your branch already added a migration, edit that migration instead of adding another one.

## Frontend

- Prefer the Composition API for new components.
- Render functions use Vue 3 semantics: import `h` from `vue` instead of expecting `render(h)` to receive it. Files containing JSX need a `.jsx` or `.tsx` extension.
- Put styles in a dedicated SCSS file imported through the matching SCSS bundle, not in `<style>` blocks in components. Class names follow BEM.
- Use `$palette-*` colour variables. `$color-*` are legacy aliases; don't use them in new styles.

## Translations

Only edit the English locale files; other languages come from Weblate. Keep translation keys to one level of nesting.

## Commits and pull requests

Branch from `develop` and use Conventional Commit prefixes (`fix:`, `feat:`, `chore:`). Add a changelog entry with `just changelog add` when the change is user-facing. Note schema or env changes in the PR, and add screenshots for UI work.

Report vulnerabilities privately through the contact in `CONTRIBUTING.md`, not in a public issue.

## Memory

`MEMORY.md` next to this file is optional, local and ignored by git, so it is missing on fresh clones and in worktrees. If it exists, read it before starting work, and record new decisions in it.
