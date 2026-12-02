"""Self-test for lidarr-shadow-diff: python3 -I scripts/test_lidarr_shadow_diff.py"""
import copy
import importlib.machinery
import importlib.util
import os
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_loader = importlib.machinery.SourceFileLoader("shadowdiff", os.path.join(HERE, "lidarr-shadow-diff"))
_spec = importlib.util.spec_from_loader("shadowdiff", _loader)
sd = importlib.util.module_from_spec(_spec)
_loader.exec_module(sd)


class FakeApi:
    def __init__(self, data):
        self.data = data

    def get(self, path, timeout=300):
        key = path if path in self.data else path.split("?")[0]
        return copy.deepcopy(self.data[key])

    def paged(self, path):
        rows = copy.deepcopy(self.data[path.split("?")[0]])
        return rows, len(rows)


def base():
    return {
        "/qualityprofile": [{"id": 1, "name": "Any", "cutoff": 1, "upgradeAllowed": True}],
        "/metadataprofile": [{"id": 1, "name": "Std"}],
        "/rootfolder": [{"id": 1, "path": "/music/"}],
        "/indexer": [{"name": "idx", "implementation": "Tubifarry", "enableRss": True}],
        "/downloadclient": [{"name": "dc", "implementation": "Soulseek", "enable": True,
                             "fields": [{"name": "musicCategory", "value": "music"}]}],
        "/artist": [{"id": 1, "artistName": "A", "foreignArtistId": "x", "path": "/music/A",
                     "monitored": True, "monitorNewItems": "all", "qualityProfileId": 1,
                     "metadataProfileId": 1, "statistics": {"trackFileCount": None}}],
        "/trackfile?artistId=1": [{"id": 5, "path": "/music/A/1.flac", "albumId": 2, "size": 10,
                                   "quality": {"quality": {"name": "FLAC"}}}],
        "/wanted/missing": [{"id": 2}],
        "/queue": [{"downloadId": "abc"}],
    }


def run(live, shadow, known=True, snapshot_at=None):
    args = types.SimpleNamespace(max_shown=20, known=known, show_expected=True, no_albums=True, sample=0,
                                 snapshot_at=snapshot_at)
    return sd.run(args, FakeApi(live), FakeApi(shadow))


class Known(unittest.TestCase):
    def expected_only(self):
        live, shadow = base(), base()
        shadow["/queue"] = []
        shadow["/indexer"][0]["implementation"] = "Torznab"
        shadow["/downloadclient"][0]["implementation"] = "Blackhole"
        shadow["/downloadclient"][0]["fields"][0]["value"] = "other"
        shadow["/artist"][0]["statistics"]["trackFileCount"] = 0
        shadow["/qualityprofile"][0]["cutoff"] = 9
        shadow["/rootfolder"][0]["id"] = 7
        return live, shadow

    def test_expected_do_not_fail(self):
        text, bad = run(*self.expected_only())
        self.assertEqual(bad, 0, text)
        self.assertIn("EXPECTED (7)", text)

    def test_without_flag_same_input_fails(self):
        text, bad = run(*self.expected_only(), known=False)
        self.assertGreater(bad, 0)
        self.assertNotIn("EXPECTED", text)

    def test_clean_is_clean(self):
        self.assertEqual(run(base(), base())[1], 0)

    def test_unexpected_still_fails(self):
        for mutate in [
            lambda s: s["/artist"][0].update(path="/other"),
            lambda s: s["/qualityprofile"][0].update(name="Renamed"),
            lambda s: s["/metadataprofile"][0].update(name="Renamed"),
            lambda s: s["/indexer"][0].update(name="renamed"),
            lambda s: s["/indexer"][0].update(enableRss=False),
            lambda s: s["/rootfolder"][0].update(path="/elsewhere"),
            lambda s: s["/trackfile?artistId=1"][0].update(size=11),
            lambda s: s["/wanted/missing"].append({"id": 3}),
            lambda s: s["/artist"][0]["statistics"].update(trackFileCount=3),  # None vs 3, not 0
        ]:
            live, shadow = base(), base()
            mutate(shadow)
            text, bad = run(live, shadow)
            self.assertGreater(bad, 0, text)

    def test_expected_mixed_with_real_diff_fails(self):
        live, shadow = self.expected_only()
        shadow["/trackfile?artistId=1"] = []
        text, bad = run(live, shadow)
        self.assertEqual(bad, 1, text)


S = "2026-12-01T04:11:00Z"
BEFORE, AFTER = "2026-12-01T03:00:00Z", "2026-12-01T04:30:00Z"


def album(i, files):
    return {f"/album/{i}": {"id": i, "statistics": {"trackFileCount": files}}}


class DriftAware(unittest.TestCase):
    def test_album_imported_after_snapshot_is_drift(self):
        live, shadow = base(), base()
        shadow["/wanted/missing"] = [{"id": 2}, {"id": 9}]  # Lidarr imported album 9 since
        live.update(album(9, 3))
        live["/trackfile?albumId=9"] = [{"id": 1, "dateAdded": BEFORE}, {"id": 2, "dateAdded": AFTER}]
        text, bad = run(live, shadow, snapshot_at=S)
        self.assertEqual(bad, 0, text)
        self.assertIn("DRIFT wanted/missing: album 9", text)
        self.assertIn("DRIFT (", text)
        self.assertNotIn("DIFF", text)

    def test_album_with_no_files_stays_diff(self):
        live, shadow = base(), base()
        shadow["/wanted/missing"] = [{"id": 2}, {"id": 43566}]
        live.update(album(43566, 0))
        live["/trackfile?albumId=43566"] = []
        text, bad = run(live, shadow, snapshot_at=S)
        self.assertEqual(bad, 2, text)  # the album line and the total
        self.assertIn("album 43566 wanted only in cellarr", text)

    def test_album_files_all_older_stays_diff(self):
        live, shadow = base(), base()
        shadow["/wanted/missing"] = [{"id": 2}, {"id": 9}]
        live.update(album(9, 1))
        live["/trackfile?albumId=9"] = [{"id": 1, "dateAdded": BEFORE}]
        self.assertGreater(run(live, shadow, snapshot_at=S)[1], 0)

    def test_album_only_in_lidarr_with_later_history_is_drift(self):
        live, shadow = base(), base()
        live["/wanted/missing"] = [{"id": 2}, {"id": 7}]
        live["/history"] = {"records": [{"id": 1, "date": AFTER}]}
        text, bad = run(live, shadow, snapshot_at=S)
        self.assertEqual(bad, 0, text)
        self.assertIn("DRIFT wanted/missing: album 7", text)
        live["/history"] = {"records": [{"id": 1, "date": BEFORE}]}
        self.assertEqual(run(live, shadow, snapshot_at=S)[1], 2)

    def test_artist_count_matching_new_files_is_drift(self):
        live, shadow = base(), base()
        live["/artist"][0]["statistics"]["trackFileCount"] = 12
        shadow["/artist"][0]["statistics"]["trackFileCount"] = 10
        live["/trackfile?artistId=1"].extend([
            {"id": 6, "path": "/m/6", "albumId": 2, "size": 1, "dateAdded": AFTER, "quality": {"quality": {"name": "FLAC"}}},
            {"id": 7, "path": "/m/7", "albumId": 2, "size": 1, "dateAdded": AFTER, "quality": {"quality": {"name": "FLAC"}}},
        ])
        shadow["/trackfile?artistId=1"] = shadow["/trackfile?artistId=1"][:]
        text, bad = run(live, shadow, snapshot_at=S)
        self.assertEqual(bad, 0, text)
        self.assertIn("DRIFT artists:", text)
        self.assertIn("DRIFT track files:", text)
        # a count off by more than the new files is a real difference
        shadow["/artist"][0]["statistics"]["trackFileCount"] = 9
        self.assertGreater(run(live, shadow, snapshot_at=S)[1], 0)

    def test_total_dropped_only_when_exactly_the_drift_albums(self):
        live, shadow = base(), base()
        shadow["/wanted/missing"] = [{"id": 2}, {"id": 9}, {"id": 10}]
        for i in (9, 10):
            live.update(album(i, 1))
            live[f"/trackfile?albumId={i}"] = [{"id": i, "dateAdded": AFTER}]
        text, bad = run(live, shadow, snapshot_at=S)
        self.assertEqual(bad, 0, text)
        self.assertIn("total 1 vs 3, exactly the drift albums", text)
        # one more difference in the totals than drift albums: the total stays
        class Skewed(FakeApi):
            def paged(self, path):
                rows, n = super().paged(path)
                return rows, n + 1 if path.startswith("/wanted") else n
        args = types.SimpleNamespace(max_shown=20, known=True, show_expected=True, no_albums=True, sample=0,
                                     snapshot_at=S)
        text, bad = sd.run(args, Skewed(live), FakeApi(shadow))
        self.assertEqual(bad, 1, text)
        self.assertIn("DIFF wanted/missing", text)

    def test_listing_skip_is_not_counted_but_persistent_difference_is(self):
        class Flaky(FakeApi):
            """Drops one id from the first read of the wanted list, as offset paging does."""
            def __init__(self, data, drop, always=False):
                super().__init__(data)
                self.calls, self.drop, self.always = 0, drop, always

            def wanted_once(self, path):
                self.calls += 1
                rows = copy.deepcopy(self.data["/wanted/missing"])
                total = len(rows)
                if self.calls == 1 or self.always:
                    rows = [r for r in rows if r["id"] != self.drop]
                    total -= 1  # the total comes from the last page, so it drifts too
                return rows, total

        live, shadow = base(), base()
        live["/wanted/missing"] = [{"id": 2}, {"id": 43566}]
        shadow["/wanted/missing"] = [{"id": 2}, {"id": 43566}]
        args = types.SimpleNamespace(max_shown=20, known=True, show_expected=True, no_albums=True, sample=0,
                                     snapshot_at=None, wanted_single=True)

        def go(always):
            return sd.run(args, Flaky(live, 43566, always), FakeApi(shadow))
        text, bad = go(False)
        self.assertEqual(bad, 0, text)
        self.assertIn("LISTING wanted/missing: album 43566", text)
        text, bad = go(True)  # missing in every read: a real difference
        self.assertGreater(bad, 0, text)
        self.assertNotIn("LISTING wanted", text)

    def test_no_snapshot_time_is_old_behaviour(self):
        live, shadow = base(), base()
        shadow["/wanted/missing"] = [{"id": 2}, {"id": 9}]
        live.update(album(9, 3))
        live["/trackfile?albumId=9"] = [{"id": 2, "dateAdded": AFTER}]
        text, bad = run(live, shadow)
        self.assertEqual(bad, 2, text)
        self.assertNotIn("DRIFT", text)

    def test_snapshot_time_sources(self):
        self.assertIsNone(sd.snapshot_time(None, path="/nonexistent/x"))
        self.assertEqual(sd.snapshot_time(S), S)
        with self.assertRaises(SystemExit):
            sd.snapshot_time("yesterday")


if __name__ == "__main__":
    unittest.main(verbosity=2)
