# Integrations

## Google Drive

The initial integration will discover rehearsal folders and track titles under
a top-level Google Drive folder. It has not been implemented yet.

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
   **Keys > Add key > Create new key > JSON**, and save the downloaded file
   securely outside the repository. Organization policy may prohibit key
   creation; ask the administrator rather than changing the policy casually.
   This JSON private key is a **service-account key**, not a standard API key.
   Do not commit it, paste it into chat, or expose it to browsers. Restrict
   access to the server, rotate it when needed, and revoke it if compromised.
6. When the integration is implemented, configure it to authenticate on the
   server using the chosen credentials. For title discovery, request the
   read-only metadata scope
   `https://www.googleapis.com/auth/drive.metadata.readonly`; it is classified
   by Google as restricted. A future audio-preview feature would require
   reviewing content access and its scope separately.

Once ready, provide the top-level folder link or ID for discovery, **not** the
credential. The folder ID is the portion following `/folders/` in a typical
Drive folder URL. Sharing the folder and providing its ID do not themselves
make the current project capable of accessing it: authentication and discovery
still need to be implemented or performed with an appropriately authenticated
tool.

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
