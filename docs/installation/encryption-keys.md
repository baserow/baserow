# Encryption keys for stored secrets

Baserow encrypts the credentials it stores to call other services. These are always
encrypted:

- MCP servers: the API key or header value, the OAuth client secret and the OAuth
  tokens,
- Google and Microsoft integrations: the client secret and the OAuth tokens,
- HTTP authentications: the key.

These are encrypted once you [turn that on](#encrypting-every-stored-secret):

- AI providers: the API keys, also those of a workspace or an integration. Other
  settings, such as the base URL or the Bedrock access key ID, stay readable,
- Data syncs: the PostgreSQL password, the iCal URL, and the Jira, GitHub, GitLab and
  HubSpot tokens,
- Single sign-on: the client secrets of the OAuth 2 and OpenID Connect providers,
- Webhooks: the values of the headers,
- SMTP and Slack integrations: the password and the bot token,
- Airtable imports: the session and its signature,
- Two-factor authentication: the secret of the authenticator app,
- Workspace exports: the private key that signs them.

All of them are encrypted with one key: `BASEROW_ENCRYPTION_KEY`. When it isn't set,
the key is derived from `SECRET_KEY`. Anyone who has the key and a copy of the database
can read every encrypted secret, so keep the key out of database backups and away from
people who only need database access.

## Choosing a key

Use a random string of at least 32 characters:

```bash
openssl rand -base64 32
```

Set the same key on the backend, Celery workers, Celery beat and any container that
runs management commands. Keep keys, fallbacks and key files out of the frontend.
Use separate containers if the frontend must be isolated from the backend. The
all-in-one image removes keys from the frontend environment but shares a filesystem
and operating system user.

With the `baserow/baserow` image you can also set `BASEROW_ENCRYPTION_KEY_FILE`.
The image doesn't generate this key for you, because containers that don't share
a volume would each generate a different one.

With docker compose, take the compose file of the release you run. Older ones don't pass
the settings on this page to the containers, so a value set in `.env` is ignored.

## Backups and restores

The key isn't part of a database backup. A database restored without its key loses
every encrypted secret: Baserow treats them as unavailable, whatever uses them stops
working, and an editor has to enter the credentials or sign in again.

- When you restore, start Baserow with the `BASEROW_ENCRYPTION_KEY` (or, when it isn't
  set, the `SECRET_KEY`) that was in use when the backup was taken.
- The `baserow/baserow` image stores a generated `SECRET_KEY` in `/baserow/data/.secret`.
  Restoring only the database into a new data volume generates a new `.secret`, so copy
  the old `.secret` into the new volume, or pass the old value as `SECRET_KEY`, before
  starting Baserow.
- After a restore, run `reencrypt_secrets --check` (see below). It must finish without an
  error.
- Removing a key from `BASEROW_ENCRYPTION_KEY_FALLBACKS` is not the same as destroying
  it. Keep every old key for as long as you keep backups or point-in-time recovery
  history taken while it was in use, or those backups lose their secrets when restored.

## Checking the stored secrets

```bash
# docker compose
docker compose run --rm backend manage reencrypt_secrets --check
# baserow/baserow image
docker exec baserow ./baserow.sh backend-cmd manage reencrypt_secrets --check
```

`--check` first prints the ID of the main key and whether `BASEROW_ENCRYPT_ALL_SECRETS`
is on. Every service must show the same, so compare them. It then decrypts every stored
secret and prints how many each key reads. It exits with an error and lists the rows
when a secret needs a key that isn't configured or can't be decrypted. It changes
nothing. Plain text written before a field was encrypted is counted as `plain text`, and
isn't an error.

`reencrypt_secrets` stops before changing anything when the database has Premium or
Enterprise data but runs without those modules, for example with `BASEROW_OSS_ONLY`,
because it would skip their secrets.

## Changing the key

Change it in stages, so that every running process can read what the others write.
Restart every Baserow service at each stage, and wait until the restart has finished
everywhere (for example `kubectl rollout status`, or until `docker compose ps` shows only
new containers) before moving on.

1. Add the new key to `BASEROW_ENCRYPTION_KEY_FALLBACKS`, keeping the old key as
   `BASEROW_ENCRYPTION_KEY`. Restart everything. Every process can now read secrets
   encrypted with either key.
2. Set the new key as `BASEROW_ENCRYPTION_KEY` and move the old key to
   `BASEROW_ENCRYPTION_KEY_FALLBACKS`. Restart everything. New secrets now use the new
   key.
3. Run `reencrypt_secrets`. It moves every encrypted secret to the new key. It exits
   with an error when a secret can't be decrypted.
4. Run `reencrypt_secrets --check`. It must only show the new key, and `plain text` for
   what [isn't encrypted yet](#encrypting-every-stored-secret). If the old key shows
   up again, a process still runs with the old key as `BASEROW_ENCRYPTION_KEY`: restart
   it and go back to step 3.
5. Wait for webhook calls queued with the old key to finish, including retries.
   `reencrypt_secrets` only checks and updates the database. A worker skips a call
   if it no longer has the key for its queued settings.
6. Remove the old key from `BASEROW_ENCRYPTION_KEY_FALLBACKS` and restart everything.
   Keep the old key for your older backups.

### Setting a dedicated key for the first time

While `BASEROW_ENCRYPTION_KEY` isn't set, secrets use a key derived from `SECRET_KEY`.
Values derived from the current `SECRET_KEY` stay readable after you set a dedicated key,
so there is no old key to remove, but every process still has to read the new key before
any process writes with it.

1. Add the new key to `BASEROW_ENCRYPTION_KEY_FALLBACKS`, leaving
   `BASEROW_ENCRYPTION_KEY` unset. Restart everything.
2. Set the new key as `BASEROW_ENCRYPTION_KEY`. Keep `SECRET_KEY` as it is. Restart
   everything.
3. Run `reencrypt_secrets`, then `reencrypt_secrets --check`, as in steps 3 and 4 above.
4. Remove the new key from `BASEROW_ENCRYPTION_KEY_FALLBACKS` (it's the main key now)
   and restart everything.

### Changing `SECRET_KEY` while no dedicated key is set

`BASEROW_ENCRYPTION_KEY_FALLBACKS` also accepts values of `SECRET_KEY`, and Django's own
`SECRET_KEY_FALLBACKS` is read too.

1. Add the new `SECRET_KEY` value to `BASEROW_ENCRYPTION_KEY_FALLBACKS`, keeping the old
   `SECRET_KEY`. Restart everything.
2. Set the new `SECRET_KEY`, and move the old value to `BASEROW_ENCRYPTION_KEY_FALLBACKS`
   or `SECRET_KEY_FALLBACKS`. Restart everything.
3. Run `reencrypt_secrets`, then `reencrypt_secrets --check`, as in steps 3 and 4 above.
4. Remove both values from the fallbacks and restart everything. Keep the old value for
   your older backups.

When a dedicated key is set, changing `SECRET_KEY` doesn't affect stored secrets.

To undo a change part way through, set the old key back as `BASEROW_ENCRYPTION_KEY`
and keep the new key in the fallbacks until `reencrypt_secrets` has moved every secret
back to the old key.

## Encrypting every stored secret

Credentials that older releases stored as plain text stay plain text until you set
`BASEROW_ENCRYPT_ALL_SECRETS=true`. It's off by default. A later release will encrypt all
of them, remove this setting and refuse to start without `BASEROW_ENCRYPTION_KEY`, so set
the key now.

1. [Set a dedicated key](#setting-a-dedicated-key-for-the-first-time) and back it up
   apart from the database. Baserow doesn't start with the setting on and no key.
2. Upgrade every Baserow service, and wait until none runs an older release. An older
   release would send the encrypted value as the credential.
3. Run `reencrypt_secrets --check` in every service. It must finish without an error,
   and show the same main key everywhere.
4. Back up the database.
5. Set `BASEROW_ENCRYPT_ALL_SECRETS=true` on every service and restart everything.
6. Run `reencrypt_secrets`, then `reencrypt_secrets --check`. It must not show any
   `plain text`.

While the setting is on, Baserow also encrypts any plain text it still finds every hour,
for example what was saved before the last service restarted.

Turning the setting off leaves existing encrypted values and queued webhook calls
readable by this release, but 3.0.2 can't read them. Before you go back to 3.0.2:

1. Set `BASEROW_ENCRYPT_ALL_SECRETS=false` on every service and restart everything.
2. Wait for webhook calls queued with the setting on to finish, including retries.
3. Run `reencrypt_secrets --decrypt`. It stores as plain text again what this setting
   encrypted, and exits with an error when a secret can't be decrypted.

## Upgrading

Upgrading needs no extra step. A secret stored as plain text by an earlier version is
still read.

### Upgrading from a development build with MCP servers

Development builds from before this change store MCP server credentials as plain text
and can't read encrypted ones. While old and new processes run side by side, an old
process that reads an encrypted OAuth token sends it as is, and when the provider refuses
it, clears the account's tokens, so an editor has to sign in again.

1. Before deploying, run `reencrypt_secrets --check` with the new image against the
   database. It doesn't change anything. If every field shows `empty`, there is nothing
   else to do.
2. Otherwise, stop every old Baserow process before the first new one starts, for
   example with a recreate instead of a rolling update. No MCP server can be used during
   that gap.
3. Once the new version runs, don't roll back to a build from before this change: it
   would send the encrypted credentials and clear OAuth tokens. If you have to, editors
   must enter the credentials of their MCP servers and sign in again.

## When the key is lost

Without its key, an encrypted secret can't be recovered. Baserow keeps the stored value,
so everything works again if you find the key and add it to
`BASEROW_ENCRYPTION_KEY_FALLBACKS`. If you don't:

- **Credentials**: enter them again where they're used. `reencrypt_secrets --check`
  lists the rows.
- **Two-factor authentication**: users can sign in with a recovery code, or an admin can
  turn it off for them, and then set it up again.
- **Workspace exports**: exporting fails until the signing key can be read. To let
  Baserow create a new one, run the SQL below. Earlier exports of this instance can still
  be imported.

```sql
UPDATE core_importexporttrustedsource SET private_key = '' WHERE private_key LIKE 'enc:%';
```
