# Application Builder module (frontend)

The builder editor and the public site renderer. Element types are in
`elementTypes.js`, workflow actions in `workflowActionTypes.js`, data providers in
`dataProviderTypes.js`, and state in `store/` (`page.js`, `element.js`,
`dataSource.js`, `builderWorkflowAction.js`). Everything is registered in `plugin.js`.

## Shared context

This module depends on the shared integration module: @../integrations/AGENTS.md

Element placement comes from `page.graph`, handled by `utils/elementGraphHandler.js`
(extends `core/graph/baseGraphHandler.js`, which mirrors the backend graph). The
`core-graph` skill (`.agents/skills/core-graph/SKILL.md`) explains the graph model,
and its rules apply here too: the same graph JSON, `""` as the default edge, legacy
`children` arrays, and `children` holding only the first child of each slot. Its
model mixins, `get_graph()` and test paths are backend-only: here, build the handler
with `new ElementGraphHandler(page)` and test in
`web-frontend/test/unit/builder/utils/elementGraphHandler.spec.js`.

## Gotchas

- The store derives `place_in_container` and the parent from `page.graph`; the
  graph is authoritative.
- Other skills that apply here: `add-update-builder-element-type` and
  `builder-data-scopes`.
