# Integrations

## Google Drive

Read-only discovery inventories rehearsal folders and their direct files under
a top-level Google Drive folder. Organizers can review and import discovered
tracks into the song catalog.

### Choose the credential

A **standard API key** identifies a Google Cloud project but does not grant
access to private Drive files. For a private rehearsal folder, use a service
account that the folder owner explicitly shares the folder with, or implement
OAuth consent for a Google user. The service-account approach below is suitable
for one folder managed by the band; it does not require making files public.

### Set up private-folder access

1. In the [Google Cloud console](https://console.cloud.google.com/), create or
   select a project. Enable the
   [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com)
   for that project. You need permission to manage the project and its APIs.
2. Open **IAM & Admin > Service Accounts**, select the project, and choose
   **Create service account**. Give it a descriptive name and finish creation.
   Note its email address. Project IAM roles do not by themselves grant access
   to Drive files; no project-wide role or domain-wide delegation is needed just
   to read a shared folder.
3. In Google Drive, open the top-level rehearsal folder, choose **Share**, and
   add the service account email as a **Viewer**. If available, uncheck
   **Notify people**; service accounts do not have an inbox. Ensure the intended
   rehearsal folders and tracks are accessible through that share. Shared
   drives and organizational sharing policies may require administrator help.
4. For a server running on Google Cloud, prefer attaching the service account
   to the server and using
   [Application Default Credentials](https://cloud.google.com/docs/authentication/application-default-credentials)
   rather than downloading a long-lived key. For other hosting, consider
   [Workload Identity Federation](https://cloud.google.com/iam/docs/workload-identity-federation).
5. If a downloadable key is necessary, open the service account, select
   **Keys > Add key > Create new key > JSON**. For local development, store
   the downloaded file as
   `config/local/plan-a-gig-google-service-account.json`. This directory is
   gitignored; limit access to the file and directory to the account running
   the application. Organization policy may prohibit key creation; ask the
   administrator rather than changing the policy casually.
   This JSON private key is a **service-account key**, not a standard API key.
   Do not commit it, paste it into chat, or expose it to browsers. Restrict
   access to the server, rotate it when needed, and revoke it if compromised.
6. The settings specify this local file path, and the credential loader reads
   it only when requested; ordinary startup does not need the file. The loader
   requests the read-only metadata scope
   `https://www.googleapis.com/auth/drive.metadata.readonly`; it is classified
   by Google as restricted. A future audio-preview feature would require
   reviewing content access and its scope separately. Keyless production
   authentication has not yet been implemented.

### Discover rehearsal metadata

After completing setup, installing dependencies, and running migrations as
described in the [README](../README.md), sign in as an organizer and open
**Catalog > Discover Google Drive folders**. Submit the top-level folder's
Google Drive URL. The application starts a short-lived worker automatically
after the job is saved. The status page refreshes until discovery finishes.

If a worker cannot start or stops unexpectedly, the job reports an error; check
the server logs and start a new discovery. If the web process stops monitoring
the worker, revisiting a pending job or a job with an expired lease can trigger
another worker. The lease expires after five minutes. Multiple workers safely
coordinate through the database.

An optional persistent worker can also be started with
`python manage.py run_drive_worker`; it must use the same database and
configuration as the web server. Some production hosts terminate child
processes, so use a separately supervised persistent worker there for reliable
recovery.

Each organizer can see only their own discovery runs, which are saved in the
database until their account is deleted. Treat database backups as containing
private Drive metadata. Only Google Drive is currently supported.

For command-line use, you can instead run:

```sh
python manage.py discover_drive "$GOOGLE_DRIVE_ROOT_FOLDER_ID"
```

Set `GOOGLE_DRIVE_ROOT_FOLDER_ID` in the shell to the folder ID, the portion
following `/folders/` in a typical Drive folder URL. The command uses the
local service account and only reads metadata. It emits JSON to standard
output; redirect it to a protected location outside the repository if needed.
The output contains private folder and file names and IDs, so do not commit it.
The command runs synchronously and does not create a website discovery job.

Only direct child folders named exactly four ASCII digits are treated as years.
Each direct subfolder of a year is reported as a session, together with its
direct files and nested folders. The command does not descend into nested
folders, normalize titles, download audio, import songs, or modify Drive.
It preserves every session folder separately, including multiple folders with
the same date.

Session names are interpreted as `YYYY-MM-DD`, `MM-DD-YYYY`, `MM-DD-YY`, or
compact `MMDDYYYY`, optionally followed by descriptive text. Seven-digit
compact dates are accepted only when one month/day interpretation is valid.
Two-digit years use the parent year folder's century. Unrecognized, invalid,
or ambiguous names are retained with a null date and a `date_issue`; dates
whose year differs from their parent folder are also flagged. Review these
cases before using the inventory. No fuzzy song matching or title cleanup is
performed.

### Standard API key (public data only)

If access to publicly available Drive data is needed separately, enable the
Drive API as above, then open **APIs & Services > Credentials > Create
credentials > API key**. Edit the key to restrict it to the Google Drive API
and, where supported, the server's outbound IP addresses. Store it securely
outside source control. This key is not a substitute for authorization to a
private folder; do not make rehearsal recordings public merely to use it.

### References

- [Create Google Workspace credentials](https://developers.google.com/workspace/guides/create-credentials)
- [Choose Google Drive API scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
- [Manage API keys](https://cloud.google.com/docs/authentication/api-keys)

## Google sign-in

Google sign-in identifies members to the website; it does not authorize the
website to read their Drive content. Drive discovery continues to use the
separate service-account credential described above.

1. In Google Cloud, configure the OAuth consent screen and audience for the
   band. Create a **Web application** OAuth client and add the exact callback
   URL, for example `http://localhost:8000/accounts/google/callback/` for
   local development and `https://your-site.example/accounts/google/callback/`
   for production. Register the actual origin and callback used; use HTTPS in
   production.
2. Set `GOOGLE_OAUTH_CLIENT_ID` and `GOOGLE_OAUTH_CLIENT_SECRET` in the
   environment or private project-root `.env`. Set both or neither. They are
   distinct from the service-account key and must not be committed or shared.
   Restart the application after changing them and run migrations.
3. Configure the production host and trusted proxy correctly so Django
   generates the registered HTTPS callback and activation URLs. Keep debug
   mode off publicly. Do not log OAuth callback query strings, activation
   codes, session values, credentials, or tokens; avoid verbose OAuth-library
   logging. Protect database backups and session storage.
4. Organizers create pending members and privately share one-time activation
   links as described in [member management](member-management.md). Existing
   members sign in with their existing password before linking a Google
   account. The application requests only `openid` and `email` for sign-in;
   it does not retain Google API access or refresh tokens.

Newly configured apps may have Google audience, verification, or Workspace
administrator restrictions. Ensure each member uses the same Google account
registered by the organizer. If a Google account is lost or must change,
contact an administrator; do not create a replacement member automatically.
Keep an administrator recovery login available during migration.

See [Google OpenID Connect](https://developers.google.com/identity/openid-connect/openid-connect)
and [Google OAuth audience settings](https://support.google.com/cloud/answer/15549945).
