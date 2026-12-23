# Repository Guidelines

Baserow is a monorepo: Django backend on Python 3.14 in `backend/`, Nuxt frontend in `web-frontend/`, paid extensions with the same layout in `premium/` and `enterprise/`, Playwright tests in `e2e-tests/`.

Area rules live next to the code. Read the matching file before changing code there, and before writing any migration:

- `backend/AGENTS.md`: backend tests, Ruff, and zero-downtime migration rules. Also applies to `premium/backend/` and `enterprise/backend/`.
- `web-frontend/AGENTS.md`: frontend tests, Vue and style rules. Also applies to `premium/web-frontend/` and `enterprise/web-frontend/`.

## Commands

Run `just` from the repo root. `just b <recipe>` runs from `backend/`, `just f <recipe>` from `web-frontend/`.

- `just init` installs dependencies and creates `.env.local`; `just dev up` starts the local stack.
- `just lint` and `just fix` lint and auto-fix both sides.
- `just b run pre-commit run --files $(git diff --name-only HEAD)` lints only the files you changed; use `origin/develop...HEAD` for the whole branch.

More in `docs/development/`: `running-tests.md`, `running-the-dev-env-locally.md`, `e2e-testing.md`, `debugging.md`.

## Skills

Agent skills for this repo come from the `baserow/baserow-dev-skills` plugins. If skills such as `review-pr` or `write-backend-unit-test` are not available, point the user to `docs/development/agent-skills.md`.

## Translations

Only edit the English locale files; other languages come from Weblate. Keep translation keys to one level of nesting.

## Commits and pull requests

Branch from `develop` and use Conventional Commit prefixes (`fix:`, `feat:`, `chore:`). Add a changelog entry with `just changelog add` when the change is user-facing. Note schema or env changes in the PR, and add screenshots for UI work.

## Memory

`MEMORY.md` next to this file is optional, local and ignored by git, so it is missing on fresh clones and in worktrees. If it exists, read it before starting work, and record new decisions in it.
