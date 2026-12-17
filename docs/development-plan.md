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
2. The organizer creates a gig, selects its eligible members and candidate
   songs, and sets a voting cutoff date and time. The organizer manages the
   candidate song list; eligible members can be added after voting starts.
3. Members sign in and rate each candidate:
   - 0: "I'll walk off the stage"
   - 1: "would rather not"
   - 2: "take it or leave it"
   - 3: "let's play it"
   - 4: "I'll play it alone if I have to"

   Members can update their votes until the cutoff. Eligible organizers vote
   under the same rules as other eligible members.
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
     songs, cutoff, and one vote per member/song/gig.
   - Provide organizer screens to configure a gig and member screens to
     vote and see their completion status. Allow organizers to extend a
     deadline and enforce the current cutoff on the server.
   - Recalculate voting completion when the eligible member or song list
     changes, so newly required votes are reflected in results access.
4. **Results**
   - Enforce the results-access conditions on the server, not just in the UI.
   - Show a ranked table with each song's aggregate score and vote count.
     Treat 0 as a numeric vote and mark songs receiving one or more zeros with
     a special symbol.
   - Break score ties in favor of the song played in more Google Drive
     rehearsals. Count each rehearsal once per song, even if it has multiple
     takes in that rehearsal.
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

- How should the primary aggregate score be calculated, and how should a
  tie remaining after the rehearsal-frequency comparison be ordered?
- What should happen to existing votes when a candidate song or eligible
  member is removed, and when can those removals occur?
- What Drive folder layout and filename conventions should the import support,
  based on discovery of the provided folder?
