"""Checks of the power scenarios in DESIGN section 13.

Run: python3 -m unittest tests.test_sim_scn_power
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from sim import runner, scenario, sinks  # noqa: E402
from telemetry import messages  # noqa: E402


class _Played:
    """Runs the scenario `name` once for all tests of a class."""

    name = None

    @classmethod
    def setUpClass(cls):
        cls.scn = scenario.load(cls.name)
        sink = sinks.MemorySink()
        cls.summary = runner.run(cls.scn, sink)
        cls.records = {"minute": [], "status": [], "event": []}
        for m in sink.messages:
            kind = m.topic.split("/", 2)[2]
            if kind in cls.records:
                cls.records[kind].append((m.t, messages.parse(kind, m.text)))

    def events(self, event_name, alarm=None):
        return [(t, r) for t, r in self.records["event"]
                if r["event_name"] == event_name
                and (alarm is None or r["alarm"] == alarm)]

    def actions(self, do):
        return [a for a in self.scn.actions if a["do"] == do]

    def test_size_limit(self):
        self.assertLessEqual(self.summary.max_bytes, messages.LIMIT)


class NormalDay(_Played, unittest.TestCase):
    name = "normal_day"

    def test_record_counts(self):
        self.assertEqual(len(self.records["minute"]), 1440)
        self.assertEqual({r["window_s"] for _, r in self.records["minute"]},
                         {60})
        interval = [r for _, r in self.records["status"]
                    if r["reason"] == "interval"]
        self.assertEqual(len(interval), 288)

    def test_no_alarms(self):
        self.assertEqual(self.events("alarm_raised"), [])
        self.assertEqual(self.events("alarm_cleared"), [])
        for _, r in self.records["status"]:
            self.assertEqual(r["alarms"], {})


class EventLoad(_Played, unittest.TestCase):
    name = "event_load"

    def test_battery_low_raised_once(self):
        self.assertEqual(len(self.events("alarm_raised", "battery_low")), 1)

    def test_runtime_short_raises_and_clears(self):
        raised = self.events("alarm_raised", "runtime_short")
        cleared = self.events("alarm_cleared", "runtime_short")
        self.assertTrue(raised)
        self.assertTrue(cleared)
        self.assertLess(raised[0][0], cleared[0][0])

    def test_minimum_current_shows_each_peak(self):
        loads = self.actions("ac_load")
        peak_w = max(a["w"] for a in loads)
        # Drawn from the bank: the inverter at 88% with 12 W idle, and about
        # 8 W of modem and controller. The sun is down for the whole run.
        expected_w = peak_w * 100 // 88 + 12 + 8
        peaks = [(a["at"], b["at"]) for a, b in zip(loads, loads[1:])
                 if a["w"] == peak_w]
        self.assertTrue(peaks)
        minutes = self.records["minute"]
        # The windows of each peak, then the whole run.
        spans = [[r["shunt"] for t, r in minutes
                  if t > begin and t - r["window_s"] < end]
                 for begin, end in peaks]
        spans.append([r["shunt"] for _, r in minutes])
        for shunts in spans:
            low = min(shunts, key=lambda s: s["battery_a"]["min"])
            # 0.01 A times 1 mV is 1/100000 W.
            drawn_w = (-low["battery_a"]["min"] * low["battery_v"]["min"]
                       // 100000)
            self.assertLessEqual(abs(drawn_w - expected_w) * 100,
                                 expected_w * 5, (drawn_w, expected_w))


class StorageTopup(_Played, unittest.TestCase):
    name = "storage_topup"

    def relay_times(self):
        on, off = [a["at"] for a in self.actions("charger_relay")]
        return on, off

    def test_storage_by_remote_request(self):
        self.assertEqual([a["mode"] for a in self.actions("mode_request")],
                         ["storage"])
        self.assertEqual(self.actions("mode"), [])
        changes = self.events("mode_changed")
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0][1]["mode"], "storage")
        self.assertEqual(changes[0][1]["source"], "remote")

    def test_300_s_windows_after_the_change(self):
        changed = self.events("mode_changed")[0][0]
        # The window that the change closes is sent in the same second.
        later = [r for t, r in self.records["minute"] if t > changed]
        self.assertGreater(len(later), 1000)
        self.assertEqual({r["window_s"] for r in later}, {300})
        self.assertEqual({r["mode"] for r in later}, {"storage"})

    def test_orion_output(self):
        on, off = self.relay_times()
        during, outside = [], []
        for t, r in self.records["minute"]:
            begin = t - r["window_s"]
            if begin >= on and t <= off:
                during.append(r["orion"]["orion_out_a"]["avg"])
            elif t <= on or begin >= off:
                outside.append(r["orion"]["orion_out_a"]["max"])
        self.assertGreater(len(during), 5)
        self.assertGreater(sum(during), 3000 * len(during))  # 30.00 A
        self.assertGreater(len(outside), 1000)
        self.assertEqual(set(outside), {0})

    def test_drift_to_75_and_charge_to_80_percent(self):
        def soc_from(second):
            return next(r["shunt"]["soc_pct"]
                        for t, r in self.records["status"] if t >= second)

        on, off = self.relay_times()
        self.assertAlmostEqual(soc_from(on), 750, delta=5)
        self.assertAlmostEqual(soc_from(off), 800, delta=10)

    def test_totals_never_decrease(self):
        totals = [r["totals"] for _, r in self.records["status"]]
        for name in ("solar_wh", "orion_wh", "load_wh"):
            values = [t[name] for t in totals]
            self.assertEqual(values, sorted(values), name)
        self.assertGreater(totals[-1]["orion_wh"], 0)


class ShoreLoss(_Played, unittest.TestCase):
    name = "shore_loss"

    def switched(self, on):
        return [a["at"] for a in self.actions("shore") if a["on"] is on]

    def test_raised_and_cleared_in_storage(self):
        lost, back = self.switched(False)[0], self.switched(True)[0]
        raised = self.events("alarm_raised", "shore_lost")
        cleared = self.events("alarm_cleared", "shore_lost")
        # Only one: the loss in event mode raises nothing.
        self.assertEqual(len(raised), 1)
        self.assertGreaterEqual(raised[0][0] - lost, 60)
        self.assertLessEqual(raised[0][0] - lost, 70)
        self.assertEqual(len(cleared), 1)
        self.assertGreaterEqual(cleared[0][0], back)
        self.assertLessEqual(cleared[0][0] - back, 10)

    def test_none_in_event_mode(self):
        changes = self.events("mode_changed")
        self.assertEqual([r["mode"] for _, r in changes], ["event"])
        changed = changes[0][0]
        lost, back = self.switched(False)[1], self.switched(True)[1]
        self.assertGreater(lost, changed)
        # AC is gone long enough for the alarm to raise in another mode.
        self.assertGreater(back - lost, 70)
        gone = [r for t, r in self.records["status"] if lost < t < back]
        self.assertGreater(len(gone), 2)
        self.assertEqual({r["derived"]["ac_source"] for r in gone}, {"none"})
        for t, r in self.records["status"]:
            if t > changed:
                self.assertNotIn("shore_lost", r["alarms"])


if __name__ == "__main__":
    unittest.main()
