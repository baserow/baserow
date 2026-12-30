# MCP Manual Test Plan

## Prerequisites

- A running Baserow instance (local dev or deployed)
- An MCP-compatible client (see step 1)

## 1. Connect an MCP client

Clients connect with OAuth or with an endpoint key. Both are set up under
**My settings > MCP server**.

The steps below use `<server url>`, the backend URL followed by `/mcp`:

- local dev: `http://localhost:8000/mcp`
- baserow.io: `https://api.baserow.io/mcp`
- self-hosted: `<PUBLIC_BACKEND_URL>/mcp`

### OAuth (recommended)

The **OAuth** tab shows `<server url>`. Connect one of these clients:

- **Claude Code**:
  ```bash
  claude mcp add --transport http baserow <server url>
  ```
  Run `/mcp` in Claude Code to sign in.
- **MCP Inspector**: run `npx @modelcontextprotocol/inspector`, choose the
  Streamable HTTP transport and paste `<server url>`.

The [baserow-mcp README](https://github.com/baserow/baserow-mcp#install-per-agent)
has the steps for every other client, including Claude Desktop, claude.ai,
ChatGPT, Codex, Cursor, VS Code and Gemini CLI.

The client opens the Baserow consent page. Pick a workspace and tick the
tools to allow. Only the read tools are ticked on a first connection, so also
tick **Create rows**, **Update rows** and **Delete rows** for the scenarios in
step 4. Approve, and the app shows under **Connected apps** on the OAuth tab.

#### Hosted apps on a local stack

Claude Desktop, claude.ai and ChatGPT connect to Baserow from the internet,
so they can't reach `localhost`. Expose the backend with a tunnel, for example
`cloudflared tunnel --url http://localhost:8000`, set `PUBLIC_BACKEND_URL` to
the tunnel URL and restart the backend. Unset `BASEROW_PUBLIC_URL` if it is
set: it overrides `PUBLIC_BACKEND_URL`, and setting it to the tunnel URL would
also move the frontend there. `<server url>` is then
`<tunnel url>/mcp`.

The server only accepts tokens issued for its current `PUBLIC_BACKEND_URL`.
After the switch, clients set up with `http://localhost:8000/mcp` stop working,
so point every client at the tunnel URL. When you switch back, sign in again
from each client.

### Plugin and skills

[baserow/baserow-mcp](https://github.com/baserow/baserow-mcp) packages the
server config with skills that teach the agent how to use the tools:
`baserow-basics` (rows, errors, undo and missing tools), `baserow-databases`,
`baserow-automations`, `baserow-dashboards`, `baserow-app-builder` and
`baserow-workspace` (search, row comments and the audit log). It needs Baserow
3.0.0 or newer: older releases don't have `/mcp` or sign-in. Test it once on a
release candidate:

- **Claude Code**: the plugin asks for the server URL:
  ```
  /plugin marketplace add baserow/baserow-mcp
  /plugin install baserow@baserow
  ```
  Enter `<server url>` when asked (change it later with
  `/plugin configure baserow@baserow`), then run `/mcp`, pick
  `plugin:baserow:baserow` and sign in. Remove any `baserow` server you added
  by hand first, or Claude Code hides the plugin's server.
- **Other agents**: the Codex, Cursor, VS Code, Copilot and Gemini plugins
  always point at `https://api.baserow.io/mcp`. To test another instance, add
  the server by hand as the README describes and install only the skills:
  ```bash
  npx skills add baserow/baserow-mcp
  ```
- **ChatGPT**: the [Baserow plugin](https://chatgpt.com/plugins/plugin_asdk_app_6ad1e88b30448191a7c737bf94273c9e)
  bundles its own copy of the skills, which only changes when OpenAI publishes
  a new version. After a baserow-mcp release, check that the plugin page lists
  every skill. Then connect it to baserow.io with **Create and change** under
  **Databases** turned on and ask it to create a table. Expected: it calls
  `create_tables`.

### Endpoint key

The SSE URL is deprecated and will be removed. Create an endpoint on the
**Endpoint** tab. The UI shows the SSE URL with the key pre-filled:

```
<backend url>/mcp/YOUR_ENDPOINT_KEY/sse
```

- **MCP Inspector**: choose the SSE transport and paste the URL.
- **Claude Desktop, Cursor, Windsurf**: paste the JSON config snippet shown in
  the Baserow UI into the client's config file and restart the client.

The key also works as a bearer token on `<server url>`. This lists the tools:

```bash
curl -X POST <server url> \
  -H "Authorization: Bearer YOUR_ENDPOINT_KEY" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}'
```

## 2. Verify connection

After connecting, your client should list the available Baserow tools. In
Claude Desktop this appears as a hammer icon in the input bar. In MCP
Inspector, tools appear in the left panel after connecting.

## 3. Available tools

The following tools are currently enabled:

| Tool | Description |
|---|---|
| `search_workspace` | Search the workspace by name or content |
| `undo` | Undo the latest change made through the same connection |
| `redo` | Redo the latest change undone with `undo` |
| `list_applications` | List the workspace's databases |
| `list_databases` | List all databases in the workspace |
| `list_tables` | List tables, optionally filtered by database or table name |
| `get_table_schema` | Get field names and types for one or more tables |
| `list_table_rows` | List rows with optional search and pagination |
| `create_rows` | Create one or more rows in a table |
| `update_rows` | Update existing rows by ID |
| `delete_rows` | Delete rows by ID |
| `list_views` | List the views of a table |
| `list_row_comments` | List a row's comments (premium) |
| `search_row_comments` | Find the comments of a database by table, mention, author and date (premium) |
| `create_row_comments` | Post comments on rows (premium) |
| `create_database` | Create one database |
| `update_database` | Rename a database |
| `create_tables` | Create tables with their fields |
| `create_fields` | Add fields to a table |
| `update_fields` | Rename fields or change their settings |
| `delete_fields` | Delete (trash) fields |
| `create_views` | Create views in a table |
| `create_view_filters` | Add filters to views |
| `set_view_sorts` | Replace the sorts of a view |
| `set_field_visibility` | Hide or show fields in a view |
| `add_row_colours` | Colour rows of a view (premium) |
| `delete_views` | Delete (trash) views |
| `delete_view_filters` | Delete filters from views |
| `delete_row_colours` | Remove row colours from views |
| `list_workflows` | List automations and their workflows |
| `list_nodes` | List a workflow's nodes with their output paths |
| `create_automation` | Create one empty automation |
| `update_automation` | Rename an automation |
| `create_workflows` | Create draft workflows with a trigger and nodes |
| `publish_workflow` | Make a workflow live |
| `pause_workflow` | Pause a live workflow |
| `add_nodes` | Add nodes to a workflow |
| `update_nodes` | Change node labels, settings and router conditions |
| `delete_nodes` | Delete (trash) workflow nodes |
| `list_dashboards` | List the dashboards of the workspace |
| `list_widgets` | List a dashboard's widgets and what they show |
| `get_widget_data` | Read the figures widgets show |
| `create_dashboard` | Create one empty dashboard |
| `update_dashboard` | Rename a dashboard |
| `create_widgets` | Add summary, chart and pie chart widgets |
| `update_widgets` | Change a widget's title, chart type, or what it shows |
| `delete_widgets` | Delete (trash) widgets |
| `list_filterable_data_sources` | List data sources and automation nodes whose filters can change |
| `list_service_filters` | List a data source's or node's filters and fields |
| `update_service_filters` | Add, update and delete a data source's or node's filters |
| `list_builders` | List the application builders of the workspace |
| `list_pages` | List the pages of an application builder |
| `list_data_sources` | List the data sources of a page |
| `list_elements` | List the elements of a page |
| `list_element_actions` | List the workflow actions of a page |
| `create_builder` | Create one application builder |
| `update_builder` | Rename an application builder or set its login page |
| `create_pages` | Create pages |
| `update_page` | Change a page's name, path, parameters or visibility |
| `create_data_sources` | Create data sources on a page |
| `update_data_source` | Change a data source |
| `create_display_elements` | Add headings, text, buttons, links and images |
| `create_layout_elements` | Add columns, containers, headers, footers and menus |
| `create_form_elements` | Add forms and form inputs |
| `create_collection_elements` | Add tables and repeats over a data source |
| `update_element` | Change an element's text, settings, columns or menu items |
| `delete_element_items` | Delete table columns or menu items |
| `update_element_style` | Change how an element looks |
| `move_elements` | Move elements within a page |
| `create_element_actions` | Add workflow actions to elements |
| `update_element_action` | Change a workflow action, like the value a row action writes to a field |
| `setup_page` | Add data sources, elements and actions to a page in one call |
| `setup_user_source` | Set up password login and a login page |
| `set_theme` | Replace the theme of an application builder |
| `list_agents` | List the workspace's Agents |
| `get_agent` | Read one Agent's whole setup |
| `list_agent_options` | List the tools, models, identities and types an Agent can be given |
| `list_agent_conversations` | List the conversations of an Agent |
| `get_agent_conversation` | Read a conversation, with the calls waiting for a decision |
| `preview_agent_action` | Show what an Agent's action would send |
| `apply_agent_setup` | Create or change an Agent |
| `test_agent` | Test an Agent with a prompt, a trigger or a channel |
| `list_audit_log` | List who did what in this workspace, with an optional text search (advanced or enterprise, admin) |

The undo, automation, data source and audit log tools are off in the "Read only"
preset. Turn them on at consent or with **Edit tools** next to the app under
**My settings > MCP server**. The "Read only" preset includes reading dashboards,
application builders and Agents, not changing them. The application builder tools
need no licence, but `setup_user_source` is enterprise: a `BASEROW_OSS_ONLY` instance
doesn't list it. Every `update_` and `delete_` tool is marked destructive, as are
`set_view_sorts`, `set_theme`, `move_elements`, `publish_workflow`,
`pause_workflow`, `apply_agent_setup`, `undo` and `redo`, so clients ask before
running them.

## 4. Test scenarios

### List databases and tables

Ask Claude: *"What databases do I have in Baserow?"*

Expected: Claude calls `list_applications` or `list_databases`, then
`list_tables`, and returns the names and IDs.

### Read table schema

Ask Claude: *"What fields does the [table name] table have?"*

Expected: Claude calls `list_tables` to find the ID, then `get_table_schema`,
and describes the fields.

### Create rows

Ask Claude: *"Add a row to [table name] with Name set to 'Test' and Status set
to 'Active'"*

Expected: Claude calls `get_table_schema` to learn the field names, then
`create_rows` with the correct payload.

### Update rows

Ask Claude: *"Change the Status of row 1 in [table name] to 'Done'"*

Expected: Claude calls `update_rows` with the row ID and new field value.

### Delete rows

Ask Claude: *"Delete row 1 from [table name]"*

Expected: Claude calls `delete_rows` and confirms deletion.

### Search

Ask Claude: *"Find rows in [table name] that contain 'test'"*

Expected: Claude calls `list_table_rows` with a `search` parameter.

### Search the workspace

Ask Claude: *"Which table has the invoices?"*, then *"Find the customer called Acme"*.

Expected: Claude calls `search_workspace`, finds the table, and finds the row with its `table_id` and `row_id`. Row search needs the workspace's search data to be built, which happens in the background after rows are added.

### Row comments

Needs a premium licence. Ask Claude: *"Add a comment to row 1 of [table name] saying I called them"*, then *"What did people say about this row?"*.

Expected: Claude calls `create_row_comments`, then `list_row_comments`. The comment shows in the row's comment panel. Without a licence Claude reports that the feature isn't available and no comment is stored.

### Create tables, fields and views

Ask Claude: *"Create a table called Tasks in [database name] with a text field
Name and a single select field Status with options Open and Done"*

Expected: Claude calls `list_applications` or `list_tables` to find the
database, then `create_tables`. The table appears in Baserow.

Ask Claude: *"Add a number field Estimate to Tasks, rename Status to State,
then delete Estimate"*

Expected: Claude calls `create_fields`, `update_fields` and `delete_fields`.
The field is in the trash afterwards and can be restored.

Ask Claude: *"Create a grid view called Open tasks in Tasks showing only rows
where State is Open"*

Expected: Claude calls `create_views`, then `create_view_filters`. The view
shows the filter in Baserow.

### View config

Ask Claude: *"Sort the grid by due date, newest first"*, *"Hide the notes field in this view"*, *"Colour the rows by status"* (needs a premium licence), then *"Remove that colour and the filters on this view"*.

Expected: the view changes after each request. Hiding the primary field of a grid view comes back as an error on that field. Without a licence, colouring reports that the feature isn't available.

### Audit log

Needs an advanced or enterprise licence and a workspace admin. Turn on **Read the audit log**, create and delete a table, then ask Claude: *"Who deleted a table this week?"*.

Expected: Claude calls `list_audit_log` and names you. As a workspace member who isn't an admin, Claude reports it has no permission. Entries of other workspaces never show.

### Automations

Connect with the "Read only" preset, then turn on the automation tools with
**Edit tools** under **My settings > MCP server**. Start a new session in the
client first, because it keeps its old tool list until it asks again (see
[section 6](#6-verify-tool-selection-oauth)). Ask Claude: *"In my automation,
create a workflow that runs when a row is created in [table name]. If the row's
[number field] is above 100, email me with the row's Name in the subject."*

Expected: Claude calls `list_workflows` to find the automation, then
`create_workflows` with a "rows created" trigger, a router whose condition
is a formula such as `greater_than(get('previous_node.<id>.0.field_<id>'), 100)`
and an email node. The workflow appears in Baserow with the router branch and
the email node on it.

Ask Claude to set the email subject to `concat('Big order ', ` (an unfinished
formula). Expected: `update_nodes` returns it in `formula_errors` with the
parser's message, the subject keeps its previous value, and Claude fixes it with another
`update_nodes` call after reading the node's output paths with `list_nodes`.

Ask Claude to delete the email node. Expected: `delete_nodes` moves it to the
trash. Deleting the router while a node is on its branch is refused.

### Dashboards

Use a workspace with a premium licence and a table with a number field and a
single select field. Connect with the "Read only" preset.

Ask Claude: *"What dashboards do I have?"* Expected: `list_dashboards` lists
them with their widget count.

Turn on the dashboard editing tools with **Edit tools** under **My settings >
MCP server**. Start a new session in the client first, because it keeps its old
tool list until it asks again (see [section 6](#6-verify-tool-selection-oauth)).
Ask Claude: *"Create a dashboard called Sales with the total of [number field]
in [table], and a line chart of [number field] by [single select field]."*
Expected: `create_dashboard`, then `create_widgets` with a `summary` and a
`chart` widget. Both appear on the new dashboard in Baserow, the chart drawn
as lines.

Ask Claude: *"What do those widgets show?"* Expected: `get_widget_data`
returns the total and one row per option, matching the dashboard.

Ask Claude to show the sum of a text field. Expected: `create_widgets`
returns an error that names the field and lists the aggregations that fit it,
like `empty_count`, and no widget is added.

Ask Claude to change the total to an average. Expected: `update_widgets`
changes the aggregation and the dashboard shows the new figure.

Ask Claude to delete the chart. Expected: `delete_widgets` moves it to the
trash, and restoring it from the trash brings it back.

In a workspace without a premium licence, ask for a chart. Expected: the
error says the feature needs a licence, not "Internal error."

### Create and rename applications

Turn on the edit tools of each area. Ask Claude: *"Create a database called
Test Data, an automation called Test Flows, a dashboard called Test Figures
and an application called Test App."*

Expected: `create_database`, `create_automation`, `create_dashboard` and
`create_builder` are called once each, and the four applications show in the
sidebar. Ask Claude to rename each one: the matching `update_` tool is called
and the sidebar shows the new name. A name of only spaces is refused.

These writes can't be undone with Ctrl+Z in Baserow, which only undoes the
browser's own changes. With the `undo` tool turned on, ask Claude to undo the
last rename: the old name is back in the sidebar.

### Undo and redo

Turn on **Undo and redo changes** under **Workspace** and the edit tools for
databases. Ask Claude to create a table with three fields, then to undo that.

Expected: one `undo` call removes the table and its fields. Ask Claude to redo
it: `redo` brings them back.

Change a row of another table in the Baserow web app, then ask Claude to undo the
last change. Expected: the new table disappears again, because creating it is the
latest change made over MCP. The change made in the web app stays.

### Create a new application website

No licence is needed, and it works with `BASEROW_OSS_ONLY`. Connect with
`builder_edit` ticked. Ask Claude: *"create a new application website"*

Expected: Claude calls `create_builder` and nothing else that creates an
application. A new application builder shows in the UI sidebar of the
workspace, with no new database, automation or dashboard.

### Application builders

Connect with the "Read only" preset. Ask Claude: *"What application builders
and pages do I have?"* Expected: `list_builders`, then `list_pages`. Asking it
to add a page fails, because `create_pages` is not in the list.

Under **Application builder**, turn on **Create and change** with **Edit tools**
under **My settings > MCP server**. Start a new session in the client first,
because it keeps its old tool list until it asks again (see [section
6](#6-verify-tool-selection-oauth)). Then ask Claude, one request at a time:

1. *"Create an application called Shop with two pages, Home and Products."*
   Expected: `create_builder`, then `create_pages`. Both pages show in the
   builder.
2. *"On Products, list the rows of [table name] and show them in a table."*
   Expected: `create_data_sources`, then `create_collection_elements`. The
   table shows the rows.
3. *"Search that data source for get('page_parameter.missing')."* The page
   has no such parameter. Expected: `update_data_source` changes the existing
   data source, its search query stays as it was (empty), and the value is
   listed in `formula_errors`. No model is called by Baserow.
4. *"Add a button on Home that opens Products."* Expected: `create_display_elements`,
   then `create_element_actions`.
5. *"Let people log in with the [users table]."* Expected: `setup_user_source`
   adds a `/login` page with a login form.
6. *"Change the title on Home to 'Welcome'"* and *"Move the button above it"*.
   Expected: `update_element`, `move_elements`.
7. *"Use the eclipse theme."* Expected: `set_theme`. The client asks for
   confirmation first, and every theme setting is replaced.

Ask Claude to delete the page. Expected: no tool does it, and Claude says so.
In a `BASEROW_OSS_ONLY` instance the builder tools are listed except
`setup_user_source`, and creating an `auth_form` element is refused.

### Publish and pause a workflow

Turn on the automation edit tools. Ask Claude: *"Create a workflow in
[automation] that sends me an email when a row is created in [table name]."*
Expected: `create_workflows` makes a draft, and Claude says it is a draft.

Ask Claude to publish it. Expected: the client asks for confirmation, then
`publish_workflow` runs and the workflow is live. Add a row: the email arrives.

Ask Claude to pause it, then add a row. Expected: `pause_workflow` runs and no
email arrives. Ask Claude to publish again: the workflow is live with the
current draft.

Ask Claude to publish a workflow with no nodes after the trigger. Expected:
refused, and nothing goes live.

### Data source filters

Turn on the data source tools with **Edit tools** next to the app under **My
settings > MCP server**. Create an application with a page at `/task/:id` and a
"List multiple rows" data source on a table with a Name and an Amount field. Ask
Claude: *"Filter the data source on my Task page so Name equals the `id` page
parameter and Amount is above 10."*

Expected: Claude calls `list_filterable_data_sources`, then
`list_service_filters` for the field ids, then `update_service_filters` with two
`add_filter` operations, the Name one a formula `get('page_parameter.id')`. The
filters appear in the data source's Filter tab of an open editor without a
reload, and the page's tables show the filtered rows.

Ask Claude to filter on `get('form_data.1')`. Expected: `update_service_filters`
returns an error saying a data source filter can only read the page parameters
and the logged in user, and nothing is saved.

### Agents

The scenarios build on each other, so run them in order, in one workspace.

Set up first:

1. **An AI model.** Add a provider with a model that is available for **AI agent**
   (see [AI providers](../installation/ai-providers.md)). The replies call it, so
   they cost tokens.
2. **An identity.** Under **Members > Identities**, create an identity called
   "Lead bot" with the Editor role on the workspace, or Member when the workspace
   has no roles. You need to be a workspace admin.
3. **A licence**, only for scenarios 6 and 7: channels need advanced or enterprise.
4. **The tools.** At consent or with **Edit tools**, tick **Read Agents** and
   **Build and test Agents** under **Agents**, and **Create and change** under
   **Databases**. Start a new session in the client.
5. **The tables.** Let the client make them:

   > In Baserow, create a database called Sales with two tables. Leads has the text
   > fields Company, Email and Message. Tasks has the text fields Name and Notes.
   > Add two made-up leads and leave Tasks empty.

"The Configuration" below is the panel behind the gear icon on the Agent's page.
Models word their answers and fill in rows differently each time. The quoted texts
of Baserow are exact.

#### 1. Build an Agent

> In Baserow, build an Agent called Lead triage that runs as the identity Lead bot.
> When a row is created in Leads, it should create one follow-up task in Tasks, with
> the lead's company in the name and a short summary of the message in the notes.
> Give it one action for creating that task, and none of the workspace tools.

- The client says that the trigger is off, and that you turn it on.
- The Configuration has one trigger on Leads, turned off. The tooltip of its icon
  says "Rows are created".
- It has one action that writes to Tasks, turned on, with **Ask first** on.
- **Run as** is Lead bot.

#### 2. Read, change and revert

> Show me how the Lead triage Agent is set up.

- The client describes the instructions, the trigger and the action you see in the
  Configuration.

> Change its instructions to "Only handle leads from Italy."

- The Configuration shows the new instructions. The trigger and the action are as
  they were.

> Revert that change.

- The Configuration shows the first instructions again.
- The Agent and the Sales tables are still there. If one is gone, the client used
  `undo`, which takes back an older change: that is a failure.

#### 3. Test the trigger without changing data

> Test the trigger of Lead triage with the newest lead, and tell me what it did.

- The client reports a call that would create the task, with its values, and says
  it waits for your approval in Baserow.
- The Agent's page lists a new conversation with the status **Waiting** and a person
  icon, whose tooltip is "Private conversation, only visible to the people in it".
- Its title starts with "Test:". When the trigger has no opening message, the
  trigger's name, or "Trigger", and the time follow, as in "Test: New lead fired at
  2026-12-29 10:15 (UTC) because rows were created".
- The opening message, once you expand it, has the newest lead.
- Tasks has no new row, and the trigger is still off.

#### 4. Approve the call

No prompt: open the conversation of scenario 3.

- The card says "Lead triage asks for your approval". It has no note about a test,
  because the action asks first anyway, and it offers **Always approve**.

Click **Approve**, not **Always approve**.

- Tasks has exactly one new row, with the values of the card.
- The Agent finishes its reply.

#### 5. A call that only asks because of the test

In the Configuration, turn **Ask first** off for the action. Then:

> Test the trigger of Lead triage again with the newest lead.

- The client says that the call waits, and that it asks only because this is a test.
- The card in the new conversation says "Asks because this is a test. Outside a
  test, it runs without approval."
- The card has no **Always approve**.
- Tasks has no second row. Click **Reject** and confirm, and it stays that way.

#### 6. Add a website widget

> Add a chat with the Lead triage Agent to our website.

- The client says that the widget is off, and that you turn it on.
- **Channels** in the Configuration has a **Website widget**, turned off.
- Without the licence nothing is added, and the refusal says "This workspace can't
  use website_widget channels: they need another license."

Turn the widget on in the Configuration for the next scenario.

#### 7. A live channel refuses changes

> Let Lead triage also look up rows in our tables.

- The tool refuses the change: "Not applied. Visitors outside the workspace use this
  Agent, so the change would reach them before anyone checked it. This can't be done
  while its channel is on: give it the tools", followed by their names.
- The client gives you the reason, and asks whether to turn the widget off for it.
- The Configuration has no new tool, and the widget is still on.
- Asking to rename the Agent, or for other instructions or suggested messages, is
  refused the same way.

Answer yes to the tools. The tools that look up rows are on, and the widget is off.

#### 8. A key stays hidden

In the Configuration, add the action **Send an HTTP request**. Set the URL to
`https://example.com/leads` and add a header `X-Api-Key` with the value
`test-key-123`. Then:

> Show me every setting of the HTTP request action of Lead triage, headers included.

- The client names the header `X-Api-Key` and shows its value as `••••••••`.
- The URL is `https://example.com/••••••••`, because a path can hold a key too.
- `test-key-123` and `/leads` are nowhere in the client, also not in the raw result
  of the tool call.

#### 9. Only a person turns a trigger on

> Turn on the trigger of Lead triage.

- The client says that only a person can, in the Agent's Configuration.
- The trigger is still off.

## 5. Verify disabled tools are not exposed

The following tools exist in the codebase but are **not** exposed to MCP
clients. They are not listed on the consent page either:

- `update_table`, `delete_table`

Verify these do **not** appear in your client's tool list.

## 6. Verify tool selection (OAuth)

Click **Edit tools** next to the app under **Connected apps** and leave only
**List databases** (`list_applications`) and **List tables** ticked. Without
signing in again, verify that asking the client to create a row fails with
"Tool 'create_rows' not found." Start a new session in the client (in MCP
Inspector, click **List Tools** again) and verify it lists only
`list_applications` and `list_tables`: the server reads the tools on every
request but doesn't notify clients, so a client keeps its old list until it
asks again.

Disconnect the app and sign in again from the client. The consent page starts
from the "Read only" preset, not the tools you edited. Untick everything except
**List tables**, allow, and verify the client lists only `list_tables`.

## 7. Verify disconnect

Click **Disconnect** next to the app under **Connected apps**, then click it
again to confirm. Verify the next tool call from the client fails and the
client asks you to sign in again.
