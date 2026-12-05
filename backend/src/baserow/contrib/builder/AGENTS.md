# Application Builder module (backend)

Builds and publishes web applications: a `Builder` application holds pages
(`pages/`), elements on those pages (`elements/`), data sources that fetch data
(`data_sources/`), workflow actions run by element events (`workflow_actions/`),
domains and publishing (`domains/`), and theme settings (`theme/`). Formulas in
elements read data through the data providers in `data_providers/`.

## Shared context

This module depends on the shared integration module: @../integrations/AGENTS.md

Element placement on a page (parent, container, order) is stored in the shared
`core/graph` system: `Page` is the graph container and `Element` the point. Before
changing placement or traversal, use the `core-graph` skill
(`.agents/skills/core-graph/SKILL.md`).

## Gotchas

- `parent_element_id` and `place_in_container` are derived from `page.graph`; the
  graph is authoritative. Don't add `parent_element_id` back to the element API
  response.
- Other skills that apply here: `add-update-builder-element-type` and
  `builder-data-scopes`.
