# Integrations module (frontend)

Frontend half of the shared integration module, used by builder, automation and
dashboard. Backend counterpart: `backend/src/baserow/contrib/integrations/AGENTS.md`.

## Where things live

- Base classes in `modules/core`: `integrationTypes.js` (`IntegrationType`),
  `serviceTypes.js` (`ServiceType`), the `integration` store (`store/integration.js`)
  and shared components in `components/integrations/` (e.g. `IntegrationDropdown.vue`).
- This directory has one folder per integration (`core/`, `localBaserow/`, `ai/`,
  `slack/`, `oauthAccount/`), each with `integrationTypes.js`, `serviceTypes.js` and
  `components/`. All types are registered in `plugin.js` under the `integration` and
  `service` registries. UI copy goes in `locales/en.json` only.

## How builder and automation use it

- Wrapper types point at a service type through a `serviceType` getter
  (`automation/nodeTypes.js`, `builder/workflowActionTypes.js`). Reuse the service
  type's form, schema and error helpers instead of duplicating them.
- Load both application and workspace integrations: `integration/fetch` plus
  `integration/fetchWorkspaceIntegrationsOnce`, as `loadExtraData` does in
  `builder/applicationTypes.js` and `automation/applicationTypes.js`.
- Get error text from `serviceType.getErrorMessage({ service, workspace, application })`
  every time; don't store it, so it follows integration changes.

## Gotchas

- Service and integration `type` strings must match the backend types exactly.
- `integration_id` set but not in the store means the integration was trashed or
  isn't available; it isn't the same as "none chosen". The base `ServiceType`
  doesn't flag it: only the Local Baserow service types do, in their own
  `getErrorMessage` (see `localBaserow/serviceTypes.js`). SMTP, Slack and AI
  don't. When AI can't find its integration it skips only its model-availability
  check, so it doesn't show a false error while integrations load; its other checks
  still run. To flag it for another type, add the check to that
  type's `getErrorMessage`, and run it only when `application` is passed (editor
  mode, where integrations are loaded).
