# Automation module (backend)

Runs workflows: an `Automation` application holds workflows (`workflows/`), each
made of nodes (`nodes/`). The first node is a trigger, the rest are actions; every
node wraps one service from the integration module. Runs are recorded in
`history/`, and formulas read earlier node results through `data_providers/`.

## Shared context

This module depends on the shared integration module: @../integrations/AGENTS.md

Node order and branching (edges, router outputs, iterator children) are stored in
the shared `core/graph` system: `AutomationWorkflow` is the graph container and
`AutomationNode` the point. Before changing placement or traversal, use the
`core-graph` skill (`.agents/skills/core-graph/SKILL.md`).

## Gotchas

- New node types subclass `AutomationActionNodeType` or `AutomationTriggerNodeType`
  in `nodes/node_types.py` and set `service_type`. Use the `create-update-service`
  skill.
- This module is the reference pattern for backend layers (model, handler, service,
  action, view); see the `manage-backend-layers` skill.
