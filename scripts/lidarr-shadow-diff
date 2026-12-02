#!/usr/bin/env python3
"""Compare a live Lidarr with a shadow cellarr migrated from it: same data, by id.

    scripts/lidarr-shadow-diff LIDARR_URL CELLARR_URL [--lidarr-key K] [--cellarr-key K]
                               [--sample N] [--no-albums] [--max-shown N] [--report FILE]
                               [--known] [--show-expected] [--snapshot-at TIME] [--wanted-single]

Keys default to $LIDARR_API_KEY / $CELLARR_API_KEY. Only GET requests are made, to
both: it is safe to run against production. Compares what a cutover has to preserve:

  artists       id, MusicBrainz id, name, path, monitoring, profiles
  albums        id, MusicBrainz id, title, artist, monitoring, the pinned pressing
                and the pressings' ids, and how many track files each has
                (skipped with --no-albums: the full list is Lidarr's heaviest call)
  track files   per artist (all, or --sample N artists): id, path, album, quality
  wanted        the missing-album ids
  queue         the download ids in flight
  config        quality/metadata profile ids and names, root folders, indexers,
                download clients (implementation and category)

The live library keeps changing while this runs (a grab, an import), so a handful
of differences in the queue or the newest albums is expected; anything in the
config, artists or track files is not. Exit status 1 when anything differs.

--known classifies a fixed list of understood differences as EXPECTED: they are
reported in a separate section and do not affect the exit status. Matched narrowly:
the whole queue section; indexer/download client implementation and category;
statistics.trackFileCount Lidarr None vs cellarr 0; the quality profile cutoff id;
a root folder id differing for the same path; album pressings that differ only in
which one is pinned. Anything else stays a DIFF. --known also compares the enabled
flags of indexers and download clients. --show-expected lists the expected lines
(default: only their counts). Without --known nothing is classified.
--snapshot-at S (default: $SHADOW_SNAPSHOT_AT, else the first line of
/scratch/snapshot-at when present, else none) makes the diff drift-aware. S is the
UTC time (YYYY-MM-DDTHH:MM:SSZ) the shadow's snapshot of Lidarr was taken. Lidarr keeps
importing afterwards, so a difference that is explained by something that changed in
Lidarr AFTER S is reported as DRIFT: printed, never counted, exit status unaffected.
Matched narrowly (each needs a GET on Lidarr to prove it, otherwise it stays a DIFF):
  - album wanted only in cellarr: Lidarr has track files for it and the newest was added after S
  - album wanted only in Lidarr: a history record for it is dated after S
  - artist statistics.trackFileCount: Lidarr minus cellarr equals the artist's track files added after S
  - wanted/missing total: dropped only when the difference equals the drift albums' net effect
  - a sampled track file only in Lidarr, added after S
Without a snapshot time nothing is classified as drift (behaviour as before).
--wanted-single reads Lidarr's wanted list in ONE request (offset paging skips a row whenever a lower one
leaves the list between two page fetches); a difference that vanishes on a second read is
reported as LISTING, not counted (with or without the flag). The flag needs ~2 GiB for ~50k wanted albums.
Self-test: python3 -I scripts/test_lidarr_shadow_diff.py
Standard library only.
"""
import argparse
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request


class Api:
    def __init__(self, base, key, name):
        self.base = base.rstrip("/") + "/api/v1"
        self.key = key
        self.name = name

    def get(self, path, timeout=300):
        req = urllib.request.Request(self.base + path, headers={"X-Api-Key": self.key})
        for attempt in range(5):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.loads(r.read() or b"null")
            except urllib.error.HTTPError as e:
                if e.code < 500 or attempt == 4:
                    raise SystemExit(f"{self.name} GET {path}: HTTP {e.code}")
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                if attempt == 4:
                    raise SystemExit(f"{self.name} GET {path}: {e}")
            time.sleep(5 * (attempt + 1))

    def paged(self, path):
        out, page = [], 1
        sep = "&" if "?" in path else "?"
        while True:
            body = self.get(f"{path}{sep}page={page}&pageSize=1000")
            out.extend(body.get("records") or [])
            if page * 1000 >= (body.get("totalRecords") or 0) or not body.get("records"):
                return out, body.get("totalRecords") or 0
            page += 1


    def wanted_once(self, path):
        """A list in ONE request, so it is a single consistent view: offset paging over a library
        that keeps importing skips a row whenever a lower one leaves between two page fetches."""
        sep = "&" if "?" in path else "?"
        total = (self.get(f"{path}{sep}page=1&pageSize=1") or {}).get("totalRecords") or 0
        body = self.get(f"{path}{sep}page=1&pageSize={total + 200}", timeout=1800) or {}
        # Only the ids are compared: drop the rest now, these rows are large (an album and its artist).
        return [{"id": r.get("id")} for r in body.get("records") or []], total


class Report:
    def __init__(self, max_shown, known=False, show_expected=False):
        self.max_shown = max_shown
        self.known = known
        self.show_expected = show_expected
        self.sections = {}
        self.expected = {}
        self.drifted = {}
        self.listings = {}

    def diff(self, section, message, expected=False):
        if expected and self.known:
            self.expected.setdefault(section, []).append(message)
            self.sections.setdefault(section, [])
            return
        self.sections.setdefault(section, []).append(message)

    def drift(self, section, message):
        """A difference explained by a change in Lidarr after the snapshot: shown, never counted."""
        self.drifted.setdefault(section, []).append(message)
        self.sections.setdefault(section, [])

    def listing(self, section, message):
        """A difference that was only the listing changing while it was read: shown, never counted."""
        self.listings.setdefault(section, []).append(message)
        self.sections.setdefault(section, [])

    def ok(self, section):
        self.sections.setdefault(section, [])

    def render(self):
        lines, bad = [], 0
        for section, items in self.sections.items():
            mark = "OK  " if not items else "DIFF"
            lines.append(f"{mark} {section}" + (f" ({len(items)})" if items else ""))
            for m in items[: self.max_shown]:
                lines.append(f"       {m}")
            if len(items) > self.max_shown:
                lines.append(f"       ... and {len(items) - self.max_shown} more")
            bad += len(items)
        n_exp = sum(len(v) for v in self.expected.values())
        if self.known:
            lines.append(f"EXPECTED ({n_exp}) known differences, not counted")
            for section, items in self.expected.items():
                lines.append(f"       {section}: {len(items)}")
                if self.show_expected:
                    for m in items[: self.max_shown]:
                        lines.append(f"         {m}")
                    if len(items) > self.max_shown:
                        lines.append(f"         ... and {len(items) - self.max_shown} more")
        n_drift = sum(len(v) for v in self.drifted.values())
        if n_drift:
            lines.append(f"DRIFT ({n_drift}) changed in Lidarr after the snapshot, not counted")
            for section, items in self.drifted.items():
                for m in items[: self.max_shown * 5]:
                    lines.append(f"       DRIFT {section}: {m}")
                if len(items) > self.max_shown * 5:
                    lines.append(f"       ... and {len(items) - self.max_shown * 5} more {section} drift")
        n_list = sum(len(v) for v in self.listings.values())
        if n_list:
            lines.append(f"LISTING ({n_list}) absent from one read of a list, present in the next, not counted")
            for section, items in self.listings.items():
                for m in items[: self.max_shown * 5]:
                    lines.append(f"       LISTING {section}: {m}")
        return "\n".join(lines), bad


def by_id(rows):
    return {r.get("id"): r for r in rows if isinstance(r, dict)}


def expected_field(section, f, va, vb):
    """Known, understood field differences (only honoured with --known)."""
    if f.endswith("statistics.trackFileCount") and va is None and vb == 0:
        return True
    if section == "/qualityprofile" and f == "cutoff":
        return True
    return False


ROOTFOLDER_DEFAULTS = ["defaultQualityProfileId", "defaultMetadataProfileId", "defaultMonitorOption",
                       "defaultNewItemMonitorOption", "defaultTags"]


def compare_rootfolders(report, live, shadow):
    a = {norm(r.get("path")): r for r in live}
    b = {norm(r.get("path")): r for r in shadow}
    for p in sorted(set(a) - set(b), key=str):
        report.diff("/rootfolder", f"path {p!r} only in Lidarr")
    for p in sorted(set(b) - set(a), key=str):
        report.diff("/rootfolder", f"path {p!r} only in cellarr")
    for p in sorted(set(a) & set(b), key=str):
        if a[p].get("id") != b[p].get("id"):
            report.diff("/rootfolder", f"path {p!r} id: Lidarr {a[p].get('id')!r}, cellarr {b[p].get('id')!r}", expected=True)
        for f in ROOTFOLDER_DEFAULTS:
            if a[p].get(f) != b[p].get(f):
                report.diff("/rootfolder", f"path {p!r} {f}: Lidarr {a[p].get(f)!r}, cellarr {b[p].get(f)!r}")
    report.ok("/rootfolder")


class Drift:
    """Decides whether a difference is explained by a change in Lidarr after the snapshot.

    Every check asks Lidarr (GET only); a failed or odd answer means "not drift".
    """

    def __init__(self, live, since):
        self.live = live
        self.since = since

    def _get(self, path):
        try:
            return self.live.get(path)
        except SystemExit:
            return None

    def after(self, value):
        return isinstance(value, str) and value > self.since

    def trackfile_row(self, row):
        return self.after(row.get("dateAdded"))

    def album_imported(self, album_id):
        """Wanted only in cellarr: Lidarr has files for it, the newest added after the snapshot."""
        album = self._get(f"/album/{album_id}")
        if not isinstance(album, dict) or not ((album.get("statistics") or {}).get("trackFileCount") or 0) > 0:
            return False
        files = self._get(f"/trackfile?albumId={album_id}")
        added = [f.get("dateAdded") for f in files or [] if isinstance(f, dict) and isinstance(f.get("dateAdded"), str)]
        return bool(added) and self.after(max(added))

    def album_history(self, album_id):
        """Wanted only in Lidarr: an event for it after the snapshot."""
        body = self._get(f"/history?albumId={album_id}&pageSize=20&sortKey=date&sortDirection=descending")
        records = body.get("records") if isinstance(body, dict) else body
        return any(isinstance(r, dict) and self.after(r.get("date")) for r in records or [])

    def artist_count(self, artist_id, va, vb):
        """Lidarr's track file count is higher by exactly the files added after the snapshot."""
        if not isinstance(va, int) or not isinstance(vb, int):
            return False
        files = self._get(f"/trackfile?artistId={artist_id}")
        n = sum(1 for f in files or [] if isinstance(f, dict) and self.after(f.get("dateAdded")))
        return n > 0 and va - vb == n


def compare_rows(report, section, live, shadow, fields, drift=None):
    a, b = by_id(live), by_id(shadow)
    for i in sorted(set(a) - set(b), key=str):
        msg = f"id {i} only in Lidarr ({a[i].get(fields[0])!r})"
        if drift and section == "track files" and drift.trackfile_row(a[i]):
            report.drift(section, msg + ", added after the snapshot")
        else:
            report.diff(section, msg)
    for i in sorted(set(b) - set(a), key=str):
        report.diff(section, f"id {i} only in cellarr ({b[i].get(fields[0])!r})")
    for i in sorted(set(a) & set(b), key=str):
        for f in fields:
            va, vb = pick(a[i], f), pick(b[i], f)
            if norm(va) != norm(vb):
                msg = f"id {i} {f}: Lidarr {va!r}, cellarr {vb!r}"
                if expected_field(section, f, va, vb) and report.known:
                    report.diff(section, msg, expected=True)
                elif drift and section == "artists" and f == "statistics.trackFileCount" \
                        and drift.artist_count(i, va, vb):
                    report.drift(section, msg + ", files added after the snapshot")
                else:
                    report.diff(section, msg)
    report.ok(section)


def pick(row, dotted):
    cur = row
    for part in dotted.split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
    return cur


def norm(v):
    if isinstance(v, str):
        return v.rstrip("/")
    return v


def field(item, name):
    for f in item.get("fields") or []:
        if f.get("name") == name:
            return f.get("value")
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("lidarr")
    ap.add_argument("cellarr")
    ap.add_argument("--lidarr-key", default=os.environ.get("LIDARR_API_KEY", ""))
    ap.add_argument("--cellarr-key", default=os.environ.get("CELLARR_API_KEY", ""))
    ap.add_argument("--sample", type=int, default=0, help="track files of N random artists (0 = all)")
    ap.add_argument("--no-albums", action="store_true",
                    help="skip the full album list (Lidarr's heaviest call) and the pressings")
    ap.add_argument("--max-shown", type=int, default=20)
    ap.add_argument("--report", help="also write the report here")
    ap.add_argument("--known", action="store_true",
                    help="classify known-expected differences as EXPECTED (exit status ignores them)")
    ap.add_argument("--show-expected", action="store_true", help="list the expected lines, not just counts")
    ap.add_argument("--wanted-single", action="store_true",
                    help="read Lidarr's wanted list in one request (consistent; ~2 GiB for 50k albums) "
                         "instead of offset paging, which can skip a row while Lidarr imports")
    ap.add_argument("--snapshot-at", default=None,
                    help="UTC time of the shadow's snapshot, YYYY-MM-DDTHH:MM:SSZ; differences caused by Lidarr "
                         "changing after it are DRIFT (default: $SHADOW_SNAPSHOT_AT, else /scratch/snapshot-at)")
    a = ap.parse_args()
    a.snapshot_at = snapshot_time(a.snapshot_at)
    live = Api(a.lidarr, a.lidarr_key, "Lidarr")
    shadow = Api(a.cellarr, a.cellarr_key or a.lidarr_key, "cellarr")
    text, bad = run(a, live, shadow)
    print(text)
    if a.report:
        with open(a.report, "w") as fh:
            fh.write(text + "\n")
    sys.exit(1 if bad else 0)


def snapshot_time(given, path="/scratch/snapshot-at"):
    """The snapshot time from --snapshot-at, $SHADOW_SNAPSHOT_AT or the marker file; None when unknown."""
    value = given or os.environ.get("SHADOW_SNAPSHOT_AT")
    if not value:
        try:
            with open(path) as fh:
                value = fh.readline()
        except OSError:
            value = None
    value = (value or "").strip()
    if not value:
        return None
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
        raise SystemExit(f"snapshot time {value!r} is not YYYY-MM-DDTHH:MM:SSZ")
    return value


def run(a, live, shadow):
    """Compare two Api-like objects; return (report text, number of DIFF lines)."""
    report = Report(a.max_shown, a.known, a.show_expected)
    started = time.time()
    since = getattr(a, "snapshot_at", None)
    drift = Drift(live, since) if since else None

    # --- config -----------------------------------------------------------------
    for path, fields in [
        ("/qualityprofile", ["name", "cutoff", "upgradeAllowed"]),
        ("/metadataprofile", ["name"]),
        ("/rootfolder", ["path"] + ROOTFOLDER_DEFAULTS),
    ]:
        if path == "/rootfolder" and a.known:
            compare_rootfolders(report, live.get(path), shadow.get(path))
        else:
            compare_rows(report, path, live.get(path), shadow.get(path), fields)
    for path, key in [("/indexer", "implementation"), ("/downloadclient", "implementation")]:
        la = {i["name"]: i for i in live.get(path)}
        sh = {i["name"]: i for i in shadow.get(path)}
        for name in sorted(set(la) | set(sh)):
            if name not in sh:
                report.diff(path, f"{name!r} only in Lidarr")
            elif name not in la:
                report.diff(path, f"{name!r} only in cellarr")
            else:
                if la[name].get(key) != sh[name].get(key):
                    report.diff(path, f"{name!r} implementation: {la[name].get(key)!r} vs {sh[name].get(key)!r}",
                                  expected=True)
                if path == "/downloadclient" and field(la[name], "musicCategory") != field(sh[name], "musicCategory"):
                    report.diff(path, f"{name!r} category: {field(la[name], 'musicCategory')!r} vs {field(sh[name], 'musicCategory')!r}",
                                  expected=True)
                if a.known:
                    for flag in ("enable", "enableRss", "enableAutomaticSearch", "enableInteractiveSearch"):
                        if flag in la[name] and flag in sh[name] and la[name][flag] != sh[name][flag]:
                            report.diff(path, f"{name!r} {flag}: {la[name][flag]!r} vs {sh[name][flag]!r}")
        report.ok(path)

    # --- artists ----------------------------------------------------------------
    artists_live = live.get("/artist", timeout=600)
    artists_shadow = shadow.get("/artist", timeout=600)
    compare_rows(report, "artists", artists_live, artists_shadow, [
        "artistName", "foreignArtistId", "path", "monitored", "monitorNewItems",
        "qualityProfileId", "metadataProfileId", "statistics.trackFileCount",
    ], drift)

    # --- albums -----------------------------------------------------------------
    if not a.no_albums:
        albums_live = live.get("/album", timeout=1800)
        albums_shadow = shadow.get("/album", timeout=1800)
        compare_rows(report, "albums", albums_live, albums_shadow, [
            "title", "foreignAlbumId", "artistId", "monitored", "anyReleaseOk",
            "statistics.trackFileCount",
        ])
        al, ash = by_id(albums_live), by_id(albums_shadow)
        for i in sorted(set(al) & set(ash), key=str):
            ra = {r["id"]: (r.get("foreignReleaseId"), r.get("monitored")) for r in al[i].get("releases") or []}
            rb = {r["id"]: (r.get("foreignReleaseId"), r.get("monitored")) for r in ash[i].get("releases") or []}
            if ra and rb and ra != rb:
                pin_a = [k for k, v in ra.items() if v[1]]
                pin_b = [k for k, v in rb.items() if v[1]]
                only_pin = ({k: v[0] for k, v in ra.items()} == {k: v[0] for k, v in rb.items()})
                report.diff("album pressings", f"album {i}: ids {sorted(ra)} pinned {pin_a} vs ids {sorted(rb)} pinned {pin_b}",
                            expected=only_pin)
        report.ok("album pressings")

    # --- track files ------------------------------------------------------------
    ids = [x["id"] for x in artists_live]
    if a.sample and a.sample < len(ids):
        ids = random.sample(ids, a.sample)
    for artist in ids:
        compare_rows(report, "track files",
                     live.get(f"/trackfile?artistId={artist}", timeout=300),
                     shadow.get(f"/trackfile?artistId={artist}", timeout=300),
                     ["path", "albumId", "quality.quality.name", "size"], drift)

    # --- wanted and queue -------------------------------------------------------
    wanted_path = "/wanted/missing?sortKey=id&sortDirection=ascending&monitored=true"

    def wanted():
        wl, wl_total = (live.wanted_once if getattr(a, "wanted_single", False) else live.paged)(wanted_path)
        # The shadow is static (no jobs), so paging it is consistent; only live Lidarr needs one request.
        ws, ws_total = shadow.paged(wanted_path)
        ids_l, ids_s = {r["id"] for r in wl}, {r["id"] for r in ws}
        return wl_total, ws_total, ids_l - ids_s, ids_s - ids_l

    wl_total, ws_total, only_l, only_s = wanted()
    listing = []
    if only_l or only_s or wl_total != ws_total:
        # Read both lists again: what differs in both reads is real, what differs in one is the
        # listing changing while it was read.
        first = (only_l, only_s)
        wl_total, ws_total, only_l, only_s = wanted()
        for i in sorted((first[0] | first[1]) - (only_l | only_s))[:500]:
            listing.append(f"album {i} differed in the first read of the wanted lists only")
    drift_l, drift_s, lines = 0, 0, []
    for i in sorted(only_l)[:500]:
        if drift and drift.album_history(i):
            drift_l += 1
            lines.append(("drift", f"album {i} wanted only in Lidarr, history after the snapshot"))
        else:
            lines.append(("diff", f"album {i} wanted only in Lidarr"))
    for i in sorted(only_s)[:500]:
        if drift and drift.album_imported(i):
            drift_s += 1
            lines.append(("drift", f"album {i} wanted only in cellarr, imported in Lidarr after the snapshot"))
        else:
            lines.append(("diff", f"album {i} wanted only in cellarr"))
    if wl_total != ws_total:
        # Lidarr's count is higher by the drift albums only it wants, lower by those only cellarr wants.
        if drift and wl_total - ws_total == drift_l - drift_s:
            report.drift("wanted/missing", f"total {wl_total} vs {ws_total}, exactly the drift albums")
        else:
            report.diff("wanted/missing", f"total {wl_total} vs {ws_total}")
    for msg in listing:
        report.listing("wanted/missing", msg)
    for kind, msg in lines:
        (report.drift if kind == "drift" else report.diff)("wanted/missing", msg)
    report.ok("wanted/missing")

    ql, _ = live.paged("/queue?includeUnknownArtistItems=true")
    qs, _ = shadow.paged("/queue?includeUnknownArtistItems=true")
    dl_l = {(r.get("downloadId") or "").lower() for r in ql} - {""}
    dl_s = {(r.get("downloadId") or "").lower() for r in qs} - {""}
    for d in sorted(dl_l - dl_s):
        report.diff("queue", f"download {d} only in Lidarr's queue", expected=True)
    for d in sorted(dl_s - dl_l):
        report.diff("queue", f"download {d} only in cellarr's queue", expected=True)
    report.ok("queue")

    text, bad = report.render()
    text += f"\n\n{bad} difference(s); {time.time() - started:.0f}s"
    return text, bad


if __name__ == "__main__":
    main()
