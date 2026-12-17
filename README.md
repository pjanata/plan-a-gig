# Plan a Gig

A Django site for planning gigs. The current foundation provides private
member login and an organizer role; gigs, voting, and Drive imports are not yet
implemented. See the [development plan](docs/development-plan.md).

The member-facing pages use Bootstrap CSS from jsDelivr. Browsers need access
to the CDN to load the styling; the application remains usable without it.
Bootstrap JavaScript is not currently included. Django's admin uses its own
styling.

## Local setup

Use Python 3.10 or newer and a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export DJANGO_DEBUG=true
export DJANGO_SECRET_KEY="$(python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())')"
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open http://127.0.0.1:8000/. The commands above use SQLite locally. The
environment variables apply to the current shell; set them again before running
management commands in another shell. The generated key is suitable for local
development, but changing it invalidates existing sessions. Do not use the
development server or a throwaway key in production.

## Accounts and roles

There is no public registration. A superuser signs in at `/admin/`, creates
member accounts under **Users**, and provides credentials to members securely.
Members sign in at `/accounts/login/`. To designate an organizer, edit the
user in the admin and add them to the **Organizers** group. Organizers have
normal member access plus the organizer area; this role does not grant Django
admin access. Superusers also have access to the organizer area. Disable a
user's **Active** status to prevent further sign-in.

There is no password reset or email integration yet; a superuser can change a
member's password in the admin. There are no gig records yet, so per-gig
eligibility and authorization will be implemented with the gig features.

## Configuration and deployment

Settings are supplied through environment variables; the application does not
load `.env` files automatically.

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Required in every environment; use a long, random, persistent secret. |
| `DJANGO_DEBUG` | `true` for local development; defaults to `false`. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames. Required when debug is off; defaults to localhost addresses in debug mode. |
| `DATABASE_ENGINE` | `sqlite` (default, for local use) or `postgresql`. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST` | Required when using PostgreSQL. |
| `POSTGRES_PORT` | PostgreSQL port; defaults to `5432`. |
| `DJANGO_TRUST_PROXY` | Set to `true` only behind a trusted proxy that strips and sets `X-Forwarded-Proto`. |

For production, provision PostgreSQL and HTTPS, set a persistent secret and
allowed hosts in the hosting platform's secret/configuration system, and select
`DATABASE_ENGINE=postgresql`. Configure database transport security as
appropriate for the provider (for example via PostgreSQL's `PGSSLMODE`).
With debug off, Django requires HTTPS and secure cookies. Configure the reverse
proxy correctly before enabling proxy trust, and arrange for the web server or
hosting platform to serve files collected with `python manage.py collectstatic`.
Run migrations and `python manage.py check --deploy` with production settings
before launch; review its warnings for the chosen hosting environment. Back up
the database and keep credentials out of source control.
The deployment check warns about HSTS subdomains and preloading; these are not
enabled automatically because they affect other hostnames and can be difficult
to reverse. Decide whether to enable them for the actual domain before launch.

## Tests

With the local environment variables set:

```sh
python manage.py test
```
