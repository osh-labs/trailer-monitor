"""Scenarios: lost device, unsynchronized shunt, pack offline, cold battery.

Run: python3 -m unittest tests.test_sim_scn_fault
"""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from sim import model, runner, scenario, sinks  # noqa: E402
from telemetry import messages  # noqa: E402


class Run:
    """One run of a scenario: its messages, samples, and plant states."""

    def __init__(self, name):
        self.states = []  # the plant state of second t is states[t]
        step = model.Plant.step

        def record(plant, inputs):
            self.states.append(step(plant, inputs))
            return self.states[-1]

        sink = sinks.MemorySink()
        with mock.patch.object(model.Plant, "step", record):
            runner.run(scenario.load(name), sink, emit="both")
        self.samples = dict(sink.samples)
        self.messages = []  # (t, kind, record)
        for m in sink.messages:
            kind = m.topic.split("/")[-1]
            self.messages.append((m.t, kind, messages.parse(kind, m.text)))

    def of(self, *kinds):
        return [(t, r) for t, k, r in self.messages if k in kinds]

    def alarm(self, event, name):
        """Times of the alarm events of one alarm."""
        return [t for t, r in self.of("event")
                if r["event_name"] == event and r["alarm"] == name]

    def alarm_names(self):
        return {r["alarm"] for _, r in self.of("event")
                if r["event_name"].startswith("alarm_")}


class LostDevice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_ = Run("lost_device")

    def test_stale(self):
        t, live = [m for m in self.run_.of("live") if m[0] >= 600][0]
        self.assertLessEqual(t, 610)
        for name in ("orion_in_v", "orion_out_a"):
            self.assertIsNone(live[name])
            self.assertEqual(live["not_valid"][name]["state"], "stale")

    def test_alarm(self):
        raised, = self.run_.alarm("alarm_raised", "orion_lost")
        cleared, = self.run_.alarm("alarm_cleared", "orion_lost")
        self.assertTrue(660 <= raised <= 670, raised)
        self.assertTrue(1260 <= cleared <= 1270, cleared)

    def test_load(self):
        # A minute record covers the 60 s up to its time. The one at 720 is
        # the first whose whole window is after the values went stale.
        loads = {t: r["derived"]["load_a"] for t, r in self.run_.of("minute")}
        silent = [v for t, v in loads.items() if 720 <= t <= 1200]
        self.assertEqual(len(silent), 9)
        self.assertEqual(silent, [None] * 9)
        self.assertIsNotNone(loads[600])
        self.assertIsNotNone(loads[1320])


class NotInstalled(unittest.TestCase):
    def test_solar(self):
        run = Run("device_not_installed")
        records = run.of("status", "minute")
        self.assertTrue(records)
        for t, r in records:
            self.assertEqual(r["solar"], {"state": "not_installed"}, t)
            self.assertIsNotNone(r["derived"]["load_a"], t)
        self.assertFalse([n for n in run.alarm_names()
                          if n.startswith("solar") or n == "no_solar"])


class ShuntUnsynced(unittest.TestCase):
    SYNC = 19800

    @classmethod
    def setUpClass(cls):
        cls.run_ = Run("shunt_unsynced")

    def test_soc_is_null(self):
        seen = 0
        for t, kind, r in self.run_.messages:
            if t >= self.SYNC:
                continue
            for part in (r, r.get("shunt", {})):
                if "soc_pct" in part:
                    seen += 1
                    self.assertIsNone(part["soc_pct"], (t, kind))
        self.assertGreater(seen, 300)

    def test_sync_is_after_a_full_charge(self):
        self.assertGreaterEqual(
            self.run_.states[self.SYNC].true_soc_ppm, 999000)
        t, last = self.run_.of("minute")[-1]
        self.assertGreaterEqual(last["shunt"]["soc_pct"], 990)

    def test_alarms(self):
        # The charge was far below both SOC thresholds for longer than
        # their delays.
        low = [s for s in self.run_.states[:self.SYNC] if s.soc_ppm < 240000]
        self.assertGreater(len(low), 600)
        names = self.run_.alarm_names()
        self.assertNotIn("battery_low", names)
        self.assertNotIn("battery_critical", names)
        raised = self.run_.alarm("alarm_raised", "low_voltage")
        self.assertEqual(len(raised), 1)
        self.assertTrue(360 <= raised[0] <= 400, raised)


class PackOffline(unittest.TestCase):
    EVENT = 15300

    @classmethod
    def setUpClass(cls):
        cls.run_ = Run("pack_offline")

    def drop_per_amp(self):
        """(time, volts per amp) at every load step, from minute records."""
        minutes = {t: r["shunt"] for t, r in self.run_.of("minute")}
        out = []
        for step in range(1800, 28800, 1800):
            before, after = minutes[step - 60], minutes[step + 120]
            volts = after["battery_v"]["avg"] - before["battery_v"]["avg"]
            amps = after["battery_a"]["avg"] - before["battery_a"]["avg"]
            # mV per 0.01 A, so the ratio is scaled by 10 from ohms.
            out.append((step, volts * 100000 // amps))
        return out

    def test_drop(self):
        drops = self.drop_per_amp()
        before = [d for t, d in drops if t < self.EVENT]
        after = [d for t, d in drops if t > self.EVENT]
        self.assertTrue(before and after)
        self.assertGreater(sum(after) * len(before),
                           sum(before) * len(after))

    def test_soc_is_optimistic(self):
        last = self.run_.states[-1]
        self.assertGreater(last.soc_ppm, last.true_soc_ppm)

    def test_no_alarm(self):
        self.assertNotIn("pack_offline", self.run_.alarm_names())
        for _, _, r in self.run_.messages:
            self.assertNotIn("pack_offline", r.get("alarms", {}))


class ColdBattery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_ = Run("cold_battery")

    def first(self, start, test):
        return next(t for t, s in sorted(self.run_.samples.items())
                    if t >= start and test(s["battery_temp_c"].value))

    def test_alarm(self):
        cold = self.first(0, lambda c: c < 5)
        warm = self.first(cold, lambda c: c > 7)
        raised, = self.run_.alarm("alarm_raised", "battery_cold")
        cleared, = self.run_.alarm("alarm_cleared", "battery_cold")
        self.assertTrue(cold + 60 <= raised <= cold + 70, (cold, raised))
        # Only the raise has a delay.
        self.assertTrue(warm <= cleared <= warm + 10, (warm, cleared))

    def test_no_charge_when_cold(self):
        frozen = [t for t, s in enumerate(self.run_.states) if s.batt_mc <= 0]
        self.assertGreater(len(frozen), 3600)
        self.assertLess(min(s.batt_mc for s in self.run_.states), -4500)
        for t in frozen:
            self.assertLessEqual(self.run_.states[t].batt_ma, 0, t)
            self.assertLessEqual(self.run_.samples[t]["battery_a"].value, 0, t)
        # Minute records whose whole window is in the cold time.
        cold = set(frozen)
        records = [r for t, r in self.run_.of("minute")
                   if cold.issuperset(range(t - 59, t + 1))]
        self.assertGreater(len(records), 60)
        for r in records:
            self.assertLessEqual(r["shunt"]["battery_a"]["max"], 0)

    def test_charge_returns(self):
        last = max(t for t, s in enumerate(self.run_.states) if s.batt_mc <= 0)
        back = next(t for t in range(last, len(self.run_.states))
                    if self.run_.states[t].batt_mc >= 5000)
        self.assertGreater(self.run_.samples[back + 10]["battery_a"].value, 0)


if __name__ == "__main__":
    unittest.main()
