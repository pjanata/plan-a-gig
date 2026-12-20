# Development plan

## Goal

Build a Django website where band members vote on songs for upcoming gigs.
Each gig can have a different configuration of eligible members and candidate
songs. Song candidates initially come from track titles in rehearsal-date
folders on Google Drive. Eligible members can view ranked results after the
voting conditions are met.

## Core workflow

1. An organizer connects the band's Google Drive folder and imports track
   titles from rehearsal-date folders into a master song list.
2. The organizer creates a gig, selects its eligible members, and sets a
   voting cutoff date and time. The full catalog is the starting candidate
   list when the gig is created; the organizer manages that list, and must
   explicitly add songs imported later. Eligible members can be added after
   voting starts.
3. Members sign in and rate each candidate:
   - 0: "strongly against"
   - 1: "would rather not"
   - 2: "neutral"
   - 3: "let's play it"
   - 4: "strongly for"

   Members can track their progress, apply a chosen rating to all remaining
   unvoted candidates, and update their votes until the cutoff or until they
   lock their ballot. Organizers can unlock a ballot. Eligible organizers vote
   under the same rules as other eligible members. Organizers can see who has
   voted.
4. Once the cutoff has passed and every eligible member has voted on every
   candidate, members can view a rank-ordered results table. Results remain
   hidden if voting finishes early. If voting is incomplete at the cutoff,
   an organizer can extend the deadline.

## Development phases

1. **Foundation and access**
   - Set up Django, a database, configuration, and deployment environments.
   - Use Bootstrap CSS for the member-facing interface.
   - Provide member login and an organizer role. Restrict gig data and
     organizer actions to authorized users.
   - The initial foundation provides login and organizer access; per-gig
     authorization follows with the gig features. See [setup](../README.md).
2. **Google Drive import**
   - Discover rehearsal folders and track naming conventions before settling
     import rules. Organizers can run a background read-only inventory in the
     website; song import and deduplication remain to be built.
   - Connect to Drive with the minimum required read permissions; keep
     credentials out of source control. See [integration setup](integrations.md).
   - Model songs separately from track sources: a song can have multiple
     sources, each retaining its source type, identity, and rehearsal folder
     where applicable. This supports tracking appearances across sessions and
     leaves room for future sources.
   - Import and deduplicate song titles across rehearsals while retaining each
     track source. Let organizers review ambiguous matches and rerun imports
     without creating duplicates. Report access and import errors.
     See the [song import strategy](song-import-strategy.md).
3. **Gigs and voting**
   - Model multiple gigs, each with its own eligible members, candidate
     songs, cutoff, and one vote per member/song/gig. Gig details, eligible
     member assignment, candidate selection, timezone-aware cutoff, and voting
     are implemented.
   - Provide organizer screens to configure a gig and member screens to
     vote and see their progress. Allow organizers to extend a deadline and
     enforce the current cutoff on the server.
   - Recalculate voting completion when the eligible member or song list
     changes, so newly required votes are reflected in future results access.
   - See the proposed [voting workflow](voting.md) for reducing member effort
     without treating an unvoted song as a zero.
4. **Results**
   - Enforce the results-access conditions on the server, not just in the UI.
   - Show a ranked table with each song's average score and vote count, using
     votes from current eligible members. Ignore removed members' votes and
     exclude removed candidates; use retained votes again if the member or
     candidate is re-added. Treat 0 as a numeric vote and mark songs receiving
     one or more zeros with a special symbol.
   - Break score ties in favor of the song played in more Google Drive
     rehearsals. Count each rehearsal once per song, even if it has multiple
     takes in that rehearsal. Order any remaining ties randomly.
5. **Verification and launch**
   - Test authentication and permissions, Drive imports and deduplication,
     multiple gig configurations, vote updates, cutoff boundaries and
     extensions, changes to eligibility, organizer voting, incomplete voting,
     zero-vote markers, and results visibility and ordering, including
     multiple takes in a rehearsal.
   - Document setup, Drive authorization, backups, and the organizer workflow;
     deploy and try a small pilot with the band.

## Future features

- Song previews.
- Additional song sources, such as charts in Dropbox folders.

## Decisions to make

- When can candidate songs or eligible members be removed?
- What Drive folder layout and filename conventions should the import support,
  based on discovery of the provided folder?
