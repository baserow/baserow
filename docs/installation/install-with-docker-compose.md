# Install with Docker compose

> Any questions, problems or suggestions with this guide? Ask a question in our
> [community](https://community.baserow.io/) or contribute the change yourself at
> https://github.com/baserow/baserow/tree/develop/docs .

## Quickstart

The following config is the easiest way of deploying Baserow with docker-compose and
just uses the all-in-one image and a single container. If you use this config then you
should instead refer to the [Install with Docker](./install-with-docker.md)
guide on the specifics of how to work with this image.

```yaml
services:
  baserow:
    container_name: baserow
    image: baserow/baserow:3.0.2
    environment:
      BASEROW_PUBLIC_URL: 'http://localhost'
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - baserow_data:/baserow/data
volumes:
  baserow_data:
```

The rest of this guide will instead deal with the default `docker-compose.yml`
found in the root of our git repository which runs each Baserow service as a separate
container.

## Installing requirements

If you haven't already installed docker and docker-compose on your computer you can do
so by following the instructions on https://docs.docker.com/desktop/ and
https://docs.docker.com/compose/install/.

> Docker-compose version 1.19.0 and Docker version 19.03 are the minimum versions
> required by our provided files.

## Downloading the Baserow example docker-compose.yml

You can download the example Baserow `docker-compose.yml` by either directly downloading
the file from
[https://github.com/baserow/baserow/blob/master/docker-compose.yml](https://github.com/baserow/baserow/blob/master/docker-compose.yml)
and running:

```bash
curl -o docker-compose.yml https://raw.githubusercontent.com/baserow/baserow/refs/heads/master/docker-compose.yml
curl -o .env https://raw.githubusercontent.com/baserow/baserow/refs/heads/master/.env.example 
curl -o Caddyfile https://raw.githubusercontent.com/baserow/baserow/refs/heads/master/Caddyfile
# Edit .env and set your own secure passwords for the 4 required variables at the top. 
gedit .env
docker-compose up -d
```

or by directly cloning our git repo so you can get updates easier:

```bash
cd ~/baserow
git clone --depth=1 --branch master https://github.com/baserow/baserow.git
cd baserow
cp .env.example .env
# Edit .env and set your own secure passwords for the 4 required variables at the top. 
gedit .env
docker-compose up -d
# To update to the latest run:
docker-compose down
git pull
docker-compose up -d
```

> There is a security flaw with docker and the ufw firewall.
> By default docker when exposing ports on 0.0.0.0 will bypass any ufw firewall rules
> and expose the above container publicly from your machine on its network. If this
> is not intended then please set HOST_PUBLISH_IP to 127.0.0.1 so Baserow can only be
> accessed from the machine it is running on.
> Please see https://github.com/chaifeng/ufw-docker for more information and how to
> setup ufw to work securely with docker.

## Usage

To use this docker-compose.yml to run Baserow you must set the four environment
variables `SECRET_KEY`, `BASEROW_ENCRYPTION_KEY`, `DATABASE_PASSWORD` and
`REDIS_PASSWORD`. Back up `BASEROW_ENCRYPTION_KEY` apart from the database, see
[encryption keys](https://baserow.io/docs/installation%2Fencryption-keys). See the
section below for more details. If you receive the following error it is because you
need to set the required environment variables first:

```
ERROR: Missing mandatory value for "environment" option interpolating
```

If you are upgrading from Baserow 1.8.2 or earlier please read the additional section
below.

See [Configuring Baserow](configuration.md) for information on the other environment
variables you can configure.

## How to set environment variables

You can set these variables by using docker-compose env file
(https://docs.docker.com/compose/environment-variables/#the-env-file):

1. Copy the `.env.example` file found in the root of Baserows repository
   (https://github.com/baserow/baserow/blob/master/.env.example)  to `.env`:

```
curl -o .env https://raw.githubusercontent.com/baserow/baserow/refs/heads/master/.env.example
```

2. Edit `.env` and provide values for the missing environment variables.
3. `docker-compose up`

Alternatively you can set these variables by either running docker-compose with the
environment variables set on the command line (fill in secure values first):

```
SECRET_KEY= BASEROW_ENCRYPTION_KEY= DATABASE_PASSWORD= REDIS_PASSWORD= docker-compose up
```

## Upgrading from Baserow version 1.9.0 or later

1. It is recommended that you backup your data before upgrading, see the Backup sections
   below for more details on how to do this.
2. Stop your existing Baserow install when safe to do so:
   `docker-compose down`
3. Get the latest Baserow version by running:
   `git pull`
4. If `.env` has no `BASEROW_ENCRYPTION_KEY` yet, add one, see
   [encryption keys](https://baserow.io/docs/installation%2Fencryption-keys#choosing-a-key).
5. Startup the new version of Baserow by running: `docker-compose up -d`
6. Monitor the logs using: `docker-compose logs -f`
7. Once you see the following log line your Baserow upgraded and is now available again:

```
[BASEROW-WATCHER][2022-05-10 08:44:46] Baserow is now available at ...
```

### Upgrading from a version older than 1.24

* **PostgreSQL 11 data:** `docker-compose.yml` files before 1.24 ran the `db` service on
  `postgres:11`; from 1.24 onward it runs PostgreSQL 15, which does not start on a data
  volume created by PostgreSQL 11. Before step 4, temporarily switch the `db` service's
  `image` to the `pgautoupgrade/pgautoupgrade` line that is commented out next to it in
  `docker-compose.yml`. That image upgrades the data directory on its first start and then
  runs as a normal PostgreSQL 15 server. Once Baserow is up, switch the image back. See
  [Upgrading PostgreSQL database from a previous version](install-with-docker.md#upgrading-postgresql-database-from-a-previous-version)
  for background. This does not apply if you point Baserow at your own PostgreSQL server.
* **No intermediate Baserow versions are needed:** `git pull` the latest version and
  start it. Baserow applies all migrations in between on startup.
* While the backend applies migrations, the worker containers may log errors such as
  `django.db.utils.ProgrammingError: column ... does not exist`. These are expected and
  stop once the migrations finish.

## Upgrading from Baserow 1.8.2's docker-compose file

> If you were previously using a separate api.your_baserow_server.com domain this is no
> longer needed. Baserow will now work on a single domain accessing the api at
> YOUR_DOMAIN.com/api.

To upgrade from 1.8.2's docker-compose file from inside the Baserow git repo you need
to:

1. Stop your existing Baserow install when safe to do so:
   `docker-compose down`
2. `git pull`
3. Copy `.env.example` to `.env` and edit `.env` filling in the missing variables below:
    - `SECRET_KEY` to a secure value, existing logins sessions will be invalidated.
    - `BASEROW_ENCRYPTION_KEY` to another secure value, see
      [encryption keys](https://baserow.io/docs/installation%2Fencryption-keys#choosing-a-key).
    - `DATABASE_PASSWORD` to a secure password (this defaulted to 'baserow' before, in
      step 3 we are going to change the database users password to the value you set)
    - `REDIS_PASSWORD` to a secure password.
    - `WEB_FRONTEND_PORT` back to 3000 if you want to continue accessing Baserow on that
      port (it now defaults to 80).
    - `BASEROW_PUBLIC_URL` to the URL/IP/Domain you were using access Baserow remotely
      (it must begin with http:// or https://). If you have set `WEB_FRONTEND_PORT` to
      anything but 80 you must append it to the end of `BASEROW_PUBLIC_URL`.
    - `BASEROW_CADDY_ADDRESSES` configures which addresses the new internal Caddy
      reverse proxy listens on. By default, it will serve http only, enable automatic
      https by setting to `https://YOUR_DOMAIN_NAME.com`. Append `,http://localhost` if
      you still want to be able to access Baserow from `localhost`.
4. Run the command below which will change the baserow postgresql users password to what
   you have set in step 1 in the .env file (no need to edit the command):

```
docker-compose run --rm backend bash -c "PGPASSWORD=baserow psql -h db -U baserow -c \"ALTER USER baserow WITH PASSWORD '$DATABASE_PASSWORD';\" && echo 'Successfully changed Baserow's db user password'"
```

5. `docker-compose up -d`

## How To

### Running management commands

You can see and run the Baserow backend management commands like so:

```bash
docker-compose exec backend /baserow/backend/docker/docker-entrypoint.sh help
```

### View the logs

```bash
$ docker-compose logs 
```

### Run Baserow alongside existing services

Baserow's docker-compose files will automatically expose the `caddy` service on your
network on ports 80 and 433 by default. If you already have applications or services
using those ports the Baserow service which uses that port will crash. To fix this you
can set the `WEB_FRONTEND_PORT` variable to change the default of port 80 and
`WEB_FRONTEND_SSL_PORT` to change the default port of 443.

```bash
$ WEB_FRONTEND_SSL_PORT=444 WEB_FRONTEND_PORT=3000 docker-compose up 
```

### Enabling inbound email triggers

The "Start workflow by email" automation trigger uses the `email-receiver`
service (the bundled mox mail server), which receives email for a dedicated
inbound domain (e.g. `inbound.yourdomain.com`) and forwards it to the backend.
The service sits behind the `inbound-email` Compose profile, so it is not
started, and its SMTP port is not bound on the host, unless you enable that
profile. Enable it and set both of the following variables (or put all three
in your `.env` file):

```bash
$ COMPOSE_PROFILES=inbound-email \
  BASEROW_INBOUND_EMAIL_DOMAIN=inbound.yourdomain.com \
  BASEROW_INBOUND_EMAIL_WEBHOOK_SECRET=some-long-random-secret \
  docker-compose up -d
```

The secret must be at least 8 characters long; a long random string is
recommended.

You must also create an MX record for the inbound domain pointing at this
host, and port 25 must be reachable from the internet (if another service on
the host already uses port 25, override the published host port with
`BASEROW_INBOUND_EMAIL_HOST_SMTP_PORT`). Sending mail servers connect to the
receiver directly, so a HTTP reverse proxy cannot sit in front of it. If you use
`docker-compose.no-caddy.yml`, which publishes all ports on `127.0.0.1` by
default, additionally set `BASEROW_INBOUND_EMAIL_HOST_PUBLISH_IP=0.0.0.0` to
publish only the SMTP port on all interfaces. By default the
receiver offers STARTTLS with a self-signed certificate; see
`BASEROW_INBOUND_EMAIL_TLS_MODE` in [configuration](configuration.md) to
provide a real certificate. The receiver's webhook retry queue and TLS
certificate persist in the `mox_data` volume. Received messages are not
retained: the backend deletes each message from the mail server about a minute
after it has been handed over, whether or not it matched a trigger.

Emails larger than 25 MB (`BASEROW_INBOUND_EMAIL_MAX_MESSAGE_SIZE_MB`) are
refused during delivery and bounce back to the sender. Attachments are never
stored: the workflow only receives their name, type and size, and text or HTML
bodies over 1 MB are truncated.

### Using a Domain with automatic https

If you have a domain name and have correctly configured DNS then you can run the
following command to make Baserow available at the domain with
[automatic https](https://caddyserver.com/docs/automatic-https#overview) provided by
Caddy.

> Append `,http://localhost` to BASEROW_CADDY_ADDRESSES if you still want to be able to
> access your server from the machine it is running on using http://localhost. See
> [Caddy's Address Docs](https://caddyserver.com/docs/caddyfile/concepts#addresses)
> for all supported values for BASEROW_CADDY_ADDRESSES.

```bash
BASEROW_PUBLIC_URL=https://www.REPLACE_WITH_YOUR_DOMAIN.com \
BASEROW_CADDY_ADDRESSES=:443 \
docker-compose up
```

### Behind a reverse proxy already handling ssl

```bash
WEB_FRONTEND_SSL_PORT= \
BASEROW_PUBLIC_URL=https://www.REPLACE_WITH_YOUR_DOMAIN.com \
docker-compose up
```

### On a nonstandard HTTP port

```bash
WEB_FRONTEND_PORT=3000 \
BASEROW_PUBLIC_URL=https://www.REPLACE_WITH_YOUR_DOMAIN.com:3000 \
docker-compose up
```

### Disable automatic migration

You can disable automatic migration by setting the `MIGRATE_ON_STARTUP` environment
variable to `false` (or any value which is not `true`) like so:

```bash
MIGRATE_ON_STARTUP=false docker-compose up -d
```

### Run a one off migration

```bash
# Use run if you have stopped your docker-compose environment
docker-compose run backend manage migrate
# Use exec otherwise
docker-compose exec backend /baserow/backend/docker/docker-entrypoint.sh manage migrate
```

### Disable automatic template syncing

You can disable automatic baserow template syncing by setting the
`BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION` environment variable to `false` (or any
value which is not `true`) like so:

```bash
BASEROW_TRIGGER_SYNC_TEMPLATES_AFTER_MIGRATION=false docker-compose up -d
```

### Back-up your Baserow DB

1. Please read the output of `docker-compose run backend manage backup_baserow --help`.
2. Please ensure you only back-up a Baserow database which is not actively being used by
   a running Baserow instance or any other process which is making changes to the
   database.

```bash
mkdir ~/baserow_backups
# The folder must be the same UID:GID as the user running inside the container, which
# for the local env is 9999:9999, for the dev env it is your own UID:GID
# when using `just dc-dev`
sudo chown 9999:9999 ~/baserow_backups/ 
docker-compose run -v ~/baserow_backups:/baserow/backups backend backup -f /baserow/backups/baserow_backup.tar.gz 
# backups/ now contains your Baserow backup.
```

### Restore your Baserow DB from a back-up

1. Please read the output of `docker-compose run backend manage restore_baserow --help`
1. Please ensure you never restore Baserow using a pooled connection but instead do the
   restoration via direct database connection.
1. Make a new, empty database to restore the back-up file into, please do not overwrite
   existing databases as this might cause database inconsistency errors.
1. Keep the `SECRET_KEY` and `BASEROW_ENCRYPTION_KEY` that were in use when the back-up
   was taken, otherwise the encrypted credentials can't be decrypted. See
   [Encryption keys](./encryption-keys.md).

```bash
docker-compose run -v ~/baserow_backups:/baserow/backups backend restore -f /baserow/backups/baserow_backup.tar.gz 
```
