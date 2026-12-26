"""Tests for event reports and energy. Run: python3 -m unittest tests.test_cloud_reports"""
import unittest

from cloud import db, reports

LABEL = "demo1"
BY = "owner@example.com"
T = 1_800_000_000  # 08:00:00 UTC


class ReportsTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.open(":memory:")
        self.addCleanup(self.conn.close)
        self.seq = 0

    def totals(self, time_s, load, resets=0, label=LABEL, solar=0, orion=0):
        with db.write(self.conn):
            self.conn.execute(
                "INSERT INTO totals (label, time_s, reset_count, load_wh, solar_wh, orion_wh) "
                "VALUES (?, ?, ?, ?, ?, ?)", (label, time_s, resets, load, solar, orion))

    def minute(self, time_s, soc=None, avg=None, peak=None, window=60, label=LABEL):
        self.seq += 1
        with db.write(self.conn):
            self.conn.execute(
                "INSERT INTO minute (label, counter_id, boot, seq, time_s, window_s, soc_pct, "
                "load_a_avg, load_a_max) VALUES (?, 1, 1, ?, ?, ?, ?, ?, ?)",
                (label, self.seq, time_s, window, soc, avg, peak))

    def load_at(self, t):
        return reports.total_at(self.conn, LABEL, "load_wh", t)

    def energy(self, t0, t1):
        out = reports.energy(self.conn, LABEL, t0, t1)
        return out["load_wh"], out["estimated"]


class TotalTest(ReportsTest):
    def test_interpolation_is_exact(self):
        self.totals(T, 1000)
        self.totals(T + 300, 1100)
        self.totals(T + 100, 9, label="demo2")
        self.assertEqual(self.load_at(T), (1000, False))
        self.assertEqual(self.load_at(T + 75), (1025, False))
        self.assertEqual(self.load_at(T + 100), (1033, False))
        self.assertEqual(self.load_at(T + 300), (1100, False))

    def test_gap_over_900_s_is_estimated(self):
        self.totals(T, 0)
        self.totals(T + 900, 900)
        self.totals(T + 1801, 1801)
        self.assertEqual(self.load_at(T + 450), (450, False))
        self.assertEqual(self.load_at(T + 1000), (1000, True))
        self.assertEqual(self.load_at(T + 1801), (1801, False))

    def test_missing_side_uses_the_other(self):
        self.assertEqual(self.load_at(T), (None, True))
        self.totals(T, 50)
        self.assertEqual(self.load_at(T - 1), (50, True))
        self.assertEqual(self.load_at(T + 1), (50, True))

    def test_unknown_total_is_refused(self):
        with self.assertRaises(ValueError):
            reports.total_at(self.conn, LABEL, "label", T)


class EnergyTest(ReportsTest):
    def test_no_data(self):
        self.assertEqual(self.energy(T, T + 60), (None, True))

    def test_each_total(self):
        self.totals(T, 10, solar=100, orion=1000)
        self.totals(T + 300, 11, solar=120, orion=1300)
        self.assertEqual(reports.energy(self.conn, LABEL, T, T + 300), {
            "load_wh": 1, "solar_wh": 20, "orion_wh": 300, "estimated": False})

    def test_reset_count_change_adds_the_later_value_whole(self):
        self.totals(T, 1000)
        self.totals(T + 300, 1010)
        self.totals(T + 600, 2000, resets=1)  # higher, but still a reset
        self.totals(T + 900, 2005, resets=1)
        self.assertEqual(self.energy(T, T + 900), (10 + 2000 + 5, False))

    def test_fall_adds_the_later_value_whole(self):
        self.totals(T, 1000)
        self.totals(T + 300, 30)
        self.totals(T + 600, 35)
        self.assertEqual(self.energy(T, T + 600), (35, False))

    def test_parts_add_up_when_split_inside_a_reset_gap(self):
        self.totals(T, 1000)
        self.totals(T + 300, 30, resets=1)
        self.assertEqual(self.energy(T, T + 100), (10, False))
        self.assertEqual(self.energy(T + 100, T + 200), (10, False))
        self.assertEqual(self.energy(T + 200, T + 300), (10, False))

    def test_outage_between_the_ends_loses_nothing(self):
        self.totals(T, 0)
        self.totals(T + 300, 10)
        self.totals(T + 9000, 500)
        self.totals(T + 9300, 510)
        self.assertEqual(self.energy(T + 150, T + 9150), (500, False))
        self.assertEqual(self.energy(T, T + 600)[1], True)


class ReportTest(ReportsTest):
    def start(self, name="Show", now_s=T):
        return reports.start(self.conn, LABEL, name, BY, now_s)

    def test_one_open_report(self):
        first = self.start()
        with self.assertRaises(reports.Conflict):
            self.start()
        reports.stop(self.conn, first, BY, T + 60)
        with self.assertRaises(reports.Conflict):
            reports.stop(self.conn, first, BY, T + 90)
        second = self.start("Next", T + 100)
        rows = reports.listing(self.conn, LABEL)
        self.assertEqual([r["id"] for r in rows], [second, first])
        self.assertEqual(rows[1], {"id": first, "name": "Show", "start_s": T, "stop_s": T + 60,
                                   "started_by": BY, "stopped_by": BY})

    def test_name(self):
        for name in ("", "  ", "x" * 81, "a\nb", "\ud800", None, 5):
            with self.subTest(name=name), self.assertRaises(ValueError) as caught:
                self.start(name)
            self.assertNotIsInstance(caught.exception, reports.Conflict)
        self.start(" " + "x" * 80 + " ")
        self.assertEqual(reports.listing(self.conn, LABEL)[0]["name"], "x" * 80)

    def test_unknown_report(self):
        with self.assertRaises(LookupError):
            reports.summary(self.conn, 9, T)
        with self.assertRaises(LookupError):
            reports.stop(self.conn, 9, BY, T)

    def test_summary(self):
        report = self.start()
        self.totals(T, 1000, solar=5)
        self.totals(T + 600, 1100, solar=25)
        self.minute(T, soc=900, avg=9999, peak=9999)  # its window ends at the start
        self.minute(T + 60, soc=890, avg=100, peak=500)
        self.minute(T + 90, soc=880, avg=400, peak=450, window=30)
        self.minute(T + 120)  # present, but without a load value
        self.minute(T + 600, soc=850, avg=200, peak=300)  # after a gap
        self.minute(T + 660, soc=800, avg=9999, peak=9999)
        self.minute(T + 300, avg=9999, peak=9999, label="demo2")
        reports.stop(self.conn, report, BY, T + 600)
        self.assertEqual(reports.summary(self.conn, report, T + 9999), {
            "id": report, "name": "Show", "start_s": T, "stop_s": T + 600,
            "started_by": BY, "stopped_by": BY, "open": False, "duration_s": 600,
            "load_wh": 100, "solar_wh": 20, "orion_wh": 0, "estimated": False,
            "load_a_avg": (100 * 60 + 400 * 30 + 200 * 60) // 150, "load_a_peak": 500,
            "load_w_avg": 600, "soc_start": 900, "soc_end": 850,
            "minutes_present": 3, "minutes_expected": 10})

    def test_open_report_without_data(self):
        out = reports.summary(self.conn, self.start(), T)
        self.assertEqual((out["open"], out["duration_s"], out["stop_s"]), (True, 0, None))
        for name in ("load_wh", "load_a_avg", "load_a_peak", "load_w_avg", "soc_start"):
            self.assertIsNone(out[name], name)
        self.assertEqual(reports.summary(self.conn, out["id"], T + 120)["duration_s"], 120)

    def test_soc_must_be_within_600_s(self):
        report = self.start()
        self.minute(T - 601, soc=700)
        self.assertIsNone(reports.summary(self.conn, report, T + 1200)["soc_start"])
        self.minute(T + 600, soc=600)
        out = reports.summary(self.conn, report, T + 1201)
        self.assertEqual((out["soc_start"], out["soc_end"]), (600, None))


class DailyTest(ReportsTest):
    def test_split_at_local_midnight(self):
        midnight = T - 8 * 3600
        for hour in range(-24, 9):  # 1 Wh per hour, then 10 after 05:00 UTC
            for quarter in range(4):
                t = midnight + hour * 3600 + quarter * 900
                seconds = t - midnight
                self.totals(t, 1000 + seconds // 900 + 9 * max(0, seconds - 5 * 3600) // 900)
        utc = reports.daily(self.conn, LABEL, T, 2, 0)
        self.assertEqual([d["start_s"] for d in utc], [midnight - 86400, midnight])
        self.assertEqual([d["load_wh"] for d in utc], [96, 32 + 9 * 12])
        self.assertEqual([d["estimated"] for d in utc], [False, False])
        west = reports.daily(self.conn, LABEL, T, 2, -300)
        self.assertEqual([d["start_s"] for d in west],
                         [midnight - 86400 + 5 * 3600, midnight + 5 * 3600])
        self.assertEqual([d["load_wh"] for d in west], [96, 120])
        self.assertEqual([d["day"] for d in west], [d["day"] for d in utc])
        self.assertEqual(utc[1]["day"], "2027-01-15")

    def test_days_are_capped(self):
        self.assertEqual(len(reports.daily(self.conn, LABEL, T, 1000, 0)), 366)


if __name__ == "__main__":
    unittest.main()
