# Song import strategy

## Goal and scope

Turn a completed, organizer-owned discovery into a reusable song catalog and
track-source records without losing the original Drive metadata or rehearsal
order. Discovery remains read-only; a separate organizer-reviewed import
creates and reconciles catalog records.

Start with Google Drive, but keep song identity separate from provider-specific
sources so charts or recordings from other providers can be added later. Do
not download audio or change files in Drive.

## What the inventory shows

The inspected discovery snapshot contains 4,873 direct files: 980 in sessions
dated before 2018-02-08, 3,848 in later sessions, and 45 in sessions with
uncertain or conflicting dates. These are snapshot counts, not permanent
totals. The later names are generally better candidates for canonical titles,
but the cutoff is not a guarantee: `01nowyouregone.mp3` on 2018-02-08 is
still compact and abbreviated.

Other observed cases affect the design:

- `freinddevil.mp3` may correspond to a later `Friend of the Devil` recording;
  that is a candidate for review, not a proven match.
- Leading track numbers may be attached directly to the title. Some files have
  no leading number, and different files in one session can share a number.
  `121liveforever.mp3` illustrates a prefix that needs review rather than
  an assumed split.
- `boxofrain1.mp3` has a trailing digit that could describe a take; do not
  remove such digits without confirmation.
- Some files appear to contain medleys, such as a title containing `->`, while
  some sessions have multiple source folders or uncertain dates.

## Data to retain

- **Song:** stable identity and organizer-approved canonical display title.
  Keep identity independent of its title so later corrections do not break
  future gig votes.
- **Song alias:** an approved alternate title linked to a song, with its
  normalization, provenance, and review decision. Permit collisions to be
  flagged rather than forcing an alias to identify exactly one song.
- **Rehearsal and source folder:** retain the provider, folder ID and name,
  parent year, inferred date, date issue, and links between source folders and
  a logical rehearsal. Identify possible folder matches, for example by
  inferred date, but do not merge them automatically; how to resolve them is
  deferred.
- **Track source:** retain provider and stable source file ID, original
  filename, MIME type, parent folder, raw leading number and parsed order when
  known. Store unknown or conflicting order as such, rather than inventing it.
  Preserve distinct source files even when their names are identical.
- **Song–track association:** connect a track to one or more songs. For a
  confirmed medley, preserve the order of its song associations when known;
  keep the track's position in the rehearsal separate from that order.
- **Import and review records:** retain the discovery snapshot used, proposed
  matches, reasons and scores, decisions, and enough history to correct a
  mistaken association without silently rewriting other records.

The result tie-breaker should count distinct logical rehearsals per song, not
files or takes. Do not silently combine folders solely because their dates
match; flag unresolved rehearsal identity so frequency is not presented as
definitive until reviewed.

## Import workflow

1. **Stage a completed discovery.** An organizer selects their completed
   discovery. Validate its ownership and status on the server. Stage direct
   audio files with their source IDs, folders, and date issues. Flag non-audio
   files and nested folders in discovery, with enough source context to
   locate and resolve them in Google Drive. Ignore non-audio files during song
   import. Do not import from an incomplete or failed discovery.
2. **Parse without destroying evidence.** Retain each original filename.
   Extract the leading number as rehearsal order when its boundary is
   unambiguous, preserving the raw prefix and allowing missing, repeated, or
   nonconsecutive values. Flag uncertain splits. Remove a recognized file
   extension for title comparison, not from the source record. Preserve
   trailing digits, punctuation, and numbers inside titles until reviewed.
3. **Build a curated reference set first.** Group later, more descriptive
   titles as proposals for canonical songs; prioritize clear titles rather
   than assuming every title after 2018-02-08 is well formed. Organizers
   approve or edit canonical titles and resolve duplicates and titles shared
   by different songs. Reuse an existing canonical identity rather than
   creating a second song when a later import provides a better spelling.
4. **Match against approved songs and aliases.** Automatically reuse only an
   unambiguous, previously approved exact alias. Normalize for comparison
   using Unicode normalization, case, and spacing; retain the originals.
   Treat collisions, contradictory context, and uncertain normalization as
   review items, not automatic matches. Record why each automatic association
   was made.
5. **Propose fuzzy matches for review.** For remaining names, compare against
   the approved reference set using word and compact-string evidence: token
   and substring coverage, likely abbreviations, and limited typo tolerance.
   Rank candidates using distinctive words more heavily than common ones.
   Show the original filename, session, candidate titles, and reasons for the
   suggestions. Avoid treating a shared short substring as proof of identity.
   Group repeated unresolved names to reduce review work, while allowing
   different decisions when the same shorthand is used in different contexts.
6. **Resolve exceptions.** Let the organizer choose an existing song, create
   a new canonical song, defer a track, or reject suggestions. Review apparent
   medleys individually: choose the appropriate song associations and their
   order instead of automatically splitting every arrow, slash, or hyphen.
   Review ambiguous session dates and repeated track numbers; identify
   possible duplicate rehearsal folders for later resolution. A deferred item
   remains visible for later group review, is not newly imported, and must not
   silently become a voting candidate. Previously imported orphan records are
   retained, and explicitly attached or detached sources are not overwritten.
7. **Commit and reconcile.** Show a preview of new songs, links, unresolved
   items, and changes before confirmation. Upsert tracks by provider and
   stable file ID, not filename; rerunning the same discovery must not create
   duplicates or erase organizer decisions, including an explicit detachment.
   Preserve renamed or moved sources and flag sources missing from a later
   snapshot for review rather than deleting them. Use transactional commits
   so failures do not leave a partially applied batch; surface errors and
   allow safe retry.

## Catalog correction interfaces

- Provide an organizer view of a canonical song and all its associated sources,
  including their original names, rehearsals, and order. Allow the organizer
  to rename the canonical song without changing its identity or existing
  future gig votes.
- Allow the organizer to detach an individual source from that song without
  deleting the source or its other song associations. Preserve the decision
  so a later import does not automatically undo it.
- Allow an organizer to permanently delete a song after confirmation only if it
  has no associated recordings and no gig or vote references. Delete its
  aliases, retain the review history, and reset draft import groups referencing
  it for review. Recordings and applied import history are not deleted.
- In the canonical song view, show associated sources in a checkbox table,
  followed by unattached candidates with match scores and reasons. Organizers
  can explicitly select multiple candidates to attach, or multiple associated
  sources to remove. The **Only show unattached candidates** filter hides
  associated rows and stays selected after an action.
- The song catalog marks songs with unattached candidate counts and links
  directly to their candidates-only view. Counts include only displayed match
  scores above 70%; the song view also shows weaker suggestions. Both use the
  same matching, deduplication, and organizer visibility rules.
  The catalog table loads its full data once. Case-insensitive title search,
  sorting, and pagination operate in the browser, retaining their state in the
  URL without navigating back to Django.
  Click the **Sources** column header to toggle most/fewest sources first;
  sorting applies across the catalog and persists with search and pagination.
  Candidate counts are fetched separately once per page load, never on sort,
  search, or page changes. Failed requests display an explicit retry option.
- Candidates include orphan sources and the organizer's own deferred discovery
  tracks, deduplicated by provider and file ID. An explicit bulk attachment
  imports only the selected deferred tracks, not their whole group. Apparent
  medleys stay in individual review. Suggestions alone never create links.
  Bulk actions revalidate selections and apply transactionally; stale or mixed
  selections are rejected without partially changing the catalog.
- Provide a separate view of orphan sources: tracks with no remaining song
  associations. From there, an organizer can attach a source to an existing
  canonical song or create a new canonical song for it.
- The organizer is responsible for preventing vote conflicts when curating
  new eligible song lists. No automatic vote-transfer policy is specified
  for merging songs or splitting associations.

## Rehearsal frequency

The organizer catalog links to a separate logged-in member page with a stacked
bar chart of all canonical songs by distinct logical rehearsals, broken down by
the logical rehearsal's year. Hovering or focusing a year segment shows the
song, year, yearly count, and total. Unknown dates have a separate category.
The chart's case-insensitive title search filters the full catalog in the browser,
including songs with zero rehearsals, and can be cleared to show all songs.
Song titles link to the organizer's management page or a member-safe,
read-only song page.
Multiple takes and source folders attached to the same logical rehearsal
count once per song. Unresolved duplicate rehearsals remain separate, so the
chart is marked provisional. Retained missing sources contribute historical
rehearsals. The member page contains only canonical titles and aggregate
counts, not organizer-only discovery metadata or candidate lists. It does
not display gig voting outcomes.

## Validation before rollout

- Build a representative, organizer-reviewed sample from both sides of the
  cutoff, including repeated aliases, typos, short ambiguous names, medleys,
  date issues, missing or repeated track numbers, and same-named files.
- Measure fuzzy candidate recall at the displayed ranks and review workload
  against that sample. Fuzzy suggestions are **never auto-accepted** in the
  initial implementation; an automatic fuzzy threshold would require a
  separate reviewed decision and measured precision.
- Test ordering extraction, approved exact-alias reuse, collision handling,
  medley review, and that uncertain items remain unresolved. Verify each
  rehearsal counts at most once per song even with multiple takes or sources.
- Test authorization, interrupted imports, concurrent submissions, repeated
  imports, source renames or moves, missing files, and corrections to prior
  decisions. Do not expose private Drive metadata to unauthorized users.
- Test canonical renaming and source detachment, orphan identification and
  reassignment, medleys with remaining associations, and preservation of
  explicit detachments on reimport.
- Verify that discovery flags non-audio files and nested folders, and that
  song import ignores non-audio files.

## Decisions before implementation

- How should possible multiple-folder matches be resolved when dates are
  absent or conflict? Defer this decision for now.
