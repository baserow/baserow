# Integrations module (backend)

Shared by the Application Builder, Automations and Dashboards. An **integration**
holds the connection and credentials for an outside system (Local Baserow, SMTP,
AI, Slack...). A **service** is one operation run through an
integration (list rows, send an email, HTTP request, trigger...). Builder and
automation objects never call an outside system themselves: each owns a `Service`.

## Where things live

Base classes are in `core`, not here (paths from `backend/src/baserow/`):
- `core/integrations/registries.py`: `IntegrationType`, `integration_type_registry`
- `core/integrations/mixins.py`: `IntegrationConsumerMixin` (resolves and checks `integration_id`)
- `core/integrations/handler.py` (no permission checks) and `service.py` (with them)
- `core/services/registries.py`: `ServiceType`, `DispatchTypes`,
  `ListServiceTypeMixin`, `TriggerServiceTypeMixin`, `service_type_registry`
- `core/services/handler.py`: `ServiceHandler` (create, update, dispatch)
- `core/services/mixins.py`: `ServiceBackedTypeMixin`, for a type pinned to one service type

This directory holds the concrete types, one package per integration (`core/`,
`local_baserow/`, `ai/`, `slack/`...), each with `integration_types.py`,
`service_types.py` and `models.py`. All are registered in `apps.py`.

## How builder and automation use it

A consumer (data source, workflow action, automation node) owns one service:
1. Create it: `ServiceHandler().create_service(service_type)`.
2. Prepare values: `service_type.with_default_integration(...)` (create or type
   change only), then `service_type.resolve_integration(application, values)`,
   then `service_type.prepare_values(...)`, then `ServiceHandler().update_service(...)`.
3. Dispatch it: `ServiceHandler().dispatch_service(service, ctx, application_id=...)`.

Examples: `BuilderWorkflowServiceActionType.prepare_values`/`dispatch` in
`contrib/builder/workflow_actions/workflow_action_types.py`, and
`AutomationNodeType.prepare_values`/`dispatch` in `contrib/automation/nodes/registries.py`.
To add a service type or put one on a new surface, use the `create-update-service` skill.

## Conventions and gotchas

- Never call `service_type.dispatch()` directly. `dispatch_service` refuses a
  service whose integration is trashed, required but missing, of the wrong type, or
  not usable from `application_id`. Always pass `application_id`.
- Call `resolve_integration` before `prepare_values`, so no validation reads
  through another application's integration. An integration the application can't
  use is reported as "does not exist" on purpose.
- An application can use its own integrations and its workspace's (they sit on the
  workspace's `SharedApplication`). Check with `IntegrationHandler().check_integration_usable`,
  never by comparing `integration.application_id`.
- Keep `service.integration_id` when its integration is trashed; never null it.
  The frontend shows the service in error when the ID can't be resolved.
- Check `service_type.can_be_dispatched_as(DispatchTypes.DATA)` (or `ACTION`)
  before attaching a type to a surface. Triggers dispatch as `EVENT`.
- Credentials go in `IntegrationType.secret_fields` (write-only, never returned).
  List the fields each secret protects in `secret_field_dependencies`.
- On import, remap serialized IDs through `id_mapping` (`deserialize_property`,
  `import_path`, `import_context_path`).
- Automation node and service type naming: `docs/technical/automation-node-and-service-type-naming.md`.
- Each consumer owns its own service: data sources and automation nodes link to
  it one-to-one, and each builder workflow action creates its own. Never point
  two consumers at one service. Duplicates go through export and import, where
  `ServiceHandler().import_service` creates a new service.
