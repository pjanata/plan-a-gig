# Gig voting: proposed workflow

The member ballot, organizer progress screen, and ranked results are
implemented. This builds on the
[development plan](development-plan.md): organizers choose each gig's eligible
members; the full catalog is the starting candidate list; members rate
candidates from 0 to 4.

## Recommendation

Distinguish **unvoted** from every numeric rating. Let a member explicitly
choose any rating from 0 to 4 and apply it to all remaining unvoted candidates,
after showing the number affected and asking for confirmation. The action
must never overwrite ratings the member has already chosen.

Each bulk-applied rating is a real vote, not an abstention. In particular,
**0: "strongly against"** is a negative vote and results specially mark songs
with zeros; **2: "neutral"** is still a numeric vote that affects the ranking.
Do not silently assign either value to untouched songs. The confirmation should
explain the selected rating and its effect.

## Setting up a gig

- An organizer enters the gig details and voting cutoff and selects eligible
  members. Start with all catalog songs as candidates, including those with
  no recorded rehearsals; no advance filtering is required. Show the
  candidate count before opening voting.
- Capture the current catalog as the gig's initial candidate list when the
  gig is created. The organizer must explicitly add songs imported later.
  A member can vote only on candidates; there is no song-suggestion workflow.
- Organizers can extend a cutoff. Eligible organizers vote under the same
  rules as other eligible members. Organizers can see who has voted and who
  has completed voting.
- Setting a cutoff opens voting for eligible members immediately if the
  cutoff is in the future. Select an IANA timezone for the local cutoff; the
  server stores the corresponding instant. Ambiguous or nonexistent local
  times at daylight-saving transitions are rejected. Changing the timezone
  reinterprets the displayed local cutoff time.

## Member experience

1. Show the deadline, the full 0–4 scale, and a progress meter for saved votes,
   with both a visual bar and a text count such as **45 of 320 rated** plus
   the number remaining. Progress covers all current candidates, regardless of
   search or filters, and updates after a successful save or candidate-list
   change. Start with unvoted candidates ordered by descending rehearsal
   frequency, with deterministic title and song-ID tie-breakers. Frequency
   is the number of distinct logical rehearsals, not the number of recordings
   or confirmed gig performances. Counts can be provisional because duplicate
   rehearsal folders may not yet be resolved.
2. Provide title search across the entire gig candidate list, including
   already-rated and zero-frequency songs, and clear the search to return to
   browsing. Make it easy to find and change an existing vote. A zero result
   should say that no *candidates*
   match, not imply the song is absent from the catalog.
3. Selecting a rating immediately saves it on the server. A green check
   confirms success. Saved and unvoted cards appear together, and saved cards
   remain visible by default. Members can hide or show saved cards in the
   current search results without leaving the ballot. Individual voting
   requires JavaScript. Show errors and
   retain the selection for retry if a save fails;
   warn before leaving with pending or failed saves. Members can change saved
   ratings until the cutoff or until they lock the ballot.
4. Offer **Rate remaining songs** with a choice of any value from 0 to 4. It
   applies to all currently unvoted candidates in the gig, not just the
   visible search results or page. The confirmation lists the affected songs
   and states the chosen value and its meaning, the count, the scope, and that
   existing ratings are preserved. Require any pending or failed individual
   saves to be resolved before continuing, so they cannot be mistaken for
   unvoted songs. Cancel
   leaves votes unchanged. Recheck eligibility, cutoff, candidates, and
   existing votes on the server when applying the action; reject a stale
   confirmation if its affected set has changed and ask the member to review
   the updated count.
5. Show completion when every current candidate has a saved numeric rating.
   A member can complete the ballot entirely through individual votes, through
   the bulk action, or through a combination. Completion does not make
   results visible before the cutoff. Once complete, the member can confirm
   **Lock ballot**. A locked ballot cannot be changed until an organizer
   unlocks it; the voting cutoff still applies after unlocking.

The responsive card grid shows the entire matching candidate set; ordering and
search apply to the entire gig.
Changes to catalog frequency can reorder songs, so navigation must not lose
votes or mistake an item for a different song.

## Changes and results

- A newly added candidate is unvoted for every eligible member, even if they
  previously used the bulk action. Completion is recalculated, and members
  must explicitly rate the new candidate or confirm another bulk action.
  A newly eligible member likewise has outstanding votes. Communicate the
  changed completion status; do not silently assign new votes. A locked ballot
  stays locked when a candidate is added; an organizer must unlock it before
  the member can vote on the new candidate.
- When a member is removed from eligibility, ignore their votes in completion,
  vote counts, averages, and zero markers. Exclude removed candidates from
  completion and results. Retain the votes: if a member or candidate is
  re-added to the same gig, their previous votes count again where both the
  member and candidate are currently eligible. Any missing votes remain
  unvoted. Recalculate progress and results after each change.
  Additions and removals are expected to be uncommon.
- At or after the cutoff, reject new and changed votes on the server. An
  extension reopens voting until the new cutoff and hides results again.
  Results are visible to eligible members at the cutoff even if ballots are
  incomplete. Recheck eligibility and the cutoff on every results request.
  Ballot locks are not a condition for results access.
- Store one numeric vote per gig, member, and candidate; no record means
  unvoted, not 0 or 2. Applying bulk votes should be atomic and preserve
  existing votes, including when another request changes them concurrently.
  Enforce gig eligibility, candidate membership, and deadline on the server
  for individual and bulk votes.
- Rank each candidate by the average of its current eligible members' votes,
  highest first. Break equal averages by increasing population standard
  deviation, then alphabetically by title. Show the population standard
  deviation alongside the average; a single vote has a deviation of zero.
  Results can be searched by song title without changing their overall rank.
  Mark a song if any current eligible member rated it 0. Do not expose results
  early through search, progress, or other endpoints. Songs with no votes are
  unranked, not treated as having a zero average.

## Decisions before implementation

- When can members or candidates be removed?
- Should organizers or other members see individual ratings or any progress
  beyond the organizer's view of who has voted and completed voting? Results
  access remains subject to the existing rules.

## Validation for an implementation

Test individual and bulk votes for each rating, explicit 0 versus unvoted,
confirmation and cancellation, unsaved edits, no overwriting of prior votes,
search and filters across the whole candidate set, and the progress meter
across saves and visits. Cover an all-catalog gig, explicit addition of new
catalog songs, additions, removals and re-additions after votes are saved,
organizer voting status visibility, stale confirmations and concurrent
updates, unauthorized users, cutoff boundaries and extensions, average scores,
population standard deviations, and results visibility and tie-breaking.
Include multiple recordings in one rehearsal and unresolved duplicate
rehearsals when testing ballot frequency ordering.
