# Plan a Gig

A Django site for planning gigs. The current foundation provides private
member login, an organizer role, Google Drive discovery, an organizer-reviewed
song catalog import, gig setup, member voting, and ranked results.
See the [development plan](docs/development-plan.md).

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
python -c 'import os; from django.core.management.utils import get_random_secret_key; f = os.fdopen(os.open(".env", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w"); f.write("DJANGO_DEBUG=true\nDJANGO_SECRET_KEY=" + get_random_secret_key() + "\n"); f.close()'
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Run the `.env` creation command only once; it refuses to overwrite an existing
file. Keep this file private and never commit or share it. The generated key
persists between runs; changing it invalidates existing sessions. Open
http://127.0.0.1:8000/. Local setup uses SQLite. Do not use the development
server or local settings in production.

Website discovery starts a worker automatically. See
[Google Drive integration](docs/integrations.md) for credentials and usage.

## Importing songs

Organizers can stage a completed discovery from its results page, then review
the import preview. Review descriptive titles first, and create songs or link
to existing ones; defer uncertain items. Exact, unambiguous previously approved
aliases are proposed automatically. Fuzzy suggestions are never automatically
accepted. Use **Review separately** to override a grouped title for one source.
The deferred-only filter and page are retained when returning from review.
Previously imported sources from the same reviewed group are shown together
when their current associations match; their records remain separate.
You can defer all remaining unreviewed groups at once.
For medleys, select songs in playback order. Apply only after reviewing or
deferring all groups. Deferred sources are not newly imported; use
**Continue reviewing deferred groups** after applying, or **Restore previously
deferred groups for review** in an existing draft. Sources that an earlier
version imported as orphans are preserved and can be reviewed in the restored
groups; explicit attachments and detachments are not overwritten.

The organizer song catalog supports renaming and detaching individual sources;
the orphan list supports attaching them or creating a song. Reimports preserve
existing associations and detachments and mark missing sources instead of
deleting them. Non-audio files and nested folders are flagged in discovery and
not imported. Rehearsal folders with matching dates are flagged, not merged;
rehearsal counts therefore remain provisional. Catalog data is shared among
organizers, while discovery and draft import pages remain private to their
owner. See the [song import strategy](docs/song-import-strategy.md).

On a canonical song's page, select checkboxes in the source table and use
**Attach selected candidates** or **Remove selected associations** for bulk
changes. Suggested orphan and deferred sources appear below existing
associations; **Only show unattached candidates** hides the associated rows.
Attachment imports only the selected deferred tracks. Suggestions still
require explicit approval, and apparent medleys remain in individual review.
The song catalog shows an unattached-candidate count for matches above 70%;
select that count to open its candidates-only view, which also shows weaker suggestions.
Catalog search, sorting, and paging operate on browser-held data without
recomputing candidate matches. Candidate counts load separately once and show
a retry option on failure. This uses local JavaScript and SVG, with no new
browser-package or CDN dependency.

All logged-in members can open **Catalog** from the top navigation. They can
browse and search the song list, view associated source details, and search
orphan source filenames. Members have read-only access; organizers can also edit
songs and source associations. Discovery jobs and draft imports remain
private to their owner.

All logged-in members can open **Song rehearsal frequency** from their home
page. The chart stacks distinct rehearsal counts by year for all canonical songs and provides
hover/keyboard tooltips. Unknown dates are separate; counts remain provisional
while duplicate rehearsal folders are unresolved. The organizer catalog links
to the chart on its own page. No voting results or private
discovery details are exposed to members.
Use the histogram's song-title search to filter the chart, including songs with
zero rehearsals; clear the search to show the full catalog again.
Select a song title to open its page. Organizers can manage sources there;
other members see the associated sources and rehearsal count without editing controls.
Associated recordings are grouped by year in expandable sections, initially open.
Google Drive recordings have a link that opens in a new tab. Google Drive
checks the account signed in to the browser and its access to each recording.

## Accounts and roles

The top navigation gives organizers access to **Members**, **Gigs**, and
**Catalog**. For other members, **Gigs** opens their eligible gigs and
**Catalog** provides read-only catalog access. The
**Plan a Gig** link returns all signed-in users to their own gigs.

There is no public registration. A superuser can create accounts under
**Users** at `/admin/`. Once Google sign-in is configured, organizers can
create pending ordinary member accounts under **Members** using the member's
Google account email. Share the one-time activation link privately; it expires
after seven days. The member opens it and signs in with the specified Google
account. New accounts are not organizers or administrators. Organizers can edit
their own and ordinary members' names, usernames, and Google account emails,
and deactivate or reactivate ordinary accounts. Editing an email does not link
a Google account. Deactivation blocks sign-in without changing gig eligibility.
Other privileged accounts are read-only in the member area. See
[member management](docs/member-management.md).

Members sign in at `/accounts/login/`. Existing members can sign in with their
current password and select **Link a Google account** on their home page.
This keeps their existing account and its gig history. Password login remains
available for existing users and administrator recovery. To designate an organizer, a superuser
edits the user in the admin and adds them to the **Organizers** group.
Organizers have normal member access plus the organizer area; this role does
not grant Django admin access. Superusers also have access to the organizer
area.

There is no password reset or email integration yet; a superuser can change an
existing password in the admin. Google sign-in does not grant the site access
to a member's Drive recordings. See [Google sign-in setup](docs/integrations.md#google-sign-in).

Organizers can create a gig, enter an optional venue and date, and select its
eligible members in the organizer area. Inactive accounts are marked in the
selection and cannot sign in. A new gig starts with the current catalog as
candidate songs; organizers can change the selection from the gig page. Search
and sorting cover the whole catalog, and select/deselect all applies to all
search matches across pages. Save to persist changes. New catalog songs are
not automatically added to existing gigs.

Set a voting cutoff and its IANA timezone on the gig page to open voting for
eligible members. The cutoff is interpreted in the selected timezone, including
daylight saving time; ambiguous or nonexistent local times must be changed.
Changing the timezone reinterprets the displayed cutoff time. Eligible
members can open their ballot from the home page, select ratings that save
immediately, search candidates, and review and confirm a rating for all
remaining unvoted songs. Saved cards remain visible unless **Hide saved votes**
is checked. Individual voting requires JavaScript.
After rating every candidate, members can confirm **Lock ballot**. An
organizer can unlock it from voting progress; the cutoff still applies.
Voting closes at the cutoff; extending it into the future reopens voting for
unlocked ballots and hides results again. At the cutoff, eligible members can
view ranked results even if voting is incomplete. Organizers can view each
eligible member's progress without seeing individual ratings. See the
[voting workflow](docs/voting.md).

## Configuration and deployment

For an Amazon Linux Lightsail deployment, see the
[deployment guide](docs/deployment.md).

Settings are supplied through environment variables or the project-root
`.env` file. Environment variables take precedence. Set
`DJANGO_LOAD_DOTENV=false` in the environment to disable `.env` loading, for
example in production.

| Variable | Purpose |
| --- | --- |
| `DJANGO_SECRET_KEY` | Required in every environment; use a long, random, persistent secret. |
| `DJANGO_DEBUG` | `true` for local development; defaults to `false`. |
| `DJANGO_LOAD_DOTENV` | `false` disables loading the project-root `.env` file; defaults to `true`. Set this in the environment, not the file. |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated hostnames. Required when debug is off; defaults to localhost addresses in debug mode. |
| `DATABASE_ENGINE` | `sqlite` (default, for local use), `postgresql`, or `mysql`. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST` | Required when using PostgreSQL. |
| `POSTGRES_PORT` | PostgreSQL port; defaults to `5432`. |
| `MYSQL_DB`, `MYSQL_USER`, `MYSQL_PASSWORD`, `MYSQL_HOST` | Required when using MySQL. The host can be a Unix socket path. |
| `MYSQL_PORT` | MySQL port; defaults to `3306`. |
| `DJANGO_TRUST_PROXY` | Set to `true` only behind a trusted proxy that strips and sets `X-Forwarded-Proto`. |
| `GOOGLE_OAUTH_CLIENT_ID`, `GOOGLE_OAUTH_CLIENT_SECRET` | Optional Google sign-in client credentials; set both together to enable Google sign-in and new member activation. |

For MySQL-compatible production deployments, use MySQL 8.0.16 or later,
preferably a supported MySQL 8.4 LTS release, or MariaDB 11.4.14. Confirm that
the server provides the `utf8mb4_0900_as_ci` and `utf8mb4_0900_bin`
collations. On the server, install the MySQL or MariaDB client development
headers, `pkg-config`, a C compiler and Python development headers, then install
`requirements-production.txt`. The ordinary `requirements.txt` does not install
the database driver, so local SQLite development does not need it. Create the
production database with the case-insensitive, accent-sensitive collation used
by searches:

```sql
CREATE DATABASE plan_a_gig CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_as_ci;
```

Set `DATABASE_ENGINE=mysql` and the `MYSQL_*` variables in the server's
secret/configuration system. Use a dedicated database user and a local Unix
socket or loopback connection; do not expose the database to the public internet.
If the database must be remote, configure and verify encrypted transport before
deployment. Enable strict SQL mode and load the database time-zone tables.
Migrations give Google subjects and Drive IDs their required case-sensitive
collation; do not change those columns to a case-insensitive collation.
Changing settings or running migrations does not transfer existing SQLite or
PostgreSQL data: back up and plan a separate data migration if needed.

PostgreSQL remains available with `DATABASE_ENGINE=postgresql`; configure
transport security as appropriate for the provider (for example via
PostgreSQL's `PGSSLMODE`).
For production, provision HTTPS and set a persistent secret and allowed hosts
in the hosting platform's secret/configuration system.
With debug off, Django requires HTTPS and secure cookies. Configure the reverse
proxy correctly before enabling proxy trust, and arrange for the web server or
hosting platform to serve files collected with `python manage.py collectstatic`.
Automatic discovery workers also run in production, but some hosts terminate
web-app child processes. For reliable processing, run the optional
`python manage.py run_drive_worker` as a separate supervised process using the
same database, configuration, and access to the service-account key.
Run migrations and `python manage.py check --deploy --database default` with production settings
before launch; review its warnings for the chosen hosting environment. Back up
the database and keep credentials out of source control.
The deployment check warns about HSTS subdomains and preloading; these are not
enabled automatically because they affect other hostnames and can be difficult
to reverse. Decide whether to enable them for the actual domain before launch.

## Tests

With the local environment variables set:

```sh
python manage.py test
node --test catalog/js_tests/catalog.test.mjs gigs/js_tests/song_selection.test.mjs
```
