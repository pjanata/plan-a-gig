# Organizer member management

Organizers can open **Members**, **Gigs**, and **Catalog** from the top
navigation on any page. Members covers site accounts and access; Gigs covers
gig details, eligible members, candidates, and voting; Catalog provides song
and source management and Drive discovery. All members can open **Catalog** to browse songs, sources, and
orphans read-only. Select **Plan a Gig** to return to
your own eligible gigs.

An account can exist without being eligible for any gig, and an organizer is
not automatically eligible for a gig. Creating, editing, deactivating, or
reactivating an account does not change gig eligibility.

## Find a member

1. Sign in and choose **Members** from the top navigation.
2. Search by username or name, and optionally filter by active or inactive
   status. Choose **Clear** to see all accounts again.
3. Select a username to see the account details, status, role, and eligible
   gigs. Each gig link leads to its gig management page, where eligibility
   can be changed separately.

Organizers can edit their own member details. Other privileged accounts are
visible but read-only here, including other organizers, staff, superusers,
and accounts with any group or individual permission. Ask a superuser to
manage those accounts in Django admin.

## Create or edit an account

Before creating an account, search for the person to avoid duplicates. With
Google sign-in configured, choose **Create member** and enter a username,
optional first and last names, and the email for the member's Google account.
Correct any displayed errors. The new account is pending and cannot sign in.
Share the displayed activation link privately with the intended member; it
expires after seven days and works once. The link is displayed only once.

The member opens the link, confirms their Google account email, and chooses
**Continue with Google**. They must select the Google account whose email
matches the organizer's entry. The member is signed in after activation.
If the link expires or is lost, open their member page and choose **Create new
activation link**; this invalidates the previous link. Do not send the link
through a public channel. New accounts have no organizer or administrator
privileges. To make the member eligible for a gig, select them separately on
that gig's page.

To correct a pending member's email, open their member page, edit **Google
account email**, and save. This invalidates the old activation link and
displays a new one to share privately.

For an existing member, open their member page and enter their Google account
email under **Google account email**, then select **Save changes**. This only
prefills the linking form; it does not verify or link the Google account.
The member must sign in with their current password, select **Link a Google
account** from the home page, and follow the Google sign-in flow.
This links the existing account rather than creating a new one; gigs and votes
are preserved. An already linked Google account cannot be linked to another
member. The member page shows the email of the linked Google identity
separately. Changing the saved email does not change that identity. If a
Google account must be changed, a superuser can delete its
link under **Google identities** in Django admin. If the member has no site
password, the superuser must first set one in admin and share it securely;
the member can then sign in and link the replacement account. Removing a link
does not end existing website sessions.

To edit an ordinary account or your own organizer account, open it from
**Members**, update the username, name, or Google account email, and select
**Save changes**. The page confirms a successful save or displays validation
errors. **Cancel** returns to the directory without saving. Role and account
status changes for privileged accounts remain in Django admin.

## Deactivate or reactivate an account

Open an ordinary account and choose **Deactivate**. Review the consequences
and confirm, or cancel to leave the account unchanged. An inactive account
cannot sign in or use an existing session while inactive. Choose **Reactivate**
on its account page to allow sign-in again.

Deactivation does not remove a member from a gig or change their votes or
ballot locks. The account page lists eligible gigs and warns when an inactive
account remains eligible: the member cannot vote while inactive, so voting
may remain incomplete. To change eligibility, open the relevant gig and make
that separate decision there. Votes are retained when a member is removed
from eligibility and count again if the member is re-added. See the
[gig voting workflow](voting.md) for details.

## Roles and password recovery

Organizers can use the member area but do not gain Django admin access.
Superusers also have organizer access. A superuser assigns organizer status
through the **Organizers** group in Django admin and manages privileged
accounts there.

There is no public registration, email integration, or self-service password
reset. Existing password login remains available; ask a superuser to change a
password in Django admin. New Google accounts have no site password. Google
sign-in alone does not grant the application access to Drive files. See
[Google sign-in setup](integrations.md#google-sign-in) and
[accounts and roles](../README.md#accounts-and-roles).
