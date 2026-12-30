# Deploying on Lightsail

This guide describes a single Amazon Linux 2023 instance running MariaDB,
Gunicorn, Nginx, and a Let's Encrypt certificate. It assumes a fresh server;
inspect existing services and configuration before using it on a server that
already hosts applications.

The examples use `/srv/plan-a-gig` for the checkout, `ec2-user` for
deployment, `planagig` for the application service, and `app.example.com` for
the public domain. Replace `app.example.com` everywhere with your actual
hostname. If you choose a different checkout path or user, update every
corresponding command and configuration file. Run the commands on the server
over SSH.

## Prerequisites

1. Commit and push the code and migrations to deploy. Configure Git access
   without embedding credentials in the repository URL.
2. Assign a Lightsail static IP and point the hostname's DNS A record to it.
   Allow inbound TCP ports 80 and 443 in the Lightsail firewall. These examples
   listen on IPv4 only: remove any AAAA record unless you also configure and
   test IPv6 listeners and firewall access.
3. Install and start MariaDB. Create a database and a dedicated user as
   described in the [README](../README.md#configuration-and-deployment).
   Keep MariaDB bound to localhost. The examples below use `plan_a_gig` for
   both the database and user, and `/var/lib/mysql/mysql.sock` for the socket.
4. Back up existing data and configuration before modifying an existing
   deployment. Migrations do not copy data from SQLite or another database.

Confirm that DNS returns the static IP:

```sh
getent ahostsv4 app.example.com
```

## Install the application

Install the system packages. MariaDB's development headers are needed to build
the Python database driver.

```sh
sudo -A dnf install -y git python3.11 python3.11-pip python3.11-devel \
  gcc pkgconf-pkg-config mariadb114-devel nginx augeas-libs
```

Create the service account and a checkout directory. These commands assume
neither already exists; do not change ownership of an existing deployment
without checking it first.

```sh
sudo -A useradd --system --user-group --no-create-home --shell /sbin/nologin planagig
sudo -A install -d -o ec2-user -g ec2-user -m 0755 /srv/plan-a-gig
```

Replace `REPOSITORY_URL` with the repository's URL and clone into the empty
directory. Use your normal Git authentication rather than a URL containing
credentials.

```sh
(
  set -e
  umask 022
  git clone REPOSITORY_URL /srv/plan-a-gig
  cd /srv/plan-a-gig
  python3.11 -m venv .venv
  .venv/bin/python -m pip install -r requirements-production.txt
)
```

The checkout and virtual environment must be readable by `planagig`, but
application code should not be writable by that account. The static directory
is the exception: the account needs to populate it, and Nginx needs to read it.

```sh
sudo -A install -d -o planagig -g planagig -m 0755 /srv/plan-a-gig/staticfiles
sudo -A -u planagig test -r /srv/plan-a-gig/config/wsgi.py
sudo -A -u planagig /srv/plan-a-gig/.venv/bin/python \
  -c 'import django, gunicorn, MySQLdb; print("Production dependencies are readable")'
```

## Configure production settings

Create a root-only environment file. This refuses to overwrite an existing
file. Open the empty file with your preferred editor.

```sh
sudo -A install -d -o root -g root -m 0700 /etc/plan-a-gig
sudo -A sh -c 'umask 077; test ! -e /etc/plan-a-gig/production.env || exit 1; : > /etc/plan-a-gig/production.env'
sudo -A vi /etc/plan-a-gig/production.env
```

Enter the following settings, replacing the hostname and both secret
placeholders. Use a long, random, persistent Django secret key and the
database user's password. Use values without newlines or single quotes for
this example. Do not paste secrets into chat, commit them, or put them in
shell commands or logs.

```ini
DJANGO_LOAD_DOTENV=false
DJANGO_DEBUG=false
DJANGO_ALLOWED_HOSTS=app.example.com
DJANGO_SECRET_KEY='REPLACE_WITH_RANDOM_SECRET'
DJANGO_TRUST_PROXY=true
DATABASE_ENGINE=mysql
MYSQL_DB=plan_a_gig
MYSQL_USER=plan_a_gig
MYSQL_PASSWORD='REPLACE_WITH_DATABASE_PASSWORD'
MYSQL_HOST=/var/lib/mysql/mysql.sock
```

Add any required Google settings separately; see
[Integrations](integrations.md). A Drive service-account key, if used, must
be installed separately at the path specified by the application and readable
only by the service account. It is not part of the Git checkout.

Run migrations, collect static files, and check the production settings using
the same account and environment as the service. Review any deployment-check
warnings.

```sh
sudo -A systemd-run --wait --collect --pipe \
  -p User=planagig -p Group=planagig -p WorkingDirectory=/srv/plan-a-gig \
  -p EnvironmentFile=/etc/plan-a-gig/production.env \
  /srv/plan-a-gig/.venv/bin/python manage.py migrate --noinput

sudo -A systemd-run --wait --collect --pipe \
  -p User=planagig -p Group=planagig -p WorkingDirectory=/srv/plan-a-gig \
  -p EnvironmentFile=/etc/plan-a-gig/production.env \
  /srv/plan-a-gig/.venv/bin/python manage.py collectstatic --noinput

sudo -A systemd-run --wait --collect --pipe \
  -p User=planagig -p Group=planagig -p WorkingDirectory=/srv/plan-a-gig \
  -p EnvironmentFile=/etc/plan-a-gig/production.env \
  /srv/plan-a-gig/.venv/bin/python manage.py check --deploy --database default
```

If a new database needs an administrator, run the following interactively and
enter the credentials at the prompts:

```sh
sudo -A systemd-run --wait --collect --pty \
  -p User=planagig -p Group=planagig -p WorkingDirectory=/srv/plan-a-gig \
  -p EnvironmentFile=/etc/plan-a-gig/production.env \
  /srv/plan-a-gig/.venv/bin/python manage.py createsuperuser
```

## Start Gunicorn

Create `/etc/systemd/system/plan-a-gig.service` with a root editor:

```sh
sudo -A vi /etc/systemd/system/plan-a-gig.service
```

```ini
[Unit]
Description=Plan a Gig Django application
After=network.target mariadb.service

[Service]
User=planagig
Group=planagig
WorkingDirectory=/srv/plan-a-gig
EnvironmentFile=/etc/plan-a-gig/production.env
ExecStart=/srv/plan-a-gig/.venv/bin/gunicorn --workers 1 --bind 127.0.0.1:8000 config.wsgi:application
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

One worker is a starting point for a small instance, not a capacity guarantee.
Gunicorn must remain on loopback; Nginx will be the public entry point.

```sh
sudo -A systemctl daemon-reload
sudo -A systemctl enable --now plan-a-gig
sudo -A systemctl status plan-a-gig --no-pager
sudo -A journalctl -u plan-a-gig -n 50 --no-pager
```

Do not continue until the service is active. The optional persistent Drive
worker needs a separate supervised service with the same account, environment,
database, and credential access; see [Integrations](integrations.md).

## Configure Nginx and obtain a certificate

The following configuration creates one named virtual host. If Nginx already
serves this hostname, resolve the conflict first. Confirm that
`/etc/nginx/nginx.conf` includes `/etc/nginx/conf.d/*.conf` inside its `http`
block; the standard Amazon Linux package does.

First install Certbot in its own virtual environment, following the
[AWS installation guidance](https://repost.aws/knowledge-center/lightsail-install-certbot-package).
This assumes `/opt/certbot` does not already contain another installation.

```sh
sudo -A python3.11 -m venv /opt/certbot
sudo -A /opt/certbot/bin/python -m pip install --upgrade pip certbot
sudo -A install -d -m 0755 /var/www/letsencrypt
```

Create `/etc/nginx/conf.d/plan-a-gig.conf`. Initially it serves only
certificate challenges; it does not expose Django over HTTP.

```sh
sudo -A vi /etc/nginx/conf.d/plan-a-gig.conf
```

```nginx
server {
    listen 80;
    server_name app.example.com;

    location ^~ /.well-known/acme-challenge/ {
        root /var/www/letsencrypt;
        try_files $uri =404;
    }

    location / {
        return 503;
    }
}
```

Check and start Nginx:

```sh
sudo -A nginx -t
sudo -A systemctl enable --now nginx
sudo -A systemctl status nginx --no-pager
```

With DNS pointing to this server and port 80 reachable from the internet,
request the certificate. Follow Certbot's email and terms prompts.

```sh
sudo -A /opt/certbot/bin/certbot certonly --webroot \
  -w /var/www/letsencrypt --cert-name app.example.com -d app.example.com
```

Do not continue until Certbot succeeds. Replace the Nginx file with the
following configuration, substituting the hostname in **all** locations,
including the certificate paths:

```nginx
log_format plan_a_gig_safe '$remote_addr [$time_local] "$request_method $uri $server_protocol" '
                           '$status $body_bytes_sent upstream=$upstream_status';

server {
    listen 80;
    server_name app.example.com;
    access_log /var/log/nginx/plan-a-gig-access.log plan_a_gig_safe;

    location ^~ /.well-known/acme-challenge/ {
        root /var/www/letsencrypt;
        try_files $uri =404;
    }

    location / {
        return 301 https://app.example.com$request_uri;
    }
}

server {
    listen 443 ssl;
    server_name app.example.com;
    ssl_certificate /etc/letsencrypt/live/app.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/app.example.com/privkey.pem;
    access_log /var/log/nginx/plan-a-gig-access.log plan_a_gig_safe;

    location /static/ {
        alias /srv/plan-a-gig/staticfiles/;
    }

    location = /accounts/google/callback/ {
        error_log /dev/null crit;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_pass http://127.0.0.1:8000;
    }

    location / {
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_pass http://127.0.0.1:8000;
    }
}
```

Create `/etc/nginx/conf.d/plan-a-gig-mjs.conf` with a root editor so browsers
receive the correct MIME type for JavaScript modules. If a MIME configuration
already defines `mjs`, update it instead of adding a duplicate mapping.

```nginx
types {
    application/javascript mjs;
}
```

Nginx overwrites `X-Forwarded-Proto` rather than trusting a client-supplied
value; this is required for `DJANGO_TRUST_PROXY=true`. The access-log format
omits query strings, which can contain OAuth authorization codes. Detailed
Nginx error logging is disabled for the callback location for the same reason;
its HTTP status remains in the sanitized access log. Restrict log access and
avoid enabling verbose OAuth or query-string logging elsewhere.

Validate the new configuration before reloading:

```sh
sudo -A nginx -t
sudo -A systemctl reload nginx
```

If validation fails, correct the configuration before reloading. The existing
running configuration remains in effect.

## Automate certificate renewal

The webroot challenge remains available on port 80 after the HTTPS switch.
Create a systemd service and timer so Certbot checks twice daily and reloads
Nginx after a successful renewal.

```sh
sudo -A vi /etc/systemd/system/plan-a-gig-cert-renew.service
```

```ini
[Unit]
Description=Renew Plan a Gig TLS certificate

[Service]
Type=oneshot
ExecStart=/opt/certbot/bin/certbot renew --quiet --deploy-hook "/usr/bin/systemctl reload nginx"
```

```sh
sudo -A vi /etc/systemd/system/plan-a-gig-cert-renew.timer
```

```ini
[Unit]
Description=Check Plan a Gig TLS certificate renewal

[Timer]
OnCalendar=*-*-* 03,15:00:00
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
```

```sh
sudo -A systemctl daemon-reload
sudo -A systemctl enable --now plan-a-gig-cert-renew.timer
sudo -A systemctl list-timers plan-a-gig-cert-renew.timer --no-pager
sudo -A /opt/certbot/bin/certbot renew --dry-run
```

The dry run verifies the renewal challenge, not the deploy hook. Verify Nginx
reload separately with `sudo -A nginx -t` followed by
`sudo -A systemctl reload nginx`. Monitor the timer, renewal logs, and
certificate expiry; investigate failures in
`journalctl -u plan-a-gig-cert-renew`.

## Verify and maintain

Replace the example hostname and test the public site:

```sh
curl -I http://app.example.com/
curl -I https://app.example.com/
curl --fail -I https://app.example.com/static/catalog/catalog.css
curl --fail -I https://app.example.com/static/catalog/catalog.mjs
```

Confirm HTTP redirects to HTTPS, the certificate is valid, static files load,
the `.mjs` response has `Content-Type: application/javascript`, and sign-in
and the intended workflows work. Keep debug mode off. Check
Gunicorn and Nginx status and logs if a request fails. SELinux is permissive
on the server used for this guide; if enforcing is enabled, configure
appropriate file labels and Nginx proxy permissions rather than disabling it.

Back up the database and test restoration before updates. Deploy a verified
code version, install its dependencies, run its migrations and `collectstatic`
with the production environment, and restart Gunicorn. Plan downtime or an
atomic release process rather than changing a checkout while it is serving
requests.

## Transfer a curated catalog into an empty deployment

The `export_catalog_transfer` and `import_catalog_transfer` commands transfer
the catalog, import batches (including drafts and deferred groups), their
discovery snapshots, and review events. They preserve record IDs and map the
discovery and batch owner to an existing active destination organizer. User
accounts are not transferred; historical approval and event actors are cleared,
so individual attribution is lost. Discovery snapshots include private Drive
metadata, but no audio files or credentials. All source batches must have one
owner, and each batch and its discovery must have the same owner.

This is a one-time transfer, not a merge or sync. The destination catalog,
discovery jobs, import history, and gigs must be empty; the existing catalog
lock and organizer account are retained. The source and destination must have
matching applied catalog and drive migrations. The import is transactional and
rejects an incomplete or altered transfer. Do not retry after success: the
nonempty-destination check will reject it.

1. Deploy the same reviewed application version on both sides and apply its
   migrations. Confirm the source database is the curated development database,
   and confirm the destination and organizer username separately. Stop all
   application and worker processes and other writers on **both** databases
   for the transfer, including scheduled jobs. Keep production unavailable
   until verification completes.
2. Back up the destination database and verify that the backup can be restored.
   Also back up the source. Store backups and the export as private data outside
   the repository; restrict access and do not put their contents in logs.
3. On the source, using its normal database environment, create a **new** file
   in an existing private directory. The command refuses to overwrite a file and
   creates it with owner-only permissions:

   ```sh
   python manage.py export_catalog_transfer /private/path/catalog-transfer.jsonl
   ```

4. Transfer the file over authenticated SSH to a private location on the
   server. Make it readable by `planagig` only, without exposing it through the
   web server. The following import assumes it is at the indicated path; choose
   an existing private directory and a new filename:

   ```sh
   sudo -A systemd-run --wait --collect --pipe \
     -p User=planagig -p Group=planagig -p WorkingDirectory=/srv/plan-a-gig \
     -p EnvironmentFile=/etc/plan-a-gig/production.env \
     /srv/plan-a-gig/.venv/bin/python manage.py import_catalog_transfer \
     /private/path/catalog-transfer.jsonl --organizer pjanata
   ```

5. Before reopening production, compare the counts printed by both commands,
   inspect representative songs, sources, rehearsal counts, and
   deferred groups, and verify that the organizer can continue deferred review.
   Verify later rediscovery in a safe staging environment. On failure, leave
   production stopped and investigate; restore the tested backup if needed.
   Restart the application and workers only after verification, then remove the
   temporary export copies according to the host's data-retention policy.
