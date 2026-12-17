# Google integration setup

Google integrations connect accounts for Drive, Gmail and
[Google Docs actions and triggers](google-docs.md). They use Baserow's
[shared OAuth account integration](oauth-account-integrations.md), including sign-in,
reconnection, token refresh, permissions, and the lifecycle of copied connections.
Calendar actions, attachments, replies and sender aliases are not supported.

## Enable the feature

Google integrations and their services are disabled by default. Add
`google-integration` to `FEATURE_FLAGS` on the backend, workers and frontend,
then restart them. Preserve any other enabled flags. `FEATURE_FLAGS=*` also
includes Google services, so remove the wildcard to disable this feature.

Turning the flag off hides Google services from creation menus and prevents account
creation, OAuth sign-in and Google API requests through existing integrations. Saved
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

## Create a Google Cloud project and enable APIs

1. Open the [Google Cloud console](https://console.cloud.google.com/).
   Start from the console rather than the optional Google Cloud free-trial signup.
2. Open the project selector at the top of the page and choose **New project**.
3. Enter a name such as `Baserow Gmail Test`, then create the project.
4. Select that project in the project selector. Keep it selected for the following
   configuration steps.
5. Open **APIs & Services → Library**, enable **Google Drive API** for Drive services
   or **Gmail API** for Gmail actions. Enable both if needed. If the page offers
   **Manage**, the API is already enabled.

## Configure the consent screen and test users

1. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview).
   Click **Get started** if the project has not been configured yet.
2. Under **Branding**, enter an application name such as `Baserow Test`, choose
   your user support email, and complete the contact information.
3. For testing with personal Google accounts, choose the **External** audience.
   Keep the application in **Testing** rather than publishing it for general use.
4. Under **Audience → Test users**, add the Google account you will sign in with
   from Baserow. This may differ from the account that owns the Cloud project.
5. Under **Data Access → Add or remove scopes**, include the following scopes.
   - `openid`
   - `https://www.googleapis.com/auth/userinfo.email`
   - `https://www.googleapis.com/auth/gmail.send` for Gmail actions
   - The Drive scopes below for the operations you use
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

## Google Drive

Use the Google integration in the application or automation that will run the
service. Select the connection in the editor and grant the requested permission.
The account must have access to each file and destination. Use the same OAuth
client when you grant additional permissions. Publish again after reconnecting.

| Operation | Incremental scope |
| --- | --- |
| List or search, get metadata, new and updated file triggers | `https://www.googleapis.com/auth/drive.metadata.readonly` |
| Download or export PDF | `https://www.googleapis.com/auth/drive.readonly` |
| Upload, copy or create a folder | `https://www.googleapis.com/auth/drive.file` |

The per-file write grant works with files and folders authorized for this OAuth
app, including files the app created. Pasting an ID alone doesn't authorize an
existing file. The two read scopes are restricted. Review Google's
[Drive scope and verification requirements](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
before offering these services to external users.

### Files and folders

Builder data sources and the Dashboard data source API support the four reads.
Dashboard widgets that require a specific aggregation cannot display arbitrary
Drive files. Builder workflow actions, Automation actions and database service
buttons support reads and writes. Keep the IDs and filters of private data
sources under the editor's control. Public inputs used in a file ID formula can
let a visitor select other files accessible to the connected account.

- List files by name prefix, exact MIME type, and direct parent folder ID.
  For folders use `application/vnd.google-apps.folder`. Leave the shared drive ID
  empty for the personal corpus, or enter one shared drive ID to search that
  drive. The folder filter is independent of the drive ID. Paging starts at the
  beginning or an optional Drive page token. Each dispatch reads up to five
  pages of 100 files and returns up to 100 records (50 by default).
- Get metadata by file ID. Use the returned `id`, `name`, `mimeType`,
  `webViewLink` (when available), timestamps and `parents` in later formulas.
- Download binary files or export supported Workspace files as PDF. The
  `content` value is Base64 and `contentType` describes those bytes. The
  metadata still describes the original Drive file.
- Upload a single Baserow file value. A URL alone is insufficient. Supply a
  name to override the file name. Copy takes a source file ID and an optional
  new name. Create folder requires a name. For a shared drive destination,
  specify a parent folder there or use the shared drive ID for its root.
- Uploads and downloads are limited to 5 MB each. JSON responses are limited
  to 2 MB. A smaller installation HTTP response limit takes precedence.
  After a write times out, check Drive before manually retrying or configuring
  workflow retries. The first request may have succeeded.

### New and updated file triggers

Run migrations, Celery beat and workers consuming the `export` and
`automation_workflow` queues. No public webhook or channel renewal is needed.
Choose **New file** or **Updated file**, set optional folder, shared drive and
MIME filters, then test and publish. Samples and on-demand runs use a recent
matching file and leave the published cursor alone. A full test runs subsequent
actions and can modify real data.

The first successful poll after publication or resume takes a
[Drive change-feed baseline](https://developers.google.com/workspace/drive/api/guides/manage-changes).
It sends no historical events. Changes before this check can be missed. Keep
the worker clock synchronized. Beat checks once per minute, scheduling up to
100 due subscriptions. Each reads one page of up to 25 changes. Allow a minute
or two between polls and longer under load, after quota errors or during catch-up.

- **New file** requires a creation timestamp after the baseline and fires once
  per matching file ID. Sharing an older file won't qualify. A file created
  after the baseline can first match when later shared or moved into the folder.
- **Updated file** requires a modification timestamp later than both creation
  and the baseline. A file version is delivered at most once per subscription.
  A move or permission change can surface a new version of an already modified
  file. Multiple edits can collapse into one snapshot.
- Matching uses current parents and MIME type. Moves out of scope, removals,
  trashed files and changes without accessible file metadata are skipped.
  This feed cannot reconstruct every edit or prove when a file became visible.

The worker checkpoints after the page is accepted. A failed page retries with
backoff and honors quota delays. Accepted file versions are recorded with their
workflow histories, so replay skips those versions. Delivery means the workflow
start was recorded. Check run history for execution errors and the export worker
logs for subscription errors. A failed downstream action does not rewind Drive.
Pausing discards the cursor. Disabling, replacing or deleting the workflow
retires its subscription. Disconnecting or replacing the originating sign-in
stops polling even though published actions have their own connection copy.
After changing the sign-in or permissions, reconnect and republish.

## Hosted OAuth verification

`gmail.send` is a **sensitive** Google OAuth scope. An externally available hosted
client must complete Google's applicable verification before general use. Configure
verified domains, homepage, privacy policy and scopes in Google Auth Platform.
During testing, add test users. Testing-mode token expiry and Workspace administrator
policies may require reconnecting.

See Google's [OAuth web server guide](https://developers.google.com/identity/protocols/oauth2/web-server)
and [Gmail scope classifications](https://developers.google.com/workspace/gmail/api/auth/scopes).
