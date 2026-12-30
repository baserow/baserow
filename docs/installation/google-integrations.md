# Google integration setup

Connect a Google account to configure Gmail and Google Calendar actions in
Automations, Application Builder workflows and database buttons. You can use the
same connection for both services or add separate connections for different accounts.

## Enable the feature

Google integrations, Gmail actions and Calendar actions are disabled by default. Add
`google-integration` to `FEATURE_FLAGS` on the backend, workers and frontend,
then restart them. Preserve any other enabled flags. `FEATURE_FLAGS=*` also
includes Google, Gmail and Calendar, so remove the wildcard to disable this feature.

Turning the flag off hides Google, Gmail and Calendar from creation menus and
prevents account creation, OAuth sign-in and actions through existing integrations. Saved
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

## Create a Google Cloud project and enable the services you need

1. Open the [Google Cloud console](https://console.cloud.google.com/).
   Start from the console rather than the optional Google Cloud free-trial signup.
2. Open the project selector at the top of the page and choose **New project**.
3. Enter a name such as `Baserow Google integration`, then create the project.
4. Select that project in the project selector. Keep it selected for the following
   configuration steps.
5. Open **APIs & Services → Library** and enable **Gmail API** for email actions
   or **Google Calendar API** for Calendar actions. Enable both if you need both
   services. If an API page offers **Manage**, it is already enabled.

## Configure the consent screen and test users

1. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview).
   Click **Get started** if the project has not been configured yet.
2. Under **Branding**, enter an application name such as `Baserow Test`, choose
   your user support email, and complete the contact information.
3. For testing with personal Google accounts, choose the **External** audience.
   Keep the application in **Testing** rather than publishing it for general use.
4. Under **Audience → Test users**, add the Google account you will sign in with
   from Baserow. This may differ from the account that owns the Cloud project.
5. Under **Data Access → Add or remove scopes**, add `openid` and
   `https://www.googleapis.com/auth/userinfo.email`, then the permissions for the
   services you need:

   | Service | Scope to add |
   | --- | --- |
   | Gmail send email | `https://www.googleapis.com/auth/gmail.send` |
   | Calendar event actions | `https://www.googleapis.com/auth/calendar.events` |
   | Calendar picker and List calendars | `https://www.googleapis.com/auth/calendar.calendarlist.readonly` |

6. Save the configuration. Only add the permissions needed by your actions.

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
   status. When configuring an action, grant any additional permissions it requests.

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

## Changing credentials or reconnecting

After changing a client's ID or secret, reconnect the affected Google integrations.
For installation credentials, update the backend and workers, restart them, then
reconnect integrations using **Baserow client**. For a custom client, save its new
credentials and reconnect that integration.

If an action asks for additional permissions, grant them from its account form.
You only need Gmail permissions for Gmail actions and Calendar permissions for
Calendar actions.

See the [shared account guide](oauth-account-integrations.md) for switching accounts
and disconnecting an integration.

## Hosted OAuth verification

Before making a hosted OAuth client generally available, complete Google's
applicable verification for the Gmail and Calendar permissions you use. Configure
verified domains, homepage, privacy policy and scopes in Google Auth Platform.
During testing, add test users. Testing-mode token expiry and Workspace administrator
policies may require reconnecting.

See Google's [OAuth web server guide](https://developers.google.com/identity/protocols/oauth2/web-server)
and [Gmail scope classifications](https://developers.google.com/workspace/gmail/api/auth/scopes).

## Configure Google Calendar actions

1. Add a Google Calendar action to an Automation workflow, an Application Builder
   workflow or a database button.
2. Select your Google integration. If prompted, grant access from the action's
   account form. You can reuse the connection you already use for Gmail.
3. For event actions, choose **Primary calendar** or search for a calendar by
   name. Grant access to your calendar list to enable the picker. Without that
   permission, enter `primary` or a calendar ID. Use the formula button to enter
   an ID that isn't listed or to select a calendar dynamically. Your account
   needs editing access to create, update or delete events.
4. For **Get event**, **Update event** and **Delete event**, enter the event's `id`
   from a previous create or list action. Calendar IDs, event IDs and event fields
   can use formulas to reference earlier results.

### Fill in event fields

For **Create event**, provide a start and end, then fill in the summary,
description, location and attendees as needed. For **Update event**, leave a field's
formula unset to keep its current value. Use an empty string to clear text or an
empty array to remove attendees or recurrence. A new attendee or recurrence list
replaces the entire previous list.

- **Start and end:** for timed events, include the date, time and UTC offset, for
  example `2026-12-10T09:00:00+01:00` and `2026-12-10T10:00:00+01:00`.
- **IANA time zone:** use a name such as `Europe/Paris`. This is required for
  recurring timed events.
- **All-day event:** enable this option and enter dates such as `2026-12-10` for
  the start and `2026-12-11` for the end of a one-day event. The end date is the
  first day excluded from the event.
- **Attendee emails:** provide an array of email addresses.
- **Recurrence lines:** provide an array of recurrence rules, for example
  `RRULE:FREQ=WEEKLY;COUNT=4` for four weekly occurrences.

The end must be after the start. When changing dates or the time zone, provide
both start and end and select the appropriate all-day setting.

To update or delete one recurring occurrence, use its event `id` from an expanded
list of events. To affect the whole series, use its `recurringEventId` instead.

### Configure event listing

Use **List events** to find events in the selected calendar. Set **After** and
**Before** to limit the date range, using the same date-time format as timed events.
The range includes events that overlap it: **After** filters event end times and
**Before** filters event start times.

Keep **Expand recurring events into occurrences** enabled to get individual
occurrences, sorted by start time. Disable it to get recurring series instead.
Use a finite date range when listing recurring events.

For **List events** and **List calendars**, choose a **Page size** between 1 and
250 (default 100). Use the returned `items` in subsequent steps or an Automation
iterator. To fetch another page, put the returned `nextPageToken` in **Page token**
and keep the same calendar and filters. Stop when the token is empty; a page can
contain no items and still have a next-page token.

### Choose guest notifications

For create, update and delete actions, **Notify guests** defaults to **All guests**.
Choose **Non-Google Calendar guests** to notify only those guests, or **None** to
request no notifications. **None** can prevent external calendars from syncing,
and Google may still send some emails. Changing attendees can invite new guests
or remove existing guests, so review this setting before running the action.

If an action times out, check the calendar before running it again: the change
may already have been applied.

### Troubleshoot Calendar actions

| Problem | What to check |
| --- | --- |
| Permission is required | Grant Calendar access from the action's account form. Reconnect if the connection has expired or been revoked. |
| Access is refused | Enable Google Calendar API in the client's Cloud project and check that the connected account can access or edit the selected calendar. |
| Calendar or event is not found | Check the selected account and IDs. Use the event's `id`, not its `iCalUID`. |
| Dates or attendees are rejected | Check the date formats, end time, time zone and attendee email addresses. |
| Google reports a quota limit | Wait before trying again. |
