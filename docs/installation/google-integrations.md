# Google integration setup

Google integrations connect accounts for Gmail and Google Sheets services. They use Baserow's
[shared OAuth account integration](oauth-account-integrations.md), including sign-in,
reconnection, token refresh, permissions, and the lifecycle of copied connections.
Calendar actions, Gmail attachments, replies and sender aliases are not supported.

## Enable the feature

Google integrations, Gmail actions and Sheets services are disabled by default. Add
`google-integration` to `FEATURE_FLAGS` on the backend, workers and frontend,
then restart them. Preserve any other enabled flags. `FEATURE_FLAGS=*` also
includes Google services, so remove the wildcard to disable this feature.

Turning the flag off hides Google, Gmail and Sheets from creation menus and
prevents account creation, OAuth sign-in and requests through existing
integrations, including Sheets reads and writes. Saved
integrations and workflows remain stored for when the flag is enabled again.

## Before you start

Use a Google account that you can add as a test user. The account used to create the
Cloud project can have a non-Gmail email address, but the account used to send mail
must have Gmail enabled, either through Gmail or Google Workspace. Google's
[Gmail quickstart](https://developers.google.com/workspace/gmail/api/quickstart/js)
lists this requirement.

You will create an **OAuth client ID** and a **client secret**. Baserow uses these
credentials to request permission from the account that signs in. You do not need
to create an API key or a service account for this integration.

## Create a Google Cloud project and enable Gmail

1. Open the [Google Cloud console](https://console.cloud.google.com/).
   Start from the console rather than the optional Google Cloud free-trial signup.
2. Open the project selector at the top of the page and choose **New project**.
3. Enter a name such as `Baserow Gmail Test`, then create the project.
4. Select that project in the project selector. Keep it selected for the following
   configuration steps.
5. Open **APIs & Services → Library**, search for **Gmail API**, open it and click
   **Enable**. If the page offers **Manage**, it is already enabled.

## Configure the consent screen and test users

1. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview).
   Click **Get started** if the project has not been configured yet.
2. Under **Branding**, enter an application name such as `Baserow Test`, choose
   your user support email, and complete the contact information.
3. For testing with personal Google accounts, choose the **External** audience.
   Keep the application in **Testing** rather than publishing it for general use.
4. Under **Audience → Test users**, add the Google account you will sign in with
   from Baserow. This may differ from the account that owns the Cloud project.
5. Under **Data Access → Add or remove scopes**, add:
   - `openid`
   - `https://www.googleapis.com/auth/userinfo.email`
   - `https://www.googleapis.com/auth/gmail.send`
6. Save the configuration. Do not add Calendar or mailbox-reading scopes for the
   Gmail send action.

Google describes these settings in its
[consent screen configuration guide](https://developers.google.com/workspace/guides/configure-oauth-consent).

## Create the OAuth web client

1. In **Google Auth Platform → Clients**, click **Create client**.
2. Choose **Web application** as the application type and enter a name such as
   `Baserow local`.
3. Under **Authorized redirect URIs**, click **Add URI** and enter:

   ```text
   <PUBLIC_WEB_FRONTEND_URL>/integrations/google/oauth-callback
   ```

   Replace the placeholder with your frontend's public origin. For example, if
   Baserow runs at `http://localhost:22081`, enter:

   ```text
   http://localhost:22081/integrations/google/oauth-callback
   ```

   The Google integration form also displays the exact URI for the installation.
   Register the frontend URI, including its port, path and scheme, with no trailing
   slash. Use HTTPS for deployed installations; localhost development can use HTTP.
4. Click **Create** and save the **Client ID** and **Client secret** securely.
   Enter the secret only in your local configuration or integration form, not in
   chat messages, screenshots or source control.

See Google's [credential creation guide](https://developers.google.com/workspace/guides/create-credentials)
for the web-client configuration.

## Connect the account in Baserow

For a local test, use a custom client:

1. Open a Baserow Automation or Application Builder application, then open its
   **Integrations** settings. Database button actions also offer integration
   creation and editing from their integration dropdown.
2. Add a **Google** integration and give it a recognizable name.
3. Choose **Custom client**, then paste the **Client ID** and **Client secret**
   from Google into the corresponding fields.
4. Save the integration, then reopen it. The client must be saved before signing in.
5. Click the Google sign-in button. Allow the popup if your browser blocks it.
6. Sign in with the account added under **Test users**, and review the permissions.
7. After the popup returns to Baserow, check the displayed account and its connected
   status. An identity-only connection does not yet authorize sending Gmail messages.

To share a client across the installation instead, configure
`BASEROW_GOOGLE_OAUTH_CLIENT_ID` and `BASEROW_GOOGLE_OAUTH_CLIENT_SECRET` on the
backend and workers, restart them, and choose **Baserow client** in the integration.
Builders do not need to enter the installation's secret in each integration.

## Test a Gmail action

1. Add a **Gmail send email** action to an Automation workflow, an Application
   Builder workflow, or a Database button field.
2. Select the connected Google integration.
3. If Baserow asks for Gmail sending permission, sign in through the action's
   account form and grant that permission.
4. Use an address you control as the recipient, enter a subject and body, and run
   the action. The sender is the connected Google account.
5. Check the recipient's inbox and spam folder. A successful action returns `id`
   and `threadId`, which later formulas can use.
6. To exercise the other composer fields, repeat with Unicode content, optional
   Cc/Bcc recipients, and plain text or HTML bodies.

The service does not retry a timed-out send: delivery might already have occurred.
Review execution history before explicitly retrying an Automation action.

## Troubleshooting the connection

| Symptom | What to check |
| --- | --- |
| Google reports `redirect_uri_mismatch` | Compare the URI registered in Google with the URI shown in Baserow. Scheme, host, port, path and trailing slash must match exactly. |
| Google refuses access while the app is in Testing | Add the account being used under **Audience → Test users** in the same Cloud project. A Workspace administrator may also need to approve access. |
| Baserow says Google is not configured | For a custom client, save both credentials and reopen the integration. For the Baserow client, configure the backend and worker environment variables. |
| The account connects but Gmail sending is unavailable | Grant the sending permission from the Gmail action and confirm the connected account has Gmail enabled. |
| The popup does not open | Allow popups for your Baserow origin, then start sign-in again. |

## Connection behavior

Changing a Google integration's client configuration requires reconnecting it.

Baserow binds each connection to both the OAuth client ID and its secret. Rotating
`BASEROW_GOOGLE_OAUTH_CLIENT_SECRET` therefore makes every integration using the
**Baserow client** appear disconnected and prevents sending until each integration
is reconnected, even if Google still accepts its refresh token. Integrations using
custom clients are unaffected by a rotation of the installation client; changing
a custom client's secret requires reconnecting that integration instead.

Plan a reconnection window when rotating credentials. Update the environment on
all backends and workers, restart them, then reconnect each affected integration
before resuming its Gmail actions.

The [shared account guide](oauth-account-integrations.md) explains account switching,
disconnecting, and how published and other copies retain their connection.

Gmail permission is requested incrementally. Declining it leaves Gmail sending
unavailable until it is granted. No sign-in starts during public action execution.

## Hosted OAuth verification

`gmail.send` is a **sensitive** Google OAuth scope. An externally available hosted
client must complete Google's applicable verification before general use. Configure
verified domains, homepage, privacy policy and scopes in Google Auth Platform.
During testing, add test users. Testing-mode token expiry and Workspace administrator
policies may require reconnecting.

See Google's [OAuth web server guide](https://developers.google.com/identity/protocols/oauth2/web-server)
and [Gmail scope classifications](https://developers.google.com/workspace/gmail/api/auth/scopes).

## Google Sheets services

Sheets uses the same Google integration as Gmail. Select the existing connection
in each service; create another Google integration to use another account. Sheets
services do not require Gmail or Calendar permissions. Existing Gmail services do
not request Sheets permissions. Consent adds service-specific grants to the
connection, using the existing token refresh and reconnect flow.

### Enable Sheets and choose permissions

Enable **Google Sheets API** in the OAuth client's Google Cloud project, then add
the scopes needed by your services under **Data Access**:

| Service | Scope | Accessible spreadsheets |
| --- | --- | --- |
| Create spreadsheet | `https://www.googleapis.com/auth/drive.file` | Creates a file owned by the connected account. |
| Metadata, worksheets, range/row reads, find rows | `https://www.googleapis.com/auth/spreadsheets.readonly` | Existing spreadsheets the account can read. |
| Worksheet changes and row/range writes | `https://www.googleapis.com/auth/spreadsheets` | Existing spreadsheets the account can edit. Also satisfies read services. |

Read/write Sheets scopes apply to entire files, including all their worksheets.
They cannot be restricted to the range entered in a service. They are sensitive
scopes: hosted clients must complete Google's applicable OAuth verification.
`drive.file` is non-sensitive and is recommended by Google for per-file access.
However, entering an arbitrary existing spreadsheet ID does not authorize that
file under `drive.file`. This implementation uses it only for creation; subsequent
read/write services request the corresponding Sheets scope. A future Google Picker
could grant per-file access for existing spreadsheets. There is no Drive file
listing or picker here, no broad Drive scope, and no Drive API call; only the
Sheets API needs enabling for these services.

The self-hosted client, callback URL, installation environment variables and test
user setup are the same as above. Grant Sheets access from the service's account
form after saving a custom client. Denied consent leaves that service unavailable
without requiring existing Gmail connections to be replaced.

See Google's [scope guide](https://developers.google.com/workspace/sheets/api/scopes)
and [incremental authorization guide](https://developers.google.com/identity/protocols/oauth2/web-server#incrementalAuth).

### Configure and use services

All fifteen services are available as Automation steps. Read services are also
Application Builder data sources; write services are Application Builder workflow
actions and Database button actions.

| Services | Behavior |
| --- | --- |
| Create/get spreadsheet | Create a titled file or retrieve metadata, including locale/time zone. |
| List/create/rename/delete worksheet | List tab properties or change a tab. Renaming/deleting takes its numeric worksheet ID, including zero. Deleting removes the entire tab. |
| Read range | Read a cell, row or rectangular range, such as `A1` or `A2:D2`. |
| List/find rows | Scan a bounded window, optionally using row 1 as headers. Find uses a one-based column number and exact, case-sensitive, type-sensitive equality. |
| Append/update range | Write row arrays; append uses Google's detected table within the search range and inserts rows. Its actual written range can differ from the input. |
| Batch update values | Update up to 100 explicit worksheet/range/value entries atomically. |
| Clear range | Empty values while preserving formatting and row positions. |
| Insert/delete rows | Shift subsequent rows down/up; use a one-based starting row and count. |

Spreadsheet inputs accept an ID or a `https://docs.google.com/spreadsheets/d/...`
URL. A worksheet input accepts a title string or a numeric sheet ID; a string
`"123"` means the title, while the number `123` means the ID. Range reads/writes
using numeric IDs require one additional metadata request.
List/find services always fetch metadata once per call to resolve the worksheet
and its grid bounds, regardless of whether a title or ID is supplied. Batch entries
use title strings.
Ranges contain only explicit A1 cells, without a worksheet prefix: names are
quoted and escaped separately. Whole-column, whole-row and named ranges are not
accepted. Values and identifiers can all come from formulas.

For example, an update's values can resolve to `[["Alice", 12, true], ["Bob", "", null]]`.
Empty text clears a cell, null skips it, and missing cells in a ragged input row
are untouched. `RAW` is the default and writes strings literally, including text
starting with `=`. `USER_ENTERED` parses formulas, numbers and dates using the
spreadsheet's locale; use RAW for literal text from untrusted sources. Reads offer
formatted values, underlying values or formula text. Date/time rendering can be
serial numbers or formatted strings; it has no effect with formatted value mode.
Locale and spreadsheet time zone affect interpretation and display.

Read outputs contain `spreadsheetId`, `worksheet`, `range`, `columns`, and `rows`.
Each row has `rowNumber`, typed `values`, and `cells` keyed by unique column names.
Missing headers become `column_1`, etc.; duplicate keys receive `_2`, `_3`, etc.
Omitted cells are padded with empty text. Interior empty rows remain; trailing
empty rows omitted by Google are not synthesized. Row numbers are positions, not
stable record IDs: concurrent edits and insertions/deletions can change them.
Append outputs include Google's `updates` counts/range and `firstRow`/`lastRow`
when Google returns a written range. Batch outputs include each range's
response and aggregate counts.

### Limits and continuation

Each value range supports at most **1,000 rows, 100 columns and 10,000 cells**.
Writes and transformed results are limited to **2 MB of encoded JSON**, and batch
writes to **10,000 cells in total**. Oversized results are rejected before they are
returned or persisted, including expansion caused by repeated header keys. Reduce
the row limit/range size or shorten headers to retrieve a smaller result. Split
larger work into separate steps. These are Baserow limits,
independent of Google's quotas and grid limits.

List/find inputs specify `start_row`, `limit` (rows scanned, not matches returned),
and `last_column`. With headers enabled, row 1 supplies headers on every call;
data starts at row 2 or the requested later position. Feed `nextRow` into the next
call's `start_row`. Continuation uses the worksheet's allocated grid row count,
not the number of values Google returns: trimmed or entirely empty windows still
return a next position while rows remain in the grid. The last window is clamped
to the grid boundary and returns null. This can require scanning empty allocated
rows after the last populated row. The values API has no page tokens. Continuation
does not provide a snapshot against concurrent edits.

Transient quota/server errors on reads retry twice, with 1- and 2-second delays
within the request deadline. A write that may have reached Google, such as a
timeout or a server error, stops the Automation run even when the node is
configured to retry transient errors: a timed-out append or row deletion may
already have succeeded. Review the sheet before retrying. Quota refusals and
failed sign-in refreshes left the sheet unchanged, so the node's retry policy
still applies to them.
The shared OAuth transport can refresh a refused token once. Permission failures
suggest checking consent, sharing, protected cells and API enablement; missing
files/tabs and invalid inputs have separate errors.

Google currently documents 300 reads and writes per minute per project, with 60
per user per project for each category. Quotas can vary by project; see
[usage limits](https://developers.google.com/workspace/sheets/api/limits),
[value operations](https://developers.google.com/workspace/sheets/api/guides/values)
and [spreadsheet updates](https://developers.google.com/workspace/sheets/api/guides/batchupdate).

Continuous synchronization, change triggers, formatting, charts, pivots and Apps
Script are outside these services. Automated tests mock Google; live OAuth and
spreadsheet mutations require validation with an explicitly authorized test file.

### Choosing a worksheet

Enter a spreadsheet URL or ID and open **Choose a worksheet** to load the
connected account's tabs. The searchable list is the worksheet field's default
raw input. It saves the numeric ID, so renaming a tab keeps the selection valid.
Use **Use formula** to enter a title, numeric ID or dynamic expression.
**Pick from list** switches back to the selector.

For a dynamic spreadsheet, enter a worksheet manually. In fields that accept
both titles and IDs, raw text such as `0` means a title and `#gid=0` means the
tab with ID zero. A formula can return the number `0` for the same ID or the
string `'0'` for the title. Fields labelled **Numeric worksheet ID** always
take the number directly.

If the picker reports that **Google Sheets API is disabled**, open the Google
Cloud project containing your OAuth client, go to **APIs & Services → Library**,
find **Google Sheets API**, and click **Enable**. Wait a few minutes and retry.
OAuth sign-in and granting Sheets permissions alone do not enable this API.
