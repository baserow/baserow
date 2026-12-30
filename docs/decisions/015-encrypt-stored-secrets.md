# ADR 015: Encrypt the secrets Baserow stores for other services

|              |                                                |
| ------------ | ---------------------------------------------- |
| Status       | Proposed                                       |
| Date         | 2026-11-13                                     |
| Issue        | https://github.com/baserow/baserow/issues/6259 |
| Author       | Al Amin (@alamin-br)                           |
| Contributors | Davide Silvestri (@silvestrid)                 |

## Summary

Baserow stores API keys, passwords and OAuth tokens it sends to other services as plain
text, so anyone with a database dump or backup can use them. Baserow will encrypt these
values in the database with one dedicated key, in a way every module shares, and with a
way to change the key without losing them.

## Context

Integrations, data syncs, AI providers and SSO providers each keep credentials for other
services in ordinary text columns. Agents connecting to MCP servers add more of them,
and OAuth refresh tokens stay valid for a long time. Today a leaked dump, a backup in
the wrong place or read access to the database exposes all of them.

In scope: how these secrets are stored, where the key comes from, and how the key is
changed. Out of scope: secrets Baserow only needs to compare, such as passwords and
token hashes, which stay hashed; secrets in settings; and protection against someone who
has both the database and the key, or code running inside Baserow.

| Term   | Meaning                                                                              |
| ------ | ------------------------------------------------------------------------------------ |
| Secret | A value Baserow has to send to another service in plain text, so it can't be hashed. |
| Key    | The key secrets are encrypted with. It is not stored in the database.                |

## Decision

### 1. Baserow encrypts secrets itself

Baserow encrypts a secret before writing it and decrypts it after reading it, with
AES-256-GCM. The rest of the code keeps working with plain values and only the database
holds ciphertext. Each value records which key encrypted it and is bound to the column
it's stored in, so it can't be copied into another one. Encrypted values can't be
searched in the database.

### 2. One shared mechanism for every module

Every module stores its secrets the same way, with the same key, instead of each one
building its own.

### 3. A dedicated key

The key is separate from the one Django uses for signing, so either can change or leak
without affecting the other. While only some secrets are encrypted, installs that don't
set it fall back to a key derived from the signing key and get a warning, so they keep
working with no new configuration.

The release that encrypts every stored secret requires the key and doesn't start without
it. The signing key changes too easily to protect all of them: Baserow generates a new one
for a new data volume, and the Helm chart does when it's rendered without access to the
cluster. Today that mostly means signing in again. It would then make every secret
unreadable.

### 4. The key can change without losing secrets

While the key changes, old keys can still decrypt but never encrypt. A command decrypts
every stored secret and moves it to the new key. It fails when any secret can't be read,
so an old key is only removed once nothing needs it.

### 5. A secret that can't be decrypted is kept but never sent

A secret no configured key can decrypt still counts as stored, so the page and the row
still load and checks that ask whether a secret is set still see it. It is never sent to
the other service: using it fails with an error and logs a warning. The stored value is
kept, so it works again once the right key is configured.

### 6. Existing secrets move over gradually

New secrets are encrypted from their first release. MCP server credentials are the first
to use this.

Secrets that a release stored as plain text move over in three releases. The first reads
both plain text and encrypted values but still stores plain text, unless the install opts
in. The second always encrypts, and an hourly task encrypts what was stored before. The
release before the first can't read encrypted values and would send them as if they were
the secret, so without the step in between an upgrade or a rollback could break every
connected service.

The hourly task, and not a migration, does it in the second release, because the first
keeps storing plain text while it runs next to the second during a deploy. From then on
the task also moves secrets to the current key after a key change, so it stays, and no
later migration is needed. The third release only removes what the second keeps to run
next to the first.

How to use the field, what the database can do with it, its failure states and the tests
every adopter must keep are in the [technical guide](../technical/encrypted-secrets.md).

## Options considered

| Option                                | Why not                                                                                                |
| ------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| Keep secrets in plain text            | A dump or backup hands over every connected service.                                                   |
| Fernet                                | It can't bind a value to its column.                                                                   |
| Encrypt in PostgreSQL (pgcrypto)      | The key travels in every query and can end up in database logs.                                        |
| Only derive the key from Django's key | Changing that key would also mean moving every secret, and one leak would expose sessions and secrets. |
| External key store (Vault, AWS KMS)   | Every self-hosted instance would need one more service. One can be added behind the key later.         |
| Encryption per module                 | Each module would get its own key and rotation steps, and some would skip it.                          |
| Encrypt existing secrets in one step  | The previous release would send encrypted values while it still runs, or after a rollback.             |

## Consequences

- A leaked dump or backup no longer exposes secrets stored this way.
- The key has to be backed up separately from the database. A database restored without
  it loses these secrets, and users have to enter them again.
- Changing the key takes a restart and a command. Skipping a step makes secrets unusable
  until the old key is added back.
- Renaming a column that holds secrets must keep its binding unchanged, or its values
  can no longer be decrypted.
- Follow-up work: move the other stored secrets to this mechanism.

## Revisit triggers

- Customers need keys held in an external key store, or per-workspace keys.
- AES-256-GCM with random nonces stops being a safe choice for the number of values
  encrypted with one key.
