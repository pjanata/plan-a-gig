# Gig voting: proposed workflow

This is a proposal for discussion, not implemented behavior. It builds on the
[development plan](development-plan.md): organizers choose each gig's eligible
members; the full catalog is the starting candidate list; members rate
candidates from 0 to 4; results are available only after the cutoff and when
every eligible member has voted on every candidate.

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
   browsing. Offer an all/rated/unvoted filter and make it easy to find and
   change an existing vote. A zero result should say that no *candidates*
   match, not imply the song is absent from the catalog.
3. Allow ratings to be saved incrementally so members can leave and return.
   Clearly distinguish saved ratings from unsaved edits; show errors and
   preserve unsaved input when a save fails. Search, filtering, and navigation
   must not silently discard edits. Members can change saved ratings until the
   cutoff.
4. Offer **Rate remaining songs** with a choice of any value from 0 to 4. It
   applies to all currently unvoted candidates in the gig, not just the
   visible search results or page. The confirmation states the chosen value
   and its meaning, the count, the scope, and that existing ratings are
   preserved. Require any unsaved individual edits to be saved or explicitly
   discarded first, so they cannot be mistaken for unvoted songs. Cancel
   leaves votes unchanged. Recheck eligibility, cutoff, candidates, and
   existing votes on the server when applying the action; reject a stale
   confirmation if its affected set has changed and ask the member to review
   the updated count.
5. Show completion when every current candidate has a saved numeric rating.
   A member can complete the ballot entirely through individual votes, through
   the bulk action, or through a combination. Completion does not make
   results visible before the cutoff.

Use pagination or another responsive browsing approach if needed; ordering and
search must apply to the entire candidate set, not just the visible page.
Changes to catalog frequency can reorder songs, so navigation must not lose
votes or mistake an item for a different song.

## Changes and results

- A newly added candidate is unvoted for every eligible member, even if they
  previously used the bulk action. Completion is recalculated, and members
  must explicitly rate the new candidate or confirm another bulk action.
  A newly eligible member likewise has outstanding votes. Communicate the
  changed completion status; do not silently assign new votes.
- When a member is removed from eligibility, ignore their votes in completion,
  vote counts, averages, and zero markers. Exclude removed candidates from
  completion and results. Retain the votes: if a member or candidate is
  re-added to the same gig, their previous votes count again where both the
  member and candidate are currently eligible. Any missing votes remain
  unvoted. Recalculate progress and results access after each change.
  Additions and removals are expected to be uncommon.
- At or after the cutoff, reject new and changed votes on the server. An
  extension reopens voting until the new cutoff. Results remain hidden until
  the cutoff has passed and all current eligible members have rated all
  current candidates. Recheck these conditions on every results request.
- Store one numeric vote per gig, member, and candidate; no record means
  unvoted, not 0 or 2. Applying bulk votes should be atomic and preserve
  existing votes, including when another request changes them concurrently.
  Enforce gig eligibility, candidate membership, and deadline on the server
  for individual and bulk votes.
- Rank each candidate by the average of its current eligible members' votes,
  highest first. Break equal averages by decreasing distinct-rehearsal count,
  then order remaining ties randomly. Keep the random order stable across
  repeated views of the same gig, so results do not reshuffle on refresh.
  Mark a song if any current eligible member rated it 0. Do not expose results
  early through search, progress, or other endpoints.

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
and results visibility. Include multiple recordings in one rehearsal,
unresolved duplicate rehearsals, and stable random ordering of remaining ties
when testing frequency ordering and tie-breaking.
