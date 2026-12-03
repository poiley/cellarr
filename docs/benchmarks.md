# Benchmarks and parity measurements

What was measured while cellarr ran as a shadow beside a real Lidarr and then replaced it. Every
number here comes from a working note kept during that effort (see [Sources](#sources)); nothing
is extrapolated. Read the [caveats](#caveats) before quoting any of it.

## Performance: before and after

Setup: a synthetic Lidarr-shaped SQLite database of production size (0.5 GB: 1,339 artists,
65k albums, 715k tracks, 114k track files), a release build, in-process handler timing, minimum of
3 runs. The host's ZFS storage was read-bound (system time dominated), so absolute times are
roughly 5 to 10 times slower than production and noisy. Compare the ratios, not the seconds.

| Endpoint | Before | After | What changed |
|---|---|---|---|
| `GET /trackfile?albumId=` | 3.73 s | 0.0005 s | Loaded all 65k albums and all artists on every call; now loads only the ones the files name. |
| `GET /wanted/missing` | 20.6 s | 8.4 to 14 s (noisy) | Two grouped passes over the covering track indexes instead of 2 to 3 correlated counts per album. Same results. |
| `GET /artist` | 11.4 s | 4.6 s | Counts per album, then rolls up, instead of joining all 715k tracks to albums. Still O(library). |

Unchanged: an unfiltered `GET /album` (111 MB, inherent to the response); loading the library
index (1,339 artists, small).

A separate warm comparison against Lidarr itself (minimum of 3, seconds, Lidarr vs cellarr, taken
before the fixes above):

| Call | Lidarr | cellarr |
|---|---|---|
| `/history?pageSize=50` | 3.88 | 0.024 |
| `/wanted/missing` | 2.33 | 0.98 |
| `/artist` | 1.75 | 1.10 |
| `/trackfile?albumId=1382` | 0.006 | 1.00 (this is the slow case fixed above) |
| trivial calls | about 0.002 | about 0.002 |

I/O review findings: the daily rescan is incremental by directory mtime, unchanged files are not
re-probed, imports hardlink first, and the background job bucket for filesystem work is capped at 2.
One change shipped (embedded cover art is no longer read while tagging). Open and not shipped:
`prune_missing` stats each of the 114k tracked paths one by one (slow over a network mount),
some blocking filesystem calls run on async threads, `probe.rs` does unbuffered 1-byte reads, and
files are keyed by path rather than size plus mtime, so a file replaced in place is not re-probed.

## Memory

- Sidecar (the optional Lidarr plugin host, see [20-plugins.md](20-plugins.md)): about 224 MiB
  before plugins were installed, and about 621 MiB resident after installing the Tubifarry plugin.
  Removing it is the reason the native Soulseek and Apple Music clients exist.

Resident memory against a live library (`kubectl top`, one library of about 1,400 artists and 67,000
albums, measured 2026-12 on the same cluster):

| Process | Resident memory |
|---|---|
| Lidarr 3.1 (production) | about 857 MiB |
| cellarr, read-only shadow, idle | about 14 MiB |
| cellarr, serving the live API and running its scheduled jobs | about 173 MiB |

These are single readings, not a controlled benchmark. The shadow figure is idle, so it understates
a serving instance; the 173 MiB reading is the fairer comparison. Measure on your own library.

## Migration and diff timing

- Migrating a Lidarr database and diffing it end to end (migrate, plugin-sidecar probe, diff) as a
  one-off job: 226 s.
- The full by-id diff of a production-sized library took about 30 minutes at first and about
  7.5 minutes after the perf work.
- The nightly "light" diff (100 artists, no albums, `--known`): 171 s.

## Parity with Lidarr

`scripts/lidarr-shadow-diff` compares a live Lidarr with a cellarr migrated from it, by id, using
GET requests only: artists, albums and pressings, track files, wanted/missing, queue, profiles, root
folders, indexers and download clients.

Progression on the real library (about 1,347 artists, 65.7k albums, 113.8k track files at that
snapshot):

- First full diff after the shadow came up: 2,815 differences. Lidarr was unaffected.
- After the parity fixes, on a fresh copy: 12 differences, all explained. 7 were files Lidarr
  imported after the snapshot (live drift) and the rest was one album with no monitored release.
  The config sections (profiles, root folders, indexers, clients) all matched. 1,524 further
  lines were classified as known and expected.
- Final gate run on a fresh snapshot, re-synced first: 0 differences, every section clean,
  including albums, pressings, all track files and wanted/missing. An earlier attempt on the same
  day showed 35 differences, all attributed to 31 track files that Lidarr imported in the few minutes after its
  snapshot, which the drift-aware check (below) now separates out.
- The first nightly diff on the image that was later deployed reported 0 differences.

### Known, expected differences

The expected class is deliberately narrow, and `--known` lists it explicitly, not by pattern:
the download queue (the shadow runs stand-in clients and grabs nothing), indexer and download
client implementation and category lines (until plugin clients are configured), the quality
profile cutoff id, a root folder id for the same path, a statistics count of 0 versus none, and
album pressings that differ only in which one is pinned. Anything else stays a difference and
makes the script exit 1. Two examples of understood, cosmetic differences:

- The real quality profile lists FLAC plainly beside a Lossless group. cellarr stores quality
  ranks only, so it reports the cutoff as the group id instead of the plain id.
- One album's `sizeOnDisk` differed because Lidarr's own statistic counted orphaned track-file
  rows; Lidarr's own track-file list and cellarr's agreed (18 files, 3,404,019,440 bytes).

### The gate

Cutover was gated, not scheduled. The gate was: plugin rehearsal on a throwaway instance
(Soulseek, Apple Music, YouTube), consecutive clean nightly diffs on the exact image to be
deployed, and a final full diff with 0 differences. A diff run counts as clean when its only
differences are explained by Lidarr changing after the snapshot. The script proves each such case
with an extra GET (for example a track file whose added date is after the snapshot time) and
prints it as DRIFT, never counted, instead of hiding it. The cutover itself also needs an explicit
go from the operator.

### Cutover

Live cutover happened on 2026-12-03: Lidarr stopped, re-synced from the stopped database, cellarr
brought up live with the plugin sidecar. Result as counted by cellarr afterwards: 1,395 artists,
67,720 albums, 133,752 track files, 51,129 wanted albums, all configured clients passing their
tests, and an empty queue. Lidarr's database was left untouched, so rollback is switching the
service back.

### Parser parity (a separate effort)

Against live Sonarr 4.0.17.2952 and Radarr 6.2.1.10461, on 120 titles: 108/120 exact (90.0%); on
the curated set grown to 131 titles, 119/131 (90.8%). On the full harvested upstream corpus, in
the live run, 720/1,686 exact (42.7%), of which about 26% of mismatching rows are cases where the
live app returned nothing because it had no library to look titles up in. The static upstream
self-parity test is 880/1,555 exact (56.6%) with a 0.65 field-rate ratchet. Details:
[parity/PARITY_REPORT.md](parity/PARITY_REPORT.md).

## Caveats

- The performance figures come from a synthetic database shaped like a production library, on a
  noisy host with slow storage. Treat them as ratios. They are not a general claim about any
  other library or machine.
- Parity was measured on one library. Passing a diff means the data a cutover has to preserve
  matched at that moment, not that every Lidarr behaviour is reproduced. Known gaps are listed in
  [19-lidarr-compat.md](19-lidarr-compat.md) and [parity/FEATURE-GAPS.md](parity/FEATURE-GAPS.md).
- Things not verified:
  - A Soulseek import through the native client has not been proven on the live system. It passed
    on a rehearsal instance (3 of 3 files hardlinked, grab about 11 minutes), after a bug-fix
    round on the Test endpoints and status handling.
  - The sidecar route for Soulseek is unproven live after cutover; in rehearsal it needed a
    per-album remote path workaround because the slskd key could not read `/api/v0/options`.
  - YouTube through Tubifarry's in-process client failed bot checks; routing it through a yt-dlp based
    downloader (the same path Lidarr uses) passed a one-album rehearsal with no cellarr change.
  - The native Apple Music client passed rehearsal (3 of 3 tracks imported, about 35 s for one grab); it
    needs a valid Apple developer token, which expires.
- Several open items remain, for example `/wanted/missing` still takes seconds per page on a large
  library, and the Lidarr-compatible API face answers without an API key in shadow mode.

## Sources

Working notes, kept alongside the code during the effort:

- Perf report (synthetic DB, before/after timings, I/O review): the "perf-hdd" note.
- Warm Lidarr-versus-cellarr timings, diff timings and the progression of full diffs: the project
  TODO and status log.
- Client selection, quality-cutoff, pressings and `sizeOnDisk` reports: the client-select, "C",
  and "D/E" notes.
- `--known` design and self-test: the "S" note and `scripts/test_lidarr_shadow_diff.py`.
- Rehearsal results (Soulseek, YouTube, Apple Music): the rehearsal log and rehearsal result notes.
- Cutover result and sidecar memory: the cutover section of the project TODO.
- Migrate-plus-diff job time (226 s): the operations log of the deployment.
- Parser figures: [parity/PARITY_REPORT.md](parity/PARITY_REPORT.md).
