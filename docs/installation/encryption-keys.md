# Encryption keys for stored secrets

Baserow encrypts the credentials it stores to call other services:

- MCP servers: the API key or header value, the OAuth client secret and the OAuth
  tokens,
- Google and Microsoft integrations: the client secret and the OAuth tokens,
- HTTP authentications: the key,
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

All of them are encrypted with one key: `BASEROW_ENCRYPTION_KEY`, and Baserow doesn't
start without it. Anyone who has the key and a copy of the database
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

- The `baserow/baserow` image generates the key in `/baserow/data/.encryption_key` only
  when it runs its own database, or on Cloudron, which restores `/app/data` together with
  the database. A key generated on a new volume couldn't read the secrets of an existing
  database, and containers that share one would each generate a different key. A key
  already in that file is still read when the image moves to another database.
- Heroku and Render generate it when you create Baserow from its template. On an install
  created before 3.0.4, set it yourself.
- The Helm chart doesn't generate it, see
  [install with Helm](https://baserow.io/docs/installation%2Finstall-with-helm#step-2-create-configuration-file).

With docker compose, take the compose file of the release you run. Older ones don't pass
the settings on this page to the containers, so a value set in `.env` is ignored.

## Backups and restores

The key isn't part of a database backup. A database restored without its key loses
every encrypted secret: Baserow treats them as unavailable, whatever uses them stops
working, and an editor has to enter the credentials or sign in again.

- When you restore, start Baserow with the `BASEROW_ENCRYPTION_KEY` and the
  `SECRET_KEY` that were in use when the backup was taken. Secrets that an older release
  encrypted with a key derived from `SECRET_KEY` need it until Baserow has moved them to
  the main key, within an hour.
- The `baserow/baserow` image stores the keys it generates in `/baserow/data`:
  `SECRET_KEY` in `.secret` and `BASEROW_ENCRYPTION_KEY` in `.encryption_key`. Restoring
  only the database into a new data volume generates new ones, so copy the old files into
  the new volume, or pass the old values, before starting Baserow.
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

`--check` first prints the ID of the main key. Every service must show the same, so
compare them. It then decrypts every stored secret and prints how many each key reads.
It exits with an error and lists the rows when a secret needs a key that isn't
configured or can't be decrypted. It changes nothing. Plain text that an older release
stored is counted as `plain text`. It isn't an error.

Every hour, Baserow encrypts plain text with the main key, and moves to it every secret
that another configured key can read. Secrets whose key isn't configured stay as they
are. `reencrypt_secrets` without `--check` does the same at once.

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
3. Baserow moves every secret to the new key within an hour. To do it at once, run
   `reencrypt_secrets`, which exits with an error when a secret can't be decrypted.
4. Run `reencrypt_secrets --check`. It must only show the new key. If the old key shows
   up again, a process still runs with the old key as `BASEROW_ENCRYPTION_KEY`: restart
   it and go back to step 3.
5. Wait for webhook calls queued with the old key to finish, including retries.
   `reencrypt_secrets` only checks and updates the database. A worker skips a call
   if it no longer has the key for its queued settings.
6. Remove the old key from `BASEROW_ENCRYPTION_KEY_FALLBACKS` and restart everything.
   Keep the old key for your older backups.

To undo a change part way through, set the old key back as `BASEROW_ENCRYPTION_KEY`
and keep the new key in the fallbacks until every secret has moved back to the old key,
which takes up to an hour too.

### Changing `SECRET_KEY`

Secrets encrypted with `BASEROW_ENCRYPTION_KEY` don't depend on it. Those that an older
release encrypted with a key derived from it move to `BASEROW_ENCRYPTION_KEY` within an
hour after the upgrade. Until then they can only be read with the same `SECRET_KEY`, or
while its old value is in `SECRET_KEY_FALLBACKS`. Before you change it, run
`reencrypt_secrets --check`: it must only show the main key.

## Upgrading from an older release

Releases before 3.0.4 stored most of these credentials as plain text, and derived the key
from `SECRET_KEY` when `BASEROW_ENCRYPTION_KEY` wasn't set. 3.0.4 encrypts all of them
and doesn't start without the key.

If every old process stops before the first new one starts, as with Docker Compose or the
`baserow/baserow` image, you can upgrade from any release. Set the key with the upgrade,
unless it's set already or [generated](#choosing-a-key) for you.

If old and new processes run side by side while you upgrade, as in a rolling update on
Kubernetes or a deploy on Render:

1. Upgrade to 3.0.3 first. 3.0.2 and older send an encrypted value as the credential.
2. [Set the key on 3.0.3](#setting-the-key-before-upgrading), unless it's set already.
3. Upgrade to 3.0.4 or later.

Either way, `BASEROW_ENCRYPTION_KEY` encrypts every stored secret within an hour, also
those that were plain text or used a key derived from `SECRET_KEY`. To do it at once, run
`reencrypt_secrets`, then `reencrypt_secrets --check`: it must only show the main key.

### Setting the key before upgrading

3.0.3 uses a key derived from `SECRET_KEY` while `BASEROW_ENCRYPTION_KEY` isn't set.
Values encrypted with it stay readable, so there is no old key to remove, but every
process still has to read the new key before any process writes with it.

1. Add the new key to `BASEROW_ENCRYPTION_KEY_FALLBACKS`, leaving
   `BASEROW_ENCRYPTION_KEY` unset. Restart everything.
2. Set the new key as `BASEROW_ENCRYPTION_KEY`. Keep `SECRET_KEY` as it is. Restart
   everything.
3. Run `reencrypt_secrets`, then `reencrypt_secrets --check`, as in steps 3 and 4 of
   [changing the key](#changing-the-key). On 3.0.3 it still shows `plain text`, which
   3.0.4 encrypts. Only another key is a problem.
4. Remove the new key from `BASEROW_ENCRYPTION_KEY_FALLBACKS` (it's the main key now)
   and restart everything.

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
