# Self-Hosting Guide

This guide explains how to deploy Contacts in production, focusing on
Contacts-specific configuration and architecture. For the reference of the
images, the proxy variables and the metrics, see [Deployment](./deployment.md).

## Overview

Contacts is designed to be self-hosted. See [Architecture](./architecture.md)
for component details. A deployment runs these services:

| Service | Image | Role |
| --- | --- | --- |
| Frontend | `ghcr.io/suiteterritoriale/contacts-frontend` | Caddy on port `8080`: serves the web app and proxies the backend paths |
| Backend | `ghcr.io/suiteterritoriale/contacts-backend` | Django API and CardDAV server on port `8000` |
| Worker | same image as the backend | Imports files and runs the daily purges |
| PostgreSQL | | Contacts, groups and users |
| Redis | | Sessions, cache and task queue |
| Reverse proxy | | TLS |

## Prerequisites

- **A domain name** for the app, with a **TLS certificate**
- **An OpenID Connect provider**, such as Keycloak
- **PostgreSQL and Redis**, in containers or managed. The first migration
  creates the `pg_trgm` extension: the database user must own the database, or
  an administrator must create the extension first

## Deployment Options

### Docker Compose (Recommended for most users)

**Best for**: small to medium deployments on a single server.

The `compose.yaml` of the repository is for development only: it builds
development images and uses known passwords. Start from the files below
instead.

`compose.yaml`:

```yaml
name: contacts-production

services:
  caddy:
    image: caddy:2-alpine
    restart: unless-stopped
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy-data:/data
    depends_on:
      - frontend

  frontend:
    image: ghcr.io/suiteterritoriale/contacts-frontend:main
    restart: unless-stopped
    env_file: frontend.env
    depends_on:
      backend:
        condition: service_healthy

  backend:
    image: ghcr.io/suiteterritoriale/contacts-backend:main
    restart: unless-stopped
    env_file: backend.env
    depends_on: &backend-depends-on
      postgresql:
        condition: service_healthy
      redis:
        condition: service_healthy

  worker:
    image: ghcr.io/suiteterritoriale/contacts-backend:main
    restart: unless-stopped
    command: ["python", "worker.py"]
    # Let the running tasks end: the worker waits up to 10 minutes for them.
    stop_grace_period: 11m
    env_file: backend.env
    healthcheck:
      test: ["CMD", "python", "worker.py", "--ping"]
      interval: 1m
      timeout: 10s
    depends_on: *backend-depends-on

  postgresql:
    image: postgres:16-alpine
    restart: unless-stopped
    env_file: postgresql.env
    volumes:
      - ./create-app-database.sh:/docker-entrypoint-initdb.d/create-app-database.sh:ro
      - postgresql-data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -h localhost -U contacts -d contacts"]
      interval: 5s
      timeout: 5s

  redis:
    image: redis:8-alpine
    restart: unless-stopped
    command: ["redis-server", "--appendonly", "yes"]
    volumes:
      - redis-data:/data
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 5s
      timeout: 5s

volumes:
  caddy-data:
  postgresql-data:
  redis-data:
```

`Caddyfile`. This Caddy only gets the certificate and ends TLS:

```caddyfile
contacts.example.org {
	reverse_proxy frontend:8080
}
```

`postgresql.env`. `POSTGRES_PASSWORD` is for the `postgres` superuser, which
the app does not use:

```bash
POSTGRES_PASSWORD=<superuser password>
APP_DB_PASSWORD=<database password>
```

`create-app-database.sh`. PostgreSQL runs it once, when its volume is empty. It
creates the database and its owner, which is not a superuser:

```bash
#!/bin/sh
set -e
psql -v ON_ERROR_STOP=1 -v password="$APP_DB_PASSWORD" -U postgres <<'EOSQL'
CREATE USER contacts PASSWORD :'password';
CREATE DATABASE contacts OWNER contacts;
EOSQL
```

`frontend.env`:

```bash
CONTACTS_FRONTEND_BACKEND_SERVER=backend:8000
# Trust the client address that the first Caddy sends.
CONTACTS_FRONTEND_TRUSTED_PROXIES=private_ranges
```

`backend.env`, read by the backend and the worker:

```bash
DJANGO_SETTINGS_MODULE=contacts.settings
DJANGO_CONFIGURATION=Production
DJANGO_SECRET_KEY=<secret key>
SALT_KEY=<salt>
DJANGO_ALLOWED_HOSTS=contacts.example.org
DJANGO_CSRF_TRUSTED_ORIGINS=https://contacts.example.org
APP_URL=https://contacts.example.org
# The frontend sets X-Forwarded-For.
NUM_PROXIES=1

DB_HOST=postgresql
DB_NAME=contacts
DB_USER=contacts
DB_PASSWORD=<database password>

REDIS_URL=redis://redis:6379/0
DRAMATIQ_BROKER_URL=redis://redis:6379/0
DRAMATIQ_RESULT_BACKEND_URL=redis://redis:6379/1

OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION=False
OIDC_RP_CLIENT_ID=contacts
OIDC_RP_CLIENT_SECRET=<client secret>
OIDC_OP_JWKS_ENDPOINT=https://auth.example.org/realms/main/protocol/openid-connect/certs
OIDC_OP_AUTHORIZATION_ENDPOINT=https://auth.example.org/realms/main/protocol/openid-connect/auth
OIDC_OP_TOKEN_ENDPOINT=https://auth.example.org/realms/main/protocol/openid-connect/token
OIDC_OP_USER_ENDPOINT=https://auth.example.org/realms/main/protocol/openid-connect/userinfo
OIDC_OP_LOGOUT_ENDPOINT=https://auth.example.org/realms/main/protocol/openid-connect/logout
LOGIN_REDIRECT_URL=https://contacts.example.org
LOGIN_REDIRECT_URL_FAILURE=https://contacts.example.org
LOGOUT_REDIRECT_URL=https://contacts.example.org
```

Use a different random value for each secret, for example from
`openssl rand -hex 32`.

Create the database tables, then start the services:

```bash
docker compose run --rm backend python manage.py migrate
docker compose up -d
```

Contacts has no release yet, so the images only have the `main` tag, which
moves with each merge. Do not pin `main` by digest: the CI deletes untagged
images. Use a version tag once one exists.

### Ansible Deployment

**Best for**: multi-server deployments and infrastructure automation.

The [La Suite territoriale Ansible collection](https://github.com/suiteterritoriale/ansible)
has a `contacts` role, which deploys the app and its workers with rootless
Podman. PostgreSQL and Redis are not included. See its
[Contacts guide](https://github.com/suiteterritoriale/ansible/blob/main/docs/11-contacts/01-contacts.md).

### Kubernetes Deployment

There is no official Helm chart. The images run on Kubernetes with the same
settings as above. Run the migrations as a job before each rollout.

The frontend and the backend talk over plain HTTP, and their requests carry
session cookies and CardDAV passwords. Limit this traffic with a network policy.
On a cluster with several nodes, encrypt it too, with an encrypted pod network
or a service mesh.

## Contacts-Specific Configuration

### 1. Environment Configuration

Environment variables configure all the services. The full list of the
backend is in `src/backend/contacts/settings.py`.

- `DJANGO_SETTINGS_MODULE=contacts.settings` and
  `DJANGO_CONFIGURATION=Production` are required on the backend, the worker
  and each `manage.py` command.
- `SALT_KEY` is required in production. It is a comma-separated list: to
  rotate it, put the new value first and keep the old ones.
- Secrets such as `DJANGO_SECRET_KEY`, `DB_PASSWORD` and
  `OIDC_RP_CLIENT_SECRET` can come from a file: set `<NAME>_FILE` to its
  path. `SALT_KEY` does not support this.
- `DATABASE_URL` can replace the `DB_*` variables.

### 2. Reverse Proxy

The frontend image routes the backend paths itself, so your proxy sends
everything to it. The proxy must let the WebDAV methods through (`PROPFIND`,
`REPORT`...) and keep the `Authorization` header, which CardDAV clients use.

The client address limits the failed CardDAV logins and filters the Django
admin. Set `CONTACTS_FRONTEND_TRUSTED_PROXIES` to the addresses of your proxy,
and keep `NUM_PROXIES=1`. `private_ranges` is only safe when no untrusted
machine can reach the frontend container. See
[Deployment](./deployment.md#frontend-proxy-caddy).

### 3. Identity Management

Users log in with OpenID Connect (OIDC). The provider must be compliant and
return [trusted email addresses](#trusted-email-addresses). In the provider,
create a confidential client with:

- the redirect URI `https://contacts.example.org/api/v1.0/callback/`
- the post-logout redirect URI
  `https://contacts.example.org/api/v1.0/logout-callback/`
- the scopes `openid email`, and the `email` claim at the userinfo endpoint

The first login creates the user and their organization. By default, the
organization is the domain of the email address: users of the same domain
share an address book. If your users have addresses at a public email
provider, set `OIDC_USERINFO_ORGANIZATION_CLAIM` to a claim that identifies
the organization. See [Organizations](./organizations.md).

#### Trusted email addresses

OIDC does not guarantee that an email address is verified or unique, and
Contacts does not check the `email_verified` claim. A user who can choose
their address at the provider could take the identity or the organization of
someone else.

By default, the domain of the address gives the organization, and so the
shared address book.
Use a provider that verifies the addresses, gives each one to a single user,
and does not let users change theirs without a new verification.

`OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION` is `True` by default: a login with
an unknown `sub` opens the existing account that has the same email address.
The example sets it to `False`, so that this login is refused. Keep
`OIDC_ALLOW_DUPLICATE_EMAILS` at `False` too.

#### Changing the identity provider

A `sub` is only unique within one provider, and the app does not store which
provider gave it. If a new provider gives a user the old `sub` of someone else,
this user opens the account of that person. To change the provider:

1. Back up the database, then stop the backend: `docker compose stop backend`
2. Clear the old `sub` values:

   ```bash
   docker compose run --rm backend python manage.py shell -c \
     "from core.models import User; User.objects.update(sub=None)"
   ```

3. In `backend.env`, set the new provider and
   `OIDC_FALLBACK_TO_EMAIL_FOR_IDENTIFICATION=True`, then run
   `docker compose up -d`. The next login of each user finds their account by
   email address, and stores the new `sub`
4. When your users have logged in, set the fallback to `False` again. A user who
   has not logged in by then is refused

### 4. Access and Administrators

With the default entitlements backend, every user who can log in has access,
and **no one is an administrator of their organization**. Only the Django
admin can then change the organization's address book. To name administrators
or restrict the access, use another backend. See
[Entitlements](./entitlements.md).

The Django admin, at `/admin/`, has its own accounts:

```bash
docker compose exec backend python manage.py createsuperuser \
  --email admin@example.org --password '<password>'
```

### 5. CardDAV

Phones and desktop address books sync at `https://contacts.example.org/carddav/`.
Users create a password for each device in the settings of the app. To turn
CardDAV off, set `FEATURE_CARDDAV=False`. See [CardDAV](./carddav.md).

### 6. Worker

The worker is required: without it, imports do not end and the trash is not
purged. It also starts the scheduler of the daily tasks. You can run several
workers: a Redis lock makes sure that only one schedules.

`WORKER_CONCURRENCY` sets the number of processes (default `4`).
`TRASHBIN_CUTOFF_DAYS` sets how long the trash keeps a contact (default `30`).

### 7. Integration with La Suite

All are optional:

- **Suggestions in the other apps** (Drive, Docs, Messages, Calendars): turn
  on the external API with `OIDC_RESOURCE_SERVER_ENABLED`. The apps must use
  the same identity provider. See [External API](./resource_server.md).
- **Services without a user session** use a channel key. See
  [Channels](./channels.md).
- **Messages**: see [Messages integration](./messages-integration.md).

### 8. Customization

- `CONTACTS_PHONE_DEFAULT_REGION` is the country of the phone numbers written
  without `+` (default `FR`).
- The legal links of the default footer point to `#`. Supply your own file.
  See [Legal pages](./deployment.md#legal-pages).

## Upgrades and Backups

To upgrade, read the [changelog](../CHANGELOG.md), then:

```bash
docker compose pull
docker compose run --rm backend python manage.py migrate
docker compose up -d
```

The last command can take a few minutes when an import runs: the old worker ends
it first.

Back up:

- **the PostgreSQL database**. It holds the contact photos too:

  ```bash
  (
    tmp=$(mktemp ./contacts.sql.XXXXXX) || exit 1
    trap 'rm -f "$tmp"' EXIT
    docker compose exec -T postgresql pg_dump -U contacts contacts > "$tmp" &&
      mv "$tmp" contacts.sql
  )
  ```

  The file is private to your user, and a failed dump keeps the previous one.
- **the environment files, and the files that the `_FILE` variables name**. Keep
  them private, and apart from the database dumps. Without `DJANGO_SECRET_KEY` and `SALT_KEY`, the
  secrets stored in the database cannot be read.

Redis holds the sessions and the pending tasks. If you lose it, users log in
again, and the imports still in the queue do not run.

## Security Considerations

- **Email addresses**: only use an identity provider that verifies them. See
  [Trusted email addresses](#trusted-email-addresses).
- **Secrets**: never commit them.
- **Backend, PostgreSQL and Redis**: keep them on a private network. Only the
  reverse proxy needs a public port.
- **Django admin**: set `DJANGO_ADMIN_IP_ALLOWLIST` in `frontend.env` to your
  own network.
- **Metrics**: they are off by default. Do not publish the port of the worker.
  See [Metrics](./deployment.md#metrics).

## Troubleshooting

1. **The backend does not start**
   - Read its logs: it stops when `SALT_KEY` is missing or when the
     entitlements settings disagree

2. **The backend answers `400 Bad Request`**
   - Add the host name to `DJANGO_ALLOWED_HOSTS`

3. **Login fails**
   - Compare the redirect URI in the provider with the one above
   - Check that the backend can reach the token, userinfo and JWKS endpoints
   - Check that the provider returns the `email` claim, and the organization
     claim if you set one

4. **An import does not end**
   - Check that the worker runs, and read its logs

5. **A CardDAV client cannot connect**
   - Check that the user name is the email address of the user
   - A `429` means too many failed logins. If all users get it, check
     `NUM_PROXIES` and `CONTACTS_FRONTEND_TRUSTED_PROXIES`

6. **The browser blocks the app launcher or the feedback widget**
   - Add its origins to the
     [Content-Security-Policy](./deployment.md#content-security-policy)

## Next Steps

1. **Test** with a small group of users: login, import, CardDAV client
2. **Automate the backups**, and test a restore
3. **Monitor** `/__heartbeat__/`, which also checks the database, and
   `/__lbheartbeat__` on the frontend

For additional help, open an
[issue](https://github.com/suiteterritoriale/contacts/issues).
