# How we would like patches made

## Size and scope of a fix

- Make the smallest change that fixes the root cause. No refactoring, renaming or reformatting of other code, and no new dependencies.
- Put the check where it belongs, usually the handler or service, so that the API, background jobs, MCP and undo/redo are all covered. Fix every path with the same flaw in the same patch.
- Reuse what exists: `CoreHandler().check_permissions` and `filter_queryset` for access, the `advocate` helpers for outbound requests, and Django expressions or bound parameters for SQL.
- Keep API responses backwards compatible, unless the response itself is the leak.
- `backend/` and `web-frontend/` must not import from `premium/` or `enterprise/`. Extend them through the existing registries.
- Avoid migrations. If one is needed, it must run with zero downtime, see `backend/AGENTS.md`.

## Code style

- Follow the surrounding code, `AGENTS.md`, `backend/AGENTS.md` and `web-frontend/AGENTS.md`.
- Python passes `ruff check` and `ruff format` with the configuration in `backend/pyproject.toml`. JavaScript and Vue pass ESLint and Prettier.
- Only comment on why something is needed when the code doesn't show it. Don't describe the vulnerability in a comment.
- Spell names out in full, without abbreviations.
- Only edit the English locale files.

## Tests

- Add a regression test that fails without the fix, in the nearest existing test file.
- Test through the API or the handler with the existing fixtures. Only mock external services.
- For a permission fix, also test that a user who is allowed still has access.

## Branch and commit message

- Against the `develop` branch, one fix per patch.
- Conventional commit subject, for example `fix: check the table permission when duplicating a view`.
- Keep the message neutral, without details on how to exploit the bug.
