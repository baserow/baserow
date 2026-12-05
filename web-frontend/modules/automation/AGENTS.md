# Automation module (frontend)

The workflow editor. Node types are in `nodeTypes.js` (built on the mixins in
`nodeTypeMixins.js`), data providers in `dataProviderTypes.js`, and state in
`store/` (`automationWorkflow.js`, `automationWorkflowNode.js`,
`automationHistory.js`). Everything is registered in `plugin.js`.

## Shared context

This module depends on the shared integration module: @../integrations/AGENTS.md

Node order and branching come from the workflow graph, handled by
`utils/nodeGraphHandler.js` (extends `core/graph/baseGraphHandler.js`, which mirrors
the backend graph). The `core-graph` skill (`.agents/skills/core-graph/SKILL.md`)
explains the graph model, and its rules apply here too: the same graph JSON, `""`
as the default edge, router edges keyed by their UID (the handlers' `output`
argument), and `children` holding only the first child. Its model mixins,
`get_graph()` and test paths are backend-only: here, build the handler with
`new NodeGraphHandler(workflow)` and test in
`web-frontend/test/unit/core/graph/baseGraphHandler.spec.js`.

## Gotchas

- Each node type returns its service type from a `serviceType` getter; reuse that
  service type's form and helpers.
- Frontend node type class names match the backend ones; see
  `docs/technical/automation-node-and-service-type-naming.md`.
