# Google Docs in Baserow

## Connect a Google account

Use the [Google OAuth setup](google-integrations.md) for the web client,
redirect URI, test users and the `google-integration` feature flag. Enable
**Google Docs API** in the client’s Google Cloud project. Enable **Google Drive API**
for template copies, PDF export and triggers. Gmail access is unnecessary for
these operations. Apply the database migrations and restart the backend, frontend,
Celery workers and beat scheduler.

Configure only the scopes the workflow needs under Google Auth Platform → Data
Access. Each scope below uses the prefix `https://www.googleapis.com/auth/`.
The integration requests consent as you add operations.

| Operation | Scope | Access |
| --- | --- | --- |
| Create or copy a template | `drive.file` | Files created by or authorized for this OAuth app |
| Read | `documents.readonly` | Documents the account can read |
| Append or replace | `documents` | Documents the account can edit, also covers reading |
| New or updated document | `drive.metadata.readonly` | File metadata, including names and parent IDs |
| Drive PDF export | `drive.readonly` | File contents the account can read |

The connected account supplies the Google permissions. Restrict who can edit
the application and use its integration. For published apps, keep the target
document ID fixed or obtain it from a trusted source. A visitor-controlled ID
could select another document accessible to the account. Check what the public
page displays, including sample data. Reconnect and republish after a grant is
revoked or the Google account changes.

## Generate a document from a record

1. Run **Create a Google document** once with the intended integration. Open its
   URL in Google Docs and format the template. Add placeholders such as
   `{{customer}}` and `{{amount}}`. An existing document must already be
   authorized for this OAuth app. Pasting its URL alone cannot grant file access.
2. In Automation, start with a Baserow record and add **Create a Google document
   from a template**. Enter the template ID or URL and a title for the copy.
3. In **Variables**, enter a JSON object such as
   `{"customer":"Sam","amount":42}`. To supply record values safely, use the
   formula editor to insert the previous node’s field references. For example,
   replace the IDs in this formula with those for your Get row node and field.

   ```text
   concat('{"customer":', to_json(get('previous_node.12.field_34')), '}')
   ```

4. Pass the returned `file_id` to **Google Drive · Export as PDF** for a PDF.
   The export returns base64 content and a content type. Use the generated
   document’s `url` for a link. Sharing remains subject to Google permissions.

Baserow copies the template to the connected account’s My Drive root and edits
only the copy. [Google’s merge procedure](https://developers.google.com/workspace/docs/api/how-tos/merge)
uses Drive copy and a Docs batch update. Matches are case-sensitive across
all tabs. Omitted keys leave placeholders untouched. An empty string or null
removes the placeholder. An empty mapping makes an unchanged copy. Replacement
values that look like other placeholders stay literal. Use up to 100 scalar
values and 100,000 characters, with variable names up to 128 characters.

If replacement fails after copying, inspect the copy linked in the error.
Complete the edit there or remove the unwanted copy before running again.
After a timeout, check Drive before retrying a write. A request may have
succeeded even when Baserow received no confirmation.

## Read and edit

Use the read service as a Builder data source or Automation step. It also
supports Dashboard data sources where the widget accepts object results.
The write actions are available in Automation, Builder workflows and Database
buttons. All operations return `document_id`, `file_id`, `title` and `url`.

Reading returns combined body `text` and a `tabs` list with each tab’s
`tab_id`, `title` and `text`. Nested tabs follow their parent in
[document order](https://developers.google.com/workspace/docs/api/how-tos/tabs).
Body text includes table cells and excludes formatting, images, headers and
footers. Check `truncated` for omitted text or tabs beyond 100,000 characters
or 100 tabs. A Docs response larger than 5 MB fails before projection.

Append inserts literal text at the end of the first tab by default. Include
line breaks as needed. Replace changes every exact match across tabs and
accepts an empty replacement to delete text. Supply a tab ID to target a
single tab for either operation. Use the separate tab field even when a
document URL includes a tab parameter.

## Start workflows from Drive changes

Select **New Google document** or **Updated Google document**. Optionally
restrict the current direct parent folder, shared drive or specific document by
ID. Supply the shared drive ID for files on a shared drive. Tests read current
matching metadata without changing the published cursor. Use the event’s
`id` with the read service if the workflow needs text. Avoid editing the
watched document in response to its own updates.

Run Celery beat and workers serving the `export` and `automation_workflow`
queues. The shared [Drive changes feed](https://developers.google.com/workspace/drive/api/guides/manage-changes)
uses polling. No webhook endpoint or channel renewal is needed. The first
successful poll after activation establishes a baseline. Files already present
and changes before that baseline are skipped. The scheduler checks once a
minute, processing one page of up to 25 changes per due subscription. Backlogs,
quotas and retries can delay delivery.

Only native Google documents qualify. A creation must be newer than the
baseline. An update must have a modification time later than both creation
and the baseline. Trashed and removed files are ignored. Drive reports
snapshots, so multiple edits may appear as a single version. The worker records
a creation once per file and updates once per observed increasing version for
that subscription. It advances the page cursor after accepting matching
events into workflow history. A failed page can be retried without repeating
accepted versions. Workflow actions can fail independently of event acceptance.

Pausing or disabling stops delivery. Reactivation or republishing establishes
a fresh baseline. The scheduler retires stale subscriptions and their version
records. Check worker logs for Drive subscription errors, granted scopes,
file access and quota delays if a workflow stops receiving events.
