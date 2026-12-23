# Baserow threat model

This file tells Anthropic's OSS Scanner what matters in this repository and how to rate a finding.

## What this project does and where untrusted input enters

Baserow is a multi-tenant no-code platform: databases, an application builder, dashboards, automations and AI agents. Baserow.io runs this code for many unrelated workspaces, with open signup. Others self-host it.

- `backend/`: Django and Django REST Framework, Celery workers and websockets (Django Channels) on PostgreSQL and Redis.
- `web-frontend/`: Nuxt 4 and Vue 3.
- `premium/` and `enterprise/`: paid features with the same layout, under their own licenses. They hold security-critical code (roles, SSO, field permissions, audit log, code runner) and are in scope.
- `deploy/` and `Caddyfile`: images, the reverse proxy and media file serving.

### Who is trusted

- **Anonymous visitor**: opens public views, forms, dashboards, published applications and public agent chats, and calls webhook triggers, signup, login, password reset and SSO endpoints.
- **Any registered user**: can create a workspace, so an attacker always has an account and a workspace of their own, in which they are admin.
- **Workspace member**: without the paid roles, a workspace has admins and members. With roles, a user or team is ADMIN, BUILDER, EDITOR, COMMENTER, VIEWER or NO_ACCESS on a workspace, application, table or view. See `enterprise/backend/src/baserow_enterprise/role/`.
- **Application user**: signs in to a published application through a user source. This is not a Baserow account and must never work as one.
- **Credentials**: JWTs, refresh tokens, database tokens (scoped to one workspace, with create, read, update and delete permissions per database or table), MCP endpoints and their OAuth tokens, public view slugs and passwords, and preview tokens. Each must stay inside its scope.
- **Trusted**: instance admins (`is_staff`), and whoever controls the server, its environment variables, its database or its installed plugins.

### Where untrusted input enters

- The REST API under `/api/`, the websocket at `/ws/core/`, and the MCP server and its OAuth endpoints under `/mcp` and `/oauth/`.
- Public views and forms, including hidden fields, filters, sorting, grouping, search and file uploads.
- Published applications: data source and workflow action dispatch, formulas, page parameters and custom code.
- Formulas: `backend/src/baserow/contrib/database/formula/` compiles user formulas to SQL. `backend/src/baserow/core/formula/` evaluates runtime formulas in Python.
- Outbound requests to addresses a user chooses: webhooks, HTTP request services, data syncs (including PostgreSQL), file upload by URL, SMTP, AI providers, MCP servers and SSO metadata.
- Imports: workspace archives, templates, Airtable, CSV, JSON, XML, Excel and iCal.
- User JavaScript run by `enterprise/backend/src/baserow_enterprise/code_runner/` in QuickJS inside wasmtime.
- Inbound webhooks, inbound email, SAML responses and OAuth callbacks.
- Content that reaches an AI model: rows, files, web content, messages and tool output. The model's tool calls run with a user's or an agent's permissions.

## Components that matter most / least

Most, in this order:

1. **Workspace isolation.** Every id, slug or token from a request must resolve to an object the caller may use, also when it is nested in a body, a filter, a formula, a link row field, a job or an import.
2. **Permission checks.** Handlers and services call `CoreHandler().check_permissions` or `filter_queryset` with an operation. Look for missing checks, a check on the wrong object, and batch, undo/redo, trash, snapshot, duplicate, export, search and realtime paths that skip the check their main path has.
3. **What public endpoints return.** Hidden fields, hidden elements and rows outside the view's filters must not leak through values, counts, sorting, error messages, exports or realtime events.
4. **Authentication.** JWT, two-factor authentication, password reset, SSO, invitations and user sources.
5. **SQL built from user input.** Formulas, dynamic table models, filters and search.
6. **SSRF protection.** The `advocate` library and the settings below.
7. **The code runner sandbox** and its time, memory and output limits.
8. **Stored XSS** in rich text, file names, uploaded files, URLs and application builder elements.

Least: development tooling, `e2e-tests/`, `docs/`, Storybook, and test code. Report these only when they affect a released image or let a pull request from a fork reach CI secrets.

## How to exercise it

The image is the all-in-one image running this checkout. The helper `baserow-scan` starts things:

- `baserow-scan app` starts Baserow on `http://localhost`, with the API under `/api/`. The first account that signs up becomes the instance admin (`is_staff`), so create a throwaway account first and attack with later ones.
- `baserow-scan pytest tests/baserow/api/users` runs backend tests. Paths are relative to `backend/`, so paid tests start with `../premium/backend/tests/` or `../enterprise/backend/tests/`. The full suite takes far too long. Run single files.
- `baserow-scan vitest core test/unit/core/store/auth.spec.js` runs frontend tests, also with `premium` or `enterprise` and a `../` path.

The running app has no license, so paid features are off in it. Test those with pytest, using the `enable_enterprise` fixture, or `has_active_premium_license=True` when creating a user with the premium fixtures. Tests for permission bugs are short to write with the `data_fixture`, `api_client`, `premium_data_fixture` and `enterprise_data_fixture` fixtures.

The running app uses the files in `/src/backend` directly but needs a restart to load a change. The served frontend is a production build in `/src/web-frontend/.output`.

## How you rate severity

Rate by what the attacker gains, from the lowest position that works. Assume default settings.

- **Critical**: without an account, or from an account in another workspace: code execution on the server, broad read or write access to other workspaces' data, taking over any account, or SQL injection that reaches other workspaces. Escaping the code runner sandbox.
- **High**: reading or changing private data of one other workspace, SQL injection limited to the attacker's own data, taking over an account with little interaction, a member who becomes workspace or instance admin, SSRF that returns responses from internal services or cloud metadata, and stored XSS on the main Baserow domain that a visitor or another workspace can plant.
- **Medium**: a member who exceeds their role inside their own workspace, hidden fields or rows leaking through a public view, blind SSRF, stored XSS that needs builder access in the victim's own workspace, and one cheap request that takes the instance down for everyone.
- **Low**: leaking names, ids or counts without private content, self-inflicted problems, missing hardening without a working attack, and denial of service that only affects the attacker's own workspace.

Lower the rating one level when the attack needs a non-default setting, or an id that can't be guessed or found. Most ids in Baserow are sequential integers, so treat those as guessable.

## Anything to leave alone

These are intended:

- Instance admins can do anything on the instance, and plugins run arbitrary code.
- Anyone with a public view or application link can see what it publishes. API documentation and the OpenAPI schema are public.
- Workspace admins and builders can add custom JavaScript and CSS to published applications. It is a finding when that code reaches the main Baserow domain, or a workspace the author has no access to.
- `BASEROW_DATA_SYNC_ALLOW_PRIVATE_ADDRESS` is on by default, so data syncs may connect to private networks. They must still refuse the server's own and link-local addresses. `BASEROW_WEBHOOKS_ALLOW_PRIVATE_ADDRESS` and `BASEROW_INTEGRATIONS_ALLOW_PRIVATE_ADDRESS` are off by default, and a bypass of those is a finding.
- The fixed passwords and keys in `.oss-scanner/Dockerfile`, the settings in `backend/src/baserow/config/settings/dev.py` and `test.py`, and `public_key_debug.pem` exist only for development.
- Most integration credentials are stored in plain text in the database. This is known, see `docs/decisions/015-encrypt-stored-secrets.md`. An API response that returns one to somebody who may not see it is a finding.

Don't report these without a working attack: outdated dependencies, missing headers, missing rate limits, user enumeration, and unsafe-looking code that untrusted input can't reach.
