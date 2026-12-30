# MCP Server

Baserow ships a built-in [Model Context Protocol](https://modelcontextprotocol.io/) (MCP) server that exposes database operations as tools so that AI assistants can read and write Baserow tables directly.

## Architecture

```
LLM / MCP client
      │ POST /mcp (Streamable HTTP, bearer token)   GET /mcp/{key}/sse (legacy SSE)
      ▼
Starlette app, ASGI only           ← backend/src/baserow/core/mcp/__init__.py
      │
BaserowMCPServer                   ← backend/src/baserow/core/mcp/__init__.py
      │
MCPToolRegistry                    ← backend/src/baserow/core/mcp/registries.py
      │
services.py                        ← backend/src/baserow/contrib/database/mcp/services.py
      │
ActionTypes → Django ORM
```

- **MCPTool** (`registries.py`) — Base class for all tools. Subclasses define a `type`, a Pydantic `input_schema`, and implement `_sync_call()`. Tools with `enabled = False` are registered but hidden from MCP clients.
- **Services layer** (`services.py`) — Workspace-scoped database operations. Shared by both MCP tools and the enterprise AI assistant.
- **Shared tools** (`baserow/core/tools/`, `baserow/contrib/database/tools/`) — Tool functions that MCP, Kuma and the Agent Builder all call. A shared tool takes a `ToolContext` (user, workspace, status callback) plus arguments annotated with `Annotated[..., Field(description=...)]`, and knows nothing about the client. `FunctionMCPTool` builds its MCP input schema from the signature and its description from the docstring; MCP-only metadata (title, group, read-only) is set where it is registered, for example `contrib/database/mcp/views/tools.py`. Kuma wraps the same function in its own tool, which adds Kuma's argument (`thought`) and guidance.
- **Action types** — All mutations go through Baserow's action-type layer, so operations are audit-logged. Kuma's writes can be undone, and so can writes over MCP with the `undo` tool, see the note on undo below.
- **Workspace isolation** — Every service function enforces workspace-scoped access. Tools cannot touch data outside the endpoint's workspace.
- **SSE transport** (`backend/src/baserow/core/mcp/sse.py`) — `DjangoChannelsSseServerTransport` serves the legacy `GET /mcp/{key}/sse` stream and `POST /mcp/messages/`.
- **OAuth** (`backend/src/baserow/core/mcp/oauth/`) — Authorization server, client registration and token views for `POST /mcp`. The consent and connected-apps APIs used by the frontend are in `backend/src/baserow/api/mcp/oauth_views.py`.

## Endpoint model

An `MCPEndpoint` links a user to one workspace and to the tools they allowed (`allowed_tools`, a list of tool names). Tools added later stay off until the user turns them on. Endpoints created before tool lists existed were given the original database tools in `LEGACY_DEFAULT_TOOLS`, and a null list still means that list. There are two kinds:

- **OAuth grants**: created when a client signs in through the consent page (see [OAuth sign-in](#oauth-sign-in)). The client calls `POST /mcp` with an access token. They are listed on the **OAuth** tab of **My settings > MCP server**, where **Edit tools** changes a connection's tools without a new sign-in and **Disconnect** revokes it. A client sees the change the next time it lists its tools, usually in a new session. A connection marked expired has to sign in again either way.
- **Endpoint keys**: a 32-character secret key, created under **My settings > MCP server** on the **Endpoint** tab. A new key gets every read-only tool plus the `LEGACY_DEFAULT_TOOLS`. It has no **Edit tools** button; its tools can only be changed with `PATCH` on the endpoint. Older clients use it in the SSE URL, `GET /mcp/{key}/sse`, which is deprecated and will be removed, so the **Endpoint** tab warns about it. `POST /mcp` also accepts the key as `Authorization: Bearer <key>`, which stays for scripts and apps that can't use OAuth (ADR 009 §7).

Users install the client side, the MCP server config plus skills, from [baserow/baserow-mcp](https://github.com/baserow/baserow-mcp). Its skills follow the tool areas: `baserow-basics` (rows, errors, undo, missing tools), `baserow-databases`, `baserow-automations`, `baserow-dashboards`, `baserow-app-builder` and `baserow-workspace` (search, row comments, audit log). When a tool's name, group or behaviour changes, check whether the matching skill there needs the same change. Its README has the install steps for each agent, the [MCP server user docs](https://baserow.io/user-docs/mcp-server) cover the hosted apps such as Claude and ChatGPT, and **My settings > MCP server** shows copy-ready setup with the instance's own URL.

## Running the server

The MCP server requires **ASGI mode** (Django Channels).

```bash
# Start dependencies
just dcd up -d db redis

# Run in dev or ASGI mode
cd backend
# dev mode
just run-dev-server
# or ASGI mode
just run-asgi
```

## OAuth sign-in

MCP clients can sign in with OAuth instead of a pasted key. See [ADR 009](../decisions/009-mcp-oauth-authorization.md) for the design.

All clients share one URL, `<PUBLIC_BACKEND_URL>/mcp`. The user picks a workspace and the allowed tools on the consent screen.

Each grant is stored as an `MCPEndpoint` row with `oauth_client_id` set. Its tokens carry the scope `mcp endpoint:<id>`, which ties them to that row. Deleting the row revokes the tokens. Grants are also revoked when the user leaves the workspace. A password change or reset deletes the user's tokens but keeps the grants, so the apps have to sign in again.

### Client registration

- **CIMD**: the client URL is the client id. On by default; set `BASEROW_MCP_OAUTH_CIMD_ENABLED=false` to turn it off. `BASEROW_MCP_OAUTH_CIMD_ALLOWED_HOSTS` is a comma-separated host list and defaults to `*`. Its redirect URIs must also be https or loopback.
- **DCR**: on by default. Set `BASEROW_MCP_OAUTH_DCR_ENABLED=false` to turn it off. It only accepts public clients that use the authorization code grant, with at most 10 https or loopback redirect URIs and a body of at most 16 KB. Other redirect URIs are dropped; the registration fails only when none is left.

A Celery task deletes clients that have no grant: DCR clients once they have not been used for 30 days (issuing or refreshing a token counts as use), CIMD clients one day after they were first fetched, since they are fetched again when needed. An app whose client was deleted gets a 400 asking the user to remove the Baserow server from the app and add it again.

### Rate limits and tokens

The limits are per IP, as comma-separated lists. The consent API also applies the authorize limits per user, as it can fetch CIMD documents too. Only failed token calls count, since hosted apps refresh every user's token from a few IPs. Token revocation has its own limit with the token values, because it loads the client and so can fetch a CIMD document.

| Variable | Default |
|---|---|
| `BASEROW_MCP_OAUTH_AUTHORIZE_RATE_LIMITS` | `30/m,300/h` |
| `BASEROW_MCP_OAUTH_REGISTRATION_RATE_LIMITS` | `10/m,60/h` |
| `BASEROW_MCP_OAUTH_TOKEN_RATE_LIMITS` | `30/m,300/h` |

Access tokens last one hour. Clients always get a refresh token, whether or not they ask for `offline_access`; refresh tokens rotate and expire after 30 days. Replaying a used refresh token revokes the whole family.

### Running it locally

```bash
just run-dev-server
claude mcp add --transport http baserow http://localhost:8000/mcp
```

`ALLOW_LOCALHOST_LOOPBACK` is already on in the settings, so clients can use `http://localhost` redirect URIs.

See the [test plan](../testing/mcp-test-plan.md#1-connect-an-mcp-client) for other clients, the plugin and the skills.

### ChatGPT app domain verification

OpenAI verifies the domain of a submitted ChatGPT app by fetching `/.well-known/openai-apps-challenge`. Set `BASEROW_MCP_OPENAI_APPS_CHALLENGE` to the token shown in OpenAI's portal and the backend returns it as plain text. When it's empty the route returns a 404.

## Tools

"On for a new key" is what a new endpoint key starts with: every read-only tool that isn't `off_by_default`, plus the `LEGACY_DEFAULT_TOOLS`. OAuth clients choose their tools on the consent page. "Destructive" is the `destructiveHint` that clients use to ask for confirmation. Tools with `enabled = False` are hidden from MCP clients and the consent page.

| Tool | Group | On for a new key | Destructive | Description |
|---|---|---|---|---|
| `search_workspace` | `workspace_read` | on | no | Search the workspace by name or content, optionally by type (shared with Kuma) |
| `undo` | `workspace_undo` | off | yes | Undo the latest change made through the same endpoint, everything one tool call changed at once |
| `redo` | `workspace_undo` | off | yes | Redo the latest change undone with `undo` |
| `list_databases` | `database_read` | on | no | List all databases in the workspace (kept for existing connections) |
| `list_applications` | `database_read` | on | no | List the workspace's databases, a page at a time (shared with Kuma) |
| `list_tables` | `database_read` | on | no | List tables, optionally filtered by database or table name (shared with Kuma) |
| `get_table_schema` | `database_read` | on | no | Get field definitions for one or more tables (shared with Kuma) |
| `list_table_rows` | `database_read` | on | no | List rows with optional search and pagination |
| `list_views` | `database_read` | on | no | List the views of a table (shared with Kuma) |
| `list_row_comments` | `database_read` | on | no | List a row's comments as plain text. Needs premium (shared with Kuma) |
| `search_row_comments` | `database_read` | on | no | Find the comments of a database, newest first, by table, mentioned user, author and date. Needs premium |
| `create_rows` | `database_edit` | on | no | Create one or more rows using field names |
| `update_rows` | `database_edit` | on | yes | Update rows by ID using field names |
| `create_database` | `database_edit` | off | no | Create one database (shared with Kuma) |
| `update_database` | `database_edit` | off | yes | Rename a database (shared with Kuma) |
| `create_tables` | `database_edit` | off | no | Create tables with their fields (shared with Kuma) |
| `create_fields` | `database_edit` | off | no | Add fields to a table (shared with Kuma) |
| `update_fields` | `database_edit` | off | yes | Rename fields or change their settings (shared with Kuma) |
| `create_views` | `database_edit` | off | no | Create views in a table (shared with Kuma) |
| `create_view_filters` | `database_edit` | off | no | Add filters to views (shared with Kuma) |
| `set_view_sorts` | `database_edit` | off | yes | Replace the sorts of a view (shared with Kuma) |
| `set_field_visibility` | `database_edit` | off | no | Hide or show fields in a view (shared with Kuma) |
| `add_row_colours` | `database_edit` | off | no | Colour rows by a single select field or by conditions. Needs premium (shared with Kuma) |
| `update_table` | `database_edit` | disabled | yes | Rename a table |
| `create_row_comments` | `database_edit` | off | no | Post plain text comments on rows. Needs premium (shared with Kuma) |
| `delete_rows` | `database_delete` | on | yes | Delete rows by ID |
| `delete_fields` | `database_delete` | off | yes | Delete (trash) fields (shared with Kuma) |
| `delete_views` | `database_delete` | off | yes | Delete (trash) views (shared with Kuma) |
| `delete_view_filters` | `database_delete` | off | yes | Delete filters from views (shared with Kuma) |
| `delete_row_colours` | `database_delete` | off | yes | Remove row colours from views (shared with Kuma) |
| `delete_table` | `database_delete` | disabled | yes | Delete (trash) a table |
| `list_workflows` | `automation_read` | on | no | List the automations of the workspace and their workflows (shared with Kuma) |
| `list_nodes` | `automation_read` | on | no | List a workflow's nodes in order, with their branches and output paths (shared with Kuma) |
| `create_automation` | `automation_edit` | off | no | Create one empty automation, with its Local Baserow connection (shared with Kuma) |
| `update_automation` | `automation_edit` | off | yes | Rename an automation (shared with Kuma) |
| `create_workflows` | `automation_edit` | off | no | Create draft workflows with a trigger and nodes. A draft does nothing until `publish_workflow` (shared with Kuma) |
| `publish_workflow` | `automation_edit` | off | yes | Publish a workflow so it runs when its trigger fires. Refuses one with no trigger or no action |
| `pause_workflow` | `automation_edit` | off | yes | Pause a live workflow, so its trigger stops starting runs |
| `add_nodes` | `automation_edit` | off | no | Add nodes to a workflow (shared with Kuma) |
| `update_nodes` | `automation_edit` | off | yes | Change node labels, settings and router conditions (shared with Kuma) |
| `delete_nodes` | `automation_delete` | off | yes | Delete (trash) workflow nodes (shared with Kuma) |
| `list_dashboards` | `dashboard_read` | on | no | List the dashboards of the workspace with their widget count |
| `list_widgets` | `dashboard_read` | on | no | List a dashboard's widgets with the table, view, fields and aggregations they read |
| `get_widget_data` | `dashboard_read` | on | no | Read the figures widgets show |
| `create_dashboard` | `dashboard_edit` | off | no | Create one empty dashboard (shared with Kuma) |
| `update_dashboard` | `dashboard_edit` | off | yes | Rename a dashboard (shared with Kuma) |
| `create_widgets` | `dashboard_edit` | off | no | Add summary, chart and pie chart widgets to a dashboard |
| `update_widgets` | `dashboard_edit` | off | yes | Change a widget's title, chart type, or what it shows |
| `delete_widgets` | `dashboard_delete` | off | yes | Delete (trash) widgets |
| `list_audit_log` | `audit_log_read` | off | no | List who did what in this workspace, with an optional text search of at most 90 days. Needs advanced or enterprise and a workspace admin (shared with Kuma) |
| `list_builders` | `builder_read` | on | no | List the application builders of the workspace, a page at a time. Kuma's `list_builders` lists every application type |
| `list_pages` | `builder_read` | on | no | List the pages of an application builder (shared with Kuma) |
| `list_data_sources` | `builder_read` | on | no | List the data sources of a page (shared with Kuma) |
| `list_elements` | `builder_read` | on | no | List the elements of a page (shared with Kuma) |
| `list_element_actions` | `builder_read` | on | no | List the workflow actions of a page (shared with Kuma) |
| `create_builder` | `builder_edit` | off | no | Create one application builder with a theme and a connection to the workspace data. Takes only a name and a theme (shared with Kuma) |
| `update_builder` | `builder_edit` | off | yes | Rename an application builder or set its login page (shared with Kuma) |
| `create_pages` | `builder_edit` | off | no | Create pages (shared with Kuma) |
| `update_page` | `builder_edit` | off | yes | Change a page's name, path, parameters or visibility (shared with Kuma) |
| `create_data_sources` | `builder_edit` | off | no | Create data sources on a page (shared with Kuma) |
| `update_data_source` | `builder_edit` | off | yes | Change a data source (shared with Kuma) |
| `create_display_elements` | `builder_edit` | off | no | Add headings, text, images, links, buttons and similar to a page (shared with Kuma) |
| `create_layout_elements` | `builder_edit` | off | no | Add columns, headers, footers, menus and other layout elements (shared with Kuma) |
| `create_form_elements` | `builder_edit` | off | no | Add forms and form inputs (shared with Kuma) |
| `create_collection_elements` | `builder_edit` | off | no | Add tables and repeats that show the rows of a data source (shared with Kuma) |
| `update_element` | `builder_edit` | off | yes | Change an element's text, settings, table columns or menu items. Deletes nothing |
| `delete_element_items` | `builder_delete` | off | yes | Delete table columns or menu items, with the click actions of a deleted button |
| `update_element_style` | `builder_edit` | off | yes | Change the style of an element (shared with Kuma) |
| `move_elements` | `builder_edit` | off | yes | Move elements within a page (shared with Kuma) |
| `create_element_actions` | `builder_edit` | off | no | Add workflow actions to buttons, forms and pages (shared with Kuma) |
| `update_element_action` | `builder_edit` | off | yes | Change a workflow action, such as one field value of a row action. Moving it to another table clears its field values (shared with Kuma) |
| `setup_page` | `builder_edit` | off | no | Add data sources, elements and actions to an existing page in one call. It is the only tool that adds a login form (`auth_form`), sets how many items a repeat shows per row, whether a form resets after submit, and a login button's label (shared with Kuma) |
| `setup_user_source` | `builder_edit` | off | no | Set up password login on a users table, with a login page. It also writes to a database: it can create a Users table with example rows, or add a Password field to an existing table (shared with Kuma) |
| `set_theme` | `builder_edit` | off | yes | Replace every theme setting of an application builder. Can't be undone (shared with Kuma) |
| `list_filterable_data_sources` | `data_sources_read` | on | no | List the application and dashboard data sources and automation nodes reading rows from a table (shared with Kuma) |
| `list_service_filters` | `data_sources_read` | on | no | List a data source's or node's filters, with its fields' filter types and select options (shared with Kuma) |
| `update_service_filters` | `data_sources_edit` | off | yes | Add, update and delete a data source's or node's filters and filter groups |
| `list_agents` | `agent_read` | on | no | List the workspace's Agents with their readiness, identity, tools, triggers, actions and channels (shared with Kuma) |
| `get_agent` | `agent_read` | on | no | Read one Agent's whole setup, with the values `apply_agent_setup` takes (shared with Kuma) |
| `list_agent_options` | `agent_read` | on | no | List what an Agent can be given: tools, models, identities, integrations, and trigger, action and channel types. Describes the fields of the types it's asked about (shared with Kuma) |
| `list_agent_conversations` | `agent_read` | on | no | List the conversations of an Agent the user can read, by who or what started them, or only the ones waiting for a decision (shared with Kuma) |
| `get_agent_conversation` | `agent_read` | on | no | Read a conversation's messages, tool calls and the calls waiting for a decision. Returns at once, also while the Agent still replies (shared with Kuma) |
| `preview_agent_action` | `agent_read` | on | no | Show what an Agent's action would send for some inputs, without sending it (shared with Kuma) |
| `apply_agent_setup` | `agent_edit` | off | yes | Create or change an Agent in one all-or-nothing call. Returns the setup that reverts it (shared with Kuma) |
| `test_agent` | `agent_edit` | off | no | Test an Agent with a prompt, a trigger's event or a visitor's message, in a private conversation (shared with Kuma) |

### Typical LLM workflow

```
list_applications
  └─ list_tables(database_id)
       └─ get_table_schema([table_id])   ← learn field names and types
            ├─ create_rows(table_id, [{Name: "Alice"}])
            ├─ update_rows(table_id, [{id: 1, Name: "Bob"}])
            └─ delete_rows(table_id, [1, 2])
```

Building and testing an Agent:

```
list_agent_options(describe=["local_baserow_rows_created", "local_baserow_create_row"])
  └─ apply_agent_setup(setup={name, instructions, run_as_identity_id, add_triggers, add_actions})
       └─ test_agent(agent_id, trigger_id)           ← as if the newest row was just created
            └─ get_agent_conversation(agent_id, conversation_uuid)   ← again while it's queued or running
```

The automation tools are in their own groups (`automation_read`, `automation_edit`, `automation_delete`) and are not part of the "Read only" preset, so a user turns them on at consent or later with **Edit tools**. A value that takes a formula is stored as written when it is a valid formula and quoted when it is a literal. A formula is invalid when it doesn't parse, or reads a `previous_node` path the node doesn't output (the paths `list_nodes` shows). An invalid formula comes back in `formula_errors` for the client to fix with `update_nodes`: on a new node the value is left empty, on an update it keeps what it had. A formula can name a node created earlier in the same call by its ref, as in `get('previous_node.trigger.0.id')`. Over MCP no model is called; Kuma repairs those values with its formula generator after the nodes are committed.

The dashboard tools are in the `dashboard_read`, `dashboard_edit` and `dashboard_delete` groups. `dashboard_read` is part of the "Read only" preset, because it only returns figures the user can already see on the dashboard. A widget is a `summary` (one field aggregated over the rows), a `chart` or a `pie_chart` (one or more series, optionally grouped by a field). Charts need a premium licence; without one the widget fails with the licence message. Each widget is saved on its own, so one that fails is listed in `errors` and the others are kept. An aggregation that doesn't fit a field, like `sum` on a text field, comes back in `errors` with the aggregations that do. A widget filters its rows through a view (`view_id`); filters on the data source itself are not offered. New widgets go where the dashboard places them by default.

The application tools `create_database`, `create_automation`, `create_dashboard` and `create_builder` create one application each, and the four `update_` tools rename one. They sit in the edit group of their area (`database_edit`, `automation_edit`, `dashboard_edit`, `builder_edit`). `create_dashboard` replaces `create_dashboards`. Endpoints store tool names, so an endpoint that stored `create_dashboards` loses that tool and has to turn on `create_dashboard`: an OAuth connection with **Edit tools** next to the app under **My settings > MCP server**, an endpoint key with `PATCH` on the endpoint.

`create_workflows` makes draft workflows, which do nothing. `publish_workflow` makes one live and is destructive, because it replaces the live copy and starts real effects such as sent emails and written rows; the client should ask the user first. `pause_workflow` stops a live workflow, and publishing again makes it live with the current draft. It is destructive too, because events while a workflow is paused are never run. `move_elements` is destructive because it changes where existing elements are.

The application builder tools are registered by the builder app (`baserow.contrib.builder.mcp`) and need no licence. `setup_user_source` and the `auth_form` element need enterprise code, so `setup_user_source` is registered by the enterprise app, and an instance running with `BASEROW_OSS_ONLY` has the other builder tools without it; there, creating an `auth_form` is refused. They are in the `builder_read`, `builder_edit` and `builder_delete` groups. `builder_read` is part of the "Read only" preset. `builder_delete` holds `delete_element_items`, which deletes table columns and menu items with their click actions. Over MCP `update_element` can't remove them; Kuma's `update_element` still can. There is no tool for deleting an application, a page or an element. The shared code is in `baserow/contrib/builder/tools/`, with login in `baserow_enterprise/builder/tools/`, and an MCP tool never offers the Kuma-only parameters (`known_refs`, `known_data_source_refs`, `column_name_beats_description`, `defer_required_formulas`). A formula that is not valid comes back in `formula_errors` for the client to fix with the matching `update_` tool, and no model is called. A table column's formula is the exception: a new or changed one that is not valid refuses the whole `update_element`. When `update_element` changes the text of a button that also shows a notification, the result has a `note` naming that action, which stays as it was. The action tools say `element_action` because an action in the automation tools is a workflow node. Kuma uses the same names, and also has `add_element_action_field_mapping`, which MCP leaves out because `update_element_action` sets one field value and keeps the others. `set_theme`, `update_builder`, `update_page`, `update_data_source`, `update_element`, `update_element_style` and `update_element_action` are destructive (as is `delete_element_items`), because each overwrites stored values: `set_theme` replaces every theme setting, `update_element_action` also clears an action's field values when it moves to another table, and the rest replace the values they're given. `update_database`, `update_automation` and `update_dashboard` are destructive for the same reason, like `update_table`.

Every tool call runs with the undo session `mcp-<endpoint id>`, the same for each request because Streamable HTTP keeps no connection, and with a new action group, so the `undo` tool takes back everything one call changed. Undo history is deleted after `MINUTES_UNTIL_ACTION_CLEANED_UP`, 120 minutes by default. `set_theme`, `publish_workflow`, `create_row_comments` and changes to an Agent's configuration can't be undone: `undo` skips them and takes back the change before them. Creating and renaming an Agent can be undone, like for any application, also while a channel is on. The tool only finds changes made through the same endpoint key or OAuth grant, never the browser's, and every client and chat on that key or grant shares one undo history: Ctrl+Z in Baserow doesn't undo MCP writes, and `undo` doesn't undo changes made in the web app. The undo API (`/api/user/undo/`) reaches them too when it's sent the `ClientSessionId: mcp-<endpoint id>` header by the endpoint's user. It undoes at most `MAX_UNDOABLE_ACTIONS_PER_ACTION_GROUP` actions of a call per request, and it doesn't wait for or hold back the endpoint's running MCP calls.

Nothing holds back the endpoint's other calls while `undo` or `redo` runs. When one of them changes data during an `undo`, the `undo` stops there and leaves the rest of the call undone only in part; the next `undo` takes back that newer change first and the one after finishes the call. A change that lands just as the `undo` moves on to the next part is taken back by that same `undo`, which then stops. When part of a call couldn't be undone, `undo` refuses to go on into the rest of that call while `redo` can still restore it; one `redo` then restores the whole call. Once another change was made through the endpoint, `redo` can't restore it and `undo` goes on with the older parts.

The data source filter tools are in their own groups (`data_sources_read`, `data_sources_edit`), outside the "Read only" preset. They work on builder data sources, dashboard data sources and automation nodes that list, get or aggregate rows (`baserow/contrib/integrations/local_baserow/service_filters/`). Each owner registers a `ServiceFilterTargetType` that finds it, checks permissions, checks its formula values and saves through its own undoable action. `update_service_filters` takes structured operations (`add_filter`, `update_filter`, `delete_filter`, group operations, `set_filter_type`) and applies all of them or none. A builder data source's formula values may only read the page parameters and the user; an automation node's only the nodes running before it; a dashboard's are raw values, and it has no filter groups. Kuma uses the same functions, but turns the user's words into operations with its own agent first, both in the chat and from "Create with Kuma" in the filter form.

The Agent tools are in the `agent_read` and `agent_edit` groups. `agent_read` is part of the "Read only" preset. The shared code is in `baserow/contrib/agent/tools/`, and its limits are the same for MCP and Kuma:

- No tool turns a trigger or channel on, stops a tool or action from asking first, turns web fetch on, or decides a held call. A person does that in Baserow.
- Triggers and channels are added turned off, and one whose values change is turned off. A tool or action that changes data asks first when it's added, as does every connected app's tool, and an action that changes data asks first again after any change.
- While a trigger or channel is on, `apply_agent_setup` refuses another identity. While a trigger is on, it also refuses what steers an Agent that opens web pages, changes data or uses a connected app without asking: new instructions, turning web search on, adding or turning on an action, and a new name, description or inputs for one. While a channel is on, it refuses all of these whatever the Agent may do, and whatever else would reach visitors before anyone checked it: another name or suggested messages, granting a tool, completing an action, changing the service of one that reads without asking, and turning on a connected app's tool. The refusal says why, so that the client can tell the user. A channel without its licence counts as on. An action that ends up turned off can be changed freely, though adding one is always refused while a channel is on. The change goes through when the same call turns the trigger or channel off.
- What a tool deletes is turned off first, so it comes back from the trash turned off.
- Secrets are never returned: no password, API key, webhook URL, inbound email address or channel link. How an HTTP request action hides its fixed values is in [Agent actions](agent-actions.md#http-request).

In a test, every tool that changes data, every action, every connected app's tool and every web page to open asks first. Web search doesn't, as the AI provider runs it. `held_by_test` marks a call that would run without approval outside a test. `undo` doesn't cover an Agent's configuration: to revert a change, send the `revert.setup` that `apply_agent_setup` returned. `revert.cannot_undo` lists what stays. An old value that can't be saved any more, like a table that is gone, makes the revert fail with the reason, and the client sends it again without that value.

The audit log tools are in their own group (`audit_log_read`), registered by the enterprise app. They are off in the "Read only" preset and on new endpoint keys (`off_by_default`), so a user has to turn them on. They only read the audit log of the endpoint's workspace, not the instance-wide log.

## Adding a new tool

1. Write the tool as a shared function in the `tools/` package of the app that owns it, for example `baserow/contrib/database/tools/`, so Kuma and the Agent Builder can use it too (see [Shared tools](#architecture)).
2. Add a `FunctionMCPTool` subclass in the app's `mcp/*/tools.py` with `function` set to it, plus `type`, `title`, `group` and `read_only`. Its input schema comes from the function's signature and its description from the docstring.
3. Only for an MCP-only tool, extend `MCPTool` instead, assign a Pydantic model to `input_schema` and implement `_sync_call(self, endpoint, args)`.
4. Register it with `mcp_tool_registry` in the `ready()` of the app that owns it, for example `backend/src/baserow/contrib/database/apps.py`.
5. Add tests next to the other tools of that app, for example in `backend/tests/baserow/contrib/database/mcp/`.
6. Add it to the tools table above, to the table in [section 3 of the test plan](../testing/mcp-test-plan.md#3-available-tools), and to the matching skill in [baserow/baserow-mcp](https://github.com/baserow/baserow-mcp).
7. Release baserow-mcp when a skill changed. Clients list a new tool as soon as the server has it and the user allows it, but the ChatGPT plugin keeps its old skills until a new ZIP is uploaded to the OpenAI Platform, submitted for review and published. A skill that says a tool doesn't exist can stop the agent from using it, so don't list what the server can't do unless it's needed.

Set `enabled = False` on the class if the tool should not be exposed to MCP clients yet.

## Testing

See [docs/testing/mcp-test-plan.md](../testing/mcp-test-plan.md) for manual testing instructions.

```bash
# Server, transports and OAuth
just b test tests/baserow/core/mcp/

# Tools and services
just b test tests/baserow/contrib/database/mcp/

# Agent tools
just b test tests/baserow/contrib/agent/mcp/ tests/baserow/contrib/agent/tools/

# Endpoint API
just b test tests/baserow/api/test_mcp_views.py

# OAuth audit log (enterprise)
just b test ../enterprise/backend/tests/baserow_enterprise_tests/audit_log/test_mcp_oauth_audit_log.py

# Service layer only
just b test tests/baserow/contrib/database/mcp/test_mcp_services.py
```
