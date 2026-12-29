# Storing API keys, tokens and passwords

This guide is for developers who store a secret: an API key, an OAuth token, a password
or anything else that gives access to something. The decision behind it is in
[ADR 015](../decisions/015-encrypt-stored-secrets.md). How admins set and change the key
is in the [installation docs](../installation/encryption-keys.md).

No new secret is stored as plain text.
`backend/tests/baserow/core/test_stored_secrets.py` fails when a new plain text column is
named like a secret.

## How to store it

| The value                                                                 | Store it                                                                                                      |
| ------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| Baserow needs it back, such as an API key it sends or a key it signs with | With `EncryptedTextField`, as described below.                                                                |
| Baserow only compares it, such as a password or a recovery code           | Hashed.                                                                                                       |
| Baserow generates it and finds a row by it, such as an API token          | As a SHA-256 hash, which can be looked up, and shown to the user once. An encrypted value can't be looked up. |
| It's part of something bigger, such as a URL, a JSON object or a formula  | In a column of its own, so it can be encrypted and left out of responses.                                     |

## Rules for every secret

1. The API never returns it, encrypted or not. Return whether it's set, such as
   `has_token`.
2. It never goes where values are copied: action params, which end up in the undo and
   audit logs, realtime events, Celery arguments, logs, error messages and workspace
   exports.
3. When the address it's sent to changes, it must be entered again. Otherwise someone
   who may edit the row, but not read the secret, can send it to their own server.
4. Code that uses it first checks [that it could be
   decrypted](#a-secret-that-cant-be-decrypted).

Of the secrets Baserow sends to other services, the API still returns three: webhook
header values, SSO client secrets and the iCal URL. A webhook keeps its headers when its
URL changes, because whoever can edit it can also read them. The API also returns webhook
URLs, which can hold a secret, the keys of database tokens and MCP endpoints, and, only
while two-factor authentication is being set up, its provisioning URL and QR code.

Sentry receives the local variables of an error. `core/sentry.py` lists the modules that
hold decrypted secrets, and leaves the variables out of the errors that pass through
them. Add a module there when it hands secrets to other code.

A webhook header value that can't be decrypted is returned as `null`, and its name is
listed in `unreadable_secrets`. Sending `null` back keeps the stored value, so saving the
form doesn't lose it. An empty value is stored as an empty value.

With `BASEROW_ENCRYPT_ALL_SECRETS` off, new calls use the plain arguments that 3.0.2
workers understand. With it on, Baserow encrypts the method, URL and headers together
in the Celery `delivery` argument. The event body travels separately and remains
readable. Workers accept both encrypted and legacy calls. Retries and later pages keep
the original URL, method, headers and message format, even if the webhook has changed
since. Workers skip a call if its settings cannot be decrypted.

For an integration, list the field in its type's `secret_fields` to keep it out of the
API, in `sensitive_fields` to keep it out of exports and the action log, and in
`secret_field_dependencies` with the address it's sent to.

## Usage

```python
from baserow.core.fields import EncryptedTextField


class MCPServerIntegration(Integration):
    oauth_access_token = EncryptedTextField(
        context="integrations.mcpserverintegration.oauth_access_token",
        blank=True,
        default="",
        db_default="",
    )
```

The rest of the code reads and assigns plain strings. Only the database row holds
ciphertext, as `enc:v1:<key id>:<data>`.

```mermaid
sequenceDiagram
    participant Code as Handler or serializer
    participant Field as EncryptedTextField
    participant DB as PostgreSQL

    Code->>Field: save "sk-live-123"
    Field->>Field: AES-256-GCM with the main key,<br/>a fresh nonce and the column's context
    Field->>DB: enc:v1:e5f6a7b8:pX3k…Qz9w
    DB-->>Field: enc:v1:e5f6a7b8:pX3k…Qz9w
    Field->>Field: pick key e5f6a7b8 from the key ring,<br/>decrypt with the same context
    Field-->>Code: "sk-live-123"
```

| Part    | Example     | What it's for                                                                                                                                                                                                        |
| ------- | ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Marker  | `enc:`      | With the version and key id, the whole `enc:v<n>:<key id>:` prefix marks a value as encrypted, even when the rest is damaged. Anything else, such as `enc:abc`, is plain text saved before the column was encrypted. |
| Version | `v1`        | Lets the format change later.                                                                                                                                                                                        |
| Key id  | `e5f6a7b8`  | First 8 hex characters of the key's SHA-256, so reading never tries every key.                                                                                                                                       |
| Data    | `pX3k…Qz9w` | Base64url of the 12-byte nonce, the ciphertext and the 16-byte tag.                                                                                                                                                  |

`context` binds every stored value to this column, so a value copied into another column
can't be decrypted. Follow `app_label.model.field`, keep it unique per column, and
**never change it**, also when the app, model or field is renamed. Values stored under
the old context can't be decrypted any more.

### JSON settings

`EncryptedJSONField` encrypts every string in a JSON value, at any depth. Settings that
aren't secret, such as a base URL, stay readable when their key is in `plain_keys`:

```python
ai_settings = EncryptedJSONField(
    context="integrations.aiintegration.ai_settings",
    plain_keys=AI_PROVIDER_PLAIN_SETTINGS,
    default=dict,
)
```

A setting nobody listed is encrypted, so a new secret is never stored as plain text by
mistake. A key can't be added to `plain_keys` once values are stored, because the
encrypted ones would be read as they are. A secret in it that can't be decrypted doesn't
affect the others.

## Moving a plain text column to the field

A release that stored the column as plain text would send the ciphertext as if it were
the secret, and it can run next to the new one during a deploy, or be restored after it.
So the column first learns to read encrypted values, and only starts storing them when
`BASEROW_ENCRYPT_ALL_SECRETS` is on:

```python
token = EncryptedTextField(
    context="integrations.slackbotintegration.token",
    was_plain_text=True,
    max_length=255,
)
```

| `BASEROW_ENCRYPT_ALL_SECRETS` | Reads                    | Saves      | `reencrypt_secrets`                                          |
| ----------------------------- | ------------------------ | ---------- | ------------------------------------------------------------ |
| off                           | plain text and encrypted | plain text | Leaves plain text, moves encrypted values to the current key |
| on                            | plain text and encrypted | encrypted  | Encrypts everything with the current key                     |

1. Change the field class and set `was_plain_text=True`. Never set it on a new column.
2. Keep `max_length`, so the API keeps its limit. The column itself becomes `text`,
   because ciphertext is longer than the secret. PostgreSQL doesn't rewrite the rows.
3. Remove lookups on the column, see below.
4. Check for a secret that can't be decrypted wherever it's used.

While the setting is on, the hourly task `encrypt_plain_text_secrets` encrypts the plain
text that's left. `reencrypt_secrets --decrypt` does the opposite for the columns with
`was_plain_text=True`, before a rollback to a release that can't read them.

A value that already looks encrypted is always encrypted again, also when the setting is
off. Stored as is, a ciphertext someone copied from a dump and pasted as their own
secret would be decrypted for them.

## What the database can do with it

| Operation                                                          | Allowed      | Why                                                                                                                                                                  |
| ------------------------------------------------------------------ | ------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Read, assign, save, `bulk_update()`, `update()` with a plain value | Yes          | Values are encrypted on the way in and decrypted on the way out.                                                                                                     |
| `update()` with an expression, such as `Value()` or `F()`          | Needs review | Django skips the field's preparation for expressions, so `Value("x")` stores plain text and `F()` copies another column's ciphertext, which can't be decrypted here. |
| Raw SQL, or a `db_default` that isn't empty                        | Needs review | Neither goes through the field, so the value is stored as plain text.                                                                                                |
| `filter(token__isnull=True)`                                       | Yes          | The only lookup, next to `has_key` on JSON. It only matches `NULL`: empty secrets are stored as `""`, and no lookup finds those.                                     |
| `filter(token="abc")`, `startswith`, any other lookup              | No           | Raises an error instead of quietly matching nothing.                                                                                                                 |
| `unique=True`, `db_index=True`                                     | No           | System check `baserow.E001` stops Baserow at startup.                                                                                                                |
| Ordering or grouping by the column                                 | Pointless    | Not blocked, but ciphertext order and groups mean nothing.                                                                                                           |
| `dumpdata` and `loaddata`                                          | Yes          | Dumps hold values the way the column does, and load them back once.                                                                                                  |

Assigning a ciphertext and saving it encrypts it again; it is never decrypted, also not
by `full_clean()`. Only `to_python`, which Django uses to load dumps, decrypts its input,
so never pass values a user sent through it.

## Where the keys come from

Baserow builds one key ring from the settings. One key encrypts; every other key can
only decrypt values that name it.

```mermaid
flowchart LR
    EK["BASEROW_ENCRYPTION_KEY"] -->|set| Main
    SK["SECRET_KEY"] -->|"used when the key above isn't set"| Main
    Main["Main key<br/>encrypts and decrypts"]

    FB["BASEROW_ENCRYPTION_KEY_FALLBACKS<br/>old encryption keys or old SECRET_KEYs"] --> Old
    SKF["SECRET_KEY and SECRET_KEY_FALLBACKS"] --> Old
    Old["Read-only keys<br/>decrypt only"]

    Main --> Ring(("Key ring<br/>keys by id"))
    Old --> Ring
```

Every value is stretched to 32 bytes with HKDF-SHA256, with a different label for
encryption keys and for `SECRET_KEY`, so the same string set as both still gives two
keys. A `BASEROW_ENCRYPTION_KEY` shorter than 32 characters, or two keys with the same
id, stop Baserow at startup. A shorter value in the fallbacks is accepted and treated as
an old `SECRET_KEY`.

## Changing the key

The key changes in stages, so every running process can read what the others write. Each
stage restarts every Baserow service and waits until no process runs the previous
config. The [installation docs](../installation/encryption-keys.md) have the full steps
for admins, including rolling back part way through.

```mermaid
sequenceDiagram
    participant Admin
    participant Baserow as Every Baserow service
    participant DB as Stored secrets

    Admin->>Baserow: 1. add B to the fallbacks, A stays main, restart all
    Note over Baserow,DB: every process reads A and B,<br/>saves still use A
    Admin->>Baserow: 2. make B main, move A to the fallbacks, restart all
    Note over Baserow,DB: values on A still read through A,<br/>new saves use B
    Admin->>Baserow: 3. reencrypt_secrets
    Baserow->>DB: decrypt every value, save it with B
    Admin->>Baserow: 4. reencrypt_secrets --check
    Baserow-->>Admin: counts per key, error if any value can't be read
    Note over Baserow: 5. wait for webhook calls queued with A,<br/>including retries
    Admin->>Baserow: 6. remove A from the fallbacks, restart all
```

Without step 1, a process still running with only A can't read what an already restarted
process saved with B.

## A secret that can't be decrypted

When no configured key can decrypt a value, for example after a key changed without the
old one in the fallbacks, reading the row still works. The field returns a stand-in
that:

- is truthy, so checks such as "is a credential set?" still see it, and a change that
  clears the credential still clears it;
- has empty text, which must never be sent;
- writes the original ciphertext back when the row is saved unchanged, so it works again
  once the key is back.

```mermaid
flowchart TD
    Read["Row loaded from the database"] --> Enc{"Starts with<br/>enc:v&lt;n&gt;:&lt;key id&gt;:?"}
    Enc -->|no| Plain["Returned as is:<br/>empty, or plain text from before"]
    Enc -->|yes| Key{"Key id in the key ring?"}
    Key -->|no| Stand["Stand-in: truthy, empty text,<br/>warning logged"]
    Key -->|yes| Tag{"Data intact and decrypts<br/>with this column's context?"}
    Tag -->|no| Stand
    Tag -->|yes| Secret["The secret"]
    Stand --> Send(["Code sends it"])
    Send --> Raise["is_unreadable_secret is true:<br/>raise, keep the stored value"]
    Stand --> Save(["Row saved, field unchanged"])
    Save --> Keep["Original ciphertext written back"]
```

Code that sends the secret must check for it first and fail:

```python
from baserow.core.fields import is_unreadable_secret

if is_unreadable_secret(integration.token):
    raise SlackBotCredentialUnavailable()
```

Never treat it as a missing secret, and never clear or overwrite it because it can't be
read. The MCP integration raises `MCPServerCredentialUnavailable` when connecting or
refreshing a token, and keeps the stored value.

## Failure states

| Situation                                       | What happens                                                              | Fix                                  |
| ----------------------------------------------- | ------------------------------------------------------------------------- | ------------------------------------ |
| Key changed, old key not in the fallbacks       | Secret can't be used, a warning names the key id it needs                 | Add the old key to the fallbacks     |
| Damaged value: right prefix, broken data        | Secret can't be used, kept unchanged on save, `--check` and rotation fail | Enter the secret again               |
| Value copied to another column or edited        | Secret can't be used, a warning says it can't be decrypted                | Enter the secret again               |
| Key lost and no backup                          | Every secret encrypted with it can't be used                              | Enter the secrets again              |
| `reencrypt_secrets` meets a value it can't read | Moves the rest, then exits with an error and the count                    | Add the missing key and run it again |
| Key too short, or two keys with the same id     | System check `baserow.E002` stops Baserow at startup                      | Use another key                      |
| No key configured                               | A key derived from `SECRET_KEY` is used and a warning is logged once      | Set a dedicated key                  |
| `BASEROW_ENCRYPT_ALL_SECRETS` on, no key        | Baserow doesn't start                                                     | Set a dedicated key                  |

## Tests every adopter keeps

The shared field is covered in `backend/tests/baserow/core/test_encryption.py`. A module
that adopts it adds tests for its own code paths:

- the secret is stored encrypted and reads back as the original;
- a value that can't be decrypted still loads the row and is never sent: the code that
  uses it raises an error instead;
- a value that can't be decrypted is kept by a save, a token refresh or any background
  job, and only cleared by an action that would clear a readable one too;
- checks that ask whether a secret is set, such as asking for it again when the target
  URL changes, still see a value that can't be decrypted;
- the API never returns the secret, encrypted or not;
- workspace exports leave the secret out, and importing them works without it;
- `reencrypt_secrets` moves the module's values to a new key.
