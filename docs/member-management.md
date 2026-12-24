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

Privileged accounts are visible but read-only in the member area. This
includes organizers, staff, superusers, and accounts with any group or
individual permission. Ask a superuser to manage these accounts in Django
admin.

## Create or edit an account

Before creating an account, search for the person to avoid duplicates. Choose
**Create member**, enter the username, optional first and last names, and the
password twice, then select **Create member**. Correct any displayed errors.
Share the username and initial password with the member securely. New accounts
have no organizer or administrator privileges. To make the member eligible for
a gig, select them separately on that gig's page.

To edit an ordinary account, open it from **Members**, update the username or
name fields, and select **Save changes**. The page confirms a successful save
or displays validation errors. **Cancel** returns to the directory without
saving.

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
reset. Ask a superuser to change a password in Django admin. Existing passwords
cannot be displayed. See [accounts and roles](../README.md#accounts-and-roles)
for the current setup.
