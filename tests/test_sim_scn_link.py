"""Scenarios for the link and the clock: LTE outage, restart, clock not set.

The 16-day scenario takes a few minutes.

Run: python3 -m unittest tests.test_sim_scn_link
"""
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from sim import runner, scenario, sinks  # noqa: E402
from sim.link import Link  # noqa: E402
from telemetry import messages  # noqa: E402

DAY_S = 86400
LIVE = ("minute", "event")
BACKFILL = ("backfill_minute", "backfill_event")


class Got:
    """One run: `sent` holds (t, kind, record, text) in order of sending."""

    def __init__(self, name):
        self.scn = scenario.load(name)
        self.created = {}  # (boot, seq): second in which it was created
        offer = Link.offer

        def spy(link, now_s, kind, record):
            if "seq" in record:
                self.created[record["boot"], record["seq"]] = now_s
            offer(link, now_s, kind, record)

        sink = sinks.MemorySink()
        with mock.patch.object(Link, "offer", spy):
            runner.run(self.scn, sink)
        self.sent = []
        for m in sink.messages:
            kind = m.topic.split("/")[-1]
            self.sent.append((m.t, kind, messages.parse(kind, m.text), m.text))

    def of(self, *kinds):
        return [(t, r) for t, kind, r, _ in self.sent if kind in kinds]

    def events(self, name, *kinds):
        return [(t, r) for t, r in self.of(*(kinds or ("event", BACKFILL[1])))
                if r["event_name"] == name]

    def at(self, do, **parts):
        """The second of the only action like this."""
        at, = [a["at"] for a in self.scn.actions
               if a["do"] == do and parts.items() <= a.items()]
        return at


def ident(record):
    return record["boot"], record["seq"]


class Case(unittest.TestCase):
    name = None

    @classmethod
    def setUpClass(cls):
        if cls.name is None:
            raise unittest.SkipTest("base class")
        cls.got = Got(cls.name)

    def check_outage(self):
        """Common checks of an outage. Return (down, up) in seconds."""
        got = self.got
        down, up = got.at("link", up=False), got.at("link", up=True)
        self.assertFalse([t for t, *_ in got.sent if down <= t < up])
        for kinds, buffered in ((LIVE, False), (BACKFILL, True)):
            found = got.of(*kinds)
            self.assertTrue(found)
            for _, r in found:
                self.assertEqual(
                    down <= got.created[ident(r)] < up, buffered, r)
        self.assertEqual([kind for t, kind, *_ in got.sent if t >= up][:2],
                         ["status", "config"])
        return down, up


class Outage(Case):
    name = "lte_outage_backfill"

    def test_length(self):
        down, up = self.check_outage()
        self.assertEqual((self.got.scn.duration_s, up - down), (21600, 10800))

    def test_every_message_is_valid(self):
        for _, kind, record, _ in self.got.sent:
            self.assertEqual(messages.check(kind, record), [])

    def test_backfill_order_and_pace(self):
        first = {}  # without the second copies
        for t, r in self.got.of(*BACKFILL):
            first.setdefault(ident(r), t)
        self.assertEqual(list(first), sorted(first))
        times = list(first.values())
        self.assertEqual(len(times), len(set(times)))  # at most one per second

    def test_alarm_that_came_and_went(self):
        down, up = self.check_outage()
        for name in ("alarm_raised", "alarm_cleared"):
            found = [r for _, r in self.got.events(name)
                     if r["alarm"] == "orion_lost"]
            self.assertEqual(len({ident(r) for r in found}), 1, name)
            self.assertTrue(down < self.got.created[ident(found[0])] < up)
            self.assertFalse([r for _, r in self.got.events(name, "event")
                              if r["alarm"] == "orion_lost"])

    def test_alarm_still_active(self):
        _, up = self.check_outage()
        t, status = [s for s in self.got.of("status") if s[0] >= up][0]
        self.assertEqual((t, status["reason"]), (up, "connect"))
        self.assertEqual(set(status["alarms"]), {"solar_lost"})
        self.assertFalse([r for _, r in self.got.events("alarm_raised", "event")
                          if r["alarm"] == "solar_lost"])

    def test_no_gap(self):
        seen = {ident(r) for _, r in self.got.of(*LIVE + BACKFILL)}
        self.assertEqual(seen, {(1, n) for n in range(1, len(seen) + 1)})
        self.assertEqual(seen, set(self.got.created))

    def test_two_duplicates(self):
        copies = {}
        for _, kind, r, text in self.got.sent:
            if "seq" in r:
                copies.setdefault(ident(r), []).append((kind, text))
        twice = [c for c in copies.values() if len(c) > 1]
        self.assertEqual([len(c) for c in twice], [2, 2])
        for one, other in twice:
            self.assertEqual(one, other)


class LongOutage(Case):
    name = "lte_outage_long"

    def test_oldest_records_are_lost(self):
        got = self.got
        self.assertEqual(got.scn.duration_s, 16 * DAY_S)
        self.assertNotIn("storage", {r["mode"] for _, r in got.of(
            "minute", "backfill_minute", "status")})
        down, up = self.check_outage()

        in_outage = sorted(i for i, t in got.created.items() if down <= t < up)
        seen = {ident(r) for _, r in got.of(*LIVE + BACKFILL)}
        missing = sorted(set(got.created) - seen)
        self.assertTrue(missing)
        self.assertEqual(missing, in_outage[:len(missing)])
        self.assertEqual(len(in_outage) - len(missing),
                         got.scn.config["buffer_records"])

        (t, event), = got.events("buffer_overflow", "event")
        self.assertEqual(event["lost"], len(missing))
        self.assertLessEqual(up, t)
        self.assertLessEqual(t, up + 2)
        last = got.of("status")[-1][1]["system"]
        self.assertEqual((last["backfill_waiting"], last["backfill_lost"]),
                         (0, len(missing)))


class Restart(Case):
    name = "restart"

    def test_boot_and_seq(self):
        at = self.got.at("restart")
        records = self.got.of(*LIVE + BACKFILL)
        before = [ident(r) for t, r in records if t < at]
        after = [ident(r) for t, r in records if t >= at]
        self.assertEqual(before, [(1, n + 1) for n in range(len(before))])
        self.assertEqual(after, [(2, n + 1) for n in range(len(after))])
        self.assertGreater(len(before), 1)
        self.assertGreater(len(after), 1)

    def test_boot_event(self):
        at = self.got.at("restart")
        found = [(t, r["boot"], r["seq"], r["reset_reason"])
                 for t, r in self.got.events("boot", "event")]
        self.assertEqual(found, [(0, 1, 1, "power_on"), (at, 2, 1, "watchdog")])

    def test_totals_do_not_decrease(self):
        at = self.got.at("restart")
        for kind in ("minute", "status"):
            totals = [(t, r["totals"]) for t, r in self.got.of(kind)]
            for name in ("solar_wh", "orion_wh", "load_wh"):
                values = [v[name] for _, v in totals]
                self.assertEqual(values, sorted(values), (kind, name))
                # They count before the restart and go on after it.
                old = [v[name] for t, v in totals if t < at]
                self.assertGreater(old[-1], 0, (kind, name))
                self.assertGreater(values[-1], old[-1], (kind, name))

    def test_no_device_lost(self):
        self.assertFalse([r for _, r in self.got.events("alarm_raised")
                          if r["alarm"] in ("shunt_lost", "orion_lost",
                                            "solar_lost")])


class ClockNotSet(Case):
    name = "clock_not_set"

    def test_early_records(self):
        got = self.got
        self.check_outage()
        sync = got.at("clock", to="sync")
        records = got.of(*LIVE + BACKFILL)
        early = [r for _, r in records if got.created[ident(r)] < sync]
        self.assertIn((1, 1), map(ident, early))
        self.assertGreater(len(early), 20)
        for r in early:
            self.assertEqual((r["time"], r["time_uncertain"]), (None, True))
        for _, r in records:
            if got.created[ident(r)] >= sync:
                self.assertFalse(r["time_uncertain"])

        (t, event), = got.events("clock_set")
        self.assertEqual((t, event["source"]), (sync, "network"))
        self.assertEqual(event["time"], got.scn.start_utc + sync)
        # The cloud places the early records of the same boot like this.
        offset = event["time"] - event["uptime_s"]
        for r in early:
            self.assertEqual(r["boot"], event["boot"])
            true = got.scn.start_utc + got.created[ident(r)]
            self.assertLessEqual(abs(offset + r["uptime_s"] - true), 1, r)


if __name__ == "__main__":
    unittest.main()
