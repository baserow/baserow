# Microsoft integration setup

Builders connect a Microsoft account to Baserow by signing in with Microsoft.
They can use an Entra application configured for the whole Baserow installation,
or enter their own application's client ID and secret in the integration.

When the instance application is configured, the integration form offers both
options and selects the instance application by default. Otherwise, it shows only
the custom application fields. Follow steps 1–3 below for either option.

## 1. Register the app

1. Sign in to the [Microsoft Entra admin center](https://entra.microsoft.com) and go to
   **Identity > Applications > App registrations > New registration**.
2. Enter a name people will recognise on the Microsoft consent screen, for example
   "Baserow".
3. Under **Supported account types**, choose who can sign in:
   - **Accounts in any organizational directory and personal Microsoft accounts** for
     work, school and personal accounts. Keep `BASEROW_INTEGRATIONS_MICROSOFT_TENANT` at
     its default, `common`.
   - **Accounts in this organizational directory only** to limit it to your
     organisation. Set `BASEROW_INTEGRATIONS_MICROSOFT_TENANT` to your tenant ID.
4. Under **Redirect URI**, pick **Web** and enter
   `<PUBLIC_WEB_FRONTEND_URL>/integrations/microsoft/oauth-callback`, e.g.
   `https://baserow.example.com/integrations/microsoft/oauth-callback`. A builder sees
   the exact value in the Microsoft integration form while the app isn't set up.
5. Click **Register**, then copy the **Application (client) ID**.

## 2. Create a client secret

1. In the app, open **Certificates & secrets > Client secrets > New client secret**.
2. Choose an expiry and copy the secret's **Value**.

Microsoft secrets expire after at most 24 months. When the secret expires, every
connected Microsoft account stops working until you set a new one, so note the date and
plan the rotation.

## 3. Add the permissions

Open **API permissions > Add a permission > Microsoft Graph > Delegated permissions**
and add `openid`, `profile`, `email`, `offline_access` and `User.Read`.

Baserow asks for further permissions only when an action needs them, the first time a
builder uses that action. Add those here too, so they appear on the consent screen your
users and admins review:

| Action                                    | Delegated permissions                                                                                      |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------- |
| Send Teams message (Advanced, Enterprise) | `ChannelMessage.Send`, `ChatMessage.Send`, `Team.ReadBasic.All`, `Channel.ReadBasic.All`, `Chat.ReadBasic` |

The Teams action only works with work or school accounts.

None of these permissions need admin consent by default, but your organisation may
only let admins approve apps. Then either click **Grant admin consent** for your
organisation here, or have builders send their admin the approval link Baserow shows
when their sign-in is refused.

## 4. Choose where to configure the application

### Custom application for one integration

Select **Use a custom application** in the Microsoft integration, then enter the
**Application (client) ID** and **Client secret**. If the instance has no application,
these fields appear directly. Register the redirect URI shown in the form.

Create or save the integration, then open it and choose **Sign in with Microsoft**.
The secret is encrypted and never returned to the browser. Leave it blank when
editing to keep the current value. Changing the application credentials disconnects
the account and requires signing in again; changing the client ID requires entering
the secret again. Switching to the instance application discards the custom secret.
The instance's tenant and national-cloud settings apply to custom applications too.

### Instance application

Set these environment variables on the backend and restart it:

```bash
BASEROW_INTEGRATIONS_MICROSOFT_CLIENT_ID=<application (client) id>
BASEROW_INTEGRATIONS_MICROSOFT_CLIENT_SECRET=<client secret value>
# Only for a single-tenant app:
BASEROW_INTEGRATIONS_MICROSOFT_TENANT=<tenant id>
```

See [Configuration](./configuration.md) for the full list, including the hosts used by
national clouds.

## Troubleshooting

### AADSTS50194: Application is not configured as a multi-tenant application

The Entra application is single-tenant, but Baserow is using the `/common` endpoint,
the default value of `BASEROW_INTEGRATIONS_MICROSOFT_TENANT`.

Choose one of these configurations:

- Keep the application single-tenant. In its **Overview** page, copy the
  **Directory (tenant) ID**, set `BASEROW_INTEGRATIONS_MICROSOFT_TENANT` to that value,
  and restart the backend and Celery workers.
- Make the application multi-tenant. In **Authentication > Supported account types**,
  select **Accounts in any organizational directory**, save, and keep the tenant
  setting at `common`.

The tenant setting applies to the whole Baserow instance, including integrations
using custom application credentials. Start a new sign-in from Baserow after
changing either configuration.

### AADSTS500113: No reply address is registered for the application

The Entra application has no registered redirect URI. In **App registrations**, open
the application whose **Application (client) ID** matches the credentials used by
Baserow, then go to **Authentication > Add a platform > Web**. Add:

```text
<PUBLIC_WEB_FRONTEND_URL>/integrations/microsoft/oauth-callback
```

Use the actual public frontend URL, including its scheme and port. For example,
if Baserow runs at `https://baserow.example.com`, register
`https://baserow.example.com/integrations/microsoft/oauth-callback`.

Save the configuration, then start a new sign-in from Baserow.

## What builders should know

Microsoft integrations work like every integration that connects an account: who they
act as, reconnecting and disconnecting, what copies and exports keep. See
[Integrations that connect an account](./oauth-account-integrations.md).

- To remove Baserow's access entirely, people remove the app from
  [My Apps](https://myapps.microsoft.com) for a work or school account, or from
  [account.live.com/consent](https://account.live.com/consent/Manage) for a personal
  account.
