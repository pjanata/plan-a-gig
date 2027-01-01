# Track analysis plan

## Goal and scope

Split selected rehearsal recordings into stems and measure musical features
on both the original recording and each stem, starting with tempo and tempo
variability. Use the measurements to compare takes of a song and find its
best recording, to give per-instrument feedback, and to support open-ended
exploration.

This is a plan; nothing described here is implemented yet. It builds on the
catalog described in the [song import strategy](song-import-strategy.md) and
is listed under future features in the
[development plan](development-plan.md).

Out of scope for now: analyzing the whole catalog automatically, playing
stems in the website, showing analysis to members who are not organizers,
using scores in gig voting, modifying anything in Google Drive, and sending
recordings to third-party separation or analysis services.

## Starting point

- **Catalog.** The development snapshot has 4,873 recordings in 269
  rehearsals, linked to 370 songs. By MIME type, 4,756 are MPEG audio (MP3)
  and 117 are MP4 audio (M4A). 206 songs have five or more associated
  recordings and one has 84, so take comparison has material to work with.
  These are snapshot counts, not permanent totals.
- **Recordings.** Most sessions were captured by a single stereo recorder in
  the room; some come from a mixer or board feed. All are lossy-compressed
  full-band mixes. There are no multitrack sources.
- **Drive access.** Discovery stores only each file's ID, name, and MIME
  type ([drive/discovery.py](../drive/discovery.py)): no size, duration, or
  checksum. The credential loader requests the metadata-only scope
  ([config/google_credentials.py](../config/google_credentials.py)), which
  cannot download audio.
- **Background work.** Discovery jobs use a database lease with heartbeats
  ([drive/jobs.py](../drive/jobs.py)) and run as a child process of the web
  server ([drive/worker_launch.py](../drive/worker_launch.py)).
- **Hosting.** Production is one small Lightsail instance running a single
  Gunicorn worker and MariaDB bound to localhost
  ([deployment](deployment.md)). It is not suited to model-based separation.

## Decisions made

1. **Compute is separate from the web host.** Analysis runs on a
   compute-capable machine: an Apple-silicon Mac first, other servers later.
   The worker must be portable and must not need direct database access.
2. **Results are stored centrally.** A private Amazon S3 bucket holds stems
   and complete results, and the website database indexes the numeric
   results. See [Why S3 plus the database](#why-s3-plus-the-database).
3. **Stems are kept privately.** They are retained for re-analysis and for
   offline listening by the organizer. There is no in-site playback yet.
4. **Organizers choose what to analyze:** individual recordings, or all
   takes of a song. There is no automatic backfill.
5. **First uses:** finding the best take of a song, per-instrument feedback,
   and exploration.

## Architecture

```mermaid
flowchart LR
    O[Organizer] -->|selects recordings| S[Website and database]
    S -->|progress, comparison, export| O
    W[Analysis worker] -->|claim, heartbeat, report| S
    D[(Google Drive)] -->|read-only download| W
    W -->|stems, series, manifests| B[(Private S3 bucket)]
```

- **Website (`analysis` Django app).** The system of record for what should
  be analyzed, and the index of results. Organizers select recordings, watch
  progress, and compare results. It never downloads, stores, or processes
  audio, and needs no AWS credentials in the first phases.
- **Analysis worker (`analysis_worker/` package).** A standalone
  command-line program in this repository with its own
  `requirements-analysis.txt` and virtual environment, so the web deployment
  never installs audio or machine-learning dependencies. It pins its own
  Python version, which may differ from the website's. It downloads a
  recording from Drive, decodes it, separates stems, extracts features,
  uploads artifacts to S3, and reports to the website. It also runs without
  the website, from a list of Drive file IDs, for the pilot and for
  exploration.
- **Artifact store (private S3 bucket).** Holds stems, time series such as
  beat times and tempo curves, and a manifest for every run.
- **Worker API.** The worker reaches the website over HTTPS only. This
  reuses the lease, heartbeat, and expiry semantics of discovery jobs
  without exposing MariaDB beyond localhost or putting database credentials
  on compute machines.

### Why S3 plus the database

S3 suits the bulky, write-once artifacts: it is reachable from any future
compute server, access can be limited per identity, and it uses no capacity
on the web host. Stems should not go on the Lightsail disk, which is small
and a single point of loss, or into the band's Drive folder, where the site
has read-only access by design and derived files would clutter a shared
folder.

S3 alone is a poor fit for results that are sorted, filtered, and joined to
songs and rehearsals, so scalar features also live in the website database.
Every run's manifest in S3 is complete and self-describing: the database
index can be rebuilt from the bucket, and notebooks can read results without
the website.

Having the website pull results from S3 instead of receiving reports was
considered. It would put AWS credentials on the web host and add polling.
Revisit it if stem playback is added, since signed links need those
credentials anyway.

### Worker API

- Endpoints: claim the next job, heartbeat, complete, and fail. POST only,
  JSON only, HTTPS only, and separate from session-authenticated pages.
- Each worker has its own revocable token, sent in the `Authorization`
  header and stored only as a hash. A token grants the analysis endpoints
  and nothing else.
- A claim returns the job, its lease token, the recording's provider and
  file ID, and both profiles. Completion and failure require the current
  lease token, so a worker can report only on a job it holds. Expired
  leases return to the queue, and a job fails after a bounded number of
  attempts.
- The website validates every report: known job and lease, matching
  profiles, declared feature keys, finite numbers, and size limits. Keep
  reports small, well under the reverse proxy's request-size limit (Nginx
  defaults to 1 MB). Bulky series belong in S3.
- A management command loads manifests from files, for development and for
  rebuilding the index.

## Identity and versioning

Results must stay attached to the right audio and stay comparable.

- **Recording identity** is the provider and Drive file ID, as in
  `TrackSource`, never a database primary key or a filename. Any environment
  with the same catalog can then index the same results.
- **Content identity** is the checksum Drive reports for the file. If a
  file's content changes under the same ID, earlier results are marked stale
  rather than deleted or silently reused.
- **Separation profile:** the separation tool and version, model and weights
  checksum, parameters, decoding settings, and stem set.
- **Feature profile:** the worker code version and every extractor's
  algorithm, version, parameters, and model checksum.

A profile has a readable label and a hash of its canonical configuration.
Compare values only within one feature profile and one separation profile.
Stems are stored per separation profile and features per feature profile, so
a new or corrected feature is computed from stored stems without separating
again. This is the main reason to keep stems.

The device, operating system, and library versions are recorded as
provenance, not identity. Confirm that results agree within tolerance before
mixing output from different hardware.

## Data to retain

In the website database:

- **Batch:** who requested analysis of which recordings, when, and with
  which profiles. Used for progress and audit.
- **Job:** one recording and profile pair, with status (pending, running,
  succeeded, failed, canceled), attempt count, lease token and expiry, the
  worker that claimed it, and a sanitized error.
- **Worker token:** label, hash of the secret, creator, last use, and
  revocation. The secret is shown once and never stored.
- **Run:** the recording, content checksum, profiles, timestamps, artifact
  prefix, manifest checksum, processing statistics, and whether it is
  current or stale.
- **Source audio facts:** size, checksum, container and codec, bit rate,
  sample rate, channels, and duration, as measured by the worker.
- **Stem:** kind, object key, format, size, checksum, and presence and
  quality indicators. The website stores the key but does not read the
  object.
- **Feature definition:** a namespaced key such as `tempo.bpm`, with label,
  unit, description, and the targets it applies to.
- **Feature value:** run, target (the mix or a stem), feature, numeric
  value, and optional confidence. One row per value, so takes can be sorted
  and filtered the same way on SQLite, MariaDB, and PostgreSQL. Store only
  finite numbers; a feature that could not be computed is absent, with the
  reason recorded on the run.
- **Display series:** a small, downsampled copy of selected curves, such as
  the tempo curve, for plotting without S3 access.
- **Recording setup:** an organizer-set label on each source folder (room
  recorder, board feed, or unknown), because many features are not
  comparable across setups.
- **Preferred take:** an organizer's choice of best recording for a song,
  with actor and time. This is reference data for validating scores, not a
  computed value.

In the bucket:

```text
v1/<provider>/<file-id>/<content-checksum>/
  source.json
  separations/<separation-profile>/
    manifest.json
    stems/<stem>.flac
  features/<feature-profile>/<separation-profile>/
    manifest.json
    series/<target>/<name>.json.gz
```

- Object keys contain IDs, checksums, and profile labels only: no song
  titles, filenames, dates, or member names.
- Objects are write-once. The manifest is written last, so its presence
  marks a complete run; a prefix without one is incomplete and safe to
  overwrite or remove.
- A manifest lists every object with its size and checksum, the full
  profile configuration, provenance, all scalar features, and warnings.

## Pipeline

Each stage caches its output locally so that a retry resumes rather than
starting over.

1. **Fetch.** Read the file's current metadata (size, checksum, modified
   time) and download it read-only from Drive. Verify the checksum. Skip
   recordings marked missing and files that are not audio.
2. **Probe and decode.** Record container, codec, bit rate, sample rate,
   channels, and duration. Decode once to a fixed working format with a
   pinned decoder. Every later stage reads this decoded mix, so stems and
   mix stay sample-aligned.
3. **Find the music.** Rehearsal files can contain talk, count-ins, false
   starts, and noodling. Mark music-active regions and any restarts. Later
   features are computed on those regions and report how much they cover.
4. **Separate.** Produce stems for the separation profile, or reuse stored
   stems if that profile's manifest already exists for this content.
5. **Extract.** Compute each feature family on the mix and on every stem
   judged present. Record warnings instead of guessing.
6. **Publish.** Upload stems and series, then the manifest.
7. **Report.** Send scalar features, display series, source facts, and
   object keys to the website.

## Stem separation

- **Candidates.** Demucs v4 (`htdemucs`) separates drums, bass, vocals, and
  "other". Its fine-tuned variant `htdemucs_ft` takes about four times as
  long for a possibly small gain. `htdemucs_6s` adds guitar and piano, and
  its maintainer describes the piano stem as poor. The original repository
  was archived in January 2025; the maintained fork is
  [adefossez/demucs](https://github.com/adefossez/demucs). RoFormer-family
  models, available through
  [audio-separator](https://github.com/nomadkaraoke/python-audio-separator),
  are an alternative to compare in the pilot.
- **Licences.** Demucs code is MIT-licensed, but its maintainer states that
  the licence of the model weights is unclear, and probably non-commercial
  for the six-source model. Confirm that this suits the band's private use,
  and do not redistribute stems. Check the licence of any other model's
  weights separately.
- **Expect domain mismatch.** These models are trained on studio mixes. A
  room recording adds reverberation, bleed, and lossy-compression
  artifacts, so stems will be worse than published benchmarks suggest.
  Board feeds will probably separate better. Do not assume any stem is
  usable before the pilot's listening review.
- **Start with four stems.** "Other" combines guitars and keyboards, which
  limits feedback for those players until a six-stem or cascaded approach
  has been validated on these recordings.
- **Detect absent and contaminated stems.** A model always returns every
  stem. If an instrument was not played, its stem holds leakage. Measure
  each stem's activity and its similarity to the other stems, and compute a
  stem's features only where it is judged present.
- **Format.** Store stems losslessly (FLAC) at the decoded sample rate,
  sample-aligned with the decoded mix and equal in length, so features can
  be recomputed without another lossy generation. At 16-bit 44.1 kHz
  stereo, uncompressed audio is about 10.6 MB per minute, so four stems are
  about 42 MB per minute of source before lossless compression. Measure
  real sizes in the pilot.
- **Speed.** Demucs documents CPU processing at roughly 1.5 times the
  track's duration. Confirm Apple-silicon acceleration for the chosen tool
  and measure throughput in the pilot.

## Features

Every feature applies to a target: the mix, or one stem. Each has a unit,
states the region it covers, and carries a confidence or quality indicator
where one exists.

### Recording and technical

Duration, music-active duration and ratio, codec facts, clipping ratio,
integrated loudness and loudness range, true peak, noise floor, stereo
correlation, and each stem's presence and leakage indicators. These qualify
every other feature and flag recordings that are not worth comparing.

### Tempo and tempo variability

Track beats and downbeats on the mix and on the drum stem. Inter-beat
intervals give a local tempo curve, and the features summarize it.

| Feature | Meaning |
| --- | --- |
| `tempo.bpm` | Median local tempo over music-active regions. |
| `tempo.bpm_periodicity` | Independent estimate from onset-strength periodicity, as a cross-check. |
| `tempo.drift_pct_per_min` | Robust slope of log tempo against time; positive when speeding up. |
| `tempo.net_change_pct` | Change from the first steady stretch to the last. |
| `tempo.ibi_cv` | Coefficient of variation of inter-beat intervals: overall variability, including drift. |
| `tempo.ibi_cv_local` | Variability after removing the slow trend, from successive interval differences: beat-to-beat unsteadiness. |
| `tempo.range_pct` | 5th to 95th percentile spread of the smoothed tempo curve, relative to the median. |
| `tempo.change_points` | Number of sustained tempo changes. |
| `tempo.coverage` | Share of music-active time with confidently tracked beats. |
| `tempo.agreement` | Agreement between beats tracked on the mix and on the drum stem. |

Beat times, downbeats, and the tempo curve are stored as series.

- **Resolution.** Frame-based trackers report beats on a coarse time grid,
  often 10 to 20 ms. That is too coarse for variability: at 120 BPM, 20 ms
  is 4% of a beat. Refine each beat against a high-resolution onset
  envelope, preferably from the drum stem, and record the effective
  resolution.
- **Smoothing bias.** Trackers that enforce tempo continuity understate
  variability. Prefer raw detections plus refinement, and check against
  synthetic jitter of known size.
- **Metrical level.** Half-time and double-time errors are common. Resolve
  them against the song's consensus tempo when at least three of its takes
  are analyzed; otherwise flag the ambiguity rather than choosing.
- **Intent.** Not all variability is error: ritardandos, fermatas, and
  sections in different tempos are musical. Report whole-take values and
  values for the longest steady stretch, and treat endings separately.

### Timing by stem

Onset times per stem; the asynchrony of a stem's onsets relative to the
nearest beat subdivision, as a signed mean and a spread in milliseconds;
and the spread between bass and drum onsets.

- **Acoustic delay.** Sound travels about 34 cm per millisecond, so with one
  room recorder a constant offset between instruments largely reflects
  where they stood. Trust the spread of asynchronies more than their mean.
- **Leakage.** Drum transients that leak into another stem pull its onsets
  toward the drums and overstate tightness. Use the leakage indicators to
  qualify these measures.

### Pitch and harmony

- Tuning reference, in cents from A440, and key with confidence. Compare
  each take with the song's consensus to detect transposition.
- On the vocal stem: fundamental-frequency track, deviation from the
  nearest equal-tempered pitch on sustained notes, pitch stability, and
  voiced ratio. There is no score, so this measures intonation, not whether
  the notes were right. The vocal stem can hold several singers; flag
  overlapping voices instead of reporting one pitch track.
- On the bass stem: pitch stability on sustained notes.

### Dynamics and balance

Loudness over time per stem, dynamic range, and each stem's share of the
energy, such as vocals relative to the rest. Gain control or limiting in the
recorder, and the recorder's position, shape these as much as the playing
does. Compare only within one recording setup.

### Structure and completeness

Restarts and stops, duration relative to the song's typical duration, and,
later, alignment of takes to a reference take to find missing or repeated
sections.

### Candidate tools

Choose in the pilot, and confirm each tool's licence, maintenance status,
and Apple-silicon support at that time. Record the choice in the profile.

- **Decoding and probing:** FFmpeg.
- **Separation:** Demucs v4; RoFormer-family models via `audio-separator`.
- **Beats and downbeats:**
  [beat_this](https://github.com/CPJKU/beat_this); librosa as a model-free
  baseline.
- **Onsets, spectral features, key, and tuning:** librosa.
- **Pitch tracking:** probabilistic YIN in librosa; a neural tracker if
  needed.
- **Loudness:** an ITU-R BS.1770 implementation such as pyloudnorm.
- **Evaluation:** mir_eval for beat and tempo agreement.

## From features to scores

A feature is a measurement; a score is a judgement built from features.
Keep them separate.

- Start with comparison, not a single number: a table of a song's analyzed
  takes with sortable feature columns, and the organizer's preferred take.
- Compare within a song and within a recording setup. Once enough takes
  exist, express a take's values relative to the song's other analyzed
  takes, by rank or robust z-score. Do not compare raw values across songs
  or setups.
- A composite best-take score comes later, as a named, versioned formula
  with visible components (for example steadiness, completeness, recording
  quality, and intonation), each with a direction and weight. Always show
  the components and the confidence beside the total.
- Validate against preferred takes. A composite is useful only if it ranks
  organizer-preferred takes highly more often than chance, on songs not
  used to choose its weights.
- Per-instrument feedback reports a stem's own measures, such as drum
  steadiness, bass-to-drum spread, or vocal intonation, with that stem's
  presence and quality flags. A low-confidence stem gets no feedback rather
  than a doubtful number.
- Scores do not feed gig voting or results.

## Website integration

- **Select.** On the organizer song page, the existing source checkboxes
  gain an **Analyze selected recordings** action, alongside **Analyze all
  takes**. A confirmation page shows how many recordings are new, already
  analyzed with the current profiles, or ineligible: missing in Drive, not
  audio, or linked to several songs as a medley. Selection by rehearsal
  needs a rehearsal view, which does not exist yet.
- **Track progress.** A batch page lists each job's state, like the
  discovery status page. Pending jobs wait until a worker is running; the
  page says so rather than implying a failure. Organizers can cancel
  pending jobs and retry failed ones.
- **Review.** A recording page shows provenance, warnings, the tempo curve
  for the mix and the drum stem, and features by stem. The song page gains
  the take comparison table and the preferred-take control. Reuse the
  existing approach of local JavaScript modules and SVG, with no new
  browser dependency.
- **Export.** Organizers can download a song's or batch's feature table as
  CSV for exploration.
- **Access.** Organizer-only at first, enforced on the server.

## Security and privacy

- **Drive content access is new.** Downloading audio needs the
  `drive.readonly` scope; `drive.metadata.readonly` is not enough. Only the
  worker requests it. The website's loader and scope stay unchanged.
- **Use a separate service account for analysis,** shared as Viewer on the
  rehearsal folder. A scope limits a token, not a key: whoever holds a key
  for an account the folder is shared with can read the audio. Keeping the
  website's key off compute machines, and being able to revoke the worker's
  access alone, matters more than the scope string. Store the key outside
  the repository, readable only by the worker's account, and follow the
  credential rules in [integrations](integrations.md).
- **Bucket.** Private, in the deployment's AWS Region (`us-east-2`), with
  public access blocked, encryption at rest, and TLS required. Give the
  worker an identity limited to this bucket. Prefer short-lived credentials
  on the Mac and an attached role on cloud compute over long-lived access
  keys. Add a lifecycle rule to clean up incomplete uploads.
- **No private names in object keys or logs.** The worker logs job IDs and
  stage names, not titles or filenames, and reports fixed, sanitized error
  messages.
- **Local cache.** The worker's cache holds private audio. Keep it outside
  the repository with owner-only permissions and a size limit, and clear a
  recording's files after its run is published.
- **No third-party processing.** Recordings and stems are not sent to
  external separation or analysis services.
- **People.** A stem often corresponds to one band member. Treat
  per-instrument measures as feedback about a person: organizer-only until
  the band agrees whether and how to share them.
- **Backups and deletion.** Database backups will contain analysis results.
  Define how to delete a recording's stems and results on request, and how
  long stems are kept.

## Validation

- **Synthetic audio first.** Unit-test extractors on generated signals with
  known answers: click and drum-like tracks with a set tempo, linear drift,
  step changes, and jitter of known size; tones with known pitch offsets;
  and two-layer signals with a known onset offset. The test suite needs no
  real recordings, credentials, or model weights; separation sits behind an
  interface with a stub.
- **Pilot set.** An organizer-chosen sample of roughly 20 to 30 recordings
  spanning room and board sessions, early and recent years, MP3 and M4A,
  slow and fast songs, several takes of the same songs, and files with talk
  or false starts.
- **Reference annotations.** For the pilot set, tap or annotate tempo and a
  few beat sequences, and note intended tempo changes. Report tempo accuracy
  after metrical-level normalization, and beat agreement, for the mix and
  the drum stem separately.
- **Stem listening review.** Rate each pilot stem as usable, marginal, or
  unusable, by recording setup. Enable a stem's features only for setups
  where that stem is mostly usable.
- **Repeatability.** Rerun the same content and profiles. Values must agree
  within a stated tolerance, on one device and across devices.
- **Paired recordings.** Where one performance exists in two recordings,
  such as a room recorder and a board feed, tempo and timing features should
  agree. Use such pairs as a reliability check, and count them as one
  performance when comparing takes.
- **Site behaviour.** Test authorization, token revocation, lease expiry and
  takeover, duplicate and late reports, malformed and oversized reports,
  canceled jobs, stale results after a content change, and that members
  without the organizer role see nothing.
- **Throughput and size.** Measure processing time and stored bytes per
  minute of audio, to estimate the cost of a batch before running it.

## Phases

Order the work by risk. The largest risk is whether stems and features from
room recordings are trustworthy, not the plumbing.

1. **Prerequisites.** Create the analysis service account and share the
   rehearsal folder with it. Create the bucket and the worker's AWS
   identity. Choose the pilot set and label the recording setup of its
   sessions.
2. **Offline pilot, with no website changes.** Build the worker's fetch,
   decode, music-activity, separation, tempo-feature, and publish stages,
   driven by a list of Drive file IDs. Write stems and manifests to the
   bucket. Produce a pilot report covering stem usability by setup, tempo
   accuracy against annotations, agreement between mix and stem,
   repeatability, throughput, and storage.
   *Exit:* a chosen separation model and stem set, a list of the stems and
   features that are trustworthy for each setup, and frozen first profiles.
3. **Website foundation.** Add the `analysis` app: models, worker tokens,
   the worker API with report validation, and the manifest loader. Add
   reporting to the worker. Document worker setup.
   *Exit:* a job is claimed, processed, and indexed end to end, with lease
   takeover and token revocation tested.
4. **Organizer workflow.** Selection, confirmation, batch progress, cancel
   and retry, the recording page with tempo curves, the take comparison
   table, preferred takes, and CSV export.
   *Exit:* an organizer can analyze all takes of a song and compare their
   tempo features without using the command line.
5. **More features.** Add stem timing, pitch and harmony, dynamics, and
   structure as new feature profiles computed from stored stems, each with
   synthetic tests and a pilot-set review before it is shown.
6. **Scores and feedback.** Song-relative comparison, a validated best-take
   composite, and per-instrument summaries, using preferred takes as
   reference.
7. **Scale and playback, if wanted.** Package the worker for other servers,
   run several workers, estimate cost before large batches, and consider
   stem playback through short-lived signed links. Playback needs AWS
   credentials on the website and a review of member access.

When a phase is implemented, update the [README](../README.md),
[integrations](integrations.md), and [deployment](deployment.md) to match.

## Decisions to make

- Which separation model and stem set? Decide from the pilot; start with
  four stems.
- Are the model weights' licence terms acceptable for the band's use?
- Use a separate service account for analysis (recommended), or the
  existing one with the broader scope?
- Bucket details: name, encryption key type, versioning, and how the Mac
  obtains short-lived credentials.
- Keep stems as FLAC (recommended), or accept a lossy format to save space?
  Also keep the decoded mix, for exact reproducibility?
- How long are stems kept, and who can request deletion?
- Who may see results? Recommended: organizers only at first. Decide with
  the band before sharing per-instrument feedback.
- How are two recordings of the same performance identified: organizer
  marking, or automatic matching?
- How should a recording linked to several songs be analyzed? Recommended:
  exclude medleys from song-level comparison until they can be segmented.
- Should selection by rehearsal be added? It needs a rehearsal view.
